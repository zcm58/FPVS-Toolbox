"""Harmonic coordinates, pooling cells and the shared legacy summation cutoff."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from Main_App.processing.harmonic_settings import GROUP_SIGNIFICANT_SUMMATION_THROUGH_HIGHEST, _optional_positive_int

GROUP_SIGNIFICANT_BASE_TOLERANCE_HZ = 0.01
GROUP_SIGNIFICANT_MATCHING_TOLERANCE_HZ = 0.01
GROUP_SIGNIFICANT_NOISE_WINDOW_BINS = 10
GROUP_SIGNIFICANT_FREQUENCY_DECIMALS = 10
GROUP_SIGNIFICANT_MAX_INTERVENING_NONBASE_HARMONICS = 10
GROUP_SIGNIFICANT_SUMMATION_GAP_GUARD_RULE = (
    "exclude_isolated_highest_when_more_than_10_intervening_nonbase_harmonics_v1"
)
REPEATED_SESSION_POOLING_METHOD_VERSION = (
    "participant_first_equal_group_session_condition_local_z_v1"
)


@dataclass(frozen=True)
class HarmonicPoolingCell:
    """Coverage and explicit weights for one canonical group x condition cell."""

    group_id: str
    condition: str
    participant_ids: tuple[str, ...]
    participant_count: int
    participant_weight_within_cell: float
    group_weight_within_condition: float
    condition_weight: float
    effective_participant_weight: float
    session_id: str | None = None
    recording_ids: tuple[str, ...] = ()
    session_weight: float | None = None
    task_condition_weight: float | None = None
    cell_weight: float | None = None

    def to_metadata(self) -> dict[str, object]:
        metadata: dict[str, object] = {
            "group_id": self.group_id,
            "condition": self.condition,
            "participant_ids": list(self.participant_ids),
            "participant_count": self.participant_count,
            "participant_weight_within_cell": self.participant_weight_within_cell,
            "group_weight_within_condition": self.group_weight_within_condition,
            "condition_weight": self.condition_weight,
            "effective_participant_weight": self.effective_participant_weight,
        }
        if self.session_id is not None:
            metadata.update(
                {
                    "session_id": self.session_id,
                    "recording_ids": list(self.recording_ids),
                    "session_weight": self.session_weight,
                    "task_condition_weight": self.task_condition_weight,
                    "cell_weight": self.cell_weight,
                }
            )
        return metadata


@dataclass(frozen=True)
class GroupSignificantHarmonicRow:
    harmonic_index: int
    target_frequency_hz: float
    matched_frequency_hz: float | None
    matched_column: str | None
    matched_bin_index: int | None
    z_score: float | None
    selected: bool
    excluded_base_rate: bool
    exclusion_reason: str
    warning: str
    evaluated: bool = True
    target_amplitude_uv: float | None = None
    noise_mean_uv: float | None = None
    noise_std_uv: float | None = None
    noise_bin_indices: tuple[int, ...] = ()
    noise_frequencies_hz: tuple[float, ...] = ()
    noise_amplitudes_uv: tuple[float, ...] = ()
    noise_used_bin_indices: tuple[int, ...] = ()
    noise_used_frequencies_hz: tuple[float, ...] = ()
    noise_used_amplitudes_uv: tuple[float, ...] = ()
    included_in_summation: bool = False
    condition_z_scores: tuple[tuple[str, float | None], ...] = ()


@dataclass(frozen=True)
class _SummationGapGuardDecision:
    enabled: bool
    applied: bool
    intervening_nonbase_harmonic_count: int
    lower_significant_harmonic_hz: float | None
    highest_significant_harmonic_hz: float | None
    retained_cutoff_harmonic_index: int | None


SummationGapGuardDecision = _SummationGapGuardDecision


def normalize_eligible_harmonic_orders(
    values: Sequence[int] | None, *, allow_unspecified: bool,
) -> tuple[int, ...]:
    if values is None:
        if allow_unspecified:
            return ()
        raise RuntimeError("Canonical spectral eligibility was not supplied.")
    orders: set[int] = set()
    for value in values:
        order = _optional_positive_int(value)
        if order is None:
            raise RuntimeError("Eligible harmonic orders must be positive integers.")
        orders.add(order)
    # Only an unspecified domain can use workbook-derived candidates.
    if not orders:
        raise RuntimeError(
            "Canonical spectral eligibility contains no harmonics available for "
            "standard local-Z selection. Regenerate the workbooks and inspect "
            "their Spectral Eligibility sheets."
        )
    return tuple(sorted(orders))


def canonical_harmonic_frequency(value: float) -> float:
    return round(float(value), GROUP_SIGNIFICANT_FREQUENCY_DECIMALS)


def canonical_optional_frequency(value: float | None) -> float | None:
    if value is None:
        return None
    return canonical_harmonic_frequency(value)


def canonical_harmonic_frequency_list(values: Iterable[float]) -> list[float]:
    return [canonical_harmonic_frequency(value) for value in values]


def canonical_harmonic_frequency_for_index(
    harmonic_index: int,
    oddball_hz: float,
) -> float:
    return float(Decimal(str(oddball_hz)) * Decimal(int(harmonic_index)))


def is_summation_eligible(row: GroupSignificantHarmonicRow) -> bool:
    return bool(
        row.evaluated
        and not row.excluded_base_rate
        and row.matched_column
        and row.matched_bin_index is not None
    )


def summation_gap_guard_decision(
    *,
    rows: Sequence[GroupSignificantHarmonicRow],
    detected_freqs: Sequence[float],
    summation_method: str,
) -> SummationGapGuardDecision:
    """Apply the one-pass isolated-highest guard to the through-highest rule."""

    enabled = summation_method == GROUP_SIGNIFICANT_SUMMATION_THROUGH_HIGHEST
    detected_set = {
        canonical_harmonic_frequency(freq)
        for freq in detected_freqs
    }
    detected_rows_by_index = {
        int(row.harmonic_index): row
        for row in rows
        if is_summation_eligible(row)
        and canonical_harmonic_frequency(row.target_frequency_hz) in detected_set
    }
    detected_rows = [
        detected_rows_by_index[index]
        for index in sorted(detected_rows_by_index)
    ]
    if not detected_rows:
        return SummationGapGuardDecision(
            enabled=enabled,
            applied=False,
            intervening_nonbase_harmonic_count=0,
            lower_significant_harmonic_hz=None,
            highest_significant_harmonic_hz=None,
            retained_cutoff_harmonic_index=None,
        )

    highest = detected_rows[-1]
    if len(detected_rows) < 2:
        return SummationGapGuardDecision(
            enabled=enabled,
            applied=False,
            intervening_nonbase_harmonic_count=0,
            lower_significant_harmonic_hz=None,
            highest_significant_harmonic_hz=canonical_harmonic_frequency(
                highest.target_frequency_hz
            ),
            retained_cutoff_harmonic_index=int(highest.harmonic_index),
        )

    lower = detected_rows[-2]
    intervening_indices = {
        int(row.harmonic_index)
        for row in rows
        if is_summation_eligible(row)
        and int(lower.harmonic_index) < int(row.harmonic_index) < int(highest.harmonic_index)
    }
    intervening_count = len(intervening_indices)
    applied = bool(
        enabled
        and intervening_count > GROUP_SIGNIFICANT_MAX_INTERVENING_NONBASE_HARMONICS
    )
    return SummationGapGuardDecision(
        enabled=enabled,
        applied=applied,
        intervening_nonbase_harmonic_count=intervening_count,
        lower_significant_harmonic_hz=canonical_harmonic_frequency(
            lower.target_frequency_hz
        ),
        highest_significant_harmonic_hz=canonical_harmonic_frequency(
            highest.target_frequency_hz
        ),
        retained_cutoff_harmonic_index=int(
            lower.harmonic_index if applied else highest.harmonic_index
        ),
    )
