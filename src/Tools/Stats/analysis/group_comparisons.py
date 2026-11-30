"""Between-group Condition x ROI comparisons for complete-core FPVS data."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from Tools.Stats.analysis.diagnostics import build_group_cell_diagnostics
from Tools.Stats.analysis.inference_contracts import CorrectionMethod, FamilySpec
from Tools.Stats.analysis.multiple_comparisons import apply_family_correction
from Tools.Stats.analysis.welch import welch_statistics as _welch_statistics


GROUP_COMPARISON_SCHEMA_VERSION = 1
UNKNOWN_GROUP_VALUES = frozenset({"", "unknown", "unassigned", "none", "nan"})
ALLOWED_ANALYSIS_SCOPES = frozenset({"complete_core", "available_case"})


class GroupComparisonError(ValueError):
    """Raised when canonical group-cell comparisons cannot be defined."""


@dataclass(frozen=True)
class GroupComparisonResult:
    """Explicit cell contrasts, diagnostics, and export metadata."""

    contrasts: pd.DataFrame
    diagnostics: pd.DataFrame
    metadata: pd.DataFrame

    def to_frames(self) -> dict[str, pd.DataFrame]:
        """Return additive workbook-ready frames."""

        return {
            "Group Cell Contrasts": self.contrasts.copy(),
            "Group Cell Diagnostics": self.diagnostics.copy(),
            "Group Comparison Metadata": self.metadata.copy(),
        }


def _normalized_group(value: object) -> str:
    if value is None or bool(pd.isna(value)):
        return ""
    return str(value).strip()


def _validate_group_assignments(
    data: pd.DataFrame,
    *,
    subject_col: str,
    group_col: str,
) -> tuple[str, ...]:
    normalized = data.loc[:, [subject_col, group_col]].copy()
    normalized[group_col] = normalized[group_col].map(_normalized_group)
    missing = normalized[group_col].str.casefold().isin(UNKNOWN_GROUP_VALUES)
    if bool(missing.any()):
        participants = sorted(
            normalized.loc[missing, subject_col].astype(str).unique().tolist(),
            key=str.casefold,
        )
        raise GroupComparisonError(
            "Canonical group assignment is missing or unknown for: "
            + ", ".join(participants)
        )
    counts = normalized.groupby(subject_col, dropna=False)[group_col].nunique()
    inconsistent = counts[counts > 1]
    if not inconsistent.empty:
        raise GroupComparisonError(
            "Each participant must have one canonical group ID; inconsistent "
            "assignments were found for: "
            + ", ".join(map(str, inconsistent.index.tolist()))
        )
    return tuple(
        sorted(normalized[group_col].unique().tolist(), key=str.casefold)
    )


def _resolve_group_pair(
    groups: Sequence[str],
    group_pair: Sequence[object] | None,
) -> tuple[str, str]:
    if group_pair is None:
        if len(groups) != 2:
            raise GroupComparisonError(
                "Exactly two canonical groups are required unless an explicit "
                "two-group comparison pair is selected."
            )
        return str(groups[0]), str(groups[1])
    if len(group_pair) != 2:
        raise GroupComparisonError("group_pair must contain exactly two group IDs.")
    group_a, group_b = (str(value).strip() for value in group_pair)
    if not group_a or not group_b or group_a.casefold() == group_b.casefold():
        raise GroupComparisonError("group_pair must contain two distinct group IDs.")
    by_key = {str(group).casefold(): str(group) for group in groups}
    missing = [
        group
        for group in (group_a, group_b)
        if group.casefold() not in by_key
    ]
    if missing:
        raise GroupComparisonError(
            "Selected group IDs are not present: " + ", ".join(missing)
        )
    return by_key[group_a.casefold()], by_key[group_b.casefold()]


def _validate_analysis_scope(
    data: pd.DataFrame,
    *,
    analysis_scope: str,
    subject_col: str,
    condition_col: str,
    roi_col: str,
) -> str:
    scope = str(analysis_scope).strip().casefold()
    if scope not in ALLOWED_ANALYSIS_SCOPES:
        raise GroupComparisonError(
            "analysis_scope must be 'complete_core' or 'available_case'."
        )
    if scope == "available_case":
        return scope

    observed_pairs = set(
        data[[condition_col, roi_col]].itertuples(index=False, name=None)
    )
    incomplete: list[object] = []
    for participant, rows in data.groupby(subject_col, dropna=False, sort=False):
        participant_pairs = set(
            rows[[condition_col, roi_col]].itertuples(index=False, name=None)
        )
        if participant_pairs != observed_pairs:
            incomplete.append(participant)
    if incomplete:
        examples = ", ".join(map(str, incomplete[:10]))
        raise GroupComparisonError(
            "Complete-core group comparisons require every participant to "
            "contribute every retained Condition x ROI cell. Incomplete "
            f"participants: {examples}"
        )
    return scope


def run_group_cell_comparisons(
    data: pd.DataFrame,
    *,
    dv_col: str,
    subject_col: str,
    group_col: str,
    condition_col: str,
    roi_col: str,
    group_pair: Sequence[object] | None = None,
    family_spec: FamilySpec | None = None,
    correction: CorrectionMethod | str = CorrectionMethod.HOLM,
    alpha: float = 0.05,
    analysis_scope: str = "complete_core",
) -> GroupComparisonResult:
    """Run two-sided Welch comparisons across the retained cell family."""

    if not isinstance(data, pd.DataFrame):
        raise TypeError("data must be a pandas DataFrame.")
    required = (dv_col, subject_col, group_col, condition_col, roi_col)
    missing = [column for column in required if column not in data.columns]
    if missing:
        raise GroupComparisonError(f"Missing required columns: {missing}")
    if not 0.0 < float(alpha) < 1.0:
        raise GroupComparisonError("alpha must be strictly between 0 and 1.")
    scope = _validate_analysis_scope(
        data,
        analysis_scope=analysis_scope,
        subject_col=subject_col,
        condition_col=condition_col,
        roi_col=roi_col,
    )

    grain_counts = (
        data.groupby(
            [subject_col, condition_col, roi_col],
            dropna=False,
            sort=False,
        )
        .size()
        .reset_index(name="row_count")
    )
    duplicates = grain_counts[grain_counts["row_count"] > 1]
    if not duplicates.empty:
        examples = [
            (
                f"({row[subject_col]!r}, {row[condition_col]!r}, "
                f"{row[roi_col]!r})"
            )
            for _, row in duplicates.head(10).iterrows()
        ]
        raise GroupComparisonError(
            "Duplicate participant x Condition x ROI cells: "
            + ", ".join(examples)
        )

    groups = _validate_group_assignments(
        data,
        subject_col=subject_col,
        group_col=group_col,
    )
    group_a, group_b = _resolve_group_pair(groups, group_pair)
    pair_keys = {group_a.casefold(), group_b.casefold()}
    working = data[
        data[group_col].astype(str).str.strip().str.casefold().isin(pair_keys)
    ].copy()
    working["_numeric_dv"] = pd.to_numeric(working[dv_col], errors="coerce")

    rows: list[dict[str, object]] = []
    grouped = working.groupby(
        [condition_col, roi_col],
        dropna=False,
        sort=True,
    )
    for (condition, roi), cell in grouped:
        group_values: Mapping[str, np.ndarray] = {
            group: cell.loc[
                cell[group_col].astype(str).str.strip().str.casefold()
                == group.casefold(),
                "_numeric_dv",
            ]
            .loc[lambda series: np.isfinite(series.to_numpy(dtype=float))]
            .to_numpy(dtype=float)
            for group in (group_a, group_b)
        }
        row: dict[str, object] = {
            "condition": condition,
            "roi": roi,
            "group_a": group_a,
            "group_b": group_b,
            "contrast": f"{group_a} - {group_b}",
            "alternative": "two_sided",
            "test_method": "Welch independent-samples t-test",
            "effect_size_method": (
                "Hedges g; pooled within-group SD; positive means group_a > group_b"
            ),
        }
        row.update(
            _welch_statistics(
                group_values[group_a],
                group_values[group_b],
                alpha=float(alpha),
            )
        )
        rows.append(row)

    raw = pd.DataFrame(rows)
    if raw.empty:
        raise GroupComparisonError("No Condition x ROI cells were available.")
    family = family_spec or FamilySpec(
        family_id="group_core_cells",
        family_label=(
            (
                "Available-case"
                if scope == "available_case"
                else "Complete-core"
            )
            + f" Condition x ROI contrasts: {group_a} versus {group_b}"
        ),
        method=CorrectionMethod.coerce(correction),
        alpha=float(alpha),
    )
    contrasts = apply_family_correction(raw, family, p_col="p_raw")
    contrasts["analysis_scope"] = scope
    contrasts["missing_values_imputed"] = False
    diagnostics = build_group_cell_diagnostics(
        working.rename(columns={"_numeric_dv": "_diagnostic_value"}),
        value_col="_diagnostic_value",
        group_cols=(group_col, condition_col, roi_col),
        alpha=float(alpha),
    )
    metadata = pd.DataFrame(
        [
            {
                "group_comparison_schema_version": GROUP_COMPARISON_SCHEMA_VERSION,
                "analysis_scope": scope,
                "group_a": group_a,
                "group_b": group_b,
                "sign_convention": (
                    "mean_difference and Hedges g are group_a minus group_b"
                ),
                "test_method": "two-sided Welch independent-samples t-test",
                "effect_size_method": "small-sample-corrected Hedges g",
                "family_id": family.family_id,
                "family_label": family.family_label,
                "adjustment_method": family.method.value,
                "alpha": family.alpha,
                "n_cells": len(contrasts),
                "n_estimable_cells": int(
                    contrasts["inference_status"].eq("estimated").sum()
                ),
            }
        ]
    )
    return GroupComparisonResult(
        contrasts=contrasts,
        diagnostics=diagnostics,
        metadata=metadata,
    )


__all__ = [
    "ALLOWED_ANALYSIS_SCOPES",
    "GROUP_COMPARISON_SCHEMA_VERSION",
    "GroupComparisonError",
    "GroupComparisonResult",
    "run_group_cell_comparisons",
]
