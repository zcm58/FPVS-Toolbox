"""Saved group-significant harmonic selections and their project metadata format."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from Main_App.processing.harmonic_settings import (
    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN,
    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ROI_UNION,
    GROUP_SIGNIFICANT_POLICY_ID,
    GROUP_SIGNIFICANT_POLICY_LABEL,
    GROUP_SIGNIFICANT_SUMMATION_SIGNIFICANT_ONLY,
    GROUP_SIGNIFICANT_SUMMATION_THROUGH_HIGHEST,
    GROUP_SIGNIFICANT_SUMMATION_TWO_CONSECUTIVE_FAILURES,
    HARMONIC_PROFILE_LEGACY_ID,
    LOCKED_ODDBALL_FREQUENCY_HZ,
)
from Tools.Stats.analysis.harmonic_selection_domain import (
    GROUP_SIGNIFICANT_BASE_TOLERANCE_HZ,
    GROUP_SIGNIFICANT_MATCHING_TOLERANCE_HZ,
    GROUP_SIGNIFICANT_MAX_INTERVENING_NONBASE_HARMONICS,
    GROUP_SIGNIFICANT_NOISE_WINDOW_BINS,
    GROUP_SIGNIFICANT_SUMMATION_GAP_GUARD_RULE,
    GroupSignificantHarmonicRow,
    HarmonicPoolingCell,
    REPEATED_SESSION_POOLING_METHOD_VERSION,
    SummationGapGuardDecision,
    canonical_harmonic_frequency,
    canonical_harmonic_frequency_for_index,
    canonical_harmonic_frequency_list,
    canonical_optional_frequency,
    summation_gap_guard_decision,
)

FULL_FFT_AMPLITUDE_SHEET_NAME = "FullFFT Amplitude (uV)"


@dataclass(frozen=True)
class GroupSignificantHarmonicSelection:
    harmonic_domain_hz: list[float]
    selected_harmonics_hz: list[float]
    selected_columns: list[str]
    selected_bin_indices: list[int]
    detected_significant_harmonics_hz: list[float]
    detected_significant_columns: list[str]
    detected_significant_bin_indices: list[int]
    z_by_harmonic: dict[float, float]
    excluded_base_harmonics_hz: list[float]
    oddball_frequency_hz: float
    base_frequency_hz: float
    z_threshold: float
    electrode_scope: str
    summation_method: str
    selection_scope: str
    selection_conditions: list[str]
    selection_subjects: list[str]
    selection_spectra_count: int
    selection_electrode_count: int
    frequency_resolution_hz: float | None
    base_overlap_tolerance_hz: float
    matching_tolerance_hz: float
    noise_window_bins: int
    rows: list[GroupSignificantHarmonicRow]
    method_profile_id: str = HARMONIC_PROFILE_LEGACY_ID
    method_profile_version: str = "1.0"
    method_profile_label: str = "Legacy FPVS Toolbox"
    method_citation: str = "FPVS Toolbox legacy behavior retained for reproducibility"
    same_sample_adaptive: bool = True
    pooling_method: str = "equal_available_workbook_amplitude_mean"
    pooling_cells: tuple[HarmonicPoolingCell, ...] = ()
    declared_group_ids: tuple[str, ...] = ()
    condition_z_by_harmonic: dict[str, dict[float, float | None]] = field(
        default_factory=dict
    )
    selection_electrode_mask: tuple[str, ...] = ()
    stopping_rule: str = "highest_detected_with_one_pass_gap_guard"
    stopping_reason: str = "highest_detected_harmonic"
    stopping_harmonics_hz: tuple[float, ...] = ()
    cutoff_harmonic_hz: float | None = None
    source_workbook_fingerprints: tuple[dict[str, object], ...] = ()
    selection_fingerprint: str | None = None
    selection_cache_source: str = "computed_this_run"
    selection_cache_saved_at: str | None = None
    selection_cache_key: str | None = None
    declared_session_ids: tuple[str, ...] = ()
    analysis_condition_ids: tuple[str, ...] = ()
    recording_assignments: tuple[dict[str, object], ...] = ()
    eligible_harmonic_orders: tuple[int, ...] = ()
    spectral_eligibility_method_version: str | None = None
    spectral_eligibility_fingerprint: str | None = None

    def to_metadata(self) -> dict[str, object]:
        harmonic_domain = canonical_harmonic_frequency_list(self.harmonic_domain_hz)
        detected_harmonics = canonical_harmonic_frequency_list(
            self.detected_significant_harmonics_hz
        )
        selected_harmonics = canonical_harmonic_frequency_list(self.selected_harmonics_hz)
        excluded_base = canonical_harmonic_frequency_list(self.excluded_base_harmonics_hz)
        highest_meta = highest_selected_harmonic_metadata(
            detected_harmonics,
            oddball_hz=self.oddball_frequency_hz,
            prefix="highest_significant_harmonic",
        )
        highest_included_meta = highest_selected_harmonic_metadata(
            selected_harmonics,
            oddball_hz=self.oddball_frequency_hz,
            prefix="highest_included_harmonic",
        )
        gap_guard = summation_gap_guard_decision(
            rows=self.rows,
            detected_freqs=detected_harmonics,
            summation_method=self.summation_method,
        )
        repeated_session = bool(self.declared_session_ids)
        metadata: dict[str, object] = {
            "harmonic_policy": GROUP_SIGNIFICANT_POLICY_ID,
            "harmonic_policy_label": GROUP_SIGNIFICANT_POLICY_LABEL,
            "harmonic_selection_profile": self.method_profile_id,
            "harmonic_selection_profile_version": self.method_profile_version,
            "harmonic_selection_profile_label": self.method_profile_label,
            "harmonic_selection_profile_citation": self.method_citation,
            "same_sample_adaptive": self.same_sample_adaptive,
            "selection_provenance": (
                "same_sample_adaptive" if self.same_sample_adaptive else "independent_fixed"
            ),
            "dependent_variable": "summed_bca",
            "selection_source_sheet": FULL_FFT_AMPLITUDE_SHEET_NAME,
            "selection_amplitude_summary": (
                "grand_average_raw_amplitude_spectrum"
                if self.method_profile_id == HARMONIC_PROFILE_LEGACY_ID
                else (
                    "participant_cell_means_then_equal_group_session_condition_spectra"
                    if repeated_session
                    else "participant_cell_means_then_equal_group_condition_spectra"
                )
            ),
            "selection_scope": self.selection_scope,
            "selection_conditions": list(self.selection_conditions),
            "selection_subjects": list(self.selection_subjects),
            "selection_spectra_count": int(self.selection_spectra_count),
            "selection_electrode_count": int(self.selection_electrode_count),
            "selection_electrode_mask": list(self.selection_electrode_mask),
            "electrode_scope": self.electrode_scope,
            "summation_method": self.summation_method,
            "pooling_method": self.pooling_method,
            "pooling_cells": [cell.to_metadata() for cell in self.pooling_cells],
            "pooling_cell_sample_sizes": {
                (
                    f"{cell.group_id}::{cell.session_id}::{cell.condition}"
                    if cell.session_id is not None
                    else f"{cell.group_id}::{cell.condition}"
                ): cell.participant_count
                for cell in self.pooling_cells
            },
            "declared_group_ids": list(self.declared_group_ids),
            "condition_z_by_harmonic": {
                str(condition): {
                    str(canonical_harmonic_frequency(freq)): value
                    for freq, value in values.items()
                }
                for condition, values in self.condition_z_by_harmonic.items()
            },
            "stopping_rule": self.stopping_rule,
            "stopping_reason": self.stopping_reason,
            "stopping_harmonics_hz": list(self.stopping_harmonics_hz),
            "cutoff_harmonic_hz": self.cutoff_harmonic_hz,
            "summation_gap_guard_rule": (
                GROUP_SIGNIFICANT_SUMMATION_GAP_GUARD_RULE
                if self.method_profile_id == HARMONIC_PROFILE_LEGACY_ID
                else None
            ),
            "summation_gap_guard_enabled": gap_guard.enabled,
            "summation_gap_guard_max_intervening_nonbase_harmonics": (
                GROUP_SIGNIFICANT_MAX_INTERVENING_NONBASE_HARMONICS
                if self.method_profile_id == HARMONIC_PROFILE_LEGACY_ID
                else None
            ),
            "summation_gap_guard_applied": gap_guard.applied,
            "summation_gap_guard_intervening_nonbase_harmonic_count": (
                gap_guard.intervening_nonbase_harmonic_count
            ),
            "summation_gap_guard_lower_significant_harmonic_hz": (
                gap_guard.lower_significant_harmonic_hz
            ),
            "summation_gap_guard_dropped_highest_significant_harmonic_hz": (
                gap_guard.highest_significant_harmonic_hz
                if gap_guard.applied
                else None
            ),
            "z_threshold": float(self.z_threshold),
            "z_score_source": (
                "computed_from_grand_averaged_amplitude_spectrum"
                if self.method_profile_id == HARMONIC_PROFILE_LEGACY_ID
                else (
                    "session_condition_local_z_then_equal_weight_cell_z_mean"
                    if repeated_session
                    else "condition_local_z_then_equal_weight_condition_z_mean"
                )
            ),
            "noise_window_bins": int(self.noise_window_bins),
            "base_frequency_hz": float(self.base_frequency_hz),
            "oddball_frequency_hz": float(self.oddball_frequency_hz),
            "base_overlap_exclusion_enabled": True,
            "base_overlap_tolerance_hz": float(self.base_overlap_tolerance_hz),
            "matching_tolerance_hz": float(self.matching_tolerance_hz),
            "frequency_resolution_hz": self.frequency_resolution_hz,
            "eligible_harmonic_orders": list(self.eligible_harmonic_orders),
            "spectral_eligibility_method_version": (
                self.spectral_eligibility_method_version
            ),
            "spectral_eligibility_fingerprint": (
                self.spectral_eligibility_fingerprint
            ),
            "harmonic_domain_hz": harmonic_domain,
            "evaluated_harmonics_hz": harmonic_domain,
            "detected_significant_harmonics_hz": detected_harmonics,
            "detected_significant_columns": list(self.detected_significant_columns),
            "detected_significant_bin_indices": list(
                self.detected_significant_bin_indices
            ),
            "included_harmonics_hz": selected_harmonics,
            "common_harmonics_hz": selected_harmonics,
            "selected_harmonics_hz": selected_harmonics,
            **highest_meta,
            **highest_included_meta,
            "selected_columns": list(self.selected_columns),
            "selected_bin_indices": list(self.selected_bin_indices),
            "selection_z_by_harmonic": {
                canonical_harmonic_frequency(freq): value
                for freq, value in self.z_by_harmonic.items()
            },
            "excluded_base_harmonics_hz": excluded_base,
            "base_overlap_excluded_harmonics_hz": excluded_base,
            "applied_uniformly_across_participants": True,
            "applied_uniformly_across_conditions": True,
            "applied_uniformly_across_rois": True,
            "snr_used_for_statistics": False,
            "bca_negative_values_retained": True,
            "bca_near_zero_values_retained": True,
            "selection_rows": [
                {
                    "harmonic_index": row.harmonic_index,
                    "target_frequency_hz": canonical_harmonic_frequency(
                        row.target_frequency_hz
                    ),
                    "matched_frequency_hz": canonical_optional_frequency(
                        row.matched_frequency_hz
                    ),
                    "matched_column": row.matched_column,
                    "matched_bin_index": row.matched_bin_index,
                    "z_score": row.z_score,
                    "selected": row.selected,
                    "excluded_base_rate": row.excluded_base_rate,
                    "exclusion_reason": row.exclusion_reason,
                    "warning": row.warning,
                    "evaluated": row.evaluated,
                    "target_amplitude_uv": row.target_amplitude_uv,
                    "noise_mean_uv": row.noise_mean_uv,
                    "noise_std_uv": row.noise_std_uv,
                    "noise_bin_indices": list(row.noise_bin_indices),
                    "noise_frequencies_hz": list(row.noise_frequencies_hz),
                    "noise_amplitudes_uv": list(row.noise_amplitudes_uv),
                    "noise_used_bin_indices": list(row.noise_used_bin_indices),
                    "noise_used_frequencies_hz": list(row.noise_used_frequencies_hz),
                    "noise_used_amplitudes_uv": list(row.noise_used_amplitudes_uv),
                    "included_in_summation": bool(row.included_in_summation),
                    "condition_z_scores": {
                        condition: value for condition, value in row.condition_z_scores
                    },
                }
                for row in self.rows
            ],
            "selection_cache_source": self.selection_cache_source,
            "selection_cache_saved_at": self.selection_cache_saved_at,
            "selection_cache_key": self.selection_cache_key,
            "source_workbook_fingerprints": list(self.source_workbook_fingerprints),
            "methods_summary": _methods_summary(self, gap_guard),
        }
        if repeated_session:
            metadata.update(
                {
                    "selection_identity_level": "recording",
                    "declared_session_ids": list(self.declared_session_ids),
                    "analysis_session_condition_ids": list(
                        self.analysis_condition_ids
                    ),
                    "recording_assignments": [
                        dict(row) for row in self.recording_assignments
                    ],
                    "selection_recordings": [
                        str(row.get("recording_id") or "")
                        for row in self.recording_assignments
                    ],
                    "repeated_session_pooling_version": (
                        REPEATED_SESSION_POOLING_METHOD_VERSION
                    ),
                    "applied_uniformly_across_sessions": True,
                }
            )
        from Main_App.processing.canonical_harmonics import (
            compute_selection_fingerprint,
        )

        metadata["selection_fingerprint"] = (
            self.selection_fingerprint or compute_selection_fingerprint(metadata)
        )
        return metadata


def group_significant_selection_from_metadata(
    metadata: dict[str, object],
) -> GroupSignificantHarmonicSelection:
    """Rehydrate a saved group-significant selection from manifest metadata."""

    if not isinstance(metadata, dict):
        raise TypeError("selection metadata must be a dictionary")
    selected_harmonics = canonical_harmonic_frequency_list(
        _metadata_float_list(
            metadata.get("selected_harmonics_hz")
            if metadata.get("selected_harmonics_hz") not in (None, "")
            else metadata.get("included_harmonics_hz")
        )
    )
    if not selected_harmonics:
        raise ValueError("saved selection contains no selected harmonics")
    detected_harmonics = (
        canonical_harmonic_frequency_list(
            _metadata_float_list(metadata.get("detected_significant_harmonics_hz"))
        )
        or list(selected_harmonics)
    )
    oddball = _metadata_float(
        metadata.get("oddball_frequency_hz"),
        default=LOCKED_ODDBALL_FREQUENCY_HZ,
    )
    rows = [
        _group_significant_row_from_metadata(row_data)
        for row_data in (metadata.get("selection_rows") or [])
        if isinstance(row_data, dict)
    ]
    selected_columns = [
        str(column)
        for column in _metadata_sequence(metadata.get("selected_columns"))
        if str(column).strip()
    ]
    if not selected_columns:
        selected_columns = [f"{freq:.4f}_Hz" for freq in selected_harmonics]
    detected_columns = [
        str(column)
        for column in _metadata_sequence(metadata.get("detected_significant_columns"))
        if str(column).strip()
    ] or [f"{freq:.4f}_Hz" for freq in detected_harmonics]
    return GroupSignificantHarmonicSelection(
        harmonic_domain_hz=canonical_harmonic_frequency_list(
            _metadata_float_list(metadata.get("harmonic_domain_hz"))
        ),
        selected_harmonics_hz=selected_harmonics,
        selected_columns=selected_columns,
        selected_bin_indices=_metadata_int_list(metadata.get("selected_bin_indices")),
        detected_significant_harmonics_hz=detected_harmonics,
        detected_significant_columns=detected_columns,
        detected_significant_bin_indices=_metadata_int_list(
            metadata.get("detected_significant_bin_indices")
        ) or _metadata_int_list(metadata.get("selected_bin_indices")),
        z_by_harmonic={
            canonical_harmonic_frequency(freq): value
            for freq, value in metadata_float_map(
                metadata.get("selection_z_by_harmonic")
            ).items()
        },
        excluded_base_harmonics_hz=canonical_harmonic_frequency_list(
            _metadata_float_list(metadata.get("excluded_base_harmonics_hz"))
        ),
        oddball_frequency_hz=oddball,
        base_frequency_hz=_metadata_float(metadata.get("base_frequency_hz"), default=np.nan),
        z_threshold=_metadata_float(metadata.get("z_threshold"), default=np.nan),
        electrode_scope=str(metadata.get("electrode_scope") or ""),
        summation_method=str(
            metadata.get("summation_method")
            or GROUP_SIGNIFICANT_SUMMATION_SIGNIFICANT_ONLY
        ),
        selection_scope=str(metadata.get("selection_scope") or ""),
        selection_conditions=[
            str(value) for value in _metadata_sequence(metadata.get("selection_conditions"))
        ],
        selection_subjects=[
            str(value) for value in _metadata_sequence(metadata.get("selection_subjects"))
        ],
        selection_spectra_count=_metadata_int(metadata.get("selection_spectra_count"), default=0),
        selection_electrode_count=_metadata_int(
            metadata.get("selection_electrode_count"),
            default=0,
        ),
        frequency_resolution_hz=metadata_optional_float(
            metadata.get("frequency_resolution_hz")
        ),
        base_overlap_tolerance_hz=_metadata_float(
            metadata.get("base_overlap_tolerance_hz"),
            default=GROUP_SIGNIFICANT_BASE_TOLERANCE_HZ,
        ),
        matching_tolerance_hz=_metadata_float(
            metadata.get("matching_tolerance_hz"),
            default=GROUP_SIGNIFICANT_MATCHING_TOLERANCE_HZ,
        ),
        noise_window_bins=_metadata_int(
            metadata.get("noise_window_bins"),
            default=GROUP_SIGNIFICANT_NOISE_WINDOW_BINS,
        ),
        rows=rows,
        method_profile_id=str(
            metadata.get("harmonic_selection_profile") or HARMONIC_PROFILE_LEGACY_ID
        ),
        method_profile_version=str(
            metadata.get("harmonic_selection_profile_version") or "1.0"
        ),
        method_profile_label=str(
            metadata.get("harmonic_selection_profile_label") or "Legacy FPVS Toolbox"
        ),
        method_citation=str(
            metadata.get("harmonic_selection_profile_citation")
            or "FPVS Toolbox legacy behavior retained for reproducibility"
        ),
        same_sample_adaptive=bool(metadata.get("same_sample_adaptive", True)),
        pooling_method=str(
            metadata.get("pooling_method") or "equal_available_workbook_amplitude_mean"
        ),
        pooling_cells=_pooling_cells_from_metadata(metadata.get("pooling_cells")),
        declared_group_ids=tuple(
            _metadata_string_list(metadata.get("declared_group_ids"))
        ),
        condition_z_by_harmonic=_metadata_nested_float_map(
            metadata.get("condition_z_by_harmonic")
        ),
        selection_electrode_mask=tuple(
            _metadata_string_list(metadata.get("selection_electrode_mask"))
        ),
        stopping_rule=str(metadata.get("stopping_rule") or ""),
        stopping_reason=str(metadata.get("stopping_reason") or ""),
        stopping_harmonics_hz=tuple(
            _metadata_float_list(metadata.get("stopping_harmonics_hz"))
        ),
        cutoff_harmonic_hz=metadata_optional_float(
            metadata.get("cutoff_harmonic_hz")
        ),
        source_workbook_fingerprints=tuple(
            dict(item)
            for item in _metadata_sequence(metadata.get("source_workbook_fingerprints"))
            if isinstance(item, dict)
        ),
        selection_fingerprint=(
            str(metadata.get("selection_fingerprint"))
            if metadata.get("selection_fingerprint") not in (None, "")
            else None
        ),
        selection_cache_source=str(metadata.get("selection_cache_source") or "saved_project_metadata"),
        selection_cache_saved_at=(
            str(metadata.get("selection_cache_saved_at"))
            if metadata.get("selection_cache_saved_at") not in (None, "")
            else None
        ),
        selection_cache_key=(
            str(metadata.get("selection_cache_key"))
            if metadata.get("selection_cache_key") not in (None, "")
            else None
        ),
        declared_session_ids=tuple(
            _metadata_string_list(metadata.get("declared_session_ids"))
        ),
        analysis_condition_ids=tuple(
            _metadata_string_list(metadata.get("analysis_session_condition_ids"))
        ),
        recording_assignments=tuple(
            dict(item)
            for item in _metadata_sequence(metadata.get("recording_assignments"))
            if isinstance(item, dict)
        ),
        eligible_harmonic_orders=tuple(
            _metadata_int_list(metadata.get("eligible_harmonic_orders"))
        ),
        spectral_eligibility_method_version=(
            str(metadata.get("spectral_eligibility_method_version"))
            if metadata.get("spectral_eligibility_method_version") not in (None, "")
            else None
        ),
        spectral_eligibility_fingerprint=(
            str(metadata.get("spectral_eligibility_fingerprint"))
            if metadata.get("spectral_eligibility_fingerprint") not in (None, "")
            else None
        ),
    )


def _group_significant_row_from_metadata(row_data: dict[str, object]) -> GroupSignificantHarmonicRow:
    return GroupSignificantHarmonicRow(
        harmonic_index=_metadata_int(row_data.get("harmonic_index"), default=0),
        target_frequency_hz=canonical_harmonic_frequency(
            _metadata_float(row_data.get("target_frequency_hz"), default=np.nan)
        ),
        matched_frequency_hz=canonical_optional_frequency(
            metadata_optional_float(row_data.get("matched_frequency_hz"))
        ),
        matched_column=(
            str(row_data.get("matched_column"))
            if row_data.get("matched_column") not in (None, "")
            else None
        ),
        matched_bin_index=metadata_optional_int(row_data.get("matched_bin_index")),
        z_score=metadata_optional_float(row_data.get("z_score")),
        selected=bool(row_data.get("selected")),
        excluded_base_rate=bool(row_data.get("excluded_base_rate")),
        exclusion_reason=str(row_data.get("exclusion_reason") or ""),
        warning=str(row_data.get("warning") or ""),
        evaluated=bool(row_data.get("evaluated", True)),
        target_amplitude_uv=metadata_optional_float(row_data.get("target_amplitude_uv")),
        noise_mean_uv=metadata_optional_float(row_data.get("noise_mean_uv")),
        noise_std_uv=metadata_optional_float(row_data.get("noise_std_uv")),
        noise_bin_indices=tuple(_metadata_int_list(row_data.get("noise_bin_indices"))),
        noise_frequencies_hz=tuple(_metadata_float_list(row_data.get("noise_frequencies_hz"))),
        noise_amplitudes_uv=tuple(_metadata_float_list(row_data.get("noise_amplitudes_uv"))),
        noise_used_bin_indices=tuple(
            _metadata_int_list(row_data.get("noise_used_bin_indices"))
        ),
        noise_used_frequencies_hz=tuple(
            _metadata_float_list(row_data.get("noise_used_frequencies_hz"))
        ),
        noise_used_amplitudes_uv=tuple(
            _metadata_float_list(row_data.get("noise_used_amplitudes_uv"))
        ),
        included_in_summation=bool(
            row_data.get("included_in_summation", row_data.get("selected", False))
        ),
        condition_z_scores=tuple(
            (str(condition), metadata_optional_float(value))
            for condition, value in (
                row_data.get("condition_z_scores", {}).items()
                if isinstance(row_data.get("condition_z_scores"), dict)
                else ()
            )
        ),
    )


def _metadata_sequence(value: object) -> list[object]:
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return []


def _metadata_float(value: object, *, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(default)
    return float(number) if np.isfinite(number) else float(default)


def metadata_optional_float(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return float(number) if np.isfinite(number) else None


def _metadata_int(value: object, *, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return int(default)
    return int(number)


def metadata_optional_int(value: object) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _metadata_float_list(value: object) -> list[float]:
    out: list[float] = []
    for item in _metadata_sequence(value):
        number = metadata_optional_float(item)
        if number is not None:
            out.append(float(number))
    return out


def _metadata_int_list(value: object) -> list[int]:
    out: list[int] = []
    for item in _metadata_sequence(value):
        number = metadata_optional_int(item)
        if number is not None:
            out.append(int(number))
    return out


def metadata_float_map(value: object) -> dict[float, float]:
    if not isinstance(value, dict):
        return {}
    out: dict[float, float] = {}
    for raw_key, raw_value in value.items():
        key = metadata_optional_float(raw_key)
        map_value = metadata_optional_float(raw_value)
        if key is not None:
            if raw_value is None:
                # Canonical JSON uses null for an undefined Z diagnostic;
                # retain its harmonic key through cache rehydration.
                out[float(key)] = np.nan
            elif map_value is not None:
                out[float(key)] = float(map_value)
    return out


def _metadata_string_list(value: object) -> list[str]:
    return [
        str(item)
        for item in _metadata_sequence(value)
        if str(item).strip()
    ]


def _metadata_nested_float_map(
    value: object,
) -> dict[str, dict[float, float | None]]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, dict[float, float | None]] = {}
    for condition, raw_values in value.items():
        if not isinstance(raw_values, dict):
            continue
        condition_values: dict[float, float | None] = {}
        for raw_freq, raw_z in raw_values.items():
            freq = metadata_optional_float(raw_freq)
            if freq is None:
                continue
            condition_values[canonical_harmonic_frequency(freq)] = (
                metadata_optional_float(raw_z)
            )
        out[str(condition)] = condition_values
    return out


def _pooling_cells_from_metadata(value: object) -> tuple[HarmonicPoolingCell, ...]:
    cells: list[HarmonicPoolingCell] = []
    for raw_cell in _metadata_sequence(value):
        if not isinstance(raw_cell, dict):
            continue
        cells.append(
            HarmonicPoolingCell(
                group_id=str(raw_cell.get("group_id") or ""),
                condition=str(raw_cell.get("condition") or ""),
                participant_ids=tuple(
                    _metadata_string_list(raw_cell.get("participant_ids"))
                ),
                participant_count=_metadata_int(
                    raw_cell.get("participant_count"), default=0
                ),
                participant_weight_within_cell=_metadata_float(
                    raw_cell.get("participant_weight_within_cell"), default=0.0
                ),
                group_weight_within_condition=_metadata_float(
                    raw_cell.get("group_weight_within_condition"), default=0.0
                ),
                condition_weight=_metadata_float(
                    raw_cell.get("condition_weight"), default=0.0
                ),
                effective_participant_weight=_metadata_float(
                    raw_cell.get("effective_participant_weight"), default=0.0
                ),
                session_id=(
                    str(raw_cell.get("session_id"))
                    if raw_cell.get("session_id") not in (None, "")
                    else None
                ),
                recording_ids=tuple(
                    _metadata_string_list(raw_cell.get("recording_ids"))
                ),
                session_weight=metadata_optional_float(
                    raw_cell.get("session_weight")
                ),
                task_condition_weight=metadata_optional_float(
                    raw_cell.get("task_condition_weight")
                ),
                cell_weight=metadata_optional_float(raw_cell.get("cell_weight")),
            )
        )
    return tuple(cells)


def _finite_harmonic_values(values: Sequence[object]) -> list[float]:
    finite_values: list[float] = []
    if values is None:
        return finite_values
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if np.isfinite(number):
            finite_values.append(number)
    return finite_values


def _harmonic_index_for_frequency(frequency_hz: float, oddball_hz: float) -> int | None:
    try:
        frequency = float(frequency_hz)
        oddball = float(oddball_hz)
    except (TypeError, ValueError):
        return None
    if not (np.isfinite(frequency) and np.isfinite(oddball)) or frequency <= 0 or oddball <= 0:
        return None
    harmonic_index = int(round(frequency / oddball))
    if harmonic_index <= 0:
        return None
    canonical_freq = canonical_harmonic_frequency_for_index(harmonic_index, oddball)
    if abs(canonical_freq - frequency) > GROUP_SIGNIFICANT_MATCHING_TOLERANCE_HZ:
        return None
    return harmonic_index


def highest_selected_harmonic_metadata(
    values: Sequence[object],
    *,
    oddball_hz: float,
    prefix: str,
) -> dict[str, object]:
    finite_values = _finite_harmonic_values(values)
    if not finite_values:
        return {
            f"{prefix}_hz": np.nan,
            f"{prefix}_index": None,
        }
    highest_hz = float(max(finite_values))
    return {
        f"{prefix}_hz": highest_hz,
        f"{prefix}_index": _harmonic_index_for_frequency(highest_hz, oddball_hz),
    }


def _methods_summary(
    selection: GroupSignificantHarmonicSelection, gap_guard: SummationGapGuardDecision,
) -> str:
    detected = ", ".join(f"{freq:g}" for freq in selection.detected_significant_harmonics_hz)
    included = ", ".join(f"{freq:g}" for freq in selection.selected_harmonics_hz)
    excluded = ", ".join(f"{freq:g}" for freq in selection.excluded_base_harmonics_hz)
    if selection.electrode_scope == GROUP_SIGNIFICANT_ELECTRODE_SCOPE_ROI_UNION:
        scope = "the union of predefined ROI electrodes"
    elif selection.electrode_scope == GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN:
        scope = "the frozen a-priori harmonic-selection electrode mask"
    else:
        scope = "all retained scalp electrodes"
    if selection.summation_method == GROUP_SIGNIFICANT_SUMMATION_THROUGH_HIGHEST:
        if gap_guard.applied:
            summation_text = (
                "The isolated highest significant harmonic "
                f"({gap_guard.highest_significant_harmonic_hz:g} Hz) and all "
                "intervening harmonics above the next-highest significant harmonic "
                f"({gap_guard.lower_significant_harmonic_hz:g} Hz) were excluded "
                f"because the gap contained {gap_guard.intervening_nonbase_harmonic_count} "
                "eligible non-base harmonics, exceeding the locked maximum of "
                f"{GROUP_SIGNIFICANT_MAX_INTERVENING_NONBASE_HARMONICS}. All eligible "
                "non-base oddball harmonics through the retained cutoff were included "
                f"in the Summed BCA ({included} Hz)."
            )
        else:
            summation_text = (
                "All eligible non-base oddball harmonics up to the highest significant "
                f"harmonic were included in the Summed BCA ({included} Hz). The "
                "isolated-highest gap guard excludes the upper peak only when more than "
                f"{GROUP_SIGNIFICANT_MAX_INTERVENING_NONBASE_HARMONICS} eligible "
                "non-base harmonics lie between the two highest significant peaks; "
                "the guard was not triggered."
            )
    elif (
        selection.summation_method
        == GROUP_SIGNIFICANT_SUMMATION_TWO_CONSECUTIVE_FAILURES
    ):
        stopping = ", ".join(
            f"{freq:g}" for freq in selection.stopping_harmonics_hz
        )
        if selection.stopping_harmonics_hz:
            stopping_text = (
                f"Selection stopped after consecutive failures at {stopping} Hz"
            )
        else:
            stopping_text = (
                "The configured search domain ended before two consecutive failures"
            )
        summation_text = (
            f"{stopping_text}; eligible harmonics through the preceding cutoff were "
            f"included in Summed BCA ({included} Hz)."
        )
    else:
        summation_text = (
            f"Only z-significant oddball harmonics were included in the Summed BCA ({included} Hz)."
        )
    if selection.pooling_cells:
        if selection.declared_session_ids:
            selection_text = (
                "Recordings were averaged within participant inside each declared "
                "group x session x task-condition cell, participants were averaged "
                "within cell, groups were weighted equally, local Z-scores were "
                "calculated separately by session and task condition, and all "
                "session-condition Z-scores were weighted equally"
            )
        else:
            selection_text = (
                "Participants were averaged within each declared group x condition "
                "cell, group spectra were weighted equally within condition, local "
                "Z-scores were calculated separately by condition, and condition "
                "Z-scores were weighted equally"
            )
    else:
        selection_text = "Available participant-condition spectra were averaged equally"
    return (
        f"Using the {selection.method_profile_label} profile, {selection_text} "
        f"over {scope}; z-significant harmonics were "
        f"{detected} Hz. Candidate oddball harmonics "
        f"were tested against neighboring-bin noise with z>{selection.z_threshold:g}; "
        "base-rate overlaps were excluded"
        + (f" ({excluded} Hz)." if excluded else ".")
        + f" {summation_text} "
        + " The same selected harmonic list was applied to every participant, "
        "condition, and ROI. SNR values were not used as the primary dependent variable."
    )
