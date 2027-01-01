from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import Main_App.processing.processing_ledger as processing_ledger_module
from Main_App.processing import ledger_store
from Main_App.Shared.post_process import _create_output_subfolder
from Main_App.io.eeg_geometry import BIOSEMI64_CHANNELS, biosemi64_geometry_identity
from Main_App.processing.processing_controller import RawFileInfo
from Main_App.processing.processing_ledger import (
    PROCESSING_FINGERPRINT_VERSION,
    SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT,
    build_processing_fingerprint,
    carry_forward_pre_qc_completed_states,
    classify_processing_inputs,
    clean_downstream_outputs_for_reprocess_all,
    clean_managed_excel_root,
    clean_participant_outputs,
    output_group_folder_by_file,
    record_processing_results,
    refresh_skipped_ledger_fingerprints,
    save_ledger,
    with_processing_choice,
)
from Main_App.projects.frequency_protocol import (
    EXPECTED_CYCLES_SOURCE_MANUAL,
    ODDBALL_MARKER_SOURCE_MANUAL,
    FrequencyProtocol,
)
from Main_App.projects.grouping import GroupConfigurationError
from Main_App.projects.project import Project
from Main_App.workers import process_runner


def test_complete_condition_outputs_need_no_label_path_lookups(tmp_path, monkeypatch):
    paths = (tmp_path / "A" / "output.xlsx", tmp_path / "B" / "output.xlsx")
    plan = SimpleNamespace(condition_labels=("Condition A", "Condition B"))
    state = SimpleNamespace(expected_outputs=paths)
    original_resolve = Path.resolve
    resolves = []

    def counted_resolve(path, *args, **kwargs):
        resolves.append(path)
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", counted_resolve)
    labels = processing_ledger_module._condition_labels_for_missing_outputs
    assert labels(plan, state, []) == []
    assert resolves == []
    assert labels(plan, state, [paths[1]]) == ["Condition B"]


def _project_with_raw(tmp_path, *, preprocessing=None):
    manifest = (
        {"preprocessing": dict(preprocessing)}
        if preprocessing is not None
        else None
    )
    project = Project.load(tmp_path / "project", manifest=manifest)
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    raw_file = raw_dir / "P01.bdf"
    raw_file.write_bytes(b"raw")
    project.input_folder = raw_dir
    project.event_map = {"Condition A": 1}
    project.save()
    return project, RawFileInfo(raw_file.resolve(), "P01")


def _add_raw_file(raw_dir: Path, participant_id: str) -> RawFileInfo:
    raw_file = raw_dir / f"{participant_id}.bdf"
    raw_file.write_bytes(b"raw")
    return RawFileInfo(raw_file.resolve(), participant_id)


def test_cancel_input_check_stops_before_reading_the_next_recording(tmp_path, monkeypatch):
    from concurrent.futures import CancelledError
    from threading import Event

    project, first = _project_with_raw(tmp_path)
    second = _add_raw_file(first.path.parent, "P02")
    cancel_event = Event()
    original = processing_ledger_module.raw_file_metadata
    reads = []

    def read_and_cancel(path):
        reads.append(path)
        cancel_event.set()
        return original(path)

    monkeypatch.setattr(processing_ledger_module, "raw_file_metadata", read_and_cancel)
    with pytest.raises(CancelledError):
        classify_processing_inputs(project, [first, second], _settings(), project.event_map, cancel_event=cancel_event)
    assert reads == [first.path]


def _settings() -> dict[str, object]:
    return {
        "high_pass": 0.1,
        "low_pass": 50.0,
        "downsample": 256,
        "base_freq": 6.0,
        "oddball_freq": 1.2,
        "bca_upper_limit": 14.4,
    }


@pytest.mark.parametrize("field", ["raw_signal_screening_enabled", "kurtosis_screening_enabled"])
def test_legacy_enabled_screen_keeps_fingerprint_and_disabled_changes_it(tmp_path, field):
    project, _info = _project_with_raw(tmp_path)
    settings = _settings()
    baseline = build_processing_fingerprint(project, settings, project.event_map)
    assert build_processing_fingerprint(project, {**settings, field: True}, project.event_map) == baseline
    assert build_processing_fingerprint(project, {**settings, field: False}, project.event_map) != baseline


@pytest.mark.parametrize("status", ["ok", "excluded"])
def test_ledger_records_worker_admission_separately_from_processing_fingerprint(tmp_path, status):
    from Main_App.io.recording_sources import recording_content_identity, source_hashes_by_file
    from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY, studio_source_path_key
    from tests.test_brain_products_reader import _write_bvcdf

    project, original = _project_with_raw(tmp_path)
    source, _ = _write_bvcdf(original.path.parent)
    info = RawFileInfo(source.resolve(), "P01")
    hashes = source_hashes_by_file(recording_content_identity(source))
    settings = {**_settings(), STUDIO_SOURCE_APPROVALS_KEY: {studio_source_path_key(source): hashes}}
    assert build_processing_fingerprint(project, settings, project.event_map) == build_processing_fingerprint(
        project, _settings(), project.event_map,
    )
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    _write_expected_outputs(plan)
    result = {"file": str(source), "status": status, "source_sha256_by_file": hashes,
              "geometry": biosemi64_geometry_identity()}
    if status == "excluded":
        result.update(reason="raw_channel_qc_failure", stage="raw_qc")
    record_processing_results(project, plan, [result], run_mode="Batch", user_choice="incremental", cancelled=False)
    entry = processing_ledger_module.load_ledger(project.project_root)["entries"]["P01"]
    assert entry["status"] == ("completed" if status == "ok" else "excluded")
    assert entry["source_sha256_by_file"] == hashes
    assert "source_sha256_by_file" not in processing_ledger_module.raw_file_metadata(source)


def test_all_studio_conditions_excluded_before_admission_can_be_restored(tmp_path):
    from tests.test_brain_products_reader import _write_bvcdf

    project, original = _project_with_raw(tmp_path)
    path, _ = _write_bvcdf(original.path.parent)
    info = RawFileInfo(path.resolve(), "P01")
    # Even a legacy match without reviewed digests can record an explicit no-data decision.
    project.manifest.setdefault("tools", {})["studio_cohort"] = {
        "raw_folder": str(path.parent), "versions": {"v1": {}},
        "visits": {"first": {"decision": "matched", "raw_file": path.name, "protocol_version_id": "v1"}},
    }
    excluded = {**_settings(), "manual_excluded_participant_conditions": {"P01": ["Condition A"]}}
    plan = classify_processing_inputs(project, [info], excluded, project.event_map)
    record_processing_results(
        project, plan, [{"file": str(path), "status": "excluded", "stage": "condition_scope",
                         "reason": "all_conditions_excluded_from_analysis"}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    entry = processing_ledger_module.load_ledger(project.project_root)["entries"]["P01"]
    assert entry["status"] == "excluded" and "source_sha256_by_file" not in entry
    kept = classify_processing_inputs(project, [info], excluded, project.event_map)
    assert kept.states[0].status == "excluded" and not kept.incremental_files
    restored = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert restored.states[0].status == "changed_settings" and restored.incremental_files == (info.path,)
    assert carry_forward_pre_qc_completed_states(project, kept, restored) == restored


def test_processing_persists_per_recording_screen_settings_and_requires_rerun_after_change(tmp_path):
    from dataclasses import replace

    project, info = _project_with_raw(tmp_path)
    settings = {
        **_settings(), "raw_signal_screening_enabled": False,
        "kurtosis_screening_enabled": False, "raw_spectral_screening": {"enabled": False},
    }
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    plan = with_processing_choice(plan, "incremental")
    _write_expected_outputs(plan)
    record_processing_results(
        project, plan, [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    ledger = processing_ledger_module.load_ledger(project.project_root)
    assert ledger["entries"]["P01"]["preprocessing_qc_settings"] == {
        "raw_signal_screening_enabled": False, "kurtosis_screening_enabled": False,
        "raw_spectral_screening_enabled": False,
    }
    processing_ledger_module.require_current_preprocessing_qc_settings(project.project_root)
    project.experimental_qc_settings = replace(project.experimental_qc_settings, kurtosis_screening_enabled=True)
    project.save()
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError, match="Run Processing"):
        processing_ledger_module.require_current_preprocessing_qc_settings(project.project_root)


@pytest.mark.parametrize("status", ["completed", "excluded"])
@pytest.mark.parametrize("field", ["raw_signal_screening_enabled", "kurtosis_screening_enabled", "raw_spectral_screening_enabled"])
def test_preprocessing_guard_checks_every_recording_and_screen(tmp_path, status, field):
    project, _info = _project_with_raw(tmp_path)
    current = {"raw_signal_screening_enabled": False, "kurtosis_screening_enabled": False,
               "raw_spectral_screening_enabled": False}
    stale = {**current, field: True}
    ledger = {"entries": {
        "P01": {"status": "completed", "preprocessing_qc_settings": current},
        "P02": {"status": status, "preprocessing_qc_settings": stale},
    }}
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError, match="P02"):
        processing_ledger_module.require_current_preprocessing_qc_settings(project.project_root, ledger)


@pytest.mark.parametrize("repeated_session", [False, True])
@pytest.mark.parametrize("status", ["completed", "excluded"])
def test_preprocessing_guard_ignores_removed_sources_but_checks_registered_sources(tmp_path, repeated_session, status):
    root = tmp_path / "project"
    root.mkdir()
    manifest = {
        "experimental_qc": {"raw_signal_screening_enabled": False},
        "groups": {"control": {"label": "Control", "raw_input_folder": "raw"}},
        "participants": {"P01": {"group_id": "control"}},
    }
    identity = "P01"
    if repeated_session:
        identity = "rec_p01"
        manifest.update({
            "sessions": {"visit1": {"label": "Visit 1", "visit_index": 1}},
            "recording_sources": {"source1": {
                "group_id": "control", "session_id": "visit1", "raw_input_folder": "raw",
            }},
            "recordings": {identity: {
                "participant_id": "P01", "session_id": "visit1", "source_id": "source1", "raw_file": "raw/P01.bdf",
            }},
        })
    (root / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
    current = {"raw_signal_screening_enabled": False, "kurtosis_screening_enabled": True,
               "raw_spectral_screening_enabled": True}
    ledger = {"entries": {
        identity: {"status": status, "preprocessing_qc_settings": current},
        "removed_source": {"status": "completed"},
    }}
    processing_ledger_module.require_current_preprocessing_qc_settings(root, ledger)
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError, match="removed_source"):
        processing_ledger_module.require_current_preprocessing_qc_settings(
            root, ledger, required_processing_ids=("REMOVED_SOURCE",),
        )
    ledger["entries"]["removed_source"]["preprocessing_qc_settings"] = current
    ledger["entries"][identity].pop("preprocessing_qc_settings")
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError, match=identity):
        processing_ledger_module.require_current_preprocessing_qc_settings(
            root, ledger, required_processing_ids=("removed_source",),
        )


@pytest.mark.parametrize("exclusion", [
    "manual_participant", "manual_recording", "participant_conditions", "recording_conditions",
    "frequency_participant", "frequency_recording",
    "manual_participant_exclusion", "manual_recording_exclusion", "recording_not_started",
])
def test_preprocessing_guard_does_not_require_processing_for_explicit_exclusions(tmp_path, exclusion):
    project, _info = _project_with_raw(tmp_path)
    manifest = json.loads((project.project_root / "project.json").read_text(encoding="utf-8"))
    entry = {"status": "completed", "participant_id": "P01", "recording_id": "rec_p01"}
    if exclusion in {"manual_participant", "manual_recording"}:
        key, value = ("participants", "p01") if exclusion == "manual_participant" else ("recordings", "REC_P01")
        manifest["preprocessing"][f"manual_excluded_{key}"] = [value]
    elif exclusion in {"participant_conditions", "recording_conditions"}:
        key, value = ("participant", "p01") if exclusion == "participant_conditions" else ("recording", "REC_P01")
        manifest["preprocessing"][f"manual_excluded_{key}_conditions"] = {value: ["condition a"]}
    elif exclusion.startswith("frequency_"):
        key, value = ("participant", "p01") if exclusion == "frequency_participant" else ("recording", "REC_P01")
        manifest.setdefault("tools", {})["frequency_domain_qc"] = {
            f"manual_{key}_exclusions": [{f"{key}_id": value}],
        }
    else:
        entry.update(status="excluded", exclusion_reason=exclusion)
    (project.project_root / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
    processing_ledger_module.require_current_preprocessing_qc_settings(project.project_root, {"entries": {"P01": entry}})


def test_preprocessing_guard_still_checks_sources_with_some_retained_conditions(tmp_path):
    project, _info = _project_with_raw(tmp_path)
    project.event_map = {"Condition A": 1, "Condition B": 2}
    project.preprocessing["manual_excluded_participant_conditions"] = {"P01": ["Condition A"]}
    project.save()
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError, match="P01"):
        processing_ledger_module.require_current_preprocessing_qc_settings(
            project.project_root, {"entries": {"P01": {"status": "completed"}}},
        )


@pytest.mark.parametrize("manifest", [[], None])
def test_preprocessing_guard_rejects_non_object_manifest(tmp_path, manifest):
    (tmp_path / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError, match="Project settings are invalid"):
        processing_ledger_module.require_current_preprocessing_qc_settings(tmp_path)


def test_legacy_screen_guard_accepts_enabled_defaults_and_bound_spectral_snapshot(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    manifest = root / "project.json"
    manifest.write_text("{}", encoding="utf-8")
    entry = {"status": "completed", "processing_fingerprint": "legacy-fingerprint",
             "raw_file": str(tmp_path / "P01.bdf"), "raw_size": 8, "raw_mtime_ns": 17}
    ledger = {"entries": {"P01": entry}}
    processing_ledger_module.require_current_preprocessing_qc_settings(root, ledger)
    manifest.write_text(json.dumps({"experimental_qc": {"raw_spectral_screening": {"enabled": False}}}), encoding="utf-8")
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError):
        processing_ledger_module.require_current_preprocessing_qc_settings(root, ledger)
    state = root / ".fpvs_processing"
    state.mkdir()
    snapshot = {
        "version": "condition_interpolation_run_snapshot_v1", "project_root": str(root.resolve()),
        "processing_fingerprint": "legacy-fingerprint",
        "settings": {"raw_spectral_screening": {"enabled": False}},
        "records": [{"processing_id": "P01", "raw_file_identity": {
            key: entry[key] for key in ("raw_file", "raw_size", "raw_mtime_ns")
        }}],
    }
    (state / "condition_interpolation_run.json").write_text(json.dumps(snapshot), encoding="utf-8")
    processing_ledger_module.require_current_preprocessing_qc_settings(root, ledger)
    entry["raw_size"] = 9
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError):
        processing_ledger_module.require_current_preprocessing_qc_settings(root, ledger)


def test_save_ledger_retries_transient_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actual_replace = ledger_store.os.replace
    attempts: list[tuple[object, object]] = []
    delays: list[float] = []

    def _replace_after_two_locks(source: object, target: object) -> None:
        attempts.append((source, target))
        if len(attempts) <= 2:
            raise PermissionError("transient scanner lock")
        actual_replace(source, target)

    monkeypatch.setattr(ledger_store.os, "replace", _replace_after_two_locks)
    monkeypatch.setattr(ledger_store.time, "sleep", delays.append)

    save_ledger(tmp_path, {"schema_version": 1, "entries": {"P01": {}}})

    ledger = json.loads(
        (tmp_path / ".fpvs_processing" / "processing_ledger.json").read_text(
            encoding="utf-8"
        )
    )
    assert ledger["entries"] == {"P01": {}}
    assert len(attempts) == 3
    assert delays == [0.01, 0.02]


def test_save_ledger_reraises_persistent_permission_error_without_replacing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    save_ledger(tmp_path, {"schema_version": 1, "entries": {"before": {}}})
    path = tmp_path / ".fpvs_processing" / "processing_ledger.json"
    original = path.read_text(encoding="utf-8")
    attempts = 0
    delays: list[float] = []

    def _deny_replace(_source: object, _target: object) -> None:
        nonlocal attempts
        attempts += 1
        raise PermissionError("persistent scanner lock")

    monkeypatch.setattr(ledger_store.os, "replace", _deny_replace)
    monkeypatch.setattr(ledger_store.time, "sleep", delays.append)

    with pytest.raises(PermissionError, match="persistent scanner lock"):
        save_ledger(tmp_path, {"schema_version": 1, "entries": {"after": {}}})

    assert attempts == 6
    assert delays == [0.01, 0.02, 0.05, 0.1, 0.1]
    assert path.read_text(encoding="utf-8") == original


def test_detector_choice_provenance_does_not_change_processing_fingerprint(
    tmp_path,
) -> None:
    project, _info = _project_with_raw(tmp_path)
    settings = _settings()
    original = build_processing_fingerprint(project, settings, project.event_map)

    project.preprocessing = {
        **project.preprocessing,
        "removed_electrode_detection_choice_source": "user_confirmed",
    }
    settings_with_provenance = {
        **settings,
        "removed_electrode_detection_choice_schema_version": "1.0.0",
        "removed_electrode_detection_choice_status": "ready",
        "removed_electrode_detection_choice_source": "user_confirmed",
    }

    assert (
        build_processing_fingerprint(
            project,
            settings_with_provenance,
            project.event_map,
        )
        == original
    )


def test_ram_preload_storage_mode_does_not_change_processing_fingerprint(tmp_path) -> None:
    project, _info = _project_with_raw(tmp_path)
    settings = _settings()
    disk_fingerprint = build_processing_fingerprint(project, settings, project.event_map)

    project.preprocessing = {**project.preprocessing, "experimental_ram_preload": True}
    ram_fingerprint = build_processing_fingerprint(
        project,
        {**settings, "experimental_ram_preload": True},
        project.event_map,
    )

    assert ram_fingerprint == disk_fingerprint


def test_experimental_auto_all_kurtosis_changes_processing_fingerprint(tmp_path) -> None:
    project, _info = _project_with_raw(tmp_path)
    settings = {**_settings(), "kurtosis_auto_interpolate_all": False}
    manual = build_processing_fingerprint(project, settings, project.event_map)
    automatic = build_processing_fingerprint(project, {**settings, "kurtosis_auto_interpolate_all": True}, project.event_map)
    assert automatic != manual


def test_kurtosis_review_default_does_not_invalidate_completed_processing(tmp_path) -> None:
    project, _info = _project_with_raw(tmp_path)
    settings = _settings()
    original = build_processing_fingerprint(project, settings, project.event_map)
    project.update_experimental_qc_settings(
        project.experimental_qc_settings.with_kurtosis_review_auto_interpolate_extreme(False)
    )
    project.save()
    reopened = Project.load(project.project_root)

    assert reopened.experimental_qc_settings.kurtosis_review_auto_interpolate_extreme is False
    assert build_processing_fingerprint(reopened, settings, reopened.event_map) == original


def test_classification_fingerprint_uses_canonical_limit_when_alias_is_none(
    tmp_path,
) -> None:
    project, info = _project_with_raw(tmp_path)
    reduced_settings = {
        **_settings(),
        "max_idx_keep": None,
        "max_chan_idx_keep": 16,
    }

    reduced_plan = classify_processing_inputs(
        project,
        [info],
        reduced_settings,
        project.event_map,
    )
    full_plan = classify_processing_inputs(
        project,
        [info],
        {
            **_settings(),
            "max_idx_keep": None,
            "max_chan_idx_keep": 64,
        },
        project.event_map,
    )

    assert reduced_plan.geometry_identity == biosemi64_geometry_identity(
        retained_channels=BIOSEMI64_CHANNELS[:16]
    )
    assert reduced_plan.fingerprint == build_processing_fingerprint(
        project,
        reduced_settings,
        project.event_map,
    )
    assert reduced_plan.fingerprint != full_plan.fingerprint


@pytest.mark.parametrize("invalid_limit", [True, 0, 65, 2.5, "invalid"])
def test_processing_fingerprint_rejects_invalid_channel_limit(
    tmp_path,
    invalid_limit,
) -> None:
    project, _info = _project_with_raw(tmp_path)

    with pytest.raises(ValueError, match="integer from 1 through 64"):
        build_processing_fingerprint(
            project,
            {
                **_settings(),
                "max_idx_keep": invalid_limit,
                "max_chan_idx_keep": 16,
            },
            project.event_map,
        )


@pytest.mark.parametrize(
    ("epoch_start", "epoch_end"),
    [(-1.0, 125.0), (-0.5, 95.0)],
)
def test_removed_runtime_epoch_window_preserves_existing_fingerprint(
    tmp_path: Path,
    epoch_start: float,
    epoch_end: float,
) -> None:
    project, _raw_info = _project_with_raw(
        tmp_path,
        preprocessing={
            "epoch_start_s": epoch_start,
            "epoch_end_s": epoch_end,
        },
    )
    legacy_settings = {
        **_settings(),
        "epoch_start": epoch_start,
        "epoch_end": epoch_end,
    }
    legacy_project = SimpleNamespace(
        preprocessing={
            **project.preprocessing,
            "epoch_start_s": epoch_start,
            "epoch_start": epoch_start,
            "epoch_end_s": epoch_end,
            "epoch_end": epoch_end,
        },
        options=project.options,
        subfolders=project.subfolders,
        groups=project.groups,
        frequency_protocol=project.frequency_protocol,
    )

    legacy = build_processing_fingerprint(
        legacy_project,
        legacy_settings,
        project.event_map,
    )
    without_runtime_window = build_processing_fingerprint(
        project,
        _settings(),
        project.event_map,
    )

    assert without_runtime_window == legacy
    assert {
        "epoch_start_s",
        "epoch_start",
        "epoch_end_s",
        "epoch_end",
    }.isdisjoint(project.preprocessing)


@pytest.mark.parametrize(
    ("epoch_start", "epoch_end"),
    [(-1.0, 125.0), (-0.5, 95.0)],
)
def test_completed_legacy_epoch_window_entry_remains_reusable(
    tmp_path: Path,
    epoch_start: float,
    epoch_end: float,
) -> None:
    project, info = _project_with_raw(
        tmp_path,
        preprocessing={
            "epoch_start_s": epoch_start,
            "epoch_end_s": epoch_end,
        },
    )
    legacy_settings = {
        **_settings(),
        "epoch_start": epoch_start,
        "epoch_end": epoch_end,
    }
    initial_plan = classify_processing_inputs(
        project,
        [info],
        legacy_settings,
        project.event_map,
    )
    _write_expected_outputs(initial_plan)
    record_processing_results(
        project,
        initial_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )

    current_plan = classify_processing_inputs(
        project,
        [info],
        _settings(),
        project.event_map,
    )

    assert current_plan.completed_count == 1
    assert current_plan.incremental_files == ()
    assert current_plan.states[0].status == "completed"


def test_condition_exclusions_change_analyzed_interval_processing_fingerprint(
    tmp_path: Path,
) -> None:
    project, _raw_info = _project_with_raw(tmp_path)
    settings = _settings()
    baseline = build_processing_fingerprint(
        project,
        settings,
        project.event_map,
    )

    project.preprocessing["manual_excluded_participant_conditions"] = {
        "P01": ["Condition A"]
    }
    settings["manual_excluded_participant_conditions"] = {
        "P01": ["Condition A"]
    }

    participant_scoped = build_processing_fingerprint(
        project,
        settings,
        project.event_map,
    )
    assert participant_scoped != baseline

    project.recordings = {"P01__visit-1": {"participant_id": "P01"}}
    project.preprocessing["manual_excluded_recording_conditions"] = {
        "P01__visit-1": ["Condition A"]
    }
    settings["manual_excluded_recording_conditions"] = {
        "P01__visit-1": ["Condition A"]
    }
    assert (
        build_processing_fingerprint(project, settings, project.event_map)
        != participant_scoped
    )


def test_processing_fingerprint_uses_canonical_project_frequency_protocol(
    tmp_path: Path,
) -> None:
    project, _raw_info = _project_with_raw(tmp_path)
    settings = _settings()
    base = FrequencyProtocol.from_recurrence(
        6,
        5,
        expected_analyzed_oddball_cycles=120,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )

    project.frequency_protocol = base
    object_identity = build_processing_fingerprint(
        project,
        {**settings, "frequency_protocol": base},
        project.event_map,
    )
    manifest_identity = build_processing_fingerprint(
        project,
        {**settings, "frequency_protocol": base.to_manifest()},
        project.event_map,
    )
    assert manifest_identity == object_identity

    variants = (
        FrequencyProtocol.from_recurrence(
            3,
            5,
            expected_analyzed_oddball_cycles=120,
            expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
        ),
        FrequencyProtocol.from_recurrence(
            6,
            10,
            expected_analyzed_oddball_cycles=120,
            expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
        ),
        base.with_expected_cycles(100, source=EXPECTED_CYCLES_SOURCE_MANUAL),
        base.with_oddball_marker_code(56, source=ODDBALL_MARKER_SOURCE_MANUAL),
    )
    changed: set[str] = set()
    for variant in variants:
        project.frequency_protocol = variant
        changed.add(
            build_processing_fingerprint(
                project,
                {**settings, "frequency_protocol": variant.to_manifest()},
                project.event_map,
            )
        )
    assert object_identity not in changed
    assert len(changed) == len(variants)


def _write_expected_outputs(plan) -> None:
    for state in plan.states:
        for output_path in state.expected_outputs:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text("ok", encoding="utf-8")


@pytest.mark.parametrize("high,low,source_rate,message", [
    (.05, 50, None, "FIR high-pass"),
    (.1, 127.95, 256, "0.1 Hz transition"),
    (.1, 128, 256, "recording Nyquist"),
    (.1, 129, 512, "target Nyquist"),
])
def test_old_completed_fir_entries_require_usable_cutoffs(tmp_path, high, low, source_rate, message):
    project, info = _project_with_raw(tmp_path)
    settings = dict(_settings(), high_pass=high, low_pass=low)
    project.preprocessing.update(high_pass=high, low_pass=low)
    project.save()
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    _write_expected_outputs(plan)
    record_processing_results(
        project, plan, [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path),
                         "audit": {"source_analysis_span_plan": {"source_grid": {"sfreq_hz": source_rate}}}}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    state, = classify_processing_inputs(project, [info], settings, project.event_map).states
    assert state.status == "changed_settings" and message in state.reason
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError, match=message):
        processing_ledger_module.require_current_preprocessing_qc_settings(
            project.project_root, required_processing_ids=("P01",),
        )


def test_restored_file_timestamp_cannot_reuse_another_source_for_manual_repair(tmp_path):
    import os

    from Main_App.processing.interpolation_methods import MANUAL_INTERPOLATION_KEY, source_revision
    from Main_App.processing.preflight_qc import _preflight_file_identity
    from Main_App.processing.preprocessed_cache import preprocessed_cache_payload

    project, first = _project_with_raw(tmp_path)
    second = _add_raw_file(first.path.parent, "P02")
    review = {"channels": ["Oz"], "source_fingerprint": source_revision(first.path),
              "coordinates_fingerprint": "a" * 64}
    project.preprocessing[MANUAL_INTERPOLATION_KEY] = {"p01": review}
    project.save()
    project = Project.load(project.project_root)
    settings = {**_settings(), MANUAL_INTERPOLATION_KEY: project.preprocessing[MANUAL_INTERPOLATION_KEY]}
    files = [first, second]
    plan = classify_processing_inputs(project, files, settings, project.event_map)
    _write_expected_outputs(plan)
    record_processing_results(
        project, plan, [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}
                        for info in files],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    clean = classify_processing_inputs(project, files, settings, project.event_map)
    assert [state.status for state in clean.states] == ["completed", "completed"]
    stat = first.path.stat()
    first.path.write_bytes(b"new")
    os.utime(first.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert first.path.stat().st_mtime_ns == stat.st_mtime_ns
    assert first.path.stat().st_size == stat.st_size
    changed = classify_processing_inputs(project, files, settings, project.event_map)
    assert [state.status for state in changed.states] == ["changed_raw", "completed"]
    assert "electrode selection" in changed.states[0].reason
    with pytest.raises(ValueError, match="Review manual interpolation"):
        _preflight_file_identity(first.path, repair_review=review)
    with pytest.raises(ValueError, match="Review manual interpolation"):
        preprocessed_cache_payload(first.path, settings, mne_version="1.9.0")
    assert preprocessed_cache_payload(second.path, settings, mne_version="1.9.0")


@pytest.mark.parametrize("failure", ["missing", "corrupt"])
@pytest.mark.parametrize(
    "companion_key,sheet_name,label",
    [
        ("spectral_companion", "FullFFT Amplitude (uV)", "Spectral"),
        ("condition_companion", "BCA (uV)", "Condition metrics"),
    ],
)
def test_incremental_completion_requires_declared_companions(
    tmp_path, failure, companion_key, sheet_name, label,
):
    import pandas as pd

    from Main_App.Shared.post_process_excel import write_results_workbook

    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    output = plan.states[0].expected_outputs[0]
    output.parent.mkdir(parents=True, exist_ok=True)
    write = write_results_workbook(str(output), {
        sheet_name: pd.DataFrame({"Electrode": ["Oz"], "0.0000_Hz": [1.0]}),
    })
    record_processing_results(
        project, plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(),
          "file": str(info.path), "export_receipts": [{"workbook_write": write}]}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    ready = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert ready.states[0].status == "completed"
    companion = output.with_name(write[companion_key]["path"])
    if failure == "missing":
        companion.unlink()
    else:
        companion.write_bytes(b"corrupt")
    changed = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert changed.states[0].status == "missing_outputs"
    assert f"{label} companion" in changed.states[0].reason
    assert not processing_ledger_module._state_still_matches_ledger(project, ready.states[0])


def test_companion_cleanup_preserves_other_recordings_and_unrelated_npz(tmp_path):
    import pandas as pd

    from Main_App.Shared.post_process_excel import write_results_workbook

    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    output = plan.states[0].expected_outputs[0]
    output.parent.mkdir(parents=True, exist_ok=True)
    write = write_results_workbook(str(output), {
        "FullFFT Amplitude (uV)": pd.DataFrame({"Electrode": ["Oz"], "0.0000_Hz": [1.0]}),
    })
    companion = output.with_name(write["spectral_companion"]["path"])
    unrelated = output.with_name("manual-array.npz")
    unrelated.write_bytes(b"manual")
    other = output.with_name("P02_Condition A_Results.spectra." + "a" * 20 + ".npz")
    other.write_bytes(b"other recording")
    deleted = clean_participant_outputs(project, plan)
    assert set(deleted) == {output, companion}
    assert unrelated.exists() and other.exists()
    clean_managed_excel_root(project)
    assert unrelated.exists() and not other.exists()


@pytest.mark.parametrize("cleanup", ["participant", "all"])
@pytest.mark.parametrize("corrupt", [False, True])
@pytest.mark.parametrize("suffix", [".fpvs", ".xlsx"])
def test_metric_cleanup_selects_declared_artifacts_and_allows_repair(
    tmp_path, cleanup, corrupt, suffix,
):
    import pandas as pd

    from Main_App.io.condition_data import (
        condition_manifest_frame,
        write_condition_companion,
    )
    from Main_App.io.result_manifest import write_result_manifest

    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    output = plan.states[0].expected_outputs[0].with_suffix(suffix)
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor = write_condition_companion(output, {
        "BCA (uV)": pd.DataFrame({"Electrode": ["Oz"], "1.2000_Hz": [1.0]}),
    })
    if suffix == ".fpvs":
        write_result_manifest(
            output, sheet_names=descriptor["sheets"],
            spectral_companion=None, condition_companion=descriptor,
        )
    else:
        with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
            condition_manifest_frame(descriptor).to_excel(
                writer, sheet_name="Condition Data", index=False,
            )
    companion = output.with_name(descriptor["path"])
    if corrupt:
        companion.write_bytes(b"damaged data must not prevent reprocessing")
    orphan = output.with_name(f"{output.stem}.metrics.{'a' * 20}.npz")
    unrelated = output.with_name("manual-array.npz")
    other = output.with_name("P02_Condition A_Results.metrics." + "b" * 20 + ".npz")
    for path in (orphan, unrelated, other):
        path.write_bytes(b"not declared by a managed workbook")

    if cleanup == "participant":
        deleted = clean_participant_outputs(project, plan)
        assert set(deleted) == {output, companion}
    else:
        clean_managed_excel_root(project)

    assert not output.exists() and not companion.exists()
    assert all(path.exists() for path in (orphan, unrelated, other))


def _write_source_derivative_result(
    project: Project,
    participant_id: str,
    *,
    condition_id: str = "1",
    group_folder: str | None = None,
    relative_paths: bool = False,
) -> dict[str, object]:
    root = project.project_root / SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT
    condition_folder = root / "Condition A"
    manifest_folder = root / "manifests"
    if group_folder:
        condition_folder = condition_folder / group_folder
        manifest_folder = manifest_folder / group_folder
    fif_path = condition_folder / f"{participant_id}_{condition_id}_avg_raw.fif"
    sidecar_path = condition_folder / f"{participant_id}_{condition_id}_avg_raw.json"
    manifest_path = manifest_folder / f"{participant_id}.json"
    for path in (fif_path, sidecar_path, manifest_path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("source derivative", encoding="utf-8")

    def _stored_path(path: Path) -> str:
        if relative_paths:
            return path.relative_to(project.project_root).as_posix()
        return str(path)

    return {
        "source_derivative_status": "complete",
        "source_derivative_manifest": _stored_path(manifest_path),
        "source_derivative_outputs": [
            _stored_path(fif_path),
            _stored_path(sidecar_path),
            _stored_path(manifest_path),
        ],
        "source_derivative_warning": "",
    }


def test_classify_new_file_without_ledger(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)

    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert plan.new_count == 1
    assert plan.incremental_files == (info.path,)
    assert plan.states[0].status == "new"


def test_record_results_creates_completed_ledger_and_run_log(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(plan)

    record_processing_results(
        project,
        plan,
        [
            {
                "status": "ok",
                "geometry": biosemi64_geometry_identity(),
                "file": str(info.path),
                "audit": {
                    "interpolation_status": "succeeded",
                    "interpolation_requested_channels": ["Fp1", "AF7", "AF3", "F1"],
                    "interpolated_channels": ["Fp1", "AF7", "AF3", "F1"],
                },
            }
        ],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    ledger = json.loads(
        (project.project_root / ".fpvs_processing" / "processing_ledger.json").read_text(
            encoding="utf-8"
        )
    )
    runs = (project.project_root / ".fpvs_processing" / "processing_runs.jsonl").read_text(
        encoding="utf-8"
    )

    entry = ledger["entries"]["P01"]
    assert entry["status"] == "completed"
    assert entry["processing_fingerprint_version"] == PROCESSING_FINGERPRINT_VERSION
    assert entry["run_mode"] == "Batch"
    assert entry["preprocessing_outcome"]["processing_status"] == "completed"
    assert entry["preprocessing_outcome"]["interpolation_status"] == "succeeded"
    assert entry["interpolation_burden"]["numerator"] == 4
    assert entry["interpolation_burden"]["denominator"] == 64
    assert entry["interpolation_burden"]["percentage"] == pytest.approx(6.25)
    assert entry["interpolation_burden"]["requires_review"] is True
    assert '"successful_files": 1' in runs
    run_record = json.loads(runs.splitlines()[-1])
    assert run_record["successful_participant_ids"] == ["P01"]
    assert run_record["successful_participant_count"] == 1


def test_run_history_participant_count_omits_skipped_and_excluded_inputs(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    first = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(first)
    record_processing_results(
        project, first, [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    new_info = _add_raw_file(info.path.parent, "P02")
    excluded_info = _add_raw_file(info.path.parent, "P03")
    plan = classify_processing_inputs(project, [info, new_info, excluded_info], _settings(), project.event_map)
    assert plan.completed_count == 1
    _write_expected_outputs(plan)
    record_processing_results(
        project, plan, [
            {"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(new_info.path)},
            {"status": "excluded", "geometry": biosemi64_geometry_identity(), "file": str(excluded_info.path), "reason": "reviewed exclusion"},
        ], run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    latest = json.loads(processing_ledger_module.runs_path(project.project_root).read_text(encoding="utf-8").splitlines()[-1])
    assert latest["successful_files"] == 1
    assert latest["excluded_files"] == 1
    assert latest["completed_before"] == 1
    assert latest["successful_participant_ids"] == ["P02"]
    assert latest["successful_participant_count"] == 1


def test_record_results_rejects_success_without_observed_geometry(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(plan)

    with pytest.raises(ValueError, match="no worker-observed EEG geometry"):
        record_processing_results(
            project,
            plan,
            [{"status": "ok", "file": str(info.path)}],
            run_mode="Batch",
            user_choice="incremental",
            cancelled=False,
        )


def test_record_results_persists_complete_source_derivative_contract(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(plan)
    source_result = _write_source_derivative_result(project, "P01")

    record_processing_results(
        project,
        plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path), **source_result}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )

    ledger = json.loads(
        (project.project_root / ".fpvs_processing" / "processing_ledger.json").read_text(
            encoding="utf-8"
        )
    )
    entry = ledger["entries"]["P01"]
    assert (
        PROCESSING_FINGERPRINT_VERSION
        == "processing_fingerprint_v14_reviewed_electrodes"
    )
    assert entry["geometry"] == plan.geometry_identity
    assert entry["source_derivative_status"] == "complete"
    assert entry["source_derivative_manifest"] == source_result["source_derivative_manifest"]
    assert entry["source_derivative_outputs"] == source_result["source_derivative_outputs"]
    assert entry["source_derivative_warning"] == ""
    assert classify_processing_inputs(
        project,
        [info],
        _settings(),
        project.event_map,
    ).states[0].status == "completed"


@pytest.mark.parametrize("missing_kind", ["manifest", "artifact"])
def test_classify_complete_source_derivative_with_missing_file_is_stale(
    tmp_path,
    missing_kind,
) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(plan)
    source_result = _write_source_derivative_result(project, "P01")
    record_processing_results(
        project,
        plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path), **source_result}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    target = (
        Path(str(source_result["source_derivative_manifest"]))
        if missing_kind == "manifest"
        else Path(str(source_result["source_derivative_outputs"][0]))
    )
    target.unlink()

    stale = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert stale.states[0].status == "missing_outputs"
    assert "Source-ready time-domain derivative" in stale.states[0].reason
    assert stale.incremental_files == (info.path,)


def test_classify_explicitly_incomplete_source_derivative_is_stale(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(plan)
    record_processing_results(
        project,
        plan,
        [
            {
                "status": "ok",
                "geometry": biosemi64_geometry_identity(),
                "file": str(info.path),
                "source_derivative_status": "incomplete",
                "source_derivative_manifest": "",
                "source_derivative_outputs": [],
                "source_derivative_warning": "disk full",
            }
        ],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )

    stale = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert stale.states[0].status == "missing_outputs"
    assert "not complete" in stale.states[0].reason


def test_classify_completed_requires_ledger_and_expected_outputs(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    initial_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(initial_plan)
    record_processing_results(
        project,
        initial_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert plan.completed_count == 1
    assert plan.incremental_files == ()
    assert plan.states[0].status == "completed"


@pytest.mark.parametrize("status", ["completed", "excluded"])
def test_studio_incremental_reuse_binds_the_processed_companion_hashes(tmp_path, status):
    from dataclasses import replace
    from Main_App.io.recording_sources import recording_content_identity, source_hashes_by_file
    from Main_App.processing import expected_processing_ledger as expected
    from tests.test_brain_products_reader import _write_bvcdf

    project, original = _project_with_raw(tmp_path)
    path, _ = _write_bvcdf(original.path.parent)
    info = RawFileInfo(path.resolve(), "P01")
    approved = source_hashes_by_file(recording_content_identity(path))
    project.manifest.setdefault("tools", {})["studio_cohort"] = {
        "raw_folder": str(path.parent), "versions": {"v1": {}},
        "visits": {"first": {"decision": "matched", "raw_file": path.name, "protocol_version_id": "v1",
                             "source_sha256_by_file": approved}},
    }
    def classify():
        return classify_processing_inputs(project, [info], _settings(), project.event_map)

    initial = classify()
    _write_expected_outputs(initial)
    result = {"file": str(info.path), "geometry": biosemi64_geometry_identity(), "source_sha256_by_file": approved,
              "status": "ok" if status == "completed" else "excluded"}
    if status == "excluded":
        result.update(reason="raw_channel_qc", audit={"geometry": biosemi64_geometry_identity()})
    record_processing_results(project, initial, [result], run_mode="Batch", user_choice="incremental", cancelled=False)
    verified = classify()
    assert verified.states[0].status == status
    prior = processing_ledger_module.load_ledger(project.project_root)
    row = prior["entries"][info.processing_id]
    protocol = FrequencyProtocol.from_recurrence(5, 5, expected_analyzed_oddball_cycles=2,
                                                expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL)
    for evidence in (None, {**approved, str(path.with_suffix(".eeg")): "0" * 64}):
        row["source_sha256_by_file"] = evidence
        save_ledger(project.project_root, prior)
        stale = classify()
        assert stale.states[0].status == "changed_raw"
        pending_settings = replace(stale, states=(replace(stale.states[0], status="changed_settings"),))
        assert carry_forward_pre_qc_completed_states(project, verified, pending_settings) == pending_settings
        with pytest.raises(expected.ExpectedRecordingConditionPlanError, match="approved Studio source"):
            expected.build_expected_recording_condition_plan(
                processing_plan=verified, event_map=project.event_map, frequency_protocol=protocol,
                approved_event_plans={}, prior_ledger=prior,
            )
    if status == "excluded":
        row["exclusion_reason"] = "recording_not_started"
        save_ledger(project.project_root, prior)
        assert classify().states[0].status == "excluded"


def test_classify_missing_expected_output_is_stale(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    initial_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(initial_plan)
    record_processing_results(
        project,
        initial_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    initial_plan.states[0].expected_outputs[0].unlink()

    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert plan.stale_count == 1
    assert plan.states[0].status == "missing_outputs"


def test_classify_settings_change_stales_completed_entry(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    initial_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(initial_plan)
    record_processing_results(
        project,
        initial_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    changed_settings = {**_settings(), "bca_upper_limit": 18.0}

    plan = classify_processing_inputs(project, [info], changed_settings, project.event_map)

    assert plan.states[0].status == "changed_settings"
    assert plan.incremental_files == (info.path,)


def test_classify_fft_multinotch_change_stales_completed_entry(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    initial_settings = {
        **_settings(),
        "line_noise_filter_enabled": True,
        "line_noise_frequency_hz": 60,
    }
    initial_plan = classify_processing_inputs(
        project,
        [info],
        initial_settings,
        project.event_map,
    )
    _write_expected_outputs(initial_plan)
    record_processing_results(
        project,
        initial_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )

    frequency_changed = classify_processing_inputs(
        project,
        [info],
        {**initial_settings, "line_noise_frequency_hz": 50},
        project.event_map,
    )
    disabled = classify_processing_inputs(
        project,
        [info],
        {**initial_settings, "line_noise_filter_enabled": False},
        project.event_map,
    )

    assert frequency_changed.states[0].status == "changed_settings"
    assert disabled.states[0].status == "changed_settings"


def test_pre_qc_completed_state_survives_new_participant_qc_metadata(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    project.update_preprocessing(
        {
            **project.preprocessing,
            "removed_electrode_detection_mode": "manual",
            "manual_removed_electrodes": {"P01": ["P9"]},
        }
    )
    project.save()
    initial_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(initial_plan)
    record_processing_results(
        project,
        initial_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )

    info_2 = _add_raw_file(Path(project.input_folder), "P02")
    pre_qc_plan = classify_processing_inputs(
        project,
        [info, info_2],
        _settings(),
        project.event_map,
    )
    assert [state.status for state in pre_qc_plan.states] == ["completed", "new"]

    project.update_preprocessing(
        {
            **project.preprocessing,
            "manual_removed_electrodes": {"P01": ["P9"], "P02": ["Oz"]},
        }
    )
    project.save()
    current_plan = classify_processing_inputs(
        project,
        [info, info_2],
        _settings(),
        project.event_map,
    )
    assert [state.status for state in current_plan.states] == ["changed_settings", "new"]

    carried = carry_forward_pre_qc_completed_states(project, pre_qc_plan, current_plan)
    assert [state.status for state in carried.states] == ["completed", "new"]
    assert carried.incremental_files == (info_2.path,)

    refreshed = refresh_skipped_ledger_fingerprints(project, carried)
    assert refreshed == 1
    follow_up = classify_processing_inputs(
        project,
        [info, info_2],
        _settings(),
        project.event_map,
    )
    assert [state.status for state in follow_up.states] == ["completed", "new"]
    assert follow_up.incremental_files == (info_2.path,)


def test_pre_qc_carry_forward_does_not_hide_raw_file_changes(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    project.update_preprocessing(
        {
            **project.preprocessing,
            "removed_electrode_detection_mode": "manual",
            "manual_removed_electrodes": {"P01": ["P9"]},
        }
    )
    project.save()
    initial_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(initial_plan)
    record_processing_results(
        project,
        initial_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    pre_qc_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert pre_qc_plan.states[0].status == "completed"

    info.path.write_bytes(b"changed raw")
    project.update_preprocessing(
        {
            **project.preprocessing,
            "manual_removed_electrodes": {"P01": ["P9"], "P02": ["Oz"]},
        }
    )
    project.save()
    current_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert current_plan.states[0].status == "changed_settings"

    carried = carry_forward_pre_qc_completed_states(project, pre_qc_plan, current_plan)

    assert carried.states[0].status == "changed_settings"
    assert carried.incremental_files == (info.path,)


@pytest.mark.parametrize(
    "old_version",
    ["processing_fingerprint_v1", "processing_fingerprint_v12_analyzed_condition_scope"],
)
def test_classify_old_processing_fingerprint_version_is_stale(tmp_path, old_version) -> None:
    project, info = _project_with_raw(tmp_path)
    initial_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(initial_plan)
    record_processing_results(
        project,
        initial_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    ledger_path = project.project_root / ".fpvs_processing" / "processing_ledger.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"]["P01"]["processing_fingerprint_version"] = old_version
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")

    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert plan.states[0].status == "changed_settings"
    assert plan.states[0].reason == "Processing fingerprint version changed."


def test_classify_missing_or_tampered_geometry_is_stale(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    initial_plan = classify_processing_inputs(
        project,
        [info],
        _settings(),
        project.event_map,
    )
    _write_expected_outputs(initial_plan)
    record_processing_results(
        project,
        initial_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    path = project.project_root / ".fpvs_processing" / "processing_ledger.json"
    ledger = json.loads(path.read_text(encoding="utf-8"))
    ledger["entries"]["P01"]["geometry"]["coordinate_fingerprint"] = "legacy"
    path.write_text(json.dumps(ledger), encoding="utf-8")

    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert plan.states[0].status == "changed_settings"
    assert plan.states[0].reason == "Electrode geometry identity changed or is missing."


def test_record_results_locks_multigroup_project_after_success(tmp_path, monkeypatch) -> None:
    project, info = _project_with_raw(tmp_path)
    project.groups = {
        "control": {
            "label": "Control",
            "folder_name": "Control",
            "raw_input_folder": info.path.parent,
        }
    }
    grouped_info = RawFileInfo(info.path, info.subject_id, "control")
    project.save()
    plan = classify_processing_inputs(project, [grouped_info], _settings(), project.event_map)
    _write_expected_outputs(plan)

    def record():
        record_processing_results(
            project,
            plan,
            [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
            run_mode="Batch",
            user_choice="incremental",
            cancelled=False,
        )

    with monkeypatch.context() as blocked:
        def deny(*_args):
            raise OSError("lock save denied")
        blocked.setattr("Main_App.projects.manifest_store._replace_manifest", deny)
        with pytest.raises(OSError, match="lock save denied"):
            record()
    assert not project.groups_locked
    assert project.groups_locked_at is None
    assert project._groups_lock_fingerprint is None
    retry_plan = classify_processing_inputs(project, [grouped_info], _settings(), project.event_map)
    assert retry_plan.states[0].should_run_incremental
    with monkeypatch.context() as blocked:
        def deny_ledger(*_args):
            raise OSError("ledger save denied")
        blocked.setattr("Main_App.processing.processing_ledger.save_ledger", deny_ledger)
        with pytest.raises(OSError, match="ledger save denied"):
            record()
    assert project.groups_locked
    assert all(path.is_file() for path in plan.states[0].expected_outputs)
    project = Project.load(project.project_root)
    assert project.groups_locked
    plan = classify_processing_inputs(project, [grouped_info], _settings(), project.event_map)
    assert plan.states[0].should_run_incremental
    record()
    saved = json.loads((project.project_root / "project.json").read_text(encoding="utf-8"))

    assert saved["groups_locked"] is True
    assert saved["groups_locked_at"]
    assert saved["groups_lock_fingerprint"]

    project.groups["control"]["folder_name"] = "Changed"
    with pytest.raises(ValueError, match="cannot be changed"):
        project.save()


@pytest.mark.parametrize("cancelled", [False, True])
def test_partial_current_run_output_locks_group_layout(tmp_path, cancelled) -> None:
    project, info = _project_with_raw(tmp_path)
    project.event_map = {"Condition A": 1, "Condition B": 2}
    project.groups = {
        "control": {
            "label": "Control",
            "folder_name": "Control",
            "raw_input_folder": info.path.parent,
        }
    }
    grouped_info = RawFileInfo(info.path, info.subject_id, "control")
    project.save()
    plan = classify_processing_inputs(
        project,
        [grouped_info],
        _settings(),
        project.event_map,
    )
    partial_output = plan.states[0].expected_outputs[0]
    partial_output.parent.mkdir(parents=True, exist_ok=True)
    partial_output.write_text("current run", encoding="utf-8")

    record_processing_results(
        project,
        plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=cancelled,
    )

    assert project.groups_locked is True
    assert project.groups_locked_at


@pytest.mark.parametrize(
    ("outcome", "cancelled"),
    [
        pytest.param("error", False, id="worker-error"),
        pytest.param("excluded", False, id="excluded"),
        pytest.param("ok_without_outputs", False, id="ok-status-without-output"),
        pytest.param("no_conditions", False, id="ok-status-empty-output-plan"),
        pytest.param("directory", False, id="directory-at-result-path"),
        pytest.param("cancelled", True, id="cancelled"),
    ],
)
def test_record_results_does_not_lock_multigroup_without_successful_output(
    tmp_path,
    outcome,
    cancelled,
) -> None:
    project, info = _project_with_raw(tmp_path)
    project.groups = {
        "control": {
            "label": "Control",
            "folder_name": "Control",
            "raw_input_folder": info.path.parent,
        }
    }
    grouped_info = RawFileInfo(info.path, info.subject_id, "control")
    if outcome == "no_conditions":
        project.event_map = {}
    project.save()
    plan = classify_processing_inputs(project, [grouped_info], _settings(), project.event_map)

    if outcome == "error":
        results = [{"status": "error", "file": str(info.path)}]
    elif outcome == "excluded":
        results = [
            {
                "status": "excluded",
                "file": str(info.path),
                "reason": "raw_qc_exclusion",
                "geometry": biosemi64_geometry_identity(),
            }
        ]
    elif outcome in {"ok_without_outputs", "no_conditions", "directory"}:
        if outcome == "directory":
            for expected_output in plan.states[0].expected_outputs:
                expected_output.mkdir(parents=True)
        results = [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}]
    else:
        results = []

    record_processing_results(
        project,
        plan,
        results,
        run_mode="Batch",
        user_choice="incremental",
        cancelled=cancelled,
    )
    saved = json.loads((project.project_root / "project.json").read_text(encoding="utf-8"))

    assert project.groups_locked is False
    assert project.groups_locked_at is None
    assert "groups_locked" not in saved
    assert "groups_locked_at" not in saved


def test_multigroup_expected_outputs_are_condition_first_group_second(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    project.groups = {
        "control": {
            "label": "Control",
            "folder_name": "Control Group",
            "raw_input_folder": info.path.parent,
        }
    }
    grouped_info = RawFileInfo(info.path, info.subject_id, "control")
    project.save()

    plan = classify_processing_inputs(project, [grouped_info], _settings(), project.event_map)

    assert plan.states[0].expected_outputs == (
        (
            project.subfolders["excel"]
            / "Condition A"
            / "Control Group"
            / "P01_Condition A_Results.fpvs"
        ).resolve(),
    )
    assert output_group_folder_by_file(project, [grouped_info]) == {
        str(info.path.resolve()): "Control Group"
    }


def test_repeated_sessions_use_distinct_recording_ledger_and_output_identity(
    tmp_path,
) -> None:
    project, original_info = _project_with_raw(tmp_path)
    raw_root = original_info.path.parent
    luteal_file = raw_root / "P01_BC_L.bdf"
    follicular_file = raw_root / "P01_BC_F.bdf"
    luteal_file.write_bytes(b"luteal")
    follicular_file.write_bytes(b"follicular")
    project.groups = {
        "birth_control": {
            "label": "Birth control",
            "folder_name": "Birth Control",
            "raw_input_folder": raw_root,
        }
    }
    project.save()
    infos = [
        RawFileInfo(
            luteal_file.resolve(),
            "P01",
            "birth_control",
            "rec_p01_luteal",
            "luteal",
            "Luteal (Visit 1)",
            1,
            "bc_luteal",
        ),
        RawFileInfo(
            follicular_file.resolve(),
            "P01",
            "birth_control",
            "rec_p01_follicular",
            "follicular",
            "Follicular (Visit 2)",
            2,
            "bc_follicular",
        ),
    ]

    plan = classify_processing_inputs(project, infos, _settings(), project.event_map)

    assert [state.processing_id for state in plan.states] == [
        "rec_p01_luteal",
        "rec_p01_follicular",
    ]
    assert [state.expected_outputs[0].name for state in plan.states] == [
        "rec_p01_luteal_Condition A_Results.fpvs",
        "rec_p01_follicular_Condition A_Results.fpvs",
    ]
    for state in plan.states:
        state.expected_outputs[0].parent.mkdir(parents=True, exist_ok=True)
        state.expected_outputs[0].write_bytes(b"xlsx")
    record_processing_results(
        project,
        plan,
        [
            {"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(luteal_file.resolve()), "audit": {}},
            {"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(follicular_file.resolve()), "audit": {}},
        ],
        run_mode="batch",
        user_choice="incremental",
        cancelled=False,
    )

    ledger = json.loads(
        (project.project_root / ".fpvs_processing" / "processing_ledger.json").read_text(
            encoding="utf-8"
        )
    )
    assert set(ledger["entries"]) == {"rec_p01_luteal", "rec_p01_follicular"}
    assert ledger["entries"]["rec_p01_luteal"]["participant_id"] == "P01"
    assert ledger["entries"]["rec_p01_luteal"]["session_id"] == "luteal"
    latest_run = json.loads(
        processing_ledger_module.runs_path(project.project_root).read_text(encoding="utf-8").splitlines()[-1]
    )
    assert latest_run["successful_files"] == 2
    assert latest_run["successful_participant_ids"] == ["P01"]
    assert latest_run["successful_participant_count"] == 1


def test_two_groups_receive_distinct_canonical_output_routes(tmp_path, monkeypatch) -> None:
    project, control_info = _project_with_raw(tmp_path)
    treatment_dir = tmp_path / "treatment_raw"
    treatment_dir.mkdir()
    treatment_file = treatment_dir / "P02.bdf"
    treatment_file.write_bytes(b"raw")
    project.groups = {
        "control": {
            "label": "Control",
            "folder_name": "Control",
            "raw_input_folder": control_info.path.parent,
        },
        "treatment": {
            "label": "Treatment",
            "folder_name": "Treatment",
            "raw_input_folder": treatment_dir,
        },
    }
    grouped_infos = [
        RawFileInfo(control_info.path, control_info.subject_id, "control"),
        RawFileInfo(treatment_file.resolve(), "P02", "treatment"),
    ]
    project.save()
    build_context = Mock(wraps=processing_ledger_module.project_group_context)
    monkeypatch.setattr(processing_ledger_module, "project_group_context", build_context)

    plan = classify_processing_inputs(
        project,
        grouped_infos,
        _settings(),
        project.event_map,
    )

    assert [state.expected_outputs[0].parent.name for state in plan.states] == [
        "Control",
        "Treatment",
    ]
    build_context.assert_called_once_with(project)
    project.groups["treatment"]["folder_name"] = "Renamed"
    assert output_group_folder_by_file(project, grouped_infos) == {
        str(control_info.path.resolve()): "Control",
        str(treatment_file.resolve()): "Renamed",
    }
    assert build_context.call_count == 2


def test_planned_group_route_matches_runner_and_export_destination(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    project.groups = {
        "control": {
            "label": "Control",
            "folder_name": "Control",
            "raw_input_folder": info.path.parent,
        }
    }
    grouped_info = RawFileInfo(info.path, info.subject_id, "control")
    project.save()
    plan = classify_processing_inputs(
        project,
        [grouped_info],
        _settings(),
        project.event_map,
    )
    group_mapping = output_group_folder_by_file(project, [grouped_info])
    file_settings = process_runner._settings_for_file(
        info.path,
        {
            "_fpvs_grouped_project": True,
            "_fpvs_output_group_by_file": group_mapping,
        },
    )
    destination = _create_output_subfolder(
        SimpleNamespace(log=lambda _message: None),
        project.subfolders["excel"],
        "Condition A",
        file_settings["output_group_folder"],
    )

    assert Path(destination) == plan.states[0].expected_outputs[0].parent


def test_expected_outputs_reject_unsafe_condition_folder(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    project.event_map = {"..": 1}

    with pytest.raises(GroupConfigurationError):
        classify_processing_inputs(project, [info], _settings(), project.event_map)


@pytest.mark.parametrize("labels", [
    ("1 - Faces", "2 - Faces"),
    ("1 - Faces", "2 - faces"),
    ("Faces/Objects", "Faces-Objects"),
])
def test_expected_outputs_reject_condition_name_collisions_before_planning(
    tmp_path, monkeypatch, labels,
) -> None:
    project, info = _project_with_raw(tmp_path)
    project.event_map = {label: index + 1 for index, label in enumerate(labels)}
    monkeypatch.setattr(
        processing_ledger_module, "load_ledger",
        lambda *_args: pytest.fail("Colliding condition names must fail before ledger reads."),
    )

    with pytest.raises(GroupConfigurationError, match="same output name"):
        processing_ledger_module._expected_excel_paths(project, info, labels)

    with pytest.raises(GroupConfigurationError, match="same output name"):
        classify_processing_inputs(project, [info], _settings(), project.event_map)


def test_distinct_prefixed_conditions_preserve_existing_output_names(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    project.event_map = {"1 - Faces": 1, "2 - Objects": 2}

    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert [(path.parent.name, path.name) for path in plan.states[0].expected_outputs] == [
        ("Faces", "P01_Faces_Results.fpvs"),
        ("Objects", "P01_Objects_Results.fpvs"),
    ]


@pytest.mark.parametrize("labels", [
    ("1 - Faces", "2 - Faces"),
    ("1 - Faces", "2 - faces"),
])
def test_direct_pipeline_rejects_collisions_before_worker_setup(tmp_path, monkeypatch, labels):
    monkeypatch.setattr(
        process_runner, "_settings_for_file",
        lambda *_args: pytest.fail("Colliding names must fail before worker setup or BDF loading."),
    )

    with pytest.raises(GroupConfigurationError, match="same output name"):
        process_runner._run_full_pipeline_for_file(
            Path("P01.bdf"), {}, {label: index + 1 for index, label in enumerate(labels)},
            tmp_path, tmp_path,
        )

    assert not list(tmp_path.iterdir())


def test_grouped_expected_outputs_require_group_id(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    project.groups = {
        "control": {
            "label": "Control",
            "folder_name": "Control",
            "raw_input_folder": info.path.parent,
        }
    }
    project.save()

    with pytest.raises(ValueError, match="missing its canonical group_id"):
        classify_processing_inputs(project, [info], _settings(), project.event_map)


def test_record_results_marks_missing_run_file_failed(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    record_processing_results(
        project,
        plan,
        [],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    ledger = json.loads(
        (project.project_root / ".fpvs_processing" / "processing_ledger.json").read_text(
            encoding="utf-8"
        )
    )

    assert ledger["entries"]["P01"]["status"] == "failed"


def test_record_results_keeps_failed_interpolation_provenance(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    record_processing_results(
        project,
        plan,
        [
            {
                "status": "error",
                "file": str(info.path),
                "stage": "preprocess",
                "geometry": biosemi64_geometry_identity(),
                "audit": {
                    "interpolation_status": "failed",
                    "interpolation_requested_channels": ["P9", "P10"],
                    "interpolated_channels": [],
                    "interpolation_error": "spline solve failed",
                },
            }
        ],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    ledger = json.loads(
        (project.project_root / ".fpvs_processing" / "processing_ledger.json").read_text(
            encoding="utf-8"
        )
    )

    entry = ledger["entries"]["P01"]
    assert entry["status"] == "failed"
    assert entry["interpolation_status"] == "failed"
    assert entry["interpolation_requested_channels"] == ["P9", "P10"]
    assert entry["interpolated_channels"] == []
    assert entry["interpolation_error"] == "spline solve failed"
    assert entry["preprocessing_outcome"]["processing_status"] == "failed"
    assert entry["preprocessing_outcome"]["interpolation_status"] == "failed"
    assert entry["interpolation_burden"]["status"] == "unavailable"


def test_record_results_flags_partial_condition_outputs_without_excluding(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    project.event_map = {"Condition A": 1, "Condition B": 2}
    project.save()
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    partial_output = plan.states[0].expected_outputs[0]
    missing_output = plan.states[0].expected_outputs[1]
    partial_output.parent.mkdir(parents=True, exist_ok=True)
    partial_output.write_text("partial", encoding="utf-8")
    source_result = _write_source_derivative_result(project, "P01")

    record_processing_results(
        project,
        plan,
        [
            {
                "status": "ok",
                "geometry": biosemi64_geometry_identity(),
                "file": str(info.path),
                "audit": {
                    "n_rejected": 2,
                    "raw_qc_bad_channels": ["P9"],
                    "kurtosis_bad_channels": ["P8"],
                    "interpolated_channels": ["P9", "P8"],
                },
                **source_result,
            }
        ],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    ledger = json.loads(
        (project.project_root / ".fpvs_processing" / "processing_ledger.json").read_text(
            encoding="utf-8"
        )
    )

    entry = ledger["entries"]["P01"]
    assert entry["status"] == "completed"
    assert entry["condition_completeness"] == "partial"
    assert entry["completion_warning"] == "missing_expected_outputs"
    assert entry["missing_outputs"] == [str(missing_output)]
    assert entry["missing_condition_labels"] == ["Condition B"]
    assert entry["present_outputs"] == [str(partial_output)]
    assert entry["raw_qc_bad_channels"] == ["P9"]
    assert entry["interpolated_channels"] == ["P9", "P8"]
    assert entry["n_rejected"] == 2
    assert entry["source_derivative_status"] == "complete"
    assert entry["source_derivative_manifest"] == source_result[
        "source_derivative_manifest"
    ]
    assert partial_output.exists()

    follow_up_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert follow_up_plan.completed_count == 1
    assert follow_up_plan.incremental_files == ()
    assert follow_up_plan.states[0].status == "completed"

    runs = (project.project_root / ".fpvs_processing" / "processing_runs.jsonl").read_text(
        encoding="utf-8"
    )
    assert '"successful_files": 1' in runs
    assert '"failed_files": 0' in runs
    assert '"condition_warning_files": 1' in runs


def test_classify_legacy_missing_condition_failure_as_completed_partial(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    project.event_map = {"Condition A": 1, "Condition B": 2}
    project.save()
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    partial_output = plan.states[0].expected_outputs[0]
    partial_output.parent.mkdir(parents=True, exist_ok=True)
    partial_output.write_text("partial", encoding="utf-8")
    missing_output = plan.states[0].expected_outputs[1]
    record_processing_results(
        project,
        plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    ledger_path = project.project_root / ".fpvs_processing" / "processing_ledger.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    entry = ledger["entries"]["P01"]
    entry["status"] = "failed"
    entry.pop("failure_reason", None)
    entry.pop("completion_warning", None)
    entry.pop("condition_completeness", None)
    entry["missing_outputs"] = [str(missing_output)]
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")

    follow_up_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert follow_up_plan.completed_count == 1
    assert follow_up_plan.incremental_files == ()
    assert follow_up_plan.states[0].status == "completed"


def test_record_results_marks_excluded_file_and_skips_until_raw_changes(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(plan)
    expected_outputs = tuple(plan.states[0].expected_outputs)
    assert expected_outputs
    assert all(path.exists() for path in expected_outputs)

    record_processing_results(
        project,
        plan,
        [
            {
                "status": "excluded",
                "file": str(info.path),
                "reason": "recording_not_started",
                "message": "File P01.bdf was excluded from processing and analysis.",
            }
        ],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    ledger = json.loads(
        (project.project_root / ".fpvs_processing" / "processing_ledger.json").read_text(
            encoding="utf-8"
        )
    )
    runs = (project.project_root / ".fpvs_processing" / "processing_runs.jsonl").read_text(
        encoding="utf-8"
    )

    entry = ledger["entries"]["P01"]
    assert entry["status"] == "excluded"
    assert entry["exclusion_reason"] == "recording_not_started"
    assert entry["preprocessing_outcome"]["processing_status"] == "excluded"
    assert entry["preprocessing_outcome"]["interpolation_status"] == "skipped"
    assert entry["interpolation_burden"]["status"] == "unavailable"
    assert entry["removed_outputs"] == [str(path.resolve()) for path in expected_outputs]
    assert all(not path.exists() for path in expected_outputs)
    assert '"excluded_files": 1' in runs
    assert '"failed_files": 0' in runs

    excluded_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert excluded_plan.excluded_count == 1
    assert excluded_plan.incremental_files == ()
    assert excluded_plan.states[0].status == "excluded"

    info.path.write_bytes(b"valid replacement raw bytes")
    changed_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert changed_plan.states[0].status == "changed_raw"
    assert changed_plan.incremental_files == (info.path,)


def test_geometry_dependent_exclusion_without_current_geometry_is_recomputed(
    tmp_path,
) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    record_processing_results(
        project,
        plan,
        [
            {
                "status": "excluded",
                "file": str(info.path),
                "reason": "raw_channel_qc_failure",
                "geometry": biosemi64_geometry_identity(),
            }
        ],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    path = project.project_root / ".fpvs_processing" / "processing_ledger.json"
    ledger = json.loads(path.read_text(encoding="utf-8"))
    ledger["entries"]["P01"].pop("geometry")
    path.write_text(json.dumps(ledger), encoding="utf-8")

    current = classify_processing_inputs(
        project,
        [info],
        _settings(),
        project.event_map,
    )

    assert current.states[0].status == "changed_settings"
    assert "missing or stale electrode geometry" in current.states[0].reason
    assert current.incremental_files == (info.path,)


def test_geometry_dependent_exclusion_requires_observed_geometry(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(plan)

    with pytest.raises(ValueError, match="no worker-observed EEG geometry"):
        record_processing_results(
            project,
            plan,
            [
                {
                    "status": "excluded",
                    "file": str(info.path),
                    "reason": "raw_channel_qc_failure",
                }
            ],
            run_mode="Batch",
            user_choice="incremental",
            cancelled=False,
        )
    assert all(path.exists() for path in plan.states[0].expected_outputs)


@pytest.mark.parametrize(
    "reason",
    [
        "manual_participant_exclusion",
        "manual_recording_exclusion",
        "recording_not_started",
    ],
)
def test_geometry_independent_exclusion_does_not_require_observed_geometry(
    tmp_path,
    reason,
) -> None:
    project, info = _project_with_raw(tmp_path)
    info = RawFileInfo(info.path, info.subject_id, recording_id="rec_p01_visit_1")
    settings = _settings()
    if reason == "manual_participant_exclusion":
        settings["manual_excluded_participants"] = ["p01"]
    elif reason == "manual_recording_exclusion":
        settings["manual_excluded_recordings"] = ["REC_P01_VISIT_1"]
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    record_processing_results(
        project,
        plan,
        [{"status": "excluded", "file": str(info.path), "reason": reason}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    path = project.project_root / ".fpvs_processing" / "processing_ledger.json"
    ledger = json.loads(path.read_text(encoding="utf-8"))
    entry = ledger["entries"][info.processing_id]
    entry.pop("geometry")
    entry["processing_fingerprint_version"] = "legacy"
    path.write_text(json.dumps(ledger), encoding="utf-8")

    current = classify_processing_inputs(
        project,
        [info],
        settings,
        project.event_map,
    )

    assert current.states[0].status == "excluded"
    assert current.incremental_files == ()


@pytest.mark.parametrize(
    "reason, recording_id",
    [
        pytest.param("manual_participant_exclusion", None, id="legacy-participant"),
        pytest.param(
            "manual_participant_exclusion", "rec_p01_visit_1", id="paired-participant"
        ),
        pytest.param(
            "manual_recording_exclusion", "rec_p01_visit_1", id="paired-recording"
        ),
    ],
)
@pytest.mark.parametrize(
    "current_exclusions",
    [
        pytest.param({}, id="missing-lists"),
        pytest.param(
            {"manual_excluded_participants": [], "manual_excluded_recordings": []},
            id="cleared-lists",
        ),
        pytest.param(
            {
                "manual_excluded_participants": ["P02"],
                "manual_excluded_recordings": ["rec_p01_visit_2"],
            },
            id="replaced-with-other-identities",
        ),
    ],
)
def test_removed_manual_exclusion_restores_incremental_eligibility(
    tmp_path,
    reason,
    recording_id,
    current_exclusions,
) -> None:
    project, info = _project_with_raw(tmp_path)
    info = RawFileInfo(info.path, info.subject_id, recording_id=recording_id)
    previous_settings = {
        **_settings(),
        "manual_excluded_participants": ["P01"],
        "manual_excluded_recordings": [recording_id] if recording_id else [],
    }
    plan = classify_processing_inputs(
        project, [info], previous_settings, project.event_map
    )
    record_processing_results(
        project,
        plan,
        [{"status": "excluded", "file": str(info.path), "reason": reason}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    ledger_path = project.project_root / ".fpvs_processing" / "processing_ledger.json"
    original_ledger = ledger_path.read_bytes()
    original_raw_metadata = processing_ledger_module.raw_file_metadata(info.path)

    current = classify_processing_inputs(
        project, [info], {**_settings(), **current_exclusions}, project.event_map
    )

    assert current.states[0].status == "changed_settings"
    assert "manual exclusion no longer applies" in current.states[0].reason
    assert current.run_files == (info.path,)
    assert processing_ledger_module.raw_file_metadata(info.path) == original_raw_metadata
    assert ledger_path.read_bytes() == original_ledger


@pytest.mark.parametrize(
    "reason",
    ["manual_participant_exclusion", "manual_recording_exclusion"],
)
@pytest.mark.parametrize(
    "current_exclusions, expected_statuses",
    [
        pytest.param(
            {"manual_excluded_participants": ["p01"]},
            ["excluded", "excluded"],
            id="participant-still-excluded",
        ),
        pytest.param(
            {"manual_excluded_recordings": ["REC_P01_VISIT_1"]},
            ["excluded", "changed_settings"],
            id="one-recording-still-excluded",
        ),
        pytest.param(
            {"manual_excluded_participants": [], "manual_excluded_recordings": []},
            ["changed_settings", "changed_settings"],
            id="both-visits-restored",
        ),
    ],
)
def test_manual_exclusion_restoration_respects_remaining_scope_for_paired_visits(
    tmp_path,
    reason,
    current_exclusions,
    expected_statuses,
) -> None:
    project, original = _project_with_raw(tmp_path)
    paired_path = original.path.with_name("P01_visit_2.bdf")
    paired_path.write_bytes(b"paired raw")
    infos = [
        RawFileInfo(original.path, "P01", recording_id="rec_p01_visit_1"),
        RawFileInfo(paired_path, "P01", recording_id="rec_p01_visit_2"),
    ]
    previous_settings = {
        **_settings(),
        "manual_excluded_participants": ["P01"],
        "manual_excluded_recordings": [info.recording_id for info in infos],
    }
    plan = classify_processing_inputs(
        project, infos, previous_settings, project.event_map
    )
    record_processing_results(
        project,
        plan,
        [
            {"status": "excluded", "file": str(info.path), "reason": reason}
            for info in infos
        ],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )

    current = classify_processing_inputs(
        project, infos, {**_settings(), **current_exclusions}, project.event_map
    )

    assert [state.status for state in current.states] == expected_statuses
    assert current.run_files == tuple(
        info.path
        for info, status in zip(infos, expected_statuses, strict=True)
        if status == "changed_settings"
    )



def test_record_results_requires_at_least_one_expected_output_for_completed_status(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)

    record_processing_results(
        project,
        plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    ledger = json.loads(
        (project.project_root / ".fpvs_processing" / "processing_ledger.json").read_text(
            encoding="utf-8"
        )
    )

    entry = ledger["entries"]["P01"]
    assert entry["status"] == "failed"
    assert entry["failure_reason"] == "no_expected_outputs"
    assert entry["missing_condition_labels"] == ["Condition A"]


def test_clean_managed_excel_root_removes_workbooks_and_preserves_folders(tmp_path) -> None:
    project, _info = _project_with_raw(tmp_path)
    excel_root = project.subfolders["excel"]
    keep_file = project.project_root / "keep.txt"
    stale_file = excel_root / "Old" / "P01_Old_Results.xlsx"
    notes_file = excel_root / "Old" / "notes.txt"
    stale_file.parent.mkdir(parents=True)
    stale_file.write_text("old", encoding="utf-8")
    notes_file.write_text("notes", encoding="utf-8")
    keep_file.write_text("keep", encoding="utf-8")

    cleaned_root = clean_managed_excel_root(project)

    assert cleaned_root == excel_root
    assert cleaned_root.exists()
    assert stale_file.parent.exists()
    assert not stale_file.exists()
    assert notes_file.exists()
    assert keep_file.exists()


def test_clean_managed_excel_root_resolves_relative_subfolder_from_project_root(tmp_path) -> None:
    project, _info = _project_with_raw(tmp_path)
    project.subfolders["excel"] = Path("1 - Excel Data Files")
    stale_file = project.project_root / "1 - Excel Data Files" / "Cond" / "P01_Cond_Results.xlsx"
    stale_file.parent.mkdir(parents=True)
    stale_file.write_text("old", encoding="utf-8")

    cleaned_root = clean_managed_excel_root(project)

    assert cleaned_root == (project.project_root / "1 - Excel Data Files").resolve()
    assert not stale_file.exists()


def test_clean_participant_outputs_deletes_only_planned_participant(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    p02 = info.path.parent / "P02.bdf"
    p02.write_bytes(b"raw")
    info2 = RawFileInfo(p02.resolve(), "P02")
    plan = classify_processing_inputs(
        project,
        [info, info2],
        _settings(),
        project.event_map,
    )
    output_p01 = plan.states[0].expected_outputs[0]
    output_p02 = plan.states[1].expected_outputs[0]
    output_p01.parent.mkdir(parents=True)
    output_p01.write_text("p01", encoding="utf-8")
    output_p02.write_text("p02", encoding="utf-8")
    record_processing_results(
        project,
        plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}, {"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info2.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    info.path.write_bytes(b"changed")
    stale_plan = classify_processing_inputs(
        project,
        [info, info2],
        _settings(),
        project.event_map,
    )

    deleted = clean_participant_outputs(project, stale_plan)

    assert deleted == [output_p01]
    assert not output_p01.exists()
    assert output_p02.exists()


def test_clean_participant_outputs_deletes_only_recorded_source_derivatives(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    info2 = _add_raw_file(info.path.parent, "P02")
    plan = classify_processing_inputs(
        project,
        [info, info2],
        _settings(),
        project.event_map,
    )
    _write_expected_outputs(plan)
    p01_source = _write_source_derivative_result(
        project,
        "P01",
        relative_paths=True,
    )
    p02_source = _write_source_derivative_result(
        project,
        "P02",
        relative_paths=True,
    )
    source_root = project.project_root / SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT
    unrelated = source_root / "unrelated-source-output.json"
    unrelated.write_text("preserve", encoding="utf-8")
    record_processing_results(
        project,
        plan,
        [
            {"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path), **p01_source},
            {"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info2.path), **p02_source},
        ],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    info.path.write_bytes(b"changed")
    stale_plan = classify_processing_inputs(
        project,
        [info, info2],
        _settings(),
        project.event_map,
    )

    deleted = clean_participant_outputs(project, stale_plan)

    p01_paths = {
        project.project_root / Path(str(path))
        for path in p01_source["source_derivative_outputs"]
    }
    p02_paths = {
        project.project_root / Path(str(path))
        for path in p02_source["source_derivative_outputs"]
    }
    assert p01_paths.issubset(set(deleted))
    assert all(not path.exists() for path in p01_paths)
    assert all(path.exists() for path in p02_paths)
    assert unrelated.exists()


def test_clean_participant_outputs_refuses_external_ledger_derivative_path(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(plan)
    source_result = _write_source_derivative_result(project, "P01")
    record_processing_results(
        project,
        plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path), **source_result}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    external = tmp_path / "outside-source.fif"
    external.write_text("preserve", encoding="utf-8")
    ledger_path = project.project_root / ".fpvs_processing" / "processing_ledger.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"]["P01"]["source_derivative_outputs"].append(str(external))
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
    info.path.write_bytes(b"changed")
    stale_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    excel_output = stale_plan.states[0].expected_outputs[0]

    with pytest.raises(ValueError, match="outside 6 - Source Localization"):
        clean_participant_outputs(project, stale_plan)

    assert external.exists()
    assert excel_output.exists()


def test_clean_participant_outputs_removes_preexisting_output_for_new_file(
    tmp_path,
) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(
        project,
        [info],
        _settings(),
        project.event_map,
    )
    assert plan.states[0].status == "new"
    stale_output = plan.states[0].expected_outputs[0]
    stale_output.parent.mkdir(parents=True, exist_ok=True)
    stale_output.write_text("untracked stale output", encoding="utf-8")

    deleted = clean_participant_outputs(project, plan)

    assert deleted == [stale_output]
    assert not stale_output.exists()


def test_clean_downstream_outputs_for_reprocess_all_removes_stale_generated_files(
    tmp_path,
) -> None:
    project, _info = _project_with_raw(tmp_path)
    stats_ready = (
        project.project_root
        / "3 - Statistical Analysis Results"
        / "Stats_Ready_Summed_BCA.xlsx"
    )
    snr_plot = project.subfolders["snr"] / "Condition - Central.png"
    scalp_source = project.project_root / "4 - Scalp Maps" / "Publication_Scalp_Maps_Source_Data.xlsx"
    source_file = project.project_root / "6 - Source Localization" / "stale.npz"
    table_file = project.project_root / "9 - Tables" / "Table 1.xlsx"
    stale_qc = project.project_root / "Quality Check" / "SNR_Spectral_QC_Condition.xlsx"
    unexpected_peaks_qc = (
        project.project_root / "Quality Check" / "SNR_Unexpected_Peaks_Condition.xlsx"
    )
    qc_summary = project.project_root / "Quality Check" / "Processing_QC_Summary.xlsx"
    preflight_review = (
        project.project_root / "Quality Check" / "Data_Quality_Check_Review_Flags.xlsx"
    )
    raw_file = Path(project.input_folder) / "P01.bdf"

    for path in (
        stats_ready,
        snr_plot,
        scalp_source,
        source_file,
        table_file,
        stale_qc,
        unexpected_peaks_qc,
        qc_summary,
        preflight_review,
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("stale", encoding="utf-8")

    deleted = clean_downstream_outputs_for_reprocess_all(project)

    assert stats_ready in deleted
    assert stale_qc in deleted
    assert unexpected_peaks_qc in deleted
    assert qc_summary in deleted
    assert not stats_ready.exists()
    assert not snr_plot.exists()
    assert not scalp_source.exists()
    assert not source_file.exists()
    assert not table_file.exists()
    assert not stale_qc.exists()
    assert not unexpected_peaks_qc.exists()
    assert not qc_summary.exists()
    assert preflight_review.exists()
    assert raw_file.exists()


def test_reprocess_all_removes_empty_source_ready_derivative_tree(tmp_path) -> None:
    project, _info = _project_with_raw(tmp_path)
    source_root = project.project_root / SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT
    empty_nested = source_root / "Condition A" / "Control"
    empty_nested.mkdir(parents=True)

    clean_downstream_outputs_for_reprocess_all(project)

    assert not source_root.exists()


def test_clean_downstream_outputs_for_reprocess_all_refuses_external_folder(
    tmp_path,
) -> None:
    project, _info = _project_with_raw(tmp_path)
    external = tmp_path / "outside"
    external.mkdir()
    project.subfolders["stats"] = external

    try:
        clean_downstream_outputs_for_reprocess_all(project)
    except ValueError as exc:
        assert "Refusing to delete unmanaged stats output path" in str(exc)
    else:
        raise AssertionError("Expected external downstream folder cleanup to fail")


def test_reprocess_all_choice_runs_completed_files(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    _write_expected_outputs(plan)
    record_processing_results(
        project,
        plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch",
        user_choice="incremental",
        cancelled=False,
    )
    completed = classify_processing_inputs(project, [info], _settings(), project.event_map)

    assert completed.incremental_files == ()
    assert with_processing_choice(completed, "reprocess_all").run_files == (info.path,)


def test_legacy_reuse_and_native_reprocessing_routes(tmp_path) -> None:
    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    native = plan.states[0].expected_outputs[0]
    assert native.suffix == ".fpvs"
    legacy = native.with_suffix(".xlsx")
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"historical output")
    legacy_plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert legacy_plan.states[0].expected_outputs == (legacy,)
    record_processing_results(
        project, legacy_plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    completed = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert completed.states[0].status == "completed"
    assert with_processing_choice(completed, "incremental").states[0].expected_outputs == (legacy,)

    rerun = with_processing_choice(completed, "reprocess_all")
    assert rerun.states[0].expected_outputs == (native,)
    assert clean_participant_outputs(project, rerun) == [legacy]
    assert not legacy.exists()
    native.write_bytes(b"native output")
    record_processing_results(
        project, rerun,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path)}],
        run_mode="Batch", user_choice="reprocess_all", cancelled=False,
    )
    refreshed = classify_processing_inputs(project, [info], _settings(), project.event_map)
    assert refreshed.states[0].status == "completed"
    assert refreshed.states[0].expected_outputs == (native,)


@pytest.mark.parametrize("cleanup", ["participant", "excluded"])
def test_cleanup_removes_coexisting_anchors_without_reviving_legacy(tmp_path, cleanup) -> None:
    import pandas as pd

    from Main_App.io.condition_data import condition_manifest_frame, write_condition_companion
    from Main_App.io.result_manifest import write_result_manifest

    project, info = _project_with_raw(tmp_path)
    plan = classify_processing_inputs(project, [info], _settings(), project.event_map)
    native = plan.states[0].expected_outputs[0]
    legacy = native.with_suffix(".xlsx")
    native.parent.mkdir(parents=True, exist_ok=True)
    companions = []
    for anchor, value in ((legacy, 1.0), (native, 2.0)):
        descriptor = write_condition_companion(anchor, {
            "BCA (uV)": pd.DataFrame({"Electrode": ["Oz"], "1.2000_Hz": [value]}),
        })
        companions.append(anchor.with_name(descriptor["path"]))
        if anchor == native:
            write_result_manifest(
                anchor, sheet_names=descriptor["sheets"],
                spectral_companion=None, condition_companion=descriptor,
            )
        else:
            with pd.ExcelWriter(anchor, engine="xlsxwriter") as writer:
                condition_manifest_frame(descriptor).to_excel(
                    writer, sheet_name="Condition Data", index=False,
                )
    unrelated = native.with_name("P02_Condition A_Results.fpvs")
    unrelated.write_text("unrelated recording")

    if cleanup == "participant":
        removed = clean_participant_outputs(project, plan)
    else:
        removed = [Path(path) for path in processing_ledger_module._remove_expected_outputs_for_state(
            project, plan.states[0],
        )]

    assert set(removed) == {native, legacy, *companions}
    assert all(not path.exists() for path in removed)
    assert unrelated.exists()


@pytest.mark.parametrize("target,proof,expected", [
    (256, True, "completed"),
    (256, False, "changed_settings"),
    (256, None, "changed_settings"),
    (512, True, "changed_settings"),
    (512, None, "changed_settings"),
])
def test_incremental_recording_needs_correct_grid_and_final_reference(tmp_path, target, proof, expected):
    project, info = _project_with_raw(tmp_path)
    settings = _settings()
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    _write_expected_outputs(plan)
    audit = {
        "source_analysis_span_plan": {"source_grid": {"sfreq_hz": 512}},
        "realized_analysis_span_plan": {"target_grid": {"sfreq_hz": target}},
        "fir_applied": True,
    }
    if proof is not None:
        audit.update(average_reference_applied=proof, reference_requested=True, ref_applied=True)
    record_processing_results(
        project, plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(),
          "file": str(info.path), "audit": audit}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    check = classify_processing_inputs(project, [info], settings, project.event_map)
    assert check.states[0].status == expected
    if expected != "completed":
        assert ("sampling" if target == 512 else "reference") in check.states[0].reason


@pytest.mark.parametrize("field, value, message", [
    ("native_sampling_rate_hz", None, "sampling"),
    ("native_sampling_rate_hz", 42 / 0.07, "sampling"),
    ("analysis_sampling_rate_hz", "bad", "sampling"),
    ("reference_requested", False, "initial reference"),
    ("reference_requested", 1, "initial reference"),
    ("ref_applied", False, "initial reference"),
    ("fir_applied", False, "FIR"),
    ("studio_trigger_edges", None, "Studio trigger"),
    ("studio_trigger_edges", "unknown", "Studio trigger"),
    ("interpolated_channels", biosemi64_geometry_identity()["retained_scalp_channels"][:-2], "donor"),
    ("condition_electrode_interpolation", {"spans": [
        {"interpolated_channels": biosemi64_geometry_identity()["retained_scalp_channels"][:-1]},
    ]}, "donor"),
])
def test_incomplete_recording_evidence_blocks_reuse_and_release(tmp_path, field, value, message):
    settings = _settings()
    project, info = _project_with_raw(tmp_path, preprocessing=settings)
    if field == "studio_trigger_edges":
        project.update_frequency_protocol(FrequencyProtocol.from_recurrence(
            6, 5, oddball_marker_code=55, oddball_marker_code_source="fpvs_studio_import",
        ))
        project.save()
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    _write_expected_outputs(plan)
    audit = {
        "source_analysis_span_plan": {"source_grid": {"sfreq_hz": 512}},
        "realized_analysis_span_plan": {"target_grid": {"sfreq_hz": 256}},
        "fir_applied": True, "average_reference_applied": True,
        "reference_requested": True, "ref_applied": True,
    }
    if field == "studio_trigger_edges":
        audit[field] = "native_byte_v1"
    record_processing_results(
        project, plan, [{"status": "ok", "file": str(info.path), "audit": audit,
                         "geometry": biosemi64_geometry_identity()}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    verify = processing_ledger_module.require_current_preprocessing_qc_settings
    verify(project.project_root, required_processing_ids=("P01",))
    ledger = ledger_store.load_ledger(project.project_root)
    ledger["entries"]["P01"][field] = value
    save_ledger(project.project_root, ledger)
    state, = classify_processing_inputs(project, [info], settings, project.event_map).states
    assert state.status == "changed_settings" and message in state.reason
    with pytest.raises(processing_ledger_module.PreprocessingQcSettingsChangedError, match=message):
        verify(project.project_root, required_processing_ids=("P01",))


def test_recorded_source_revision_invalidates_incremental_reuse_after_same_stat_rewrite(tmp_path):
    from Main_App.io.recording_sources import recording_revision

    project, info = _project_with_raw(tmp_path)
    settings = _settings()
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    _write_expected_outputs(plan)
    record_processing_results(
        project, plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(), "file": str(info.path),
          "source_revision": recording_revision(info.path), "audit": {"fir_applied": True}}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    assert classify_processing_inputs(project, [info], settings, project.event_map).states[0].status == "completed"
    before = info.path.stat()
    info.path.write_bytes(b"new")
    os.utime(info.path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert classify_processing_inputs(project, [info], settings, project.event_map).states[0].status == "changed_raw"
