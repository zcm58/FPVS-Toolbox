"""Conservative automatic hysteresis for a user-identified two-level sensor."""

from __future__ import annotations

import numpy as np


def estimate_thresholds(windows: list[np.ndarray]) -> tuple[float, float]:
    """Fit two repeatable voltage levels from bounded contiguous recording windows.

    The middle half of the level separation becomes the detector's dead band.
    A broad distribution, a level that is rarely observed, or a single isolated
    step is insufficient evidence for this convenience mode.
    """
    unclear = ("Couldn't find two repeatable light levels in the sampled recording. "
               "Check the sensor channel or enter thresholds measured in your recorder.")
    values = np.concatenate(windows)
    if not np.isfinite(values).all():
        raise ValueError("The sensor channel contains missing or nonfinite samples.")
    # The outer percentiles seed a two-median fit. Outliers cannot supply an
    # entire plateau. Refine the grouping before checking the plateau widths.
    low, high = np.percentile(values, [1, 99])
    minimum_support = max(8, int(np.ceil(values.size * .01)))
    for _ in range(3):
        middle = .5 * low + .5 * high
        lower, upper = values[values <= middle], values[values > middle]
        if min(lower.size, upper.size) < minimum_support:
            raise ValueError(unclear)
        low, high = float(np.median(lower)), float(np.median(upper))
    separation = high - low
    if not np.isfinite(separation) or separation <= 0:
        raise ValueError(unclear)
    for group, center in ((lower, low), (upper, high)):
        if np.count_nonzero(np.abs(group - center) <= .15 * separation) < .9 * group.size:
            raise ValueError(unclear)
    lower_limit, upper_limit = low + .25 * separation, high - .25 * separation
    # Require repeat visits to each plateau within actual contiguous windows.
    # Two consecutive samples confirm a level, so a train of isolated spikes
    # cannot establish calibration. Never infer transitions between windows.
    rises = falls = 0
    for samples in windows:
        state = (samples >= upper_limit).astype(np.int8) - (samples <= lower_limit)
        stable = state[1:][(state[1:] != 0) & (state[1:] == state[:-1])]
        transitions = np.diff(stable)
        rises += np.count_nonzero(transitions > 0)
        falls += np.count_nonzero(transitions < 0)
    if min(rises, falls) < 2:
        raise ValueError(unclear)
    return lower_limit, upper_limit
