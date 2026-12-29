"""Canonical spectral-domain eligibility for standard FPVS metrics.

This module is the sole current owner of the technical harmonic domain.  It
combines one exact project protocol with the realized FFT grid, the nominal
filter edges recorded after successful application, and the effective notch
mask.  Consumers must not reconstruct a target list from a legacy ceiling or
from whichever workbook columns happen to exist.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from typing import Any, Iterable, Mapping, Sequence, TypeAlias

from Main_App.processing.amplitude_spectrum import UNDOUBLED_SPECTRUM_METHOD
from Main_App.processing.trimmed_spectral_baseline import (
    DEROSA_ELIGIBILITY_VERSION, DEROSA_TARGET_METRICS_METHOD, DEROSA_OFFSETS,
)
from Main_App.processing.baker_noise_domain import (
    BAKER_ELIGIBILITY_VERSION, BAKER_TARGET_METRICS_METHOD, baker_candidate_bins,
)
from Main_App.processing.temporal_filters import BUTTERWORTH_ORDERS, FFT_HANN_METHOD, FIR_EDGE_VERSION
from Main_App.projects.frequency_protocol import (
    FrequencyProtocol,
    HarmonicTarget,
    enumerate_protocol_harmonics,
    normalize_frequency_protocol,
)

SPECTRAL_ELIGIBILITY_METHOD_VERSION = "project_filter_qc14_v1"
_OPT_IN_DOMAINS = {
    BAKER_TARGET_METRICS_METHOD: BAKER_ELIGIBILITY_VERSION,
    DEROSA_TARGET_METRICS_METHOD: DEROSA_ELIGIBILITY_VERSION,
}
_UNDOUBLED_SUFFIX = "_undoubled"
_BASELINE_DOMAINS = (SPECTRAL_ELIGIBILITY_METHOD_VERSION, *_OPT_IN_DOMAINS.values())
_NEAREST_SUFFIX = "_nearest_bin_v1"
_EXACT_DOMAINS = (*_BASELINE_DOMAINS, *(domain + _UNDOUBLED_SUFFIX for domain in _BASELINE_DOMAINS))
_SUPPORTED_DOMAINS = (*_EXACT_DOMAINS, *(v + _NEAREST_SUFFIX for v in _EXACT_DOMAINS))


def eligibility_version_for_target_method(method_id: str) -> str:
    return _OPT_IN_DOMAINS.get(method_id, SPECTRAL_ELIGIBILITY_METHOD_VERSION)


def eligibility_version_for_plan(plan) -> str:
    """Keep amplitude units and target baselines comparable across participants."""
    methods = plan.to_config()["methods"]
    version = eligibility_version_for_target_method(methods["target_metrics"])
    if methods["spectrum"] == UNDOUBLED_SPECTRUM_METHOD:
        version += _UNDOUBLED_SUFFIX
    return version + _NEAREST_SUFFIX if methods["epoching"] == "onset_relative_linear_v1" else version


_MAX_CACHED_ELIGIBILITY_HARMONICS = 256
FILTER_EDGE_REPRESENTATION_TOLERANCE_HZ = Fraction(1, 1_000_000_000)
QC14_NOISE_WINDOW_BINS = 10
QC14_NOISE_CANDIDATE_OFFSETS = tuple(
    [*range(-QC14_NOISE_WINDOW_BINS, -1), *range(2, QC14_NOISE_WINDOW_BINS + 1)]
)
QC14_RETAINED_NOISE_BIN_COUNT = 16
MINIMUM_REALIZED_ODDBALL_CYCLES_EXCLUSIVE = 10
MAX_CANONICAL_HARMONIC_COUNT = 100_000

TARGET_AMPLITUDE_AVAILABLE = "available"
TARGET_AMPLITUDE_AUDIT_ONLY = "audit_only"
TARGET_AMPLITUDE_UNAVAILABLE = "unavailable"

REASON_INSUFFICIENT_ODDBALL_CYCLES = "insufficient_oddball_cycles"
REASON_TARGET_AT_OR_BELOW_DC = "target_at_or_below_dc"
REASON_TARGET_AT_OR_ABOVE_NYQUIST = "target_at_or_above_nyquist"
REASON_TARGET_BELOW_HIGH_PASS = "target_below_applied_high_pass"
REASON_TARGET_ABOVE_LOW_PASS = "target_above_applied_low_pass"
REASON_NOISE_WINDOW_REACHES_DC = "noise_window_reaches_dc"
REASON_NOISE_WINDOW_REACHES_NYQUIST = "noise_window_reaches_nyquist"
REASON_NOISE_WINDOW_BELOW_HIGH_PASS = "noise_window_below_applied_high_pass"
REASON_NOISE_WINDOW_ABOVE_LOW_PASS = "noise_window_above_applied_low_pass"
REASON_TARGET_NOTCH_COLLISION = "target_inside_applied_notch"
REASON_NOISE_NOTCH_COLLISION = "required_noise_bin_inside_applied_notch"
REASON_TAGGED_HARMONIC_COLLISION = "required_noise_bin_is_fpvs_harmonic"

RateValue: TypeAlias = Fraction | Decimal | int | float | str


class SpectralEligibilityError(ValueError):
    """Raised when the run cannot establish a trustworthy spectral domain."""


def short_window_notice(cycles: int | float | None, *, planned: bool) -> str:
    """Describe a known cycle shortfall without predicting other eligibility checks."""
    minimum = MINIMUM_REALIZED_ODDBALL_CYCLES_EXCLUSIVE
    if cycles is None or cycles > minimum:
        return ""
    window = "The planned FFT window" if planned else "The shortest included FFT window"
    unit = "cycle" if cycles == 1 else "cycles"
    return (
        f"{window} contains {cycles} analyzed oddball {unit}. "
        f"Toolbox needs more than {minimum} analyzed oddball cycles for BCA, SNR and local z scores. "
        "Check the window length and available markers."
    )


def _exact_fraction(value: RateValue, *, field_name: str, allow_zero: bool = False) -> Fraction:
    if isinstance(value, bool):
        raise SpectralEligibilityError(f"{field_name} must be finite and positive.")
    if isinstance(value, float) and not math.isfinite(value):
        raise SpectralEligibilityError(f"{field_name} must be finite and positive.")
    if isinstance(value, Decimal) and not value.is_finite():
        raise SpectralEligibilityError(f"{field_name} must be finite and positive.")
    try:
        exact = value if isinstance(value, Fraction) else Fraction(str(value).strip())
    except (AttributeError, ValueError, ZeroDivisionError) as exc:
        raise SpectralEligibilityError(
            f"{field_name} must be finite and positive."
        ) from exc
    if exact < 0 or (exact == 0 and not allow_zero):
        raise SpectralEligibilityError(f"{field_name} must be finite and positive.")
    return exact


def _optional_edge(
    value: RateValue | None, *, field_name: str, zero_disables: bool = False,
) -> Fraction | None:
    if value in (None, ""):
        return None
    # Project settings permit a zero high-pass as the explicit DC setting.
    edge = _exact_fraction(value, field_name=field_name, allow_zero=zero_disables)
    return None if edge == 0 else edge


def _fraction_text(value: Fraction | None) -> str | None:
    if value is None:
        return None
    return f"{value.numerator}/{value.denominator}"


def _canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


@dataclass(frozen=True, slots=True)
class AppliedFilterSnapshot:
    """Validated nominal passband from requested and successfully applied edges."""

    requested_high_pass_hz: Fraction | None
    requested_low_pass_hz: Fraction | None
    applied_high_pass_hz: Fraction
    applied_low_pass_hz: Fraction
    nyquist_hz: Fraction
    method_version: str = FIR_EDGE_VERSION

    @property
    def effective_high_pass_hz(self) -> Fraction:
        return self.applied_high_pass_hz

    @property
    def effective_low_pass_hz(self) -> Fraction:
        return self.applied_low_pass_hz

    def canonical_payload(self) -> dict[str, object]:
        return {
            "method_version": self.method_version,
            "requested_high_pass_hz": _fraction_text(self.requested_high_pass_hz),
            "requested_low_pass_hz": _fraction_text(self.requested_low_pass_hz),
            "applied_high_pass_hz": _fraction_text(self.applied_high_pass_hz),
            "applied_low_pass_hz": _fraction_text(self.applied_low_pass_hz),
            "nyquist_hz": _fraction_text(self.nyquist_hz),
            "representation_tolerance_hz": _fraction_text(
                FILTER_EDGE_REPRESENTATION_TOLERANCE_HZ
            ),
        }


@dataclass(frozen=True, slots=True)
class AppliedNotchSnapshot:
    """Exact effective attenuation holes produced by the applied notch step."""

    applied_centers_hz: tuple[Fraction, ...]
    half_width_hz: Fraction
    method_version: str

    def canonical_payload(self) -> dict[str, object]:
        return {
            "method_version": self.method_version,
            "applied_centers_hz": [
                _fraction_text(center) for center in self.applied_centers_hz
            ],
            "half_width_hz": _fraction_text(self.half_width_hz),
        }


@dataclass(frozen=True, slots=True)
class SpectralTargetAvailability:
    """Static technical availability of one exact project harmonic."""

    target: HarmonicTarget
    target_bin_index: int
    noise_candidate_bin_indices: tuple[int, ...]
    noise_candidate_frequencies_hz: tuple[Fraction, ...]
    target_amplitude_status: str
    bca_available: bool
    snr_available: bool
    local_z_available: bool
    reason_codes: tuple[str, ...]
    target_notch_centers_hz: tuple[Fraction, ...] = ()
    noise_notch_collisions: tuple[tuple[int, Fraction], ...] = ()
    tagged_noise_collisions: tuple[tuple[int, str, int], ...] = ()

    @property
    def standard_metrics_available(self) -> bool:
        return self.bca_available and self.snr_available and self.local_z_available

    @property
    def is_presentation_harmonic(self) -> bool:
        return self.target.is_presentation_harmonic

    def canonical_payload(self) -> dict[str, object]:
        return {
            "frequency_hz": _fraction_text(self.target.frequency_hz),
            "oddball_harmonic_order": self.target.oddball_harmonic_order,
            "presentation_harmonic_order": self.target.presentation_harmonic_order,
            "target_bin_index": self.target_bin_index,
            "noise_candidate_bin_indices": list(self.noise_candidate_bin_indices),
            "noise_candidate_frequencies_hz": [
                _fraction_text(value)
                for value in self.noise_candidate_frequencies_hz
            ],
            "target_amplitude_status": self.target_amplitude_status,
            "bca_available": self.bca_available,
            "snr_available": self.snr_available,
            "local_z_available": self.local_z_available,
            "reason_codes": list(self.reason_codes),
            "target_notch_centers_hz": [
                _fraction_text(value) for value in self.target_notch_centers_hz
            ],
            "noise_notch_collisions": [
                {"bin_index": index, "notch_center_hz": _fraction_text(center)}
                for index, center in self.noise_notch_collisions
            ],
            "tagged_noise_collisions": [
                {"bin_index": index, "kind": kind, "harmonic_order": order}
                for index, kind, order in self.tagged_noise_collisions
            ],
        }


@dataclass(frozen=True, slots=True)
class SpectralEligibilityResult:
    """Complete canonical harmonic-domain decision for one FFT input."""

    protocol: FrequencyProtocol
    sampling_rate_hz: Fraction
    analyzed_samples: int
    realized_oddball_cycles: int | float
    bin_width_hz: Fraction
    nyquist_hz: Fraction
    applied_filter: AppliedFilterSnapshot
    applied_notch: AppliedNotchSnapshot
    targets: tuple[SpectralTargetAvailability, ...]
    method_version: str = SPECTRAL_ELIGIBILITY_METHOD_VERSION

    @property
    def eligible_targets(self) -> tuple[SpectralTargetAvailability, ...]:
        return tuple(item for item in self.targets if item.standard_metrics_available)

    @property
    def eligible_non_presentation_targets(
        self,
    ) -> tuple[SpectralTargetAvailability, ...]:
        return tuple(
            item
            for item in self.eligible_targets
            if not item.is_presentation_harmonic
        )

    @property
    def eligible_presentation_targets(
        self,
    ) -> tuple[SpectralTargetAvailability, ...]:
        return tuple(
            item for item in self.eligible_targets if item.is_presentation_harmonic
        )

    @property
    def unavailable_targets(self) -> tuple[SpectralTargetAvailability, ...]:
        return tuple(item for item in self.targets if not item.standard_metrics_available)

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(
            _canonical_json(self.canonical_payload()).encode("utf-8")
        ).hexdigest()

    def canonical_payload(self) -> dict[str, object]:
        return {
            "method_version": self.method_version,
            "protocol": self.protocol.canonical_payload(),
            "protocol_fingerprint": self.protocol.fingerprint,
            "sampling_rate_hz": _fraction_text(self.sampling_rate_hz),
            "analyzed_samples": self.analyzed_samples,
            "realized_oddball_cycles": self.realized_oddball_cycles,
            "bin_width_hz": _fraction_text(self.bin_width_hz),
            "nyquist_hz": _fraction_text(self.nyquist_hz),
            "applied_filter": self.applied_filter.canonical_payload(),
            "applied_notch": self.applied_notch.canonical_payload(),
            "targets": [target.canonical_payload() for target in self.targets],
        }

    def to_rows(self) -> list[dict[str, object]]:
        """Return one audit/provenance row per target for workbook export."""

        common = {
            "Eligibility Method Version": self.method_version,
            "Eligibility Fingerprint": self.fingerprint,
            "Protocol Version": self.protocol.version,
            "Protocol Fingerprint": self.protocol.fingerprint,
            "Presentation Rate Exact (Hz)": _fraction_text(
                self.protocol.presentation_rate_hz
            ),
            "Oddball Rate Exact (Hz)": _fraction_text(self.protocol.oddball_rate_hz),
            "Expected Oddball Cycles": self.protocol.expected_analyzed_oddball_cycles,
            "Realized Oddball Cycles": self.realized_oddball_cycles,
            "Sampling Rate Exact (Hz)": _fraction_text(self.sampling_rate_hz),
            "FFT Sample Count": self.analyzed_samples,
            "FFT Bin Width Exact (Hz)": _fraction_text(self.bin_width_hz),
            "Requested High-pass Exact (Hz)": _fraction_text(
                self.applied_filter.requested_high_pass_hz
            ),
            "Requested Low-pass Exact (Hz)": _fraction_text(
                self.applied_filter.requested_low_pass_hz
            ),
            "Applied High-pass Exact (Hz)": _fraction_text(
                self.applied_filter.applied_high_pass_hz
            ),
            "Applied Low-pass Exact (Hz)": _fraction_text(
                self.applied_filter.applied_low_pass_hz
            ),
            "Applied Filter Method Version": self.applied_filter.method_version,
            "Nyquist Exact (Hz)": _fraction_text(self.nyquist_hz),
            "Applied Notch Centers Exact (Hz)": ", ".join(
                str(_fraction_text(value))
                for value in self.applied_notch.applied_centers_hz
            ),
            "Notch Half-width Exact (Hz)": _fraction_text(
                self.applied_notch.half_width_hz
            ),
            "Applied Notch Method Version": self.applied_notch.method_version,
        }
        nearest_width = self.bin_width_hz if self.method_version.endswith(_NEAREST_SUFFIX) else None
        return _target_export_rows(self.targets, common, nearest_width=nearest_width)


def _target_export_rows(
    targets: Sequence[SpectralTargetAvailability], common: Mapping[str, object],
    *, nearest_width: Fraction | None = None,
) -> list[dict[str, object]]:
    return [
        {
            **common,
            "Oddball Harmonic Order": item.target.oddball_harmonic_order,
            "Presentation Harmonic Order": (
                item.target.presentation_harmonic_order
                if item.target.presentation_harmonic_order is not None
                else ""
            ),
            "Target Frequency Exact (Hz)": _fraction_text(item.target.frequency_hz),
            "Target Frequency (Hz)": float(item.target.frequency_hz),
            "Target FFT Bin": item.target_bin_index,
            **({"Measured FFT Frequency Exact (Hz)": _fraction_text(item.target_bin_index * nearest_width)}
               if nearest_width is not None else {}),
            "Noise Candidate FFT Bins": ",".join(map(str, item.noise_candidate_bin_indices)),
            "Target Amplitude Status": item.target_amplitude_status,
            "BCA Available": item.bca_available,
            "SNR Available": item.snr_available,
            "Local Z Available": item.local_z_available,
            "Unavailable Reasons": ";".join(item.reason_codes),
        }
        for item in targets
    ]


def spectral_eligibility_from_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    protocol: FrequencyProtocol | Mapping[str, Any],
) -> SpectralEligibilityResult:
    """Rebuild and verify one exported spectral-eligibility decision.

    The workbook is an audit transport, not a second decision maker. This
    function feeds its recorded run/filter/grid inputs back through
    :func:`resolve_spectral_eligibility` and rejects any missing, mixed, or
    altered target decision before a downstream consumer uses it.
    """

    canonical_protocol = normalize_frequency_protocol(protocol)
    if not all(isinstance(row, Mapping) for row in rows):
        raise SpectralEligibilityError("Every Spectral Eligibility row must be a mapping.")
    normalized_rows = [dict(row) for row in rows]
    if not normalized_rows:
        raise SpectralEligibilityError(
            "The Spectral Eligibility sheet is missing or contains no targets; "
            "regenerate the frequency-domain workbook."
        )

    common_columns = (
        "Eligibility Method Version",
        "Eligibility Fingerprint",
        "Protocol Version",
        "Protocol Fingerprint",
        "Presentation Rate Exact (Hz)",
        "Oddball Rate Exact (Hz)",
        "Expected Oddball Cycles",
        "Realized Oddball Cycles",
        "Sampling Rate Exact (Hz)",
        "FFT Sample Count",
        "FFT Bin Width Exact (Hz)",
        "Requested High-pass Exact (Hz)",
        "Requested Low-pass Exact (Hz)",
        "Applied High-pass Exact (Hz)",
        "Applied Low-pass Exact (Hz)",
        "Applied Filter Method Version",
        "Nyquist Exact (Hz)",
        "Applied Notch Centers Exact (Hz)",
        "Notch Half-width Exact (Hz)",
        "Applied Notch Method Version",
    )
    first = normalized_rows[0]
    missing = [column for column in common_columns if column not in first]
    if missing:
        raise SpectralEligibilityError(
            "The Spectral Eligibility sheet lacks current method provenance "
            f"({', '.join(missing)}); regenerate the frequency-domain workbook."
        )
    for row in normalized_rows[1:]:
        for column in common_columns:
            if column not in row or not _same_export_cell(row[column], first[column]):
                raise SpectralEligibilityError(
                    "The Spectral Eligibility sheet mixes incompatible run metadata; "
                    "regenerate the frequency-domain workbook."
                )

    eligibility_version = str(first["Eligibility Method Version"]).strip()
    if eligibility_version not in _SUPPORTED_DOMAINS:
        raise SpectralEligibilityError(
            "The Spectral Eligibility sheet uses an unsupported method version; "
            "regenerate the frequency-domain workbook."
        )
    if str(first["Protocol Version"]).strip() != canonical_protocol.version:
        raise SpectralEligibilityError(
            "The workbook frequency-protocol version does not match the project."
        )
    if str(first["Protocol Fingerprint"]).strip() != canonical_protocol.fingerprint:
        raise SpectralEligibilityError(
            "The workbook frequency protocol does not match the active project; "
            "regenerate the frequency-domain workbook."
        )
    notch_centers_text = str(_normalized_export_cell(first["Applied Notch Centers Exact (Hz)"]))
    notch_centers = tuple(
        part.strip() for part in notch_centers_text.split(",") if part.strip()
    )
    result = resolve_spectral_eligibility(
        method_version=eligibility_version,
        protocol=canonical_protocol,
        sampling_rate_hz=_required_export_value(first, "Sampling Rate Exact (Hz)"),
        analyzed_samples=_export_positive_int(first, "FFT Sample Count"),
        requested_high_pass_hz=_optional_export_value(
            first, "Requested High-pass Exact (Hz)"
        ),
        requested_low_pass_hz=_optional_export_value(
            first, "Requested Low-pass Exact (Hz)"
        ),
        applied_high_pass_hz=_required_export_value(
            first, "Applied High-pass Exact (Hz)"
        ),
        applied_low_pass_hz=_required_export_value(
            first, "Applied Low-pass Exact (Hz)"
        ),
        applied_notch_centers_hz=notch_centers,
        filter_method_version=str(first["Applied Filter Method Version"]).strip(),
        notch_half_width_hz=_required_export_value(
            first, "Notch Half-width Exact (Hz)"
        ),
        notch_method_version=str(first["Applied Notch Method Version"]).strip(),
    )

    recorded_fingerprint = str(first["Eligibility Fingerprint"]).strip()
    if result.fingerprint != recorded_fingerprint:
        raise SpectralEligibilityError(
            "The Spectral Eligibility fingerprint does not match its recorded "
            "protocol/filter/grid inputs; regenerate the frequency-domain workbook."
        )
    for field, rate in (
        ("Presentation Rate Exact (Hz)", result.protocol.presentation_rate_hz),
        ("Oddball Rate Exact (Hz)", result.protocol.oddball_rate_hz),
        ("FFT Bin Width Exact (Hz)", result.bin_width_hz),
        ("Nyquist Exact (Hz)", result.nyquist_hz),
    ):
        if _exact_fraction(first[field], field_name=field) != rate:
            raise SpectralEligibilityError(f"Spectral Eligibility {field} conflicts with the resolved grid.")
    if (not _same_export_cell(first["Expected Oddball Cycles"], result.protocol.expected_analyzed_oddball_cycles)
            or not _same_export_cell(first["Realized Oddball Cycles"], result.realized_oddball_cycles)):
        raise SpectralEligibilityError("Spectral Eligibility cycle counts conflict with the resolved grid.")
    _require_exported_target_rows_match(normalized_rows, result)
    return result


def _require_exported_target_rows_match(
    rows: Sequence[Mapping[str, Any]],
    result: SpectralEligibilityResult,
) -> None:
    nearest_width = result.bin_width_hz if result.method_version.endswith(_NEAREST_SUFFIX) else None
    expected_rows = {
        int(row["Oddball Harmonic Order"]): row
        for row in _target_export_rows(result.targets, {}, nearest_width=nearest_width)
    }
    actual_rows: dict[int, Mapping[str, Any]] = {}
    for row in rows:
        order = _export_positive_int(row, "Oddball Harmonic Order")
        if order in actual_rows:
            raise SpectralEligibilityError(
                "The Spectral Eligibility sheet contains a duplicate harmonic order."
            )
        actual_rows[order] = row
    if actual_rows.keys() != expected_rows.keys():
        raise SpectralEligibilityError(
            "The Spectral Eligibility target list does not match the canonical "
            "project/filter/Nyquist domain; regenerate the workbook."
        )

    exact_fields = (
        "Presentation Harmonic Order",
        "Target Frequency Exact (Hz)",
        "Target Frequency (Hz)",
        "Target FFT Bin",
        "Noise Candidate FFT Bins",
        "Target Amplitude Status",
        "BCA Available",
        "SNR Available",
        "Local Z Available",
        "Unavailable Reasons",
    )
    if nearest_width is not None:
        exact_fields += ("Measured FFT Frequency Exact (Hz)",)
    for order, expected in expected_rows.items():
        actual = actual_rows[order]
        missing = [field for field in exact_fields if field not in actual]
        if missing:
            raise SpectralEligibilityError(
                "The Spectral Eligibility sheet lacks current target fields "
                f"({', '.join(missing)}); regenerate the workbook."
            )
        for field in exact_fields:
            if not _same_export_cell(actual[field], expected[field]):
                raise SpectralEligibilityError(
                    "The Spectral Eligibility decision for oddball harmonic "
                    f"{order} does not match the canonical resolver ({field})."
                )


def _same_export_cell(value: Any, expected: Any) -> bool:
    if type(value) is type(expected) and value == expected:
        return True
    if isinstance(value, bool) or isinstance(expected, bool):
        return False
    if isinstance(expected, float) and math.isfinite(expected) and isinstance(value, (int, float)):
        # Both XLSX writers store numeric display cells with 16 significant digits.
        return value == expected or value == float(format(expected, ".16g"))
    return _normalized_export_cell(value) == _normalized_export_cell(expected)


def _normalized_export_cell(value: Any) -> object:
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return str(value).strip()


def _optional_export_value(row: Mapping[str, Any], field_name: str) -> object | None:
    value = _normalized_export_cell(row.get(field_name))
    return None if value == "" else value


def _required_export_value(row: Mapping[str, Any], field_name: str) -> object:
    value = _optional_export_value(row, field_name)
    if value is None:
        raise SpectralEligibilityError(
            f"The Spectral Eligibility sheet is missing {field_name!r}."
        )
    return value


def _export_positive_int(row: Mapping[str, Any], field_name: str) -> int:
    value = _required_export_value(row, field_name)
    if type(value) is int and value > 0:
        return value
    parsed = _exact_fraction(value, field_name=field_name)
    if parsed.denominator != 1:
        raise SpectralEligibilityError(
            f"The Spectral Eligibility field {field_name!r} must be a positive integer."
        )
    return int(parsed)


def validate_applied_filter_snapshot(
    *,
    sampling_rate_hz: RateValue,
    requested_high_pass_hz: RateValue | None,
    requested_low_pass_hz: RateValue | None,
    applied_high_pass_hz: RateValue | None,
    applied_low_pass_hz: RateValue | None,
    filter_method_version: str = FIR_EDGE_VERSION,
) -> AppliedFilterSnapshot:
    """Validate applied nominal filter edges against the immutable run request."""

    sample_rate = _exact_fraction(sampling_rate_hz, field_name="sampling_rate_hz")
    nyquist = sample_rate / 2
    if filter_method_version not in (FIR_EDGE_VERSION, FFT_HANN_METHOD) and filter_method_version not in BUTTERWORTH_ORDERS:
        raise SpectralEligibilityError("The applied-filter method is unsupported by the spectral-eligibility resolver.")
    requested_high = _optional_edge(
        requested_high_pass_hz,
        field_name="requested_high_pass_hz",
        zero_disables=True,
    )
    requested_low = _optional_edge(
        requested_low_pass_hz,
        field_name="requested_low_pass_hz",
    )
    if applied_high_pass_hz in (None, "") or applied_low_pass_hz in (None, ""):
        raise SpectralEligibilityError(
            "Applied filter metadata is missing; spectral eligibility cannot infer "
            "successful filtering from requested settings."
        )
    try:
        applied_high = Fraction(str(applied_high_pass_hz).strip())
        applied_low = Fraction(str(applied_low_pass_hz).strip())
    except (AttributeError, ValueError, ZeroDivisionError) as exc:
        raise SpectralEligibilityError(
            "Applied filter metadata must contain finite numeric passband edges."
        ) from exc
    if applied_high < 0 or applied_low <= 0 or applied_high >= applied_low:
        raise SpectralEligibilityError(
            "Applied filter metadata must define an ordered non-negative passband."
        )
    if applied_low > nyquist + FILTER_EDGE_REPRESENTATION_TOLERANCE_HZ:
        raise SpectralEligibilityError(
            "Applied low-pass metadata exceeds the realized Nyquist frequency."
        )

    expected_high = requested_high if requested_high is not None else Fraction(0)
    expected_low = requested_low if requested_low is not None else nyquist
    if abs(applied_high - expected_high) > FILTER_EDGE_REPRESENTATION_TOLERANCE_HZ:
        raise SpectralEligibilityError(
            "Applied high-pass metadata does not match the canonical project/run "
            f"setting within {float(FILTER_EDGE_REPRESENTATION_TOLERANCE_HZ):g} Hz."
        )
    if abs(applied_low - expected_low) > FILTER_EDGE_REPRESENTATION_TOLERANCE_HZ:
        raise SpectralEligibilityError(
            "Applied low-pass metadata does not match the canonical project/run "
            f"setting within {float(FILTER_EDGE_REPRESENTATION_TOLERANCE_HZ):g} Hz."
        )
    return AppliedFilterSnapshot(
        requested_high_pass_hz=requested_high,
        requested_low_pass_hz=requested_low,
        applied_high_pass_hz=applied_high,
        applied_low_pass_hz=min(applied_low, nyquist),
        nyquist_hz=nyquist,
        method_version=filter_method_version,
    )


def build_applied_notch_snapshot(
    *,
    applied_centers_hz: Iterable[RateValue] = (),
    half_width_hz: RateValue,
    method_version: str,
) -> AppliedNotchSnapshot:
    """Normalize the notch supports that actually transformed the data."""

    half_width = _exact_fraction(half_width_hz, field_name="notch_half_width_hz")
    centers = tuple(
        sorted(
            {
                _exact_fraction(value, field_name="applied_notch_center_hz")
                for value in applied_centers_hz
            }
        )
    )
    version = str(method_version or "").strip()
    if not version:
        raise SpectralEligibilityError(
            "Applied notch metadata requires a method version, including when no "
            "center was effective."
        )
    return AppliedNotchSnapshot(
        applied_centers_hz=centers,
        half_width_hz=half_width,
        method_version=version,
    )


def resolve_spectral_eligibility(
    *,
    protocol: FrequencyProtocol | Mapping[str, Any],
    sampling_rate_hz: RateValue,
    analyzed_samples: int,
    requested_high_pass_hz: RateValue | None,
    requested_low_pass_hz: RateValue | None,
    applied_high_pass_hz: RateValue | None,
    applied_low_pass_hz: RateValue | None,
    filter_method_version: str = FIR_EDGE_VERSION,
    applied_notch_centers_hz: Sequence[RateValue] = (),
    notch_half_width_hz: RateValue = Fraction(1, 2),
    notch_method_version: str = "fft_hann_multinotch_v1",
    method_version: str = SPECTRAL_ELIGIBILITY_METHOD_VERSION,
) -> SpectralEligibilityResult:
    """Resolve every technically reachable project harmonic without a ceiling."""

    if method_version not in _SUPPORTED_DOMAINS:
        raise SpectralEligibilityError(f"Unknown spectral eligibility method {method_version!r}.")
    canonical_protocol = normalize_frequency_protocol(protocol)
    onset_grid = method_version.endswith(_NEAREST_SUFFIX)
    if onset_grid != (canonical_protocol.status == "onset_only"):
        raise SpectralEligibilityError("Onset-only frequency protocols require the explicit onset-relative FFT grid.")
    if (not onset_grid and not canonical_protocol.is_ready) or canonical_protocol.oddball_rate_hz is None:
        raise SpectralEligibilityError(
            "A ready project frequency protocol is required for spectral eligibility."
        )
    if isinstance(analyzed_samples, bool) or not isinstance(analyzed_samples, int):
        raise SpectralEligibilityError("analyzed_samples must be a positive integer.")
    if analyzed_samples <= 0:
        raise SpectralEligibilityError("analyzed_samples must be a positive integer.")

    sample_rate = _exact_fraction(sampling_rate_hz, field_name="sampling_rate_hz")
    bin_width = sample_rate / analyzed_samples
    nyquist = sample_rate / 2
    exact_cycles = (
        canonical_protocol.oddball_rate_hz * analyzed_samples / sample_rate
    )
    if not onset_grid and exact_cycles.denominator != 1:
        raise SpectralEligibilityError(
            "The realized FFT span does not place the project oddball rate exactly "
            "on a bin; nearest-bin fallback is disabled."
        )
    realized_cycles = float(exact_cycles) if onset_grid else int(exact_cycles)
    if onset_grid and exact_cycles < 1:
        raise SpectralEligibilityError("The onset epoch must cover at least one nominal oddball cycle.")
    if not onset_grid and (
        canonical_protocol.expected_analyzed_oddball_cycles is None
        or realized_cycles
        != canonical_protocol.expected_analyzed_oddball_cycles
    ):
        raise SpectralEligibilityError(
            "The realized FFT span does not match the project's expected analyzed "
            "oddball-cycle count."
        )

    filter_snapshot = validate_applied_filter_snapshot(
        sampling_rate_hz=sample_rate,
        requested_high_pass_hz=requested_high_pass_hz,
        requested_low_pass_hz=requested_low_pass_hz,
        applied_high_pass_hz=applied_high_pass_hz,
        applied_low_pass_hz=applied_low_pass_hz,
        filter_method_version=filter_method_version,
    )
    notch_snapshot = build_applied_notch_snapshot(
        applied_centers_hz=applied_notch_centers_hz,
        half_width_hz=notch_half_width_hz,
        method_version=notch_method_version,
    )

    oddball_rate = canonical_protocol.oddball_rate_hz
    highest_target_bound = min(filter_snapshot.applied_low_pass_hz, nyquist)
    highest_order = int(highest_target_bound // oddball_rate)
    if highest_order > MAX_CANONICAL_HARMONIC_COUNT:
        raise SpectralEligibilityError(
            "The filter-derived harmonic domain exceeds the versioned finite "
            f"implementation guard ({MAX_CANONICAL_HARMONIC_COUNT} harmonics)."
        )
    # Reuse only pure, immutable method inputs after every current request has
    # passed the unchanged strict grid/filter/notch checks. Workbook rows are
    # still independently compared against the resolved result on each read.
    calculate = (
        _cached_eligibility_result
        if highest_order <= _MAX_CACHED_ELIGIBILITY_HARMONICS
        else _calculate_eligibility_result
    )
    return calculate(
        canonical_protocol, sample_rate, analyzed_samples, realized_cycles,
        bin_width, nyquist, filter_snapshot, notch_snapshot, highest_order, method_version,
    )


def _calculate_eligibility_result(
    canonical_protocol: FrequencyProtocol, sample_rate: Fraction,
    analyzed_samples: int, realized_cycles: int | float, bin_width: Fraction,
    nyquist: Fraction, filter_snapshot: AppliedFilterSnapshot,
    notch_snapshot: AppliedNotchSnapshot, highest_order: int, method_version: str,
) -> SpectralEligibilityResult:
    oddball_rate = canonical_protocol.oddball_rate_hz
    if highest_order <= 0:
        targets: tuple[SpectralTargetAvailability, ...] = ()
    else:
        harmonic_targets = enumerate_protocol_harmonics(
            canonical_protocol,
            oddball_rate * highest_order,
        )
        targets = tuple(
            _resolve_target(
                target=target,
                protocol=canonical_protocol,
                realized_cycles=realized_cycles,
                bin_width_hz=bin_width,
                nyquist_hz=nyquist,
                applied_filter=filter_snapshot,
                applied_notch=notch_snapshot,
                method_version=method_version,
            )
            for target in harmonic_targets
        )

    return SpectralEligibilityResult(
        protocol=canonical_protocol,
        sampling_rate_hz=sample_rate,
        analyzed_samples=analyzed_samples,
        realized_oddball_cycles=realized_cycles,
        bin_width_hz=bin_width,
        nyquist_hz=nyquist,
        applied_filter=filter_snapshot,
        applied_notch=notch_snapshot,
        targets=targets,
        method_version=method_version,
    )


_cached_eligibility_result = lru_cache(maxsize=16)(_calculate_eligibility_result)


def nearest_fft_bin(frequency_hz: Fraction, bin_width_hz: Fraction) -> int:
    """Select the nearest bin on the exact grid, taking the lower bin at a midpoint."""
    position = frequency_hz / bin_width_hz
    integer, remainder = divmod(position.numerator, position.denominator)
    return integer + int(2 * remainder > position.denominator)


def _resolve_target(
    *,
    target: HarmonicTarget,
    protocol: FrequencyProtocol,
    realized_cycles: int | float,
    bin_width_hz: Fraction,
    nyquist_hz: Fraction,
    applied_filter: AppliedFilterSnapshot,
    applied_notch: AppliedNotchSnapshot,
    method_version: str,
) -> SpectralTargetAvailability:
    exact_bin = target.frequency_hz / bin_width_hz
    onset_grid = method_version.endswith(_NEAREST_SUFFIX)
    if not onset_grid and exact_bin.denominator != 1:  # Defensive: the first harmonic check implies all.
        raise SpectralEligibilityError(
            "A canonical project harmonic is not exactly represented on the FFT grid."
        )
    target_bin = nearest_fft_bin(target.frequency_hz, bin_width_hz) if onset_grid else int(exact_bin)
    observed = target_bin * bin_width_hz
    baseline_domain = method_version.removesuffix(_NEAREST_SUFFIX).removesuffix(_UNDOUBLED_SUFFIX)
    if baseline_domain == BAKER_ELIGIBILITY_VERSION:
        candidate_indices = baker_candidate_bins(target_bin, int(nyquist_hz / bin_width_hz) + 1)
    else:
        offsets = DEROSA_OFFSETS if baseline_domain == DEROSA_ELIGIBILITY_VERSION else QC14_NOISE_CANDIDATE_OFFSETS
        candidate_indices = tuple(target_bin + offset for offset in offsets)
    candidate_frequencies = tuple(index * bin_width_hz for index in candidate_indices)
    lower = candidate_frequencies[0] if candidate_frequencies else target.frequency_hz
    upper = candidate_frequencies[-1] if candidate_frequencies else target.frequency_hz

    reasons: list[str] = []
    if realized_cycles <= MINIMUM_REALIZED_ODDBALL_CYCLES_EXCLUSIVE:
        reasons.append(REASON_INSUFFICIENT_ODDBALL_CYCLES)
    if observed <= 0:
        reasons.append(REASON_TARGET_AT_OR_BELOW_DC)
    if observed >= nyquist_hz:
        reasons.append(REASON_TARGET_AT_OR_ABOVE_NYQUIST)
    if observed < applied_filter.applied_high_pass_hz:
        reasons.append(REASON_TARGET_BELOW_HIGH_PASS)
    if observed > applied_filter.applied_low_pass_hz:
        reasons.append(REASON_TARGET_ABOVE_LOW_PASS)
    if lower <= 0:
        reasons.append(REASON_NOISE_WINDOW_REACHES_DC)
    if upper >= nyquist_hz:
        reasons.append(REASON_NOISE_WINDOW_REACHES_NYQUIST)
    if lower < applied_filter.applied_high_pass_hz:
        reasons.append(REASON_NOISE_WINDOW_BELOW_HIGH_PASS)
    if upper > applied_filter.applied_low_pass_hz:
        reasons.append(REASON_NOISE_WINDOW_ABOVE_LOW_PASS)

    target_notches = tuple(
        center
        for center in applied_notch.applied_centers_hz
        if abs(observed - center) < applied_notch.half_width_hz
    )
    if target_notches:
        reasons.append(REASON_TARGET_NOTCH_COLLISION)
    noise_notches = tuple(
        (index, center)
        for index, frequency in zip(candidate_indices, candidate_frequencies)
        for center in applied_notch.applied_centers_hz
        if abs(frequency - center) < applied_notch.half_width_hz
    )
    if noise_notches:
        reasons.append(REASON_NOISE_NOTCH_COLLISION)

    tagged_collisions = _tagged_noise_collisions(
        candidate_indices=candidate_indices,
        candidate_frequencies_hz=candidate_frequencies,
        protocol=protocol,
        nearest_bin_width=bin_width_hz if onset_grid else None,
    )
    if tagged_collisions:
        reasons.append(REASON_TAGGED_HARMONIC_COLLISION)

    ordered_reasons = tuple(dict.fromkeys(reasons))
    target_inside_static_support = not any(
        reason
        in {
            REASON_TARGET_AT_OR_BELOW_DC,
            REASON_TARGET_AT_OR_ABOVE_NYQUIST,
            REASON_TARGET_BELOW_HIGH_PASS,
            REASON_TARGET_ABOVE_LOW_PASS,
        }
        for reason in ordered_reasons
    )
    target_amplitude_status = (
        TARGET_AMPLITUDE_UNAVAILABLE
        if not target_inside_static_support
        else TARGET_AMPLITUDE_AUDIT_ONLY
        if target_notches
        else TARGET_AMPLITUDE_AVAILABLE
    )
    standard_available = not ordered_reasons
    return SpectralTargetAvailability(
        target=target,
        target_bin_index=target_bin,
        noise_candidate_bin_indices=candidate_indices,
        noise_candidate_frequencies_hz=candidate_frequencies,
        target_amplitude_status=target_amplitude_status,
        bca_available=standard_available,
        snr_available=standard_available,
        local_z_available=standard_available,
        reason_codes=ordered_reasons,
        target_notch_centers_hz=target_notches,
        noise_notch_collisions=noise_notches,
        tagged_noise_collisions=tagged_collisions,
    )


def _tagged_noise_collisions(
    *,
    candidate_indices: Sequence[int],
    candidate_frequencies_hz: Sequence[Fraction],
    protocol: FrequencyProtocol,
    nearest_bin_width: Fraction | None = None,
) -> tuple[tuple[int, str, int], ...]:
    oddball = protocol.oddball_rate_hz
    presentation = protocol.presentation_rate_hz
    if oddball is None or presentation is None:
        raise SpectralEligibilityError("Canonical project rates are incomplete.")
    collisions: list[tuple[int, str, int]] = []
    for index, frequency in zip(candidate_indices, candidate_frequencies_hz):
        if frequency <= 0:
            continue
        if nearest_bin_width is not None:
            for kind, rate in (("oddball", oddball), ("presentation", presentation)):
                order = nearest_fft_bin(frequency, rate)
                if order > 0 and nearest_fft_bin(order * rate, nearest_bin_width) == index:
                    collisions.append((int(index), kind, order))
                    break
            continue
        oddball_order = frequency / oddball
        if oddball_order.denominator == 1:
            collisions.append((int(index), "oddball", int(oddball_order)))
            continue
        presentation_order = frequency / presentation
        if presentation_order.denominator == 1:
            collisions.append(
                (int(index), "presentation", int(presentation_order))
            )
    return tuple(collisions)


def intersect_eligible_harmonics(
    results: Sequence[SpectralEligibilityResult],
) -> tuple[HarmonicTarget, ...]:
    """Return the documented standard-metric intersection across FFT inputs."""

    if not results:
        return ()
    protocol_fingerprint = results[0].protocol.fingerprint
    if any(result.protocol.fingerprint != protocol_fingerprint for result in results):
        raise SpectralEligibilityError(
            "Cannot intersect spectral eligibility across different project protocols."
        )
    if any(result.method_version != results[0].method_version for result in results):
        raise SpectralEligibilityError("Cannot pool workbooks with different target-frequency baselines or amplitude normalization.")
    eligible_orders = {
        item.target.oddball_harmonic_order for item in results[0].eligible_targets
    }
    for result in results[1:]:
        eligible_orders.intersection_update(
            item.target.oddball_harmonic_order for item in result.eligible_targets
        )
    return tuple(
        item.target
        for item in results[0].eligible_targets
        if item.target.oddball_harmonic_order in eligible_orders
    )


__all__ = [
    "FILTER_EDGE_REPRESENTATION_TOLERANCE_HZ",
    "MAX_CANONICAL_HARMONIC_COUNT",
    "MINIMUM_REALIZED_ODDBALL_CYCLES_EXCLUSIVE",
    "QC14_NOISE_CANDIDATE_OFFSETS",
    "QC14_NOISE_WINDOW_BINS",
    "QC14_RETAINED_NOISE_BIN_COUNT",
    "REASON_INSUFFICIENT_ODDBALL_CYCLES",
    "REASON_NOISE_NOTCH_COLLISION",
    "REASON_NOISE_WINDOW_ABOVE_LOW_PASS",
    "REASON_NOISE_WINDOW_BELOW_HIGH_PASS",
    "REASON_NOISE_WINDOW_REACHES_DC",
    "REASON_NOISE_WINDOW_REACHES_NYQUIST",
    "REASON_TAGGED_HARMONIC_COLLISION",
    "REASON_TARGET_ABOVE_LOW_PASS",
    "REASON_TARGET_AT_OR_ABOVE_NYQUIST",
    "REASON_TARGET_AT_OR_BELOW_DC",
    "REASON_TARGET_BELOW_HIGH_PASS",
    "REASON_TARGET_NOTCH_COLLISION",
    "SPECTRAL_ELIGIBILITY_METHOD_VERSION",
    "TARGET_AMPLITUDE_AUDIT_ONLY",
    "TARGET_AMPLITUDE_AVAILABLE",
    "TARGET_AMPLITUDE_UNAVAILABLE",
    "AppliedFilterSnapshot",
    "AppliedNotchSnapshot",
    "SpectralEligibilityError",
    "short_window_notice",
    "SpectralEligibilityResult",
    "SpectralTargetAvailability",
    "build_applied_notch_snapshot",
    "intersect_eligible_harmonics",
    "nearest_fft_bin",
    "resolve_spectral_eligibility",
    "spectral_eligibility_from_rows",
    "validate_applied_filter_snapshot",
]
