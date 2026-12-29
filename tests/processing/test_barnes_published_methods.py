"""Check the scientific handoff between the normal filter and the Barnes archive route."""
from types import SimpleNamespace

import mne
import numpy as np
import pytest

from Main_App.processing.fft_hann_filter import bandpass_mask, filter_segment
from Main_App.processing.pipeline_plan import default_pipeline_config, resolve_pipeline_plan
from Main_App.processing.temporal_filters import FFT_HANN_METHOD, filter_edge_version
from Main_App.validation.barnes import SCALP, _article_rank_z, _input_trials, _letswave_spectrum, _paper_metrics, _summaries


def test_opt_in_fft_filter_uses_the_same_kernel_and_respects_discontinuities():
    rate = 200
    rng = np.random.default_rng(73)
    eeg = rng.normal(size=4 * rate)
    stim = np.zeros_like(eeg)
    stim[321:327] = 17
    raw = mne.io.RawArray(np.stack([eeg, stim]), mne.create_info(["Cz", "Status"], rate, ["eeg", "stim"]), verbose=False)
    raw.set_annotations(mne.Annotations([2.], [0.], ["EDGE boundary"]))
    config = default_pipeline_config()
    config["methods"]["temporal_filter"] = FFT_HANN_METHOD
    settings = {"processing_pipeline": config}
    plan = resolve_pipeline_plan(settings)
    context = SimpleNamespace(raw=raw, high_pass=1., low_pass=30., downsample_rate=rate, log_func=lambda _: None,
                              filename_for_log="trial")
    plan.execute("temporal_filter", None, context)
    mask = bandpass_mask(2 * rate, rate, 1., 30.)
    expected = np.concatenate([filter_segment(piece, mask) for piece in np.split(eeg, 2)])
    np.testing.assert_array_equal(raw.get_data()[0], expected)
    np.testing.assert_array_equal(raw.get_data()[1], stim)
    assert filter_edge_version(settings) == FFT_HANN_METHOD
    assert raw.info["highpass"] == 1 and raw.info["lowpass"] == 30
    assert filter_edge_version({}) != FFT_HANN_METHOD


def test_barnes_snr_pools_after_channel_and_harmonic_noise_estimation():
    hz = np.arange(700) / 59.996
    amp = np.random.default_rng(42).uniform(0.8, 1.2, (64, len(hz)))
    for target in (120, 240, 360):
        amp[SCALP.index("A25"), target] = 15
    rows = {r["region"]: r for r in _summaries(amp, hz)}
    independent = []
    for target in (120, 240, 360):
        for ch in ("A22", "A23", "A25", "A26", "A27"):
            spectrum = amp[SCALP.index(ch)]
            noise = sorted([*spectrum[target-10:target-1], *spectrum[target+2:target+11]])[1:-1]
            independent.append(spectrum[target] / np.mean(noise))
    assert rows["left"]["snr"] == pytest.approx(np.mean(independent))
    assert rows["left"]["highest_snr"]
    assert rows["right"]["snr"] < rows["left"]["snr"]


def test_barnes_rejects_incomplete_or_duplicate_trials(tmp_path):
    for name in ("p02_trial01_facesScram.bdf", "p02_trial02_facesScram.bdf"):
        (tmp_path / name).touch()
    with pytest.raises(ValueError, match="coverage"):
        _input_trials(tmp_path, [2])
    (tmp_path / "copy").mkdir()
    (tmp_path / "copy/p02_trial01_facesScram.bdf").touch()
    with pytest.raises(ValueError, match="Duplicate"):
        _input_trials(tmp_path, [2])


@pytest.mark.parametrize("bad_bin", [None, 12, 22])
def test_article_rejects_flat_retained_noise_and_nonfinite_bins(bad_bin):
    data = np.random.default_rng(56).uniform(0.1, 1., (2, 45))
    if bad_bin is None:
        data[0] = 0.1
        data[0, 12] = 2.  # Removing the largest bin leaves identical neighbors.
    else:
        data[0, bad_bin] = np.nan
    with pytest.raises(ValueError, match="local noise"):
        _paper_metrics(data, 22)


def test_barnes_article_rank_skips_adjacent_and_removes_only_one_flank():
    z = np.arange(23, dtype=float)
    z[10:13] = (90, 21.5, 95)
    assert _article_rank_z(z)
    z[0] = 22
    assert not _article_rank_z(z)


@pytest.mark.parametrize("count", [17, 18, 14999])
def test_barnes_uses_archived_normalized_half_spectrum(count):
    # A sinusoid of peak amplitude 6 has two conjugate FFT components of 3.
    x = 4 + 6 * np.cos(2 * np.pi * 3 * np.arange(count) / count)
    hz, amplitude = _letswave_spectrum(x[None], 250.)
    assert hz.shape == (count // 2,) and amplitude.shape == (1, count // 2)
    assert hz[-1] == pytest.approx(250 * (count // 2 - 1) / count)
    assert amplitude[0, 0] == pytest.approx(4)
    assert amplitude[0, 3] == pytest.approx(3)
