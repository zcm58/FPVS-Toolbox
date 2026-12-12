"""Required reference stages and realized sample grids must survive replay."""

from __future__ import annotations

import json

import mne
import numpy as np
import pytest

from Main_App.diagnostics.audit import end_preproc_audit
from Main_App.processing import preprocess
from tests.processing.test_filter_downsample_order import _comparison_raw, _params
from tests.processing.test_fir_admission import _replay


def _fail(*args, **kwargs):
    raise OSError("injected signal stage failure")


@pytest.mark.parametrize("op", ["initial", "average", "apply", "resample", "inactive", "wrong_rate", "wrong_length"])
def test_required_signal_stage_failure_stops_processing(op, monkeypatch):
    raw = _comparison_raw()
    config = _params()
    config.update(high_pass=None, low_pass=None, line_noise_filter_enabled=False)
    if op == "initial":
        monkeypatch.setattr(preprocess, "try_bounded_initial_reference", lambda *_: False)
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
        monkeypatch.setattr(preprocess, "resample_raw", _fail)
    else:
        def broken(raw, rate, **kwargs):
            if op == "wrong_length":
                with raw.info._unlock():
                    raw.info["sfreq"] = rate
            return raw

        monkeypatch.setattr(preprocess, "resample_raw", broken)
    result, _ = preprocess.perform_preprocessing(raw, config, lambda *_: None, "synthetic.bdf")
    assert result is None
    reason = config["_fpvs_preprocessing_error"].lower()
    assert ("reference" if op in {"initial", "average", "apply", "inactive"} else "resampl") in reason


def test_single_electrode_cannot_reference_itself():
    params = dict(_params(), max_idx_keep=1, kurtosis_screening_enabled=False)
    result, _ = preprocess.perform_preprocessing(_comparison_raw(), params, lambda *_: None)
    assert result is None
    assert "at least two" in params["_fpvs_preprocessing_error"]


@pytest.mark.parametrize("label", ["BAD_ACQ_SKIP", "Bad_Acq_Skip boundary", "  BAD_ACQ_SKIP "])
def test_acquisition_skip_cannot_be_processed_as_contiguous(label):
    raw = _comparison_raw()
    raw.set_annotations(mne.Annotations([5.0], [1.0], [label]))
    params = _params()
    result, _ = preprocess.perform_preprocessing(raw, params, lambda *_: None)
    assert result is None
    assert "BAD_ACQ_SKIP" in params["_fpvs_preprocessing_error"]


@pytest.mark.parametrize("rate", [None, 512, 1024, 256, 250])
def test_valid_downsample_or_noop_and_reference_evidence(rate):
    raw = _comparison_raw()
    config = dict(_params(), high_pass=None, low_pass=None, downsample_rate=rate)
    processed, _ = preprocess.perform_preprocessing(raw, config, lambda *_: None)
    assert processed is not None, config.get("_fpvs_preprocessing_error")
    expected = min(rate or 512, 512)
    assert processed.info["sfreq"] == expected and processed.n_times == expected * 40
    np.testing.assert_allclose(processed.get_data(picks="eeg").mean(axis=0), 0.0, atol=1e-13)
    audit = end_preproc_audit(processed, config, filename="synthetic.bdf")
    assert audit["ref_applied"] and audit["ref_chans"] == ["EXG1", "EXG2"]
    assert audit["average_reference_applied"] is True


@pytest.mark.parametrize("fault", ["resample", "apply", "damaged_signal", "missing_reference"])
@pytest.mark.parametrize("cache", [True, False])
def test_waveform_admission_rejects_failures_before_reuse(tmp_path, monkeypatch, cache, fault):
    prepare = _replay(tmp_path)
    with monkeypatch.context() as patch:
        if fault == "resample":
            patch.setattr(preprocess, "resample_raw", _fail)
        elif fault == "apply":
            patch.setattr(mne.io.BaseRaw, "apply_proj", _fail)
        else:
            original = preprocess.perform_preprocessing

            def damaged(*args, **kwargs):
                raw, count = original(*args, **kwargs)
                if fault == "damaged_signal":
                    raw._data[0, 33] += 1e-4
                else:
                    kwargs["params"].pop("_fpvs_average_reference_applied", None)
                return raw, count

            patch.setattr(preprocess, "perform_preprocessing", damaged)
        with pytest.raises(ValueError, match="reference|resampl"):
            prepare(enable_preprocessed_cache=cache)
    assert not list((tmp_path / ".fpvs_cache" / "preprocessed").glob("*.json"))
    assert prepare().evidence["preprocessed_cache_status"] == "stored"


@pytest.mark.parametrize("problem", ["missing", "altered"])
def test_cache_cannot_restore_missing_or_changed_signal_proof(tmp_path, problem):
    prepare = _replay(tmp_path)
    original = prepare()
    cache = tmp_path / ".fpvs_cache" / "preprocessed"
    meta, = cache.glob("*.json")
    manifest = json.loads(meta.read_text(encoding="utf8"))
    if problem == "missing":
        manifest.pop("signal_evidence", None)
    else:
        manifest["signal_evidence"]["n_times"] += 1
    meta.write_text(json.dumps(manifest), encoding="utf8")
    refreshed = prepare()
    assert refreshed.evidence["preprocessed_cache_status"] == "stored"
    np.testing.assert_array_equal(original.total, refreshed.total)
    assert prepare().evidence["preprocessed_cache_status"] == "hit"


def test_downsample_alias_uses_same_grid_and_samples():
    explicit = _params()
    alias = _params()
    del alias["downsample_rate"]
    reference, _ = preprocess.perform_preprocessing(_comparison_raw(), explicit, lambda *_: None)
    candidate, _ = preprocess.perform_preprocessing(_comparison_raw(), alias, lambda *_: None)
    assert candidate.info["sfreq"] == reference.info["sfreq"] == 256
    np.testing.assert_array_equal(candidate.get_data(), reference.get_data())


@pytest.mark.parametrize("target,proof,expected", [
    (256, True, "completed"),
    (256, False, "changed_settings"),
    (256, None, "changed_settings"),
    (512, True, "changed_settings"),
    (512, None, "changed_settings"),
])
def test_incremental_recording_needs_correct_grid_and_final_reference(tmp_path, target, proof, expected):
    from Main_App.io.eeg_geometry import biosemi64_geometry_identity
    from Main_App.processing.processing_ledger import classify_processing_inputs, record_processing_results
    from tests.processing.test_processing_ledger import _project_with_raw, _settings, _write_expected_outputs

    project, info = _project_with_raw(tmp_path)
    settings = _settings()
    plan = classify_processing_inputs(project, [info], settings, project.event_map)
    _write_expected_outputs(plan)
    audit = {
        "source_analysis_span_plan": {"source_grid": {"sfreq_hz": 512}},
        "realized_analysis_span_plan": {"target_grid": {"sfreq_hz": target}},
        "fir_applied": True,
    }
    if proof is not None:
        audit.update(average_reference_applied=proof, reference_requested=True, ref_applied=True)
    record_processing_results(
        project, plan,
        [{"status": "ok", "geometry": biosemi64_geometry_identity(),
          "file": str(info.path), "audit": audit}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )
    check = classify_processing_inputs(project, [info], settings, project.event_map)
    assert check.states[0].status == expected
    if expected != "completed":
        assert ("sampling" if target == 512 else "reference") in check.states[0].reason


@pytest.mark.parametrize("issue", ["acquisition_skip", "inactive", "common_mode", "nonfinite"])
def test_unchanged_metadata_cannot_override_damaged_warm_samples(monkeypatch, tmp_path, issue):
    prepare = _replay(tmp_path)
    original = prepare()
    reader = mne.io.read_raw_fif
    injected = []

    def damaged(path, *args, **kwargs):
        raw = reader(path, *args, **kwargs)
        if str(path).endswith("_raw.fif") and "preprocessed" in str(path):
            injected.append(True)
            if issue == "acquisition_skip":
                raw.set_annotations(mne.Annotations([3.0], [1.0], ["BAD_ACQ_SKIP"]))
            elif issue == "inactive":
                raw.info["projs"][0]["active"] = False
            elif issue == "common_mode":
                raw._data[0, -1] += 1e-5
            else:
                raw._data[0, 0] = np.nan
        return raw

    with monkeypatch.context() as patch:
        patch.setattr(mne.io, "read_raw_fif", damaged)
        regenerated = prepare()
    assert injected == [True]
    assert regenerated.evidence["preprocessed_cache_status"] == "stored"
    assert prepare().evidence["preprocessed_cache_status"] == "hit"
    np.testing.assert_array_equal(original.total, regenerated.total)


def test_native_noop_does_not_report_an_upsample_as_missing():
    from Main_App.diagnostics.audit import compare_preproc

    before, after = {"sfreq": 250}, {"sfreq": 250}
    assert not any("downsample" in problem for problem in compare_preproc(
        before, after, {"downsample_rate": 256},
    ))
