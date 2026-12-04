"""Exercise the production study recipe without running the authors' scripts or GUI."""
from __future__ import annotations

import json

import mne
import numpy as np
import pandas as pd
import pytest

from Main_App.validation import mazancieux_models, mazancieux_receipts
from Main_App.validation.mazancieux import PUBLISHED_MISSING_EEG, RECORDINGS, run_study
from Main_App.validation.mazancieux_behavior import discrimination_sensitivity
from Main_App.validation.mazancieux_preprocessing import prepare_epochs
from Main_App.validation.mazancieux_spectra import ROIS, condition_results, response_table, target_snr


def test_discrimination_uses_decision_classes_and_tests_participants():
    from statistics import NormalDist

    rows = []
    for i in range(3):
        for high, contrast in enumerate(("1%", "1.5%")):
            for stimulus, count in ((102, i + 1), (104, i + 3 + high)):
                rows.extend((i, contrast, stimulus, 104 if trial < count else 102, 4) for trial in range(7))
            rows.append((i, contrast, 104, 104, 5))
    trials = pd.DataFrame(rows, columns=["participant", "contrast", "correct_response", "decision_response", "confidence"])
    subjects, tests = discrimination_sensitivity(trials)
    expected = np.array([NormalDist().inv_cdf((i + 3.5) / 8) - NormalDist().inv_cdf((i + 1.5) / 8)
                         for i in range(3)])
    np.testing.assert_allclose(subjects.loc[subjects.contrast == "1%", "d_prime"], expected)
    assert subjects.omitted_ratings.eq(1).all()
    assert tests.iloc[0].toolbox_t == pytest.approx(expected.mean() * np.sqrt(3) / expected.std(ddof=1))


def test_welch_snr_matches_independent_hann_dft_and_rms_of_powers():
    rng = np.random.default_rng(17)
    values = rng.normal(size=(3, 10001))
    bins, observed = target_snr(values, 250)
    n = values.shape[1]
    window = np.hanning(n + 1)[:-1]
    power = np.abs(np.fft.rfft((values - values.mean(axis=1, keepdims=True)) * window, axis=1)) ** 2
    indices = np.array([48, 240])
    for i, k in enumerate(indices):
        neighbors = [*range(k - 12, k - 2), *range(k + 3, k + 13)]
        expected = power[:, k] / np.sqrt((power[:, neighbors] ** 2).mean(axis=1))
        np.testing.assert_allclose(observed[:, i], expected, rtol=1e-13)
    np.testing.assert_allclose(bins, indices * 250 / n, atol=1e-14)


def test_behaviour_matches_blocks_conditions_and_roi_members(tmp_path):
    p = tmp_path / "responses.csv"
    cols = ["subject", "block_num", "contrast_type", "decision_resp", "correct_response", "pas_resp", "conf_resp"]
    frame = pd.DataFrame([[3, 0, "Contrast_1_female", np.nan, 102, np.nan, np.nan],
                          [3, 0, "Contrast_1_female", 102, 102, 50, 49],
                          [3, 1, "Contrast_1.5_male", 102, 104, 51, 52]], columns=cols)
    frame.to_csv(p, index=False)
    trials = response_table(p, 3)
    assert trials.accuracy.tolist() == ["Correct", "Incorrect"]
    assert trials.PAS.tolist() == [2, 3] and trials.confidence.tolist() == [1, 4]
    channels = list(dict.fromkeys(ch for names in ROIS.values() for ch in names))
    epochs = np.random.default_rng(14).normal(size=(2, len(channels), 10001))
    data = condition_results(epochs, channels, trials, "3", lambda: None)
    assert len(data) == 2 * 4 * 3 * 2
    actual = data.query("contrast == '1%' and dimension == 'accuracy' and roi == 'OT2' and nominal_hz == 1.2")
    assert actual.level.item() == "Correct" and actual.trials.item() == 1
    _, snr = target_snr(epochs[0], 250)
    assert actual.snr.item() == pytest.approx(np.mean([snr[channels.index(ch), 0] for ch in ROIS["OT2"]]))
    with pytest.raises(ValueError, match="one-to-one"):
        condition_results(epochs[:1], channels, trials, 3, lambda: None)
    frame.loc[2, "block_num"] = 0
    frame.to_csv(p, index=False)
    with pytest.raises(ValueError, match="ordered response"):
        response_table(p, 3)


@pytest.mark.parametrize("recipe,operations", [("released_code", ["resample", 30, "detect", "ICA"]),
                                                ("paper_order_100hz", ["detect", 100, "resample", "ICA"])])
def test_preprocessing_order_and_single_precision_epoch_grid(tmp_path, monkeypatch, recipe, operations):
    from pyprep import find_noisy_channels

    sf = 256
    chs = mne.channels.make_standard_montage("biosemi64").ch_names
    data = np.random.default_rng(21).normal(0, 1e-6, (65, 45 * sf))
    data[-1] = 0
    data[-1, sf:sf + 4] = 10
    data[-1, 43 * sf:43 * sf + 4] = 10
    raw = mne.io.RawArray(data, mne.create_info([*chs, "Status"], sf, ["eeg"] * 64 + ["stim"]), verbose=False)
    monkeypatch.setattr(mne.io, "read_raw_bdf", lambda *_, **__: raw)
    calls = []
    for name in ("filter", "resample"):
        original = getattr(raw, name)
        def wrapped(*args, operation=name, impl=original, **kwargs):
            calls.append(args[1] if operation == "filter" else operation)
            return impl(*args, **kwargs)
        monkeypatch.setattr(raw, name, wrapped)

    class Detector:
        def __init__(self, data, random_state):
            assert random_state == 21
            calls.append("detect")
        def find_all_bads(self):
            pass
        def get_bads(self):
            return []
    class ICA:
        n_components_, n_iter_ = 64, 12
        def __init__(self, method, random_state, max_iter):
            assert (method, random_state, max_iter) == ("fastica", 21, "auto")
        def fit(self, data):
            calls.append("ICA")
        def find_bads_eog(self, data, measure, threshold):
            assert (measure, threshold) == ("correlation", 0.5)
            assert [data.get_channel_types(picks=ch)[0] for ch in ("Fp1", "Fp2")] == ["eog", "eog"]
            return [], [np.zeros(64), np.zeros(64)]
    monkeypatch.setattr(find_noisy_channels, "NoisyChannels", Detector)
    monkeypatch.setattr(mne.preprocessing, "ICA", ICA)
    epochs, names, receipt = prepare_epochs("test.bdf", tmp_path, lambda _: None, recipe=recipe,
                                             retained_start_indices=[0])
    assert calls == operations
    assert epochs.shape == (1, 64, 10001) and names == chs
    assert receipt["source_code_10_samples"] == [256, 43 * 256]
    assert receipt["resampled_code_10_samples"] == [250, 43 * 250]
    assert receipt["epoch_start_offset_samples"] == 417


def test_never_reuse_unfinished_other_recipe_or_changed_artifacts(tmp_path):
    pid, recipe = "3", "released_code"
    old = tmp_path / "mazancieux_2026-participant-test"
    src = old / "sub-3"
    src.mkdir(parents=True)
    for name in mazancieux_receipts.ARTIFACTS:
        (src / name).write_text(name)
    expected = mazancieux_receipts.identity(pid, recipe, {"my.bdf": "recording", "my.csv": "behavior"})
    mazancieux_receipts.write_receipt(src, expected, lambda: None)
    dest = tmp_path / "new" / "sub-3"
    dest.parent.mkdir()
    def reuse(identity):
        return mazancieux_receipts.copy_verified(tmp_path, dest, identity, lambda: None)
    assert not reuse(expected)
    (old / "report.json").write_text(json.dumps({"study": "mazancieux_2026", "recipe": recipe, "participants": [pid]}))
    assert reuse(expected)
    assert not reuse(dict(expected, recipe="paper_order_100hz"))
    assert not reuse(dict(expected, source_sha256={"my.bdf": "changed"}))
    (src / "roi_snr.csv").write_text("replaced")
    assert not reuse(expected)


def test_partial_cohort_and_participant_validation(tmp_path):
    assert len(RECORDINGS) == 30 and set(PUBLISHED_MISSING_EEG) == {"27", "32"}
    with pytest.raises(ValueError, match="No published"):
        run_study(tmp_path, tmp_path, participant=27)
    with pytest.raises(ValueError, match="Missing Mazancieux"):
        run_study(tmp_path, tmp_path)
    with pytest.raises(ValueError, match="Choose the released-code"):
        run_study(tmp_path, tmp_path, recipe="other")


def test_balanced_eeg_model_recovers_paired_contrasts(monkeypatch):
    # With one random intercept and a fully balanced design, the interaction
    # and the two accuracy effects equal the simple paired means.
    monkeypatch.setattr(mazancieux_models, "PAPER", {("accuracy", 6.0): {
        "interaction": (None, 2.35), "low": (None, 1.61), "high": (None, 4.57)}})
    rng = np.random.default_rng(32)
    rows = []
    for pid in range(24):
        intercept = rng.normal(4, 1)
        for contrast in ("1%", "1.5%"):
            for response in ("Correct", "Incorrect"):
                y = intercept + ((1 if contrast == "1%" else 3) if response == "Correct" else 0) + rng.normal(0, 0.2)
                rows.append([pid, contrast, "accuracy", "OCC", 6.0, response, y])
    data = pd.DataFrame(rows, columns=["participant", "contrast", "dimension", "roi", "nominal_hz", "level", "snr"])
    means = data.groupby(["contrast", "level"]).snr.mean().unstack()
    diff = means.Correct - means.Incorrect
    estimates = mazancieux_models.eeg_effects(data).set_index("effect")
    np.testing.assert_allclose(estimates.toolbox_b, [diff["1.5%"] - diff["1%"], diff["1%"], diff["1.5%"]], atol=1e-9)

def _alignment_fixture(n=6):
    from Main_App.validation.mazancieux_alignment import match_blocks

    frame_ms = np.cumsum(np.arange(n) * 200 + 52000)
    trials = pd.DataFrame({"block": range(n), "PAS": [i % 4 + 1 for i in range(n)],
                           "accuracy": ["Correct" if i % 3 else "Incorrect" for i in range(n)]})
    # At 1000 Hz these two clocks have different origins but equal intervals.
    status = []
    for i, t in enumerate(frame_ms):
        status.extend([(t, 0, 10), (t + 45000, 0, 30 + trials.PAS[i]),
                       (t + 46000, 0, 40 if trials.accuracy[i] == "Correct" else 41),
                       (t + 47000, 0, 50 + trials.PAS[i])])
    def align(events, eof=None, response_delta=None):
        off = frame_ms + 45000
        if response_delta:
            idx, delay = response_delta
            off[idx] += delay
        return match_blocks(np.asarray(events), frame_ms[-1] + 51000 if eof is None else eof,
                            1000, trials, frame_ms - 17000, off - 17000)
    return status, frame_ms, align


def test_alignment_keeps_clipped_prefix_and_reports_entire_behaviour_log():
    status, starts, align = _alignment_fixture()
    rows, evidence = align(status[:13], eof=starts[3] + 17000)
    assert evidence["retained_start_indices"] == [0, 1, 2]
    assert rows.disposition.tolist() == ["included"] * 3 + ["incomplete_eeg_epoch", "no_eeg_start", "no_eeg_start"]
    assert evidence["missing_or_incomplete_blocks"] == [3, 4, 5]
    assert evidence["unpaired_source_start_indices"] == []


def test_alignment_recovers_leading_or_internal_absent_onset_without_moving_responses():
    status, _, align = _alignment_fixture()
    after_leading, leading = align(status[4:])
    assert leading["retained_behavioural_blocks"] == [1, 2, 3, 4, 5]
    assert after_leading.disposition[0] == "no_eeg_start"
    missing_one = [row for i, row in enumerate(status) if i != 8]
    rows, internal = align(missing_one)
    assert internal["retained_behavioural_blocks"] == [0, 1, 3, 4, 5]
    assert rows.disposition[2] == "no_eeg_start" and rows.recorded_pas_code[2] == 33
    assert rows.loc[3, "source_start_index"] == 2


def test_missing_decision_needs_independent_timing_and_contradictions_fail_closed():
    from Main_App.validation.mazancieux_alignment import AlignmentError

    status, _, align = _alignment_fixture()
    missing_accuracy = [row for i, row in enumerate(status) if i != 6]
    rows, _ = align(missing_accuracy)
    assert rows.disposition[1] == "included" and pd.isna(rows.recorded_accuracy_code[1])
    rows, audit = align(missing_accuracy, response_delta=(1, 6))
    assert audit["retained_behavioural_blocks"] == [0, 2, 3, 4, 5]
    assert rows.disposition[1] == "unconfirmed_missing_accuracy_marker"
    contradicted = status.copy()
    contradicted[6] = (status[6][0], 0, 41)
    with pytest.raises(AlignmentError, match="0 contiguous"):
        align(contradicted)
    status, _, align = _alignment_fixture(n=14)
    with pytest.raises(AlignmentError, match="2 contiguous"):
        align(status[:4])

def test_cohort_retains_other_participant_after_unresolvable_alignment_and_selects_labels(tmp_path, monkeypatch):
    import hashlib
    from Main_App.validation import mazancieux, mazancieux_alignment, mazancieux_preprocessing, mazancieux_spectra

    records = {"3": "EEG/3.test.bdf", "14": "EEG/14.test.bdf"}
    inputs = {}
    for pid, name in records.items():
        for rel in (name, f"Behaviour/sub-{pid}/FreqTagStim_sub-{pid}.csv"):
            dest = tmp_path / rel
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text(rel)
            inputs[rel] = hashlib.sha256(dest.read_bytes()).hexdigest()
    monkeypatch.setattr(mazancieux, "FILES", inputs)
    monkeypatch.setattr(mazancieux, "RECORDINGS", records)
    status, _, align = _alignment_fixture()
    rows, audit = align([row for i, row in enumerate(status) if i != 8])
    monkeypatch.setattr(mazancieux_spectra, "response_table", lambda *_: rows[["block", "PAS", "accuracy"]])
    def read(bdf, *_):
        if bdf.name.startswith("3."):
            raise mazancieux_alignment.AlignmentError("Ambiguous")
        return rows, audit
    monkeypatch.setattr(mazancieux_alignment, "read_alignment", read)
    def preprocess(*_, recipe, retained_start_indices):
        assert retained_start_indices == [0, 1, 2, 3, 4]
        samples = audit["source_code_10_samples"]
        return None, None, {"source_code_10_samples": samples, "resampled_code_10_samples": [s // 4 for s in samples],
                            "interpolated_channels": [], "ica_excluded_components_zero_based": []}
    monkeypatch.setattr(mazancieux_preprocessing, "prepare_epochs", preprocess)
    def measure(epochs, channels, selected, pid, check):
        assert selected.block.tolist() == [0, 1, 3, 4, 5] and selected.index.tolist() == [0, 1, 2, 3, 4]
        return pd.DataFrame([{"participant": pid, "contrast": "1%", "dimension": "accuracy", "nominal_hz": 6.0,
                              "roi": "OCC", "level": "Correct", "snr": 3.0}])
    monkeypatch.setattr(mazancieux_spectra, "condition_results", measure)
    out = tmp_path / "results"
    out.mkdir()
    report = run_study(tmp_path, out)
    assert report["participants"] == ["14"] and report["alignment_exclusions"] == {"3": "Ambiguous"}
    assert report["cohort_checks"]["EEG_models"]["estimated"] == 0
    assert report["cohort_checks"]["interpolated_channels"]["available_cohort_sd"] is None
    assert pd.read_csv(out / "sub-14" / "trial_alignment.csv").disposition[2] == "no_eeg_start"
    assert pd.read_csv(out / "preprocessing_counts.csv").sequences.tolist() == [5]
    json.dumps(report, allow_nan=False)
