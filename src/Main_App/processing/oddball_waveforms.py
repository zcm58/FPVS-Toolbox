"""Signed oddball epochs on the processed EEG grid; all amplitudes here are volts."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
import json
from math import ceil

import numpy as np


WEIGHTS = ("Participant mean", "All epochs pooled", "Equal runs (S11)")


@dataclass(frozen=True)
class EpochOptions:
    start_ms: float = -50
    stop_ms: float = 600
    baseline: bool = False
    cutoff: float = 0
    s11: bool = False
    baseline_limits_ms: tuple[float, float] | None = None
    s11_short_baseline: bool = False


@dataclass
class RunTrace:
    group: str
    participant: str
    session: str
    recording: str
    condition: str
    run: str
    roi: str
    times: np.ndarray
    total: np.ndarray
    count: int
    evidence: dict


def epoch_sum(
    signal,
    markers,
    *,
    source_origin,
    source_rate,
    rate,
    target_start,
    target_origin,
    base,
    oddball,
    lowpass,
    highpass,
    options,
    gaps=(),
):
    """Reduce one ROI/run. Marker samples are absolute, target_start is absolute."""
    y = np.asarray(signal, dtype=np.float64)
    if (
        y.ndim != 1
        or not len(y)
        or not np.isfinite([rate, source_rate, base, oddball, options.start_ms, options.stop_ms, options.cutoff]).all()
    ):
        raise ValueError("Invalid signal, timing or filter settings.")
    if min(rate, source_rate, base, oddball) <= 0 or options.cutoff < 0:
        raise ValueError("Sampling and stimulation rates must be positive.")
    if not options.start_ms <= 0 < options.stop_ms:
        raise ValueError("The epoch window must include 0 ms.")
    lo, hi = (ceil(Fraction(str(ms)) * Fraction(str(rate)) / 1000) for ms in (options.start_ms, options.stop_ms))
    if hi - lo > len(y):
        raise ValueError("The epoch window exceeds the run duration.")
    offsets = np.arange(lo, hi)
    if options.baseline and lo == 0:
        raise ValueError("Select a window with pre-marker samples for baseline correction.")
    baseline_slice = slice(0, -lo)
    if options.baseline_limits_ms is not None:
        left, right = options.baseline_limits_ms
        if not options.baseline or not options.start_ms <= left < right <= 0:
            raise ValueError("The baseline must lie inside the epoch and end by 0 ms.")
        first, last = (ceil(Fraction(str(ms)) * Fraction(str(rate)) / 1000) - lo for ms in (left, right))
        if first == last:
            raise ValueError("No pre-marker sample falls in the baseline interval.")
        baseline_slice = slice(first, last)
    if options.s11 or options.s11_short_baseline:
        if options.s11 and options.s11_short_baseline:
            raise ValueError("Choose either the archived S11 window or the 100 ms baseline.")
        first_sample = -25 if options.s11_short_baseline else -32
        if not (
            np.allclose([rate, base, oddball, highpass, lowpass], [256, 6, 1.2, 0.1, 50], atol=1e-7, rtol=0)
            and len(y) == 30720
            and (lo, hi, options.cutoff, options.baseline, baseline_slice)
            == (first_sample, 180, 48, True, slice(0, -first_sample))
        ):
            raise ValueError("S11 requires its 120 s run, rates, filters, baseline and window.")
    removed = []
    unusable_run = ""
    if options.cutoff:
        if not base <= options.cutoff <= lowpass or options.cutoff >= rate / 2:
            raise ValueError("Choose a base cutoff inside the passband and below Nyquist.")
        if gaps:
            unusable_run = "gap in base-removal run"
        elif not np.isfinite(y).all():
            unusable_run = "nonfinite base-removal run"
        bins = [0]
        # Include an exact authored upper endpoint such as 19.2 / 6.4.
        base_hz = Fraction(str(base))
        last = Fraction(str(options.cutoff)) // base_hz
        for k in range(1, last + 1):
            freq = float(k * base_hz)
            index = freq * len(y) / rate
            if freq < highpass or abs(index - round(index)) > 1e-9:
                raise ValueError("Base components must occupy exact in-band Fourier bins.")
            bins.append(round(index))
            removed.append(freq)
        if not unusable_run:
            spec = np.fft.rfft(y)
            spec[bins] = 0
            y = np.fft.irfft(spec, n=len(y))
        else:
            removed.clear()
    total = np.zeros(len(offsets))
    ratio = Fraction(str(rate)) / Fraction(str(source_rate))
    seen = set()
    counts = Counter()
    events = []
    for sample in sorted(set(markers)):
        pos = (int(sample) - source_origin) * ratio
        target = target_origin + round(pos)
        if target in seen:
            raise ValueError("Distinct recorded markers collide on the processed sample grid.")
        seen.add(target)
        start = target - target_start + lo
        stop = target - target_start + hi
        if start < 0 or stop > len(y):
            reason = "edge"
        elif unusable_run:
            reason = unusable_run
        elif any(start < end and stop > begin for begin, end in gaps):
            reason = "gap"
        else:
            epoch = y[start:stop]
            reason = "accepted" if np.isfinite(epoch).all() else "nonfinite"
            if reason == "accepted":
                total += epoch - epoch[baseline_slice].mean() if options.baseline else epoch
        counts[reason] += 1
        events.append((int(sample), target, float(round(pos) - pos) * 1000 / rate, reason))
    return (
        offsets * (1000 / rate),
        total,
        counts["accepted"],
        {
            "events": events,
            "observed": len(markers),
            "duplicates": len(markers) - len(seen),
            "counts": dict(counts),
            "removed_hz": removed,
            "shared_hz": [f for f in removed if np.isclose(f / oddball, round(f / oddball))],
        },
    )


def summarize(runs, weighting, paired=False, conditions=()):
    """Return participant and group rows with their actual contributing counts."""
    if weighting not in WEIGHTS or not runs:
        raise ValueError("Select a weighting and at least one run.")
    cells = defaultdict(list)
    scientific_keys = ("processed_rate", "highpass", "lowpass", "reference", "methods", "base_hz", "oddball_hz")
    signatures = {json.dumps([r.evidence.get(k) for k in scientific_keys], sort_keys=True) for r in runs}
    if len(signatures) != 1:
        raise ValueError("Selected recordings have incompatible rates, reference or processing methods.")
    for run in runs:
        if not np.array_equal(run.times, runs[0].times):
            raise ValueError("Selected recordings have incompatible processed time grids.")
        if run.count:
            cells[run.group, run.roi, run.condition, run.participant].append(run)
    required = set(conditions) or {run.condition for run in runs}
    participants = {}
    groups = defaultdict(list)
    for key, values in sorted(cells.items()):
        group, roi, condition, participant = key
        if paired and any((group, roi, c, participant) not in cells for c in required):
            continue
        count = sum(v.count for v in values)
        if weighting == WEIGHTS[2]:
            trace = np.mean([v.total / v.count for v in values], axis=0)
        else:
            trace = sum(v.total for v in values) / count
        participants[key] = (trace, count, len(values))
        groups[key[:3]].append((trace, count, len(values)))
    curves = {}
    for key, values in groups.items():
        traces, counts, nruns = zip(*values)
        pooled = weighting == WEIGHTS[1]
        mean = np.average(traces, axis=0, weights=counts if pooled else None)
        sem = None if pooled or len(values) < 2 else np.std(traces, axis=0, ddof=1) / np.sqrt(len(values))
        curves[key] = (mean, sem, len(values), sum(counts), sum(nruns))
    if not curves:
        raise ValueError("No complete epochs remain for the selected cohort.")
    return participants, curves
