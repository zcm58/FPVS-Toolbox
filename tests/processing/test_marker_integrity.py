from __future__ import annotations

from dataclasses import asdict, replace
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from Main_App.processing import marker_integrity as marker_module
from Main_App.processing.marker_integrity import (
    MARKER_DECISION_EXCLUDE,
    MARKER_DECISION_RETAIN_FULL,
    MARKER_DECISION_USE_CONTIGUOUS,
    MARKER_REVIEW_DECISION_SCHEMA_VERSION,
    MARKER_REVIEWER_IDENTITY_STATUS_NOT_COLLECTED,
    MARKER_REVIEWER_IDENTITY_STATUS_PROVIDED,
    MARKER_REVIEWER_STATE_AUTHORIZED_REVIEW,
    MARKER_REVIEWER_STATE_EXPLICIT_GUI,
    MARKER_STATUS_READY,
    MARKER_STATUS_REVIEW_REQUIRED,
    ApprovedOccurrenceSpan,
    MarkerIntegrityError,
    MarkerIntegrityPlan,
    MarkerOccurrencePlan,
    MarkerReviewDecision,
    apply_marker_review_decision,
    approve_clean_occurrence,
    build_authorized_marker_exclusion_decision,
    build_marker_integrity_plan,
    validate_approved_event_plan,
)
from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events
from Main_App.projects import (
    EXPECTED_CYCLES_SOURCE_MANUAL,
    FrequencyProtocol,
)

pytestmark = pytest.mark.processing


def _protocol(*, cycles: int = 4, marker_code: int = 55) -> FrequencyProtocol:
    return FrequencyProtocol.from_recurrence(
        6,
        3,
        expected_analyzed_oddball_cycles=cycles,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
        oddball_marker_code=marker_code,
    )


def _events(marker_samples: list[int], marker_code: int = 55) -> np.ndarray:
    rows = [[0, 0, 1], *[[sample, 0, marker_code] for sample in marker_samples]]
    return np.asarray(rows, dtype=int)


def _plan(marker_samples: list[int], *, cycles: int = 4, marker_code: int = 55):
    return build_marker_integrity_plan(
        events=_events(marker_samples, marker_code=marker_code),
        event_map={"Faces": 1},
        sampling_rate_hz=12,
        n_times=60,
        protocol=_protocol(cycles=cycles, marker_code=marker_code),
    )


def _review_scope() -> dict[str, object]:
    return {
        "source_file_path": str(Path("P01.bdf").resolve()),
        "participant_id": "P01",
        "recording_id": "P01_visit-1",
        "session_id": "visit-1",
        "session_label": "Pre at visit 1",
    }


def _review_decision(
    plan: MarkerIntegrityPlan,
    occurrence: MarkerOccurrencePlan,
    decision: str,
    **kwargs: object,
) -> MarkerReviewDecision:
    return MarkerReviewDecision(
        decision=decision,
        schema_version=MARKER_REVIEW_DECISION_SCHEMA_VERSION,
        reason=str(kwargs.pop("reason", "Reviewed marker occurrence.")),
        reviewed_at_utc="2026-09-04T12:30:00Z",
        reviewer_state=MARKER_REVIEWER_STATE_EXPLICIT_GUI,
        reviewer_identity=None,
        reviewer_identity_status=MARKER_REVIEWER_IDENTITY_STATUS_NOT_COLLECTED,
        source_file_path=str(_review_scope()["source_file_path"]),
        participant_id="P01",
        recording_id="P01_visit-1",
        session_id="visit-1",
        session_label="Pre at visit 1",
        condition_label=occurrence.condition_label,
        condition_code=occurrence.condition_code,
        repetition_index=occurrence.repetition_index,
        occurrence_key=occurrence.occurrence_key,
        reviewed_marker_plan_fingerprint=plan.fingerprint,
        reviewed_occurrence_fingerprint=occurrence.fingerprint,
        **kwargs,
    )


def _apply_review(
    plan: MarkerIntegrityPlan,
    occurrence: MarkerOccurrencePlan,
    decision: MarkerReviewDecision,
) -> ApprovedOccurrenceSpan:
    return apply_marker_review_decision(
        occurrence,
        decision,
        marker_plan_fingerprint=plan.fingerprint,
        review_scope=_review_scope(),
    )


def test_clean_occurrence_uses_declared_cycle_count_and_exact_project_code() -> None:
    plan = _plan([10, 16, 22, 28, 34])
    occurrence = plan.occurrences[0]

    assert occurrence.status == MARKER_STATUS_READY
    assert occurrence.raw_marker_count == 5
    assert occurrence.retained_marker_count == 5
    assert occurrence.expected_analyzed_cycles == 4
    assert occurrence.expected_analyzed_samples == 24
    assert (occurrence.proposed_start_sample, occurrence.proposed_stop_sample) == (
        10,
        34,
    )
    approved = approve_clean_occurrence(occurrence)
    assert (approved.start_sample, approved.stop_sample) == (10, 34)
    assert not approved.is_excluded


@pytest.mark.parametrize("setting,subject", [
    ("manual_excluded_participant_conditions", "P01"),
    ("manual_excluded_recording_conditions", "P01_visit-1"),
])
def test_persisted_condition_exclusion_resolves_short_markers_without_human_review(setting, subject):
    settings = {setting: {subject: ["Faces"]}}
    events = _events([10, 16])
    kwargs = dict(events=events, event_map={"Faces": 1}, sfreq=12, n_times=60,
                  frequency_protocol=_protocol(), marker_review_scope=_review_scope())
    unresolved = plan_preflight_qc_events(**kwargs)
    assert len(unresolved.unresolved_occurrences) == 1
    resolved = plan_preflight_qc_events(**kwargs, condition_exclusion_settings=settings)
    assert not resolved.unresolved_occurrences
    assert not resolved.spans
    payload = resolved.to_payload()
    receipt = payload["approved_occurrences"][0]["decision_payload"]
    assert receipt["reviewer_state"] == "persisted_condition_exclusion"
    assert receipt["reviewed_at_utc"] is None
    assert receipt["reviewer_identity"] is None
    assert receipt["evidence_reference"] == f"project.preprocessing.{setting}"
    assert payload == plan_preflight_qc_events(**kwargs, condition_exclusion_settings=settings).to_payload()
    approved = validate_approved_event_plan(
        event_plan_payload=payload, events=events, sampling_rate_hz=12,
        n_times=60, event_map={"Faces": 1}, protocol=_protocol(),
    )
    assert approved[0].is_excluded
    marker_module.validate_configured_condition_exclusions(
        payload, settings=settings, **_review_scope(),
    )
    with pytest.raises(MarkerIntegrityError, match="stale"):
        marker_module.validate_configured_condition_exclusions(
            payload, settings={}, **_review_scope(),
        )
    with pytest.raises(MarkerIntegrityError, match="different recording"):
        marker_module.validate_configured_condition_exclusions(
            payload, settings=settings, **{**_review_scope(), "participant_id": "P02"},
        )
    original = MarkerReviewDecision.from_payload(receipt)
    plan = _plan([10, 16])
    with pytest.raises(MarkerIntegrityError, match="not configured"):
        _apply_review(plan, plan.occurrences[0], original)
    with pytest.raises(MarkerIntegrityError, match="only exclude"):
        _apply_review(plan, plan.occurrences[0], replace(original, decision=MARKER_DECISION_RETAIN_FULL))


def _valence_marker_plan(
    onsets: list[tuple[int, int]],
    event_map: dict[str, int],
    *,
    marker_count: int = 147,
) -> MarkerIntegrityPlan:
    protocol = FrequencyProtocol.from_recurrence(
        6,
        5,
        expected_analyzed_oddball_cycles=144,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
        oddball_marker_code=55,
    )
    rows = []
    for onset, condition_code in onsets:
        rows.append([onset, 0, condition_code])
        # At 256 Hz, 1.2 Hz markers alternate 213/214-sample intervals.
        rows.extend(
            [onset + 256 + (index * 640 + 1) // 3, 0, 55]
            for index in range(marker_count)
        )
    return build_marker_integrity_plan(
        events=np.asarray(rows, dtype=np.int64),
        event_map=event_map,
        sampling_rate_hz=256,
        n_times=onsets[-1][0] + 80000,
        protocol=protocol,
    )


def test_repeated_condition_runs_each_keep_the_declared_144_cycle_span() -> None:
    plan = _valence_marker_plan(
        [(0, 24), (40000, 24)],
        {"High Arousal High Valence": 24},
    )

    assert plan.unresolved_occurrences == ()
    assert [item.repetition_index for item in plan.occurrences] == [0, 1]
    assert [item.raw_marker_count for item in plan.occurrences] == [147, 147]
    assert [item.expected_analyzed_cycles for item in plan.occurrences] == [144, 144]
    approved = [approve_clean_occurrence(item) for item in plan.occurrences]
    assert [(item.start_sample, item.stop_sample) for item in approved] == [
        (256, 30976),
        (40256, 70976),
    ]


def test_excess_continuous_markers_do_not_trigger_review_by_count_alone() -> None:
    plan = _valence_marker_plan(
        [(0, 24)],
        {"High Arousal High Valence": 24},
        marker_count=294,
    )
    occurrence = plan.occurrences[0]

    assert occurrence.raw_marker_count == 294
    assert occurrence.review_reasons == ()
    assert occurrence.status == MARKER_STATUS_READY
    approved = approve_clean_occurrence(occurrence)
    assert (approved.start_sample, approved.stop_sample) == (256, 30976)


@pytest.mark.parametrize("refresh, step, review", [(60, 10, False), (60.02, 10, False),
                                                    (59.94, 10, False), (100, 17, True), (100, 16, True)])
def test_marker_clock_must_support_the_requested_fft_bin(refresh, step, review):
    # Simulated 2048 Hz BioSemi samples, every seventh image, 27 analyzed cycles.
    protocol = FrequencyProtocol.from_recurrence(
        6, 7, expected_analyzed_oddball_cycles=27,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    samples = [round(2048 * step * (7 * k - 1) / refresh) for k in range(1, 31)]
    plan = build_marker_integrity_plan(
        events=_events(samples), event_map={"Faces": 1}, sampling_rate_hz=2048,
        n_times=samples[-1] + 2048, protocol=protocol,
    )
    occurrence, = plan.occurrences
    assert occurrence.requires_review is review
    if review:
        assert occurrence.review_reasons == ("marker_rate_off_fft_grid",)
        with pytest.raises(MarkerIntegrityError):
            approve_clean_occurrence(occurrence)
    else:
        assert occurrence.review_reasons == ()


@pytest.mark.parametrize("refresh, first", [(60, None), (59.94, 8), (60.06, 8)])
def test_rounded_source_markers_can_support_the_base_but_miss_higher_orders(refresh, first):
    # A 60 s window, 600 Hz recording, ten frames per image, every fifth image.
    samples = [round((5 * i + 4) * 6000 / refresh) for i in range(76)]
    assert marker_module.first_off_grid_harmonic(samples, 36000, 72) == first


@pytest.mark.parametrize("span, review", [(2302, True), (2303, False), (2304, False), (2399, False)])
def test_rate_check_respects_one_sample_uncertainty_and_ignores_unused_tail(span, review):
    # The target is bin 12. Four oddball intervals in 2304 samples imply bin 12.5.
    samples = [100 + round(i * span / 4) for i in range(5)]
    samples.append(samples[-1] + 820)
    plan = build_marker_integrity_plan(
        events=_events(samples), event_map={"Faces": 1}, sampling_rate_hz=1200,
        n_times=4000, protocol=_protocol(),
    )
    assert plan.occurrences[0].requires_review is review


@pytest.mark.parametrize("samples", [[6, 14, 22, 30], [6, 10, 14, 18, 22, 26, 30]])
def test_equal_duration_does_not_verify_the_wrong_number_of_oddball_cycles(samples):
    plan = _plan(samples)
    occurrence, = plan.occurrences
    assert not occurrence.contiguous_candidate_spans
    assert occurrence.review_reasons == ("marker_rate_off_fft_grid",)
    with pytest.raises(MarkerIntegrityError, match="unambiguous"):
        _apply_review(plan, occurrence, _review_decision(
            plan, occurrence, MARKER_DECISION_USE_CONTIGUOUS, verified_start_sample=6, verified_stop_sample=30,
        ))


def test_undeclared_condition_onset_combines_blocks_and_flags_the_interblock_gap() -> None:
    onsets = [(0, 24), (40000, 13), (80000, 21)]
    event_map = {"High Arousal High Valence": 24, "Condition 21": 21}
    incomplete_plan = _valence_marker_plan(onsets, event_map)
    combined = incomplete_plan.occurrences[0]

    assert combined.condition_code == 24
    assert combined.block_stop_sample == 80000
    assert combined.raw_marker_count == 294
    assert combined.review_reasons == ("missing_marker_gap",)

    # Every real condition start must be declared, including intervening blocks;
    # shared oddball code 55 cannot identify their condition or infer boundaries.
    complete_plan = _valence_marker_plan(onsets, {**event_map, "Condition 13": 13})
    assert complete_plan.unresolved_occurrences == ()
    assert [item.condition_code for item in complete_plan.occurrences] == [24, 13, 21]
    assert [item.raw_marker_count for item in complete_plan.occurrences] == [147] * 3
    assert complete_plan.occurrences[0].block_stop_sample == 40000
    for occurrence in complete_plan.occurrences:
        approved = approve_clean_occurrence(occurrence)
        assert approved.stop_sample - approved.start_sample == 30720


def test_only_exact_same_sample_duplicates_are_collapsed_and_reported() -> None:
    plan = _plan([10, 10, 16, 22, 28, 34])
    occurrence = plan.occurrences[0]

    assert occurrence.status == MARKER_STATUS_READY
    assert occurrence.raw_marker_samples == (10, 10, 16, 22, 28, 34)
    assert occurrence.retained_marker_samples == (10, 16, 22, 28, 34)
    assert occurrence.collapsed_duplicate_count == 1
    assert occurrence.duplicate_groups[0].sample == 10
    assert occurrence.duplicate_groups[0].collapsed_count == 1


def test_nonsimultaneous_early_marker_is_preserved_and_requires_review() -> None:
    plan = _plan([10, 12, 16, 22, 28, 34])
    occurrence = plan.occurrences[0]

    assert occurrence.status == MARKER_STATUS_REVIEW_REQUIRED
    assert occurrence.retained_marker_samples == (10, 12, 16, 22, 28, 34)
    assert "early_or_extra_marker" in occurrence.review_reasons
    assert occurrence.intervals[0].early_or_extra_marker is True


def test_missing_marker_gap_requires_occurrence_local_review() -> None:
    plan = _plan([10, 16, 28, 34, 40])
    occurrence = plan.occurrences[0]

    assert plan.unresolved_occurrences == (occurrence,)
    assert "missing_marker_gap" in occurrence.review_reasons
    gap = next(item for item in occurrence.intervals if item.missing_marker_gap)
    assert gap.interval_cycles == 2
    assert gap.estimated_missing_markers == 1
    with pytest.raises(MarkerIntegrityError, match="GUI review"):
        approve_clean_occurrence(occurrence)


def test_half_and_one_and_a_half_cycle_boundaries_are_not_crossed() -> None:
    plan = _plan([10, 13, 22], cycles=1)
    occurrence = plan.occurrences[0]

    assert [item.interval_cycles for item in occurrence.intervals] == [0.5, 1.5]
    assert not any(item.early_or_extra_marker for item in occurrence.intervals)
    assert not any(item.missing_marker_gap for item in occurrence.intervals)


def test_condition_specific_code_is_never_guessed_from_observed_events() -> None:
    plan = build_marker_integrity_plan(
        events=_events([10, 16, 22, 28, 34], marker_code=51),
        event_map={"Faces": 1},
        sampling_rate_hz=12,
        n_times=60,
        protocol=_protocol(marker_code=55),
    )
    occurrence = plan.occurrences[0]

    assert occurrence.oddball_marker_code == 55
    assert occurrence.raw_marker_count == 0
    assert occurrence.review_reasons == (
        "insufficient_project_oddball_markers",
    )


def _condition_marker_fixture():
    event_map = {f"Condition {code}": code for code in range(1, 6)}
    protocol = _protocol().with_condition_oddball_marker_codes(
        {code: 50 + code for code in event_map.values()}
    )
    rows = []
    for condition_code in event_map.values():
        onset = 60 * (condition_code - 1)
        marker_code = 50 + condition_code
        rows.append([onset, 0, condition_code])
        rows.extend(
            [onset + sample, 0, marker_code]
            for sample in (0, 10, 10, 16, 22, 28, 34, 60)
        )
        # A different condition's code must not contaminate this occurrence.
        rows.append([onset + 12, 0, 51 + condition_code % 5])
    return np.asarray(rows[::-1], dtype=np.int64), event_map, protocol


def test_condition_marker_map_selects_only_declared_occurrence_code() -> None:
    events, event_map, protocol = _condition_marker_fixture()
    original_events = events.copy()
    plan = build_marker_integrity_plan(
        events=events, event_map=event_map, sampling_rate_hz=12,
        n_times=300, protocol=protocol,
    )

    assert len(plan.occurrences) == 5
    for occurrence in plan.occurrences:
        onset = 60 * (occurrence.condition_code - 1)
        assert occurrence.oddball_marker_code == 50 + occurrence.condition_code
        assert occurrence.raw_marker_samples == tuple(
            onset + sample for sample in (10, 10, 16, 22, 28, 34)
        )
        assert occurrence.collapsed_duplicate_count == 1
        assert occurrence.status == MARKER_STATUS_READY
        assert (
            occurrence.proposed_start_sample, occurrence.proposed_stop_sample
        ) == (onset + 10, onset + 34)
    np.testing.assert_array_equal(events, original_events)


def test_condition_marker_map_does_not_replace_missing_markers_with_other_codes() -> None:
    events, event_map, protocol = _condition_marker_fixture()
    events[(events[:, 0] > 60) & (events[:, 0] < 120) & (events[:, 2] == 52), 2] = 55
    plan = build_marker_integrity_plan(
        events=events, event_map=event_map, sampling_rate_hz=12,
        n_times=300, protocol=protocol,
    )

    occurrence = plan.occurrences[1]
    assert occurrence.oddball_marker_code == 52
    assert occurrence.raw_marker_samples == ()
    assert occurrence.review_reasons == ("insufficient_project_oddball_markers",)
    assert all(
        other.status == MARKER_STATUS_READY
        for other in plan.occurrences if other.condition_code != 2
    )


def test_condition_marker_map_requires_every_configured_condition() -> None:
    events, event_map, _protocol_with_map = _condition_marker_fixture()
    protocol = _protocol().with_condition_oddball_marker_codes({1: 51})

    with pytest.raises(MarkerIntegrityError, match="condition"):
        build_marker_integrity_plan(
            events=events, event_map=event_map, sampling_rate_hz=12,
            n_times=300, protocol=protocol,
        )


def test_single_marker_plan_fingerprints_remain_unchanged() -> None:
    plan = _plan([10, 16, 22, 28, 34])

    assert _protocol().fingerprint == (
        "fabd2e754934df421fa7c14565d1d51119ae1bbb975536bf7ff42f6d97b12479"
    )
    assert plan.fingerprint == (
        "f9d2c0081b1d5c1e7592b461cbae24215ed8c7b888bc3b1ecf90a8c975d44be2"
    )
    assert plan.occurrences[0].fingerprint == (
        "37ae5505d521176b9a09fc9698a8ba79739907cac2f0ad06215110f7af616e5d"
    )


def _recording_marker_fixture(recording_id: str):
    mapping = {"SCP10": {1: 51, 2: 52}, "SCP22": {1: 55, 2: 55}}
    protocol = _protocol().with_recording_oddball_marker_codes(mapping)
    rows = []
    for code in (1, 2):
        onset = 60 * (code - 1)
        rows.append([onset, 0, code])
        rows.extend([onset + sample, 0, mapping[recording_id][code]] for sample in (10, 16, 22, 28, 34))
    return np.asarray(rows), {"Color": 1, "Objects": 2}, protocol


@pytest.mark.parametrize("recording_id,expected", [("SCP10", [51, 52]), ("SCP22", [55, 55])])
def test_recording_markers_share_global_protocol_but_bind_occurrence_plan(recording_id, expected):
    events, event_map, protocol = _recording_marker_fixture(recording_id)
    plan = plan_preflight_qc_events(
        events=events, event_map=event_map, sfreq=12, n_times=120,
        frequency_protocol=protocol, recording_id=recording_id,
    )
    assert plan.unresolved_occurrences == ()
    marker_plan = plan.marker_integrity_plan
    assert marker_plan["protocol_fingerprint"] == protocol.fingerprint
    assert marker_plan["recording_id"] == recording_id
    assert [occurrence["oddball_marker_code"] for occurrence in marker_plan["occurrences"]] == expected
    approved = validate_approved_event_plan(
        event_plan_payload=plan.to_payload(), events=events, event_map=event_map,
        sampling_rate_hz=12, n_times=120, protocol=protocol, recording_id=recording_id,
    )
    assert len(approved) == 2
    assert all(span.disposition == "automatic_clean" for span in approved)


@pytest.mark.parametrize("recording_id", [None, "missing"])
def test_recording_marker_plan_never_guesses_missing_recording_identity(recording_id):
    events, event_map, protocol = _recording_marker_fixture("SCP10")
    with pytest.raises(MarkerIntegrityError, match="[Rr]ecording"):
        build_marker_integrity_plan(
            events=events, event_map=event_map, sampling_rate_hz=12, n_times=120,
            protocol=protocol, recording_id=recording_id,
        )


def test_recording_marker_validation_rejects_another_recordings_saved_plan():
    events, event_map, protocol = _recording_marker_fixture("SCP10")
    plan = plan_preflight_qc_events(
        events=events, event_map=event_map, sfreq=12, n_times=120,
        frequency_protocol=protocol, recording_id="SCP10",
    )
    with pytest.raises(MarkerIntegrityError, match="recording identity is stale"):
        validate_approved_event_plan(
            event_plan_payload=plan.to_payload(), events=events, event_map=event_map,
            sampling_rate_hz=12, n_times=120, protocol=protocol, recording_id="SCP22",
        )


def test_unused_recording_identity_preserves_condition_only_marker_plan():
    events, event_map, protocol = _condition_marker_fixture()
    kwargs = dict(events=events, event_map=event_map, sampling_rate_hz=12, n_times=300, protocol=protocol)
    original = build_marker_integrity_plan(**kwargs)
    identified = build_marker_integrity_plan(**kwargs, recording_id="SCP10")
    assert identified.to_payload() == original.to_payload()
    assert "recording_id" not in identified.to_payload()


def test_long_occurrence_is_capped_to_project_target() -> None:
    occurrence = _plan([10, 16, 22, 28, 34, 40, 46]).occurrences[0]

    assert occurrence.status == MARKER_STATUS_READY
    assert occurrence.available_span_samples == 36
    assert (occurrence.proposed_start_sample, occurrence.proposed_stop_sample) == (
        10,
        34,
    )


def test_short_occurrence_is_reviewed_and_never_padded() -> None:
    plan = _plan([10, 16, 22, 28])
    occurrence = plan.occurrences[0]

    assert "shorter_than_expected_analyzed_cycles" in occurrence.review_reasons
    assert occurrence.proposed_stop_sample is None
    with pytest.raises(MarkerIntegrityError, match="cannot be retained without padding"):
        _apply_review(
            plan,
            occurrence,
            _review_decision(
                plan,
                occurrence,
                MARKER_DECISION_RETAIN_FULL,
                evidence_type="presentation_log",
                evidence_reference="log.json",
            ),
        )


def test_retain_full_requires_external_evidence_for_gap() -> None:
    plan = _plan([10, 16, 28, 34, 40])
    occurrence = plan.occurrences[0]

    with pytest.raises(MarkerIntegrityError, match="evidence type"):
        _apply_review(
            plan,
            occurrence,
            _review_decision(
                plan,
                occurrence,
                MARKER_DECISION_RETAIN_FULL,
            ),
        )

    approved = _apply_review(
        plan,
        occurrence,
        _review_decision(
            plan,
            occurrence,
            MARKER_DECISION_RETAIN_FULL,
            evidence_type="photodiode",
            evidence_note="Continuous and phase-correct through the missing trigger.",
        ),
    )
    assert (approved.start_sample, approved.stop_sample) == (10, 34)


def test_verified_contiguous_span_must_match_declared_exact_length() -> None:
    plan = _plan([10, 12, 18, 24, 30, 36])
    occurrence = plan.occurrences[0]

    assert occurrence.contiguous_candidate_spans == ((12, 36),)

    with pytest.raises(MarkerIntegrityError, match="exactly"):
        _apply_review(
            plan,
            occurrence,
            _review_decision(
                plan,
                occurrence,
                MARKER_DECISION_USE_CONTIGUOUS,
                verified_start_sample=12,
                verified_stop_sample=35,
            ),
        )

    approved = _apply_review(
        plan,
        occurrence,
        _review_decision(
            plan,
            occurrence,
            MARKER_DECISION_USE_CONTIGUOUS,
            verified_start_sample=12,
            verified_stop_sample=36,
        ),
    )
    assert approved.disposition == MARKER_DECISION_USE_CONTIGUOUS


def test_contiguous_candidates_exclude_only_spans_that_cross_bad_intervals() -> None:
    # The early marker at 31 creates an invalid interval starting at 30.
    # A span ending at 30 remains valid, as do the spans after the gap to 42.
    plan = _plan([6, 12, 18, 24, 30, 31, 42, 48, 54], cycles=2)
    occurrence = plan.occurrences[0]

    assert occurrence.review_reasons == ("early_or_extra_marker", "missing_marker_gap")
    assert occurrence.contiguous_candidate_spans == (
        (6, 18), (12, 24), (18, 30), (42, 54),
    )


def test_evoked_export_only_rejects_a_held_trigger_for_studio(monkeypatch):
    from types import SimpleNamespace
    from Main_App.exports import post_process

    events = _events([6, 12, 18, 24, 30])
    events[1, 1] = 1079
    monkeypatch.setattr(post_process, "_load_events_for_file", lambda **kwargs: (events, 60, 0, 12.))
    app = SimpleNamespace(data_paths=["P01.bdf"], settings={"event_id_map": {"Faces": 1}})
    _, _, starts = post_process._evoked_source_plan(app, _protocol(), "P01")
    assert list(starts.values()) == [6]

    studio = replace(_protocol(), oddball_marker_code_source="fpvs_studio_import")
    app.settings["analysis"] = {"frequency_protocol": studio.to_manifest()}
    with pytest.raises(ValueError, match="sample 6.*1079 to 55"):
        post_process._evoked_source_plan(app, studio, "P01")
    events[1, 1] = 101
    _, _, starts = post_process._evoked_source_plan(app, studio, "P01")
    assert list(starts.values()) == [6]


def test_evoked_crop_respects_a_reviewed_contiguous_start_and_recording_scope(monkeypatch):
    from types import SimpleNamespace
    from Main_App.exports import post_process

    markers = [10, 12, 18, 24, 30, 36]
    events = _events(markers)
    plan = _plan(markers)
    decision = _review_decision(
        plan, plan.occurrences[0], MARKER_DECISION_USE_CONTIGUOUS,
        verified_start_sample=12, verified_stop_sample=36,
    )
    scope = _review_scope()
    path = scope["source_file_path"]
    payload = plan_preflight_qc_events(
        events=events, event_map={"Faces": 1}, sfreq=12, n_times=60,
        frequency_protocol=_protocol(), marker_review_scope=scope,
        marker_review_decisions={"1:0": asdict(decision)},
    ).to_payload()
    app = SimpleNamespace(data_paths=[path], settings={
        "event_id_map": {"Faces": 1},
        "_fpvs_preflight_event_plans_by_file": {path: payload},
        "_fpvs_recording_id": scope["recording_id"],
        "_fpvs_session_id_by_file": {path: scope["session_id"]},
        "_fpvs_session_label_by_file": {path: scope["session_label"]},
    })
    monkeypatch.setattr(post_process, "_load_events_for_file", lambda **kwargs: (events, 60, 0, 12.))
    source, _, starts = post_process._evoked_source_plan(app, _protocol(), scope["recording_id"])
    crop, *_ = post_process._attempt_legacy_55_onbin_crop(
        np.arange(60)[None, :], 12., 0, 1, source, starts, -2, 1, 1, Fraction(2), 55, 3,
    )
    np.testing.assert_array_equal(crop[0], np.arange(14, 38))
    app.settings["_fpvs_recording_id"] = "another"
    with pytest.raises(MarkerIntegrityError, match="different recording"):
        post_process._evoked_source_plan(app, _protocol(), "another")


def test_exclusion_records_no_analysis_span() -> None:
    plan = _plan([10, 16])
    occurrence = plan.occurrences[0]
    approved = _apply_review(
        plan,
        occurrence,
        _review_decision(
            plan,
            occurrence,
            MARKER_DECISION_EXCLUDE,
            reason="Presentation stopped before the requested cycles completed.",
        ),
    )

    assert approved.is_excluded
    assert approved.start_sample is None
    assert approved.stop_sample is None


def test_manual_decision_requires_current_evidence_and_exact_scope() -> None:
    plan = _plan([10, 16])
    occurrence = plan.occurrences[0]
    decision = _review_decision(
        plan,
        occurrence,
        MARKER_DECISION_EXCLUDE,
        reason="Presentation stopped early.",
    )

    with pytest.raises(MarkerIntegrityError, match="different marker plan"):
        apply_marker_review_decision(
            occurrence,
            decision,
            marker_plan_fingerprint="c" * 64,
            review_scope=_review_scope(),
        )

    with pytest.raises(MarkerIntegrityError, match="different occurrence evidence"):
        _apply_review(
            plan,
            occurrence,
            replace(decision, reviewed_occurrence_fingerprint="c" * 64),
        )

    stale_scope = {**_review_scope(), "recording_id": "P01_visit-2"}
    with pytest.raises(MarkerIntegrityError, match="recording_id scope is stale"):
        apply_marker_review_decision(
            occurrence,
            decision,
            marker_plan_fingerprint=plan.fingerprint,
            review_scope=stale_scope,
        )


def test_manual_decision_allows_blank_reason_but_requires_time_and_reviewer_state() -> None:
    plan = _plan([10, 16])
    occurrence = plan.occurrences[0]
    decision = _review_decision(
        plan,
        occurrence,
        MARKER_DECISION_EXCLUDE,
        reason="Presentation stopped early.",
    )

    with pytest.raises(MarkerIntegrityError, match="schema is missing or stale"):
        _apply_review(plan, occurrence, replace(decision, schema_version=None))
    blank = _apply_review(plan, occurrence, replace(decision, reason=""))
    assert blank.decision_payload["reason"] == "No reason provided"
    assert blank.start_sample is None and blank.stop_sample is None
    explicit = _apply_review(plan, occurrence, replace(decision, reason="No reason provided"))
    assert explicit.fingerprint == blank.fingerprint
    with pytest.raises(MarkerIntegrityError, match="UTC timestamp"):
        _apply_review(
            plan,
            occurrence,
            replace(decision, reviewed_at_utc="2026-09-04T12:30:00-05:00"),
        )
    with pytest.raises(MarkerIntegrityError, match="cannot name a reviewer"):
        _apply_review(
            plan,
            occurrence,
            replace(decision, reviewer_identity="Invented User"),
        )


@pytest.mark.parametrize("blank_reason", [None, "", "  \t"])
def test_marker_comment_is_optional_without_relaxing_correction_evidence(blank_reason) -> None:
    plan = _plan([10, 16, 28, 34, 40])
    occurrence = plan.occurrences[0]
    decision = _review_decision(plan, occurrence, MARKER_DECISION_RETAIN_FULL)
    decision = replace(decision, reason=blank_reason)
    with pytest.raises(MarkerIntegrityError, match="evidence type"):
        _apply_review(plan, occurrence, decision)
    approved = _apply_review(plan, occurrence, replace(
        decision, evidence_type="presentation_log", evidence_reference="log.json#trial-4",
    ))
    assert approved.decision_payload["reason"] == "No reason provided"
    assert approved.decision_payload["evidence_reference"] == "log.json#trial-4"
    assert (approved.start_sample, approved.stop_sample) == (
        occurrence.proposed_start_sample, occurrence.proposed_stop_sample,
    )
    with pytest.raises(MarkerIntegrityError, match="explicit start and stop"):
        _apply_review(plan, occurrence, replace(decision, decision=MARKER_DECISION_USE_CONTIGUOUS))


def test_marker_plan_payload_carries_its_predecision_fingerprint() -> None:
    plan = _plan([10, 16])

    payload = plan.to_payload()

    assert payload["fingerprint"] == plan.fingerprint
    assert len(str(payload["fingerprint"])) == 64


def test_preflight_and_validation_build_marker_identity_once_per_recording(monkeypatch) -> None:
    identity_payload = MarkerIntegrityPlan._identity_payload
    identity_calls = []

    def counted(plan):
        identity_calls.append(plan)
        return identity_payload(plan)

    monkeypatch.setattr(MarkerIntegrityPlan, "_identity_payload", counted)
    protocol = _protocol()
    events = _events([10, 16, 28, 34, 40])
    events = np.concatenate([events, events + [60, 0, 0]])
    event_map = {"Faces": 1}
    settings = {"manual_excluded_participant_conditions": {"P01": ["Faces"]}}
    planned = plan_preflight_qc_events(
        events=events, event_map=event_map, sfreq=12, n_times=120,
        frequency_protocol=protocol, marker_review_scope=_review_scope(),
        condition_exclusion_settings=settings,
    )
    assert len(identity_calls) == 1

    approved = validate_approved_event_plan(
        event_plan_payload=planned.to_payload(), events=events, event_map=event_map,
        sampling_rate_hz=12, n_times=120, protocol=protocol,
    )
    assert len(approved) == 2 and all(span.is_excluded for span in approved)
    assert len(identity_calls) == 2


def test_preflight_applies_only_a_receipt_bound_to_its_current_plan() -> None:
    protocol = _protocol()
    events = _events([10, 16, 28, 34, 40])
    marker_plan = build_marker_integrity_plan(
        events=events,
        event_map={"Faces": 1},
        sampling_rate_hz=12,
        n_times=60,
        protocol=protocol,
    )
    occurrence = marker_plan.occurrences[0]
    decision = _review_decision(
        marker_plan,
        occurrence,
        MARKER_DECISION_EXCLUDE,
        reason="Presentation timing could not be verified.",
    )

    event_plan = plan_preflight_qc_events(
        events=events,
        event_map={"Faces": 1},
        sfreq=12,
        n_times=60,
        frequency_protocol=protocol,
        marker_review_decisions={"1:0": asdict(decision)},
        marker_review_scope=_review_scope(),
    )

    assert event_plan.unresolved_occurrences == ()
    assert event_plan.approved_occurrences[0]["decision_payload"] == asdict(
        decision
    )
    validated = validate_approved_event_plan(
        event_plan_payload=event_plan.to_payload(),
        events=events,
        sampling_rate_hz=12,
        n_times=60,
        event_map={"Faces": 1},
        protocol=protocol,
    )
    assert validated[0].is_excluded

    changed_events = _events([10, 16, 29, 34, 40])
    with pytest.raises(MarkerIntegrityError, match="different marker plan"):
        plan_preflight_qc_events(
            events=changed_events,
            event_map={"Faces": 1},
            sfreq=12,
            n_times=60,
            frequency_protocol=protocol,
            marker_review_decisions={"1:0": asdict(decision)},
            marker_review_scope=_review_scope(),
        )


def _authorized_exclusion(plan, occurrence, **kwargs):
    return build_authorized_marker_exclusion_decision(
        occurrence,
        marker_plan_fingerprint=plan.fingerprint,
        review_scope=_review_scope(),
        reviewer_identity="Study investigator",
        reason="Exclude the aborted occurrence; retain its complete restarted repetition.",
        evidence_reference="review-log.json#authorized-aborted-repeat-exclusion",
        reviewed_at_utc="2026-11-04T22:00:00Z",
        **kwargs,
    )


def test_authorized_exclusion_default_timestamp_satisfies_native_utc_receipt() -> None:
    plan = _plan([10, 16])
    occurrence = plan.occurrences[0]
    decision = build_authorized_marker_exclusion_decision(
        occurrence, marker_plan_fingerprint=plan.fingerprint,
        review_scope=_review_scope(), reviewer_identity="Study investigator",
        reason="The aborted repetition is excluded by explicit authorization.",
        evidence_reference="review-log.json#authorization",
    )

    assert decision.reviewed_at_utc.endswith("Z")
    assert _apply_review(plan, occurrence, decision).is_excluded


def test_authorized_non_gui_exclusion_retains_complete_restarted_occurrence() -> None:
    protocol = _protocol()
    events = np.asarray([
        [0, 0, 1], [10, 0, 55], [16, 0, 55],
        [60, 0, 1], *[[sample, 0, 55] for sample in (70, 76, 82, 88, 94)],
    ])
    original_events = events.copy()
    marker_plan = build_marker_integrity_plan(
        events=events, event_map={"Faces": 1}, sampling_rate_hz=12,
        n_times=120, protocol=protocol,
    )
    aborted, complete = marker_plan.occurrences
    assert aborted.requires_review and not complete.requires_review
    decision = _authorized_exclusion(marker_plan, aborted)

    preflight_plan = plan_preflight_qc_events(
        events=events, event_map={"Faces": 1}, sfreq=12,
        n_times=120, frequency_protocol=protocol,
        marker_review_decisions={aborted.occurrence_key: asdict(decision)},
        marker_review_scope=_review_scope(),
    )
    approved = validate_approved_event_plan(
        event_plan_payload=preflight_plan.to_payload(), events=events,
        sampling_rate_hz=12, n_times=120, event_map={"Faces": 1}, protocol=protocol,
    )

    assert not preflight_plan.unresolved_occurrences
    assert approved[0].is_excluded
    assert approved[0].start_sample is approved[0].stop_sample is None
    assert approved[0].decision_payload == asdict(decision)
    assert decision.reviewer_state == MARKER_REVIEWER_STATE_AUTHORIZED_REVIEW
    assert decision.reviewer_identity_status == MARKER_REVIEWER_IDENTITY_STATUS_PROVIDED
    assert decision.evidence_reference == "review-log.json#authorized-aborted-repeat-exclusion"
    assert approved[1] == approve_clean_occurrence(complete)
    assert (approved[1].start_sample, approved[1].stop_sample) == (70, 94)
    np.testing.assert_array_equal(events, original_events)


@pytest.mark.parametrize("changes, message", [
    ({"reviewer_identity": None}, "named reviewer and reason"),
    ({"reviewer_identity_status": MARKER_REVIEWER_IDENTITY_STATUS_NOT_COLLECTED}, "named reviewer and reason"),
    ({"reason": ""}, "named reviewer and reason"),
    ({"reason": "No reason provided"}, "named reviewer and reason"),
    ({"evidence_reference": " "}, "evidence reference"),
    ({"evidence_type": "presentation_log"}, "evidence reference"),
    ({"reviewed_at_utc": None}, "UTC timestamp"),
    ({"reviewed_at_utc": "2026-11-04T17:00:00-05:00"}, "UTC timestamp"),
])
def test_authorized_exclusion_requires_attribution_time_and_evidence_after_reload(changes, message) -> None:
    plan = _plan([10, 16])
    occurrence = plan.occurrences[0]
    payload = asdict(_authorized_exclusion(plan, occurrence))
    payload.update(changes)

    with pytest.raises(MarkerIntegrityError, match=message):
        _apply_review(plan, occurrence, MarkerReviewDecision.from_payload(payload))


@pytest.mark.parametrize("changes", [
    {"decision": MARKER_DECISION_RETAIN_FULL},
    {"decision": MARKER_DECISION_USE_CONTIGUOUS, "verified_start_sample": 10, "verified_stop_sample": 34},
    {"verified_start_sample": 10},
    {"verified_stop_sample": 34},
])
def test_authorized_marker_receipt_cannot_retain_or_reconstruct_an_interval(changes) -> None:
    plan = _plan([10, 16, 28, 34, 40])
    occurrence = plan.occurrences[0]
    decision = replace(_authorized_exclusion(plan, occurrence), **changes)

    with pytest.raises(MarkerIntegrityError, match="only exclude an occurrence"):
        _apply_review(plan, occurrence, decision)


@pytest.mark.parametrize("changes, message", [
    ({"reviewed_marker_plan_fingerprint": "a" * 64}, "different marker plan"),
    ({"reviewed_occurrence_fingerprint": "b" * 64}, "different occurrence evidence"),
    ({"source_file_path": str(Path("another.bdf").resolve())}, "different source file"),
    ({"participant_id": "P02"}, "participant_id scope is stale"),
    ({"recording_id": "P01_visit-2"}, "recording_id scope is stale"),
    ({"session_id": "visit-2"}, "session_id scope is stale"),
    ({"session_label": "Another session"}, "session_label scope is stale"),
    ({"repetition_index": 1}, "occurrence scope does not match"),
])
def test_authorized_exclusion_preserves_all_evidence_and_scope_guards(changes, message) -> None:
    plan = _plan([10, 16])
    occurrence = plan.occurrences[0]
    decision = replace(_authorized_exclusion(plan, occurrence), **changes)

    with pytest.raises(MarkerIntegrityError, match=message):
        _apply_review(plan, occurrence, decision)


def test_authorized_exclusion_cannot_be_reused_after_raw_marker_change() -> None:
    protocol = _protocol()
    events = _events([10, 16])
    plan = _plan([10, 16])
    occurrence = plan.occurrences[0]
    decision = _authorized_exclusion(plan, occurrence)

    with pytest.raises(MarkerIntegrityError, match="different marker plan"):
        plan_preflight_qc_events(
            events=_events([10, 17]), event_map={"Faces": 1}, sfreq=12,
            n_times=60, frequency_protocol=protocol,
            marker_review_decisions={occurrence.occurrence_key: asdict(decision)},
            marker_review_scope=_review_scope(),
        )
    np.testing.assert_array_equal(events, _events([10, 16]))


def test_plan_fingerprint_changes_with_raw_event_evidence() -> None:
    first = _plan([10, 16, 22, 28, 34])
    second = _plan([10, 16, 22, 29, 34])

    assert first.event_digest != second.event_digest
    assert first.fingerprint != second.fingerprint


def test_marker_code_must_be_distinct_from_condition_onset() -> None:
    protocol = _protocol(marker_code=1)

    with pytest.raises(MarkerIntegrityError, match="condition-onset"):
        build_marker_integrity_plan(
            events=_events([10, 16], marker_code=1),
            event_map={"Faces": 1},
            sampling_rate_hz=12,
            n_times=60,
            protocol=protocol,
        )


def test_runner_validation_accepts_only_current_fully_approved_preflight_plan() -> None:
    protocol = _protocol()
    events = _events([10, 16, 22, 28, 34])
    preflight_plan = plan_preflight_qc_events(
        events=events,
        event_map={"Faces": 1},
        sfreq=12.0,
        n_times=60,
        frequency_protocol=protocol,
    )

    approved = validate_approved_event_plan(
        event_plan_payload=preflight_plan.to_payload(),
        events=events,
        sampling_rate_hz=12,
        n_times=60,
        event_map={"Faces": 1},
        protocol=protocol,
    )

    assert len(approved) == 1
    assert (approved[0].start_sample, approved[0].stop_sample) == (10, 34)


@pytest.mark.parametrize("field,value", [
    ("verified_start_sample", 12.5), ("verified_stop_sample", 36.5),
    ("condition_code", True), ("repetition_index", False),
])
def test_manual_review_receipts_never_round_coordinates_or_identifiers(field, value):
    plan = _plan([10, 12, 18, 24, 30, 36])
    decision = _review_decision(
        plan, plan.occurrences[0], MARKER_DECISION_USE_CONTIGUOUS,
        verified_start_sample=12, verified_stop_sample=36,
    )
    with pytest.raises(MarkerIntegrityError):
        MarkerReviewDecision.from_payload({**asdict(decision), field: value})


@pytest.mark.parametrize("change", ["shift_clean", "skip_review", "shift_review", "wrong_candidate", "no_evidence"])
def test_saved_span_must_follow_current_marker_evidence_and_review(change):
    samples = [10, 16, 22, 28, 34] if change == "shift_clean" else [10, 12, 18, 24, 30, 36]
    events = _events(samples)
    plan = _plan(samples)
    occurrence = plan.occurrences[0]
    start, disposition, receipt = 11, "automatic_clean", None
    if change in ("shift_review", "wrong_candidate"):
        disposition = MARKER_DECISION_USE_CONTIGUOUS
        start = 13
        selected = 12 if change == "shift_review" else start
        receipt = asdict(_review_decision(
            plan, occurrence, disposition,
            verified_start_sample=selected, verified_stop_sample=selected + 24,
        ))
    elif change == "no_evidence":
        start, disposition = 10, MARKER_DECISION_RETAIN_FULL
        receipt = asdict(_review_decision(plan, occurrence, disposition))
    # A newly calculated fingerprint cannot justify a different or unreviewed crop.
    span = marker_module._approved_span(
        occurrence, disposition=disposition, start=start, stop=start + 24, decision_payload=receipt,
    )
    options = dict(events=events, event_map={"Faces": 1}, n_times=60)
    payload = plan_preflight_qc_events(sfreq=12, frequency_protocol=_protocol(), **options).to_payload()
    payload.update(approved_occurrences=[span.to_payload()], unresolved_occurrences=[])
    with pytest.raises(MarkerIntegrityError):
        validate_approved_event_plan(
            event_plan_payload=payload, sampling_rate_hz=12, protocol=_protocol(), **options,
        )


@pytest.mark.parametrize("key,value", [
    ("first_samp", 0.9), ("first_samp", False), ("n_times", 60.9),
    ("event_map", {"Faces": 1.5}), ("event_map", {"Faces": True}),
])
def test_marker_planning_never_truncates_the_acquisition_grid_or_onset_code(key, value):
    options = dict(events=_events([10, 16, 22, 28, 34]), event_map={"Faces": 1}, n_times=60)
    options[key] = value
    with pytest.raises(MarkerIntegrityError):
        build_marker_integrity_plan(sampling_rate_hz=12, protocol=_protocol(), **options)
    with pytest.raises(ValueError):
        plan_preflight_qc_events(sfreq=12, frequency_protocol=_protocol(), **options)


@pytest.mark.parametrize("key,value", [
    ("first_samp", 0.9), ("first_samp", False), ("n_times", 60.9), ("sfreq", 99),
])
def test_runner_rejects_conflicting_preflight_sample_grid(key, value):
    options = dict(events=_events([10, 16, 22, 28, 34]), event_map={"Faces": 1}, n_times=60)
    payload = plan_preflight_qc_events(sfreq=12, frequency_protocol=_protocol(), **options).to_payload()
    payload[key] = value
    with pytest.raises(MarkerIntegrityError):
        validate_approved_event_plan(
            event_plan_payload=payload, sampling_rate_hz=12, protocol=_protocol(), **options,
        )


@pytest.mark.parametrize("column,value", [
    (0, 10.5), (2, 55.5), (0, np.nan), (2, np.inf), (0, 2**63),
    (2, True), (2, np.bool_(True)), (2, np.ma.masked),
])
def test_noninteger_marker_evidence_cannot_reuse_an_approved_plan(column, value):
    protocol = _protocol()
    original = _events([10, 16, 22, 28, 34])
    options = dict(event_map={"Faces": 1}, n_times=60)
    plan = plan_preflight_qc_events(events=original, sfreq=12, frequency_protocol=protocol, **options)
    if value is np.ma.masked:
        events = np.ma.array(original, mask=False)
        events.mask[1, column] = True
    elif isinstance(value, (bool, np.bool_)):
        events = original.tolist()
        events[0][column] = value
    else:
        events = original.astype(np.uint64 if value == 2**63 else float)
        events[1, column] = value
    with pytest.raises(MarkerIntegrityError, match="integer"):
        plan_preflight_qc_events(events=events, sfreq=12, frequency_protocol=protocol, **options)
    with pytest.raises(MarkerIntegrityError, match="integer"):
        validate_approved_event_plan(
            event_plan_payload=plan.to_payload(), events=events, sampling_rate_hz=12, protocol=protocol, **options,
        )


def test_mixed_numeric_rows_keep_exact_signed_samples_before_conversion():
    sample = 2**53 + 1
    expected = marker_module.marker_event_digest(np.array([[sample, 0, 55]], dtype=np.int64))
    assert marker_module.marker_event_digest([[sample, 0.0, 55]]) == expected
    for rows in ([[-2**63 - 1, 0.0, 55]], [[0, 0, np.ma.masked]], [np.ma.array([0, 0, 55], mask=[0, 0, 1])]):
        with pytest.raises(MarkerIntegrityError, match="integer"):
            marker_module.marker_event_digest(rows)


def test_exactly_integral_event_values_preserve_marker_identity():
    original = _events([10, 16, 22, 28, 34])
    expected = marker_module.marker_event_digest(original)
    for dtype in (np.float64, np.uint64, np.int32):
        assert marker_module.marker_event_digest(original.astype(dtype)) == expected


@pytest.mark.parametrize("change", ["missing run", "sample", "fractional start", "digest", "count"])
def test_reviewed_marker_plan_must_still_describe_every_source_occurrence(change):
    events = _events([10, 16, 22, 28, 34])
    events = np.concatenate([events, events + [60, 0, 0]])
    protocol = _protocol()
    options = dict(events=events, event_map={"Faces": 1}, n_times=120)
    payload = plan_preflight_qc_events(**options, sfreq=12, frequency_protocol=protocol).to_payload()
    occurrences = payload["marker_integrity_plan"]["occurrences"]
    if change == "missing run":
        occurrences.pop()
        payload["approved_occurrences"].pop()
        payload["spans"].pop()
    elif change == "sample":
        occurrences[0]["retained_marker_samples"][0] += 1
    elif change == "fractional start":
        payload["approved_occurrences"][0]["start_sample"] += 0.5
    elif change == "digest":
        payload["event_digest"] = "0" * 64
    else:
        payload["event_count"] -= 1
    with pytest.raises(MarkerIntegrityError):
        validate_approved_event_plan(**options, event_plan_payload=payload, sampling_rate_hz=12, protocol=protocol)


def test_runner_validation_rejects_changed_event_stream() -> None:
    protocol = _protocol()
    original_events = _events([10, 16, 22, 28, 34])
    preflight_plan = plan_preflight_qc_events(
        events=original_events,
        event_map={"Faces": 1},
        sfreq=12.0,
        n_times=60,
        frequency_protocol=protocol,
    )

    with pytest.raises(MarkerIntegrityError, match="digest is stale"):
        validate_approved_event_plan(
            event_plan_payload=preflight_plan.to_payload(),
            events=_events([10, 16, 22, 29, 34]),
            sampling_rate_hz=12,
            n_times=60,
            event_map={"Faces": 1},
            protocol=protocol,
        )


def test_runner_validation_resolves_marker_code_for_each_approved_condition() -> None:
    events, event_map, protocol = _condition_marker_fixture()
    plan = plan_preflight_qc_events(
        events=events, event_map=event_map, sfreq=12, n_times=300,
        frequency_protocol=protocol,
    )
    payload = plan.to_payload()

    approved = validate_approved_event_plan(
        event_plan_payload=payload, events=events, event_map=event_map,
        sampling_rate_hz=12, n_times=300, protocol=protocol,
    )

    assert [span.condition_code for span in approved] == [1, 2, 3, 4, 5]
    assert [span.stop_sample - span.start_sample for span in approved] == [24] * 5
    payload["marker_integrity_plan"]["occurrences"][1]["oddball_marker_code"] = 55
    with pytest.raises(MarkerIntegrityError, match="marker code is stale"):
        validate_approved_event_plan(
            event_plan_payload=payload, events=events, event_map=event_map,
            sampling_rate_hz=12, n_times=300, protocol=protocol,
        )


def test_saved_condition_marker_plan_is_invalidated_when_mapping_changes() -> None:
    events, event_map, protocol = _condition_marker_fixture()
    plan = plan_preflight_qc_events(
        events=events, event_map=event_map, sfreq=12, n_times=300,
        frequency_protocol=protocol,
    )
    changed_protocol = protocol.with_condition_oddball_marker_codes(
        {1: 61, 2: 52, 3: 53, 4: 54, 5: 55}
    )

    with pytest.raises(MarkerIntegrityError, match="protocol is stale"):
        validate_approved_event_plan(
            event_plan_payload=plan.to_payload(), events=events, event_map=event_map,
            sampling_rate_hz=12, n_times=300, protocol=changed_protocol,
        )


def test_condition_specific_manual_review_receipt_survives_runner_validation() -> None:
    events, event_map, protocol = _condition_marker_fixture()
    events = events[~((events[:, 0] == 76) & (events[:, 2] == 52))]
    marker_plan = build_marker_integrity_plan(
        events=events, event_map=event_map, sampling_rate_hz=12,
        n_times=300, protocol=protocol,
    )
    occurrence = marker_plan.occurrences[1]
    assert "missing_marker_gap" in occurrence.review_reasons
    decision = _review_decision(marker_plan, occurrence, MARKER_DECISION_EXCLUDE)
    preflight_plan = plan_preflight_qc_events(
        events=events, event_map=event_map, sfreq=12, n_times=300,
        frequency_protocol=protocol,
        marker_review_decisions={occurrence.occurrence_key: asdict(decision)},
        marker_review_scope=_review_scope(),
    )

    approved = validate_approved_event_plan(
        event_plan_payload=preflight_plan.to_payload(), events=events,
        event_map=event_map, sampling_rate_hz=12, n_times=300, protocol=protocol,
    )

    assert [span.condition_code for span in approved if span.is_excluded] == [2]
    assert sum(span.disposition == "automatic_clean" for span in approved) == 4


def _original_interval_payloads(samples, *, sampling_rate_hz, oddball_rate_hz):
    """Scalar pre-optimization arithmetic, including its exact boundary rules."""
    payloads = []
    for start, stop in zip(samples, samples[1:], strict=False):
        delta = int(stop) - int(start)
        cycles = Fraction(delta) * oddball_rate_hz / sampling_rate_hz
        nearest = marker_module._round_positive_fraction(cycles)
        missing = cycles > marker_module.MISSING_MARKER_BOUNDARY_CYCLES
        payloads.append(marker_module.MarkerIntervalFinding(
            start_sample=int(start), stop_sample=int(stop), interval_samples=delta,
            interval_seconds=Fraction(delta) / sampling_rate_hz,
            interval_cycles=cycles, phase_residual_cycles=cycles - nearest,
            early_or_extra_marker=cycles < marker_module.EARLY_MARKER_BOUNDARY_CYCLES,
            missing_marker_gap=missing,
            estimated_missing_markers=max(1, nearest - 1) if missing else 0,
        ).to_payload())
    return payloads


@pytest.mark.parametrize("rates", [(Fraction(12), Fraction(2)), (Fraction(2048), Fraction(6, 5)), (Fraction(2048), Fraction(3, 10))])
def test_repeated_integer_intervals_match_original_exact_fraction_evidence(rates, monkeypatch):
    # Include repeated spacings, exact half/one-and-a-half cycle boundaries,
    # irregular intervals and origins that cannot be represented as float64.
    deltas = [1, 3, 6, 9, 10, 18, 1706, 1707] * 19
    samples = [2**53 + 31]
    for delta in deltas:
        samples.append(samples[-1] + delta)
    kwargs = {"sampling_rate_hz": rates[0], "oddball_rate_hz": rates[1]}
    expected = _original_interval_payloads(samples, **kwargs)
    calls = []
    original_round = marker_module._round_positive_fraction

    def counted_round(value):
        calls.append(value)
        return original_round(value)

    monkeypatch.setattr(marker_module, "_round_positive_fraction", counted_round)
    actual = marker_module._interval_findings(samples, **kwargs)

    assert [item.to_payload() for item in actual] == expected
    assert len(calls) == len(set(deltas))
    # Per-call reuse must never mix evidence from different project rates.
    changed = {**kwargs, "oddball_rate_hz": rates[1] * 2}
    assert [item.to_payload() for item in marker_module._interval_findings(samples, **changed)] == _original_interval_payloads(samples, **changed)


@pytest.mark.parametrize("origin", [0, -300, 2**53 + 31])
def test_marker_index_matches_original_occurrence_scan_with_duplicates_and_boundaries(origin):
    rows = [[origin + sample, 0, code] for sample, code in [
        (-1, 55), (0, 1), (0, 55), (10, 55), (10, 55), (16, 55),
        (22, 55), (28, 55), (34, 55), (35, 2), (35, 55),
        (40, 55), (46, 55), (52, 55), (52, 99), (58, 55),
        (64, 55), (70, 1), (70, 2), (70, 55), (75, 55),
        (81, 55), (87, 55), (93, 55), (99, 55), (100, 55),
    ]]
    # Reverse input order to exercise stable normalization, including tied
    # onsets: the first same-sample occurrence has an empty open interval.
    events = np.asarray(rows[::-1], dtype=np.int64)
    events_before = events.copy()
    plan = build_marker_integrity_plan(
        events=events, event_map={"Faces": 1, "Faces alias": 1, "Objects": 2},
        sampling_rate_hz=12, n_times=100, first_samp=origin, protocol=_protocol(),
    )
    normalized = marker_module._normalized_events(events)
    for occurrence in plan.occurrences:
        expected = tuple(int(row[0]) for row in normalized if
            occurrence.onset_sample < int(row[0]) < occurrence.block_stop_sample
            and int(row[2]) == 55)
        assert occurrence.raw_marker_samples == expected
        assert [item.to_payload() for item in occurrence.intervals] == _original_interval_payloads(
            tuple(dict.fromkeys(expected)), sampling_rate_hz=Fraction(12), oddball_rate_hz=Fraction(2),
        )
    np.testing.assert_array_equal(events, events_before)


@pytest.mark.parametrize("codes", [True, (True,), (1.0,), (2.2,), (55,), (256,), ([2],)])
def test_verified_studio_boundaries_require_distinct_integer_roles(codes):
    with pytest.raises(MarkerIntegrityError, match="Studio condition boundary"):
        build_marker_integrity_plan(
            events=_events([10, 16, 22, 28, 34]), sampling_rate_hz=12, n_times=60,
            event_map={"Faces": 1}, protocol=_protocol(), studio_onset_codes=codes,
        )


def test_studio_session_boundaries_stop_the_crop_and_keep_native_samples():
    from Main_App.projects.frequency_protocol import ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT

    protocol = replace(_protocol(), oddball_marker_code_source=ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT)
    events = np.array([[0, 0, 1], [3, 0, 55], [9, 0, 55], [12, 0, 58], [15, 0, 55],
                       [20, 0, 59], [24, 0, 1], *[[s, 0, 55] for s in (27, 33, 39, 45, 51)]])
    original = events.copy()
    kwargs = dict(events=events, sampling_rate_hz=12, n_times=60)
    plan = build_marker_integrity_plan(**kwargs, event_map={"Faces": 1}, protocol=protocol)
    partial, resumed = plan.occurrences
    assert partial.block_stop_sample == 12 and partial.raw_marker_samples == (3, 9)
    assert "studio_early_stop" in partial.review_reasons and partial.requires_review
    assert resumed.onset_sample == 24 and not resumed.requires_review
    assert plan.to_payload()["session_markers"] == [
        {"sample": 12, "code": 58, "label": "early_stop"},
        {"sample": 20, "code": 59, "label": "linked_restart"},
    ]
    assert np.array_equal(events, original)
    legacy = build_marker_integrity_plan(**kwargs, event_map={"Faces": 1, "Others": 58, "Places": 59},
                                         protocol=protocol)
    assert [o.condition_code for o in legacy.occurrences] == [1, 58, 59, 1]
    assert "session_markers" not in legacy.to_payload()
    manual = build_marker_integrity_plan(**kwargs, event_map={"Faces": 1}, protocol=_protocol())
    assert not manual.session_markers and manual.occurrences[0].block_stop_sample == 24
