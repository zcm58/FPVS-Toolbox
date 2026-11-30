"""Qualifications and end-to-end inference on a reference-preserving synthetic recording."""
from types import SimpleNamespace

import mne
import numpy as np
import pytest

from Main_App.processing import ica_artifact_review as stage
from Main_App.processing import iclabel_fit
from Main_App.processing.ica_review_store import available_reviews, load_evidence, load_model
from Main_App.processing.ica_settings import (
    ICA_KEY, ICLABEL_ARTIFACTS, ICLABEL_METHOD, ica_fit_settings, make_iclabel_review,
)


def _recording(tmp_path):
    rng = np.random.default_rng(71)
    electrode_names = ["F3", "F4", "C3", "C4", "P3", "P4", "O1", "O2"]
    rate = 512
    t = np.arange(rate * 19) / rate
    signals = rng.laplace(size=(8, len(t))) * 1e-6
    signals[0] += 8e-6 * np.sin(2 * np.pi * 6 * t)
    sources = rng.normal(size=(8, 8)) @ signals + 70e-6 * np.sin(t)
    marker = np.zeros(len(t))
    marker[1000:1005] = 23
    info = mne.create_info([*electrode_names, "STI"], rate, ["eeg"] * 8 + ["stim"])
    raw = mne.io.RawArray(np.vstack((sources, marker)), info, first_samp=5120, verbose=False)
    raw.set_montage("standard_1020", verbose=False)
    raw.set_annotations(mne.Annotations([8], [1], ["BAD movement"]))
    params = {"project_root": str(tmp_path), "_fpvs_source_file_path": str(tmp_path / "synthetic.bdf"),
              "_fpvs_recording_id": "R", ICA_KEY: {"method": ICLABEL_METHOD, "max_iter": 12,
                                                  "thresholds": dict.fromkeys(ICLABEL_ARTIFACTS)}}
    contract = SimpleNamespace(scalp_channels=lambda _: electrode_names, initial_reference_channels=[],
                               geometry_fingerprint="head")
    return raw, params, contract


def test_native_iclabel_review_applies_only_car_component_difference(tmp_path, monkeypatch):
    raw, params, contract = _recording(tmp_path)
    monkeypatch.setattr(stage, "_APPLY_CHUNK", 711)
    original = raw.get_data()
    with pytest.raises(ValueError, match="Review ICA components"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    [(folder, index)] = available_reviews(tmp_path, ica_fit_settings(params[ICA_KEY]))
    assert index["iclabel"]["backend"] == "onnx" and len(index["iclabel"]["model_sha256"]) == 64
    assert index["sfreq"] == 256 and index["source_sfreq"] == 512
    assert index["training_ranges"] == [[0, 4096], [4608, 9728]]
    assert index["fit_samples"] == 18 * 256
    assert index["n_components"] == 7
    scores = load_evidence(folder, index)["iclabel_probabilities"]
    assert scores.shape == (7, 7)
    np.testing.assert_allclose(scores.sum(axis=1), 1, atol=1e-5)
    assert np.unique(scores, axis=0).shape[0] == 7
    config = params[ICA_KEY]
    monkeypatch.setattr(stage, "_fit", lambda *_: pytest.fail("Reviewed decisions must reuse the physical fit"))
    config["reviews"] = {"R": make_iclabel_review(index["fit_id"], scores, config["thresholds"])}
    stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    np.testing.assert_array_equal(raw.get_data(), original)

    # Re-threshold the existing model, override one suggestion and compare against direct MNE
    # application to the full native-rate common-average recording plus its original common mode.
    config["thresholds"]["eye"] = float(np.sort(scores[:, 2])[-2])
    with pytest.raises(ValueError, match="threshold|review"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    most_likely = int(np.argmax(scores[:, 2]))
    decision = make_iclabel_review(index["fit_id"], scores, config["thresholds"], manual_keep=[most_likely])
    assert len(decision["suggested"]) == 2 and len(decision["exclude"]) == 1
    config["reviews"] = {"R": decision}
    model = load_model(folder, index)
    expected = raw.copy().pick(model.ch_names)
    expected.set_eeg_reference("average", verbose=False)
    model.apply(expected, exclude=decision["exclude"], verbose=False)
    stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    np.testing.assert_allclose(raw.get_data(picks="eeg"), expected.get_data() + original[:-1].mean(axis=0),
                               rtol=1e-11, atol=1e-18)
    np.testing.assert_allclose(raw.get_data(picks="eeg").mean(axis=0), original[:-1].mean(axis=0),
                               rtol=0, atol=1e-18)
    assert not np.array_equal(raw.get_data(picks="eeg"), original[:-1])
    np.testing.assert_array_equal(raw.get_data(picks="stim"), original[[-1]])
    assert raw.info["sfreq"] == 512 and raw.first_samp == 5120


@pytest.mark.parametrize("fault", ["missing", "duplicate", "frame", "units", "flat", "rank", "rate", "band"])
def test_unqualified_classifier_inputs_fail_before_modifying_analysis(tmp_path, fault):
    from mne.io.constants import FIFF

    raw, params, contract = _recording(tmp_path)
    if fault == "missing":
        raw.info["chs"][0]["loc"][:3] = np.nan
    elif fault == "duplicate":
        raw.info["chs"][0]["loc"][:3] = raw.info["chs"][1]["loc"][:3]
    elif fault == "frame":
        raw.info["chs"][0]["coord_frame"] = FIFF.FIFFV_COORD_UNKNOWN
    elif fault == "units":
        raw.info["chs"][0]["unit"] = FIFF.FIFF_UNIT_NONE
    elif fault == "flat":
        raw._data[2:8] = 0.
    elif fault == "rank":
        raw._data[1:8] = np.arange(2, 9)[:, None] * raw._data[0]
    elif fault == "rate":
        raw.resample(200, verbose=False)
    else:
        raw.filter(None, 50, verbose=False)
    original = raw.get_data()
    with pytest.raises(ValueError, match="ICLabel|two independent"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    np.testing.assert_array_equal(raw.get_data(), original)


def test_classifier_trains_and_extracts_features_in_same_domain(tmp_path):
    raw, _, _ = _recording(tmp_path)
    windows = [(0, 4096), (4608, 9728)]
    epochs, picks, ranges, lengths = iclabel_fit.training_epochs(raw, list(range(8)), windows, 256.)
    assert epochs.info["highpass"] == 1. and epochs.info["lowpass"] == 100.
    assert epochs.times.size == 512 and len(epochs) == 9
    assert picks == list(range(8)) and ranges == [list(r) for r in windows] and lengths == [2048, 2560]
    np.testing.assert_allclose(epochs.get_data().mean(axis=1), 0., atol=1e-18)


def test_native_training_window_budget_splits_before_reading_and_preserves_usable_epochs(tmp_path, monkeypatch):
    raw, _, _ = _recording(tmp_path)
    windows = [(0, 4096), (4608, 9728)]
    cap = 8 * 2048
    monkeypatch.setattr(iclabel_fit, "_MAX_NATIVE_WINDOW_VALUES", cap)
    get_data = raw.get_data
    reads = []

    def bounded_read(*, picks, start, stop):
        assert (stop - start) * len(picks) <= cap
        reads.append((start, stop))
        return get_data(picks=picks, start=start, stop=stop)

    monkeypatch.setattr(raw, "get_data", bounded_read)
    epochs, _, ranges, lengths = iclabel_fit.training_epochs(raw, list(range(8)), windows, 256.)
    assert ranges == [[0, 2048], [2048, 4096], [4608, 6656], [6656, 8704], [8704, 9728]]
    assert all(list(read) in ranges for read in reads)
    assert sum(lengths) == 18 * 256 and epochs.info["highpass"] == 1 and epochs.info["lowpass"] == 100
    assert len(epochs) == 9 and len(epochs.times) == 512
    with pytest.raises(ValueError, match="two-second ICLabel"):
        iclabel_fit._bounded_native_windows(windows, 8, 2048.)


def test_mcctr_2048hz_seven_recording_design_fits_native_budget():
    rate = 2048.
    # Six separated 120-second conditions. Cover the entire 3–64 channel fit domain,
    # including the sample-limit and value-limit branches of distributed sampling.
    spans = [(int(rate * 140 * i), int(rate * (140 * i + 120))) for i in range(6)]
    for n_channels in range(3, 65):
        budget = min(stage._MAX_TRAIN_SAMPLES, stage._MAX_TRAIN_VALUES // n_channels)
        windows = stage._ranges(spans, int(budget * rate / 256), rate)
        assert iclabel_fit._bounded_native_windows(windows, n_channels, rate) == [
            (a, b) for a, b in windows if b - a >= 2 * rate]


def test_incomplete_or_incompatible_scores_cannot_be_reviewed(tmp_path, monkeypatch):
    import hashlib

    from Main_App.processing import iclabel_provenance

    raw, params, contract = _recording(tmp_path)
    with pytest.raises(ValueError, match="Review ICA components"):
        stage.process_reviewed_ica(raw, params, contract, lambda _: None)
    options = ica_fit_settings(params[ICA_KEY])
    [(folder, index)] = available_reviews(tmp_path, options)
    arrays = load_evidence(folder, index)
    for invalid in (None, arrays["iclabel_probabilities"][:-1]):
        broken = folder / "broken.npz"
        archive = {k: v for k, v in arrays.items() if k != "iclabel_probabilities"}
        if invalid is not None:
            archive["iclabel_probabilities"] = invalid
        np.savez_compressed(broken, **archive)
        digest = hashlib.sha256(broken.read_bytes()).hexdigest()
        broken.rename(folder / (digest + ".npz"))
        with pytest.raises(ValueError, match="ICLabel evidence|ICLabel probabilities"):
            load_evidence(folder, {**index, "evidence_hash": digest})
    monkeypatch.setattr(iclabel_provenance, "classifier_provenance", lambda: {**index["iclabel"], "recipe": "new"})
    assert available_reviews(tmp_path, options) == []
