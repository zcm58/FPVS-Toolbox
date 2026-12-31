"""One-onset trial sampling through regular recording admission and preprocessing."""

import mne
import numpy as np
import pytest

from Main_App.io.eeg_geometry import BIOSEMI64_CHANNELS, BioSemi64GeometryError, validate_biosemi64_acquisition_channels
from Main_App.processing.onset_epochs import (
    ACQUIRED_REFERENCE, ONSET_METHOD, _event_sample, _grid, _inspect, _sample_epoch,
    inspect_recording_epoch, normalize_onset_epoch, prepare_recording_epoch, validate_onset_settings,
)
from Main_App.processing.pipeline_plan import default_pipeline_config, pipeline_fingerprint_payload
from tests.bdf_factory import write_bdf


def _spec(seconds=0, shift=0, count=3):
    return dict(offset_seconds=seconds, source_sample_offset=shift, sample_count=count)


def _raw(status, *, first_samp=0):
    data = np.stack([np.arange(len(status)) * 1e-6, status])
    return mne.io.RawArray(data, mne.create_info(["Cz", "Status"], 100, ["eeg", "stim"]),
                           first_samp=first_samp, verbose=False)


def _settings():
    pipeline = default_pipeline_config()
    pipeline["methods"].update(epoching=ONSET_METHOD, initial_reference=ACQUIRED_REFERENCE,
                               temporal_filter="fft_hann_lw6_v1")
    return dict(processing_pipeline=pipeline, onset_epoch=_spec(.125, 1, 73),
                downsample=200, high_pass=1., low_pass=90., line_noise_filter_enabled=False,
                raw_spectral_screening={"enabled": False}, kurtosis_screening_enabled=False)


@pytest.mark.parametrize(("banked", "notch"), [(False, False), (True, False), (False, True)])
def test_source_to_epoch_filters_continuous_bdf_and_preserves_time_and_units(tmp_path, banked, notch):
    # One full sinusoid every four samples falls exactly on a retained FFT bin.
    # Each electrode has a known gain and a nonzero DC value removed by the filter.
    oscillation = np.tile([0, 1, 0, -1], 128)
    channels = list(BIOSEMI64_CHANNELS)
    gains = np.arange(1, len(channels) + 1)
    source_channels = [f"{bank}{n}" for bank in "ABCDEFGH" for n in range(1, 33)] if banked else channels
    data = dict(zip(source_channels[:64], (gains[:, None] * oscillation + 73).reshape(-1, 2, 256)))
    if banked:
        data["C1"] = (7000 * oscillation).reshape(2, 256)
    status = np.full(512, 1 << 16)
    status[17:24] += 255
    data["Status"] = status.reshape(2, 256)
    source = write_bdf(tmp_path / "trial.bdf", eeg_names=[*source_channels, "EXG1", "EXG2"],
                       variant="BDF", samples_per_record=256, signal_values=data)
    original = source.read_bytes()
    settings = _settings()
    settings["line_noise_filter_enabled"] = notch
    if banked:
        settings.update(electrode_mapping_profile="biosemi64_1020_ab_v1")
        with pytest.raises(BioSemi64GeometryError, match="ambiguous"):
            inspect_recording_epoch(source, settings, 255)
        settings["_fpvs_source_ab_banks_only"] = True
    with pytest.raises(ValueError, match="Open a project"):
        inspect_recording_epoch(source, settings, 255)
    settings["project_root"] = str(tmp_path / "project")
    (tmp_path / "project").mkdir()
    inspection = inspect_recording_epoch(source, settings, 255)
    epochs, report = prepare_recording_epoch(source, settings, 255)
    assert {key: report[key] for key in inspection} == inspection
    assert report["applied_notch_centers_hz"] == ([60., 120.] if notch else [])
    assert epochs.metadata.iloc[0]["source_onset_sample"] == 17
    assert epochs.metadata.iloc[0]["crop_mode"] == ONSET_METHOD
    assert epochs.metadata.iloc[0]["N_used"] == 73
    assert epochs.info["sfreq"] == 200
    assert epochs.info["lowpass"] == 90 and epochs.info["highpass"] == 1
    assert epochs.ch_names == channels
    coords = 17 + 1 + 32 + np.arange(73) * 256 / 200
    expected = (gains - gains.mean())[:, None] * np.interp(coords, np.arange(512), oscillation)
    np.testing.assert_allclose(epochs.get_data(units="uV")[0], expected, atol=1e-10, rtol=0)
    assert source.read_bytes() == original


@pytest.mark.parametrize("mismatch", ["missing_channel", "reordered", "extra", "wrong_profile"])
def test_explicit_banked_selection_rejects_incomplete_ambiguous_or_wrong_headers(mismatch):
    names = [f"{bank}{n}" for bank in "ABCDEFGH" for n in range(1, 33)] + ["EXG1", "EXG2", "Status"]
    profile = "biosemi64_1020_ab_v1"
    if mismatch == "missing_channel":
        names.remove("D15")
    elif mismatch == "reordered":
        names[2], names[6] = names[6], names[2]
    elif mismatch == "extra":
        names.append("Cz")
    else:
        profile = "anatomical_labels"
    with pytest.raises(BioSemi64GeometryError, match="A1–H32"):
        validate_biosemi64_acquisition_channels(names, ref_pair=("EXG1", "EXG2"), stim_name="Status",
                                                electrode_mapping_profile=profile, source_ab_banks_only=True)


@pytest.mark.parametrize("origin", [0, 907])
def test_exact_decimal_onset_can_reach_sample_zero_without_allowing_a_real_overrun(origin):
    raw = _raw([0] * 8, first_samp=origin)
    grid = _grid(raw, 7, _spec(-.07, 0, 8), 100)
    assert grid["source_start_coordinate"] == origin
    signal, _ = _sample_epoch(raw, grid)
    np.testing.assert_array_equal(signal[0], raw.get_data(picks=["Cz"])[0])
    with pytest.raises(ValueError, match="beyond"):
        _grid(raw, 7, _spec(float(np.nextafter(-.07, -np.inf)), 0, 8), 100)


@pytest.mark.parametrize("origin", [0, 907])
def test_resampling_can_land_exactly_on_the_final_native_sample(origin):
    raw = mne.io.RawArray(np.arange(126)[None], mne.create_info(["Oz"], 250, "eeg"),
                          first_samp=origin, verbose=False)
    grid = _grid(raw, 0, _spec(count=31), 60)
    assert grid["source_last_coordinate"] == origin + 125
    signal, _ = _sample_epoch(raw, grid)
    assert signal.shape == (1, 31) and signal[0, -1] == 125
    with pytest.raises(ValueError, match="beyond"):
        _grid(raw, 0, _spec(1e-17, 0, 31), 60)


def test_long_decimal_rate_compares_epoch_end_without_integer_overflow():
    raw = mne.io.RawArray(np.arange(19.0)[None], mne.create_info(["Oz"], 250, "eeg"), verbose=False)
    rate = 250 / 3.1
    with np.errstate(over="raise"):
        grid = _grid(raw, 3, _spec(.00001, -1, 4), rate)
        assert grid["source_last_coordinate"] == 2.0025 + 3 * (250 / rate)
        with pytest.raises(ValueError, match="beyond"):
            _grid(raw, 3, _spec(.00001, -1, 7), rate)


@pytest.mark.parametrize("rate", [200, 512])
def test_onset_sampling_matches_original_indexed_expression_without_copying_raw(rate, monkeypatch):
    samples = np.random.default_rng(124).normal(size=(5, 10003))
    samples[0, 11:17] = -0.0
    info = mne.create_info(["Fz", "STI", "Cz", "EOG", "Pz"], 512, ["eeg", "stim", "eeg", "eog", "eeg"])
    info["bads"] = ["Cz"]
    raw = mne.io.RawArray(samples, info, first_samp=907, verbose=False)
    raw._data.flags.writeable = False
    offset = 0 if rate == 512 else .00017
    grid = _grid(raw, 7, _spec(offset, 1, 3001), rate)
    first = grid["source_start_coordinate"] - grid["source_first_samp"]
    coords = first + np.arange(grid["N_used"]) * (512 / rate)
    values = raw.get_data(picks=[0, 2, 4])
    index = coords.astype(np.intp)
    left = values[:, index]
    expected = left + (coords - index) * (values[:, np.ceil(coords).astype(np.intp)] - left)

    def unexpected_copy(*args, **kwargs):
        raise AssertionError("Preloaded data should not be copied through get_data.")

    monkeypatch.setattr(raw, "get_data", unexpected_copy)
    actual, picked = _sample_epoch(raw, grid)
    assert picked["ch_names"] == ["Fz", "Cz", "Pz"] and picked["bads"] == ["Cz"]
    assert actual.strides == expected.strides
    assert actual.tobytes() == expected.tobytes()
    assert not np.shares_memory(actual, raw._data)


def test_native_shift_and_inclusive_last_sample_on_nonzero_origin():
    raw = _raw([0, 2, 2, 0, 0, 0, 0], first_samp=907)
    onset = _event_sample(raw, 2, "Status")
    grid = _grid(raw, onset, _spec(-.01, 1, 4), 60)
    assert grid["source_start_coordinate"] == 908 and grid["source_last_coordinate"] == 913
    signal, _info = _sample_epoch(raw, grid)
    np.testing.assert_allclose(signal[0] * 1e6, [1, 8/3, 13/3, 6])


@pytest.mark.parametrize("status,count", [([1, 0, 0, 1], 2), ([2, 2, 0, 0], 0)])
def test_missing_or_ambiguous_onset_is_rejected(status, count):
    with pytest.raises(ValueError, match=f"found {count}"):
        _event_sample(_raw(status), 1, "Status")


@pytest.mark.parametrize("onset", [0, 65533, 65536, 131072])
def test_status_pulses_keep_exact_edges_across_blocks(onset):
    status = np.full(131073, float(1 << 16))
    status[onset:onset + 8] += 255
    raw = _raw(status, first_samp=321)
    raw._data.flags.writeable = False
    assert _event_sample(raw, 255, "Status") == onset
    assert raw._data[1].tobytes() == status.tobytes()
    status[-1] = .5
    with pytest.raises(ValueError, match="finite integer"):
        _event_sample(_raw(status), 255, "Status")


def test_downsampling_cannot_alias_unfiltered_input():
    raw = _raw([0, 1, 0, 0, 0, 0])
    with pytest.raises(ValueError, match="low-pass"):
        _inspect(raw, {}, 1, "Status", _spec(), 50)
    with pytest.raises(ValueError, match="cannot exceed"):
        _grid(raw, 1, _spec(), 101)


def test_admitted_event_identity_takes_precedence_over_status_edges():
    raw = _raw([0, 8, 0, 0, 0, 0], first_samp=701)
    raw._fpvs_canonical_events = np.array([[705, 0, 9]])
    raw._fpvs_canonical_events_sfreq = 100
    assert _event_sample(raw, 9, "Status") == 4
    with pytest.raises(ValueError, match="found 0"):
        _event_sample(raw, 8, "Status")


def test_incomplete_recording_or_discontinuity_fails_instead_of_shortening_epoch():
    raw = _raw([0, 2, 0, 0, 0, 0, 0])
    with pytest.raises(ValueError, match="beyond"):
        _grid(raw, 1, _spec(count=5), 50)
    with pytest.raises(ValueError, match="beyond"):
        _grid(raw, 1, _spec(shift=-2), 100)
    for kind, duration in [("EDGE boundary", 0), ("BAD_ACQ_SKIP", .01)]:
        raw.set_annotations(mne.Annotations([.02], [duration], [kind]))
        with pytest.raises(ValueError, match="discontinuity"):
            _grid(raw, 1, _spec(.02), 100)


def test_preflight_and_fingerprint_use_the_same_configurable_sample_count():
    settings = _settings()
    other = {**settings, "onset_epoch": _spec(.125, 1, 74)}
    assert pipeline_fingerprint_payload(settings) != pipeline_fingerprint_payload(other)
    assert pipeline_fingerprint_payload({}) == {}
    assert validate_onset_settings(settings) == (_spec(.125, 1, 73), 200)
    with pytest.raises(ValueError, match="raw signal screening"):
        validate_onset_settings({**settings, "raw_signal_screening_enabled": True})
    with pytest.raises(ValueError, match="automatic removed-electrode"):
        validate_onset_settings({**settings, "auto_detect_removed_electrodes": True})
    with pytest.raises(ValueError, match="integer"):
        normalize_onset_epoch(_spec(count=True))
