from types import SimpleNamespace

import mne
import numpy as np
import pytest

from Main_App.processing import ica_artifact_review as stage
from Main_App.processing.ica_review_store import available_reviews, load_evidence
from Main_App.processing.ica_settings import ICA_KEY, normalize_ica_settings, recording_ica_settings


def _case(tmp_path):
    rng = np.random.default_rng(12)
    names = ["Fz", "Cz", "Pz", "Oz", "F3", "Status"]
    info = mne.create_info(names, 128., ["eeg"] * 5 + ["stim"])
    t = np.arange(2200) / 128.
    sources = np.vstack([np.sin(t * 18), rng.laplace(size=t.size), np.sign(np.cos(t))])
    data = np.vstack([rng.normal(size=(3, 3)) @ sources, np.zeros_like(t), rng.normal(size=t.size)]) * 1e-6
    raw = mne.io.RawArray(np.vstack([data, (t % 1 == 0) * 51]), info, first_samp=768, verbose=False)
    raw.set_montage("standard_1020", on_missing="ignore", verbose=False)
    raw.info["bads"] = ["F3"]
    params = {"project_root": str(tmp_path), "_fpvs_recording_id": "R1",
              "_fpvs_source_file_path": str(tmp_path / "one.bdf"),
              ICA_KEY: {"max_iter": 15}}
    contract = SimpleNamespace(scalp_channels=lambda r: names[:-1], initial_reference_channels=[],
                               geometry_fingerprint="")
    return raw, params, contract


def _reviews(root, config):
    canonical = normalize_ica_settings(config)
    canonical.pop("reviews")
    return available_reviews(root, canonical)


def _prepare(raw, params, contract):
    with pytest.raises(ValueError, match="Review ICA components"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    matches = _reviews(params["project_root"], params[ICA_KEY])
    return next((folder, idx) for folder, idx in matches if idx["recording_id"] == params["_fpvs_recording_id"])


def test_reviewed_fit_preserves_markers_flat_bad_channels_and_empty_decisions(tmp_path, monkeypatch):
    raw, params, contract = _case(tmp_path)
    before = raw.get_data()
    folder, index = _prepare(raw, params, contract)
    assert index["channels"] == ["Fz", "Cz", "Pz"]
    evidence = load_evidence(folder, index)
    assert evidence["weights"].shape == (3, 3)
    assert evidence["trace"].shape[1] == len(evidence["times"])
    assert evidence["psd"].shape[1] == len(evidence["freq"])
    np.testing.assert_array_equal(raw.get_data(), before)
    monkeypatch.setattr(stage, "_fit", lambda *args: pytest.fail("A valid reviewed fit should be reused"))
    decision = {"fit_id": index["fit_id"], "exclude": []}
    params[ICA_KEY]["reviews"] = {"R1": decision}
    stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    np.testing.assert_array_equal(raw.get_data(), before)
    decision["exclude"] = [3]
    with pytest.raises(ValueError, match="retain at least one"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    decision["exclude"] = [0, 1, 2]
    with pytest.raises(ValueError, match="retain at least one"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    decision["exclude"] = [0]
    stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    assert not np.array_equal(raw.get_data()[:3], before[:3])
    np.testing.assert_array_equal(raw.get_data()[3:], before[3:])
    assert raw.first_samp == 768


@pytest.mark.parametrize("change", ["samples", "source", "recording", "solver", "order", "bads", "annotations", "coordinates", "frame"])
def test_old_decision_never_transfers(tmp_path, change):
    raw, params, contract = _case(tmp_path)
    _, first = _prepare(raw, params, contract)
    review = {"fit_id": first["fit_id"], "exclude": [0]}
    params[ICA_KEY]["reviews"] = {"R1": review, "R2": review}
    if change == "samples":
        raw._data[0, 1] += 1e-6
    elif change == "source":
        params["_fpvs_source_file_path"] = str(tmp_path / "another" / "one.bdf")
    elif change == "recording":
        params["_fpvs_recording_id"] = "R2"
    elif change == "solver":
        params[ICA_KEY]["method"] = "infomax"
    elif change == "order":
        raw.reorder_channels(["Cz", "Fz", *raw.ch_names[2:]])
    elif change == "bads":
        raw.info["bads"] = []
    elif change == "annotations":
        raw.set_annotations(mne.Annotations([2], [1], ["BAD_blink"]))
    elif change == "coordinates":
        raw.info["chs"][0]["loc"][1] += 0.01
    elif change == "frame":
        from mne.io.constants import FIFF
        raw.info["chs"][0]["coord_frame"] = FIFF.FIFFV_COORD_UNKNOWN
    original = raw.get_data()
    with pytest.raises(ValueError, match="Review ICA components"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    np.testing.assert_array_equal(raw.get_data(), original)


@pytest.mark.parametrize("config", [{"schema_version": "99"}, {"method": "unknown"}, {"learning_rate": 0}, {"learning_rate": True},
                                    {"anneal_step": 1.1}, {"max_iter": 2.1},
                                    {"reviews": {"r": {"fit_id": "x"*64, "exclude": []}}}])
def test_invalid_scientific_options_rejected(config):
    with pytest.raises(ValueError):
        normalize_ica_settings(config)


def test_only_current_recording_in_cache_projection():
    entry = {"fit_id": "a" * 64, "exclude": [1]}
    assert recording_ica_settings({"reviews": {"a": entry, "b": entry}}, "a")["reviews"] == {"a": entry}


def test_review_list_requires_current_source_and_recording_identity(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    from Main_App.processing import recording_discovery
    from Main_App.processing.ica_review_store import available_project_reviews

    raw, params, contract = _case(tmp_path)
    Path(params["_fpvs_source_file_path"]).write_bytes(b"first")
    _, old = _prepare(raw, params, contract)
    replacement = tmp_path / "replacement" / old["label"]
    replacement.parent.mkdir()
    replacement.write_bytes(b"second")
    params["_fpvs_source_file_path"] = str(replacement)
    with pytest.raises(ValueError, match="Review ICA components"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    rows = [SimpleNamespace(path=params["_fpvs_source_file_path"], recording_id="r1", subject_id="P")]
    monkeypatch.setattr(recording_discovery, "prepare_batch_file_infos", lambda _: rows)
    project = SimpleNamespace(project_root=tmp_path)
    [(_, current)] = available_project_reviews(project, old["settings"])
    assert current["fit_id"] != old["fit_id"]
    rows[0].recording_id = "another-visit"
    assert available_project_reviews(project, old["settings"]) == []
    rows[0].recording_id = "r1"
    previous = replacement.stat()
    swap = replacement.with_suffix(".tmp")
    swap.write_bytes(b"other!")
    swap.replace(replacement)
    os.utime(replacement, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    assert replacement.stat().st_size == previous.st_size
    assert available_project_reviews(project, old["settings"]) == []


def test_window_sampling_uses_only_retained_time_and_covers_long_files():
    spans = [(0, 10_000), (30_000, 50_000)]
    windows = stage._ranges(spans, 3000, 64)
    assert sum(b - a for a, b in windows) == 3000
    assert all(any(x <= a < b <= y for x, y in spans) for a, b in windows)
    assert windows[0][0] < 10_000 and windows[-1][-1] > 40_000


def test_too_little_rank_fails_before_recording_can_change(tmp_path):
    raw, params, contract = _case(tmp_path)
    raw._data[1:5] = raw._data[0]
    before = raw.get_data()
    with pytest.raises(ValueError, match="two independent"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    np.testing.assert_array_equal(raw.get_data(), before)


def test_shared_preflight_and_processing_entry_use_same_fit(tmp_path):
    from copy import deepcopy
    from Main_App.processing.preprocess import perform_preprocessing, prepare_kurtosis_review_evidence
    from tests.processing.test_preprocess_kurtosis_gate import _raw, _params

    source = tmp_path / "test.bdf"
    source.write_bytes(b"synthetic")
    raw = _raw()
    params = {**_params(source), "project_root": str(tmp_path), "enable_kurtosis_checkpoint_cache": False,
              "kurtosis_auto_interpolate_all": True, ICA_KEY: {"max_iter": 5}}
    pending = deepcopy(params)
    result, _ = perform_preprocessing(raw.copy(), pending, lambda *_: None)
    assert result is None and "Review ICA components" in pending["_fpvs_preprocessing_error"]
    _, index = _reviews(tmp_path, params[ICA_KEY])[0]
    decision = {"fit_id": index["fit_id"], "exclude": []}
    params[ICA_KEY]["reviews"] = {index["recording_id"].lower(): decision}
    assert prepare_kurtosis_review_evidence(raw, deepcopy(params), lambda *_: None)
    processed, _ = perform_preprocessing(raw.copy(), deepcopy(params), lambda *_: None)
    default = deepcopy(params)
    default.pop(ICA_KEY)
    baseline, _ = perform_preprocessing(raw.copy(), default, lambda *_: None)
    np.testing.assert_array_equal(processed.get_data(), baseline.get_data())



def test_real_worker_and_kurtosis_preflight_return_actionable_review(tmp_path):
    from Main_App.processing.kurtosis_review_scan import scan_kurtosis_review
    from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events
    from Main_App.processing.processing_controller import RawFileInfo
    from Main_App.projects import EXPECTED_CYCLES_SOURCE_MANUAL, FrequencyProtocol
    from Main_App.workers.process_runner import _run_full_pipeline_for_file
    from tests.processing.test_multi_hardware_bids_integration import _bdf_recording

    path, events, params, _, rate, _ = _bdf_recording(tmp_path, "active_two")
    protocol = FrequencyProtocol.from_recurrence(8, 4, expected_analyzed_oddball_cycles=128,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL)
    event_map = {"Faces": 21}
    plan = plan_preflight_qc_events(events=events.astype(int), event_map=event_map, sfreq=rate,
                                    n_times=80 * rate, frequency_protocol=protocol).to_payload()
    plans = {str(path.resolve()): plan}
    params.update(frequency_protocol=protocol, _fpvs_preflight_event_plans_by_file=plans,
                  kurtosis_screening_enabled=True, reject_thresh=5., max_idx_keep=20,
                  max_chan_idx_keep=20, kurtosis_auto_interpolate_all=True)
    params[ICA_KEY] = {"max_iter": 4}
    scan = scan_kurtosis_review([RawFileInfo(path, "P01", "control")], params, event_map=event_map,
                                reviewed_event_plans_by_file=plans, max_workers=1)
    assert len(scan.errors) == 1
    expected = f"Review ICA components for {path.name} in Guided Setup"
    assert expected in scan.errors[0].error
    result = _run_full_pipeline_for_file(path, params, event_map, tmp_path, tmp_path)
    assert result["status"] == "error" and expected in result["error"], result
    assert not list(tmp_path.rglob("*.fpvs"))
    _, index = _reviews(tmp_path, params[ICA_KEY])[0]
    params[ICA_KEY]["reviews"] = {"P01": {"fit_id": index["fit_id"], "exclude": []}}
    scan = scan_kurtosis_review([RawFileInfo(path, "P01", "control")], params, event_map=event_map,
                                reviewed_event_plans_by_file=plans, max_workers=1)
    assert not scan.errors, scan.errors
    result = _run_full_pipeline_for_file(path, params, event_map, tmp_path, tmp_path)
    assert result["status"] == "ok" and result["export_receipts"], result



def test_compromised_or_incomplete_review_evidence_never_authorizes_different_fit(tmp_path):
    from Main_App.processing.ica_review_store import load_evidence

    raw, params, contract = _case(tmp_path)
    folder, index = _prepare(raw, params, contract)
    path = folder / (index["evidence_hash"] + ".npz")
    path.write_bytes(b"broken preview")
    with pytest.raises(ValueError, match="evidence changed"):
        load_evidence(folder, index)
    _prepare(raw, params, contract)
    assert _reviews(tmp_path, params[ICA_KEY])
    params["_fpvs_kurtosis_checkpoint_should_cancel"] = lambda: True
    before = raw.get_data()
    with pytest.raises(RuntimeError, match="cancelled"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    np.testing.assert_array_equal(before, raw.get_data())


def test_training_copy_skips_acquisition_edges_and_zero_duration_joins(tmp_path):
    raw, _, _ = _case(tmp_path)
    raw.set_annotations(mne.Annotations([3., 10.], [2., 0.], ["EDGE gap", "EDGE boundary"]))
    assert stage._training_intervals(raw, [(0, raw.n_times)], raw.n_times, 2) == [
        (0, 3 * 128), (5 * 128, 10 * 128), (10 * 128, raw.n_times)]


def test_ica_uses_retained_eeg_when_all_distributed_windows_are_bad(tmp_path, monkeypatch):
    raw, params, contract = _case(tmp_path)
    before = raw.get_data()
    monkeypatch.setattr(stage, "_MAX_TRAIN_SAMPLES", 1024)
    [(left, right)] = stage._ranges([(0, raw.n_times)], 1024, raw.info["sfreq"])
    raw.set_annotations(mne.Annotations([left / 128], [(right - left) / 128], ["BAD movement"]))
    _, index = _prepare(raw, params, contract)
    assert index["fit_samples"] == 1024
    assert len(index["training_ranges"]) == 2
    assert all(stop <= left or start >= right for start, stop in index["training_ranges"])
    np.testing.assert_array_equal(raw.get_data(), before)
    raw.set_annotations(mne.Annotations([0], [raw.n_times / 128], ["BAD movement"]))
    with pytest.raises(ValueError, match="continuous intervals"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)


def test_reviewed_removal_matches_mne_and_preserves_untargeted_signal(tmp_path, monkeypatch):
    from Main_App.processing.ica_review_store import load_model

    raw, params, contract = _case(tmp_path)
    # Exercise uneven chunks at a nonzero acquisition sample.
    monkeypatch.setattr(stage, "_APPLY_CHUNK", 503)
    folder, index = _prepare(raw, params, contract)
    model = load_model(folder, index)
    source = model.get_sources(raw).get_data()
    component = np.argmax(np.abs(np.corrcoef(source, np.sin(raw.times * 18))[:-1, -1]))
    original = raw.get_data()
    expected = model.apply(raw.copy(), exclude=[int(component)], verbose=False).get_data()
    params[ICA_KEY]["reviews"] = {"R1": {"fit_id": index["fit_id"], "exclude": [int(component)]}}
    stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    np.testing.assert_allclose(raw.get_data(), expected, rtol=1e-12, atol=1e-18)
    np.testing.assert_array_equal(raw.get_data()[3:], original[3:])
    cleaned = model.get_sources(raw).get_data()
    assert np.std(cleaned[component]) < 1e-9 * np.std(source[component])
    np.testing.assert_allclose(np.delete(cleaned, component, axis=0), np.delete(source, component, axis=0),
                               rtol=1e-10, atol=1e-12)


def test_disconnected_training_channels_cannot_become_roundoff_components(tmp_path):
    raw, params, _ = _case(tmp_path)
    spans = [(400, 800), (1200, 1600)]
    config = normalize_ica_settings(params[ICA_KEY])
    # A disconnected electrode can hold a different DC value during each stimulus.
    for start, stop in spans:
        raw._data[0, start:stop] = start * 1e-9
    _, arrays, details = stage._fit(raw, [0, 1, 2], config, spans)
    assert details["channels"] == ["Cz", "Pz"]
    assert arrays["xy"].shape == (2, 2)
    # Older fits that included the disconnected electrode require fresh evidence.
    legacy = {"channels": ["Fz", "Cz", "Pz"], "training_ranges": spans}
    assert not stage._legacy_fit_has_training_signals(raw, legacy)
    assert stage._legacy_fit_has_training_signals(raw, {**legacy, "channels": ["Cz", "Pz"]})
    for start, stop in spans:
        raw._data[1:3, start:stop] = np.array([[2.], [3.]]) * start * 1e-9
    with pytest.raises(ValueError, match="vary within the retained training intervals"):
        stage._fit(raw, [0, 1, 2], config, spans)


def test_ica_policy_invalidates_derived_results_but_preserves_valid_legacy_review(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from Main_App.processing.ica_review_store import _identity
    from Main_App.processing.pipeline_plan import pipeline_fingerprint_payload

    raw, params, contract = _case(tmp_path)
    Path(params["_fpvs_source_file_path"]).write_bytes(b"present")
    folder, index = _prepare(raw, params, contract)
    # Recreate the previous on-disk metadata for this exact, valid fit.
    index.pop("verified_training_variation")
    index["fit_id"] = _identity(index)
    (folder / "index.json").write_text(json.dumps(index), encoding="utf-8")
    approved = {"fit_id": index["fit_id"], "exclude": []}
    params[ICA_KEY]["reviews"] = {"R1": approved}
    identity = pipeline_fingerprint_payload(params)
    assert identity["ica_training_signal_policy"] == "within_interval_variation_v1"
    assert identity[ICA_KEY]["reviews"]["R1"] == approved
    assert pipeline_fingerprint_payload({}) == {}
    monkeypatch.setattr(stage, "_fit", lambda *_: pytest.fail("A valid historical fit can retain its decision"))
    before = raw.get_data()
    stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    np.testing.assert_array_equal(raw.get_data(), before)
    assert (folder / (approved["fit_id"] + ".source")).is_file()
