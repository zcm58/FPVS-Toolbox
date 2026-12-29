from __future__ import annotations

import numpy as np
import pytest

mne = pytest.importorskip("mne")

from Main_App.processing.preprocess import (  # noqa: E402
    PREPROCESSING_ORDER_VERSION,
    _build_preproc_fingerprint,
    perform_preprocessing,
)
from Main_App.processing import preprocess as preprocess_module  # noqa: E402
from Main_App.io.eeg_geometry import (  # noqa: E402
    BIOSEMI64_CHANNELS,
    attach_raw_biosemi64_geometry,
    cached_biosemi64_montage,
)


def _comparison_raw() -> mne.io.RawArray:
    sfreq = 512.0
    samples = int(sfreq * 40)
    rng = np.random.RandomState(20260526)
    t = np.arange(samples) / sfreq
    scalp_names = list(BIOSEMI64_CHANNELS[:4])
    ch_names = ["EXG1", "EXG2", *scalp_names, "Status"]
    ch_types = ["eeg", "eeg", "eeg", "eeg", "eeg", "eeg", "stim"]
    data = np.zeros((len(ch_names), samples), dtype=float)
    data[0] = 0.03 * np.sin(2 * np.pi * 0.7 * t) + 0.004 * rng.randn(samples)
    data[1] = -0.02 * np.sin(2 * np.pi * 0.5 * t) + 0.004 * rng.randn(samples)
    for idx, freq in enumerate([1.2, 6.0, 12.0, 48.0], start=2):
        data[idx] = 1e-6 * (
            np.sin(2 * np.pi * freq * t)
            + 0.2 * np.sin(2 * np.pi * 70 * t)
            + 0.05 * rng.randn(samples)
        )
    data[-1, [512, 2048, 4096, 8192, 12288, 16384]] = [21, 22, 21, 22, 21, 22]
    info = mne.create_info(ch_names=ch_names, sfreq=sfreq, ch_types=ch_types)
    raw = mne.io.RawArray(data, info, verbose=False)
    raw.set_montage(cached_biosemi64_montage(), on_missing="ignore", verbose=False)
    attach_raw_biosemi64_geometry(
        raw,
        electrode_mapping_profile="anatomical_labels",
        retained_channels=scalp_names,
        reference_channels=("EXG1", "EXG2"),
        stim_channel="Status",
    )
    return raw


def _params() -> dict[str, object]:
    return {
        "downsample": 256,
        "downsample_rate": 256,
        "low_pass": 50.0,
        "high_pass": 0.1,
        "reject_thresh": None,
        "ref_channel1": "EXG1",
        "ref_channel2": "EXG2",
        "max_idx_keep": 4,
        "stim_channel": "Status",
        "line_noise_filter_enabled": True,
        "line_noise_frequency_hz": 60,
    }


def _legacy_downsample_then_filter(raw: mne.io.BaseRaw) -> mne.io.BaseRaw:
    raw = raw.copy()
    raw.set_eeg_reference(ref_channels=["EXG1", "EXG2"], projection=False, verbose=False)
    raw.drop_channels(["EXG1", "EXG2"])
    raw.pick_channels([*BIOSEMI64_CHANNELS[:4], "Status"], ordered=False)
    raw.resample(256, npad="auto", window="hann", verbose=False)
    raw.filter(
        0.1,
        50.0,
        method="fir",
        phase="zero-double",
        fir_window="hamming",
        fir_design="firwin",
        l_trans_bandwidth=0.1,
        h_trans_bandwidth=0.1,
        filter_length=8449,
        skip_by_annotation="edge",
        verbose=False,
    )
    raw.set_eeg_reference(ref_channels="average", projection=True, verbose=False)
    raw.apply_proj(verbose=False)
    return raw


def test_filter_runs_before_downsample_and_only_changes_numerics() -> None:
    raw = _comparison_raw()
    logs: list[str] = []

    processed, rejected = perform_preprocessing(
        raw.copy(),
        _params(),
        logs.append,
        "order_compare.bdf",
    )
    assert processed is not None
    assert rejected == 0

    filter_idx = next(i for i, msg in enumerate(logs) if msg.startswith("FILTER_SNAPSHOT"))
    notch_idx = next(
        i for i, msg in enumerate(logs) if msg.startswith("FFT_MULTINOTCH_SMART_SKIP")
    )
    downsample_idx = next(i for i, msg in enumerate(logs) if msg.startswith("Downsample check"))
    assert filter_idx < notch_idx < downsample_idx
    assert "sfreq=512.0" in logs[filter_idx]
    assert "filter_length=16897" in logs[filter_idx]
    assert any(msg == "Filter OK for order_compare.bdf." for msg in logs)

    old_order = _legacy_downsample_then_filter(raw)
    new_data = processed.get_data()
    old_data = old_order.get_data()

    assert processed.ch_names == old_order.ch_names
    assert processed.info["sfreq"] == old_order.info["sfreq"] == 256
    assert new_data.shape == old_data.shape

    diff = new_data - old_data
    assert np.linalg.norm(diff) > 1e-8
    assert not np.allclose(new_data, old_data, rtol=1e-7, atol=1e-10)


def test_filter_then_downsample_order_is_fingerprint_guarded() -> None:
    assert PREPROCESSING_ORDER_VERSION == (
        "filter_then_optional_fft_multinotch_then_downsample_v2"
    )

    fingerprint = _build_preproc_fingerprint(_params())

    assert fingerprint.startswith(
        "order=filter_then_optional_fft_multinotch_then_downsample_v2|"
    )
    assert "|fft_multinotch=True,60,fft_hann_multinotch_v1,0.5,3" in fingerprint


@pytest.mark.parametrize("target", [None, 512, 384])
def test_fir_at_higher_target_rates_matches_full_duration_mne_kernel(target):
    raw = _comparison_raw()
    expected = raw.copy().set_eeg_reference(["EXG1", "EXG2"], projection=False, verbose=False)
    expected.drop_channels(["EXG1", "EXG2"])
    expected.filter(.1, 50., method="fir", phase="zero-double", fir_window="hamming",
                    fir_design="firwin", l_trans_bandwidth=.1, h_trans_bandwidth=.1,
                    filter_length=16897, skip_by_annotation="edge", verbose=False)
    if target == 384:
        expected.resample(target, npad="auto", window="hann", verbose=False)
    expected.set_eeg_reference("average", projection=True, verbose=False).apply_proj(verbose=False)
    params = dict(_params(), downsample_rate=target, line_noise_filter_enabled=False)
    processed, _ = perform_preprocessing(raw, params, lambda _: None)
    assert processed is not None, params.get("_fpvs_preprocessing_error")
    assert processed.info["highpass"] == .1 and processed.info["lowpass"] == 50.
    np.testing.assert_array_equal(processed.get_data(), expected.get_data())


def test_effective_multinotch_runs_between_fir_and_downsample() -> None:
    params = _params()
    params["low_pass"] = 100.0
    logs: list[str] = []

    processed, rejected = perform_preprocessing(
        _comparison_raw(),
        params,
        logs.append,
        "notch_order.bdf",
    )

    assert processed is not None
    assert rejected == 0
    filter_idx = next(i for i, msg in enumerate(logs) if msg.startswith("FILTER_APPLIED"))
    notch_idx = next(i for i, msg in enumerate(logs) if msg.startswith("FFT_MULTINOTCH_APPLIED"))
    downsample_idx = next(i for i, msg in enumerate(logs) if msg.startswith("Downsample check"))
    assert filter_idx < notch_idx < downsample_idx
    assert "requested_hz=60,120,180" in logs[notch_idx]
    assert "applied_hz=60" in logs[notch_idx]
    assert params["_fpvs_fft_multinotch_applied_centers_hz"] == [60.0]


def test_disabled_multinotch_bypasses_helper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    params = _params()
    params["line_noise_filter_enabled"] = False
    params["line_noise_frequency_hz"] = "ignored while disabled"

    def _unexpected_multinotch(*args: object, **kwargs: object) -> None:
        raise AssertionError("Disabled multi-notch must not call the numerical helper")

    monkeypatch.setattr(
        preprocess_module,
        "apply_fft_multinotch",
        _unexpected_multinotch,
    )
    processed, rejected = perform_preprocessing(
        _comparison_raw(),
        params,
        lambda _message: None,
        "notch_disabled.bdf",
    )

    assert processed is not None
    assert rejected == 0


def _fail(*args, **kwargs):
    raise OSError("injected signal stage failure")


@pytest.mark.parametrize("op", ["initial", "average", "apply", "resample", "inactive", "wrong_rate", "wrong_length"])
def test_required_signal_stage_failure_stops_processing(op, monkeypatch):
    raw = _comparison_raw()
    config = _params()
    config.update(high_pass=None, low_pass=None, line_noise_filter_enabled=False)
    if op == "initial":
        monkeypatch.setattr(preprocess_module, "try_bounded_initial_reference", lambda *_: False)
    if op in {"initial", "average"}:
        original = raw.set_eeg_reference

        def inject(**kwargs):
            if (kwargs.get("ref_channels") == "average") == (op == "average"):
                _fail()
            return original(**kwargs)

        monkeypatch.setattr(raw, "set_eeg_reference", inject)
    elif op in {"apply", "inactive"}:
        monkeypatch.setattr(raw, "apply_proj", _fail if op == "apply" else lambda **kw: raw)
    elif op == "resample":
        monkeypatch.setattr(preprocess_module, "resample_raw", _fail)
    else:
        def broken(raw, rate, **kwargs):
            if op == "wrong_length":
                with raw.info._unlock():
                    raw.info["sfreq"] = rate
            return raw

        monkeypatch.setattr(preprocess_module, "resample_raw", broken)
    result, _ = preprocess_module.perform_preprocessing(raw, config, lambda *_: None, "synthetic.bdf")
    assert result is None
    reason = config["_fpvs_preprocessing_error"].lower()
    assert ("reference" if op in {"initial", "average", "apply", "inactive"} else "resampl") in reason


def test_single_electrode_cannot_reference_itself():
    params = dict(_params(), max_idx_keep=1, kurtosis_screening_enabled=False)
    result, _ = preprocess_module.perform_preprocessing(_comparison_raw(), params, lambda *_: None)
    assert result is None
    assert "at least two" in params["_fpvs_preprocessing_error"]


@pytest.mark.parametrize("label", ["BAD_ACQ_SKIP", "Bad_Acq_Skip boundary", "  BAD_ACQ_SKIP "])
def test_acquisition_skip_cannot_be_processed_as_contiguous(label):
    raw = _comparison_raw()
    raw.set_annotations(mne.Annotations([5.0], [1.0], [label]))
    params = _params()
    result, _ = preprocess_module.perform_preprocessing(raw, params, lambda *_: None)
    assert result is None
    assert "BAD_ACQ_SKIP" in params["_fpvs_preprocessing_error"]


@pytest.mark.parametrize("rate", [None, 512, 1024, 256, 250])
def test_valid_downsample_or_noop_and_reference_evidence(rate):
    raw = _comparison_raw()
    config = dict(_params(), high_pass=None, low_pass=None, downsample_rate=rate)
    processed, _ = preprocess_module.perform_preprocessing(raw, config, lambda *_: None)
    assert processed is not None, config.get("_fpvs_preprocessing_error")
    expected = min(rate or 512, 512)
    assert processed.info["sfreq"] == expected and processed.n_times == expected * 40
    np.testing.assert_allclose(processed.get_data(picks="eeg").mean(axis=0), 0.0, atol=1e-13)
    from Main_App.diagnostics.audit import end_preproc_audit

    audit = end_preproc_audit(processed, config, filename="synthetic.bdf")
    assert audit["ref_applied"] and audit["ref_chans"] == ["EXG1", "EXG2"]
    assert audit["average_reference_applied"] is True


def test_downsample_alias_uses_same_grid_and_samples():
    explicit = _params()
    alias = _params()
    del alias["downsample_rate"]
    reference, _ = preprocess_module.perform_preprocessing(_comparison_raw(), explicit, lambda *_: None)
    candidate, _ = preprocess_module.perform_preprocessing(_comparison_raw(), alias, lambda *_: None)
    assert candidate.info["sfreq"] == reference.info["sfreq"] == 256
    np.testing.assert_array_equal(candidate.get_data(), reference.get_data())


def test_acquired_reference_does_not_request_the_legacy_pair_in_audits():
    from Main_App.diagnostics.audit import end_preproc_audit, start_preproc_audit
    from Main_App.processing.onset_epochs import ACQUIRED_REFERENCE
    from Main_App.processing.pipeline_plan import default_pipeline_config
    from Main_App.processing.signal_admission import signal_evidence

    settings = dict(_params(), processing_pipeline=default_pipeline_config(), low_pass=None, high_pass=None)
    settings["processing_pipeline"]["methods"]["initial_reference"] = ACQUIRED_REFERENCE
    raw = _comparison_raw()
    before = start_preproc_audit(raw, settings)
    processed, _ = perform_preprocessing(raw, settings, lambda *_: None)
    assert processed is not None, settings.get("_fpvs_preprocessing_error")
    after = end_preproc_audit(processed, settings, filename="acquired.bdf")
    assert signal_evidence(processed, settings)["initial_reference_mode"] == "as_acquired"
    for audit in (before, after):
        assert audit["reference_requested"] is False
        assert audit["ref_chans"] is None
    assert after["average_reference_applied"] is True


def test_actual_audit_compares_scalp_channels_and_reports_requested_and_observed_filters():
    from Main_App.diagnostics.audit import compare_preproc, end_preproc_audit, format_audit_summary, start_preproc_audit

    raw, config = _comparison_raw(), _params()
    before = start_preproc_audit(raw, config)
    processed, _ = perform_preprocessing(raw, config, lambda *_: None)
    assert processed is not None, config.get("_fpvs_preprocessing_error")
    audit = end_preproc_audit(processed, config, filename="test.bdf", events_info={"n_events": 6, "source": "stim"})
    assert audit["n_channels"] == 5 and audit["n_scalp_channels"] == 4
    assert not compare_preproc(before, audit, config)
    assert any("channel cap 3" in warning for warning in compare_preproc(before, audit, {**config, "max_idx_keep": 3}))
    line, warning = format_audit_summary(audit)
    assert not warning
    for text in ("DS req=256.0Hz act=256.0Hz", "HP req=0.1Hz act=0.1Hz", "LP req=50.0Hz act=50.0Hz",
                 "ref req=('EXG1', 'EXG2')", "ch req=≤4 act=4", "events req_stim='Status' act=6"):
        assert text in line


@pytest.mark.parametrize("annotations", [True, False])
def test_audit_distinguishes_scalp_telemetry_and_admitted_annotation_events(annotations):
    from Main_App.diagnostics.audit import compare_preproc, end_preproc_audit, format_audit_summary
    from Main_App.projects.hardware import confirm_hardware_selection

    settings = confirm_hardware_selection({}, "unicorn", confirmed_change=True)
    if annotations:
        settings["recording_event_policy"] = {"authority": "annotations", "numeric_annotations": True}
        settings["acquisition_profile"]["event_decoder_id"] = "explicit_annotations"
    names = ["Fz", "C3", "Cz", "C4", "Pz", "PO7", "Oz", "PO8", "CNT", "VALID", "DT"]
    kinds = ["eeg"] * 8 + ["misc"] * 3
    if not annotations:
        names.append("Status")
        kinds.append("stim")
    info = mne.create_info(names, 250, kinds)
    raw = mne.io.RawArray(np.zeros((len(names), 250)), info, verbose=False)
    events = {"n_events": 9, "source": "canonical", "stim_channel": "Status"}
    audit = end_preproc_audit(raw, settings, filename="test.bdf", events_info=events)
    assert not compare_preproc(None, audit, settings, events_info=events)
    assert audit["n_channels"] == len(names) and audit["n_scalp_channels"] == 8
    line, warning = format_audit_summary(audit)
    assert not warning and "ch req=≤8 act=8" in line and "kurtosis=off" in line
    assert ("source=annotations act=9" if annotations else "req_stim='Status' act=9") in line


@pytest.mark.parametrize("edge", [False, True])
def test_fir_length_warning_uses_continuous_segments_before_downsampling(edge):
    from Main_App.diagnostics.audit import format_audit_summary

    raw, settings = _comparison_raw(), _params()
    if edge:
        raw.set_annotations(mne.Annotations([36], [0], ["EDGE boundary"]))
    before = preprocess_module.begin_preproc_audit(raw, settings, "test.bdf")
    processed, rejected = perform_preprocessing(raw, settings, lambda *_: None)
    assert processed is not None, settings.get("_fpvs_preprocessing_error")
    audit, problems = preprocess_module.finalize_preproc_audit(
        before, processed, settings, "test.bdf", events_info={"n_events": 6}, n_rejected=rejected,
    )
    assert not problems
    assert audit["fir_length_samples"] == 16897
    assert audit["shortest_fir_segment_samples"] == (2048 if edge else 20480)
    line, warning = format_audit_summary(audit)
    assert warning == edge
    if edge:
        assert "test.bdf" in line and "16897" in line and "2048" in line


@pytest.mark.parametrize("length,warn", [(8448, True), (8449, False), (8450, False)])
def test_historical_cache_uses_original_grid_not_duration_of_analyzed_crop(length, warn):
    from Main_App.diagnostics.audit import format_audit_summary

    raw = _comparison_raw()
    settings = dict(_params(), _fpvs_fir_applied=True, _fpvs_source_analysis_span_plan={
        "source_grid": {"sfreq_hz": 256, "n_times": length},
    })
    audit, _ = preprocess_module.finalize_preproc_audit({"sfreq": 256}, raw, settings, "cached.bdf")
    assert format_audit_summary(audit)[1] == warn
    settings["_fpvs_fir_applied"] = False
    audit, _ = preprocess_module.finalize_preproc_audit({"sfreq": 256}, raw, settings, "cached.bdf")
    assert "fir_length_samples" not in audit


def test_native_noop_does_not_report_an_upsample_as_missing():
    from Main_App.diagnostics.audit import compare_preproc

    before, after = {"sfreq": 250}, {"sfreq": 250}
    assert not any("downsample" in problem for problem in compare_preproc(
        before, after, {"downsample_rate": 256},
    ))


@pytest.mark.parametrize("matching_acquisition", [False, True])
def test_requested_fir_exception_stops_even_with_matching_header(monkeypatch, matching_acquisition):
    raw = _comparison_raw()
    if matching_acquisition:
        with raw.info._unlock():
            raw.info.update(highpass=0.1, lowpass=50.0)
    params = {**_params(), "_fpvs_fir_applied": True}
    logs = []

    def fail(*args, **kwargs):
        raise OSError("synthetic FIR failure")

    monkeypatch.setattr(preprocess_module, "filter_raw_with_prepared_fir", fail)
    result, _ = preprocess_module.perform_preprocessing(raw, params, logs.append, "example.bdf")
    assert result is None
    assert params.get("_fpvs_fir_applied") is not True
    error = params["_fpvs_preprocessing_error"]
    for fragment in ("synthetic FIR failure", "example.bdf", "512", "256", "0.1", "50.0"):
        assert fragment in error
    assert not any("Downsample check" in line for line in logs)


@pytest.mark.parametrize("edge", [float("nan"), 50 + 1e-7])
def test_invalid_fir_edge_stops_before_resampling_even_without_notch(monkeypatch, edge):
    def wrong_edge(raw, *args, **kwargs):
        with raw.info._unlock():
            raw.info.update(highpass=0.1, lowpass=edge)
        return raw

    monkeypatch.setattr(preprocess_module, "filter_raw_with_prepared_fir", wrong_edge)
    params = dict(_params(), line_noise_filter_enabled=False)
    logs = []
    result, _ = perform_preprocessing(_comparison_raw(), params, logs.append)
    assert result is None
    assert "filtering failed" in params["_fpvs_preprocessing_error"]
    assert not params.get("_fpvs_fir_applied")
    assert not any("Downsample check" in line for line in logs)
