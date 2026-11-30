"""Post-processing spectral QC helpers for SNR plot generation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import math
from pathlib import Path
from typing import List, Mapping, Sequence

import numpy as np
import pandas as pd

from Main_App.io.spectral_workbook import XlsxWorkbookReadSession, read_spectral_window

FULLFFT_SHEET_NAME = "FullFFT Amplitude (uV)"
SPECTRAL_QC_METHOD_VERSION = "snr_unexpected_peak_qc_v1"

_EPSILON = 1e-12


@dataclass(frozen=True)
class SpectralQcThresholds:
    """Conservative defaults for report-only spectral artifact flagging."""

    min_subjects: int = 3
    snr_threshold: float = 3.0
    min_fft_uv: float = 2.0
    fold_threshold: float = 8.0
    robust_z_threshold: float = 6.0
    expected_frequency_tolerance_hz: float = 0.015


@dataclass(frozen=True)
class SpectralQcRecord:
    """One electrode-frequency outlier flagged by spectral QC."""

    condition: str
    pid: str
    electrode: str
    frequency_hz: float
    reason: str
    snr_value: float
    fft_amplitude_uv: float
    group_median_fft_uv: float
    robust_z: float
    fold_over_median: float
    source_workbook: str


@dataclass(frozen=True)
class SpectralQcResult:
    """Summary returned after report-only spectral QC flagging."""

    records: tuple[SpectralQcRecord, ...]
    report_path: Path | None
    checked_cells: int
    flagged_cells: int


def summarize_spectral_qc_records(
    records: Sequence[SpectralQcRecord],
) -> list[dict[str, object]]:
    """Summarize flagged electrode-frequency rows for GUI reporting."""

    grouped: dict[tuple[str, str, str], dict[str, object]] = {}
    for record in records:
        key = (record.condition, record.pid, record.electrode)
        entry = grouped.setdefault(
            key,
            {
                "condition": record.condition,
                "pid": record.pid,
                "electrode": record.electrode,
                "flag_count": 0,
                "min_frequency_hz": record.frequency_hz,
                "max_frequency_hz": record.frequency_hz,
                "max_fft_amplitude_uv": record.fft_amplitude_uv,
                "max_snr": record.snr_value,
                "source_workbook": record.source_workbook,
            },
        )
        entry["flag_count"] = int(entry["flag_count"]) + 1
        entry["min_frequency_hz"] = min(
            float(entry["min_frequency_hz"]),
            record.frequency_hz,
        )
        entry["max_frequency_hz"] = max(
            float(entry["max_frequency_hz"]),
            record.frequency_hz,
        )
        entry["max_fft_amplitude_uv"] = max(
            float(entry["max_fft_amplitude_uv"]),
            record.fft_amplitude_uv,
        )
        entry["max_snr"] = max(float(entry["max_snr"]), record.snr_value)

    return sorted(
        grouped.values(),
        key=lambda item: (
            -int(item["flag_count"]),
            str(item["condition"]),
            str(item["pid"]),
            str(item["electrode"]),
        ),
    )


def read_full_fft_sheet_read_only(
    excel_path: Path,
    *,
    x_min: float,
    x_max: float,
    timing_details: dict[str, float] | None = None,
    included_electrodes_upper: set[str] | None = None,
    workbook_session: XlsxWorkbookReadSession | None = None,
) -> tuple[pd.DataFrame, List[float], List[str]]:
    """Read selected FullFFT columns without using Pandas' Excel engine."""

    return read_spectral_window(
        excel_path, sheet_name=FULLFFT_SHEET_NAME, x_min=x_min, x_max=x_max,
        timing_details=timing_details, included_electrodes_upper=included_electrodes_upper,
        workbook_session=workbook_session,
    )


def electrode_snr_data(
    df: pd.DataFrame,
    snr_cols: Sequence[str],
) -> dict[str, list[float]]:
    """Return SNR rows keyed by uppercase electrode name."""

    if df.empty or not snr_cols:
        return {}
    data: dict[str, list[float]] = {}
    for _, row in df.iterrows():
        electrode = str(row.get("Electrode") or "").strip().upper()
        if not electrode:
            continue
        if electrode in data:
            raise ValueError(f"FullSNR contains duplicate electrode rows for {electrode}.")
        data[electrode] = [
            float(value) if pd.notna(value) else math.nan
            for value in row[list(snr_cols)].tolist()
        ]
    return data


def interpolate_fullfft_electrode_data(
    df: pd.DataFrame,
    fft_freqs: Sequence[float],
    fft_cols: Sequence[str],
    target_freqs: Sequence[float],
    *,
    electrodes_upper: set[str] | None = None,
) -> dict[str, list[float]]:
    """Return electrode-level FullFFT amplitudes interpolated onto SNR grid."""

    if df.empty or not fft_freqs or not fft_cols or not target_freqs:
        return {}

    source_freqs = np.asarray(list(fft_freqs), dtype=float)
    if len(set(fft_freqs)) != len(fft_freqs):
        raise ValueError("FullFFT contains duplicate frequency bins.")
    target = np.asarray(list(target_freqs), dtype=float)
    data: dict[str, list[float]] = {}
    for _, row in df.iterrows():
        electrode = str(row.get("Electrode") or "").strip().upper()
        if not electrode:
            continue
        if electrodes_upper is not None and electrode not in electrodes_upper:
            continue
        if electrode in data:
            raise ValueError(f"FullFFT contains duplicate electrode rows for {electrode}.")
        values = row[list(fft_cols)].to_numpy(dtype=float, copy=True)
        data[electrode] = np.interp(target, source_freqs, values).tolist()
    return data


def is_expected_frequency(
    freq: float,
    *,
    oddball_freq: float,
    base_freq: float,
    tolerance_hz: float,
) -> bool:
    """Return True for expected FPVS oddball/base harmonics."""

    if not math.isfinite(freq) or freq <= 0:
        return False
    for fundamental in (oddball_freq, base_freq):
        if not math.isfinite(fundamental) or fundamental <= 0:
            continue
        nearest = round(freq / fundamental)
        if nearest >= 1 and abs(freq - (nearest * fundamental)) <= tolerance_hz:
            return True
    return False


def _robust_stats(values: np.ndarray) -> tuple[float, float]:
    median = float(np.nanmedian(values))
    mad = float(np.nanmedian(np.abs(values - median)))
    return median, 1.4826 * mad


def _should_flag(
    *,
    snr_value: float,
    fft_value: float,
    median: float,
    robust_scale: float,
    thresholds: SpectralQcThresholds,
) -> tuple[bool, float, float]:
    fold = fft_value / max(abs(median), _EPSILON)
    if robust_scale > _EPSILON:
        robust_z = (fft_value - median) / robust_scale
    else:
        robust_z = math.inf if fft_value > median else 0.0
    should_flag = (
        math.isfinite(snr_value)
        and snr_value >= thresholds.snr_threshold
        and math.isfinite(fft_value)
        and fft_value >= thresholds.min_fft_uv
        and fold >= thresholds.fold_threshold
        and robust_z >= thresholds.robust_z_threshold
    )
    return should_flag, float(robust_z), float(fold)


def flag_spectral_qc_electrode_outliers(
    *,
    condition: str,
    freqs: Sequence[float],
    subject_snr_data: Mapping[str, Mapping[str, Sequence[float]]],
    subject_fft_data: Mapping[str, Mapping[str, Sequence[float]]],
    source_workbooks: Mapping[str, str],
    oddball_freq: float,
    base_freq: float,
    thresholds: SpectralQcThresholds,
    cancellation_checkpoint: Callable[[], bool] | None = None,
) -> SpectralQcResult:
    """Flag suspicious off-harmonic electrode peaks without mutating plot data."""

    records: list[SpectralQcRecord] = []
    checked_cells = 0
    expected_frequencies: list[bool] = []
    electrode_names = sorted(
        {
            electrode
            for electrode_values in subject_fft_data.values()
            for electrode in electrode_values
        }
    )

    for electrode in electrode_names:
        if cancellation_checkpoint is not None and cancellation_checkpoint():
            break
        participant_series = []
        for pid, snr_electrodes in subject_snr_data.items():
            fft_electrodes = subject_fft_data.get(pid, {})
            if electrode in snr_electrodes and electrode in fft_electrodes:
                participant_series.append((pid, fft_electrodes[electrode], snr_electrodes[electrode]))
        if len(participant_series) < thresholds.min_subjects:
            continue

        for freq_index, freq in enumerate(freqs):
            if cancellation_checkpoint is not None and cancellation_checkpoint():
                return SpectralQcResult(
                    records=tuple(records),
                    report_path=None,
                    checked_cells=checked_cells,
                    flagged_cells=len(records),
                )
            # The harmonic rule is shared across electrodes. Evaluate bins in
            # their original order so cancellation stops at the same boundary.
            if freq_index == len(expected_frequencies):
                expected_frequencies.append(is_expected_frequency(
                    float(freq),
                    oddball_freq=oddball_freq,
                    base_freq=base_freq,
                    tolerance_hz=thresholds.expected_frequency_tolerance_hz,
                ))
            if expected_frequencies[freq_index]:
                continue

            fft_pairs: list[tuple[str, float, Sequence[float]]] = []
            for pid, fft_values, snr_values in participant_series:
                if freq_index >= len(fft_values):
                    continue
                value = float(fft_values[freq_index])
                if math.isfinite(value):
                    fft_pairs.append((pid, value, snr_values))
            if len(fft_pairs) < thresholds.min_subjects:
                continue

            fft_array = np.asarray([value for _, value, _ in fft_pairs], dtype=float)
            median, robust_scale = _robust_stats(fft_array)

            for pid, fft_value, snr_values in fft_pairs:
                if freq_index >= len(snr_values):
                    continue
                snr_value = float(snr_values[freq_index])
                if not math.isfinite(snr_value):
                    continue
                checked_cells += 1
                should_flag, robust_z, fold = _should_flag(
                    snr_value=snr_value,
                    fft_value=fft_value,
                    median=median,
                    robust_scale=robust_scale,
                    thresholds=thresholds,
                )
                if not should_flag:
                    continue

                records.append(
                    SpectralQcRecord(
                        condition=condition,
                        pid=pid,
                        electrode=electrode,
                        frequency_hz=float(freq),
                        reason="off_harmonic_fft_snr_outlier",
                        snr_value=snr_value,
                        fft_amplitude_uv=fft_value,
                        group_median_fft_uv=median,
                        robust_z=robust_z,
                        fold_over_median=fold,
                        source_workbook=source_workbooks.get(pid, ""),
                    )
                )

    return SpectralQcResult(
        records=tuple(records),
        report_path=None,
        checked_cells=checked_cells,
        flagged_cells=len(records),
    )
