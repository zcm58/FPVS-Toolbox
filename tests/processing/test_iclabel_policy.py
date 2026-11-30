from copy import deepcopy
import json

import numpy as np
import pytest

from Main_App.processing.ica_settings import (
    ICA_KEY, ICLABEL_ARTIFACTS, ICLABEL_CLASSES, ICLABEL_DEFAULT_THRESHOLDS, ICLABEL_METHOD,
    ica_fit_settings, iclabel_exclusion_for_review, iclabel_review_current, iclabel_suggestions,
    make_iclabel_review, normalize_ica_settings, recording_ica_settings,
)
from Main_App.processing.pipeline_plan import pipeline_fingerprint_payload, recorded_pipeline_fingerprint_payload

FIT = "f" * 64
OFF = dict.fromkeys(ICLABEL_ARTIFACTS)


def test_each_artifact_uses_its_own_inclusive_threshold_and_can_be_disabled():
    scores = np.eye(len(ICLABEL_CLASSES))
    for i, key in enumerate(ICLABEL_ARTIFACTS, start=1):
        assert iclabel_suggestions(scores, {**OFF, key: 1}) == [i]
    assert iclabel_suggestions(scores, OFF) == []
    assert iclabel_suggestions(scores, dict.fromkeys(ICLABEL_ARTIFACTS, 0.8)) == [1, 2, 3, 4, 5]


def test_default_suggestions_include_three_artifact_classes_at_the_cutoff():
    assert ICLABEL_DEFAULT_THRESHOLDS == {"muscle": .9, "eye": .9, "heart": .9,
                                         "line_noise": None, "channel_noise": None}
    for value, expected in ((np.nextafter(.9, 0.), []), (.9, [1, 2, 3]), (1., [1, 2, 3])):
        scores = np.eye(len(ICLABEL_CLASSES)) * value
        scores[:, 0] += 1 - value
        assert iclabel_suggestions(scores, ICLABEL_DEFAULT_THRESHOLDS) == expected


def test_omitted_legacy_cutoffs_preserve_recorded_exclusions_and_output_identity():
    old_limits = dict.fromkeys(ICLABEL_ARTIFACTS, .8)
    scores = np.eye(len(ICLABEL_CLASSES))
    review = make_iclabel_review(FIT, scores, old_limits, manual_keep=[4])
    legacy = {"method": ICLABEL_METHOD, "reviews": {"R1": review}}
    explicit = {**legacy, "thresholds": old_limits}
    new = {**legacy, "thresholds": ICLABEL_DEFAULT_THRESHOLDS}
    saved = recording_ica_settings(legacy, "R1")
    assert saved == recording_ica_settings(explicit, "R1")
    assert iclabel_exclusion_for_review(scores, saved["thresholds"], saved["reviews"]["R1"]) == [1, 2, 3, 5]
    historical = pipeline_fingerprint_payload({ICA_KEY: legacy})
    assert historical == pipeline_fingerprint_payload({ICA_KEY: explicit})
    assert historical == recorded_pipeline_fingerprint_payload(historical)
    assert historical != pipeline_fingerprint_payload({ICA_KEY: new})
    assert ica_fit_settings(legacy) == ica_fit_settings(new)
    assert not iclabel_review_current(review, FIT, new["thresholds"])


def test_threshold_applies_to_the_individual_score_even_when_another_class_is_larger():
    scores = np.array([[.50, .25, .25, 0, 0, 0, 0], [0, .15, 0, 0, 0, 0, .85]], dtype=np.float32)
    assert iclabel_suggestions(scores, {**OFF, "eye": .25, "muscle": .25}) == [0]
    # The stored score is exactly 0.25. Avoid rounding a nearby threshold down to the model's float32.
    assert iclabel_suggestions(scores, {**OFF, "eye": .250000001}) == []


@pytest.mark.parametrize("change", [None, True, float("nan"), float("inf"), -0.1, 1.01, "0.8"])
def test_malformed_thresholds_rejected(change):
    thresholds = None if change is None else {**OFF, "eye": change}
    with pytest.raises(ValueError, match="threshold"):
        normalize_ica_settings({"method": ICLABEL_METHOD, "thresholds": thresholds})


def test_missing_or_unmodeled_classes_rejected():
    for thresholds in ({"eye": .5}, {**OFF, "horizontal_eye": .5}, {**OFF, "brain": .5}):
        with pytest.raises(ValueError, match="threshold"):
            normalize_ica_settings({"method": ICLABEL_METHOD, "thresholds": thresholds})


@pytest.mark.parametrize("scores", [
    np.zeros((2, 7)), np.eye(6), [[.15] * 7, [.2] * 7], [[1.1, -.1, 0, 0, 0, 0, 0]] * 2,
    np.full((3, 7), np.nan), np.full((2, 7), "bad"), np.ones((2, 7), dtype=bool),
])
def test_invalid_classification_evidence_is_rejected(scores):
    with pytest.raises(ValueError, match="probabilities"):
        iclabel_suggestions(scores, OFF)


def test_recording_bound_manual_overrides_take_precedence_and_require_new_threshold_confirmation():
    scores = np.eye(7)
    review = make_iclabel_review(FIT, scores, ICLABEL_DEFAULT_THRESHOLDS, manual_keep=[2], manual_remove=[0])
    assert review["suggested"] == [1, 2, 3]
    assert review["exclude"] == [0, 1, 3]
    assert iclabel_exclusion_for_review(scores, ICLABEL_DEFAULT_THRESHOLDS, review) == review["exclude"]
    assert not iclabel_review_current(review, FIT, OFF)
    assert not iclabel_review_current(review, "a" * 64, ICLABEL_DEFAULT_THRESHOLDS)
    changed = make_iclabel_review(FIT, scores, OFF, manual_keep=review["manual_keep"],
                                  manual_remove=review["manual_remove"])
    assert changed["exclude"] == [0]
    # Stale snapshots can be reopened with their prior overrides, but cannot be applied until confirmed.
    config = normalize_ica_settings({"method": ICLABEL_METHOD, "thresholds": OFF, "reviews": {"R1": review}})
    assert config["reviews"]["R1"] == review
    with pytest.raises(ValueError, match="current ICLabel thresholds"):
        iclabel_exclusion_for_review(scores, config["thresholds"], review)
    assert iclabel_exclusion_for_review(scores, config["thresholds"], changed) == [0]


def test_all_flagged_requires_manual_keep_and_rejects_invalid_override_indices():
    scores = np.eye(7)
    zero = {**OFF, "muscle": 0.0}
    assert iclabel_suggestions(scores, zero) == list(range(7))
    with pytest.raises(ValueError, match="at least one"):
        make_iclabel_review(FIT, scores, zero)
    assert make_iclabel_review(FIT, scores, zero, manual_keep=[1])["exclude"] == [0, 2, 3, 4, 5, 6]
    for keep, remove in (([1], [1]), ([7], []), ([], [7]), ([], [True]), ([1, 1], [])):
        with pytest.raises(ValueError):
            make_iclabel_review(FIT, scores, OFF, manual_keep=keep, manual_remove=remove)


def test_saved_review_is_rechecked_against_indices_and_immutable_scores():
    thresholds = {**OFF, "eye": .8}
    review = make_iclabel_review(FIT, np.eye(7), thresholds)
    with pytest.raises(ValueError, match="disagree"):
        iclabel_exclusion_for_review(np.eye(7), thresholds, {**review, "exclude": []})
    with pytest.raises(ValueError, match="scores"):
        iclabel_exclusion_for_review(np.eye(7)[::-1], thresholds, review)


def test_fit_identity_ignores_review_choices_but_outputs_and_scoped_receipts_include_them():
    scores = np.eye(7)
    limits = dict(ICLABEL_DEFAULT_THRESHOLDS)
    review = make_iclabel_review(FIT, scores, limits)
    options = {"method": ICLABEL_METHOD, "thresholds": limits, "reviews": {"R1": review, "R2": review}}
    changed = deepcopy(options)
    changed["reviews"]["R1"] = make_iclabel_review(FIT, scores, limits, manual_keep=[2])
    alternative = {**options, "thresholds": OFF}
    assert ica_fit_settings(options) == ica_fit_settings(changed) == ica_fit_settings(alternative)
    assert ica_fit_settings({}) != ica_fit_settings(options)
    base = {ICA_KEY: recording_ica_settings(options, "r1")}
    identity = pipeline_fingerprint_payload(base)
    assert identity != pipeline_fingerprint_payload({ICA_KEY: recording_ica_settings(changed, "r1")})
    assert identity != pipeline_fingerprint_payload({ICA_KEY: recording_ica_settings(alternative, "r1")})
    assert recording_ica_settings(options, "r2") == recording_ica_settings(changed, "r2")
    assert identity == recorded_pipeline_fingerprint_payload(json.loads(json.dumps(identity)))
    assert "iclabel_review_policy" in identity
    legacy = pipeline_fingerprint_payload({ICA_KEY: {}})
    assert "iclabel_review_policy" not in legacy and "thresholds" not in legacy[ICA_KEY]
    assert pipeline_fingerprint_payload({}) == {}


def test_classifier_revision_invalidates_derived_outputs_without_rehashing_an_unchanged_model(tmp_path, monkeypatch):
    from Main_App.processing import iclabel_provenance

    weights = tmp_path / "weights.onnx"
    weights.write_bytes(b"first test revision")
    monkeypatch.setattr(iclabel_provenance, "_installation", lambda: ("test", "cpu", weights))
    iclabel_provenance._model_digest.cache_clear()
    config = {ICA_KEY: {"method": ICLABEL_METHOD}}
    original = pipeline_fingerprint_payload(config)
    assert pipeline_fingerprint_payload(config) == original
    hit_info = iclabel_provenance._model_digest.cache_info()
    assert hit_info.hits == hit_info.misses == 1
    weights.write_bytes(b"second test revision")
    replacement = pipeline_fingerprint_payload(config)
    assert original["iclabel_classifier"]["model_sha256"] != replacement["iclabel_classifier"]["model_sha256"]
    assert recorded_pipeline_fingerprint_payload(original) == original
    weights.unlink()
    assert pipeline_fingerprint_payload({}) == {}
    assert pipeline_fingerprint_payload(config)["iclabel_classifier"] == {"status": "unavailable"}
    with pytest.raises(ValueError, match="ICLabel requires"):
        iclabel_provenance.classifier_provenance()
    from Main_App.processing.pipeline_settings_freshness import apply_pipeline_setup_freshness

    recovered = {"preprocessing": {}}
    assert apply_pipeline_setup_freshness(recovered, {"preprocessing": config})
