# full_snr.py
# -*- coding: utf-8 -*-
"""Utility for computing full-spectrum SNR values.

This module mirrors the FFT and SNR logic from :mod:`Main_App.post_process`
but exposes a helper that computes the Signal-to-Noise Ratio for **all** FFT
bins using a sliding-window estimate of the noise floor.

The resulting values can be saved to Excel alongside other metrics.
"""

from __future__ import annotations

from math import fsum
from typing import Sequence

import numpy as np
import pandas as pd

from Main_App.processing.amplitude_spectrum import undoubled_amplitudes

__all__ = [
    "compute_full_snr_df",
    "compute_full_snr",
    "compute_full_snr_from_amplitudes",
    "compute_full_snr_prefix_from_amplitudes",
]


_SNR_BATCH_VALUES = 16 * 1024


def _fft_amplitudes(data_uv: np.ndarray) -> np.ndarray:
    amplitudes = undoubled_amplitudes(data_uv)
    amplitudes *= 2
    return amplitudes


def _compute_snr_matrix_for_amplitudes(
    amplitudes: np.ndarray,
    window_size: int = 10,
) -> np.ndarray:
    """Return full-spectrum SNR using the shared +/-bin noise rule."""
    amplitudes = np.asarray(amplitudes, dtype=float)
    num_channels, num_bins = amplitudes.shape
    # Keep whole frequency rows and the original offset order. All channels
    # share the same edge windows and retained neighbor counts.
    counts = np.zeros(num_bins, dtype=np.intp)
    windows = []
    for offset in range(-window_size, window_size + 1):
        if abs(offset) <= 1 or abs(offset) >= num_bins:
            continue
        if offset < 0:
            source = slice(0, num_bins + offset)
            dest = slice(-offset, num_bins)
        else:
            source = slice(offset, num_bins)
            dest = slice(0, num_bins - offset)
        windows.append((source, dest))
        counts[dest] += 1

    result = np.zeros_like(amplitudes)
    rows = max(1, _SNR_BATCH_VALUES // max(1, num_bins))
    enough_bins = counts >= 4
    retained_counts = counts - 2
    for start in range(0, num_channels, rows):
        batch = slice(start, start + rows)
        _snr_batch(amplitudes[batch], result[batch], windows, enough_bins, retained_counts, window_size)
    return result


def _snr_batch(
    amplitudes: np.ndarray, result: np.ndarray, windows: list[tuple[slice, slice]],
    enough_bins: np.ndarray, retained_counts: np.ndarray, window_size: int,
) -> None:
    num_bins = amplitudes.shape[1]
    noise_sum = np.zeros(amplitudes.shape)
    noise_min = np.full(amplitudes.shape, np.inf)
    noise_max = np.full(amplitudes.shape, -np.inf)
    for indices, dest in windows:
        source = amplitudes[:, indices]
        noise_sum[:, dest] += source
        min_slice = noise_min[:, dest]
        max_slice = noise_max[:, dest]
        np.minimum(min_slice, source, out=min_slice)
        np.maximum(max_slice, source, out=max_slice)

    # Convert the sum to the trimmed mean without changing the arithmetic
    # order. Bins with too few neighbors are excluded from the final ratio.
    np.subtract(noise_sum, noise_min, out=noise_sum, where=enough_bins)
    np.subtract(noise_sum, noise_max, out=noise_sum, where=enough_bins)
    np.divide(noise_sum, retained_counts, out=noise_sum, where=enough_bins)

    # Ordinary bins keep their established reduction order. When a removed
    # peak overwhelms the retained mean or rounding can switch availability,
    # sum the actual retained values. The zero-signal fast path stays vectorized.
    unstable = enough_bins & (
        (noise_max > noise_sum * 65536)
        | (np.abs(noise_sum - 1e-12) <= 1e-22)
    )
    if unstable.any():
        constant = unstable & (noise_min == noise_max)
        noise_sum[constant] = noise_min[constant]
        for ch, i in zip(*np.nonzero(unstable & ~constant), strict=True):
            neighbors = sorted(
                amplitudes[ch, j]
                for j in range(max(0, i - window_size), min(num_bins, i + window_size + 1))
                if abs(i - j) > 1
            )
            retained = neighbors[1:-1]
            noise_sum[ch, i] = fsum(retained) / len(retained)

    np.divide(
        amplitudes,
        noise_sum,
        out=result,
        where=enough_bins & (noise_sum > 1e-12),
    )


def compute_full_snr_df(
    data_uv: np.ndarray,
    sfreq: float,
    electrode_names: Sequence[str],
    window_size: int = 10,
    exclude_radius: int = 1,
) -> pd.DataFrame:
    """Compute the SNR for every FFT bin for each channel.

    Parameters
    ----------
    data_uv
        Array of averaged EEG data in microvolts with shape (n_channels, n_timepoints).
    sfreq
        Sampling rate of the data in Hz.
    electrode_names
        Channel names corresponding to ``data_uv`` order.
    window_size
        Half of the sliding window (in bins) used to estimate the noise floor
        (±window_size).
    exclude_radius
        Deprecated. Immediate neighbors are always excluded by the shared noise
        helper; this argument is kept only for API compatibility.

    Returns
    -------
    pandas.DataFrame
        DataFrame indexed by electrode name with unique FFT frequency labels.
    """
    num_times = data_uv.shape[1]
    freqs = np.fft.rfftfreq(num_times, d=1.0 / sfreq)

    _ = exclude_radius
    amplitudes = _fft_amplitudes(data_uv)
    snr_matrix = compute_full_snr_from_amplitudes(
        amplitudes,
        window_size=window_size,
    )

    col_names = [f"{f:.1f}_Hz" if float(f"{f:.1f}") == f else f"{f}_Hz" for f in freqs]
    df = pd.DataFrame(snr_matrix, index=list(electrode_names), columns=col_names)
    df.insert(0, "Electrode", df.index)
    return df


def compute_full_snr(
    data_uv: np.ndarray,
    sfreq: float,
    window_size: int = 10,
    exclude_radius: int = 1,
) -> np.ndarray:
    """Return full-spectrum SNR values as a (n_channels, n_bins) array."""

    _ = sfreq, exclude_radius
    amplitudes = _fft_amplitudes(data_uv)
    return compute_full_snr_from_amplitudes(
        amplitudes,
        window_size=window_size,
    )


def compute_full_snr_from_amplitudes(
    amplitudes: np.ndarray,
    window_size: int = 10,
) -> np.ndarray:
    """Return full-spectrum SNR from precomputed FFT amplitudes."""

    return _compute_snr_matrix_for_amplitudes(
        amplitudes,
        window_size=window_size,
    )


def compute_full_snr_prefix_from_amplitudes(
    amplitudes: np.ndarray,
    *,
    output_bin_count: int,
    window_size: int = 10,
) -> np.ndarray:
    """Return an exact leading FullSNR prefix without processing the tail.

    Every retained output bin still receives the same right-hand neighboring
    amplitudes as a full-spectrum calculation.  Only bins beyond the requested
    prefix plus the unchanged noise window are omitted.
    """

    amplitude_matrix = np.asarray(amplitudes)
    if amplitude_matrix.ndim != 2:
        raise ValueError(
            "FullSNR prefix calculation requires a 2-D channels x FFT-bins array."
        )
    total_bin_count = amplitude_matrix.shape[1]
    retained_bin_count = max(
        0,
        min(int(output_bin_count), total_bin_count),
    )
    calculation_bin_count = min(
        total_bin_count,
        retained_bin_count + max(0, int(window_size)),
    )
    calculated = _compute_snr_matrix_for_amplitudes(
        amplitude_matrix[:, :calculation_bin_count],
        window_size=window_size,
    )
    return calculated[:, :retained_bin_count]
