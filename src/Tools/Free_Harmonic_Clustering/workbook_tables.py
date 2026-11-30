"""FHC workbook table styling, cell conversion and layout."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
from openpyxl.cell.cell import Cell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet


from .export_bundle import TOOL_TITLE
from .models import ClusterPermutationResult, PreparedContrast


_TITLE_FILL = PatternFill("solid", fgColor="17365D")
_SECTION_FILL = PatternFill("solid", fgColor="D9EAF7")
_HEADER_FILL = PatternFill("solid", fgColor="2F75B5")
_SIGNIFICANT_FILL = PatternFill("solid", fgColor="E2F0D9")
_NOTE_FILL = PatternFill("solid", fgColor="F2F2F2")
_WHITE_FONT = Font(name="Arial", color="FFFFFF", bold=True)
_TITLE_FONT = Font(name="Arial", color="FFFFFF", bold=True, size=16)
_BODY_FONT = Font(name="Arial", size=10)
_HEADER_FONT = Font(name="Arial", color="FFFFFF", bold=True, size=10)
_SECTION_FONT = Font(name="Arial", color="17365D", bold=True, size=11)
_THIN_GRAY = Side(style="thin", color="D9E2F3")
_BOTTOM_BORDER = Border(bottom=_THIN_GRAY)

_HEADER_LABELS = {
    "cluster_id": "Cluster ID",
    "sign": "Sign",
    "mass": "Cluster Mass",
    "p_value": "Raw Tail p",
    "conservative_p_value": "Conservative p",
    "adjusted_two_sided_p_value": "Doubled Two-Sided p",
    "p_ci_low": "Monte Carlo p CI Low",
    "p_ci_high": "Monte Carlo p CI High",
    "confidence_interval_straddles_alpha": "p CI Straddles Alpha",
    "significant_cluster_level": "Significant",
    "cluster_significant": "Cluster Significant",
    "pointwise_significance_claimed": "Pointwise Claim",
    "harmonic_hz": "Harmonic (Hz)",
    "harmonics_hz": "Harmonics (Hz)",
    "arm_a_z": "Arm A z",
    "arm_b_z": "Arm B z",
    "observed_t": "Observed t",
    "n_a": "Arm A n",
    "n_b": "Arm B n",
    "arm_a_normalized_cluster_node_mean": "Arm A Normalized Mean",
    "arm_b_normalized_cluster_node_mean": "Arm B Normalized Mean",
    "arm_a_minus_b_raw_difference": "Arm A - B Difference",
    "effect_denominator_sd": "Effect Denominator SD",
    "effect_size": "Effect Size",
    "effect_size_kind": "Effect Size Type",
    "selection_mode": "Selection Mode",
    "selection_ceiling_order": "Selection Ceiling Order",
    "z_threshold_used_for_selection": "z Threshold Selected Domain",
    "retained_fill_through": "Retained",
    "eligible_nonbase": "Eligible Non-Base",
    "exclusion_reason": "Exclusion Reason",
    "participant_id": "Participant ID",
    "participant_index": "Participant Index",
    "arm_label": "Arm Label",
    "permutation_index": "Permutation Index",
    "positive_max_mass": "Positive Maximum Mass",
    "negative_min_mass": "Negative Minimum Mass",
}


def header_label(field_name: str) -> str:
    return _HEADER_LABELS.get(
        field_name,
        field_name.replace("_", " ").title(),
    )


def _excel_scalar(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if value is None:
        return ""
    if isinstance(value, (tuple, list, set)):
        return ", ".join(str(item) for item in value)
    return value


def _set_excel_value(cell: Cell, value: object) -> None:
    """Write data without allowing untrusted text to become a formula."""

    scalar = _excel_scalar(value)
    if isinstance(scalar, str):
        cell.value = scalar
        cell.data_type = "s"
        if scalar.startswith(("=", "+", "-", "@")):
            cell.number_format = "@"
    else:
        cell.value = scalar


def _number_format(field_name: str) -> str | None:
    if field_name in {
        "cluster_id",
        "tie_count",
        "node_count",
        "n_a",
        "n_b",
        "sensor_count",
        "harmonic_count",
        "node_index",
        "sensor_index",
        "harmonic_index",
        "harmonic_order",
        "participant_index",
        "permutation_index",
        "selection_ceiling_order",
        "participant_count",
        "observed_cluster_count",
        "raw_significant_cluster_count",
        "degrees_of_freedom",
        "derived_seed",
        "visit_index",
    }:
        return "0"
    if field_name in {
        "p_value",
        "conservative_p_value",
        "adjusted_two_sided_p_value",
        "p_ci_low",
        "p_ci_high",
        "cluster_p_value",
        "global_two_sided_cluster_p_value",
        "holm_within_family_p_value",
        "holm_all_batch_p_value",
        "run_global_two_sided_p_value",
        "run_holm_within_family_p_value",
        "run_holm_all_batch_p_value",
    }:
        return "0.0000"
    if "hz" in field_name:
        return "0.0000"
    if field_name.endswith("seconds"):
        return "0.000"
    if field_name in {
        "mass",
        "cluster_mass",
        "observed_t",
        "effect_size",
        "effect_denominator_sd",
        "arm_a_z",
        "arm_b_z",
        "z_score",
        "z_threshold",
        "arm_a_normalized_cluster_node_mean",
        "arm_b_normalized_cluster_node_mean",
        "arm_a_minus_b_raw_difference",
        "positive_max_mass",
        "negative_min_mass",
    }:
        return "0.0000"
    return None


def _set_sheet_title(
    sheet: Worksheet,
    *,
    title: str,
    description: str,
    column_count: int,
) -> None:
    last_column = get_column_letter(max(1, column_count))
    sheet.merge_cells(f"A1:{last_column}1")
    sheet.merge_cells(f"A2:{last_column}2")
    _set_excel_value(sheet["A1"], title)
    _set_excel_value(sheet["A2"], description)
    sheet["A1"].fill = _TITLE_FILL
    sheet["A1"].font = _TITLE_FONT
    sheet["A1"].alignment = Alignment(vertical="center")
    sheet["A2"].fill = _NOTE_FILL
    sheet["A2"].font = Font(name="Arial", color="404040", italic=True, size=10)
    sheet["A2"].alignment = Alignment(wrap_text=True, vertical="center")
    sheet.row_dimensions[1].height = 26
    sheet.row_dimensions[2].height = 32
    sheet.sheet_view.showGridLines = False


def _set_reasonable_widths(
    sheet: Worksheet,
    *,
    fields: Sequence[str],
    rows: Sequence[Mapping[str, object]],
) -> None:
    for column_index, field_name in enumerate(fields, start=1):
        longest = len(header_label(field_name))
        for row in rows[:500]:
            value = str(_excel_scalar(row.get(field_name, "")))
            longest = max(longest, min(len(value), 80))
        if field_name in {
            "sensors",
            "harmonic_orders",
            "harmonics_hz",
            "exclusion_reason",
            "effect_direction",
            "effect_size_kind",
            "item",
            "value",
            "notes",
        }:
            maximum = 48
        else:
            maximum = 28
        sheet.column_dimensions[get_column_letter(column_index)].width = min(
            max(longest + 2, 11),
            maximum,
        )


def write_table_sheet(
    sheet: Worksheet,
    *,
    title: str,
    description: str,
    fields: Sequence[str],
    rows: Sequence[Mapping[str, object]],
    empty_message: str = "No rows were produced.",
    significant_field: str | None = None,
) -> None:
    _set_sheet_title(
        sheet,
        title=title,
        description=description,
        column_count=len(fields),
    )
    header_row = 4
    for column_index, field_name in enumerate(fields, start=1):
        cell = sheet.cell(row=header_row, column=column_index)
        _set_excel_value(cell, header_label(field_name))
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True,
        )
    sheet.row_dimensions[header_row].height = 32
    if rows:
        for row_index, row in enumerate(rows, start=header_row + 1):
            significant = significant_field is not None and bool(row.get(significant_field, False))
            for column_index, field_name in enumerate(fields, start=1):
                cell = sheet.cell(row=row_index, column=column_index)
                _set_excel_value(cell, row.get(field_name, ""))
                cell.font = _BODY_FONT
                cell.alignment = Alignment(
                    vertical="top",
                    wrap_text=field_name
                    in {
                        "sensors",
                        "harmonic_orders",
                        "harmonics_hz",
                        "exclusion_reason",
                        "effect_direction",
                        "effect_size_kind",
                        "item",
                        "value",
                        "notes",
                    },
                )
                cell.border = _BOTTOM_BORDER
                number_format = _number_format(field_name)
                if number_format is not None and not isinstance(cell.value, str):
                    cell.number_format = number_format
                if significant:
                    cell.fill = _SIGNIFICANT_FILL
        last_row = header_row + len(rows)
    else:
        last_row = header_row
        last_column = get_column_letter(max(1, len(fields)))
        sheet.merge_cells(
            start_row=header_row + 1,
            start_column=1,
            end_row=header_row + 1,
            end_column=len(fields),
        )
        _set_excel_value(sheet.cell(row=header_row + 1, column=1), empty_message)
        sheet.cell(row=header_row + 1, column=1).font = Font(
            name="Arial",
            italic=True,
            color="666666",
        )
        sheet.cell(row=header_row + 1, column=1).fill = _NOTE_FILL
        sheet.cell(row=header_row + 1, column=1).alignment = Alignment(wrap_text=True)
        sheet.column_dimensions[last_column].width = max(
            sheet.column_dimensions[last_column].width or 0,
            12,
        )
    sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(fields))}{last_row}"
    sheet.freeze_panes = f"A{header_row + 1}"
    _set_reasonable_widths(sheet, fields=fields, rows=rows)


def cluster_sort_key(row: Mapping[str, object]) -> tuple[bool, float, int]:
    p_value = float(row.get("p_value", 1.0))
    cluster_id = int(row.get("cluster_id", 0))
    return (not bool(row.get("significant_cluster_level", False)), p_value, cluster_id)


def write_run_summary_sheet(
    sheet: Worksheet,
    *,
    run_id: str,
    created_at_utc: str,
    prepared: PreparedContrast,
    result: ClusterPermutationResult,
    cluster_rows: Sequence[Mapping[str, object]],
) -> None:
    _set_sheet_title(
        sheet,
        title=TOOL_TITLE,
        description=(
            "Human-readable run summary. Raw tail p-values are the primary Hermann-compatible cluster-level results."
        ),
        column_count=9,
    )
    sheet.freeze_panes = "A4"
    sheet.merge_cells("A4:I4")
    _set_excel_value(sheet["A4"], "Run Overview")
    sheet["A4"].fill = _SECTION_FILL
    sheet["A4"].font = _SECTION_FONT
    sheet["A4"].alignment = Alignment(vertical="center")
    contrast = f"{prepared.arm_a_label} - {prepared.arm_b_label}"
    overview = (
        ("Run ID", run_id),
        ("Created (UTC)", created_at_utc),
        ("Design", prepared.request.design.value),
        ("Contrast", contrast),
        ("Condition A", prepared.request.condition_a),
        ("Condition B", prepared.request.condition_b or ""),
        ("Arm A n", len(prepared.participant_ids_a)),
        ("Arm B n", len(prepared.participant_ids_b)),
        ("Selection Mode", prepared.selection.selection_mode.value),
        (
            "Retained Harmonics",
            ", ".join(
                f"H{int(order)} ({float(frequency):g} Hz)"
                for order, frequency in zip(
                    prepared.harmonic_orders,
                    prepared.harmonics_hz,
                    strict=True,
                )
            ),
        ),
        ("Permutations", result.permutations_evaluated),
        ("Significant Clusters", sum(cluster.significant for cluster in result.clusters)),
        ("Spatial Adjacency", result.sensor_adjacency_version),
    )
    for index, (label, value) in enumerate(overview, start=5):
        _set_excel_value(sheet.cell(index, 1), label)
        _set_excel_value(sheet.cell(index, 2), value)
        sheet.cell(index, 1).font = Font(name="Arial", bold=True, color="404040")
        sheet.cell(index, 2).font = _BODY_FONT
        sheet.cell(index, 1).border = _BOTTOM_BORDER
        sheet.cell(index, 2).border = _BOTTOM_BORDER
    sheet.column_dimensions["A"].width = 24
    sheet.column_dimensions["B"].width = 60

    significant = sorted(
        (row for row in cluster_rows if bool(row.get("significant_cluster_level", False))),
        key=cluster_sort_key,
    )
    section_row = 5 + len(overview) + 1
    sheet.merge_cells(
        start_row=section_row,
        start_column=1,
        end_row=section_row,
        end_column=9,
    )
    _set_excel_value(sheet.cell(section_row, 1), "Significant Results")
    sheet.cell(section_row, 1).fill = _SECTION_FILL
    sheet.cell(section_row, 1).font = _SECTION_FONT
    summary_fields = (
        "cluster_id",
        "sign",
        "sensors",
        "harmonics_hz",
        "mass",
        "p_value",
        "adjusted_two_sided_p_value",
        "effect_size",
        "effect_size_kind",
    )
    header_row = section_row + 1
    for column_index, field_name in enumerate(summary_fields, start=1):
        cell = sheet.cell(header_row, column_index)
        _set_excel_value(cell, header_label(field_name))
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, horizontal="center")
    if significant:
        for row_index, row in enumerate(significant, start=header_row + 1):
            for column_index, field_name in enumerate(summary_fields, start=1):
                cell = sheet.cell(row_index, column_index)
                _set_excel_value(cell, row.get(field_name, ""))
                cell.font = _BODY_FONT
                cell.fill = _SIGNIFICANT_FILL
                cell.border = _BOTTOM_BORDER
                number_format = _number_format(field_name)
                if number_format and not isinstance(cell.value, str):
                    cell.number_format = number_format
    else:
        sheet.merge_cells(
            start_row=header_row + 1,
            start_column=1,
            end_row=header_row + 1,
            end_column=9,
        )
        _set_excel_value(
            sheet.cell(header_row + 1, 1),
            "No clusters met the Hermann-compatible per-direction threshold.",
        )
        sheet.cell(header_row + 1, 1).fill = _NOTE_FILL
        sheet.cell(header_row + 1, 1).font = Font(
            name="Arial",
            italic=True,
            color="666666",
        )
    for column_index, width in enumerate(
        (12, 12, 36, 20, 15, 14, 20, 14, 24),
        start=1,
    ):
        sheet.column_dimensions[get_column_letter(column_index)].width = width
