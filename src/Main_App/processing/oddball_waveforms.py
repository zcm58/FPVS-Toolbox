"""Signed oddball epochs on the processed EEG grid; all amplitudes here are volts."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
import json
from math import ceil

import numpy as np

from Main_App.processing.marker_integrity import marker_integer
from Main_App.projects.frequency_protocol import enumerate_exact_harmonics


WEIGHTS = ("Participant mean", "All epochs pooled", "Equal runs (S11)")


@dataclass(frozen=True)
class EpochOptions:
    start_ms: float = -125
    stop_ms: float = 700
    baseline: bool = False
    cutoff: float = 0
    s11: bool = False
    baseline_limits_ms: tuple[float, float] | None = None
    one_cycle: bool = False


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
        or not np.isfinite([rate, source_rate, float(base), float(oddball),
                            options.start_ms, options.stop_ms, options.cutoff]).all()
    ):
        raise ValueError("Invalid signal, timing or filter settings.")
    if min(rate, source_rate, base, oddball) <= 0 or options.cutoff < 0:
        raise ValueError("Sampling and stimulation rates must be positive.")
    if not options.start_ms <= 0 < options.stop_ms:
        raise ValueError("The epoch window must include 0 ms.")
    fs, base, oddball = (Fraction(str(hz)) for hz in (rate, base, oddball))
    lo, hi = (ceil(Fraction(str(ms)) * fs / 1000) for ms in (options.start_ms, options.stop_ms))
    if options.one_cycle:
        if options.start_ms != 0:
            raise ValueError("A single oddball cycle starts at the marker.")
        hi = ceil(fs / oddball)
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
        first, last = (ceil(Fraction(str(ms)) * fs / 1000) - lo for ms in (left, right))
        if first == last:
            raise ValueError("No pre-marker sample falls in the baseline interval.")
        baseline_slice = slice(first, last)
    if options.s11 and not (
        (fs, base, oddball) == (256, 6, Fraction(6, 5))
        and np.allclose([highpass, lowpass], [0.1, 50], atol=1e-7, rtol=0)
        and len(y) == 30720
        and (lo, hi, options.cutoff, options.baseline, baseline_slice) == (-32, 180, 48, True, slice(0, 32))
    ):
        raise ValueError("S11 requires its 120 s run, rates, filters, baseline and window.")
    removed = ()
    unusable_run = ""
    if options.cutoff:
        if not (np.isfinite([lowpass, highpass]).all() and Fraction(str(options.cutoff)) >= base
                and options.cutoff <= lowpass and options.cutoff < rate / 2):
            raise ValueError("Choose a base cutoff inside the passband and below Nyquist.")
        if gaps:
            unusable_run = "gap in base-removal run"
        elif not np.isfinite(y).all():
            unusable_run = "nonfinite base-removal run"
        step = base * len(y) / fs
        if float(base) < highpass or step.denominator != 1:
            raise ValueError("Base components must occupy exact in-band Fourier bins.")
        if not unusable_run:
            removed = enumerate_exact_harmonics(base, options.cutoff)
            spec = np.fft.rfft(y)
            spec[: (len(removed) + 1) * step.numerator : step.numerator] = 0
            y = np.fft.irfft(spec, n=len(y))
    total = np.zeros(len(offsets))
    ratio = fs / Fraction(str(source_rate))
    seen = set()
    counts = Counter()
    events = []
    for sample in sorted({marker_integer(m, "Oddball sample") for m in markers}):
        pos = (sample - source_origin) * ratio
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
        events.append((sample, target, float(round(pos) - pos) * 1000 / rate, reason))
    return (
        offsets * (1000 / rate),
        total,
        counts["accepted"],
        {
            "events": events,
            "observed": len(markers),
            "duplicates": len(markers) - len(seen),
            "counts": dict(counts),
            "removed_hz": [float(f) for f in removed],
            "shared_hz": [float(f) for f in removed if (f / oddball).denominator == 1],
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
