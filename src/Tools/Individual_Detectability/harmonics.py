"""FullFFT frequency planning and summed-harmonic Z statistics for detectability."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
import math
import re
import statistics
from typing import Sequence

SHEET_Z = "Z Score"
SHEET_FULLSNR = "FullSNR"
SHEET_FULLFFT = "FullFFT Amplitude (uV)"
ELECTRODE_COL = "Electrode"


# Excel frequency columns (expects "1.2000_Hz" style)
_FREQ_COL_RE = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*_Hz\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class FullFftHarmonicPlan:
    harmonic_list: tuple[float, ...]
    harmonic_bins: tuple[int, ...]
    harmonic_columns: tuple[str, ...]
    usecols: tuple[str, ...]
    column_bin_pairs: tuple[tuple[str, int], ...]
    frequency_column_pairs: tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class SummedHarmonicZResult:
    z_sum: float
    p_one_tailed: float
    signal_sum: float
    noise_mean: float
    noise_std: float
    candidate_noise_count: int
    used_noise_count: int


def _normalize_electrode_name(name: str) -> str:
    s = str(name).strip().upper()
    s = s.replace(" ", "").replace(".", "").replace("-", "")
    return s


def _norm_cdf(x):
    """Normal(0,1) CDF via erf (SciPy-free)."""
    import numpy as np

    x_arr = np.asarray(x, dtype=float)
    try:
        erf = np.erf  # type: ignore[attr-defined]
    except AttributeError:
        erf = np.vectorize(math.erf, otypes=[float])
    return 0.5 * (1.0 + erf(x_arr / math.sqrt(2.0)))


def _bh_fdr_reject(pvals, alpha: float):
    """Benjamini–Hochberg FDR reject decisions for p-values."""
    import numpy as np

    p = np.asarray(pvals, dtype=float)
    n = p.size
    if n == 0:
        return np.zeros((0,), dtype=bool)

    order = np.argsort(p)
    ranked = p[order]
    thresh = alpha * (np.arange(1, n + 1) / n)

    passed = ranked <= thresh
    if not np.any(passed):
        return np.zeros((n,), dtype=bool)

    kmax = int(np.max(np.where(passed)[0]))
    cutoff = float(ranked[kmax])
    return p <= cutoff


def _frequency_entries(columns: Sequence[object]) -> list[tuple[int, float, str]]:
    entries: list[tuple[int, float, str]] = []
    for column in columns:
        if column == ELECTRODE_COL or not isinstance(column, str):
            continue
        match = _FREQ_COL_RE.match(column)
        if not match:
            continue
        try:
            freq = float(match.group(1))
        except ValueError:
            continue
        entries.append((len(entries), round(freq, 4), column))
    return entries


def build_fullfft_harmonic_plan(
    columns: Sequence[object],
    harmonics_hz: Sequence[float],
    *,
    window_size: int = 10,
) -> FullFftHarmonicPlan:
    """Build exact FullFFT target/noise-bin read plan for selected harmonics."""

    entries = _frequency_entries(columns)
    by_freq = {freq: (bin_index, column) for bin_index, freq, column in entries}
    by_bin = {bin_index: column for bin_index, _freq, column in entries}

    harmonic_list: list[float] = []
    harmonic_bins: list[int] = []
    harmonic_columns: list[str] = []
    missing: list[str] = []
    for harmonic in harmonics_hz:
        rounded = round(float(harmonic), 4)
        matched = by_freq.get(rounded)
        if matched is None:
            missing.append(f"{rounded:.4f}_Hz")
            continue
        bin_index, column = matched
        harmonic_list.append(rounded)
        harmonic_bins.append(int(bin_index))
        harmonic_columns.append(column)

    if missing:
        raise ValueError(
            f"Missing harmonic column(s) in '{SHEET_FULLFFT}': {', '.join(missing)}"
        )
    if not harmonic_bins:
        raise ValueError("No selected oddball harmonic columns were found in FullFFT.")

    needed_bins: set[int] = set(harmonic_bins)
    for bin_index in harmonic_bins:
        for offset in range(-int(window_size), int(window_size) + 1):
            if -1 <= offset <= 1:
                continue
            neighbor_bin = bin_index + offset
            if neighbor_bin in by_bin:
                needed_bins.add(neighbor_bin)

    usecols = [ELECTRODE_COL]
    for bin_index, _freq, column in entries:
        if bin_index in needed_bins:
            usecols.append(column)

    return FullFftHarmonicPlan(
        harmonic_list=tuple(harmonic_list),
        harmonic_bins=tuple(harmonic_bins),
        harmonic_columns=tuple(harmonic_columns),
        usecols=tuple(usecols),
        column_bin_pairs=tuple(
            (by_bin[bin_index], int(bin_index))
            for bin_index in sorted(needed_bins)
        ),
        frequency_column_pairs=tuple(
            (column, float(frequency)) for _bin, frequency, column in entries
        ),
    )


def require_complete_harmonic_noise_support(
    plan: FullFftHarmonicPlan,
    *,
    window_size: int = 10,
) -> None:
    """Require every locked summed-Z neighbor on the physical frequency grid."""

    window = int(window_size)
    if window < 2:
        raise ValueError(
            "Summed-harmonic noise support requires a window of at least 2 bins."
        )
    ordered_frequencies = tuple(
        float(frequency) for _column, frequency in plan.frequency_column_pairs
    )
    adjacent_differences = tuple(
        right - left
        for left, right in zip(
            ordered_frequencies,
            ordered_frequencies[1:],
            strict=False,
        )
    )
    if (
        len(ordered_frequencies) < 2
        or not math.isclose(
            ordered_frequencies[0],
            0.0,
            rel_tol=0.0,
            abs_tol=0.00011,
        )
        or any(difference <= 0.0 for difference in adjacent_differences)
    ):
        raise ValueError(
            "Managed Individual Detectability requires a strictly increasing, "
            "zero-based FullFFT frequency grid."
        )
    median_difference = float(statistics.median(adjacent_differences))
    ordinary_differences = tuple(
        difference
        for difference in adjacent_differences
        if 0.5 * median_difference <= difference <= 1.5 * median_difference
    )
    if not ordinary_differences:
        raise ValueError(
            "Managed Individual Detectability could not identify the FullFFT "
            "frequency resolution."
        )
    resolution_hz = sum(ordinary_differences) / len(ordinary_differences)
    label_tolerance_hz = min(0.00011, resolution_hz / 4.0)
    planned_columns = {column for column, _bin in plan.column_bin_pairs}
    frequency_by_column = dict(plan.frequency_column_pairs)
    available_frequencies = tuple(plan.frequency_column_pairs)
    finite_grid = all(map(math.isfinite, ordered_frequencies))
    missing: list[str] = []
    for harmonic_hz, target_bin, target_column in zip(
        plan.harmonic_list,
        plan.harmonic_bins,
        plan.harmonic_columns,
        strict=True,
    ):
        target_frequency = frequency_by_column.get(target_column)
        if target_frequency is None or int(target_bin) <= 0:
            missing_offsets = [
                offset
                for offset in range(-window, window + 1)
                if offset not in {-1, 0, 1}
            ]
        else:
            missing_offsets = []
            for offset in range(-window, window + 1):
                if offset in {-1, 0, 1}:
                    continue
                expected_hz = float(target_frequency) + offset * resolution_hz
                candidates = available_frequencies
                if finite_grid:
                    insertion = bisect_left(ordered_frequencies, expected_hz)
                    # The two closest entries on each side suffice to detect ambiguity.
                    candidates = available_frequencies[
                        max(0, insertion - 2):insertion + 2
                    ]
                matching_columns = [
                    column
                    for column, frequency in candidates
                    if math.isclose(
                        float(frequency),
                        expected_hz,
                        rel_tol=0.0,
                        abs_tol=label_tolerance_hz,
                    )
                ]
                if len(matching_columns) != 1 or matching_columns[0] not in planned_columns:
                    missing_offsets.append(offset)
        if missing_offsets:
            missing.append(
                f"{float(harmonic_hz):g} Hz: "
                + ", ".join(f"{offset:+d}" for offset in missing_offsets)
            )
    if missing:
        raise ValueError(
            "Managed Individual Detectability requires complete summed-Z noise "
            "support at offsets -10..-2 and +2..+10 for every target; missing "
            + "; ".join(missing)
            + ". Choose harmonics inside the project spectral eligibility range."
        )


def summed_harmonic_z_from_bin_amplitudes(
    amplitude_by_bin: dict[int, float],
    harmonic_bins: Sequence[int],
    *,
    window_size: int = 10,
    min_bins: int = 4,
) -> SummedHarmonicZResult:
    """Compute David/Rossion-style summed-harmonic Z from one amplitude spectrum."""
    import numpy as np

    target_values: list[float] = []
    for bin_index in harmonic_bins:
        value = float(amplitude_by_bin.get(int(bin_index), np.nan))
        if not np.isfinite(value):
            return SummedHarmonicZResult(np.nan, np.nan, np.nan, np.nan, np.nan, 0, 0)
        target_values.append(value)
    signal_sum = float(np.sum(target_values))

    summed_noise: list[float] = []
    for offset in range(-int(window_size), int(window_size) + 1):
        if -1 <= offset <= 1:
            continue
        offset_values: list[float] = []
        for bin_index in harmonic_bins:
            value = float(amplitude_by_bin.get(int(bin_index) + offset, np.nan))
            if not np.isfinite(value):
                break
            offset_values.append(value)
        else:
            summed_noise.append(float(np.sum(offset_values)))

    candidate_count = len(summed_noise)
    if candidate_count < int(min_bins):
        return SummedHarmonicZResult(np.nan, np.nan, signal_sum, np.nan, np.nan, candidate_count, 0)

    noise_values = np.asarray(summed_noise, dtype=float)
    if noise_values.size > 2:
        max_idx = int(noise_values.argmax())
        min_idx = int(noise_values.argmin())
        keep = np.ones(noise_values.shape[0], dtype=bool)
        keep[max_idx] = False
        keep[min_idx] = False
        noise_values = noise_values[keep]
    if noise_values.size == 0:
        return SummedHarmonicZResult(np.nan, np.nan, signal_sum, np.nan, np.nan, candidate_count, 0)

    noise_mean = float(noise_values.mean())
    noise_std = float(noise_values.std(ddof=0))
    z_sum = (signal_sum - noise_mean) / noise_std if noise_std > 1e-12 else np.nan
    z_sum = float(z_sum) if np.isfinite(z_sum) else np.nan
    p_one = float(1.0 - _norm_cdf(np.asarray([z_sum], dtype=float))[0]) if np.isfinite(z_sum) else np.nan
    return SummedHarmonicZResult(
        z_sum=z_sum,
        p_one_tailed=p_one,
        signal_sum=signal_sum,
        noise_mean=noise_mean,
        noise_std=noise_std,
        candidate_noise_count=candidate_count,
        used_noise_count=int(noise_values.size),
    )


def electrode_summed_z_from_fullfft_frame(
    frame,
    plan: FullFftHarmonicPlan,
):
    """Return electrode-level summed-harmonic Z values from a FullFFT sheet."""
    import numpy as np
    import pandas as pd

    bin_by_column = {
        column: bin_index
        for column, bin_index in plan.column_bin_pairs
        if column in frame.columns
    }
    rows: list[dict[str, object]] = []
    for _index, row in frame.iterrows():
        amplitude_by_bin: dict[int, float] = {}
        for column, bin_index in bin_by_column.items():
            value = pd.to_numeric(pd.Series([row.get(column)]), errors="coerce").iloc[0]
            if np.isfinite(value):
                amplitude_by_bin[int(bin_index)] = float(value)
        result = summed_harmonic_z_from_bin_amplitudes(amplitude_by_bin, plan.harmonic_bins)
        rows.append(
            {
                "electrode": str(row[ELECTRODE_COL]),
                "z_sum": result.z_sum,
                "p_one_tailed": result.p_one_tailed,
                "signal_sum_uv": result.signal_sum,
                "noise_mean_uv": result.noise_mean,
                "noise_std_uv": result.noise_std,
                "candidate_noise_count": result.candidate_noise_count,
                "used_noise_count": result.used_noise_count,
            }
        )
    return pd.DataFrame(rows)


def roi_summed_z_from_fullfft_frame(
    frame,
    plan: FullFftHarmonicPlan,
    roi_electrodes: Sequence[str],
) -> dict[str, object]:
    """Average FullFFT amplitudes across ROI electrodes, then compute summed Z."""
    import numpy as np
    import pandas as pd

    wanted = {_normalize_electrode_name(electrode) for electrode in roi_electrodes}
    source = frame.copy()
    source["_normalized_electrode"] = source[ELECTRODE_COL].map(_normalize_electrode_name)
    subset = source.loc[source["_normalized_electrode"].isin(wanted)].copy()
    present = set(subset["_normalized_electrode"].astype(str))
    missing = tuple(sorted(electrode for electrode in wanted if electrode not in present))
    if subset.empty:
        return {
            "z_sum": np.nan,
            "p_one_tailed": np.nan,
            "signal_sum_uv": np.nan,
            "noise_mean_uv": np.nan,
            "noise_std_uv": np.nan,
            "valid_electrode_count": 0,
            "missing_electrodes": ", ".join(missing),
            "candidate_noise_count": 0,
            "used_noise_count": 0,
        }

    bin_by_column = {
        column: bin_index
        for column, bin_index in plan.column_bin_pairs
        if column in frame.columns
    }
    amplitude_by_bin: dict[int, float] = {}
    for column, bin_index in bin_by_column.items():
        values = pd.to_numeric(subset[column], errors="coerce").replace([np.inf, -np.inf], np.nan)
        if values.notna().any():
            amplitude_by_bin[int(bin_index)] = float(values.mean(skipna=True))
    result = summed_harmonic_z_from_bin_amplitudes(amplitude_by_bin, plan.harmonic_bins)
    return {
        "z_sum": result.z_sum,
        "p_one_tailed": result.p_one_tailed,
        "signal_sum_uv": result.signal_sum,
        "noise_mean_uv": result.noise_mean,
        "noise_std_uv": result.noise_std,
        "valid_electrode_count": int(subset[ELECTRODE_COL].nunique()),
        "missing_electrodes": ", ".join(missing),
        "candidate_noise_count": result.candidate_noise_count,
        "used_noise_count": result.used_noise_count,
    }
