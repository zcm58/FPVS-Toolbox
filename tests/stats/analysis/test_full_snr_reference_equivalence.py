from __future__ import annotations

import numpy as np

from Tools.Stats.analysis.full_snr import (
    compute_full_snr,
    compute_full_snr_df,
    compute_full_snr_from_amplitudes,
    compute_full_snr_prefix_from_amplitudes,
)
from Tools.Stats.analysis.noise_utils import compute_noise_stats_for_bin


def _legacy_compute_full_snr_reference(
    data_uv: np.ndarray,
    sfreq: float,
    window_size: int = 10,
) -> np.ndarray:
    """Reference copy of the pre-vectorized full-SNR calculation."""
    _ = sfreq
    num_channels, num_times = data_uv.shape
    num_bins = num_times // 2 + 1

    fft_spectrum = np.fft.fft(data_uv, axis=1)
    amplitudes = np.abs(fft_spectrum[:, :num_bins]) / num_times * 2

    snr_matrix = np.zeros((num_channels, num_bins))
    for ch_idx in range(num_channels):
        channel_amplitudes = amplitudes[ch_idx]
        for bin_idx in range(num_bins):
            noise_mean, _ = compute_noise_stats_for_bin(
                channel_amplitudes,
                bin_idx,
                window_size=window_size,
                min_bins=4,
            )
            signal = channel_amplitudes[bin_idx]
            snr_matrix[ch_idx, bin_idx] = (
                signal / noise_mean if noise_mean > 1e-12 else 0.0
            )
    return snr_matrix


def test_compute_full_snr_matches_legacy_reference_for_short_signal() -> None:
    data_uv = np.array(
        [
            [0.0, 1.0, -1.0, 0.5, -0.5, 0.25],
            [1.0, 0.0, 0.5, -0.25, 0.125, -0.0625],
        ],
        dtype=float,
    )

    actual = compute_full_snr(data_uv, sfreq=512.0)
    expected = _legacy_compute_full_snr_reference(data_uv, sfreq=512.0)

    np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-12)
    assert np.count_nonzero(actual) == 0


def test_compute_full_snr_matches_legacy_reference_at_window_edges() -> None:
    sample_idx = np.arange(64, dtype=float)
    data_uv = np.vstack(
        [
            np.sin(2 * np.pi * sample_idx / 16.0),
            np.cos(2 * np.pi * sample_idx / 9.0) + 0.1 * sample_idx,
            np.where(sample_idx % 5 == 0, 2.0, -0.75),
        ]
    )

    actual = compute_full_snr(data_uv, sfreq=512.0)
    expected = _legacy_compute_full_snr_reference(data_uv, sfreq=512.0)

    np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-12)


def test_compute_full_snr_matches_legacy_reference_with_custom_window() -> None:
    rng = np.random.default_rng(90210)
    data_uv = rng.normal(size=(4, 256))

    actual = compute_full_snr(data_uv, sfreq=512.0, window_size=4)
    expected = _legacy_compute_full_snr_reference(
        data_uv,
        sfreq=512.0,
        window_size=4,
    )

    np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-12)


def test_compute_full_snr_matches_legacy_reference_for_realistic_shape() -> None:
    rng = np.random.default_rng(20260521)
    data_uv = rng.normal(loc=0.0, scale=2.5, size=(8, 1024))

    actual = compute_full_snr(data_uv, sfreq=512.0)
    expected = _legacy_compute_full_snr_reference(data_uv, sfreq=512.0)

    np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-12)


def test_compute_full_snr_from_amplitudes_reuses_precomputed_fft_values() -> None:
    rng = np.random.default_rng(20260525)
    data_uv = rng.normal(loc=0.0, scale=2.5, size=(5, 512))
    num_times = data_uv.shape[1]
    num_bins = num_times // 2 + 1
    amplitudes = np.abs(np.fft.fft(data_uv, axis=1)[:, :num_bins]) / num_times * 2

    from_data = compute_full_snr(data_uv, sfreq=512.0)
    from_amplitudes = compute_full_snr_from_amplitudes(amplitudes)

    np.testing.assert_allclose(from_amplitudes, from_data, rtol=1e-12, atol=1e-12)


def test_bounded_fft_and_snr_keep_edge_and_trimmed_bins_byte_exact(monkeypatch) -> None:
    from Main_App.processing import amplitude_spectrum
    from Tools.Stats.analysis import full_snr

    samples = np.random.default_rng(310).normal(size=(7, 258))[:, ::2]
    samples.flags.writeable = False
    reference = np.abs(np.fft.fft(samples, axis=1)[:, :65]) / 129 * 2
    expected = compute_full_snr_from_amplitudes(reference)
    amplitudes = reference.copy()
    amplitudes[3, :32] = 1e-12
    amplitudes[5, 31] = 1e18
    amplitudes[6] = 0
    amplitudes.flags.writeable = False
    trimmed = compute_full_snr_from_amplitudes(amplitudes)

    batches = []
    original = full_snr._snr_batch

    def record(batch, *args):
        batches.append(batch.shape)
        return original(batch, *args)

    monkeypatch.setattr(amplitude_spectrum, "_FFT_WORKSPACE_BYTES", 2 * 129 * 16)
    monkeypatch.setattr(full_snr, "_SNR_BATCH_VALUES", 3 * 65)
    monkeypatch.setattr(full_snr, "_snr_batch", record)
    assert compute_full_snr(samples, 256.0).tobytes() == expected.tobytes()
    assert batches == [(3, 65), (3, 65), (1, 65)]
    assert compute_full_snr_from_amplitudes(amplitudes).tobytes() == trimmed.tobytes()
    prefix = compute_full_snr_prefix_from_amplitudes(amplitudes, output_bin_count=37)
    assert prefix.tobytes() == trimmed[:, :37].tobytes()


def test_full_snr_keeps_undercovered_bins_zero_next_to_estimated_bins() -> None:
    amplitudes = np.array([[10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0]])
    original_bytes = amplitudes.tobytes()
    expected = np.array([[0.0, 0.0, 30.0 / 55.0, 1.0, 2.0, 0.0, 0.0]])

    actual = compute_full_snr_from_amplitudes(amplitudes, window_size=4)

    assert actual.tobytes() == expected.tobytes()
    assert amplitudes.tobytes() == original_bytes


def test_compute_full_snr_df_matches_legacy_reference_values() -> None:
    rng = np.random.default_rng(12345)
    data_uv = rng.normal(size=(3, 128))
    electrode_names = ["Fp1", "Fz", "Oz"]

    actual = compute_full_snr_df(data_uv, sfreq=512.0, electrode_names=electrode_names)
    expected_values = _legacy_compute_full_snr_reference(data_uv, sfreq=512.0)

    assert actual["Electrode"].tolist() == electrode_names
    np.testing.assert_allclose(
        actual.drop(columns=["Electrode"]).to_numpy(),
        expected_values,
        rtol=1e-12,
        atol=1e-12,
    )


def test_full_snr_prefix_matches_full_calculation_bytes() -> None:
    amplitudes = np.abs(
        np.random.default_rng(20260729).normal(size=(64, 20_001))
    )
    output_bin_count = 3_751

    expected = compute_full_snr_from_amplitudes(amplitudes)[
        :,
        :output_bin_count,
    ]
    actual = compute_full_snr_prefix_from_amplitudes(
        amplitudes,
        output_bin_count=output_bin_count,
    )

    assert actual.dtype == expected.dtype
    assert actual.shape == expected.shape
    assert actual.tobytes() == expected.tobytes()


def test_full_snr_prefix_preserves_interpolated_export_bytes() -> None:
    amplitudes = np.abs(
        np.random.default_rng(1776).normal(size=(8, 16_385))
    )
    frequencies = np.fft.rfftfreq(
        (amplitudes.shape[1] - 1) * 2,
        d=1.0 / 256.0,
    )
    export_grid = np.arange(0.5, 30.0 + 0.01, 0.01)
    output_bin_count = min(
        len(frequencies),
        int(
            np.searchsorted(
                frequencies,
                float(export_grid[-1]),
                side="left",
            )
        )
        + 1,
    )

    full = compute_full_snr_from_amplitudes(amplitudes)
    prefix = compute_full_snr_prefix_from_amplitudes(
        amplitudes,
        output_bin_count=output_bin_count,
    )
    expected = np.vstack(
        [
            np.interp(export_grid, frequencies, channel)
            for channel in full
        ]
    )
    actual = np.vstack(
        [
            np.interp(
                export_grid,
                frequencies[:output_bin_count],
                channel,
            )
            for channel in prefix
        ]
    )

    assert prefix.tobytes() == full[:, :output_bin_count].tobytes()
    assert actual.tobytes() == expected.tobytes()


def test_full_snr_prefix_clamps_to_available_bins() -> None:
    amplitudes = np.arange(36, dtype=float).reshape(3, 12)

    expected = compute_full_snr_from_amplitudes(amplitudes)
    actual = compute_full_snr_prefix_from_amplitudes(
        amplitudes,
        output_bin_count=10_000,
    )

    assert actual.tobytes() == expected.tobytes()



def test_full_snr_trims_before_subtraction_can_destroy_the_retained_sum() -> None:
    candidates = [i for i in range(21) if abs(i - 10) > 1]
    for floor in (1e-8, 1e-12, np.nextafter(1e-12, np.inf)):
        amplitudes = np.full((len(candidates), 21), floor)
        amplitudes[np.arange(len(candidates)), candidates] = 1
        amplitudes[:, 10] = 2
        expected = 2 / floor if floor > 1e-12 else 0
        actual = compute_full_snr_from_amplitudes(amplitudes)
        np.testing.assert_array_equal(actual[:, 10], expected)
        prefix = compute_full_snr_prefix_from_amplitudes(amplitudes, output_bin_count=11)
        np.testing.assert_array_equal(prefix, actual[:, :11])
    for n in range(5, 32):
        assert not compute_full_snr_from_amplitudes(np.full((1, n), 1e-12)).any()


def test_qc14_mean_at_machine_floor_is_permutation_invariant() -> None:
    from math import fsum

    from Tools.Stats.analysis.noise_utils import (
        compute_qc14_standard_metrics,
        compute_qc14_standard_metrics_for_channels,
    )

    candidates = tuple(i for i in range(21) if abs(i - 10) > 1)
    rng = np.random.default_rng(711)
    floor = 1e-12
    rows = np.zeros((180, 21))
    rows[:, 10] = 2
    for i, row in enumerate(rows):
        values = [floor] * (15 - i // 12) + [np.nextafter(floor, np.inf)] * (1 + i // 12)
        row[list(candidates)] = [0, *rng.permutation(values), 1]
    kwargs = dict(target_idx=10, candidate_bin_indices=candidates)
    batch = compute_qc14_standard_metrics_for_channels(rows, **kwargs)
    assert batch is not None
    for row, result in zip(rows, batch, strict=True):
        mean = fsum(row[list(candidates)[1:-1]]) / 16
        assert compute_qc14_standard_metrics(row, **kwargs) == result
        assert result.noise_mean == mean
        assert (result.snr is not None) == (mean > floor)


def test_full_snr_labels_follow_odd_length_and_sub_tenth_bin_grids() -> None:
    odd = compute_full_snr_df(np.zeros((1, 255)), 255, ["Oz"])
    assert odd.columns[-1] == "127.0_Hz"
    long = compute_full_snr_df(np.zeros((1, 30720)), 256, ["Oz"])
    assert long.columns.is_unique
    assert float(long.columns[2].removesuffix("_Hz")) == 1 / 120
