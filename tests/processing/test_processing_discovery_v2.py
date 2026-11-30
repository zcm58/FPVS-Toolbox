from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import Main_App.gui.processing_inputs as processing_inputs_module
import Main_App.processing.processing_controller as processing_controller_module
from Main_App.gui.processing_inputs import validate_inputs
from Main_App.processing.processing_controller import (
    RawFileInfo,
    discover_raw_files,
    participant_review_rows,
    prepare_batch_file_infos,
    prepare_batch_files,
    raw_file_info_for_path,
    register_participants,
    prepare_raw_registration_review,
    commit_raw_registration_review,
    validate_repeated_recording_sources_for_processing,
)
from Main_App.projects.project import Project


def _build_group_project(tmp_path: Path, groups: dict[str, dict[str, Any]]) -> Project:
    project_root = tmp_path / "project"
    project_root.mkdir()
    project = Project.load(project_root)
    first_group = next(iter(groups.values()))
    first_folder = first_group["raw_input_folder"]
    project.input_folder = first_folder
    project.groups = groups
    project.participants = {}
    project.save()
    return project


def _build_repeated_project(tmp_path: Path) -> tuple[Project, dict[str, Path]]:
    raw_root = tmp_path / "raw"
    folders = {
        "bc_luteal": raw_root / "BC" / "Luteal",
        "bc_follicular": raw_root / "BC" / "Follicular",
        "control_luteal": raw_root / "Control" / "Luteal",
        "control_follicular": raw_root / "Control" / "Follicular",
    }
    for folder in folders.values():
        folder.mkdir(parents=True)
    project = _build_group_project(
        tmp_path,
        {
            "bc": {
                "label": "Birth control",
                "folder_name": "Birth Control",
                "raw_input_folder": raw_root / "BC",
            },
            "control": {
                "label": "No birth control",
                "folder_name": "Control",
                "raw_input_folder": raw_root / "Control",
            },
        },
    )
    project.sessions = {
        "luteal": {"label": "Luteal (Visit 1)", "visit_index": 1},
        "follicular": {"label": "Follicular (Visit 2)", "visit_index": 2},
    }
    project.recording_sources = {
        source_id: {
            "group_id": source_id.split("_", 1)[0],
            "session_id": source_id.split("_", 1)[1],
            "raw_input_folder": folder,
        }
        for source_id, folder in folders.items()
    }
    project.recordings = {}
    project.save()
    return project, folders


def test_prepare_batch_files_multigroup_does_not_fallback_to_input_folder(tmp_path) -> None:
    fallback_input = tmp_path / "fallback"
    fallback_input.mkdir()
    (fallback_input / "P99.bdf").write_bytes(b"")
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)

    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )
    project.input_folder = fallback_input

    assert prepare_batch_files(project) == []


def test_recording_models_keep_historical_pickle_lookups():
    import pickle

    from Main_App.processing import recording_discovery, recording_registration

    for model in (recording_discovery.RawFileInfo, recording_registration.ParticipantReviewRow,
                  recording_registration.RawRegistrationReview):
        # Protocol 0 GLOBAL opcode, as written with the old module name.
        historical_global = f"cMain_App.processing.processing_controller\n{model.__name__}\n.".encode("ascii")
        assert pickle.loads(historical_global) is model


@pytest.mark.parametrize("repeated", [False, True])
def test_failed_membership_save_can_be_retried(tmp_path, monkeypatch, repeated):
    from Main_App.projects import project as project_module

    if repeated:
        project, folders = _build_repeated_project(tmp_path)
        folder = folders["bc_luteal"]
    else:
        folder = tmp_path / "raw"
        folder.mkdir()
        project = _build_group_project(tmp_path, {
            "bc": {"label": "BC", "folder_name": "BC", "raw_input_folder": folder},
        })
    (folder / "P01_BC.bdf").touch()
    files = discover_raw_files(project)
    before = project.manifest_path.read_bytes()

    def deny_write(*_args):
        raise PermissionError("manifest is read-only")

    with monkeypatch.context() as patch:
        patch.setattr(project_module, "_write_manifest_if_changed", deny_write)
        with pytest.raises(PermissionError, match="read-only"):
            register_participants(project, files)
    assert project.participants == project.recordings == {}
    assert project.manifest_path.read_bytes() == before
    project.save()
    reopened = Project.load(project.project_root)
    assert reopened.participants == reopened.recordings == {}
    assert register_participants(project, files)
    reopened = Project.load(project.project_root)
    assert list(reopened.participants) == ["P01"]
    assert list(reopened.recordings) == (["P01__luteal"] if repeated else [])


def test_discover_raw_files_enumerates_every_registered_group(tmp_path) -> None:
    control_dir = tmp_path / "raw" / "Control"
    treatment_dir = tmp_path / "raw" / "Treatment"
    control_dir.mkdir(parents=True)
    treatment_dir.mkdir()
    control_file = control_dir / "P01.bdf"
    treatment_file = treatment_dir / "P02.bdf"
    control_file.write_bytes(b"")
    treatment_file.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
            "treatment": {
                "label": "Treatment",
                "folder_name": "Treatment",
                "raw_input_folder": treatment_dir,
            },
        },
    )

    files = discover_raw_files(project)

    assert [(info.path, info.subject_id, info.group) for info in files] == [
        (control_file.resolve(), "P01", "control"),
        (treatment_file.resolve(), "P02", "treatment"),
    ]


def test_repeated_discovery_preserves_two_recordings_for_one_participant(
    tmp_path: Path,
) -> None:
    project, folders = _build_repeated_project(tmp_path)
    luteal = folders["bc_luteal"] / "P01_BC_L.bdf"
    follicular = folders["bc_follicular"] / "P01_BC_F.bdf"
    luteal.write_bytes(b"")
    follicular.write_bytes(b"")

    files = discover_raw_files(project)

    assert [info.subject_id for info in files] == ["P01", "P01"]
    assert {info.recording_id for info in files} == {
        "P01__luteal",
        "P01__follicular",
    }
    assert {info.session_id for info in files} == {"luteal", "follicular"}
    assert {info.group for info in files} == {"bc"}
    assert [row.status for row in participant_review_rows(project, files)] == [
        "New participant and recording",
        "New participant and recording",
    ]

    assert register_participants(project, files) is True
    saved = json.loads(
        (project.project_root / "project.json").read_text(encoding="utf-8")
    )
    assert saved["schema_version"] == "2.2.0"
    assert saved["participants"] == {"P01": {"group_id": "bc"}}
    assert set(saved["recordings"]) == {"P01__luteal", "P01__follicular"}
    assert all(
        row["participant_id"] == "P01"
        for row in saved["recordings"].values()
    )


@pytest.mark.parametrize("groups_locked", [False, True])
def test_registered_raw_path_preserves_participant_identity(
    tmp_path: Path, groups_locked: bool,
) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    raw_file = raw_dir / "SC_P10.bdf"
    raw_file.write_bytes(b"")
    project = _build_group_project(tmp_path, {
        "semantic": {
            "label": "Semantic", "folder_name": "Semantic",
            "raw_input_folder": raw_dir,
        },
    })
    project.participants = {
        "SCP10": {"group_id": "semantic", "raw_file": raw_file},
    }
    project.groups_locked = groups_locked
    project.save()
    manifest_before = (project.project_root / "project.json").read_bytes()

    files = discover_raw_files(project)

    assert [(info.subject_id, info.output_stem) for info in files] == [
        ("SCP10", "SCP10"),
    ]
    assert raw_file_info_for_path(project, raw_file) == files[0]
    assert participant_review_rows(project, files) == []
    assert register_participants(project, files) is False
    assert (project.project_root / "project.json").read_bytes() == manifest_before


def test_registered_raw_identity_still_rejects_duplicate_participants(
    tmp_path: Path,
) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    registered = raw_dir / "SC_P10.bdf"
    registered.write_bytes(b"")
    (raw_dir / "SCP10.bdf").write_bytes(b"")
    project = _build_group_project(tmp_path, {
        "semantic": {
            "label": "Semantic", "folder_name": "Semantic",
            "raw_input_folder": raw_dir,
        },
    })
    project.participants = {
        "SCP10": {"group_id": "semantic", "raw_file": registered},
    }

    with pytest.raises(ValueError, match="Duplicate participant ID"):
        discover_raw_files(project)


def test_registered_raw_path_cannot_belong_to_two_participants(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    registered = raw_dir / "SC_P10.bdf"
    registered.write_bytes(b"")
    project = _build_group_project(tmp_path, {
        "semantic": {
            "label": "Semantic", "folder_name": "Semantic",
            "raw_input_folder": raw_dir,
        },
    })
    project.participants = {
        participant_id: {"group_id": "semantic", "raw_file": registered}
        for participant_id in ("SCP10", "P10")
    }

    with pytest.raises(ValueError, match="same raw_file"):
        discover_raw_files(project)
    with pytest.raises(ValueError, match="same raw_file"):
        raw_file_info_for_path(project, registered)


def test_repeated_registered_raw_path_preserves_participant_and_recording_identity(
    tmp_path: Path,
) -> None:
    project, folders = _build_repeated_project(tmp_path)
    project.participants = {
        "SCP10": {"group_id": "bc"}, "SCP20": {"group_id": "control"},
    }
    for source_id, folder in folders.items():
        group_id, session_id = source_id.split("_", 1)
        participant_id = "SCP10" if group_id == "bc" else "SCP20"
        raw_file = folder / f"SC_P{participant_id[-2:]}.bdf"
        raw_file.write_bytes(b"")
        project.recordings[f"{participant_id}__{session_id}"] = {
            "participant_id": participant_id, "session_id": session_id,
            "source_id": source_id, "raw_file": raw_file,
            "visit_index": project.sessions[session_id]["visit_index"],
        }
    project.groups_locked = True
    project.save()
    manifest_before = (project.project_root / "project.json").read_bytes()

    files = discover_raw_files(project)

    assert {(info.subject_id, info.recording_id) for info in files} == {
        (participant_id, f"{participant_id}__{session_id}")
        for participant_id in ("SCP10", "SCP20")
        for session_id in ("luteal", "follicular")
    }
    assert raw_file_info_for_path(project, files[0].path) == files[0]
    report = validate_repeated_recording_sources_for_processing(project, files)
    assert report is not None
    assert {row.participant_id for row in report.rows} == {"SCP10", "SCP20"}
    assert {row.recording_id for row in report.rows} == set(project.recordings)
    assert prepare_raw_registration_review(project).review_rows == ()
    assert (project.project_root / "project.json").read_bytes() == manifest_before


def test_repeated_discovery_allows_a_missing_session_but_rejects_group_drift(
    tmp_path: Path,
) -> None:
    project, folders = _build_repeated_project(tmp_path)
    (folders["bc_luteal"] / "P17_BC_L.bdf").write_bytes(b"")

    assert [info.session_id for info in discover_raw_files(project)] == ["luteal"]

    (folders["control_follicular"] / "P17_CG_F.bdf").write_bytes(b"")
    with pytest.raises(ValueError, match="cannot change between-participant group"):
        discover_raw_files(project)


def test_processing_start_preflight_keeps_missing_visits_as_warnings(
    tmp_path: Path,
) -> None:
    project, folders = _build_repeated_project(tmp_path)
    (folders["bc_luteal"] / "P01_BC_L.bdf").write_bytes(b"")
    (folders["bc_follicular"] / "P01_BC_F.bdf").write_bytes(b"")
    (folders["control_luteal"] / "P02_C_L.bdf").write_bytes(b"")
    (folders["control_follicular"] / "P03_C_F.bdf").write_bytes(b"")

    files = prepare_batch_file_infos(project)
    report = validate_repeated_recording_sources_for_processing(project, files)

    assert report is not None
    assert report.is_blocked is False
    assert {issue.code for issue in report.warnings} == {
        "incomplete_recording_pair"
    }
    assert {row.participant_id for row in report.rows} == {"P01", "P02", "P03"}


def test_processing_start_preflight_blocks_empty_declared_source_cell(
    tmp_path: Path,
) -> None:
    project, folders = _build_repeated_project(tmp_path)
    (folders["bc_luteal"] / "P01_BC_L.bdf").write_bytes(b"")
    (folders["bc_follicular"] / "P01_BC_F.bdf").write_bytes(b"")
    (folders["control_luteal"] / "P02_C_L.bdf").write_bytes(b"")

    files = prepare_batch_file_infos(project)
    with pytest.raises(ValueError, match="empty_source_cell"):
        validate_repeated_recording_sources_for_processing(project, files)


def test_validate_inputs_blocks_new_filename_token_conflict_before_registration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, folders = _build_repeated_project(tmp_path)
    (folders["bc_luteal"] / "P01_BC_L.bdf").write_bytes(b"")
    (folders["bc_follicular"] / "P02_BC_F.bdf").write_bytes(b"")
    (folders["control_luteal"] / "P03_C_F.bdf").write_bytes(b"")
    conflict = folders["control_follicular"] / "P22_BC_F.bdf"
    conflict.write_bytes(b"")
    critical_messages: list[str] = []
    discovery_called = False
    registration_called = False
    real_discovery = processing_inputs_module.prepare_batch_file_infos

    def tracked_discovery(target: Project) -> list[RawFileInfo]:
        nonlocal discovery_called
        discovery_called = True
        return real_discovery(target)

    def unexpected_registration(
        _project: Project,
        _files: list[RawFileInfo],
    ) -> bool:
        nonlocal registration_called
        registration_called = True
        return True

    def unexpected_recursive_scan(_path: Path, _pattern: str):
        raise AssertionError("processing-start validation must not call Path.rglob")

    monkeypatch.setattr(
        processing_inputs_module,
        "prepare_batch_file_infos",
        tracked_discovery,
    )
    monkeypatch.setattr(
        processing_inputs_module,
        "register_participants",
        unexpected_registration,
    )
    monkeypatch.setattr(Path, "rglob", unexpected_recursive_scan)
    monkeypatch.setattr(
        processing_inputs_module.QMessageBox,
        "critical",
        lambda _host, _title, message: critical_messages.append(str(message)),
    )
    host = SimpleNamespace(
        currentProject=project,
        file_mode=SimpleNamespace(get=lambda: "Batch"),
        data_paths=[],
        log=lambda *_args, **_kwargs: None,
    )

    assert validate_inputs(host) is False
    assert discovery_called is True
    assert registration_called is False
    assert len(critical_messages) == 1
    assert "filename_group_token_conflict" in critical_messages[0]
    assert "filename_session_token_conflict" in critical_messages[0]
    assert conflict.name in critical_messages[0]
    assert project.participants == {}
    assert project.recordings == {}


def test_repeated_discovery_rejects_duplicate_participant_session(
    tmp_path: Path,
) -> None:
    project, folders = _build_repeated_project(tmp_path)
    (folders["bc_luteal"] / "P01_BC_L.bdf").write_bytes(b"")
    (folders["bc_luteal"] / "P01_run2_BC_L.bdf").write_bytes(b"")

    with pytest.raises(ValueError, match="more than one BDF for session"):
        discover_raw_files(project)


def test_repeated_discovery_rejects_unregistered_file_after_processing_lock(
    tmp_path: Path,
) -> None:
    project, folders = _build_repeated_project(tmp_path)
    registered = folders["bc_luteal"] / "P01_BC_L.bdf"
    registered.write_bytes(b"")
    register_participants(project, discover_raw_files(project))
    project.groups_locked = True
    (folders["bc_follicular"] / "P02_BC_F.bdf").write_bytes(b"")

    with pytest.raises(ValueError, match="unregistered BDF"):
        discover_raw_files(project)


def _locked_append_project(tmp_path):
    project, folders = _build_repeated_project(tmp_path)
    for source, filename in (
        ("bc_luteal", "P01_BC_L.bdf"),
        ("bc_follicular", "P02_BC_F.bdf"),
        ("control_luteal", "P03_C_L.bdf"),
        ("control_follicular", "P03_C_F.bdf"),
    ):
        (folders[source] / filename).write_bytes(b"existing raw data")
    register_participants(project, discover_raw_files(project))
    project.groups_locked = True
    project.groups_locked_at = "2026-08-18T22:57:13Z"
    project.save()
    return project, folders


def test_append_review_is_read_only_and_confirmed_visits_continue_strict_discovery(tmp_path):
    project, folders = _locked_append_project(tmp_path)
    manifest = project.project_root / "project.json"
    before = manifest.read_bytes()
    old_recordings = deepcopy(project.recordings)
    new_file = folders["bc_follicular"] / "P01_BC_F.bdf"
    new_file.write_bytes(b"new raw data")

    proposal = prepare_raw_registration_review(project)
    assert len(proposal.files) == 5
    assert [(row.participant_id, row.group_id, row.session_id, row.raw_file)
            for row in proposal.review_rows] == [("P01", "bc", "follicular", new_file.resolve())]
    assert manifest.read_bytes() == before
    assert project.recordings == old_recordings
    with pytest.raises(ValueError, match="unregistered BDF"):
        discover_raw_files(project)

    confirmed = commit_raw_registration_review(project, proposal)
    assert confirmed == discover_raw_files(project)
    assert len(confirmed) == 5
    assert all(project.recordings[key] == value for key, value in old_recordings.items())
    assert project.groups_locked and project.groups_locked_at == "2026-08-18T22:57:13Z"
    state = json.loads(manifest.read_bytes())["tools"]["frequency_domain_qc"]
    assert state["downstream_outputs_stale"] is True
    assert new_file.read_bytes() == b"new raw data"


def test_append_review_registers_new_participant_and_missing_visit_without_balancing(tmp_path):
    project, folders = _locked_append_project(tmp_path)
    (folders["bc_luteal"] / "P04_BC_L.bdf").write_bytes(b"new")
    proposal = prepare_raw_registration_review(project)
    assert [row.status for row in proposal.review_rows] == ["New participant and recording"]
    commit_raw_registration_review(project, proposal)
    assert project.participants["P04"] == {"group_id": "bc"}
    assert "P04__luteal" in project.recordings
    assert "P04__follicular" not in project.recordings


@pytest.mark.parametrize("change", ["extra_file", "renamed_file", "manifest"])
def test_append_confirmation_rejects_stale_proposal_without_registering(tmp_path, change):
    project, folders = _locked_append_project(tmp_path)
    candidate = folders["bc_follicular"] / "P01_BC_F.bdf"
    candidate.write_bytes(b"new")
    proposal = prepare_raw_registration_review(project)
    manifest = project.project_root / "project.json"
    old_registry = deepcopy(project.recordings)
    if change == "extra_file":
        (folders["bc_luteal"] / "P05_BC_L.bdf").write_bytes(b"later")
    elif change == "renamed_file":
        candidate.rename(candidate.with_name("P06_BC_F.bdf"))
    else:
        payload = json.loads(manifest.read_bytes())
        payload["external_edit"] = True
        manifest.write_text(json.dumps(payload), encoding="utf-8")
    before = manifest.read_bytes()
    with pytest.raises(ValueError, match="changed"):
        commit_raw_registration_review(project, proposal)
    assert manifest.read_bytes() == before
    assert project.recordings == old_registry


@pytest.mark.parametrize("source, filename, error", [
    ("control_follicular", "P01_C_F.bdf", "group"),
    ("bc_luteal", "P01_repeat_BC_L.bdf", "more than one BDF"),
    ("bc_follicular", "P05_C_F.bdf", "filename_group_token_conflict"),
])
def test_append_review_rejects_conflicting_sources_before_confirmation(tmp_path, source, filename, error):
    project, folders = _locked_append_project(tmp_path)
    (folders[source] / filename).write_bytes(b"new")
    manifest = project.project_root / "project.json"
    before = manifest.read_bytes()
    with pytest.raises(ValueError, match=error):
        prepare_raw_registration_review(project)
    assert manifest.read_bytes() == before


def test_single_append_confirms_only_selected_recording_then_uses_strict_selection(tmp_path):
    project, folders = _locked_append_project(tmp_path)
    selected = folders["bc_follicular"] / "P01_BC_F.bdf"
    other = folders["bc_luteal"] / "P04_BC_L.bdf"
    selected.write_bytes(b"selected")
    other.write_bytes(b"other")
    review = prepare_raw_registration_review(project, selected_path=selected)
    assert len(review.files) == len(review.review_rows) == 1
    assert len(review.source_files) == 6
    commit_raw_registration_review(project, review)
    assert raw_file_info_for_path(project, selected).recording_id == "P01__follicular"
    assert "P04__luteal" not in project.recordings


@pytest.mark.parametrize("extension", [".bdf", ".vhdr", ".bvrh"])
def test_locked_flat_project_confirms_new_participant_from_canonical_group(tmp_path, extension):
    from Main_App.projects.hardware import confirm_hardware_selection

    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / f"P01{extension}").write_bytes(b"old")
    project = _build_group_project(tmp_path, {
        "control": {"label": "Control", "folder_name": "Control", "raw_input_folder": raw},
    })
    platform = "biosemi" if extension == ".bdf" else "brain_products"
    project.update_preprocessing(confirm_hardware_selection(project.preprocessing, platform, confirmed_change=True))
    register_participants(project, discover_raw_files(project))
    project.groups_locked = True
    project.save()
    (raw / f"P02{extension}").write_bytes(b"new")
    review = prepare_raw_registration_review(project)
    assert [(row.participant_id, row.group_id) for row in review.review_rows] == [("P02", "control")]
    commit_raw_registration_review(project, review)
    assert project.participants["P02"]["group_id"] == "control"
    assert Path(project.participants["P02"]["raw_file"]).suffix == extension
    assert Project.load(project.project_root).preprocessing["hardware_platform"] == platform


def test_discover_raw_files_rejects_duplicate_subjects_same_folder(tmp_path) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    (control_dir / "P01.bdf").write_bytes(b"")
    (control_dir / "P01_run2.bdf").write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )

    with pytest.raises(ValueError, match="Duplicate participant ID"):
        discover_raw_files(project)


def test_discover_raw_files_rejects_duplicate_subjects_across_groups(tmp_path) -> None:
    control_dir = tmp_path / "raw" / "Control"
    treatment_dir = tmp_path / "raw" / "Treatment"
    control_dir.mkdir(parents=True)
    treatment_dir.mkdir()
    (control_dir / "P01.bdf").write_bytes(b"")
    (treatment_dir / "P01.bdf").write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
            "treatment": {
                "label": "Treatment",
                "folder_name": "Treatment",
                "raw_input_folder": treatment_dir,
            },
        },
    )

    with pytest.raises(ValueError, match="Duplicate participant ID"):
        discover_raw_files(project)


def test_discover_raw_files_ignores_appledouble_bdf_sidecars(tmp_path) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    p01 = control_dir / "P01.bdf"
    p02 = control_dir / "SC_P02.bdf"
    sidecar = control_dir / "._P03.bdf"
    p01.write_bytes(b"")
    p02.write_bytes(b"")
    sidecar.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )

    files = discover_raw_files(project)

    assert [info.path for info in files] == [p01.resolve(), p02.resolve()]


def test_discover_raw_files_rejects_locked_group_assignment_drift(tmp_path) -> None:
    control_dir = tmp_path / "raw" / "Control"
    treatment_dir = tmp_path / "raw" / "Treatment"
    control_dir.mkdir(parents=True)
    treatment_dir.mkdir()
    (treatment_dir / "P01.bdf").write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
            "treatment": {
                "label": "Treatment",
                "folder_name": "Treatment",
                "raw_input_folder": treatment_dir,
            },
        },
    )
    project.groups_locked = True
    project.participants = {"P01": {"group_id": "control"}}

    with pytest.raises(ValueError, match="registered in group 'control'"):
        discover_raw_files(project)


@pytest.mark.parametrize("groups_locked", [False, True])
def test_discover_raw_files_rejects_missing_known_raw_file(
    tmp_path,
    groups_locked,
) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    p02 = control_dir / "P02.bdf"
    p02.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )
    project.groups_locked = groups_locked
    project.participants = {
        "P01": {"group_id": "control", "raw_file": control_dir / "P01.bdf"}
    }

    with pytest.raises(FileNotFoundError, match="missing raw EEG recording"):
        discover_raw_files(project)


@pytest.mark.parametrize("groups_locked", [False, True])
def test_discover_raw_files_rejects_any_missing_registered_group_folder(
    tmp_path,
    groups_locked,
) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    (control_dir / "P01.bdf").write_bytes(b"")
    missing_dir = tmp_path / "raw" / "Treatment"
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
            "treatment": {
                "label": "Treatment",
                "folder_name": "Treatment",
                "raw_input_folder": missing_dir,
            },
        },
    )
    project.groups_locked = groups_locked

    with pytest.raises(FileNotFoundError, match="Registered raw input folder is missing"):
        discover_raw_files(project)


def test_discover_raw_files_rejects_registered_file_excluded_from_discovery(
    tmp_path,
) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    sidecar = control_dir / "._P01.bdf"
    sidecar.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )
    project.participants = {
        "P01": {"group_id": "control", "raw_file": sidecar}
    }

    with pytest.raises(ValueError, match="raw_file must be a supported EEG recording"):
        discover_raw_files(project)


def test_prepare_batch_files_does_not_persist_before_review(tmp_path) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    p01 = control_dir / "P01.bdf"
    p01.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )

    assert prepare_batch_files(project) == [p01.resolve()]
    saved = json.loads((project.project_root / "project.json").read_text(encoding="utf-8"))

    assert "participants" not in saved

@pytest.mark.parametrize("filename", ["P01.bdf", "SC_P01.bdf", "study-p01-run2.bdf"])
def test_register_participants_persists_group_id_and_raw_file(tmp_path, filename) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    p01 = control_dir / filename
    p01.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )
    files = list(discover_raw_files(project))

    assert [row.status for row in participant_review_rows(project, files)] == [
        "New participant"
    ]
    assert register_participants(project, files) is True
    saved = json.loads((project.project_root / "project.json").read_text(encoding="utf-8"))

    assert saved["participants"]["P01"] == {
        "group_id": "control",
        "raw_file": str(p01),
    }
    reloaded = Project.load(project.project_root)
    assert [info.subject_id for info in discover_raw_files(reloaded)] == ["P01"]


def test_register_participants_hard_fails_group_assignment_conflict(tmp_path) -> None:
    control_dir = tmp_path / "raw" / "Control"
    treatment_dir = tmp_path / "raw" / "Treatment"
    control_dir.mkdir(parents=True)
    treatment_dir.mkdir()
    control_file = control_dir / "P01.bdf"
    treatment_file = treatment_dir / "P01.bdf"
    control_file.write_bytes(b"")
    treatment_file.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
            "treatment": {
                "label": "Treatment",
                "folder_name": "Treatment",
                "raw_input_folder": treatment_dir,
            },
        },
    )
    project.participants = {
        "P01": {"group_id": "control", "raw_file": control_file}
    }

    with pytest.raises(ValueError, match="already assigned to group 'control'"):
        register_participants(
            project,
            [RawFileInfo(treatment_file.resolve(), "P01", "treatment")],
        )


def test_raw_file_info_for_path_rejects_unregistered_group_source(tmp_path) -> None:
    control_dir = tmp_path / "raw" / "Control"
    outside_dir = tmp_path / "outside"
    control_dir.mkdir(parents=True)
    outside_dir.mkdir()
    outside_file = outside_dir / "P01.bdf"
    outside_file.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )

    with pytest.raises(ValueError, match="outside the registered raw folders"):
        raw_file_info_for_path(project, outside_file)


def test_raw_file_info_for_path_accepts_registered_group_source(tmp_path) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    p01 = control_dir / "P01.bdf"
    p01.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )

    info = raw_file_info_for_path(project, p01)

    assert info.path == p01.resolve()
    assert info.subject_id == "P01"
    assert info.group == "control"


def test_validate_inputs_reviews_and_registers_batch_participants(
    tmp_path, inline_source_registration_work,
) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    p01 = control_dir / "P01.bdf"
    p01.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )
    reviewed_rows = []

    class Settings:
        @staticmethod
        def debug_enabled() -> bool:
            return False

    def review(_parent, rows) -> bool:
        reviewed_rows.extend(rows)
        return True

    host = SimpleNamespace(
        currentProject=project,
        file_mode=SimpleNamespace(get=lambda: "Batch"),
        data_paths=[],
        settings=Settings(),
        log=lambda *args, **kwargs: None,
        _build_validated_params=lambda: {"event_id_map": {"Condition": 1}},
        review_participants_for_processing=review,
        run_preprocessing_qc_workflow=lambda *_args, **_kwargs: True,
    )

    assert validate_inputs(host) is True
    saved = json.loads((project.project_root / "project.json").read_text(encoding="utf-8"))

    assert len(inline_source_registration_work) == 1
    assert not inline_source_registration_work[0].requires_source_review
    assert [row.raw_file for row in inline_source_registration_work[0].additions] == [p01]
    assert [row.participant_id for row in reviewed_rows] == ["P01"]
    assert host.data_paths == [str(p01.resolve())]
    assert saved["participants"]["P01"] == {
        "group_id": "control",
        "raw_file": str(p01),
    }


def test_validate_inputs_cancelled_review_does_not_register_participants(
    tmp_path, inline_source_registration_work,
) -> None:
    control_dir = tmp_path / "raw" / "Control"
    control_dir.mkdir(parents=True)
    p01 = control_dir / "P01.bdf"
    p01.write_bytes(b"")
    project = _build_group_project(
        tmp_path,
        {
            "control": {
                "label": "Control",
                "folder_name": "Control",
                "raw_input_folder": control_dir,
            },
        },
    )

    class Settings:
        @staticmethod
        def debug_enabled() -> bool:
            return False

    host = SimpleNamespace(
        currentProject=project,
        file_mode=SimpleNamespace(get=lambda: "Batch"),
        data_paths=[],
        settings=Settings(),
        log=lambda *args, **kwargs: None,
        _build_validated_params=lambda: {"event_id_map": {"Condition": 1}},
        review_participants_for_processing=lambda _parent, _rows: False,
    )

    assert validate_inputs(host) is False
    saved = json.loads((project.project_root / "project.json").read_text(encoding="utf-8"))

    assert len(inline_source_registration_work) == 1
    assert not inline_source_registration_work[0].requires_source_review
    assert [row.raw_file for row in inline_source_registration_work[0].additions] == [p01]
    assert "participants" not in saved


@pytest.mark.parametrize("ram_preload", [False, True])
def test_compatibility_processing_forwards_project_ram_preload_without_changing_pipeline(
    tmp_path, monkeypatch, ram_preload,
) -> None:
    project = Project.load(tmp_path / "project")
    project.input_folder.mkdir(parents=True, exist_ok=True)
    (project.input_folder / "P01.bdf").write_bytes(b"")
    project.event_map = {"Faces": 1}
    if ram_preload:
        project.update_preprocessing({**project.preprocessing, "experimental_ram_preload": True})
    else:
        assert project.preprocessing["experimental_ram_preload"] is False
    project.save()
    raw = SimpleNamespace(info={"ch_names": [], "sfreq": 256})
    stages = []
    loader_calls = []
    messages = []

    def load(_host, path, **kwargs):
        stages.append("load")
        loader_calls.append((Path(path), kwargs))
        return raw

    def preprocess(current_raw, params, _log, _filename):
        assert current_raw is raw
        assert params["experimental_ram_preload"] is ram_preload
        stages.append("preprocess")
        return raw, 0

    monkeypatch.setattr(processing_controller_module, "inspect_bdf_header", lambda _path: None)
    monkeypatch.setattr(processing_controller_module, "load_eeg_file", load)
    monkeypatch.setattr(processing_controller_module, "_promote_refs_to_eeg", lambda *_args: None)
    monkeypatch.setattr(processing_controller_module, "begin_preproc_audit", lambda *_args: None)
    monkeypatch.setattr(processing_controller_module, "finalize_preproc_audit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(processing_controller_module, "perform_preprocessing", preprocess)
    monkeypatch.setattr(processing_controller_module, "process_data", lambda *_args: stages.append("process"))
    monkeypatch.setattr(processing_controller_module, "post_process", lambda *_args: stages.append("export"))
    monkeypatch.setattr(processing_controller_module, "_animate_progress_to", lambda *_args: None)
    host = SimpleNamespace(
        currentProject=project, rb_batch=SimpleNamespace(isChecked=lambda: True),
        log=lambda message, **_kwargs: messages.append(message),
    )

    processing_controller_module.start_processing(host)

    assert stages == ["load", "preprocess", "process", "export"]
    assert len(loader_calls) == 1
    loaded_path, load_kwargs = loader_calls[0]
    assert loaded_path == (project.input_folder / "P01.bdf").resolve()
    acquisition = load_kwargs.pop("acquisition_settings")
    assert acquisition["project_root"] == str(project.project_root)
    assert acquisition["experimental_ram_preload"] is ram_preload
    assert load_kwargs == ({"preload_in_memory": True} if ram_preload else {})
    assert messages[-1] == "Processing complete"
