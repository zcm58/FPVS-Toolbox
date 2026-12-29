"""Neighboring-bin noise estimates for FPVS amplitude spectra.

Liu-Shuang et al. (2014) exclude immediately adjacent bins for SNR
(https://doi.org/10.1016/j.neuropsychologia.2013.10.022). Zimmermann et al.
(2019) also exclude local extrema for baseline correction
(https://doi.org/10.1098/rsos.181904). Toolbox QC-14 uses offsets 2 through
10 on each side, then removes two extrema to retain 16 bins.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import fsum, isclose
from typing import Sequence, Tuple

import numpy as np

__all__ = [
    "QC14_METRIC_METHOD_VERSION",
    "QC14NoiseMetricResult",
    "compute_qc14_standard_metrics",
    "compute_qc14_standard_metrics_for_channels",
    "compute_noise_stats_for_bin",
    "compute_noise_stats_for_bin_channels",
]


_BATCH_SAFE_ABS_MIN = 1e-100
_BATCH_SAFE_ABS_MAX = 1e100
QC14_METRIC_METHOD_VERSION = "qc14_fixed_bin_metrics_v1"
QC14_EFFECTIVELY_ZERO_TOLERANCE = 1e-12
_QC14_OFFSETS = tuple([*range(-10, -1), *range(2, 11)])


@dataclass(frozen=True, slots=True)
class QC14NoiseMetricResult:
    """Per-channel standard metrics with explicit QC-14 availability."""

    method_version: str
    target_bin_index: int
    candidate_bin_indices: tuple[int, ...]
    retained_bin_indices: tuple[int, ...]
    target_amplitude: float | None
    noise_mean: float | None
    noise_population_sd: float | None
    bca: float | None
    snr: float | None
    local_z: float | None
    target_amplitude_status: str
    bca_status: str
    snr_status: str
    local_z_status: str
    reason_codes: tuple[str, ...]

    def to_payload(self) -> dict[str, object]:
        return {
            "method_version": self.method_version,
            "target_bin_index": self.target_bin_index,
            "candidate_bin_indices": list(self.candidate_bin_indices),
            "retained_bin_indices": list(self.retained_bin_indices),
            "target_amplitude": self.target_amplitude,
            "noise_mean": self.noise_mean,
            "noise_population_sd": self.noise_population_sd,
            "bca": self.bca,
            "snr": self.snr,
            "local_z": self.local_z,
            "target_amplitude_status": self.target_amplitude_status,
            "bca_status": self.bca_status,
            "snr_status": self.snr_status,
            "local_z_status": self.local_z_status,
            "reason_codes": list(self.reason_codes),
        }


def _bin_index(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError("FFT bin indices must be integers.")
    return int(value)


def compute_qc14_standard_metrics(
    amplitudes: np.ndarray,
    *,
    target_idx: int,
    candidate_bin_indices: Sequence[int],
    static_metrics_available: bool = True,
    static_reason_codes: Sequence[str] = (),
    target_amplitude_status: str = "available",
    zero_tolerance: float = QC14_EFFECTIVELY_ZERO_TOLERANCE,
) -> QC14NoiseMetricResult:
    """Calculate BCA/SNR/local z only from complete valid QC-14 support.

    The candidate list must be the exact symmetric ``-10..-2,+2..+10`` set.
    One finite minimum and one finite maximum are removed, including when tied,
    leaving exactly 16 values in their original frequency order.
    """

    values = np.asarray(amplitudes)
    if values.ndim != 1:
        raise ValueError("QC-14 metrics require one one-dimensional amplitude spectrum.")
    target = _bin_index(target_idx)
    candidates = tuple(_bin_index(index) for index in candidate_bin_indices)
    expected = tuple(target + offset for offset in _QC14_OFFSETS)
    reasons = list(dict.fromkeys(str(value) for value in static_reason_codes if str(value)))

    target_value: float | None = None
    if 0 <= target < values.size and np.isfinite(values[target]):
        target_value = float(values[target])
    else:
        reasons.append("nonfinite_or_missing_target_bin")
        target_amplitude_status = "unavailable"

    if candidates != expected or any(index < 0 or index >= values.size for index in candidates):
        reasons.append("incomplete_or_asymmetric_noise_support")
        return unavailable_target_metrics(
            target_idx=target,
            candidates=candidates,
            target_value=target_value,
            target_amplitude_status=target_amplitude_status,
            reasons=reasons,
        )
    if not static_metrics_available:
        return unavailable_target_metrics(
            target_idx=target,
            candidates=candidates,
            target_value=target_value,
            target_amplitude_status=target_amplitude_status,
            reasons=reasons or ["static_spectral_eligibility_unavailable"],
        )
    if target_value is None:
        return unavailable_target_metrics(
            target_idx=target,
            candidates=candidates,
            target_value=None,
            target_amplitude_status="unavailable",
            reasons=reasons,
        )

    noise_values = values[np.asarray(candidates, dtype=np.intp)].astype(float)
    if not np.all(np.isfinite(noise_values)):
        reasons.append("nonfinite_noise_support")
        return unavailable_target_metrics(
            target_idx=target,
            candidates=candidates,
            target_value=target_value,
            target_amplitude_status=target_amplitude_status,
            reasons=reasons,
        )

    # Stable sorting identifies distinct occurrences when the extrema tie.
    sorted_positions = np.argsort(noise_values, kind="stable")
    removed_positions = {int(sorted_positions[0]), int(sorted_positions[-1])}
    retained_positions = tuple(
        position
        for position in range(len(candidates))
        if position not in removed_positions
    )
    retained_indices = tuple(candidates[position] for position in retained_positions)
    retained_values = noise_values[np.asarray(retained_positions, dtype=np.intp)]
    if retained_values.size != 16:
        raise RuntimeError("QC-14 trimming must retain exactly 16 noise bins.")

    noise_mean = float(retained_values.mean())
    if isclose(noise_mean, zero_tolerance, rel_tol=1e-12):
        noise_mean = fsum(retained_values) / 16
    noise_sd = float(retained_values.std(ddof=0))
    return target_metrics_from_noise(
        target, candidates, retained_indices, target_value, target_amplitude_status,
        reasons, noise_mean, noise_sd, zero_tolerance,
    )


def compute_qc14_standard_metrics_for_channels(
    amplitudes: np.ndarray,
    *,
    target_idx: int,
    candidate_bin_indices: Sequence[int],
    static_metrics_available: bool = True,
    static_reason_codes: Sequence[str] = (),
    target_amplitude_status: str = "available",
) -> tuple[QC14NoiseMetricResult, ...] | None:
    """Batch one harmonic's independent channel reductions on ordinary input.

    Return None where the scalar path owns availability checks or warning
    behavior. Each retained row has the same order and contiguous 16 values
    as the scalar reducer, including the stable tie policy.
    """
    values = np.asarray(amplitudes)
    if values.ndim != 2 or values.dtype != np.dtype(np.float64) or not static_metrics_available:
        return None
    num_channels, num_bins = values.shape
    target = _bin_index(target_idx)
    candidates = tuple(_bin_index(index) for index in candidate_bin_indices)
    if (not num_channels or not 10 <= target < num_bins - 10
            or candidates != tuple(target + offset for offset in _QC14_OFFSETS)):
        return None
    target_values = values[:, target]
    noise_values = np.ascontiguousarray(values[:, candidates])
    absolute = np.abs(noise_values)
    if (
        not np.isfinite(target_values).all()
        or not np.all(absolute <= _BATCH_SAFE_ABS_MAX)
        or np.any((absolute < _BATCH_SAFE_ABS_MIN) & (absolute != 0))
    ):
        return None
    sorted_positions = np.argsort(noise_values, axis=1, kind="stable")
    rows = np.arange(num_channels)
    keep = np.ones(noise_values.shape, dtype=bool)
    keep[rows, sorted_positions[:, 0]] = False
    keep[rows, sorted_positions[:, -1]] = False
    retained = noise_values[keep].reshape(num_channels, 16)
    retained_indices = np.broadcast_to(candidates, noise_values.shape)[keep].reshape(num_channels, 16)
    means = retained.mean(axis=1)
    # A one-ulp difference here can change whether a ratio is available.
    for row in np.flatnonzero(np.abs(means - QC14_EFFECTIVELY_ZERO_TOLERANCE) <= 1e-24):
        means[row] = fsum(retained[row]) / 16
    standard_deviations = retained.std(axis=1, ddof=0)
    reasons = list(dict.fromkeys(str(value) for value in static_reason_codes if str(value)))
    return tuple(
        target_metrics_from_noise(
            target, candidates, tuple(indices), float(target_value),
            target_amplitude_status, reasons.copy(), float(noise_mean),
            float(noise_sd), QC14_EFFECTIVELY_ZERO_TOLERANCE,
        )
        for indices, target_value, noise_mean, noise_sd in zip(
            retained_indices.tolist(), target_values, means, standard_deviations,
        )
    )


def retained_noise_sd(samples: np.ndarray) -> float:
    """Population SD of nonempty finite bins, exact for a constant window."""
    # Rounding the arithmetic mean can leave a nonzero residual even when
    # every retained bin is identical. Do not mask genuine small differences.
    if samples[0] == samples[-1] and (samples == samples[0]).all():
        return 0.0
    return float(samples.std(ddof=0))


def target_metrics_from_noise(
    target: int,
    candidates: tuple[int, ...],
    retained_indices: tuple[int, ...],
    target_value: float,
    target_amplitude_status: str,
    reasons: list[str],
    noise_mean: float,
    noise_sd: float,
    zero_tolerance: float,
    *,
    method_version: str = QC14_METRIC_METHOD_VERSION,
) -> QC14NoiseMetricResult:
    bca = float(target_value - noise_mean)
    snr: float | None = None
    local_z: float | None = None
    snr_status = "available"
    local_z_status = "available"
    if not np.isfinite(noise_mean):
        reasons.append("nonfinite_noise_mean")
        return unavailable_target_metrics(
            target_idx=target,
            candidates=candidates,
            target_value=target_value,
            target_amplitude_status=target_amplitude_status,
            reasons=reasons,
            retained_indices=retained_indices,
            method_version=method_version,
        )
    if abs(noise_mean) <= float(zero_tolerance):
        reasons.append("effectively_zero_noise_mean")
        snr_status = "unavailable"
    else:
        snr = float(target_value / noise_mean)
    if not np.isfinite(noise_sd):
        reasons.append("nonfinite_noise_population_sd")
        local_z_status = "unavailable"
    elif abs(noise_sd) <= float(zero_tolerance):
        reasons.append("effectively_zero_noise_population_sd")
        local_z_status = "unavailable"
    else:
        local_z = float((target_value - noise_mean) / noise_sd)

    return QC14NoiseMetricResult(
        method_version=method_version,
        target_bin_index=target,
        candidate_bin_indices=candidates,
        retained_bin_indices=retained_indices,
        target_amplitude=target_value,
        noise_mean=noise_mean,
        noise_population_sd=noise_sd,
        bca=bca,
        snr=snr,
        local_z=local_z,
        target_amplitude_status=target_amplitude_status,
        bca_status="available",
        snr_status=snr_status,
        local_z_status=local_z_status,
        reason_codes=tuple(dict.fromkeys(reasons)),
    )


def unavailable_target_metrics(
    *,
    target_idx: int,
    candidates: tuple[int, ...],
    target_value: float | None,
    target_amplitude_status: str,
    reasons: Sequence[str],
    retained_indices: tuple[int, ...] = (),
    method_version: str = QC14_METRIC_METHOD_VERSION,
) -> QC14NoiseMetricResult:
    return QC14NoiseMetricResult(
        method_version=method_version,
        target_bin_index=target_idx,
        candidate_bin_indices=candidates,
        retained_bin_indices=retained_indices,
        target_amplitude=target_value,
        noise_mean=None,
        noise_population_sd=None,
        bca=None,
        snr=None,
        local_z=None,
        target_amplitude_status=target_amplitude_status,
        bca_status="unavailable",
        snr_status="unavailable",
        local_z_status="unavailable",
        reason_codes=tuple(dict.fromkeys(reasons)),
    )


def compute_noise_stats_for_bin(
    amplitudes: np.ndarray,
    target_idx: int,
    window_size: int = 10,
    min_bins: int = 4,
) -> Tuple[float, float]:
    """
    Compute noise mean and std around a target FFT bin using neighboring bins.

    Logic:
    - Take a ±window_size-bin window around target_idx.
    - Exclude the target bin and its immediate neighbors (target_idx-1, target_idx+1).
    - If there are fewer than `min_bins` candidate bins -> return (0.0, 0.0).
    - From the remaining bins, remove one max and one min value (two most extreme).
    - Return (mean, std) of the remaining noise amplitudes.

    Parameters
    ----------
    amplitudes
        1-D array of FFT amplitudes for a single channel.
    target_idx
        Index of the FFT bin corresponding to the frequency of interest.
    window_size
        Number of bins on each side of target_idx to consider (±window_size).
    min_bins
        Minimum number of candidate noise bins (before extreme-value removal)
        required to compute noise statistics.

    Returns
    -------
    (noise_mean, noise_std)
        Mean and standard deviation of the noise amplitudes. (0.0, 0.0) if
        there are too few bins. Nonfinite support yields (NaN, NaN).
    """
    num_bins = amplitudes.shape[0]
    low = max(0, target_idx - window_size)
    high = min(num_bins - 1, target_idx + window_size)

    # Exclude target and its immediate neighbors
    exclude = {target_idx - 1, target_idx, target_idx + 1}
    indices = [
        i
        for i in range(low, high + 1)
        if 0 <= i < num_bins and i not in exclude
    ]

    if len(indices) < min_bins:
        return 0.0, 0.0

    noise_vals = amplitudes[indices].astype(float)
    if not np.isfinite(noise_vals).all():
        return np.nan, np.nan

    # Remove one max and one min (two most extreme values) if possible
    if noise_vals.size > 2:
        max_idx = int(noise_vals.argmax())
        min_idx = int(noise_vals.argmin())
        if min_idx == max_idx:
            min_idx = noise_vals.size - 1
        mask = np.ones(noise_vals.shape[0], dtype=bool)
        mask[max_idx] = False
        mask[min_idx] = False
        noise_vals = noise_vals[mask]

    if noise_vals.size == 0:
        return 0.0, 0.0

    if np.all(noise_vals == noise_vals[0]):
        return float(noise_vals[0]), 0.0
    noise_mean = float(noise_vals.mean())
    noise_std = float(noise_vals.std(ddof=0))
    return noise_mean, noise_std


def compute_noise_stats_for_bin_channels(
    amplitudes: np.ndarray,
    target_idx: int,
    window_size: int = 10,
    min_bins: int = 4,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute one target-bin noise estimate for every channel, byte-exact.

    Normal post-processing FFT amplitudes are native float64, finite,
    C-contiguous, and comfortably within ordinary EEG magnitude ranges.  That
    case can reduce the same retained values along adjacent rows in one NumPy
    call.  Inputs with zeros, non-finite/extreme values, tied extrema, another
    dtype, or another layout retain the scalar helper above so its values and
    warning behavior remain unchanged.
    """

    amplitude_matrix = np.asarray(amplitudes)
    if amplitude_matrix.ndim != 2:
        raise ValueError(
            "Channel noise statistics require a 2-D channels x FFT-bins array."
        )

    num_channels, num_bins = amplitude_matrix.shape
    low = max(0, target_idx - window_size)
    high = min(num_bins - 1, target_idx + window_size)
    exclude = {target_idx - 1, target_idx, target_idx + 1}
    indices = [
        index
        for index in range(low, high + 1)
        if 0 <= index < num_bins and index not in exclude
    ]

    if len(indices) < min_bins:
        return np.zeros(num_channels, dtype=float), np.zeros(
            num_channels,
            dtype=float,
        )

    if (
        amplitude_matrix.dtype == np.dtype(np.float64)
        and amplitude_matrix.flags.c_contiguous
    ):
        noise_values = np.ascontiguousarray(amplitude_matrix[:, indices])
        absolute_values = np.abs(noise_values)
        if (
            noise_values.shape[1] > 2
            and np.all(np.isfinite(absolute_values))
            and np.all(absolute_values >= _BATCH_SAFE_ABS_MIN)
            and np.all(absolute_values <= _BATCH_SAFE_ABS_MAX)
        ):
            max_indices = noise_values.argmax(axis=1)
            min_indices = noise_values.argmin(axis=1)
            if np.all(max_indices != min_indices):
                keep = np.ones(noise_values.shape, dtype=bool)
                channel_indices = np.arange(num_channels)
                keep[channel_indices, max_indices] = False
                keep[channel_indices, min_indices] = False
                retained = np.ascontiguousarray(
                    noise_values[keep].reshape(num_channels, -1)
                )
                means, stds = retained.mean(axis=1), retained.std(axis=1, ddof=0)
                flat = np.all(retained == retained[:, :1], axis=1)
                means[flat], stds[flat] = retained[flat, 0], 0.0
                return means, stds

    noise_means = np.empty(num_channels, dtype=float)
    noise_stds = np.empty(num_channels, dtype=float)
    for channel_index in range(num_channels):
        noise_means[channel_index], noise_stds[channel_index] = (
            compute_noise_stats_for_bin(
                amplitude_matrix[channel_index],
                target_idx,
                window_size=window_size,
                min_bins=min_bins,
            )
        )
    return noise_means, noise_stds
