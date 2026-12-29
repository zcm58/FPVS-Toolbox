"""Hysteretic photodiode transitions and conservative native-clock marker comparisons."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction
import math
from numbers import Integral, Real
from typing import Literal

import numpy as np


def _sample(value: int, name: str) -> int:
    if not isinstance(value, Integral) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer.")
    return int(value)


def _ordered(samples: Iterable[int], name: str, *, allow_duplicates: bool = False) -> list[int]:
    result = []
    for value in samples:
        sample = _sample(value, name)
        if result and (sample < result[-1] or (sample == result[-1] and not allow_duplicates)):
            raise ValueError(f"{name} are out of order or duplicated.")
        result.append(sample)
    return result


def _finite(value: Real, name: str) -> float:
    if not isinstance(value, Real) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
    return float(value)


def detect_edges(
    chunks: Iterable[np.ndarray], *, low: float, high: float, polarity: str = "rising",
    first_sample: int = 0, break_samples: Iterable[int] = (), max_edges: int = 1_000_000,
) -> tuple[int, ...]:
    """Return first samples at the active threshold after observing the opposite threshold.

    Both thresholds are inclusive. Samples between them hold the previous state.
    Breaks are absolute first samples of new segments. Nonfinite input fails the
    whole analysis because marker latency cannot be verified through a dropout.
    """
    low, high = _finite(low, "Low threshold"), _finite(high, "High threshold")
    if low >= high or polarity not in ("rising", "falling"):
        raise ValueError("Use low < high and choose rising or falling polarity.")
    offset = _sample(first_sample, "First sample")
    limit = _sample(max_edges, "Edge limit")
    breaks = _ordered(break_samples, "Break samples")
    if breaks and breaks[0] < offset:
        raise ValueError("Break sample precedes this signal.")
    edges: list[int] = []
    break_index = 0
    armed = False
    for chunk in chunks:
        if np.ma.isMaskedArray(chunk):
            raise ValueError("Photodiode chunks cannot contain masked data.")
        signal = np.asarray(chunk)
        if signal.ndim != 1 or signal.dtype.kind not in "fiu":
            raise ValueError("Photodiode chunks must be one-dimensional real numeric data.")
        start = 0
        while start < len(signal):
            if break_index < len(breaks) and breaks[break_index] == offset:
                armed = False
                break_index += 1
            count = min(65_536, len(signal) - start)
            if break_index < len(breaks):
                count = min(count, breaks[break_index] - offset)
            block = signal[start:start + count]
            if not np.isfinite(block).all():
                raise ValueError("Photodiode signal contains nonfinite samples.")
            # Only threshold observations can change state; ignore the middle band.
            observed = np.flatnonzero((block <= low) | (block >= high))
            if observed.size:
                active = block[observed] >= high if polarity == "rising" else block[observed] <= low
                crossing = active.copy()
                crossing[0] &= armed
                crossing[1:] &= ~active[:-1]
                indices = observed[crossing]
                if len(edges) + indices.size > limit:
                    raise ValueError("Too many photodiode edges. Review the channel and thresholds.")
                edges.extend(offset + int(index) for index in indices)
                armed = not bool(active[-1])
            start += count
            offset += count
    if offset == first_sample or break_index != len(breaks):
        raise ValueError("Empty photodiode signal or break outside the signal.")
    return tuple(edges)


@dataclass(frozen=True)
class PhotodiodeMatch:
    marker_sample: int
    status: Literal["matched", "missing", "ambiguous"]
    candidate_count: int
    edge_sample: int | None
    latency_ms: float | None


def match_edges(
    marker_samples: Iterable[int], edge_samples: Iterable[int], *, sfreq: float | Fraction,
    min_delay_ms: float, max_delay_ms: float, break_samples: Iterable[int] = (),
) -> tuple[PhotodiodeMatch, ...]:
    """Match only when the marker and the edge are each other's sole candidate.

    The signed, inclusive window is relative to the marker. Equal-sample marker
    occurrences retain their identity and cannot claim the same transition.
    """
    rate = _finite(sfreq, "Sampling frequency")
    minimum = _finite(min_delay_ms, "Minimum delay")
    maximum = _finite(max_delay_ms, "Maximum delay")
    if rate <= 0 or minimum > maximum:
        raise ValueError("Use a positive sampling frequency and an ordered delay window.")
    samples_per_ms = (sfreq if isinstance(sfreq, Fraction) else Fraction(str(rate))) / 1000

    def latency_ms(offset: int) -> float:
        return offset * samples_per_ms.denominator / samples_per_ms.numerator

    def sample_limit(bound: float, *, lower: bool) -> int:
        position = Fraction(str(bound)) * samples_per_ms
        nearest = round(position)
        # A recurring delay can only be supplied to this API as a rounded float.
        if latency_ms(nearest) == bound:
            return nearest
        return math.ceil(position) if lower else math.floor(position)

    low = sample_limit(minimum, lower=True)
    high = sample_limit(maximum, lower=False)
    markers = _ordered(marker_samples, "Marker samples", allow_duplicates=True)
    edges = _ordered(edge_samples, "Edge samples")
    breaks = _ordered(break_samples, "Break samples")
    matches = []
    for marker in markers:
        segment = bisect_right(breaks, marker)
        first = breaks[segment - 1] if segment else 0
        last = breaks[segment] - 1 if segment < len(breaks) else None
        lower = max(first, marker + low)
        upper = marker + high if last is None else min(last, marker + high)
        begin = bisect_left(edges, lower)
        count = bisect_right(edges, upper, lo=begin) - begin
        if count == 1:
            edge = edges[begin]
            # An edge in overlapping windows is ambiguous even when one marker
            # has another possible edge. Never resolve conflicts by array order.
            owner_min = max(first, edge - high)
            owner_max = edge - low if last is None else min(last, edge - low)
            owners = bisect_right(markers, owner_max) - bisect_left(markers, owner_min)
            if owners == 1:
                matches.append(PhotodiodeMatch(marker, "matched", 1, edge, latency_ms(edge - marker)))
                continue
        matches.append(PhotodiodeMatch(marker, "ambiguous" if count else "missing", count, None, None))
    return tuple(matches)
