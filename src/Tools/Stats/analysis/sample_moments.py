"""Numerically stable reductions for responses and participant deltas."""

import math

import numpy as np


def sample_mean_sd(values: np.ndarray) -> tuple[float, float]:
    """Keep an exactly constant sample at zero variance, without a tolerance."""
    if not values.size:
        return np.nan, np.nan
    if values.size == 1:
        return float(values[0]), np.nan
    # The floating-point mean of repeated decimal values can differ by one
    # representable step, producing a spurious nonzero standard error.
    if np.all(values == values[0]):
        return float(values[0]), 0.0
    return float(np.mean(values)), float(np.std(values, ddof=1))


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
