"""Baseline-subtract amplitude spectra on a regular grid using pooled flanking bins."""
from operator import index

import numpy as np

DEROSA_TARGET_METRICS_METHOD = "derosa_pooled_minmax_v1"
DEROSA_ELIGIBILITY_VERSION = "project_filter_derosa_pooled_minmax_v1"
DEROSA_OFFSETS = (*range(-11, -1), *range(2, 12))


def derosa_target_method():
    from Main_App.processing.pipeline_plan import PipelineMethod

    return PipelineMethod("target_metrics", DEROSA_TARGET_METRICS_METHOD,
                          "De Rosa et al. · trim the pooled minimum and maximum", _target_metrics)


def _target_metrics(*args, **kwargs):
    from Tools.Stats.analysis.derosa_noise import compute_derosa_target_metrics

    return compute_derosa_target_metrics(*args, **kwargs)


def trimmed_neighbor_mean(amplitudes, target_bins, *, bins_per_side=10, skip=1):
    """Calculate the pooled mean after removing one minimum and one maximum.

    Axis zero is frequency. Other axes (e.g., channels and participants) remain
    independent. Skip the specified adjacent bins and require a complete window.
    Preserve the input floating-point precision and source bin order, which
    matter when reproducing an archived single-precision spectrum. The first
    occurrence of each extreme is removed; tied extrema in a constant window
    identify a single location.
    """
    values = np.asarray(amplitudes)
    bins = np.asarray(target_bins)
    width, gap = index(bins_per_side), index(skip)
    if values.ndim < 1 or values.dtype.kind not in 'fiu' or bins.ndim != 1 or bins.dtype.kind not in 'iu':
        raise ValueError("Provide real amplitudes and a one-dimensional array of integer frequency bins.")
    if width < 2 or gap < 0 or np.any(bins < width + gap) or np.any(bins >= len(values) - width - gap):
        raise ValueError("Each target requires a complete two-sided noise window.")
    bins = bins.astype(np.intp, copy=False)
    offsets = np.r_[np.arange(-gap-width, -gap), np.arange(gap+1, gap+width+1)]
    # Keep the noise samples contiguous for each independent target/channel.
    samples = np.ascontiguousarray(np.moveaxis(values[bins[:, None] + offsets], 1, -1))
    low, high = samples.argmin(axis=-1), samples.argmax(axis=-1)
    dtype = np.result_type(values.dtype, np.float32) if values.dtype.kind == "f" else np.float64
    total = np.zeros(low.shape, dtype=dtype)
    for pos in range(len(offsets)):
        np.add(total, samples[..., pos], out=total, where=(low != pos) & (high != pos))
    count = np.asarray(len(offsets) - 2 + (low == high), dtype=dtype)
    return total / count


def trimmed_neighbor_bca(amplitudes, target_bins, *, bins_per_side=10, skip=1):
    baseline = trimmed_neighbor_mean(amplitudes, target_bins, bins_per_side=bins_per_side, skip=skip)
    return np.asarray(amplitudes)[np.asarray(target_bins)] - baseline
