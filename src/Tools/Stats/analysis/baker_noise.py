"""Target-frequency normalization from Baker et al., doi:10.1037/emo0001514."""
from __future__ import annotations

from collections.abc import Sequence
from operator import index

import numpy as np

from Main_App.processing.baker_noise_domain import BAKER_TARGET_METRICS_METHOD, baker_candidate_bins
from Tools.Stats.analysis.noise_utils import (
    QC14NoiseMetricResult, retained_noise_sd, target_metrics_from_noise, unavailable_target_metrics,
)


def compute_baker_target_metrics(
    amplitudes: np.ndarray, *, target_idx: int, candidate_bin_indices: Sequence[int] | None = None,
    static_metrics_available: bool = True, static_reason_codes: Sequence[str] = (),
    target_amplitude_status: str = "available",
) -> QC14NoiseMetricResult:
    """Normalize one bin without changing the source grid when a metric is undefined.

    The first/last three bins use a single complete side. Interior bins omit
    NaN padding/values, and pool retained samples after removing every copy of
    each side's maximum. The optional local Z is Toolbox's descriptive metric.
    """
    values = np.asarray(amplitudes, dtype=float)
    if values.ndim != 1:
        raise ValueError("Baker normalization requires one channel's amplitude spectrum.")
    target = index(target_idx)
    candidates = baker_candidate_bins(target, len(values))
    if candidate_bin_indices is not None and tuple(candidate_bin_indices) != candidates:
        raise ValueError("Baker normalization received an incompatible frequency domain.")
    target_value = float(values[target]) if 0 <= target < len(values) and np.isfinite(values[target]) else None
    reasons = list(static_reason_codes)
    if target_value is None:
        target_amplitude_status = "unavailable"
        reasons.append("nonfinite_or_missing_target_bin")
    retained: list[int] = []
    if static_metrics_available and target_value is not None:
        one_sided = target < 3 or target >= len(values) - 3
        indices = np.asarray(candidates, dtype=np.intp)
        noise = values[indices]
        if np.isinf(noise).any() or (one_sided and (len(indices) != 11 or np.isnan(noise).any())):
            reasons.append("incomplete_or_nonfinite_noise_support")
        else:
            for side in (indices[indices < target], indices[indices > target]):
                side = side[np.isfinite(values[side])]
                if side.size:
                    retained.extend(side[values[side] < values[side].max()].tolist())
            if retained:
                samples = values[retained]
                return target_metrics_from_noise(
                    target, candidates, tuple(retained), target_value, target_amplitude_status,
                    reasons, float(samples.mean()), retained_noise_sd(samples), 0.0,
                    method_version=BAKER_TARGET_METRICS_METHOD,
                )
            reasons.append("no_retained_noise_bins")
    return unavailable_target_metrics(
        target_idx=target, candidates=candidates, target_value=target_value,
        target_amplitude_status=target_amplitude_status,
        reasons=reasons or ["static_spectral_eligibility_unavailable"],
        method_version=BAKER_TARGET_METRICS_METHOD,
    )
