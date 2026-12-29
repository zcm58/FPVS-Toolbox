"""Numerically stable reductions for responses and participant deltas."""

import math

import numpy as np


def sample_mean_variance(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Reduce participants along axis zero, independently for each cell."""
    if len(values) < 2:
        missing = np.full(values.shape[1:], np.nan)
        mean = np.asarray(values[0]) if len(values) else missing.copy()
        return mean, missing
    # The floating-point mean of repeated decimal values can differ by one
    # representable step, producing a spurious nonzero standard error.
    constant = np.isfinite(values[0]) & np.all(values == values[0], axis=0)
    mean = np.where(constant, values[0], np.mean(values, axis=0))
    variance = np.where(constant, 0.0, np.var(values, axis=0, ddof=1))
    return mean, variance


def sample_mean_sd(values: np.ndarray) -> tuple[float, float]:
    """Return the mean and sample SD of a single response or delta vector."""
    mean, variance = sample_mean_variance(values)
    return float(mean), float(np.sqrt(variance))


def complete_roi_mean(terms: np.ndarray, electrodes: int, *, roi: str) -> float:
    """Sum selected harmonics over all members before the single ROI division.

    The caller resolves the selected columns and verifies membership. Rounding
    each row first can turn an actual residual into zero, or vice versa.
    """
    if (terms.ndim != 2 or not terms.size or terms.shape[0] != electrodes
            or not np.isfinite(terms).all()):
        raise RuntimeError(f"ROI {roi!r} requires a finite complete-harmonic block for every member.")
    try:
        return math.fsum(terms.flat) / electrodes
    except OverflowError as exc:
        raise RuntimeError(f"ROI {roi!r} complete-harmonic sum overflowed.") from exc
