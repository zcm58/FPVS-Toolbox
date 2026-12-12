"""Descriptive native trigger and prepared boundary evidence for retained FFT spans."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np


def window_diagnostics(
    samples: np.ndarray, *, channel_names: Sequence[str], scalp_names: Sequence[str],
    condition: str, evidence: Mapping[str, Any], source_hz: float, nominal_hz: float,
) -> dict[str, object]:
    """Report the retained train, without modifying the crop or inferring missing triggers.

    Positive drift means that the last marker was later than the declared grid.
    Only the first and last prepared samples are read. A large value warrants
    checking the adjacent raw data, not an automatic artifact decision.
    """
    markers = evidence["retained_marker_samples"]
    result: dict[str, object] = {
        "condition": condition, "run": int(evidence["repetition_index"]) + 1,
        "markers": len(markers), "nominal_hz": nominal_hz,
        "observed_hz": None, "drift_cycles": None, "max_abs_drift_cycles": None,
    }
    if len(markers) > 1 and markers[-1] > markers[0]:
        offsets = np.asarray(markers, dtype=np.int64) - int(markers[0])
        phase = (offsets / source_hz) * nominal_hz - np.arange(len(markers))
        result.update(
            observed_hz=float((len(markers) - 1) * source_hz / offsets[-1]),
            drift_cycles=float(phase[-1]),
            max_abs_drift_cycles=float(np.max(np.abs(phase))),
        )
    # Exclude Status and reference leads even when they have much larger values.
    scalp = {ch.casefold() for ch in scalp_names}
    picks = [i for i, ch in enumerate(channel_names) if ch.casefold() in scalp]
    if picks:
        for label, index in (("first", 0), ("last", -1)):
            values = np.abs(samples[picks, index])
            if np.isfinite(values).all():
                peak = int(np.argmax(values))
                result[label + "_channel"] = channel_names[picks[peak]]
                result[label + "_abs_uv"] = float(values[peak]) * 1e6
    return result
