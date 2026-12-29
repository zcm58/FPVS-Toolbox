from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from Main_App.exports.analysis_ready_workbook import ROI_LONG_SHEET
from Tools.Stats.analysis.repeated_session_contracts import (
    FIXED_ORDER_CONFOUNDING,
)
from Tools.Stats.io.repeated_session_project import (
    REPEATED_SESSION_RESULTS_WORKBOOK,
    analyze_repeated_session_project,
    load_repeated_session_project_data,
    write_repeated_session_results_workbook,
)


def _write_project(root: Path) -> Path:
    root.mkdir()
    manifest = {
        "schema_version": "2.2.0",
        "name": "Repeated project",
        "results_folder": ".",
        "subfolders": {"excel": "1 - Excel Data Files"},
        "groups": {
            "birth_control": {
                "label": "Birth control",
                "folder_name": "Birth Control",
                "raw_input_folder": "Raw/Birth Control",
            },
            "control": {
                "label": "No birth control",
                "folder_name": "Control",
                "raw_input_folder": "Raw/Control",
            },
        },
        "sessions": {
            "luteal": {"label": "Luteal (visit 1)", "visit_index": 1},
            "follicular": {
                "label": "Follicular (visit 2)",
                "visit_index": 2,
            },
        },
        "recording_sources": {
            "bc_luteal": {
                "group_id": "birth_control",
                "session_id": "luteal",
                "raw_input_folder": "Raw/Birth Control/Luteal",
            },
            "bc_follicular": {
                "group_id": "birth_control",
                "session_id": "follicular",
                "raw_input_folder": "Raw/Birth Control/Follicular",
            },
            "control_luteal": {
                "group_id": "control",
                "session_id": "luteal",
                "raw_input_folder": "Raw/Control/Luteal",
            },
            "control_follicular": {
                "group_id": "control",
                "session_id": "follicular",
                "raw_input_folder": "Raw/Control/Follicular",
            },
        },
        "participants": {
            "B1": {"group_id": "birth_control"},
            "B2": {"group_id": "birth_control"},
            "C1": {"group_id": "control"},
            "C2": {"group_id": "control"},
        },
        "recordings": {
            f"{participant}__{session}": {
                "participant_id": participant,
                "session_id": session,
                "source_id": (
                    f"{'bc' if participant.startswith('B') else 'control'}_"
                    f"{session}"
                ),
                "raw_file": (
                    "Raw/"
                    f"{'Birth Control' if participant.startswith('B') else 'Control'}/"
                    f"{'Luteal' if session == 'luteal' else 'Follicular'}/"
                    f"{participant}_{session}.bdf"
                ),
                "visit_index": 1 if session == "luteal" else 2,
            }
            for participant in ("B1", "B2", "C1", "C2")
            for session in ("luteal", "follicular")
        },
    }
    (root / "project.json").write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )
    return root


def _audit_rows() -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    values = {
        "B1": (1.0, 1.5),
        "B2": (2.0, 2.8),
        "C1": (1.2, 1.3),
        "C2": (1.8, 1.7),
    }
    for participant, (first, second) in values.items():
        group_id = "birth_control" if participant.startswith("B") else "control"
        group_label = "Birth control" if group_id == "birth_control" else "No birth control"
        for session_id, session_label, visit, value in (
            ("luteal", "Luteal (visit 1)", 1, first),
            ("follicular", "Follicular (visit 2)", 2, second),
        ):
            rows.append(
                {
                    "PID": participant,
                    "Recording ID": f"{participant}__{session_id}",
                    "Session ID": session_id,
                    "Session": session_label,
                    "Visit Index": visit,
                    "Days From Baseline": 0 if visit == 1 else 14,
                    "Group ID": group_id,
                    "Group": group_label,
                    "Condition": "Angry",
                    "ROI": "Occipital",
                    "Raw Summed BCA": value,
                    "Current Toolbox Exclusion": "No",
                    "QC Flag": "No",
                    "QC Notes": "",
                }
            )
    return pd.DataFrame(rows)


def test_project_adapter_loads_canonical_audit_and_writes_results(
    tmp_path: Path,
) -> None:
    project_root = _write_project(tmp_path / "Project")
    source = project_root / "analysis-ready.xlsx"
    with pd.ExcelWriter(source, engine="openpyxl") as writer:
        _audit_rows().to_excel(writer, sheet_name=ROI_LONG_SHEET, index=False)

    project_data = load_repeated_session_project_data(
        project_root,
        analysis_ready_workbook=source,
    )
    assert project_data.contract.group_ids == ("birth_control", "control")
    assert project_data.contract.session_ids == ("luteal", "follicular")
    assert project_data.available_outcomes[0].condition == "Angry"
    assert set(project_data.data["days_from_baseline"]) == {0.0, 14.0}
    coverage = project_data.recording_pair_coverage().set_index("group_id")
    assert coverage.loc["birth_control", "n_complete_recording_pairs"] == 2
    assert coverage.loc["control", "n_complete_recording_pairs"] == 2

    result = analyze_repeated_session_project(
        project_data,
        outcomes=project_data.available_outcomes,
    )
    primary = result.primary_results.iloc[0]
    assert primary["n_pairs_group_a"] == 2
    assert primary["n_pairs_group_b"] == 2
    assert primary["fixed_order_confounding"] == FIXED_ORDER_CONFOUNDING

    destination = project_root / REPEATED_SESSION_RESULTS_WORKBOOK
    written = write_repeated_session_results_workbook(
        result,
        source_data=project_data.data,
        contract=project_data.contract,
        destination=destination,
    )
    assert written == destination
    assert written.is_file()
    sheets = pd.ExcelFile(written).sheet_names
    assert "Repeated Session Primary" in sheets
    assert "Session Pair Coverage" in sheets
    assert "Repeated Session Long" in sheets


def test_studio_labels_remain_literal_in_paired_results_and_audit(tmp_path):
    from Main_App.exports.analysis_ready_workbook import _write_frames_atomically

    root = _write_project(tmp_path / "Project")
    labels = ["=Contrast", "#NUM!", "01", "1e3"]
    rows = pd.concat([_audit_rows().assign(Condition=label) for label in labels], ignore_index=True)
    source = root / "audit.xlsx"
    _write_frames_atomically(source, {ROI_LONG_SHEET: rows})
    loaded = load_repeated_session_project_data(root, analysis_ready_workbook=source)
    results = analyze_repeated_session_project(loaded, outcomes=loaded.available_outcomes)
    path = write_repeated_session_results_workbook(
        results, source_data=loaded.data, contract=loaded.contract,
        destination=root / REPEATED_SESSION_RESULTS_WORKBOOK,
    )
    with pd.ExcelFile(path) as book:
        for name in ("Repeated Session Primary", "Repeated Session Secondary", "Outcome Pair Audit",
                     "Repeated Session Deltas", "Session Pair Coverage", "Repeated Session Long"):
            data = book.parse(name, keep_default_na=False, dtype=object)
            assert set(data["condition"]) == set(labels)
            if "outcome_id" in data:
                assert set(data["outcome_id"]) == {f"{label}::Occipital" for label in labels}
            if name == "Repeated Session Long":
                assert data["summed_bca_uv"].map(lambda value: isinstance(value, (int, float))).all()


def test_revised_studio_cohort_cannot_reuse_an_older_valid_full_audit(tmp_path: Path) -> None:
    from Main_App.projects import load_project_dataset_index

    root = _write_project(tmp_path / "Project")
    source = root / "previous-release.xlsx"
    with pd.ExcelWriter(source, engine="openpyxl") as writer:
        _audit_rows().to_excel(writer, sheet_name=ROI_LONG_SHEET, index=False)
    path = root / "project.json"
    manifest = json.loads(path.read_bytes())
    manifest["tools"] = {"studio_cohort": {
        "roster_revision": "revised", "versions": ["new"], "visits": {
            key: {"decision": "matched", "recording_id": key,
                  "protocol_version_id": "old" if key.startswith("C2") else "new"}
            for key in manifest["recordings"]
        },
    }}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    index = load_project_dataset_index(root)
    assert "C2" not in index.participants
    assert all(record.participant_id != "C2" for record in index.recordings.values())
    with pytest.raises(ValueError, match="Run Processing and analysis for the reviewed cohort"):
        load_repeated_session_project_data(root, analysis_ready_workbook=source)


def test_project_adapter_rejects_legacy_full_audit_shape(tmp_path: Path) -> None:
    project_root = _write_project(tmp_path / "Project")
    source = project_root / "legacy-audit.xlsx"
    with pd.ExcelWriter(source, engine="openpyxl") as writer:
        pd.DataFrame([{"PID": "B1"}]).to_excel(
            writer,
            sheet_name=ROI_LONG_SHEET,
            index=False,
        )

    with pytest.raises(ValueError, match="not session-aware"):
        load_repeated_session_project_data(
            project_root,
            analysis_ready_workbook=source,
        )


def test_project_adapter_rejects_noncanonical_recording_identity(
    tmp_path: Path,
) -> None:
    project_root = _write_project(tmp_path / "Project")
    source = project_root / "foreign-audit.xlsx"
    rows = _audit_rows()
    rows.loc[0, "Recording ID"] = "B1__foreign"
    with pd.ExcelWriter(source, engine="openpyxl") as writer:
        rows.to_excel(writer, sheet_name=ROI_LONG_SHEET, index=False)

    with pytest.raises(ValueError, match="unknown recording_id 'B1__foreign'"):
        load_repeated_session_project_data(
            project_root,
            analysis_ready_workbook=source,
        )


def test_recording_pair_coverage_keeps_manifest_participants_without_rows(
    tmp_path: Path,
) -> None:
    project_root = _write_project(tmp_path / "Project")
    manifest_path = project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["participants"]["B3"] = {"group_id": "birth_control"}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    source = project_root / "analysis-ready.xlsx"
    with pd.ExcelWriter(source, engine="openpyxl") as writer:
        _audit_rows().to_excel(writer, sheet_name=ROI_LONG_SHEET, index=False)

    project_data = load_repeated_session_project_data(
        project_root,
        analysis_ready_workbook=source,
    )
    coverage = project_data.recording_pair_coverage().set_index("group_id")

    assert coverage.loc["birth_control", "n_participants"] == 3
    assert coverage.loc["birth_control", "n_complete_recording_pairs"] == 2
    assert coverage.loc["birth_control", "n_missing_visit_1_recording"] == 1
    assert coverage.loc["birth_control", "n_missing_visit_2_recording"] == 1


@pytest.mark.parametrize("first, second", [("+01", "+1"), ("01", "1"), ("NA", "N/A")])
def test_project_adapter_retains_literal_labels_and_never_creates_false_pairs(tmp_path, first, second):
    root = _write_project(tmp_path / "Project")
    rows = _audit_rows()
    rows["Condition"] = rows["Visit Index"].map({1: first, 2: second})
    rows["ROI"] = "003"
    rows.loc[0, "Raw Summed BCA"] = float("nan")
    rows.loc[0, "Current Toolbox Exclusion"] = "Yes"
    source = root / "audit.xlsx"
    rows.to_excel(source, sheet_name=ROI_LONG_SHEET, index=False, engine="openpyxl")

    loaded = load_repeated_session_project_data(root, analysis_ready_workbook=source)
    assert {(item.condition, item.roi) for item in loaded.available_outcomes} == {
        (first, "003"), (second, "003"),
    }
    assert loaded.data.iloc[0].excluded and pd.isna(loaded.data.iloc[0].summed_bca_uv)
    results = analyze_repeated_session_project(loaded, outcomes=loaded.available_outcomes)
    assert set(results.primary_results["n_pairs_group_a"]) == {0}
    assert set(results.primary_results["n_pairs_group_b"]) == {0}
    assert set(results.primary_results["inference_status"]) == {"not_estimable"}


@pytest.mark.parametrize("ids", [("001", "002", "003", "004"), ("NA", "N/A", "True", "False")])
def test_project_adapter_retains_literal_manifest_ids(tmp_path, ids):
    root = _write_project(tmp_path / "Project")
    path = root / "project.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    rows = _audit_rows()
    mapping = dict(zip(manifest["participants"], ids))
    manifest["participants"] = {mapping[key]: info for key, info in manifest["participants"].items()}
    for item in manifest["recordings"].values():
        item["participant_id"] = mapping[item["participant_id"]]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    rows["PID"] = rows["PID"].map(mapping)
    source = root / "audit.xlsx"
    rows.to_excel(source, sheet_name=ROI_LONG_SHEET, index=False, engine="openpyxl")

    loaded = load_repeated_session_project_data(root, analysis_ready_workbook=source)
    assert set(loaded.data.participant_id) == set(ids)


@pytest.mark.parametrize("column, value, message", [
    ("Condition", "", "condition values must be non-empty"),
    ("Raw Summed BCA", "unknown", "summed_bca_uv must be numeric"),
    ("Raw Summed BCA", False, "summed_bca_uv"),
    ("Raw Summed BCA", True, "summed_bca_uv"),
    ("Visit Index", "??", "visit_index must contain"),
    ("Visit Index", True, "visit_index"),
    ("Days From Baseline", False, "days_from_baseline"),
    ("Days From Baseline", float("inf"), "days_from_baseline"),
    ("QC Flag", "unknown", "Expected a Yes/No"),
    ("QC Flag", "", "Expected a Yes/No"),
    ("Current Toolbox Exclusion", "nan", "Expected a Yes/No"),
    ("Current Toolbox Exclusion", "", "Expected a Yes/No"),
])
def test_literal_reader_still_rejects_malformed_audit_rows(tmp_path, column, value, message):
    root = _write_project(tmp_path / "Project")
    rows = _audit_rows().astype(object)
    # A real 1 or 0 earlier in this column must not mask a later TRUE or FALSE.
    rows.loc[2 if isinstance(value, bool) else 0, column] = value
    path = root / "audit.xlsx"
    rows.to_excel(path, sheet_name=ROI_LONG_SHEET, index=False, engine="openpyxl")
    with pytest.raises(ValueError, match=message):
        load_repeated_session_project_data(root, analysis_ready_workbook=path)
