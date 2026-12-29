"""The De Rosa et al. 20-bin baseline for registered project target metrics."""
from operator import index

import numpy as np

from Main_App.processing.trimmed_spectral_baseline import (
    DEROSA_OFFSETS, DEROSA_TARGET_METRICS_METHOD, trimmed_neighbor_mean,
)
from Tools.Stats.analysis.noise_utils import retained_noise_sd, target_metrics_from_noise, unavailable_target_metrics


def compute_derosa_target_metrics(
    amplitudes, *, target_idx, candidate_bin_indices=None,
    static_metrics_available=True, static_reason_codes=(), target_amplitude_status="available",
):
    values = np.asarray(amplitudes, dtype=float)
    if values.ndim != 1:
        raise ValueError("De Rosa target metrics require one channel's amplitude spectrum.")
    target = index(target_idx)
    candidates = tuple(target + offset for offset in DEROSA_OFFSETS)
    if candidate_bin_indices is not None and tuple(candidate_bin_indices) != candidates:
        raise ValueError("De Rosa target metrics received an inconsistent frequency domain.")
    reasons = list(static_reason_codes)
    value = float(values[target]) if 0 <= target < len(values) and np.isfinite(values[target]) else None
    if value is None:
        target_amplitude_status = "unavailable"
        reasons.append("nonfinite_or_missing_target_bin")
    if candidates[0] < 0 or candidates[-1] >= len(values):
        reasons.append("incomplete_or_asymmetric_noise_support")
    elif static_metrics_available and value is not None:
        samples = values[list(candidates)]
        if np.all(np.isfinite(samples)):
            # MATLAB records the first occurrence of both extremes. A constant
            # window has one distinct position in that index set.
            removed = {int(np.argmin(samples)), int(np.argmax(samples))}
            retained = tuple(i for pos, i in enumerate(candidates) if pos not in removed)
            mean = float(trimmed_neighbor_mean(values, [target])[0])
            return target_metrics_from_noise(
                target, candidates, retained, value, target_amplitude_status, reasons,
                mean, retained_noise_sd(values[list(retained)]), 0.,
                method_version=DEROSA_TARGET_METRICS_METHOD,
            )
        reasons.append("nonfinite_noise_support")
    return unavailable_target_metrics(
        target_idx=target, candidates=candidates, target_value=value, target_amplitude_status=target_amplitude_status,
        reasons=reasons or ["static_spectral_eligibility_unavailable"], method_version=DEROSA_TARGET_METRICS_METHOD,
    )
