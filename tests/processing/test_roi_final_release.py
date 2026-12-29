from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from Main_App.io import BIOSEMI64_CHANNELS, biosemi64_geometry_identity
from Main_App.processing.preprocessing_outcome import build_preprocessing_outcome
from Main_App.processing import frequency_domain_qc
from Main_App.processing.recording_condition_outcomes import (
    CELL_EXCLUDED,
    CELL_READY,
    RecordingConditionCellOutcome,
    RecordingConditionOutcomeError,
    RecordingConditionOutcomeLedger,
    require_indexed_condition_outputs,
)
from Main_App.processing.roi_coverage import (
    ROI_COVERAGE_STAGE_FINAL,
    ROI_COVERAGE_STAGE_PRE_REVIEW,
    ROI_VALUE_AVAILABLE,
    ROI_VALUE_UNAVAILABLE,
    RoiCoverageGateError,
    RoiCoverageLedger,
    build_final_roi_coverage,
    build_pre_review_roi_coverage,
    load_final_release_receipt,
    load_roi_coverage,
    record_final_release_readiness,
    require_current_final_release,
    require_final_release_readiness,
    require_project_final_release,
)
from Main_App.processing.processing_ledger import save_ledger
from Main_App.processing.post_processing_context import post_processing_validation_scope
from Main_App.processing.roi_settings import build_roi_definition_snapshot


def _write_source(path: Path, *, missing_channel: str | None = None) -> None:
    channels = [channel for channel in BIOSEMI64_CHANNELS if channel != missing_channel]
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame(
            {
                "Electrode": channels,
                "1.2000_Hz": [float(index + 1) for index in range(len(channels))],
                "2.4000_Hz": [float(index + 2) for index in range(len(channels))],
            }
        ).to_excel(writer, sheet_name="BCA (uV)", index=False)
        pd.DataFrame(
            {
                "Target Frequency (Hz)": [1.2, 2.4],
                "BCA Available": [True, True],
            }
        ).to_excel(writer, sheet_name="Spectral Eligibility", index=False)


def _cell(
    path: Path,
    *,
    recording: str = "P01__visit_1",
    participant: str = "P01",
    condition: str = "Faces",
    status: str = CELL_READY,
) -> RecordingConditionCellOutcome:
    contributing = status == CELL_READY
    artifact = None
    if contributing:
        stat = path.stat()
        artifact = {
            "path": str(path.resolve()),
            "size": int(stat.st_size),
            "mtime_ns": int(stat.st_mtime_ns),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    return RecordingConditionCellOutcome(
        cell_id=f"{recording}:{condition}",
        processing_id=recording,
        participant_id=participant,
        group_id="control",
        condition_label=condition,
        condition_code=1,
        status=status,
        reason_codes=() if contributing else ("explicit_no_output_exclusion",),
        planned_occurrence_count=1,
        retained_occurrence_count=1 if contributing else 0,
        excluded_occurrence_count=0 if contributing else 1,
        unavailable_occurrence_count=0,
        failed_or_unresolved_occurrence_count=0,
        contributor_count=1 if contributing else 0,
        expected_cell_fingerprint="expected-cell",
        export_receipt=(
            {
                "path": str(path.resolve()),
                "geometry": biosemi64_geometry_identity(),
                "workbook_write": {"artifact": artifact},
            }
            if contributing
            else None
        ),
    )


def _outcomes(*cells: RecordingConditionCellOutcome) -> RecordingConditionOutcomeLedger:
    return RecordingConditionOutcomeLedger(
        expected_plan_run_id="run-1",
        expected_plan_fingerprint="expected-plan",
        cells=tuple(cells),
    )


def test_outcome_serializes_each_cell_once_and_rehashes_changed_receipts(tmp_path, monkeypatch):
    path = tmp_path / "faces.xlsx"
    _write_source(path)
    cell = _cell(path)
    outcomes = _outcomes(cell)
    calls = []
    original = RecordingConditionCellOutcome.canonical_payload

    def counted(instance):
        calls.append(instance.cell_id)
        return original(instance)

    monkeypatch.setattr(RecordingConditionCellOutcome, "canonical_payload", counted)
    first = outcomes.to_payload()
    assert calls == [cell.cell_id]
    assert first["fingerprint"] == outcomes.fingerprint
    assert first["cells"][0]["fingerprint"] == cell.fingerprint
    cell.export_receipt["value"] = -0.0
    changed = outcomes.to_payload()
    assert changed["fingerprint"] != first["fingerprint"]
    cell.export_receipt["value"] = 0.0
    assert outcomes.to_payload()["fingerprint"] != changed["fingerprint"]
    cell.export_receipt["value"] = float("nan")
    with pytest.raises(ValueError):
        outcomes.to_payload()


def test_roi_coverage_serializes_each_cell_once_and_rehashes_changed_decisions(tmp_path, monkeypatch):
    path = tmp_path / "faces.xlsx"
    _write_source(path)
    cell = _cell(path)
    coverage = build_pre_review_roi_coverage(
        tmp_path, outcome_ledger=_outcomes(cell), processing_ledger=_processing_ledger(cell.processing_id),
        roi_snapshot=_snapshot(), persist=False,
    )
    cell_calls = []
    coverage_cell = coverage.cells[0]
    cell_class = type(coverage_cell)
    original_coverage = cell_class.canonical_payload

    def counted_coverage(instance):
        cell_calls.append(instance.cell_id)
        return original_coverage(instance)

    monkeypatch.setattr(cell_class, "canonical_payload", counted_coverage)
    saved = coverage.to_payload()
    assert cell_calls == [coverage_cell.cell_id]
    assert saved["fingerprint"] == coverage.fingerprint
    coverage.decision_payload["unicode"] = "é"
    assert coverage.to_payload()["fingerprint"] != saved["fingerprint"]


def _processing_ledger(*recordings: str, interpolated: tuple[str, ...] = ()) -> dict:
    outcome = build_preprocessing_outcome(
        processing_status="completed",
        interpolation_status="succeeded" if interpolated else "not_needed",
        interpolation_requested_channels=interpolated,
        interpolation_successful_channels=interpolated,
    )
    return {
        "schema_version": 1,
        "entries": {
            recording: {"preprocessing_outcome": outcome.to_payload()}
            for recording in recordings
        },
    }


@dataclass(frozen=True)
class _Decisions:
    decision_fingerprint: str = "review-fingerprint"
    review_complete: bool = True
    excluded_participants: frozenset[str] = frozenset()
    excluded_recordings: frozenset[str] = frozenset()
    excluded_participant_conditions: dict = None  # type: ignore[assignment]
    excluded_recording_conditions: dict = None  # type: ignore[assignment]
    excluded_electrodes_by_participant_condition: dict = None  # type: ignore[assignment]
    excluded_electrodes_by_recording_condition: dict = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        for name in (
            "excluded_participant_conditions",
            "excluded_recording_conditions",
            "excluded_electrodes_by_participant_condition",
            "excluded_electrodes_by_recording_condition",
        ):
            if getattr(self, name) is None:
                object.__setattr__(self, name, {})

    def to_payload(self) -> dict[str, object]:
        return {
            "decision_fingerprint": self.decision_fingerprint,
            "review_complete": self.review_complete,
            "excluded_recordings": sorted(self.excluded_recordings),
            "excluded_participants": sorted(self.excluded_participants),
            "decision_count": sum(
                len(value)
                for value in (
                    self.excluded_participant_conditions,
                    self.excluded_recording_conditions,
                    self.excluded_electrodes_by_participant_condition,
                    self.excluded_electrodes_by_recording_condition,
                )
            ),
        }


def _snapshot():
    return build_roi_definition_snapshot(
        [("Posterior", ["Oz", "O1"]), ("Frontal", ["Fp1"])]
    )


def _real_decisions(**exclusions):
    values = dict(
        decision_fingerprint="review-fingerprint", review_complete=True,
        excluded_participants=frozenset(), excluded_recordings=frozenset(),
        excluded_participant_conditions=frozenset(), excluded_recording_conditions=frozenset(),
        excluded_electrodes_by_participant_condition={},
        excluded_electrodes_by_recording_condition={}, reviewed_decisions=(),
    )
    values.update(exclusions)
    return frequency_domain_qc.FrequencyDomainCoverageDecisions(**values)


def test_condition_repair_coverage_is_attributed_only_to_its_condition(tmp_path):
    paths = [tmp_path / "Faces.xlsx", tmp_path / "Objects.xlsx"]
    for path in paths:
        _write_source(path)
    faces = _cell(paths[0], condition="Faces")
    faces = replace(faces, export_receipt={**faces.export_receipt,
        "condition_electrode_interpolation": {
            "version": "condition_electrode_interpolation_v1", "status": "completed",
            "fingerprint": "completed-proof", "interpolated_channels": ["Fp1", "Oz"],
            "requested_channels": ["Oz"], "spans": [{"condition_label": "Faces"}],
        }})
    objects = _cell(paths[1], condition="Objects")
    coverage = build_pre_review_roi_coverage(tmp_path, outcome_ledger=_outcomes(faces, objects),
        processing_ledger=_processing_ledger("P01__visit_1", interpolated=("Fp1",)),
        roi_snapshot=_snapshot(), persist=False)
    by_condition = {cell.condition_label: cell for cell in coverage.cells}
    assert set(by_condition["Faces"].source_evidence.successfully_interpolated_channels) == {"Fp1", "Oz"}
    assert by_condition["Objects"].source_evidence.successfully_interpolated_channels == ("Fp1",)


@pytest.mark.parametrize("scope", [
    "participant", "recording", "participant_condition", "recording_condition",
    "participant_electrode", "recording_electrode",
])
def test_real_qc_decisions_and_durable_payload_preserve_exact_exclusion_scope(tmp_path, scope):
    identities = (
        ("P01__visit_1", "P01", "Faces"), ("P01__visit_1", "P01", "Objects"),
        ("P01__visit_2", "P01", "Faces"), ("P02__visit_1", "P02", "Faces"),
    )
    cells = []
    originals = {}
    for recording, participant, condition in identities:
        source = tmp_path / f"{recording}_{condition}.xlsx"
        _write_source(source)
        originals[source] = source.read_bytes()
        cells.append(_cell(source, recording=recording, participant=participant, condition=condition))
    outcomes = _outcomes(*cells)
    pre = build_pre_review_roi_coverage(
        tmp_path, outcome_ledger=outcomes,
        processing_ledger=_processing_ledger("P01__visit_1", "P01__visit_2", "P02__visit_1"),
        roi_snapshot=_snapshot(), persist=False,
    )
    changes = {
        "participant": {"excluded_participants": frozenset({"p01"})},
        "recording": {"excluded_recordings": frozenset({"p01__visit_1"})},
        "participant_condition": {"excluded_participant_conditions": frozenset({("p01", "fAcEs")})},
        "recording_condition": {"excluded_recording_conditions": frozenset({("p01__visit_1", "fAcEs")})},
        "participant_electrode": {"excluded_electrodes_by_participant_condition": {("p01", "fAcEs"): frozenset({"Oz"})}},
        "recording_electrode": {"excluded_electrodes_by_recording_condition": {("p01__visit_1", "fAcEs"): frozenset({"Oz"})}},
    }[scope]
    decisions = _real_decisions(**changes)
    affected = {
        "participant": {0, 1, 2}, "recording": {0, 1},
        "participant_condition": {0, 2}, "recording_condition": {0},
        "participant_electrode": {0, 2}, "recording_electrode": {0},
    }[scope]
    whole_cell = not scope.endswith("electrode")
    observed_payloads = []
    for representation in (decisions, json.loads(json.dumps(decisions.to_payload()))):
        final = build_final_roi_coverage(
            tmp_path, outcome_ledger=outcomes, frequency_decisions=representation,
            pre_review_coverage=pre, persist=False,
        )
        observed_payloads.append(final.to_payload())
        for index, cell in enumerate(final.cells):
            is_affected = index in affected
            assert cell.outcome_status == CELL_READY
            assert cell.source_evidence == pre.cells[index].source_evidence
            assert cell.downstream_cell_excluded is (is_affected and whole_cell)
            assert cell.decision_reason_codes == (
                (f"reviewed_{scope}_exclusion",) if is_affected and whole_cell else ()
            )
            by_roi = {roi.roi_name: roi for roi in cell.roi_memberships}
            assert by_roi["Posterior"].status == (ROI_VALUE_UNAVAILABLE if is_affected else ROI_VALUE_AVAILABLE)
            assert by_roi["Frontal"].status == (
                ROI_VALUE_UNAVAILABLE if is_affected and whole_cell else ROI_VALUE_AVAILABLE
            )
            assert by_roi["Posterior"].excluded_channels == (("Oz",) if is_affected and not whole_cell else ())
            assert cell.whole_scalp_normalization.status == (ROI_VALUE_UNAVAILABLE if is_affected else ROI_VALUE_AVAILABLE)
        require_final_release_readiness(outcomes, final, expected_decision_fingerprint=decisions.decision_fingerprint)
    assert observed_payloads[0] == observed_payloads[1]
    assert all(path.read_bytes() == original for path, original in originals.items())


@pytest.mark.parametrize("scope", ["participant_condition", "recording_condition", "none"])
def test_hash_valid_old_coverage_must_agree_with_canonical_condition_decisions(tmp_path, scope):
    source = tmp_path / "Faces.xlsx"
    _write_source(source)
    outcomes = _outcomes(_cell(source))
    pre = build_pre_review_roi_coverage(
        tmp_path, outcome_ledger=outcomes, processing_ledger=_processing_ledger("P01__visit_1"),
        roi_snapshot=_snapshot(), persist=False,
    )
    changes = {
        "participant_condition": {"excluded_participant_conditions": frozenset({("P01", "Faces")})},
        "recording_condition": {"excluded_recording_conditions": frozenset({("P01__visit_1", "Faces")})},
        "none": {},
    }[scope]
    decisions = _real_decisions(**changes)
    correct = build_final_roi_coverage(
        tmp_path, outcome_ledger=outcomes, frequency_decisions=decisions,
        pre_review_coverage=pre, persist=False,
    )
    # Earlier coverage could be consistently hashed while silently ignoring
    # canonical condition pair sets. Also reject an unjustified exclusion.
    contradicted_cell = (
        pre.cells[0] if scope != "none"
        else replace(correct.cells[0], downstream_cell_excluded=True)
    )
    old = replace(correct, cells=(contradicted_cell,))
    restored = RoiCoverageLedger.from_payload(json.loads(json.dumps(old.to_payload())))
    assert restored.fingerprint == old.fingerprint
    with pytest.raises(RoiCoverageGateError, match="Rerun reviewed post-processing"):
        require_final_release_readiness(
            outcomes, restored, expected_decision_fingerprint=decisions.decision_fingerprint,
        )
    receipt = require_final_release_readiness(
        outcomes, correct, expected_decision_fingerprint=decisions.decision_fingerprint,
    )
    assert receipt.roi_coverage_fingerprint == correct.fingerprint


def test_pre_review_persists_exact_source_and_interpolation_provenance(tmp_path):
    source = tmp_path / "Faces.xlsx"
    _write_source(source)
    outcomes = _outcomes(_cell(source))

    coverage = build_pre_review_roi_coverage(
        SimpleNamespace(project_root=tmp_path),
        outcome_ledger=outcomes,
        processing_ledger=_processing_ledger(
            "P01__visit_1",
            interpolated=("Oz", "O1"),
        ),
        roi_snapshot=_snapshot(),
    )

    assert coverage.stage == ROI_COVERAGE_STAGE_PRE_REVIEW
    posterior = coverage.cells[0].roi_memberships[0]
    assert posterior.status == ROI_VALUE_AVAILABLE
    assert posterior.used_channels == ("Oz", "O1")
    assert posterior.interpolated_channels == ("Oz", "O1")
    assert posterior.all_members_interpolated_warning
    loaded = load_roi_coverage(tmp_path, stage=ROI_COVERAGE_STAGE_PRE_REVIEW)
    assert loaded == coverage


def test_final_coverage_invalidates_only_roi_with_excluded_member_and_all_normalized(
    tmp_path,
):
    source = tmp_path / "Faces.xlsx"
    _write_source(source)
    outcomes = _outcomes(_cell(source))
    pre = build_pre_review_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        processing_ledger=_processing_ledger("P01__visit_1"),
        roi_snapshot=_snapshot(),
    )
    decisions = _Decisions(
        excluded_electrodes_by_recording_condition={
            ("P01__visit_1", "Faces"): frozenset({"Oz"})
        }
    )

    final = build_final_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        frequency_decisions=decisions,
        pre_review_coverage=pre,
    )

    by_roi = {row.roi_name: row for row in final.cells[0].roi_memberships}
    assert by_roi["Posterior"].status == ROI_VALUE_UNAVAILABLE
    assert by_roi["Posterior"].excluded_channels == ("Oz",)
    assert by_roi["Posterior"].used_channels == ()
    assert by_roi["Frontal"].status == ROI_VALUE_AVAILABLE
    assert by_roi["Frontal"].used_channels == ("Fp1",)
    assert final.cells[0].whole_scalp_normalization.status == ROI_VALUE_UNAVAILABLE
    assert final.cells[0].whole_scalp_normalization.used_channels == ()

    receipt = record_final_release_readiness(
        tmp_path,
        outcomes,
        final,
        expected_decision_fingerprint=decisions.decision_fingerprint,
    )
    assert receipt.status == "passed"
    assert load_roi_coverage(tmp_path, stage=ROI_COVERAGE_STAGE_FINAL) == final
    assert load_final_release_receipt(tmp_path) == receipt


def test_outside_roi_exclusion_preserves_complete_raw_roi(tmp_path):
    source = tmp_path / "Faces.xlsx"
    _write_source(source)
    outcomes = _outcomes(_cell(source))
    pre = build_pre_review_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        processing_ledger=_processing_ledger("P01__visit_1"),
        roi_snapshot=_snapshot(),
        persist=False,
    )
    final = build_final_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        frequency_decisions=_Decisions(
            excluded_electrodes_by_recording_condition={
                ("P01__visit_1", "Faces"): frozenset({"Fp1"})
            }
        ),
        pre_review_coverage=pre,
        persist=False,
    )

    posterior = final.cells[0].roi_memberships[0]
    assert posterior.status == ROI_VALUE_AVAILABLE
    assert posterior.used_channels == ("Oz", "O1")
    assert final.cells[0].whole_scalp_normalization.status == ROI_VALUE_UNAVAILABLE


def test_no_output_cell_is_accounted_without_a_workbook(tmp_path):
    outcomes = _outcomes(
        _cell(tmp_path / "absent.xlsx", status=CELL_EXCLUDED),
    )

    pre = build_pre_review_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        processing_ledger={"entries": {}},
        roi_snapshot=_snapshot(),
        persist=False,
    )

    assert pre.cells[0].source_evidence is None
    assert pre.cells[0].roi_memberships == ()


def test_source_prevalidation_rejects_missing_retained_scalp_row(tmp_path):
    source = tmp_path / "Faces.xlsx"
    _write_source(source, missing_channel="Oz")
    outcomes = _outcomes(_cell(source))

    with pytest.raises(RoiCoverageGateError, match="missing retained scalp"):
        build_pre_review_roi_coverage(
            tmp_path,
            outcome_ledger=outcomes,
            processing_ledger=_processing_ledger("P01__visit_1"),
            roi_snapshot=_snapshot(),
            persist=False,
        )


def test_final_release_rejects_a_different_review_fingerprint(tmp_path):
    source = tmp_path / "Faces.xlsx"
    _write_source(source)
    outcomes = _outcomes(_cell(source))
    pre = build_pre_review_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        processing_ledger=_processing_ledger("P01__visit_1"),
        roi_snapshot=_snapshot(),
        persist=False,
    )
    final = build_final_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        frequency_decisions=_Decisions(),
        pre_review_coverage=pre,
        persist=False,
    )

    with pytest.raises(RoiCoverageGateError, match="stale QC-03/QC-17"):
        require_final_release_readiness(
            outcomes,
            final,
            expected_decision_fingerprint="different-review",
        )


@pytest.mark.parametrize("artifact", ["workbook", "condition_companion", "spectral_companion"])
@pytest.mark.parametrize("failure", ["missing", "changed"])
@pytest.mark.parametrize("condition_excluded", [False, True])
@post_processing_validation_scope()
def test_current_final_release_rejects_a_changed_source_workbook(tmp_path, artifact, failure, condition_excluded):
    from Main_App.Shared.post_process_excel import write_results_workbook

    source = tmp_path / "Faces.xlsx"
    _write_source(source)
    write_receipt = None
    if artifact != "workbook":
        frames = pd.read_excel(source, sheet_name=None)
        if artifact == "spectral_companion":
            frames["FullFFT Amplitude (uV)"] = pd.DataFrame({
                "Electrode": list(BIOSEMI64_CHANNELS),
                "0.0000_Hz": [1.0] * len(BIOSEMI64_CHANNELS),
            })
        write_receipt = write_results_workbook(str(source), frames)
    cell = _cell(source)
    if write_receipt is not None:
        cell.export_receipt["workbook_write"].update(write_receipt)
    outcomes = _outcomes(cell)
    save_ledger(
        tmp_path,
        {"recording_condition_outcomes": outcomes.to_payload()},
    )
    pre = build_pre_review_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        processing_ledger=_processing_ledger("P01__visit_1"),
        roi_snapshot=_snapshot(),
    )
    final = build_final_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        frequency_decisions=_real_decisions(excluded_recording_conditions=(
            frozenset({("P01__visit_1", "Faces")}) if condition_excluded else frozenset()
        )),
        pre_review_coverage=pre,
    )
    assert final.cells[0].downstream_cell_excluded is condition_excluded
    record_final_release_readiness(
        tmp_path,
        outcomes,
        final,
        expected_decision_fingerprint="review-fingerprint",
    )

    assert require_current_final_release(
        tmp_path,
        expected_decision_fingerprint="review-fingerprint",
    )[1] == final

    target = source if artifact == "workbook" else source.with_name(write_receipt[artifact]["path"])
    if failure == "missing":
        target.unlink()
    else:
        target.write_bytes(target.read_bytes() + b"changed after release")
    message = "workbook changed or is missing" if artifact == "workbook" else "data companion"
    with pytest.raises(RoiCoverageGateError, match=message):
        require_current_final_release(
            tmp_path,
            expected_decision_fingerprint="review-fingerprint",
        )


def test_release_scope_reuses_validated_sources_and_detaches_returned_coverage(tmp_path, monkeypatch):
    from Main_App.processing import processing_ledger, roi_coverage

    source = tmp_path / "Faces.xlsx"
    _write_source(source)
    outcomes = _outcomes(_cell(source))
    save_ledger(tmp_path, {"recording_condition_outcomes": outcomes.to_payload()})
    pre = build_pre_review_roi_coverage(
        tmp_path, outcome_ledger=outcomes,
        processing_ledger=_processing_ledger("P01__visit_1"), roi_snapshot=_snapshot(),
    )
    final = build_final_roi_coverage(
        tmp_path, outcome_ledger=outcomes,
        frequency_decisions=_real_decisions(), pre_review_coverage=pre,
    )
    record_final_release_readiness(
        tmp_path, outcomes, final, expected_decision_fingerprint="review-fingerprint",
    )
    read_ledger = Mock(wraps=processing_ledger.load_ledger)
    read_artifact = Mock(wraps=roi_coverage._current_workbook_artifact)
    monkeypatch.setattr(processing_ledger, "load_ledger", read_ledger)
    monkeypatch.setattr(roi_coverage, "_current_workbook_artifact", read_artifact)
    with post_processing_validation_scope():
        first = require_current_final_release(tmp_path, expected_decision_fingerprint="review-fingerprint")
        assert first[1] == final
        first[1].decision_payload["caller_mutation"] = True
        second = require_current_final_release(tmp_path, expected_decision_fingerprint="review-fingerprint")
        assert second[1] == final
        assert read_ledger.call_count == read_artifact.call_count == 1
    require_current_final_release(tmp_path, expected_decision_fingerprint="review-fingerprint")
    assert read_ledger.call_count == read_artifact.call_count == 2

    ledger = read_ledger(tmp_path)
    ledger["expected_recording_condition_plan"] = {"run_id": "next", "fingerprint": "expected-plan"}
    save_ledger(tmp_path, ledger)
    with pytest.raises(RoiCoverageGateError, match="current recording plan"):
        require_current_final_release(tmp_path, expected_decision_fingerprint="review-fingerprint")


@pytest.mark.parametrize("still_registered", [False, True])
def test_release_scope_rejects_preprocessing_screen_change(tmp_path: Path, still_registered: bool) -> None:
    source = tmp_path / "Faces.xlsx"
    _write_source(source)
    outcomes = _outcomes(_cell(source, recording="P01"))
    ledger = _processing_ledger("P01")
    ledger["entries"]["P01"].update(status="completed", participant_id="P01")
    ledger["recording_condition_outcomes"] = outcomes.to_payload()
    save_ledger(tmp_path, ledger)
    manifest_path = tmp_path / "project.json"
    manifest = {"participants": {"P01": {}}, "preprocessing": {}}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    pre = build_pre_review_roi_coverage(
        tmp_path, outcome_ledger=outcomes, processing_ledger=ledger, roi_snapshot=_snapshot(),
    )
    final = build_final_roi_coverage(
        tmp_path, outcome_ledger=outcomes,
        frequency_decisions=_real_decisions(), pre_review_coverage=pre,
    )
    record_final_release_readiness(
        tmp_path, outcomes, final, expected_decision_fingerprint="review-fingerprint",
    )
    with post_processing_validation_scope():
        require_current_final_release(tmp_path, expected_decision_fingerprint="review-fingerprint")
        manifest["experimental_qc"] = {"kurtosis_screening_enabled": False}
        if not still_registered:
            manifest["participants"] = {"P02": {}}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with pytest.raises(RoiCoverageGateError, match="Run Processing again"):
            require_current_final_release(tmp_path, expected_decision_fingerprint="review-fingerprint")


@post_processing_validation_scope()
def test_project_final_release_rejects_changed_decision_payload_with_same_fingerprint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "Faces.xlsx"
    _write_source(source)
    outcomes = _outcomes(_cell(source))
    save_ledger(
        tmp_path,
        {"recording_condition_outcomes": outcomes.to_payload()},
    )
    pre = build_pre_review_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        processing_ledger=_processing_ledger("P01__visit_1"),
        roi_snapshot=_snapshot(),
    )
    decisions = _Decisions()
    final = build_final_roi_coverage(
        tmp_path,
        outcome_ledger=outcomes,
        frequency_decisions=decisions,
        pre_review_coverage=pre,
    )
    record_final_release_readiness(
        tmp_path,
        outcomes,
        final,
        expected_decision_fingerprint=decisions.decision_fingerprint,
    )
    changed_payload = decisions.to_payload()
    changed_payload["decision_count"] = 1
    monkeypatch.setattr(
        frequency_domain_qc,
        "resolve_frequency_qc_coverage_decisions",
        lambda _root: SimpleNamespace(
            decision_fingerprint=decisions.decision_fingerprint,
            to_payload=lambda: changed_payload,
        ),
    )

    with pytest.raises(RoiCoverageGateError, match="decision evidence changed"):
        require_project_final_release(tmp_path)


@pytest.mark.parametrize("change", ["missing", "condition", "path", "participant", "status"])
def test_excluded_workbook_still_needs_its_original_receipt(tmp_path, change):
    from Main_App.projects import load_project_dataset_index

    source = tmp_path / "1 - Excel Data Files" / "Faces" / "P01_Faces_Results.xlsx"
    _write_source(source)
    manifest = {"event_map": {"Faces": 1}, "preprocessing": {"manual_excluded_participants": ["P01"]}}
    (tmp_path / "project.json").write_text(json.dumps(manifest), encoding="utf8")
    cell = _cell(source, recording="P01")
    ledger = {
        "entries": {"P01": {"status": "completed"}},
        "recording_condition_outcomes": _outcomes(cell).to_payload(),
    }
    index = load_project_dataset_index(tmp_path)
    assert not index.workbooks and len(index.excluded_workbooks) == 1
    require_indexed_condition_outputs(index, ledger)

    if change == "missing":
        source.rename(source.with_suffix(".offline"))
    elif change == "condition":
        cell = replace(cell, condition_code=9)
    elif change == "path":
        cell = replace(cell, export_receipt={**cell.export_receipt, "path": str(tmp_path / "other.xlsx")})
    elif change == "participant":
        cell = replace(cell, participant_id="P02")
    else:
        ledger["entries"]["P01"]["status"] = "failed"
    ledger["recording_condition_outcomes"] = _outcomes(cell).to_payload()
    with pytest.raises(RecordingConditionOutcomeError, match="P01/Faces"):
        require_indexed_condition_outputs(load_project_dataset_index(tmp_path), ledger)


@pytest.mark.parametrize("change", [
    "missing", "swapped", "extra", "excluded", "unprocessed", "screen", "plan", "run",
])
def test_regional_snr_uses_only_current_recording_results(tmp_path, change):
    from Main_App.exports.regional_snr import _check_inputs
    from Main_App.projects import load_project_dataset_index

    folder = tmp_path / "1 - Excel Data Files" / "Faces"
    first, second = (folder / f"{pid}_Faces_Results.xlsx" for pid in ("P01", "P02"))
    _write_source(first)
    _write_source(second, missing_channel="Oz")
    manifest = {"event_map": {"Faces": 1}}
    path = tmp_path / "project.json"
    path.write_text(json.dumps(manifest), encoding="utf8")
    cells = (_cell(first, recording="P01"), _cell(second, recording="P02", participant="P02"))
    ledger = {
        "entries": {c.processing_id: {"status": "completed"} for c in cells},
        "recording_condition_outcomes": _outcomes(*cells).to_payload(),
        "expected_recording_condition_plan": {"run_id": "run-1", "fingerprint": "expected-plan"},
    }
    save_ledger(tmp_path, ledger)
    _check_inputs(load_project_dataset_index(tmp_path))
    if change == "excluded":
        manifest["preprocessing"] = {"manual_excluded_participants": ["P01"]}
        path.write_text(json.dumps(manifest), encoding="utf8")
        index = load_project_dataset_index(tmp_path)
        assert len(index.workbooks) == len(index.excluded_workbooks) == 1
        _check_inputs(index)
        return
    if change == "missing":
        first.rename(first.with_suffix(".offline"))
    elif change == "swapped":
        first.write_bytes(second.read_bytes())
    elif change == "extra":
        _write_source(folder / "P03_Faces_Results.xlsx")
    elif change == "unprocessed":
        save_ledger(tmp_path, {"entries": {}})
        manifest["tools"] = {"studio_cohort": {"visits": {}}}
    elif change in {"plan", "run"}:
        from Main_App.processing.recording_condition_outcomes import load_recording_condition_outcomes

        ledger["expected_recording_condition_plan"]["fingerprint" if change == "plan" else "run_id"] = "updated"
        save_ledger(tmp_path, ledger)
        assert load_recording_condition_outcomes(ledger) == _outcomes(*cells)
    else:
        manifest["experimental_qc"] = {"kurtosis_screening_enabled": False}
    path.write_text(json.dumps(manifest), encoding="utf8")
    with pytest.raises((ValueError, RuntimeError), match="Processing|processing"):
        _check_inputs(load_project_dataset_index(tmp_path))


@pytest.mark.parametrize("key,value,expected", [
    ("manual_excluded_recording_conditions", {"P01__visit_1": ["Faces"]}, [True, False]),
    ("manual_excluded_participant_conditions", {"P01": ["faces"]}, [True, True]),
    ("manual_excluded_participants", ["P01"], [True, True]),
    ("manual_excluded_recordings", ["P01__visit_2"], [False, True]),
    ("manually_excluded_participants", ["p01"], [True, True]),
    ("excluded_recordings", ["p01__visit_2"], [False, True]),
    ("recording_condition_exclusions", {"P01__visit_1": ["faces"]}, [True, False]),
    ("participant_condition_exclusions", {"p01": ["Faces"]}, [True, True]),
])
def test_late_preprocessing_exclusions_reach_release_and_round_trip(tmp_path, key, value, expected):
    sources = [tmp_path / f"Faces{index}.xlsx" for index in (1, 2)]
    for path in sources:
        _write_source(path)
    outcomes = _outcomes(_cell(sources[0]), _cell(sources[1], recording="P01__visit_2"))
    pre = build_pre_review_roi_coverage(
        tmp_path, outcome_ledger=outcomes,
        processing_ledger=_processing_ledger("P01__visit_1", "P01__visit_2"),
        roi_snapshot=_snapshot(), persist=False,
    )
    (tmp_path / "project.json").write_text(json.dumps({"preprocessing": {key: value}}), encoding="utf8")
    decisions = _real_decisions()
    coverage = build_final_roi_coverage(
        tmp_path, outcome_ledger=outcomes, frequency_decisions=decisions,
        pre_review_coverage=pre, persist=False,
    )
    assert [cell.downstream_cell_excluded for cell in coverage.cells] == expected
    assert not any(cell.downstream_cell_excluded for cell in pre.cells)
    for cell, omitted in zip(coverage.cells, expected, strict=True):
        assert bool(cell.whole_scalp_normalization.used_channels) != omitted
        assert cell.source_evidence is not None
        assert all(bool(roi.used_channels) != omitted for roi in cell.roi_memberships)
    restored = type(coverage).from_payload(coverage.to_payload())
    require_final_release_readiness(
        outcomes, restored, expected_decision_fingerprint=decisions.decision_fingerprint,
    )
