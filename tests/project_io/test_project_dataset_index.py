from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from Main_App.projects import (
    DatasetIndexError,
    find_project_manifest_for_dataset_path,
    group_labels_from_manifest,
    infer_workbook_participant_id,
    is_multi_group_manifest,
    list_result_files,
    load_project_dataset_index,
    participant_group_label_map_from_manifest,
)


def _write_project(
    root: Path,
    *,
    groups: dict[str, tuple[str, str]],
    participants: dict[str, str],
) -> Path:
    raw_root = root / "Raw"
    group_payload: dict[str, dict[str, str]] = {}
    for group_id, (label, folder_name) in groups.items():
        raw_folder = raw_root / folder_name
        raw_folder.mkdir(parents=True, exist_ok=True)
        group_payload[group_id] = {
            "label": label,
            "folder_name": folder_name,
            "raw_input_folder": str(raw_folder),
        }
    manifest = {
        "results_folder": ".",
        "subfolders": {"excel": "1 - Excel Data Files"},
        "groups": group_payload,
        "participants": {
            participant_id: {"group_id": group_id}
            for participant_id, group_id in participants.items()
        },
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )
    return root / "1 - Excel Data Files"


def _workbook(excel_root: Path, condition: str, folder: str | None, name: str) -> Path:
    parent = excel_root / condition
    if folder is not None:
        parent /= folder
    parent.mkdir(parents=True, exist_ok=True)
    path = parent / name
    path.write_text("fixture", encoding="utf-8")
    return path


def test_index_recording_identity_uses_the_captured_manifest_snapshot(tmp_path, monkeypatch):
    from Main_App.projects import dataset_index

    root = tmp_path / "Project"
    excel_root = _write_project(
        root, groups={"control": ("Original group", "Control")},
        participants={"P01": "control"},
    )
    path = root / "project.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest.update(
        schema_version="2.2.0",
        sessions={"baseline": {"label": "Original visit", "visit_index": 1}},
        recording_sources={"source": {
            "group_id": "control", "session_id": "baseline",
            "raw_input_folder": "Raw/Control/Baseline",
        }},
        recordings={"P01_baseline": {
            "participant_id": "P01", "session_id": "baseline", "source_id": "source",
            "raw_file": "Raw/Control/Baseline/P01.bdf", "visit_index": 1,
        }},
    )
    path.write_text(json.dumps(manifest), encoding="utf-8")
    workbook = _workbook(excel_root, "Faces", "Control", "P01_baseline_Faces_Results.xlsx")
    original_find = dataset_index.find_project_manifest_for_dataset_path

    def change_disk_after_capture(requested):
        captured = original_find(requested)
        newer = json.loads(path.read_text(encoding="utf-8"))
        newer["groups"]["control"]["label"] = "Later group"
        newer["sessions"]["baseline"]["label"] = "Later visit"
        newer["recordings"]["P01_baseline"]["days_from_baseline"] = 90
        newer["preprocessing"] = {"manual_excluded_recordings": ["P01_baseline"]}
        path.write_text(json.dumps(newer), encoding="utf-8")
        return captured

    monkeypatch.setattr(dataset_index, "find_project_manifest_for_dataset_path", change_disk_after_capture)
    index = load_project_dataset_index(root)
    assert len(index.workbooks) == 1
    record = index.workbooks[0]
    assert record.path == workbook
    assert record.group_label == "Original group"
    assert record.session_label == "Original visit"
    assert record.days_from_baseline is None
    assert index.manifest == manifest


def test_native_results_replace_only_their_exact_legacy_siblings(tmp_path: Path) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={"control": ("Control", "Control")},
        participants={"P01": "control", "P02": "control"},
    )
    native = _workbook(excel_root, "Faces", "Control", "P01_Faces_Results.fpvs")
    legacy = _workbook(excel_root, "Faces", "Control", "P01_Faces_Results.xlsx")
    historical = _workbook(excel_root, "Faces", "Control", "P02_Faces_Results.xlsx")
    _workbook(excel_root, "Faces", "Control", "._P01_Faces_Results.fpvs")
    _workbook(excel_root, "Faces", "Control", "~$P01_Faces_Results.fpvs")

    index = load_project_dataset_index(project_root)

    assert [record.path for record in index.workbooks] == [native, historical]
    assert not any("duplicate" in item.code for item in index.diagnostics)
    # Discovery never opens a declaration or falls back on its legacy sibling
    # when a native declaration exists but is unreadable/invalid.
    assert load_project_dataset_index(legacy).workbooks[0].path == native
    assert load_project_dataset_index(native).workbooks[0].path == native


def test_flat_result_listing_preserves_arbitrary_names_and_folder_boundaries(tmp_path: Path) -> None:
    legacy = tmp_path / "arbitrary.xlsx"
    legacy.write_text("historical input")
    native = tmp_path / "subject.fpvs"
    native.write_text("invalid native input must remain visible")
    native.with_suffix(".xlsx").write_text("superseded input")
    (tmp_path / "._subject.fpvs").write_text("sidecar")
    (tmp_path / "~$arbitrary.xlsx").write_text("lock")
    nested = _workbook(tmp_path, "Nested", None, "deeper.fpvs")

    assert list_result_files(tmp_path) == (legacy, native)
    assert set(list_result_files(tmp_path, recursive=True)) == {legacy, native, nested}


@pytest.mark.parametrize("managed", [False, True])
def test_full_index_prunes_ignored_directories_only_below_its_scan_root(tmp_path, monkeypatch, managed):
    root = tmp_path / "Project"
    excel = _write_project(root, groups={}, participants={}) if managed else root
    kept = _workbook(excel, "Faces", None, "P01_Faces_Results.fpvs")
    hidden = _workbook(excel, "Faces", "lOrEtA rEsUlTs", "P02_Faces_Results.xlsx")
    other = _workbook(excel, ".fIf FiLeS", "Faces", "P03_Faces_Results.fpvs")
    assert set(list_result_files(excel, recursive=True)) == {kept, hidden, other}
    assert [r.path for r in load_project_dataset_index(hidden).workbooks] == [hidden]
    assert [r.path for r in load_project_dataset_index(hidden.parent).workbooks] == [hidden]

    visited = []
    original_scandir, original_is_file = os.scandir, Path.is_file

    def checked_scandir(directory):
        visited.append(Path(directory))
        return original_scandir(directory)

    def checked_is_file(candidate, **kwargs):
        assert candidate not in (hidden, other)
        return original_is_file(candidate, **kwargs)

    monkeypatch.setattr(os, "scandir", checked_scandir)
    monkeypatch.setattr(Path, "is_file", checked_is_file)
    assert [r.path for r in load_project_dataset_index(root).workbooks] == [kept]
    assert visited == [excel, kept.parent]


@pytest.mark.parametrize("public_listing", [True, False])
def test_recursive_discovery_sees_directory_added_between_listing_and_descent(
    tmp_path, monkeypatch, public_listing,
):
    first = tmp_path / "P01_Results.xlsx"
    first.touch()
    added = tmp_path / "New condition" / "P02_Results.xlsx"
    original = Path.is_file

    def publish_while_checking_first(path, **kwargs):
        if path == first:
            added.parent.mkdir(exist_ok=True)
            added.touch()
        return original(path, **kwargs)

    monkeypatch.setattr(Path, "is_file", publish_while_checking_first)
    if public_listing:
        paths = list_result_files(tmp_path, recursive=True)
    else:
        paths = [record.path for record in load_project_dataset_index(tmp_path).workbooks]
    assert set(paths) == {first, added}


def test_full_index_preserves_candidate_stat_errors_in_included_directories(tmp_path, monkeypatch):
    for condition in ("Faces", "Words", "Scenes"):
        _workbook(tmp_path, condition, None, "P01_Results.xlsx")
        _workbook(tmp_path, condition, "Group", "P02_Results.xlsx")
    paths = [p for p in tmp_path.rglob("*") if p.suffix == ".xlsx"]
    probes = []
    original = Path.is_file

    def denied(candidate):
        if candidate.suffix == ".xlsx":
            probes.append(candidate)
            if candidate == paths[-1]:
                raise PermissionError("inaccessible result anchor")
        return original(candidate)

    monkeypatch.setattr(Path, "is_file", denied)
    with pytest.raises(DatasetIndexError, match="Unable to scan.*inaccessible result anchor"):
        load_project_dataset_index(tmp_path)
    assert probes == paths


def test_full_index_keeps_file_links_and_does_not_descend_directory_symlinks(tmp_path):
    excel = tmp_path / "Excel"
    hidden = _workbook(excel, "LORETA Results", None, "P01_Faces_Results.xlsx")
    outside = _workbook(tmp_path, "Other", None, "P02_Faces_Results.xlsx")
    included = excel / "Faces" / hidden.name
    included.parent.mkdir()
    try:
        included.symlink_to(hidden)
        (excel / "Linked folder").symlink_to(outside.parent, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Host cannot create symbolic links: {exc}")
    assert [r.path for r in load_project_dataset_index(excel).workbooks] == [hidden]


def test_project_dataset_index_assigns_groups_only_from_project_manifest(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={
            "control": ("Control Group", "Control"),
            "clinical": ("Clinical Group", "Clinical"),
        },
        participants={"P01": "control", "P02": "clinical"},
    )
    control = _workbook(
        excel_root,
        "Condition A",
        "Control",
        "P01_Condition A_Results.xlsx",
    )
    clinical = _workbook(
        excel_root,
        "Condition A",
        "Clinical",
        "P02_Condition A_Results.xlsx",
    )

    index = load_project_dataset_index(project_root)

    assert index.is_multi_group is True
    assert index.conditions == ("Condition A",)
    assert [(row.participant_id, row.group_id, row.group_label, row.path) for row in index.workbooks] == [
        ("P02", "clinical", "Clinical Group", clinical),
        ("P01", "control", "Control Group", control),
    ]
    assert index.participant_group_id_map() == {
        "P01": "control",
        "P02": "clinical",
    }
    assert index.participant_group_label_map(uppercase_keys=True) == {
        "P01": "Control Group",
        "P02": "Clinical Group",
    }


def test_project_dataset_index_prefers_exact_known_participant_id(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={"control": ("Control", "Control")},
        participants={"E2P2FINAL": "control"},
    )
    workbook = _workbook(
        excel_root,
        "Angry",
        "Control",
        "E2P2final_Angry_Results.xlsx",
    )

    index = load_project_dataset_index(project_root)

    assert index.workbooks[0].participant_id == "E2P2FINAL"
    assert index.workbooks[0].path == workbook


def test_project_dataset_index_reports_unassigned_workbook_without_folder_inference(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={"control": ("Control", "Control")},
        participants={"P01": "control"},
    )
    _workbook(excel_root, "Faces", "Control", "P99_Faces_Results.xlsx")

    index = load_project_dataset_index(project_root)

    assert index.workbooks[0].participant_id == "P99"
    assert index.workbooks[0].group_id is None
    assert {row.code for row in index.diagnostics} == {"unassigned_participant"}


@pytest.mark.parametrize("excluded", [False, True])
def test_index_preserves_legacy_raw_stem_results_after_pid_correction(tmp_path, excluded):
    root = tmp_path / "Project"
    excel_root = _write_project(root, groups={}, participants={"P10": ""})
    manifest_path = root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["participants"] = {"P10": {"raw_file": "Raw/SC_P10.bdf"}}
    if excluded:
        manifest["preprocessing"] = {"manual_excluded_participant_conditions": {"P10": ["Faces"]}}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    workbook = _workbook(excel_root, "Faces", None, "SCP10_Faces_Results.xlsx")
    before = manifest_path.read_bytes()

    index = load_project_dataset_index(root)

    records = index.excluded_workbooks if excluded else index.workbooks
    assert [(row.participant_id, row.path) for row in records] == [("P10", workbook)]
    assert {row.code for row in index.diagnostics} == (
        {"excluded_participant_condition"} if excluded else set()
    )
    assert manifest_path.read_bytes() == before


def test_index_rejects_raw_stem_alias_that_is_another_participants_id(tmp_path):
    root = tmp_path / "Project"
    _write_project(root, groups={}, participants={})
    path = root / "project.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["participants"] = {
        "P10": {"raw_file": "Raw/SC_P10.bdf"},
        "SCP10": {"raw_file": "Raw/SCP10.bdf"},
    }
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(DatasetIndexError, match="raw filename alias.*SCP10"):
        load_project_dataset_index(root)


@pytest.mark.parametrize("raw_file", [None, "Raw/Other_P10.bdf", "Raw/SC_P11.bdf"])
def test_index_does_not_guess_unregistered_raw_stem_aliases(tmp_path, raw_file):
    root = tmp_path / "Project"
    excel_root = _write_project(root, groups={}, participants={"P10": ""})
    path = root / "project.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["participants"] = {"P10": {"raw_file": raw_file}}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    _workbook(excel_root, "Faces", None, "SCP10_Faces_Results.xlsx")

    index = load_project_dataset_index(root)

    assert index.workbooks[0].participant_id == "SCP10"
    assert {row.code for row in index.diagnostics} == {"unassigned_participant"}


def test_project_dataset_index_keeps_manifest_group_when_folder_mismatches(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={
            "control": ("Control", "Control"),
            "clinical": ("Clinical", "Clinical"),
        },
        participants={"P01": "control"},
    )
    _workbook(excel_root, "Faces", "Clinical", "P01_Faces_Results.xlsx")

    index = load_project_dataset_index(project_root)

    assert index.workbooks[0].group_id == "control"
    assert index.workbooks[0].observed_group_folder == "Clinical"
    assert {row.code for row in index.diagnostics} == {"group_folder_mismatch"}


def test_project_dataset_index_prefers_canonical_grouped_copy_over_stale_flat_copy(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={"control": ("Control", "Control")},
        participants={"P01": "control"},
    )
    flat = _workbook(excel_root, "Faces", None, "P01_Faces_Results.xlsx")
    grouped = _workbook(excel_root, "Faces", "Control", "P01_Faces_Results.xlsx")
    flat.touch()

    index = load_project_dataset_index(project_root)

    assert index.workbooks[0].path == grouped
    duplicate = next(
        row
        for row in index.diagnostics
        if row.code == "duplicate_participant_condition_workbook"
    )
    assert set(duplicate.paths) == {flat, grouped}


def test_project_dataset_index_scopes_condition_and_group_folders(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={"control": ("Control", "Control")},
        participants={"P01": "control"},
    )
    faces = _workbook(excel_root, "Faces", "Control", "P01_Faces_Results.xlsx")
    _workbook(excel_root, "Objects", "Control", "P01_Objects_Results.xlsx")

    condition_index = load_project_dataset_index(excel_root / "Faces")
    group_index = load_project_dataset_index(excel_root / "Faces" / "Control")

    assert condition_index.conditions == ("Faces",)
    assert group_index.conditions == ("Faces",)
    assert condition_index.workbooks[0].path == faces
    assert group_index.workbooks[0].path == faces


def test_project_dataset_index_adapters_and_selection_use_stable_ids(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={
            "control": ("Control", "Control"),
            "clinical": ("Clinical", "Clinical"),
        },
        participants={"P01": "control", "P02": "clinical"},
    )
    _workbook(excel_root, "Faces", "Control", "P01_Faces_Results.xlsx")
    clinical = _workbook(
        excel_root,
        "Faces",
        "Clinical",
        "P02_Faces_Results.xlsx",
    )

    index = load_project_dataset_index(project_root)

    selected = index.select(group_ids=("clinical",), conditions=("faces",))
    assert [row.path for row in selected] == [clinical]
    assert index.subject_data()["P02"]["Faces"] == str(clinical)


def test_shared_manifest_group_helpers_preserve_legacy_group_reads() -> None:
    manifest = {
        "groups": {
            "control": {"label": "Control Group", "folder_name": "Control"},
            "clinical": {"label": "Clinical Group", "folder_name": "Clinical"},
        },
        "participants": {
            "SCP7": {"group": "Control Group"},
            "P02": {"group_id": "clinical"},
        },
    }

    assert group_labels_from_manifest(manifest) == (
        "Clinical Group",
        "Control Group",
    )
    assert is_multi_group_manifest(manifest) is True
    assert participant_group_label_map_from_manifest(manifest) == {
        "SCP7": "Control Group",
        "P02": "Clinical Group",
        "P7": "Control Group",
    }


def test_shared_participant_inference_can_preserve_plot_legacy_fallback() -> None:
    assert (
        infer_workbook_participant_id(
            "E2P2final_Angry_Results.xlsx",
            known_participant_ids=("E2P2FINAL",),
        )
        == "E2P2FINAL"
    )
    assert infer_workbook_participant_id("=p17.xlsx") == "P17"
    assert (
        infer_workbook_participant_id(
            "control group.xlsx",
            fallback_to_stem=True,
        )
        == "CONTROL GROUP"
    )


def test_unmanaged_dataset_index_preserves_condition_folder_scanning(
    tmp_path: Path,
) -> None:
    workbook = _workbook(tmp_path, "CondA", None, "P01_data.xlsx")

    index = load_project_dataset_index(tmp_path)

    assert index.manifest is None
    assert index.conditions == ("CondA",)
    assert index.workbooks[0].participant_id == "P01"
    assert index.workbooks[0].path == workbook


def test_unmanaged_project_like_root_uses_conventional_excel_child(
    tmp_path: Path,
) -> None:
    excel_root = tmp_path / "Project" / "1 - Excel Data Files"
    workbook = _workbook(excel_root, "CondA", None, "P01_data.xlsx")

    index = load_project_dataset_index(tmp_path / "Project")

    assert index.excel_root == excel_root
    assert index.conditions == ("CondA",)
    assert index.workbooks[0].path == workbook


def test_missing_project_excel_root_is_read_only_and_diagnostic(tmp_path: Path) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={},
        participants={},
    )
    excel_root.parent.mkdir(parents=True, exist_ok=True)

    index = load_project_dataset_index(project_root)

    assert not excel_root.exists()
    assert index.workbooks == ()
    assert [row.code for row in index.diagnostics] == ["missing_excel_root"]


def test_manifest_locator_rejects_unmanaged_project_sibling(tmp_path: Path) -> None:
    project_root = tmp_path / "Project"
    _write_project(project_root, groups={}, participants={})
    backup = project_root / "10 - Excel Data Files Backup"
    backup.mkdir()

    owner, manifest = find_project_manifest_for_dataset_path(backup)

    assert owner is None
    assert manifest is None


def test_ambiguous_legacy_participant_alias_is_omitted_and_diagnosed(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={
            "control": ("Control", "Control"),
            "clinical": ("Clinical", "Clinical"),
        },
        participants={"SCP7": "control", "XP7": "clinical"},
    )
    _workbook(excel_root, "Faces", "Control", "SCP7_Faces_Results.xlsx")
    _workbook(excel_root, "Faces", "Clinical", "XP7_Faces_Results.xlsx")

    index = load_project_dataset_index(project_root)
    group_map = index.participant_group_label_map(include_legacy_aliases=True)

    assert group_map["SCP7"] == "Control"
    assert group_map["XP7"] == "Clinical"
    assert "P7" not in group_map
    assert "ambiguous_legacy_participant_alias" in {
        diagnostic.code for diagnostic in index.diagnostics
    }


def test_ambiguous_group_label_does_not_override_group_id_mapping() -> None:
    manifest = {
        "groups": {
            "control": {"label": "Shared", "folder_name": "Control"},
            "clinical": {"label": "Shared", "folder_name": "Clinical"},
        },
        "participants": {
            "P01": {"group_id": "control"},
            "P02": {"group": "Shared"},
        },
    }

    assert is_multi_group_manifest(manifest) is True
    assert participant_group_label_map_from_manifest(manifest) == {
        "P01": "Shared"
    }


def test_direct_grouped_workbook_beats_newer_deeply_nested_backup(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={"control": ("Control", "Control")},
        participants={"P01": "control"},
    )
    direct = _workbook(
        excel_root,
        "Faces",
        "Control",
        "P01_Faces_Results.xlsx",
    )
    backup = (
        excel_root
        / "Faces"
        / "Control"
        / "Backup"
        / "P01_Faces_Results.xlsx"
    )
    backup.parent.mkdir(parents=True)
    backup.write_text("newer backup", encoding="utf-8")
    backup.touch()

    index = load_project_dataset_index(project_root)

    assert index.workbooks[0].path == direct
    assert "unexpected_workbook_nesting" in {
        diagnostic.code for diagnostic in index.diagnostics
    }


def test_managed_summary_name_cannot_replace_participant_workbook(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={"control": ("Control", "Control")},
        participants={"P02": "control"},
    )
    participant = _workbook(
        excel_root,
        "Faces",
        "Control",
        "P02_Faces_Results.xlsx",
    )
    summary = _workbook(
        excel_root,
        "Faces",
        "Control",
        "Group_P02_summary.xlsx",
    )
    summary.touch()

    index = load_project_dataset_index(project_root)

    assert [record.path for record in index.workbooks] == [participant]
    assert "unresolved_participant" in {
        diagnostic.code for diagnostic in index.diagnostics
    }


def test_managed_generated_name_retains_unregistered_participant_identity(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={
            "control": ("Control", "Control"),
            "patient": ("Patient", "Patient"),
        },
        participants={"P01": "control"},
    )
    workbook = _workbook(
        excel_root,
        "Condition A",
        "Control",
        "SCP3_Condition A_Results.xlsx",
    )

    index = load_project_dataset_index(project_root)

    assert [
        (record.participant_id, record.condition, record.group_id, record.path)
        for record in index.workbooks
    ] == [("SCP3", "Condition A", None, workbook)]
    assert "unassigned_participant" in {
        diagnostic.code for diagnostic in index.diagnostics
    }
    with pytest.raises(DatasetIndexError, match="SCP3"):
        index.require_group_assignments()
    with pytest.raises(DatasetIndexError, match="SCP3"):
        index.partition_by_group()

    direct = load_project_dataset_index(workbook)
    assert [
        (record.participant_id, record.condition, record.group_id, record.path)
        for record in direct.workbooks
    ] == [("SCP3", "Condition A", None, workbook)]


def test_strict_group_adapter_rejects_unregistered_workbook(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={"control": ("Control", "Control")},
        participants={"P01": "control"},
    )
    _workbook(excel_root, "Faces", "Control", "P99_Faces_Results.xlsx")

    index = load_project_dataset_index(project_root)

    with pytest.raises(DatasetIndexError, match="P99"):
        index.subject_data(require_group_assignment=True)
    with pytest.raises(DatasetIndexError, match="P99"):
        index.partition_by_group()
    assert "P99" in index.subject_data()


def test_strict_group_adapter_only_validates_indexed_participants(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={"control": ("Control", "Control")},
        participants={"P01": "control"},
    )
    _workbook(excel_root, "Faces", "Control", "P01_Faces_Results.xlsx")
    _workbook(excel_root, "Faces", "Control", "analysis_notes.xlsx")

    index = load_project_dataset_index(project_root)

    assert "unresolved_participant" in {
        diagnostic.code for diagnostic in index.diagnostics
    }
    assert tuple(index.subject_data(require_group_assignment=True)) == ("P01",)


def test_strict_group_selection_rejects_unknown_and_empty_groups(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={
            "control": ("Control", "Control"),
            "clinical": ("Clinical", "Clinical"),
        },
        participants={"P01": "control", "P02": "clinical"},
    )
    _workbook(excel_root, "Faces", "Control", "P01_Faces_Results.xlsx")
    index = load_project_dataset_index(project_root)

    with pytest.raises(DatasetIndexError, match="Unknown"):
        index.select(group_ids=("missing",), require_nonempty_groups=True)
    with pytest.raises(DatasetIndexError, match="clinical"):
        index.select(group_ids=("clinical",), require_nonempty_groups=True)


def test_ignored_folder_name_above_scan_root_does_not_hide_workbooks(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "LORETA Results" / "Project"
    excel_root = _write_project(
        project_root,
        groups={},
        participants={},
    )
    workbook = _workbook(excel_root, "Faces", None, "P01_Faces_Results.xlsx")

    index = load_project_dataset_index(project_root)

    assert [record.path for record in index.workbooks] == [workbook]


def test_workbook_file_scope_indexes_only_that_workbook(tmp_path: Path) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={},
        participants={},
    )
    selected = _workbook(excel_root, "Faces", None, "P01_Faces_Results.xlsx")
    _workbook(excel_root, "Faces", None, "P02_Faces_Results.xlsx")

    index = load_project_dataset_index(selected)

    assert [record.path for record in index.workbooks] == [selected]


def test_late_whole_participant_exclusion_keeps_evidence_and_uses_exact_ids(tmp_path):
    root = tmp_path / "Project"
    excel = _write_project(root, groups={}, participants={})
    removed = {_workbook(excel, label, None, f"P1_{label}_Results.xlsx") for label in ("A", "B")}
    kept = _workbook(excel, "A", None, "P10_A_Results.xlsx")
    path = root / "project.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["preprocessing"] = {
        "manual_excluded_participants": {" p1 ": True, "P10": False},
        "manual_excluded_participant_conditions": {"P1": ["B"]},
    }
    path.write_text(json.dumps(manifest), encoding="utf-8")

    index = load_project_dataset_index(root)
    assert index.participant_ids == ("P10",)
    assert index.conditions == ("A",)
    assert index.subject_data() == {"P10": {"A": str(kept)}}
    assert {row.path for row in index.excluded_workbooks} == removed
    assert {diag.paths[0] for diag in index.diagnostics if diag.code == "excluded_participant"} == removed
    for workbook in removed:
        direct = load_project_dataset_index(workbook)
        assert direct.workbooks == ()
        assert [row.path for row in direct.excluded_workbooks] == [workbook]
        assert workbook.is_file()


@pytest.mark.parametrize(("setting", "canonical", "value", "code"), [
    ("participant_exclusions", "manual_excluded_participants", ["p1"], "excluded_participant"),
    ("manually_excluded_participants", "manual_excluded_participants", ["p1"], "excluded_participant"),
    ("excluded_participants", "manual_excluded_participants", ["p1"], "excluded_participant"),
    ("recording_exclusions", "manual_excluded_recordings", ["p1"], "excluded_recording"),
    ("excluded_recordings", "manual_excluded_recordings", ["p1"], "excluded_recording"),
    ("recording_condition_exclusions", "manual_excluded_recording_conditions",
     {"p1": ["a"]}, "excluded_recording_condition"),
    ("excluded_recording_conditions", "manual_excluded_recording_conditions",
     {"p1": ["a"]}, "excluded_recording_condition"),
    ("participant_condition_exclusions", "manual_excluded_participant_conditions",
     {"p1": ["a"]}, "excluded_participant_condition"),
])
def test_single_session_omission_aliases_follow_preprocessing_precedence(
    tmp_path, setting, canonical, value, code,
):
    root = tmp_path / "Project"
    excel = _write_project(root, groups={}, participants={})
    target = _workbook(excel, "A", None, "P1_A_Results.xlsx")
    other = _workbook(excel, "B", None, "P1_B_Results.xlsx")
    path = root / "project.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for key in (setting, canonical):
        manifest["preprocessing"] = {key: value}
        path.write_text(json.dumps(manifest), encoding="utf-8")
        index = load_project_dataset_index(root)
        assert {row.path for row in index.excluded_workbooks} == (
            {target} if code.endswith("_condition") else {target, other}
        )
        assert code in {row.code for row in index.diagnostics}
    manifest["preprocessing"] = {setting: value, canonical: type(value)()}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert load_project_dataset_index(root).excluded_workbooks == ()


def test_project_dataset_index_filters_participant_condition_exclusions(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={},
        participants={},
    )
    excluded = _workbook(
        excel_root,
        "Negative Valence",
        None,
        "P01_Negative Valence_Results.xlsx",
    )
    included = _workbook(
        excel_root,
        "Positive Valence",
        None,
        "P01_Positive Valence_Results.xlsx",
    )
    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["preprocessing"] = {
        "manual_excluded_participant_conditions": {
            "p01": ["negative valence"],
        }
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    index = load_project_dataset_index(project_root)

    assert [record.path for record in index.workbooks] == [included]
    assert [record.path for record in index.excluded_workbooks] == [excluded]
    assert index.subject_data() == {
        "P01": {"Positive Valence": str(included)}
    }
    diagnostics = [
        row
        for row in index.diagnostics
        if row.code == "excluded_participant_condition"
    ]
    assert len(diagnostics) == 1
    assert diagnostics[0].paths == (excluded,)

    direct = load_project_dataset_index(excluded)
    assert direct.workbooks == ()
    assert [record.path for record in direct.excluded_workbooks] == [excluded]
    assert "excluded_participant_condition" in {
        diagnostic.code for diagnostic in direct.diagnostics
    }


@pytest.mark.parametrize(
    "setting_key",
    (
        "excluded_participant_conditions",
        "participant_condition_exclusions",
    ),
)
def test_project_dataset_index_honors_condition_exclusion_aliases(
    tmp_path: Path,
    setting_key: str,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={},
        participants={},
    )
    excluded = _workbook(
        excel_root,
        "Faces",
        None,
        "P01_Faces_Results.xlsx",
    )
    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["preprocessing"] = {setting_key: {"P01": ["Faces"]}}
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    index = load_project_dataset_index(project_root)

    assert index.workbooks == ()
    assert [record.path for record in index.excluded_workbooks] == [excluded]


def test_project_dataset_index_wraps_malformed_condition_exclusions(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    excel_root = _write_project(
        project_root,
        groups={},
        participants={},
    )
    _workbook(excel_root, "Faces", None, "P01_Faces_Results.xlsx")
    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["preprocessing"] = {
        "manual_excluded_participant_conditions": ["P01", "Faces"]
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    with pytest.raises(
        DatasetIndexError,
        match="manual_excluded_participant_conditions",
    ):
        load_project_dataset_index(project_root)


def test_project_file_scope_rejects_nonworkbooks_and_outside_excel(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    _write_project(project_root, groups={}, participants={})
    outside = project_root / "P01_Faces_Results.xlsx"
    outside.write_text("fixture", encoding="utf-8")

    with pytest.raises(DatasetIndexError, match="outside"):
        load_project_dataset_index(outside)
    with pytest.raises(DatasetIndexError, match=r"\.xlsx"):
        load_project_dataset_index(project_root / "project.json")


def test_project_directory_scope_rejects_siblings_outside_excel(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "Project"
    _write_project(project_root, groups={}, participants={})
    stats_root = project_root / "3 - Statistical Analysis Results"
    stats_root.mkdir()
    _workbook(stats_root, "Exports", None, "P01_summary.xlsx")

    with pytest.raises(DatasetIndexError, match="outside"):
        load_project_dataset_index(stats_root)


def test_exact_generated_identity_precedes_a_longer_participant_prefix(tmp_path):
    excel = _write_project(
        tmp_path,
        groups={"control": ("Controls", "Control")},
        participants={"P01": "control", "P01_01": "control"},
    )
    paths = {
        owner: _workbook(excel, "01", "Control", f"{owner}_01_Results.fpvs")
        for owner in ("P01", "P01_01")
    }
    index = load_project_dataset_index(tmp_path)
    assert {r.participant_id: r.path for r in index.workbooks} == paths
    assert not index.diagnostics
