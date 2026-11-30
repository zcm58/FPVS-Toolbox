"""Real filtering, recording contracts and persisted spectral evidence."""
from copy import deepcopy
from types import SimpleNamespace

import mne
import numpy as np
import pytest

from Main_App.processing import preprocess
from Main_App.processing.pipeline_plan import PipelineExecutionError, default_pipeline_config, resolve_pipeline_plan
from Main_App.processing.raw_spectral_qc import _configured_notch_centers
from Main_App.processing.spectral_eligibility import (
    SpectralEligibilityError, resolve_spectral_eligibility, spectral_eligibility_from_rows,
)
from Main_App.processing.temporal_filters import BUTTERWORTH_ORDERS, filter_edge_version
from tests.processing.test_generic_recording_pipeline import _admitted_recording
from tests.processing.test_spectral_eligibility import _protocol


def _settings(method_id, **kwargs):
    config = default_pipeline_config()
    config["methods"]["temporal_filter"] = method_id
    return {"processing_pipeline": config, **kwargs}


@pytest.mark.parametrize("method_id,order", BUTTERWORTH_ORDERS.items())
def test_full_iir_pipeline_matches_mne_and_preserves_trigger_samples(method_id, order):
    raw, contract = _admitted_recording()
    raw.set_annotations(mne.Annotations([30.0], [0.0], ["EDGE boundary"]))
    expected = raw.copy().set_eeg_reference(["R1", "R2"], projection=False, verbose=False)
    expected.pick(["E9", "E1", "E4", "Trigger"])
    expected.filter(0.5, 35, method="iir", phase="zero",
                    iir_params={"order": order, "ftype": "butter", "output": "sos"},
                    skip_by_annotation="edge", verbose=False)
    expected.resample(128, npad="auto", window="hann", verbose=False)
    expected.set_eeg_reference("average", projection=True, verbose=False).apply_proj(verbose=False)
    settings = _settings(method_id, high_pass=0.5, low_pass=35, downsample_rate=128,
                         line_noise_filter_enabled=False, kurtosis_screening_enabled=False)
    actual, _ = preprocess.perform_preprocessing(raw, settings, lambda _: None, recording_contract=contract)
    assert actual is not None, settings.get("_fpvs_preprocessing_error")
    assert actual.ch_names == expected.ch_names and actual.first_samp == expected.first_samp
    np.testing.assert_array_equal(actual.get_data(), expected.get_data())
    assert (actual.info["highpass"], actual.info["lowpass"]) == (0.5, 35)


def _apply(raw, high, low, downsample=None, order=4):
    settings = _settings(f"butterworth_order{order}_zero_phase_v1")
    plan = resolve_pipeline_plan(settings)
    context = SimpleNamespace(raw=raw, high_pass=high, low_pass=low, downsample_rate=downsample,
                              filename_for_log="synthetic", log_func=lambda _: None)
    plan.execute("temporal_filter", None, context)
    return context


@pytest.mark.parametrize("high,low", [(0, 20), (20, None)])
def test_cutoff_halves_signal_amplitude_without_a_phase_shift(high, low):
    rate = 256
    t = np.arange(20 * rate) / rate
    signal = np.sin(2 * np.pi * 20 * t)
    raw = mne.io.RawArray(signal[None, :].copy(), mne.create_info(["Cz"], rate, "eeg"), verbose=False)
    _apply(raw, high, low)
    np.testing.assert_allclose(raw._data[0, 5*rate:15*rate], 0.5 * signal[5*rate:15*rate], atol=1e-11)


@pytest.mark.parametrize("high,low,downsample", [
    (-1, 40, None), (1, 128, None), (float("nan"), 40, None), (5, 4, None), (1, 65, 128),
    (64, None, 128),
])
def test_invalid_cutoffs_fail_before_mutating_data(high, low, downsample):
    raw, _ = _admitted_recording()
    before = raw._data.copy()
    with pytest.raises(PipelineExecutionError, match="cutoff|Nyquist"):
        _apply(raw, high, low, downsample)
    np.testing.assert_array_equal(raw._data, before)


def test_invalid_legacy_fir_cannot_resume_a_prepared_checkpoint(monkeypatch):
    raw, contract = _admitted_recording()
    before = raw.get_data()
    monkeypatch.setattr(preprocess, "checkpoint_identity", lambda *_: pytest.fail("Inspected stale checkpoint"))
    settings = {"high_pass": .05, "low_pass": 40, "downsample_rate": 128,
                "line_noise_filter_enabled": False, "kurtosis_screening_enabled": False}
    processed, _ = preprocess.perform_preprocessing(raw, settings, lambda _: None, recording_contract=contract)
    assert processed is None and "FIR high-pass" in settings["_fpvs_preprocessing_error"]
    np.testing.assert_array_equal(raw.get_data(), before)


def test_spectral_qc_notches_and_export_bind_the_filter_that_ran():
    first, second, *_ = BUTTERWORTH_ORDERS
    default = {"high_pass": 0, "low_pass": 40, "line_noise_frequency_hz": 60}
    settings = _settings(first, **default)
    assert _configured_notch_centers(settings=default, sfreq=256)[1] == ()
    assert _configured_notch_centers(settings=settings, sfreq=256)[1] == (60, 120)
    protocol = _protocol()
    result = resolve_spectral_eligibility(
        protocol=protocol, sampling_rate_hz=256, analyzed_samples=30_720,
        requested_high_pass_hz=0, requested_low_pass_hz=40,
        applied_high_pass_hz=0, applied_low_pass_hz=40,
        applied_notch_centers_hz=(60, 120), filter_method_version=filter_edge_version(settings),
    )
    rows = result.to_rows()
    assert rows and all(row["Applied Filter Method Version"] == first for row in rows)
    assert spectral_eligibility_from_rows(rows, protocol=protocol) == result
    changed = deepcopy(rows)
    for row in changed:
        row["Applied Filter Method Version"] = second
    with pytest.raises(SpectralEligibilityError, match="fingerprint"):
        spectral_eligibility_from_rows(changed, protocol=protocol)
