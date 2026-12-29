from __future__ import annotations

import json
from pathlib import Path

import pytest

from Main_App.projects.fpvs_config_import import (
    FPVSConfigImportError,
    create_project_from_fpvs_config,
    fpvs_config_import_message,
    read_fpvs_config,
)
from Main_App.projects.project import Project
from Main_App.projects import (
    FREQUENCY_PROTOCOL_STATUS_INCOMPLETE,
    FREQUENCY_PROTOCOL_STATUS_READY,
    MANUAL_REMOVED_ELECTRODES_ENABLED_KEY,
    ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT,
    REMOVED_ELECTRODE_DETECTION_CHOICE_SOURCE_FPVS_STUDIO_IMPORT,
)


def _write_fpvs_config(path, *, title: str = "Semantic Categories Test") -> None:
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "project": {
                    "project_id": "semantic-categories-test",
                    "name": title,
                    "template_id": "fpvs_6hz_every5_v1",
                },
                "conditions": [
                    {"condition_id": "condition-1", "name": "Fruit vs Vegetable", "trigger_code": 1},
                    {"condition_id": "condition-2", "name": "Veg vs Fruit", "trigger_code": 2},
                ],
                "triggers": {"oddball_trigger_code": 55},
            }
        ),
        encoding="utf-8",
    )


def test_read_fpvs_config_extracts_title_and_condition_event_map(tmp_path) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)

    imported = read_fpvs_config(config_path)

    assert imported.project_title == "Semantic Categories Test"
    assert imported.event_map == {"Fruit vs Vegetable": 1, "Veg vs Fruit": 2}
    assert imported.manual_removed_electrodes == {}
    assert imported.oddball_marker_code == 55
    assert imported.frequency_protocol is None


def test_read_fpvs_config_extracts_manual_removed_electrodes_map(tmp_path) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["manual_removed_electrodes"] = {
        "p1": "ft7, ft8, p9",
        "P13": ["oz", "O2", "O2"],
        "P14": "",
    }
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    imported = read_fpvs_config(config_path)

    assert imported.manual_removed_electrodes == {
        "p1": ["FT7", "FT8", "P9"],
        "P13": ["Oz", "O2"],
        "P14": [],
    }


def test_read_fpvs_config_extracts_participant_level_removed_electrodes(tmp_path) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["participants"] = [
        {"participant_id": "P01", "excluded_electrodes": "ft7, p9"},
        {"pid": "P02", "physically_removed_electrodes": ["oz"]},
    ]
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    imported = read_fpvs_config(config_path)

    assert imported.manual_removed_electrodes == {
        "P01": ["FT7", "P9"],
        "P02": ["Oz"],
    }


def test_create_project_from_fpvs_config_saves_toolbox_project(tmp_path) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)

    project = create_project_from_fpvs_config(tmp_path / "projects", config_path)

    assert project.name == "Semantic Categories Test"
    assert project.event_map == {"Fruit vs Vegetable": 1, "Veg vs Fruit": 2}
    loaded = Project.load(project.project_root)
    assert loaded.name == "Semantic Categories Test"
    assert loaded.event_map == {"Fruit vs Vegetable": 1, "Veg vs Fruit": 2}
    assert loaded.frequency_protocol.status == FREQUENCY_PROTOCOL_STATUS_INCOMPLETE
    assert loaded.frequency_protocol.oddball_marker_code == 55
    assert (
        loaded.frequency_protocol.oddball_marker_code_source
        == ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT
    )
    assert loaded.preprocessing["harmonic_selection_profile"] == (
        "dzhelyova_poncet_two_consecutive_failures"
    )
    assert loaded.preprocessing["group_significant_electrode_scope"] == (
        "all_scalp_electrodes"
    )


@pytest.mark.parametrize("platform", [None, "biosemi", "biosemi_active_three", "brain_products"])
def test_create_project_from_fpvs_config_seeds_manual_removed_electrodes(tmp_path, platform) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["participants"] = {
        "P01": {"manual_removed_electrodes": ["ft7", "p9"]},
        "P02": {"excluded_electrodes": ""},
    }
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    project = create_project_from_fpvs_config(tmp_path / "projects", config_path, confirmed_platform=platform)

    assert project.preprocessing["removed_electrode_detection_mode"] == "off"
    assert project.preprocessing["auto_detect_removed_electrodes"] is False
    assert project.preprocessing[MANUAL_REMOVED_ELECTRODES_ENABLED_KEY] is True
    assert project.preprocessing["removed_electrode_detection_choice_source"] == (
        REMOVED_ELECTRODE_DETECTION_CHOICE_SOURCE_FPVS_STUDIO_IMPORT
    )
    assert project.preprocessing["manual_removed_electrodes"] == {
        "P01": ["FT7", "P9"],
        "P02": [],
    }
    loaded = Project.load(project.project_root)
    assert loaded.preprocessing["removed_electrode_detection_mode"] == "off"
    assert loaded.preprocessing[MANUAL_REMOVED_ELECTRODES_ENABLED_KEY] is True
    assert loaded.preprocessing["manual_removed_electrodes"] == {
        "P01": ["FT7", "P9"],
        "P02": [],
    }


def test_create_project_from_fpvs_config_ignores_participants_without_electrodes(
    tmp_path,
) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["participants"] = {
        "P01": {"group_id": "control"},
        "P02": {"notes": "no removed electrodes"},
    }
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    project = create_project_from_fpvs_config(tmp_path / "projects", config_path)

    assert project.preprocessing["removed_electrode_detection_mode"] == "off"
    assert project.preprocessing["auto_detect_removed_electrodes"] is False
    assert project.preprocessing["manual_removed_electrodes"] == {}


def test_create_project_from_fpvs_config_uses_unique_folder(tmp_path) -> None:
    projects_root = tmp_path / "projects"
    existing = projects_root / "Semantic Categories Test"
    existing.mkdir(parents=True)
    (existing / "project.json").write_text("{}", encoding="utf-8")
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)

    project = create_project_from_fpvs_config(projects_root, config_path)

    assert project.project_root.name == "Semantic Categories Test 2"


@pytest.mark.parametrize("names", [("1 - Faces", "Faces"), ("Hands/Feet", "Hands-Feet"), ("Straße", "STRASSE")])
def test_import_rejects_conditions_that_share_a_results_folder(tmp_path, names):
    source = tmp_path / "study.fpvsconfig"
    _write_fpvs_config(source)
    payload = json.loads(source.read_bytes())
    for condition, name in zip(payload["conditions"], names):
        condition["name"] = name
    source.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(FPVSConfigImportError, match="same output name"):
        create_project_from_fpvs_config(tmp_path / "Projects", source)
    assert not (tmp_path / "Projects").exists()


def test_changed_export_after_hardware_review_requires_fresh_import(tmp_path):
    source = tmp_path / "study.fpvsconfig"
    _write_fpvs_config(source)
    reviewed = read_fpvs_config(source)
    _write_fpvs_config(source, title="Different experiment")
    with pytest.raises(FPVSConfigImportError, match="changed"):
        create_project_from_fpvs_config(tmp_path / "Projects", source, reviewed)
    assert not (tmp_path / "Projects").exists()


def test_duplicate_json_key_cannot_hide_a_different_marker_code(tmp_path):
    source = tmp_path / "ambiguous.fpvsconfig"
    _write_fpvs_config(source)
    original = source.read_text(encoding="utf-8")
    source.write_text(original.replace('"trigger_code": 1', '"trigger_code": 1, "trigger_code": 11', 1), encoding="utf-8")
    with pytest.raises(FPVSConfigImportError, match="Duplicate JSON key: trigger_code"):
        create_project_from_fpvs_config(tmp_path / "Projects", source)
    assert not (tmp_path / "Projects").exists()


@pytest.mark.parametrize("title", ["CON.notes", "COM¹.session", "Long " + "🧠" * 130])
def test_nonportable_project_title_keeps_its_original_display_name(tmp_path, title):
    source = tmp_path / "study.fpvsconfig"
    _write_fpvs_config(source, title=title)
    project = create_project_from_fpvs_config(tmp_path / "Projects", source)
    assert project.name == title
    assert project.project_root.parent == tmp_path / "Projects"
    assert project.project_root.name != title
    assert len(project.project_root.name.encode("utf-8")) <= 255


@pytest.mark.parametrize("problem", ["failed", "transport", "duplicate_index", "missing", "frame", "wrong_plan_code",
                                     "boolean_code", "code_map", "shortened_run", "coincident", "clock_reversal", "late_start",
                                     "zero_frames", "negative_frames", "boolean_frames", "after_end",
                                     "moved_both", "changed_rate", "short_tail"])
def test_contradictory_marker_evidence_cannot_create_a_completed_project(tmp_path, problem):
    source = tmp_path / "completed.fpvsconfig"
    payload = json.loads((STUDIO_FIXTURES / "v2-completed-biosemi.fpvsconfig").read_bytes())
    completed = payload["completed_session"]
    planned = completed["ordered_runs"][0]["trigger_events"]
    run = completed["acquisition_evidence"]["runs"][0]
    attempts = run["attempted_events"]
    if problem == "failed":
        attempts[2]["status"] = "error"
    elif problem == "transport":
        attempts[2]["backend_name"] = "unicorn_udp"
    elif problem == "duplicate_index":
        attempts[2]["trigger_index"] = attempts[1]["trigger_index"]
    elif problem == "missing":
        attempts.pop(4)
    elif problem == "frame":
        attempts[2]["frame_index"] += 1
    elif problem == "moved_both":
        attempts[2]["frame_index"] = planned[2]["frame_index"] = 91
    elif problem == "changed_rate":
        payload["protocol"]["base_hz"] = 1.5
    elif problem == "short_tail":
        run["completed_frames"] = attempts[-1]["frame_index"] + 1
    elif problem == "coincident":
        attempts[1]["frame_index"] = planned[1]["frame_index"] = 0
    elif problem == "late_start":
        attempts[0]["frame_index"] = planned[0]["frame_index"] = 1
    elif problem == "clock_reversal":
        attempts[2]["time_s"] = attempts[1]["time_s"] / 2
    elif problem == "wrong_plan_code":
        attempts[0]["code"] = planned[0]["code"] = 29
    elif problem == "code_map":
        run["code_map"][1]["code"] = 29
    elif problem in {"zero_frames", "negative_frames", "boolean_frames", "after_end"}:
        run["completed_frames"] = {
            "zero_frames": 0, "negative_frames": -1, "boolean_frames": True, "after_end": attempts[-1]["frame_index"],
        }[problem]
    elif problem == "shortened_run":
        attempts.pop()
        planned.pop()
        run["planned_event_count"] -= 1
    else:
        attempts[0]["code"] = True
    source.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(FPVSConfigImportError, match="marker"):
        create_project_from_fpvs_config(tmp_path / "Projects", source)
    assert not (tmp_path / "Projects").exists()


@pytest.mark.parametrize("filename", ["v2-completed-acticap-128.fpvsconfig", "v2-completed-unicorn.fpvsconfig"])
def test_operator_cannot_replace_declared_recorder_during_import(tmp_path, filename):
    with pytest.raises(FPVSConfigImportError, match="recording system"):
        create_project_from_fpvs_config(tmp_path / "Projects", STUDIO_FIXTURES / filename, confirmed_platform="biosemi")
    assert not (tmp_path / "Projects").exists()


def test_read_fpvs_config_rejects_duplicate_condition_names(tmp_path) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["conditions"][1]["name"] = "Fruit vs Vegetable"
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FPVSConfigImportError, match="Duplicate condition name"):
        read_fpvs_config(config_path)


def test_read_fpvs_config_rejects_fractional_trigger_codes(tmp_path) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["conditions"][0]["trigger_code"] = 1.5
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FPVSConfigImportError, match="trigger_code must be an integer"):
        read_fpvs_config(config_path)


def test_read_fpvs_config_rejects_marker_code_that_collides_with_onset(tmp_path) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["triggers"]["oddball_trigger_code"] = 2
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FPVSConfigImportError, match="condition-onset"):
        read_fpvs_config(config_path)


def test_read_fpvs_config_imports_exact_frequency_protocol(tmp_path) -> None:
    config_path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(config_path)
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    payload["frequency_protocol"] = {
        "presentation_rate_hz": "3",
        "oddball_input_mode": "oddball_every_n",
        "oddball_every_n": 10,
        "expected_analyzed_oddball_cycles": 90,
    }
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    imported = read_fpvs_config(config_path)

    assert imported.frequency_protocol is not None
    assert imported.frequency_protocol.status == FREQUENCY_PROTOCOL_STATUS_READY
    assert imported.frequency_protocol.oddball_every_n == 10
    assert str(imported.frequency_protocol.oddball_rate_hz) == "3/10"
    assert imported.frequency_protocol.expected_analyzed_oddball_cycles == 90
    assert (
        imported.frequency_protocol.oddball_marker_code_source
        == ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT
    )


def _write_current_studio_config(path, *, schema_version="1.2.0") -> dict:
    _write_fpvs_config(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.update(
        schema_version=schema_version,
        experiment_category="fpvs_oddball",
        protocol={"base_hz": 3.0, "oddball_every_n": 10},
        toolbox={
            "project_title": "Semantic Categories Test",
            "event_map": {"Fruit vs Vegetable": 1, "Veg vs Fruit": 2},
            "oddball_trigger_code": 88,
        },
    )
    payload["triggers"]["oddball_trigger_code"] = 88
    for condition in payload["conditions"]:
        condition["sequence_count"] = 1
        condition["oddball_cycle_repeats_per_sequence"] = 146
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


@pytest.mark.parametrize(
    "schema_version",
    [f"1.{minor}.0" for minor in range(1, 16)],
)
def test_current_studio_config_creates_project_with_declared_rates(
    tmp_path, schema_version,
) -> None:
    config_path = tmp_path / "current.fpvsconfig"
    payload = _write_current_studio_config(config_path, schema_version=schema_version)
    # Completed exports use the same setup fields. Planned events are not an FFT span.
    payload["completed_session"] = {"ordered_runs": [{"trigger_events": [{"code": 88}]}]}
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    project = create_project_from_fpvs_config(tmp_path / "projects", config_path)
    loaded = Project.load(project.project_root)

    assert loaded.name == "Semantic Categories Test"
    assert loaded.event_map == {"Fruit vs Vegetable": 1, "Veg vs Fruit": 2}
    protocol = loaded.frequency_protocol
    assert str(protocol.presentation_rate_hz) == "3"
    assert protocol.oddball_every_n == 10
    assert str(protocol.oddball_rate_hz) == "3/10"
    assert protocol.oddball_marker_code == 88
    assert protocol.oddball_marker_code_source == ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT
    assert protocol.expected_analyzed_oddball_cycles == 144
    assert protocol.is_ready
    assert protocol.derived_analyzed_seconds == 480
    assert protocol.analysis_window.maximum_oddball_cycles == 145
    assert protocol.analysis_window.mode == "studio_planned"


@pytest.mark.parametrize("presentations,expected", [(74, 72), (146, 144), (149, 147), (302, 300)])
def test_studio_project_lengths_resolve_independently(tmp_path, presentations, expected) -> None:
    path = tmp_path / "project.fpvsconfig"
    payload = _write_current_studio_config(path)
    payload["protocol"] = {"base_hz": 6, "oddball_every_n": 5}
    for condition in payload["conditions"]:
        condition["oddball_cycle_repeats_per_sequence"] = presentations
    path.write_text(json.dumps(payload), encoding="utf-8")

    project = create_project_from_fpvs_config(tmp_path / "projects", path)
    loaded = Project.load(project.project_root)

    assert loaded.frequency_protocol.expected_analyzed_oddball_cycles == expected
    assert loaded.frequency_protocol.analysis_window.maximum_oddball_cycles == presentations - 1
    assert loaded.frequency_protocol.fingerprint == project.frequency_protocol.fingerprint


@pytest.mark.parametrize("field,value", [
    ("sequence_count", None), ("sequence_count", True),
    ("oddball_cycle_repeats_per_sequence", 0),
    ("oddball_cycle_repeats_per_sequence", 146.5),
])
def test_invalid_studio_window_does_not_write_project(tmp_path, field, value) -> None:
    path = tmp_path / "project.fpvsconfig"
    payload = _write_current_studio_config(path)
    payload["conditions"][0][field] = value
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FPVSConfigImportError, match=field):
        create_project_from_fpvs_config(tmp_path / "projects", path)
    assert not (tmp_path / "projects").exists()


def test_mixed_studio_lengths_fail_before_writing_project(tmp_path) -> None:
    path = tmp_path / "project.fpvsconfig"
    payload = _write_current_studio_config(path)
    payload["conditions"][1]["oddball_cycle_repeats_per_sequence"] = 74
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FPVSConfigImportError, match="same sequence count"):
        create_project_from_fpvs_config(tmp_path / "projects", path)
    assert not (tmp_path / "projects").exists()


def test_studio_sequence_count_is_part_of_the_planned_window(tmp_path) -> None:
    path = tmp_path / "project.fpvsconfig"
    payload = _write_current_studio_config(path)
    for condition in payload["conditions"]:
        condition.update(sequence_count=2, oddball_cycle_repeats_per_sequence=74)
    path.write_text(json.dumps(payload), encoding="utf-8")
    protocol = read_fpvs_config(path).frequency_protocol
    assert protocol.analysis_window.maximum_oddball_cycles == 147
    assert protocol.expected_analyzed_oddball_cycles == 147


@pytest.mark.parametrize("recording", [1.5, {"recording_backend": ["unicorn_udp"]}, {"recording_backend": "unknown"}])
def test_historical_recorder_must_be_valid_before_resolving_its_grid(tmp_path, recording):
    path = tmp_path / "setup.fpvsconfig"
    payload = _write_current_studio_config(path)
    payload["recording"] = recording
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(FPVSConfigImportError, match="recording"):
        read_fpvs_config(path)


@pytest.mark.parametrize("montage", [True, False])
@pytest.mark.parametrize("hz,bound,cycles", [(12.5, 3, 3), (12.5, 10, 10), (12.5, 11, 11), (12.5, 24, 24), (6.4, 29, 16)])
def test_unicorn_window_uses_native_target_before_eeg_review(tmp_path, montage, hz, bound, cycles):
    path = tmp_path / "setup.fpvsconfig"
    payload = json.loads((STUDIO_FIXTURES / "v2-completed-unicorn.fpvsconfig").read_bytes())
    del payload["completed_session"]
    payload["kind"] = "setup"
    if montage:
        payload["recording"]["electrode_montage"] = "unicorn8"
    payload["protocol"]["base_hz"] = hz
    payload["conditions"][0]["oddball_cycle_repeats_per_sequence"] = bound + 1
    path.write_text(json.dumps(payload), encoding="utf-8")

    imported = read_fpvs_config(path)
    assert bool(imported.recording_selection) == montage
    project = create_project_from_fpvs_config(tmp_path / "projects", path, imported, confirmed_platform="unicorn")
    assert project.preprocessing["downsample"] == 250
    notice = fpvs_config_import_message(project)
    assert ("more than 10 analyzed oddball cycles" in notice) == (cycles <= 10)
    for protocol in (imported.frequency_protocol, project.frequency_protocol):
        assert protocol.analysis_window.target_sampling_rate_hz == 250
        assert protocol.expected_analyzed_oddball_cycles == cycles


def test_current_cognitive_load_config_imports_fpvs_protocol(tmp_path) -> None:
    config_path = tmp_path / "current.fpvsconfig"
    payload = _write_current_studio_config(config_path)
    payload["experiment_category"] = "cognitive_load_fpvs"
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    imported = read_fpvs_config(config_path)

    assert imported.frequency_protocol is not None
    assert str(imported.frequency_protocol.oddball_rate_hz) == "3/10"


@pytest.mark.parametrize("schema_version", [None, "1.16.0", "2.0.0", {"version": "1.2.0"}])
def test_unknown_studio_schema_does_not_create_project(tmp_path, schema_version) -> None:
    config_path = tmp_path / "current.fpvsconfig"
    _write_current_studio_config(config_path, schema_version=schema_version)
    projects_root = tmp_path / "projects"

    with pytest.raises(FPVSConfigImportError, match="Unsupported FPVS config schema"):
        create_project_from_fpvs_config(projects_root, config_path)

    assert not projects_root.exists()


@pytest.mark.parametrize("category", ["attentional_blink", "fpvs", "unknown"])
def test_unsupported_studio_category_does_not_create_project(tmp_path, category) -> None:
    config_path = tmp_path / "current.fpvsconfig"
    payload = _write_current_studio_config(config_path)
    payload["experiment_category"] = category
    config_path.write_text(json.dumps(payload), encoding="utf-8")
    projects_root = tmp_path / "projects"

    with pytest.raises(FPVSConfigImportError, match="Unsupported Studio experiment category"):
        create_project_from_fpvs_config(projects_root, config_path)

    assert not projects_root.exists()


@pytest.mark.parametrize(
    "protocol",
    [None, [], {}, {"base_hz": 0, "oddball_every_n": 10},
     {"base_hz": 3, "oddball_every_n": True}, {"base_hz": 3, "oddball_every_n": 1.5}],
)
def test_malformed_current_studio_protocol_is_rejected(tmp_path, protocol) -> None:
    config_path = tmp_path / "current.fpvsconfig"
    payload = _write_current_studio_config(config_path)
    payload["protocol"] = protocol
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FPVSConfigImportError, match="protocol"):
        read_fpvs_config(config_path)


def test_current_studio_config_requires_declared_protocol(tmp_path) -> None:
    config_path = tmp_path / "current.fpvsconfig"
    payload = _write_current_studio_config(config_path)
    del payload["protocol"]
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FPVSConfigImportError, match="missing its protocol"):
        read_fpvs_config(config_path)


def test_studio_config_rejects_ambiguous_protocol_definitions(tmp_path) -> None:
    config_path = tmp_path / "current.fpvsconfig"
    payload = _write_current_studio_config(config_path)
    payload["frequency_protocol"] = {"presentation_rate_hz": 6, "oddball_every_n": 5}
    config_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(FPVSConfigImportError, match="both protocol and frequency_protocol"):
        read_fpvs_config(config_path)


def _write_handoff_v2(path, *, completed=None):
    payload = _write_current_studio_config(path)
    payload.pop("schema_version")
    payload.update(
        format="fpvs-handoff", format_version=2,
        kind="completed_session" if completed is not None else "setup",
        producer={"application": "FPVS Studio", "version": "2.8.2"},
        metadata={"study_note": "Synthetic interoperability fixture"},
    )
    if completed is not None:
        payload["completed_session"] = completed
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def test_handoff_v2_preserves_legacy_processing_identity(tmp_path):
    legacy_path, current_path = tmp_path / "legacy.fpvsconfig", tmp_path / "current.fpvsconfig"
    _write_current_studio_config(legacy_path, schema_version="1.15.0")
    _write_handoff_v2(current_path)
    legacy = create_project_from_fpvs_config(tmp_path / "projects", legacy_path)
    current = create_project_from_fpvs_config(tmp_path / "projects", current_path)
    assert current.frequency_protocol.fingerprint == legacy.frequency_protocol.fingerprint
    assert current.event_map == legacy.event_map
    assert current.preprocessing == legacy.preprocessing


@pytest.mark.parametrize("electrodes", [None, [], ["Fp1", "O2"]])
def test_completed_handoff_preserves_unbound_identity_and_electrodes(tmp_path, electrodes):
    import hashlib

    source = tmp_path / "completed.fpvsconfig"
    completed = {
        "session_id": "synthetic-session", "execution_id": "synthetic-execution",
        "participant_number": "007", "participant_session_number": 2,
        "manual_removed_electrodes": electrodes, "ordered_runs": [],
    }
    payload = _write_handoff_v2(source, completed=completed)
    source_bytes = source.read_bytes()
    project = create_project_from_fpvs_config(tmp_path / "projects", source)
    receipt = project.manifest["tools"]["studio_import"]
    assert receipt["source_sha256"] == hashlib.sha256(source_bytes).hexdigest()
    assert receipt["source_filename"] == source.name
    assert receipt["kind"] == "completed_session"
    assert receipt["recording_association"] == "unreviewed"
    assert receipt["completed_session_review"]["participant_number"] == "007"
    assert receipt["completed_session_review"]["manual_removed_electrodes"] == electrodes
    assert project.participants == {}
    assert project.recordings == {}
    assert project.preprocessing["manual_removed_electrodes"] == {}
    assert not Path(receipt["provenance_file"]).is_absolute()
    saved = json.loads((project.project_root / receipt["provenance_file"]).read_text(encoding="utf-8"))
    assert saved["handoff"]["completed_session"] == completed
    assert saved["handoff"]["metadata"] == payload["metadata"]
    assert "task_assets" not in saved["handoff"]
    assert source.read_bytes() == source_bytes
    message = fpvs_config_import_message(project)
    assert "007, visit 2" in message
    if electrodes:
        assert "Fp1, O2" in message and "after confirming" in message
    elif electrodes == []:
        assert "no removed electrodes" in message

    # The stored path rebases when a user moves a project, and later ordinary
    # saves preserve the import receipt through the canonical manifest owner.
    moved = tmp_path / "Moved Project"
    project.project_root.rename(moved)
    loaded = Project.load(moved)
    loaded.save()
    assert (loaded.project_root / receipt["provenance_file"]).is_file()
    assert loaded.manifest["tools"]["studio_import"] == receipt


def test_import_provenance_failure_does_not_publish_project(tmp_path, monkeypatch):
    from Main_App.projects import fpvs_config_import

    source = tmp_path / "setup.fpvsconfig"
    _write_handoff_v2(source)

    def fail(*_):
        raise OSError("Synthetic disk failure")

    monkeypatch.setattr(fpvs_config_import, "_write_import_provenance", fail)
    destination = tmp_path / "projects"
    with pytest.raises(OSError, match="Synthetic disk failure"):
        create_project_from_fpvs_config(destination, source)
    assert list(destination.iterdir()) == []


def test_import_publication_retries_temporary_windows_directory_lock(tmp_path, monkeypatch):
    import importlib

    atomic_module = importlib.import_module("Main_App.io.atomic_write")
    original_rename = atomic_module.os.rename
    attempts = []

    def transient_lock(source, target):
        attempts.append((source, target))
        if len(attempts) == 1:
            raise PermissionError("Synthetic transient file scanner lock")
        return original_rename(source, target)

    source = tmp_path / "setup.fpvsconfig"
    _write_handoff_v2(source)
    monkeypatch.setattr(atomic_module.os, "rename", transient_lock)
    project = create_project_from_fpvs_config(tmp_path / "projects", source)
    # Windows scanners may add another real lock after the injected one.
    assert 2 <= len(attempts) <= 6
    assert all(attempt == attempts[0] for attempt in attempts)
    assert project.manifest_path.is_file()


@pytest.mark.parametrize("content", [b"\xff", b'{"value": NaN}', b'{"value": Infinity}'])
def test_invalid_encoding_or_nonfinite_json_fails_without_project(tmp_path, content):
    source = tmp_path / "invalid.fpvsconfig"
    source.write_bytes(content)
    with pytest.raises(FPVSConfigImportError, match="not valid JSON"):
        create_project_from_fpvs_config(tmp_path / "projects", source)
    assert not (tmp_path / "projects").exists()


STUDIO_FIXTURES = Path(__file__).parents[1] / "fixtures" / "studio_handoff"


@pytest.mark.parametrize("filename", [
    "v2-setup.fpvsconfig", "v2-completed-biosemi.fpvsconfig",
    "v2-completed-unicorn.fpvsconfig",
])
def test_real_studio_producer_fixture_creates_toolbox_project(tmp_path, filename):
    source = STUDIO_FIXTURES / filename
    project = create_project_from_fpvs_config(tmp_path / "projects", source)
    assert project.name == "Shared handoff fixture"
    assert project.event_map == {"Words": 1}
    assert project.frequency_protocol.expected_analyzed_oddball_cycles == 144
    assert project.frequency_protocol.analysis_window.maximum_oddball_cycles == 145
    receipt = project.manifest["tools"]["studio_import"]
    assert receipt["producer"]["application"] == "FPVS Studio"
    saved = json.loads((project.project_root / receipt["provenance_file"]).read_text(encoding="utf-8"))
    source_payload = json.loads(source.read_text(encoding="utf-8"))
    if receipt["kind"] == "completed_session":
        assert saved["handoff"]["completed_session"] == source_payload["completed_session"]
        assert receipt["completed_session_review"]["manual_removed_electrodes"] == ["P9", "P10"]
        assert project.preprocessing["manual_removed_electrodes"] == {}


@pytest.mark.parametrize("platform", ["unicorn", "biosemi"])
def test_direct_import_without_cap_keeps_recorder_unconfirmed(tmp_path, platform):
    from Main_App.projects.hardware import require_hardware_ready, resolve_hardware

    config = STUDIO_FIXTURES / f"v2-completed-{platform}.fpvsconfig"
    project = create_project_from_fpvs_config(tmp_path / "projects", config)
    settings = project.preprocessing
    choice = resolve_hardware(settings)
    assert choice.platform == platform and not choice.confirmed and choice.source == "fpvs_studio_import"
    assert settings["downsample"] == project.frequency_protocol.analysis_window.target_sampling_rate_hz
    assert settings["electrode_mapping_profile"] == "anatomical_labels"
    with pytest.raises(ValueError, match="Confirm"):
        require_hardware_ready(settings)


@pytest.mark.parametrize("declared", [True, False])
@pytest.mark.parametrize("electrodes", [[], ["Oz"]])
def test_unicorn_import_cannot_discard_requested_removals(tmp_path, declared, electrodes):
    config = tmp_path / "setup.fpvsconfig"
    payload = _write_current_studio_config(config)
    if declared:
        payload["recording"] = {"recording_backend": "unicorn_udp"}
    payload["manual_removed_electrodes"] = {"003": electrodes}
    config.write_text(json.dumps(payload), encoding="utf-8")
    root = tmp_path / "projects"
    if electrodes:
        with pytest.raises(FPVSConfigImportError, match="Unicorn.*eight"):
            create_project_from_fpvs_config(root, config, confirmed_platform="unicorn")
        assert not list(root.rglob("project.json"))
    else:
        project = create_project_from_fpvs_config(root, config, confirmed_platform="unicorn")
        assert not project.preprocessing[MANUAL_REMOVED_ELECTRODES_ENABLED_KEY]


def test_real_studio_frequency_fixture_reports_scientific_limit(tmp_path):
    with pytest.raises(FPVSConfigImportError, match="[Ff]requenc"):
        create_project_from_fpvs_config(
            tmp_path / "projects", STUDIO_FIXTURES / "v2-condition-frequency.fpvsconfig",
        )
    assert not (tmp_path / "projects").exists()


@pytest.mark.parametrize("filename,platform,montage", [
    ("v2-setup-active-three-radial.fpvsconfig", "biosemi_active_three", "biosemi128"),
    ("v2-completed-acticap-128.fpvsconfig", "brain_products", "brainproducts_acticap_gacs_128"),
])
def test_studio_export_selects_processing_montage_on_reopen(tmp_path, filename, platform, montage):
    from Main_App.io.acquisition_metadata import resolve_recording_contract

    project = create_project_from_fpvs_config(tmp_path / "projects", STUDIO_FIXTURES / filename)
    saved = Project.load(project.project_root).preprocessing
    assert saved["hardware_confirmed"] is True
    assert saved["hardware_platform"] == platform
    assert saved["electrode_montage"] == montage
    assert resolve_recording_contract(saved).montage_id == montage


@pytest.mark.parametrize("base, step", [(3.24, 18), (4.44, 13), (1.08, 55)])
def test_studio_refresh_uses_the_producers_half_frame_decision(tmp_path, base, step):
    source = tmp_path / "half-frame.fpvsconfig"
    payload = json.loads((STUDIO_FIXTURES / "v2-completed-unicorn-60-02.fpvsconfig").read_bytes())
    payload["protocol"]["base_hz"] = base
    completed = payload["completed_session"]
    completed["refresh_hz"] = payload["display"]["preferred_refresh_hz"] = 59.94
    plan = completed["ordered_runs"][0]["trigger_events"]
    actual = completed["acquisition_evidence"]["runs"][0]
    for i, (event, sent) in enumerate(zip(plan[1:], actual["attempted_events"][1:], strict=True), 1):
        sent["frame_index"] = event["frame_index"] = (i * 5 - 1) * step
    actual["completed_frames"] = (len(plan) - 1) * 5 * step
    source.write_text(json.dumps(payload), encoding="utf-8")
    imported = read_fpvs_config(source)
    cadence = imported.presentation_cadence
    assert float(imported.frequency_protocol.presentation_rate_hz) == base
    assert cadence["configured_schedule"]["frames_per_stimulus"] == step
    assert cadence["compiled_runs"][0]["frames_per_stimulus"] == step


def test_compiled_studio_cadence_is_retained_separately_from_fft_protocol(tmp_path):
    source = STUDIO_FIXTURES / "v2-completed-unicorn-60-02.fpvsconfig"
    source_bytes = source.read_bytes()
    payload = json.loads(source_bytes)
    completed = payload["completed_session"]
    project = create_project_from_fpvs_config(tmp_path / "projects", source)
    nominal_payload = json.loads(source_bytes)
    nominal_payload["display"]["preferred_refresh_hz"] = 60.0
    nominal_payload["completed_session"]["refresh_hz"] = 60.0
    nominal_path = tmp_path / "nominal.fpvsconfig"
    nominal_path.write_text(json.dumps(nominal_payload), encoding="utf-8")
    nominal = read_fpvs_config(nominal_path)
    assert project.frequency_protocol.presentation_rate_hz == 6
    assert float(project.frequency_protocol.oddball_rate_hz) == 1.2
    assert project.frequency_protocol.fingerprint == nominal.frequency_protocol.fingerprint
    receipt = project.manifest["tools"]["studio_import"]
    expected_schedule = {
        "frames_per_stimulus": 10, "frames_per_oddball": 50,
        "base_hz": 6.002, "oddball_hz": 1.2004,
    }
    assert receipt["presentation_cadence"] == {
        "requested_base_hz": 6.0,
        "requested_oddball_hz": 1.2,
        "configured_refresh_hz": 60.02,
        "compiled_refresh_hz": 60.02,
        "compiled_run_count": 1,
        "completed_run_count": 1,
        "compiled_schedule": expected_schedule,
    }
    provenance = json.loads((project.project_root / receipt["provenance_file"]).read_bytes())
    assert provenance["handoff"]["display"] == payload["display"]
    assert provenance["handoff"]["completed_session"] == completed
    assert provenance["presentation_cadence"]["compiled_runs"] == [{
        **{key: completed["ordered_runs"][0][key] for key in ("run_id", "condition_id", "condition_name")},
        **expected_schedule,
    }]
    assert not project.recordings
    project.save()
    reloaded = Project.load(project.project_root)
    assert reloaded.manifest["tools"]["studio_import"] == receipt
    assert reloaded.frequency_protocol.fingerprint == nominal.frequency_protocol.fingerprint
    assert source.read_bytes() == source_bytes
    message = fpvs_config_import_message(reloaded)
    assert "60.02 Hz is approximate for a nominal 60 Hz FPVS protocol" in message
    assert "software bench observed about 37 ms" in message
    assert "0.0004 Hz above the nominal" in message
    assert "markers recorded in the EEG file" in message
    assert "compiled frame schedule gives 6.002 Hz base and 1.2004 Hz oddball" in message
    assert "standard FFT uses the requested 6 Hz base and 1.2 Hz oddball" in message


def test_studio_setup_cadence_is_an_estimate_and_keeps_nominal_target(tmp_path):
    source = tmp_path / "configured.fpvsconfig"
    payload = _write_handoff_v2(source)
    payload["protocol"] = {"base_hz": 6.0, "oddball_every_n": 5}
    payload["display"] = {"preferred_refresh_hz": 60.02}
    source.write_text(json.dumps(payload), encoding="utf-8")

    project = create_project_from_fpvs_config(tmp_path / "projects", source)
    cadence = project.manifest["tools"]["studio_import"]["presentation_cadence"]
    assert cadence["configured_refresh_hz"] == 60.02
    assert cadence["configured_schedule"]["oddball_hz"] == 1.2004
    assert "compiled_refresh_hz" not in cadence
    assert float(project.frequency_protocol.oddball_rate_hz) == 1.2
    message = fpvs_config_import_message(project)
    assert "60.02 Hz is approximate" in message
    assert "estimated frame schedule" in message


@pytest.mark.parametrize("field", [
    "stimulus_order_seed", "fixation_count_seed", "fixation_onset_seed",
    "condition_presentation_index", "boolean", "version", "missing", "range", "condition",
])
def test_studio_receipt_verifies_presentation_and_fixation_seeds(tmp_path, field):
    source = tmp_path / "changed.fpvsconfig"
    payload = json.loads((STUDIO_FIXTURES / "v2-completed-biosemi.fpvsconfig").read_bytes())
    completed = payload["completed_session"]
    run = completed["ordered_runs"][0]
    saved = run["randomization"]
    if field == "condition":
        run["condition_id"] = completed["block_orders"][0][0] = "different"
    elif field == "version":
        saved["algorithm_version"] = completed["randomization_algorithm_version"] = 7
    elif field == "boolean":
        saved["fixation_count_seed"] = True
    elif field == "missing":
        del saved["fixation_onset_seed"]
    elif field == "range":
        completed["session_seed"] = completed["randomization_seeds"]["condition_order_seed"] = 2**31
        saved["seeds"]["condition_order_seed"] = 2**31
    else:
        saved[field] += 1
        if field == "stimulus_order_seed":
            run["random_seed"] += 1
    source.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(FPVSConfigImportError, match="Studio.*(seed|randomization)"):
        read_fpvs_config(source)


def test_compiled_studio_cadence_uses_completed_refresh_and_reports_partial_run_coverage(tmp_path):
    source = tmp_path / "partial-cadence.fpvsconfig"
    payload = json.loads((STUDIO_FIXTURES / "v2-completed-unicorn-60-02.fpvsconfig").read_bytes())
    payload["display"]["preferred_refresh_hz"] = 60.0
    completed = payload["completed_session"]
    first_run = completed["ordered_runs"][0]
    completed["ordering_policy"] = "randomized_blocks"
    completed["block_orders"].append([first_run["condition_id"]])
    second_run = {**first_run, "run_id": "run-without-schedule", "trigger_events": [],
                  "block_index": 1, "global_order_index": 1,
                  "random_seed": 527888552,
                  "randomization": {**first_run["randomization"], "condition_presentation_index": 2,
                                    "stimulus_order_seed": 527888552, "fixation_count_seed": 2048369176,
                                    "fixation_onset_seed": 626815072}}
    completed["ordered_runs"].append(second_run)
    evidence_runs = completed["acquisition_evidence"]["runs"]
    first_attempts = evidence_runs[0]["attempted_events"]
    evidence_runs.append({**evidence_runs[0], "run_id": second_run["run_id"], "attempted_events": [
        dict(event, trigger_index=len(first_attempts) + i) for i, event in enumerate(first_attempts)
    ]})
    source.write_text(json.dumps(payload), encoding="utf-8")

    project = create_project_from_fpvs_config(tmp_path / "projects", source)
    receipt = project.manifest["tools"]["studio_import"]
    cadence = receipt["presentation_cadence"]
    assert cadence["configured_refresh_hz"] == 60.0
    assert cadence["compiled_refresh_hz"] == 60.02
    assert cadence["compiled_schedule"]["oddball_hz"] == 1.2004
    assert cadence["compiled_run_count"] == 1
    assert cadence["completed_run_count"] == 2
    assert "1.2004 Hz oddball for 1 of 2 runs" in fpvs_config_import_message(project)
    provenance = json.loads((project.project_root / receipt["provenance_file"]).read_bytes())
    assert provenance["presentation_cadence"]["configured_schedule"]["oddball_hz"] == 1.2
    assert [
        run["run_id"] for run in provenance["presentation_cadence"]["compiled_runs"]
    ] == [first_run["run_id"]]


@pytest.mark.parametrize("issue", [
    "missing", "wrong_gap", "wrong_code", "unknown_condition", "late_start", "start_code",
    "start_label", "missing_start", "short", "extra", "boolean_frame",
])
def test_completed_studio_cadence_requires_matching_planned_frames(tmp_path, issue):
    source = tmp_path / "incomplete-cadence.fpvsconfig"
    payload = json.loads((STUDIO_FIXTURES / "v2-completed-unicorn-60-02.fpvsconfig").read_bytes())
    # Older completed configurations can lack an acquisition evidence block.
    del payload["completed_session"]["acquisition_evidence"]
    run = payload["completed_session"]["ordered_runs"][0]
    if issue == "missing":
        del run["trigger_events"]
    elif issue == "wrong_gap":
        run["trigger_events"][2]["frame_index"] += 1
    elif issue == "wrong_code":
        run["trigger_events"][2]["code"] = 56
    elif issue == "late_start":
        run["trigger_events"][0]["frame_index"] = 1
    elif issue == "start_code":
        run["trigger_events"][0]["code"] = 56
    elif issue == "start_label":
        run["trigger_events"][0]["label"] = "unknown"
    elif issue == "boolean_frame":
        run["trigger_events"][0]["frame_index"] = False
    elif issue == "missing_start":
        run["trigger_events"].pop(0)
    elif issue == "short":
        run["trigger_events"].pop()
    elif issue == "extra":
        run["trigger_events"].append({"frame_index": 7199, "code": 87, "label": "unknown"})
    else:
        # The run's schedule is intact, but its condition is absent from this setup.
        payload["conditions"][0]["condition_id"] = "other"
    payload["display"]["preferred_refresh_hz"] = 60.0
    source.write_text(json.dumps(payload), encoding="utf-8")

    project = create_project_from_fpvs_config(tmp_path / "projects", source)
    cadence = project.manifest["tools"]["studio_import"]["presentation_cadence"]
    assert cadence["configured_refresh_hz"] == 60.0
    assert cadence["compiled_refresh_hz"] == 60.02
    assert "compiled_schedule" not in cadence
    assert "configured_schedule" not in cadence
    message = fpvs_config_import_message(project)
    assert "60.02 Hz is approximate" in message
    assert "compiled frame schedule" not in message


def test_completed_studio_warning_uses_compiled_refresh_even_if_configured_differs(tmp_path):
    source = tmp_path / "compiled-60.fpvsconfig"
    payload = json.loads((STUDIO_FIXTURES / "v2-completed-unicorn-60-02.fpvsconfig").read_bytes())
    payload["completed_session"]["refresh_hz"] = 60.0
    source.write_text(json.dumps(payload), encoding="utf-8")

    project = create_project_from_fpvs_config(tmp_path / "projects", source)
    assert "60.02 Hz is approximate" not in fpvs_config_import_message(project)


def test_historical_completed_producer_shape_imports_without_version_block(tmp_path):
    payload = json.loads((STUDIO_FIXTURES / "v2-completed-biosemi.fpvsconfig").read_text(encoding="utf-8"))
    for field in ("format", "format_version", "kind", "metadata"):
        payload.pop(field)
    payload["schema_version"] = "1.13.0"
    source = tmp_path / "historical.fpvsconfig"
    source.write_text(json.dumps(payload), encoding="utf-8")
    project = create_project_from_fpvs_config(tmp_path / "projects", source)
    assert project.frequency_protocol.expected_analyzed_oddball_cycles == 144
    assert project.manifest["tools"]["studio_import"]["kind"] == "completed_session"


@pytest.mark.parametrize("code", [58, 59])
@pytest.mark.parametrize("role", ["onset", "oddball", "condition", "recording"])
def test_studio_save_reserves_boundary_codes(tmp_path, code, role):
    path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(path)
    project = create_project_from_fpvs_config(tmp_path / "projects", path)
    if role == "onset":
        project.event_map["Fruit vs Vegetable"] = code
    elif role == "oddball":
        project.frequency_protocol = project.frequency_protocol.with_oddball_marker_code(
            code, source=ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT,
        )
    elif role == "recording":
        project.frequency_protocol = project.frequency_protocol.with_recording_oddball_marker_codes(
            {"P01": {1: code, 2: 55}},
        )
    else:
        project.frequency_protocol = project.frequency_protocol.with_condition_oddball_marker_codes({1: code})
    with pytest.raises(ValueError, match="FPVS Studio reserves"):
        project.save()
    loaded = Project.load(project.project_root)
    assert loaded.event_map["Fruit vs Vegetable"] == 1
    assert loaded.frequency_protocol.oddball_marker_code == 55
    assert not loaded.frequency_protocol.condition_oddball_marker_codes


def test_historical_studio_assignments_remain_readable_and_saveable(tmp_path):
    path = tmp_path / "project.fpvsconfig"
    _write_fpvs_config(path)
    data = json.loads(path.read_text())
    data["conditions"][0]["trigger_code"] = 58
    data["triggers"]["oddball_trigger_code"] = 59
    path.write_text(json.dumps(data))
    project = create_project_from_fpvs_config(tmp_path / "projects", path)
    loaded = Project.load(project.project_root)
    loaded.save()
    assert loaded.event_map["Fruit vs Vegetable"] == 58
    assert loaded.frequency_protocol.oddball_marker_code == 59
