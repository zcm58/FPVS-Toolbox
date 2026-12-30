import hashlib
from concurrent.futures import CancelledError

import numpy as np
import pandas as pd
import pytest

from Main_App.processing.trimmed_spectral_baseline import trimmed_neighbor_bca
from Main_App.validation import derosa


def test_noise_skips_immediate_neighbors_and_trims_one_pooled_extreme():
    data = np.full((13, 2), 500., dtype="f4")
    data[6] = (15, 10)
    data[[2, 3, 4, 8, 9, 10], 0] = [-3, -3, 1, 4, 8, 10]
    data[[2, 3, 4, 8, 9, 10], 1] = [0, 20, 20, 5, 10, 15]
    got = trimmed_neighbor_bca(data, [6], bins_per_side=3)
    np.testing.assert_array_equal(got, [[15 - (-3 + 1 + 4 + 8) / 4, 10 - (5 + 10 + 15 + 20) / 4]])
    with pytest.raises(ValueError, match="complete"):
        trimmed_neighbor_bca(data, [3], bins_per_side=3)


def test_targets_keep_frequency_response_and_channel_identities():
    values = {hz: np.arange(128, dtype=float)[:, None] + hz for hz in derosa.HARMONICS}
    harmonics, rows = derosa._outputs("Words", values, [4])
    assert len(harmonics) == 8 and len(rows) == 3
    _, _, response, region, result = rows[0]
    assert (response, region) == ("oddball", "L")
    np.testing.assert_allclose(result, sum(derosa.HARMONICS[:4]) + 4 * np.mean([8, 9, 10, 126, 14]))
    np.testing.assert_allclose(rows[-1][-1], 60 + 4 * np.mean(np.array(derosa.ROI["Occ"]) - 1))


def test_single_precision_matches_archived_operation_order():
    values = np.random.default_rng(301).uniform(.01, 1, (78, 4)).astype("f4")
    targets = np.array([13, 25, 52])
    actual = trimmed_neighbor_bca(values, targets)
    expected = np.empty_like(actual)
    for i, k in enumerate(targets):
        for channel, v in enumerate(values.T):
            samples = list(v[k-11:k-1]) + list(v[k+2:k+12])
            remove = {samples.index(min(samples)), samples.index(max(samples))}
            kept = [s for j, s in enumerate(samples) if j not in remove]
            baseline = sum(kept, np.float32(0)) / np.float32(len(kept))
            expected[i, channel] = v[k] - baseline
    assert actual.dtype == expected.dtype == np.dtype("f4")
    np.testing.assert_array_equal(actual, expected)


@pytest.mark.parametrize("trim_extremes", [False, True])
def test_constant_retained_de_rosa_noise_has_no_local_z(trim_extremes):
    from Tools.Stats.analysis.derosa_noise import compute_derosa_target_metrics

    values = np.full(40, 0.1)
    values[16] = 1.
    if trim_extremes:
        values[5], values[27] = 0., 2.
    result = compute_derosa_target_metrics(values, target_idx=16)
    assert len(result.retained_bin_indices) == (18 if trim_extremes else 19)
    assert result.noise_population_sd == 0. and result.local_z is None
    assert result.bca == pytest.approx(0.9) and result.snr == pytest.approx(10.)


def test_registered_target_metric_bounds_ties_and_zero_noise():
    from Tools.Stats.analysis.derosa_noise import compute_derosa_target_metrics

    values = np.full(40, 2.)
    constant = compute_derosa_target_metrics(values, target_idx=16)
    assert constant.bca == 0 and constant.snr == 1 and constant.local_z is None
    assert len(constant.retained_bin_indices) == 19
    edge = compute_derosa_target_metrics(values, target_idx=3)
    assert edge.bca is None and "incomplete_or_asymmetric_noise_support" in edge.reason_codes
    values[5] = np.nan
    missing = compute_derosa_target_metrics(values, target_idx=16)
    assert missing.bca is None and "nonfinite_noise_support" in missing.reason_codes
    with pytest.raises(ValueError, match="frequency domain"):
        compute_derosa_target_metrics(values, target_idx=16, candidate_bin_indices=[14, 18])


@pytest.mark.parametrize("samples", [15, 16])
def test_normalization_preserves_the_historical_fft_and_grid(samples):
    from Main_App.exports.post_process import _amplitude_spectrum
    from Main_App.processing.amplitude_spectrum import undoubled_spectrum

    x = np.random.default_rng(1).normal(size=(5, samples))
    hz, result = _amplitude_spectrum(x, 256.)
    unique = np.abs(np.fft.fft(x, axis=1)[:, :samples//2+1]) / samples
    native_hz, undoubled = undoubled_spectrum(x, 256.)
    np.testing.assert_array_equal(result, unique * 2)
    np.testing.assert_array_equal(undoubled, unique)
    np.testing.assert_array_equal(hz, native_hz)


@pytest.mark.parametrize("samples", [127, 128])
@pytest.mark.parametrize("batch_rows", [1, 3])
def test_channel_batches_keep_full_fft_bytes_and_leave_input_untouched(monkeypatch, samples, batch_rows):
    from Main_App.exports.post_process import _amplitude_spectrum
    from Main_App.processing import amplitude_spectrum

    x = np.random.default_rng(42).normal(size=(7, samples * 2))[:, ::2]
    x[1, ::2] = -0.0
    original = x.tobytes()
    x.flags.writeable = False
    fft = np.fft.fft
    expected = np.abs(fft(x, axis=1)[:, :samples // 2 + 1]) / samples
    sizes = []

    def record_batch(batch, **kwargs):
        sizes.append(len(batch))
        assert not np.shares_memory(batch, x)
        return fft(batch, **kwargs)

    monkeypatch.setattr(amplitude_spectrum, "_FFT_WORKSPACE_BYTES", batch_rows * samples * 16)
    monkeypatch.setattr(np.fft, "fft", record_batch)
    for method, reference in ((amplitude_spectrum.undoubled_spectrum, expected), (_amplitude_spectrum, expected * 2)):
        sizes.clear()
        hz, result = method(x, 256.)
        assert sum(sizes) == len(x) and max(sizes) == batch_rows
        assert hz.tobytes() == np.fft.rfftfreq(samples, 1 / 256.).tobytes()
        assert result.tobytes() == reference.tobytes()
        assert x.tobytes() == original


def test_electrode_table_preserves_printed_label_and_denominator():
    ids = np.array([2, 4])
    values = {hz: np.full((128, 2), hz) for hz in [6., 7.2]}
    table = pd.DataFrame([("words", 2, 7.2, *([6.] * 128))],
                         columns=["contrast", "sbjID", "harmonic", *derosa.ELECTRODES])
    rows = derosa._electrode_reference(table, "Words", values, ids)
    assert len(rows) == 1
    assert rows[0][:4] == (2, "Words", 7.2, 6.)
    np.testing.assert_allclose(rows[0][4:], [1.2, 0])
    assert derosa._electrode_reference(table, "Words", values, np.array([4])) == []


def test_input_identity_and_cancellation(tmp_path, monkeypatch):
    archive = tmp_path / "Processed frequency data"
    archive.mkdir()
    path = archive / "Words.mat"
    path.write_bytes(b"study")
    monkeypatch.setattr(derosa, "ARCHIVE", {"Words.mat": ("test", hashlib.sha256(b"study").hexdigest()),
                                           derosa.ROI_TABLE: ("optional", "")})
    assert derosa._find_inputs(tmp_path, lambda: None) == {"Words.mat": path}
    with pytest.raises(CancelledError):
        derosa.run_study(tmp_path, tmp_path / "output", cancelled=lambda: True)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        derosa._find_inputs(tmp_path, lambda: None)
    (tmp_path / path.name).write_bytes(b"study")
    with pytest.raises(ValueError, match="exactly one"):
        derosa._find_inputs(tmp_path, lambda: None)


@pytest.mark.parametrize("bad", ["../../../1", "0", "30", "1.5", True, "9999999"])
def test_out_of_cohort_selection(bad):
    with pytest.raises(ValueError, match="1 to 29"):
        derosa._participant_ids(bad)


def test_guided_choices_reach_normal_condition_workbook(tmp_path):
    from types import SimpleNamespace
    import mne

    from Main_App.exports.post_process import post_process
    from Main_App.io.condition_data import read_condition_sheet
    from Main_App.processing.amplitude_spectrum import UNDOUBLED_SPECTRUM_METHOD
    from Main_App.processing.pipeline_plan import resolve_pipeline_plan
    from Main_App.processing.spectral_eligibility import eligibility_version_for_plan
    from Main_App.processing.trimmed_spectral_baseline import DEROSA_TARGET_METRICS_METHOD
    from Main_App.projects.frequency_protocol import FrequencyProtocol
    from Main_App.projects.pipeline_setup import PipelineSetupDraft
    from Main_App.projects.project import Project

    project = Project.load(tmp_path)
    protocol = FrequencyProtocol.from_recurrence(10, 5, expected_analyzed_oddball_cycles=120,
                                                 expected_analyzed_oddball_cycles_source="manual")
    project.update_frequency_protocol(protocol)
    project.save()
    draft = PipelineSetupDraft.from_project(project)
    draft.select_method("target_metrics", DEROSA_TARGET_METRICS_METHOD)
    default_scale = eligibility_version_for_plan(resolve_pipeline_plan(draft.preprocessing))
    draft.select_method("spectrum", UNDOUBLED_SPECTRUM_METHOD)
    draft.save(project)
    saved = PipelineSetupDraft.from_project(Project.load(tmp_path)).preprocessing
    assert eligibility_version_for_plan(resolve_pipeline_plan(saved)) != default_scale

    n = 7680
    uv = np.random.default_rng(128).normal(size=n)
    info = mne.create_info(["Oz"], 128., ["eeg"])
    with info._unlock():
        info["highpass"], info["lowpass"] = .1, 60.
    metadata = pd.DataFrame([dict(crop_mode="55_onbin", n55=121, first55_samp=0,
                                  last55_samp=n, N_step=64, fallback_reason="")])
    epochs = mne.EpochsArray(uv[None, None, :] * 1e-6, info, metadata=metadata, verbose=False)
    app = SimpleNamespace(save_folder_path=SimpleNamespace(get=lambda: str(tmp_path)),
                          settings={"frequency_protocol": protocol, "processing_pipeline": saved["processing_pipeline"],
                                    "high_pass": .1, "low_pass": 60., "line_noise_filter_enabled": False},
                          preprocessed_data={"Test": [epochs]}, data_paths=[], log=lambda msg: None)
    post_process(app, ["Test"])
    result = next(tmp_path.rglob("*.fpvs"))
    amplitude = read_condition_sheet(result, sheet_name="FFT Amplitude (uV)")
    bca = read_condition_sheet(result, sheet_name="BCA (uV)")
    qc = read_condition_sheet(result, sheet_name="Spectral Metric QC")
    fft = np.abs(np.fft.rfft(uv)) / n
    noise = np.sort(np.r_[fft[109:119], fft[122:132]])[1:-1]
    assert amplitude.loc[0, "2.0000_Hz"] == pytest.approx(fft[120], rel=1e-12)
    assert bca.loc[0, "2.0000_Hz"] == pytest.approx(fft[120] - noise.mean(), rel=1e-12)
    row = qc.loc[qc["Target FFT Bin"].eq(120)].iloc[0]
    assert row["Target Metric Method"] == DEROSA_TARGET_METRICS_METHOD
    assert len(row["Noise Candidate FFT Bins"].split(",")) == 20
    assert len(row["Noise Retained FFT Bins"].split(",")) == 18
