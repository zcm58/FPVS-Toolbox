"""Run the Settings save transaction with real project persistence and no Qt."""

from __future__ import annotations

import ast
import copy
import json
import logging
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from Main_App.settings.settings_manager import SettingsManager
from Main_App.settings.editor_preferences import save_application_preferences
from Main_App.projects.settings_commit import require_current_triggers, save_project_settings, trigger_baseline
from Main_App.processing.frequency_domain_qc import is_frequency_domain_output_stale
from Main_App.projects import FrequencyProtocol
from Main_App.projects import project as project_module
from Main_App.projects.project import Project
from Main_App.projects.preprocessing_settings import new_project_preprocessing_settings


SOURCE = Path(__file__).resolve().parents[2] / "src/Main_App/gui/settings_panel.py"


def _panel(tmp_path):
    project = Project.load(tmp_path / "project", manifest={
        "preprocessing": new_project_preprocessing_settings(),
    })
    project.save()
    manager = SettingsManager(str(tmp_path / "settings.ini"))
    manager.save()
    methods = {
        "_save",
        "_capture_harmonic_settings_rollback", "_clear_harmonic_settings_rollback",
        "_restore_harmonic_settings_after_cancel",
        "_experimental_qc_changes", "_mark_frequency_analysis_outputs_stale",
        "_trigger_protocol_is_current",
    }
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    owner = next(node for node in tree.body
                 if isinstance(node, ast.ClassDef) and node.name == "SettingsDialog")
    namespace = {"copy": copy, "logger": logging.getLogger(__name__),
                 "require_current_triggers": require_current_triggers, "save_project_settings": save_project_settings,
                 "trigger_baseline": trigger_baseline, "save_application_preferences": save_application_preferences,
                 "QMessageBox": SimpleNamespace(
        warning=Mock(), critical=Mock(), information=Mock(),
    )}
    module = ast.Module(body=[ast.ImportFrom(
        module="__future__", names=[ast.alias(name="annotations")], level=0,
    ), *(node for node in owner.body if getattr(node, "name", None) in methods)],
        type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), str(SOURCE), "exec"), namespace)
    payload = dict(project.preprocessing, low_pass=45.0)
    panel = SimpleNamespace(
        project=project, manager=manager, _project_cache=dict(project.preprocessing),
        _trigger_protocol_baseline=trigger_baseline(project),
        _trigger_maps_payload=None, _initial_trigger_maps_payload=None,
        _show_settings_validation=Mock(),
        alpha_edit=SimpleNamespace(text=lambda: "0.025"),
        roi_editor=SimpleNamespace(get_pairs=lambda: [("Audit", ["O1"]) ]),
        preproc_edits=[],
        debug_check=SimpleNamespace(isChecked=lambda: False),
        beta_tools_check=SimpleNamespace(isChecked=lambda: False),
        appearance_mode_combo=SimpleNamespace(currentText=Mock(return_value="Auto")),
        _initial_appearance_mode="Auto",
        _apply_saved_appearance=Mock(),
        _manual_excluded_participant_conditions={},
        _manual_excluded_recording_conditions={},
        _full_fft_grid_review_is_running=lambda: False,
        _harmonic_recalculation_is_running=lambda: False,
        _protocol_save_requested=lambda: True,
        _validated_project_protocol=lambda: FrequencyProtocol.from_recurrence(
            "6", 5, expected_analyzed_oddball_cycles=144,
            expected_analyzed_oddball_cycles_source="manual",
        ),
        _validated_experimental_qc_settings=lambda: project.experimental_qc_settings,
        _validated_preproc_payload=lambda: payload,
        _validate_roi_draft=lambda: True,
        _confirm_parallel_worker_override=lambda _payload: True,
        _harmonic_settings_changed=lambda _payload: False,
        _frequency_analysis_changes=lambda: (False, False),
        _project_has_processed_outputs=lambda: True,
        _ask_recalculate_harmonics_after_settings_change=lambda: True,
        _current_roi_montage=lambda: "biosemi64",
        _removed_electrode_choice_should_be_confirmed=lambda: True,
        _removed_electrode_detection_mode=lambda: "off",
        _sync_electrode_geometry_controls=Mock(),
        _refresh_roi_consumers=Mock(), _mark_harmonic_derivatives_stale=Mock(),
        accept=Mock(),
    )
    for name in methods:
        setattr(panel, name, namespace[name].__get__(panel))
    return panel, namespace["QMessageBox"]


def test_stale_settings_cannot_overwrite_protocol_saved_elsewhere(tmp_path):
    panel, _messages = _panel(tmp_path)
    other = Project.load(panel.project.project_root)
    other.update_frequency_protocol(FrequencyProtocol.from_recurrence(
        6, 5, expected_analyzed_oddball_cycles=120,
        expected_analyzed_oddball_cycles_source="manual",
    ))
    other.save()
    saved = other.manifest_path.read_bytes()
    panel._save()
    assert panel.project.manifest_path.read_bytes() == saved
    panel.accept.assert_not_called()
    assert "Reopen Settings" in panel._show_settings_validation.call_args.args[0]


@pytest.mark.parametrize("damaged", [b"{", b"[]", b"null", b"\xff"])
def test_guarded_commit_preserves_unreadable_manifest_and_can_retry(tmp_path, damaged):
    panel, _ = _panel(tmp_path)
    project = panel.project
    original = project.manifest_path.read_bytes()
    before = copy.deepcopy(vars(project))
    project.manifest_path.write_bytes(damaged)
    draft = dict(project.preprocessing, low_pass=45)

    with pytest.raises(ValueError, match="project.json"):
        save_project_settings(project, panel._trigger_protocol_baseline, preprocessing=draft)
    assert project.manifest_path.read_bytes() == damaged
    assert vars(project) == before

    project.manifest_path.write_bytes(original)
    save_project_settings(project, panel._trigger_protocol_baseline, preprocessing=draft)
    assert Project.load(project.project_root).preprocessing["low_pass"] == 45


@pytest.mark.parametrize("phase", ["before_settings", "before_save", "during_prompt"])
def test_missing_persisted_manifest_is_never_recreated_by_settings(tmp_path, phase):
    panel, messages = _panel(tmp_path)
    path = panel.project.manifest_path
    moved = path.with_name("moved.json")
    before = path.read_bytes()
    ini_before = Path(panel.manager.ini_path).read_bytes()

    def move_manifest():
        path.rename(moved)
        return True

    if phase == "during_prompt":
        panel._harmonic_settings_changed = lambda _payload: True
        panel._ask_recalculate_harmonics_after_settings_change = move_manifest
    else:
        move_manifest()
        if phase == "before_settings":
            panel._trigger_protocol_baseline = trigger_baseline(panel.project)

    panel._save()
    message = (messages.warning.call_args.args[2] if phase == "during_prompt"
               else panel._show_settings_validation.call_args.args[0])
    assert "project.json is missing" in message
    assert not path.exists()
    assert moved.read_bytes() == before
    assert Path(panel.manager.ini_path).read_bytes() == ini_before
    panel.accept.assert_not_called()


def test_first_settings_save_requires_the_originally_empty_destination(tmp_path):
    project = Project.load(tmp_path / "new")
    assert not project.manifest_path.exists()
    baseline = trigger_baseline(project)
    project.manifest_path.write_bytes(b'{"name":"Another project"}')
    with pytest.raises(ValueError, match="created after Settings opened"):
        save_project_settings(project, baseline, preprocessing=project.preprocessing)
    assert project.manifest_path.read_bytes() == b'{"name":"Another project"}'
    project.manifest_path.unlink()
    save_project_settings(project, baseline, preprocessing=project.preprocessing)
    assert Project.load(project.project_root).frequency_protocol == project.frequency_protocol


def test_absent_legacy_protocol_remains_absent_and_explicit_null_is_rejected(tmp_path):
    path = tmp_path / "project.json"
    path.write_text("{}", encoding="utf-8")
    project = Project.load(tmp_path)
    baseline = trigger_baseline(project)
    path.write_text('{"frequency_protocol":null}', encoding="utf-8")
    with pytest.raises(ValueError, match="Reopen Settings"):
        save_project_settings(project, baseline, preprocessing=project.preprocessing)
    assert path.read_bytes() == b'{"frequency_protocol":null}'
    path.write_text("{}", encoding="utf-8")
    save_project_settings(project, baseline, preprocessing=project.preprocessing)
    assert "frequency_protocol" not in Project.load(tmp_path).manifest


def test_unchanged_historical_maps_convert_with_exact_source_backup(tmp_path):
    from Main_App.projects import TriggerMapDraft, migrate_legacy_trigger_maps
    from Main_App.projects.frequency_protocol import LEGACY_FREQUENCY_PROTOCOL_VERSION

    panel, _ = _panel(tmp_path)
    project = panel.project
    project.participants = {"P1": {"raw_file": project.input_folder / "p1.bdf"}}
    project.update_frequency_protocol(panel._validated_project_protocol())
    project.save()
    document = json.loads(project.manifest_path.read_bytes())
    document["frequency_protocol"]["version"] = LEGACY_FREQUENCY_PROTOCOL_VERSION
    document["event_map"] = {"Angry": "0011"}
    project.manifest_path.write_text(json.dumps(document), encoding="utf-8")
    project = Project.load(project.project_root)
    assert project.event_map == {"Angry": 11}

    home_candidate = TriggerMapDraft.from_project(project).apply_to_manifest(document)
    maps = migrate_legacy_trigger_maps(project)
    save_project_settings(project, trigger_baseline(project),
                          protocol=project.frequency_protocol.with_condition_trigger_maps(maps))
    reopened = Project.load(project.project_root)
    assert reopened.frequency_protocol.condition_trigger_maps == maps
    assert reopened.manifest["tools"]["trigger_map_migration"] == {
        "legacy_event_map": document["event_map"], "legacy_protocol": document["frequency_protocol"],
    }
    assert reopened.manifest["tools"]["trigger_map_migration"] == home_candidate["tools"]["trigger_map_migration"]


@pytest.mark.parametrize("loaded,new", [("0011", "0012"), ("0011", 12), (11.5, 11.5), ("invalid", "invalid")])
def test_changed_or_lossy_historical_assignments_block_save(tmp_path, loaded, new):
    path = tmp_path / "project.json"
    path.write_text(json.dumps({"event_map": {"A": loaded}}), encoding="utf-8")
    project = Project.load(tmp_path)
    baseline = trigger_baseline(project)
    proposed = json.dumps({"event_map": {"A": new}})
    path.write_text(proposed, encoding="utf-8")
    with pytest.raises(ValueError, match="Reopen Settings|invalid trigger codes"):
        save_project_settings(project, baseline, preprocessing=project.preprocessing)
    assert path.read_text(encoding="utf-8") == proposed


@pytest.mark.parametrize("damage,message", [
    ({"event_map": {"Angry": True}}, "invalid trigger codes"),
    ({"tools": None}, "Project tools metadata must be an object"),
    ({"tools": []}, "Project tools metadata must be an object"),
    ({"tools": {"trigger_map_migration": []}}, "Trigger-map migration metadata must be an object"),
    ({"tools": {"trigger_map_migration": None}}, "Trigger-map migration metadata must be an object"),
])
def test_migration_rejects_damaged_metadata_and_boolean_aliases(tmp_path, damage, message):
    from Main_App.projects import TriggerMapDraft, migrate_legacy_trigger_maps

    panel, _ = _panel(tmp_path)
    project = panel.project
    project.event_map = {"Angry": 1}
    project.participants = {"P1": {"raw_file": project.input_folder / "p1.bdf"}}
    project.update_frequency_protocol(panel._validated_project_protocol())
    project.save()
    baseline = trigger_baseline(project)
    home_draft = TriggerMapDraft.from_project(project)
    protocol = project.frequency_protocol.with_condition_trigger_maps(migrate_legacy_trigger_maps(project))
    document = json.loads(project.manifest_path.read_bytes())
    document.update(damage)
    payload = json.dumps(document).encode()
    project.manifest_path.write_bytes(payload)
    before = copy.deepcopy(vars(project))

    with pytest.raises(ValueError, match=message):
        save_project_settings(project, baseline, protocol=protocol)
    with pytest.raises(ValueError, match=message):
        home_draft.apply_to_manifest(document)
    assert project.manifest_path.read_bytes() == payload
    assert vars(project) == before


def test_live_change_during_save_prompt_preserves_unpublished_edit(tmp_path):
    panel, messages = _panel(tmp_path)
    panel._harmonic_settings_changed = lambda _payload: True
    project = panel.project
    previous_disk = project.manifest_path.read_bytes()
    previous_ini = Path(panel.manager.ini_path).read_bytes()
    newer = panel._validated_project_protocol()

    def edit_live_project():
        project.update_frequency_protocol(newer)
        return True

    panel._ask_recalculate_harmonics_after_settings_change = edit_live_project
    panel._save()
    assert project.frequency_protocol == newer
    assert project.manifest_path.read_bytes() == previous_disk
    assert Path(panel.manager.ini_path).read_bytes() == previous_ini
    assert "Reopen Settings" in messages.warning.call_args.args[2]
    panel.accept.assert_not_called()


def test_failed_preference_setter_restores_config_after_project_commits(tmp_path, monkeypatch):
    panel, messages = _panel(tmp_path)
    previous = copy.deepcopy(panel.manager.config)
    previous_ini = Path(panel.manager.ini_path).read_bytes()
    monkeypatch.setattr(panel.manager, "set_beta_tools_enabled", Mock(side_effect=ValueError("bad preference")))
    panel._save()
    assert Project.load(panel.project.project_root).preprocessing["low_pass"] == 45
    assert panel.manager.config == previous
    assert Path(panel.manager.ini_path).read_bytes() == previous_ini
    assert "project settings were saved" in messages.critical.call_args.args[2]
    panel.accept.assert_not_called()


def test_application_only_save_preserves_ini_keys_and_project_save_leaves_defaults(tmp_path):
    manager = SettingsManager(str(tmp_path / "toolbox.ini"))
    preferences = dict(alpha="0.025", montage="biosemi64", roi_pairs=[("Audit", ["O1"])],
                       debug=True, beta_tools=True, appearance="Dark")
    defaults = dict(new_project_preprocessing_settings(), rejection_z=7, max_chan_idx_keep=63,
                    max_parallel_workers_override=2, manual_excluded_participants=["P01"],
                    line_noise_filter_enabled=False, line_noise_frequency_hz=50)
    save_application_preferences(manager, preprocessing=defaults, **preferences)
    save_application_preferences(manager, **dict(preferences, debug=False))

    saved = SettingsManager(manager.ini_path)
    for key, expected in {
        "reject_thresh": "7", "max_idx_keep": "63", "max_parallel_workers": "2",
        "manual_excluded_participants": '["P01"]', "line_noise_filter_enabled": "False",
        "line_noise_frequency_hz": "50", "harmonic_selection_profile": defaults["harmonic_selection_profile"],
    }.items():
        assert saved.get("preprocessing", key) == expected
    assert saved.get_roi_pairs() == [("Audit", ["O1"])]
    assert not saved.debug_enabled()
    assert saved.get_appearance_mode() == "Dark"


@pytest.mark.parametrize("existing_tools", [False, True])
def test_settings_map_conversion_retires_legacy_map_only_when_saved(tmp_path, existing_tools):
    from Main_App.projects import migrate_legacy_trigger_maps

    panel, _messages = _panel(tmp_path)
    project = panel.project
    project.event_map = {"Angry": 11}
    project.participants = {"P1": {"raw_file": project.input_folder / "p1.bdf"}}
    project.update_frequency_protocol(panel._validated_project_protocol())
    project.save()
    panel._trigger_protocol_baseline = trigger_baseline(project)
    if existing_tools:
        other = Project.load(project.project_root)
        other.manifest.setdefault("tools", {}).update({
            "review": {"keep": True}, "trigger_map_migration": {"source_note": "keep"},
        })
        other.save(updated_tool_namespaces=("review", "trigger_map_migration"))
    before = project.manifest_path.read_bytes()
    maps = migrate_legacy_trigger_maps(project)
    mapped_protocol = project.frequency_protocol.with_condition_trigger_maps(maps)
    panel._trigger_maps_payload = maps.to_manifest()
    panel._validated_project_protocol = lambda: mapped_protocol
    assert project.manifest_path.read_bytes() == before
    assert project.event_map == {"Angry": 11}
    panel._save()
    reopened = Project.load(project.project_root)
    assert reopened.event_map == {}
    assert reopened.frequency_protocol.condition_trigger_maps == maps
    assert reopened.manifest["tools"]["trigger_map_migration"]["legacy_event_map"] == {"Angry": 11}
    if existing_tools:
        assert reopened.manifest["tools"]["review"] == {"keep": True}
        assert reopened.manifest["tools"]["trigger_map_migration"]["source_note"] == "keep"


@pytest.mark.parametrize("error_type", [OSError, ValueError])
@pytest.mark.parametrize("recalculate", [False, True])
def test_failed_project_save_restores_live_state_without_retry(
    tmp_path, monkeypatch, error_type, recalculate,
):
    panel, messages = _panel(tmp_path)
    panel._harmonic_settings_changed = lambda _payload: recalculate
    project = panel.project
    previous_project = copy.deepcopy(vars(project))
    previous_config = copy.deepcopy(panel.manager.config)
    previous_cache = copy.deepcopy(panel._project_cache)
    manifest_path = project.project_root / "project.json"
    previous_bytes = manifest_path.read_bytes()
    ini_bytes = Path(panel.manager.ini_path).read_bytes()
    write = Mock(side_effect=error_type("Synthetic persistence failure"))
    with monkeypatch.context() as failure:
        failure.setattr(project_module, "_write_manifest_if_changed", write)
        panel._save()

    assert vars(project) == previous_project
    assert panel.manager.config == previous_config
    assert panel._project_cache == previous_cache
    assert manifest_path.read_bytes() == previous_bytes
    assert Path(panel.manager.ini_path).read_bytes() == ini_bytes
    assert write.call_count == 1
    assert not hasattr(panel, "_harmonic_settings_rollback")
    panel.accept.assert_not_called()
    panel._sync_electrode_geometry_controls.assert_not_called()
    panel._refresh_roi_consumers.assert_not_called()
    message = messages.warning if error_type is ValueError else messages.critical
    assert message.call_args.args[1] == (
        "Invalid Settings" if error_type is ValueError else "Save Error"
    )

    # A subsequent successful save must still commit the same retained draft.
    panel._harmonic_settings_changed = lambda _payload: False
    panel._save()
    assert Project.load(project.project_root).preprocessing["low_pass"] == 45.0
    assert project.frequency_protocol.is_ready
    assert panel.manager.get("analysis", "alpha") == "0.025"
    panel.accept.assert_called_once()


@pytest.mark.parametrize("changed_setting", [
    "raw_signal_screening_enabled", "interpolation_burden_review_enabled",
])
def test_failed_application_save_marks_committed_qc_changes_stale(
    tmp_path, monkeypatch, changed_setting,
):
    panel, messages = _panel(tmp_path)
    previous_config = copy.deepcopy(panel.manager.config)
    settings = panel.project.experimental_qc_settings
    changed = replace(settings, **{changed_setting: not getattr(settings, changed_setting)})
    panel._validated_experimental_qc_settings = lambda: changed
    monkeypatch.setattr(
        panel.manager, "save", Mock(side_effect=OSError("Synthetic application write failure")),
    )
    assert not is_frequency_domain_output_stale(panel.project.project_root)

    panel._save()

    committed = Project.load(panel.project.project_root)
    assert committed.experimental_qc_settings == changed
    assert panel.manager.config == previous_config
    assert is_frequency_domain_output_stale(panel.project.project_root)
    assert "Synthetic application write failure" in messages.critical.call_args.args[2]
    panel.accept.assert_not_called()


@pytest.mark.parametrize("protocol_changed", [False, True])
def test_failed_application_save_invalidates_only_committed_frequency_inputs(
    tmp_path, monkeypatch, protocol_changed,
):
    panel, messages = _panel(tmp_path)
    previous_config = copy.deepcopy(panel.manager.config)
    previous_protocol = panel.project.frequency_protocol
    panel._validated_preproc_payload = lambda: dict(panel.project.preprocessing)
    panel._protocol_save_requested = lambda: protocol_changed
    # The ROI draft changes the frequency signature, but remains application
    # state and must be rolled back when its settings file cannot be written.
    assert panel.roi_editor.get_pairs() != panel.manager.get_roi_pairs()
    panel._frequency_analysis_changes = lambda: (True, protocol_changed)
    monkeypatch.setattr(
        panel.manager, "save", Mock(side_effect=OSError("Synthetic application write failure")),
    )
    assert not is_frequency_domain_output_stale(panel.project.project_root)

    panel._save()

    assert panel.manager.config == previous_config
    committed = Project.load(panel.project.project_root)
    assert (committed.frequency_protocol != previous_protocol) is protocol_changed
    assert is_frequency_domain_output_stale(panel.project.project_root) is protocol_changed
    assert "Synthetic application write failure" in messages.critical.call_args.args[2]
    panel.accept.assert_not_called()


@pytest.mark.parametrize("using_project", [False, True])
@pytest.mark.parametrize("recalculate", [False, True])
def test_failed_application_save_restores_config_and_retains_committed_project(
    tmp_path, monkeypatch, using_project, recalculate,
):
    panel, messages = _panel(tmp_path)
    project = panel.project
    if not using_project:
        panel.project = None
        panel._protocol_save_requested = lambda: False
    panel._harmonic_settings_changed = lambda _payload: (
        using_project and recalculate
    )
    panel.appearance_mode_combo.currentText.return_value = "Dark"
    previous_config = copy.deepcopy(panel.manager.config)
    ini_bytes = Path(panel.manager.ini_path).read_bytes()
    save = Mock(side_effect=OSError("Synthetic application write failure"))
    with monkeypatch.context() as failure:
        failure.setattr(panel.manager, "save", save)
        panel._save()

    assert panel.manager.config == previous_config
    assert Path(panel.manager.ini_path).read_bytes() == ini_bytes
    assert save.call_count == 1
    assert not hasattr(panel, "_harmonic_settings_rollback")
    panel.accept.assert_not_called()
    panel._apply_saved_appearance.assert_not_called()
    assert panel.manager.get_appearance_mode() == "Auto"
    panel._refresh_roi_consumers.assert_not_called()
    assert messages.critical.call_args.args[1] == "Save Error"
    if using_project:
        committed = Project.load(project.project_root)
        assert project.preprocessing == committed.preprocessing
        assert panel._project_cache == committed.preprocessing
        assert project.preprocessing["low_pass"] == 45.0
        assert project.frequency_protocol.is_ready
        assert "project settings were saved" in messages.critical.call_args.args[2]
        if recalculate:
            panel._mark_harmonic_derivatives_stale.assert_called_once()

    panel._harmonic_settings_changed = lambda _payload: False
    panel._save()
    assert panel.manager.get("analysis", "alpha") == "0.025"
    assert SettingsManager(panel.manager.ini_path).get_appearance_mode() == "Dark"
    panel._apply_saved_appearance.assert_called_once_with("Auto")
    panel.accept.assert_called_once()


def test_cancelled_harmonic_save_reapplies_previous_persisted_appearance(tmp_path):
    panel, _ = _panel(tmp_path)
    panel._capture_harmonic_settings_rollback()
    panel.roi_editor.set_pairs = Mock()
    panel.manager.set_appearance_mode("Dark")
    panel.manager.save()

    panel._restore_harmonic_settings_after_cancel()

    assert SettingsManager(panel.manager.ini_path).get_appearance_mode() == "Auto"
    panel._apply_saved_appearance.assert_called_once_with("Dark")


def test_save_observes_processed_outputs_once_and_refreshes_on_next_save(tmp_path):
    panel, messages = _panel(tmp_path)
    panel._project_has_processed_outputs = Mock(side_effect=[False, True])
    panel._harmonic_settings_changed = lambda _payload: True
    panel._frequency_analysis_changes = lambda: (True, True)
    settings = panel.project.experimental_qc_settings
    panel._validated_experimental_qc_settings = lambda: replace(
        settings, raw_signal_screening_enabled=not settings.raw_signal_screening_enabled,
    )
    panel._ask_recalculate_harmonics_after_settings_change = Mock()

    panel._save()
    assert panel._project_has_processed_outputs.call_count == 1
    assert panel.accept.call_count == 1
    messages.warning.assert_not_called()
    panel._mark_harmonic_derivatives_stale.assert_not_called()
    assert not is_frequency_domain_output_stale(panel.project.project_root)

    panel._save()
    assert panel._project_has_processed_outputs.call_count == 2
    assert panel.accept.call_count == 2
    assert messages.warning.call_args.args[1] == "Project Reprocessing Required"
    panel._mark_harmonic_derivatives_stale.assert_called_once()
    panel._ask_recalculate_harmonics_after_settings_change.assert_not_called()
    assert is_frequency_domain_output_stale(panel.project.project_root)


def test_unrelated_save_skips_ledger_and_required_check_still_fails_before_writes(tmp_path):
    from Main_App.processing.processing_ledger import ledger_path, load_ledger

    panel, _ = _panel(tmp_path)
    path = ledger_path(panel.project.project_root)
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"\xff")
    panel._project_has_processed_outputs = Mock(side_effect=lambda: load_ledger(panel.project.project_root))
    panel.appearance_mode_combo.currentText.return_value = "Dark"
    panel._save()
    panel._project_has_processed_outputs.assert_not_called()
    assert SettingsManager(panel.manager.ini_path).get_appearance_mode() == "Dark"
    before = panel.project.manifest_path.read_bytes(), Path(panel.manager.ini_path).read_bytes()

    panel._harmonic_settings_changed = lambda _payload: True
    panel._ask_recalculate_harmonics_after_settings_change = Mock()
    with pytest.raises(UnicodeDecodeError):
        panel._save()
    panel._project_has_processed_outputs.assert_called_once()
    panel._ask_recalculate_harmonics_after_settings_change.assert_not_called()
    assert (panel.project.manifest_path.read_bytes(), Path(panel.manager.ini_path).read_bytes()) == before


def test_protocol_changed_during_recalculation_prompt_cannot_be_overwritten(tmp_path):
    panel, messages = _panel(tmp_path)
    panel._harmonic_settings_changed = lambda _payload: True
    external = Project.load(panel.project.project_root)
    external.update_frequency_protocol(FrequencyProtocol.from_recurrence(
        6, 5, expected_analyzed_oddball_cycles=120, expected_analyzed_oddball_cycles_source="manual",
    ))
    original_ini = Path(panel.manager.ini_path).read_bytes()

    def change_on_disk_while_prompt_is_open():
        external.save()
        return True

    panel._ask_recalculate_harmonics_after_settings_change = change_on_disk_while_prompt_is_open
    panel._save()

    assert Project.load(panel.project.project_root).frequency_protocol == external.frequency_protocol
    assert Path(panel.manager.ini_path).read_bytes() == original_ini
    assert messages.warning.call_args.args[1] == "Invalid Settings"
    assert "Reopen Settings" in messages.warning.call_args.args[2]
    panel.accept.assert_not_called()
