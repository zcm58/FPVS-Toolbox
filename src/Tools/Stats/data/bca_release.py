"""Bind both Summed BCA policies to the same final QC release."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from Main_App.processing.roi_settings import build_roi_definition_snapshot

if TYPE_CHECKING:
    from Main_App.processing.roi_coverage import RecordingConditionRoiCoverage, RoiCoverageLedger


def released_roi_definitions(
    coverage: RoiCoverageLedger,
    rois: Mapping[str, Sequence[str]],
    *,
    context: str,
) -> dict[str, list[str]]:
    frozen = {roi.name: list(roi.electrodes) for roi in coverage.roi_snapshot.rois}
    normalized = build_roi_definition_snapshot(rois).as_mapping()
    if normalized != frozen:
        raise RuntimeError(
            f"{context} ROI definitions differ from the current frozen "
            "QC-21 snapshot. Rerun post-processing."
        )
    return normalized


def released_workbook_cells(
    coverage: RoiCoverageLedger | None,
    subjects: Sequence[str],
    conditions: Sequence[str],
    subject_data: Mapping[str, Mapping[str, str]],
    *,
    context: str,
    match_workbook: Callable[..., str],
) -> tuple[dict[tuple[str, str], RecordingConditionRoiCoverage], dict[str, dict[str, str]]]:
    cells = {}
    workbooks: dict[str, dict[str, str]] = {}
    if coverage is not None:
        for pid in subjects:
            for condition in conditions:
                cell = coverage.cell_for(pid, condition)
                if cell is None:
                    raise RuntimeError(f"{context} lacks final QC-21 coverage for {pid}/{condition}.")
                cells[(str(pid).casefold(), str(condition).casefold())] = cell
                if cell.source_evidence is not None and not cell.downstream_cell_excluded:
                    path = match_workbook(cell, subject_data.get(pid, {}).get(condition), context=context)
                    workbooks.setdefault(pid, {})[condition] = path
    return cells, workbooks


def require_matching_coverage_workbook(
    coverage_cell: RecordingConditionRoiCoverage,
    supplied_path: object,
    *,
    context: str,
) -> str:
    if not supplied_path:
        raise RuntimeError(
            f"{context} requires the released workbook path for "
            f"{coverage_cell.recording_id}/{coverage_cell.condition_label}."
        )
    expected = Path(str(coverage_cell.workbook_path)).expanduser().resolve(
        strict=False
    )
    supplied = Path(str(supplied_path)).expanduser().resolve(strict=False)
    if supplied != expected:
        raise RuntimeError(
            f"{context} received a workbook path different from final QC-21 "
            f"coverage for {coverage_cell.recording_id}/"
            f"{coverage_cell.condition_label}."
        )
    if not expected.is_file():
        raise RuntimeError(
            f"{context} released workbook is missing: {expected}"
        )
    return str(expected)


def unavailable_coverage_provenance(
    coverage_cell: RecordingConditionRoiCoverage,
    *,
    policy_id: str,
    sheet_name: str,
    rois: Mapping[str, Sequence[str]],
    selected_columns: Sequence[str],
) -> dict[str, dict[str, object]]:
    reasons = tuple(coverage_cell.decision_reason_codes) or (
        f"recording_condition_{coverage_cell.outcome_status}",
    )
    membership_by_name = {
        membership.roi_name.casefold(): membership
        for membership in coverage_cell.roi_memberships
    }
    result: dict[str, dict[str, object]] = {}
    for roi_name, channels in rois.items():
        expected = [str(channel).strip().upper() for channel in channels]
        membership = membership_by_name.get(str(roi_name).casefold())
        result[str(roi_name)] = {
            "source_file": coverage_cell.workbook_path or None,
            "sheet": sheet_name,
            "row_label": expected,
            "col_label": list(selected_columns),
            "raw_cell": None,
            "harmonic_policy": policy_id,
            "roi_coverage_status": "unavailable",
            "expected_electrodes": expected,
            "excluded_electrodes": list(
                membership.excluded_channels if membership is not None else ()
            ),
            "used_electrodes": [],
            "decision_reason_codes": list(reasons),
        }
    return result
