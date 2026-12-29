from __future__ import annotations

from dataclasses import FrozenInstanceError
import json
from pathlib import Path

import pytest

from Main_App.io.studio_acquisition_evidence import (
    CONTRACT_STATUS,
    ReviewedRecordingAssociation,
    StudioAcquisitionEvidenceError,
    load_studio_acquisition_evidence,
    parse_studio_acquisition_evidence,
    reconcile_studio_marker_codes,
)


def _payload():
    return {
        "schema_version": "1.0",
        "contract_status": "candidate_receiver_validation_pending",
        "studio_version": "test-version",
        "execution_id": "execution-1",
        "project_id": "studio-project",
        "participant_number": "test-participant",
        "created_at_utc": "2026-09-28T10:00:00+00:00",
        "updated_at_utc": "2026-09-28T10:01:00Z",
        "wall_clock_meaning": "UTC evidence write time; not EEG synchronization",
        "callback_time_units": "seconds",
        "callback_time_origin": "per-run playback clock after warmup; not EEG time",
        "sent_status_meaning": "local transport submission only; receipt and disk logging unknown",
        "persistence_boundary": "between runs and on orderly failure; abrupt process loss may omit current run",
        "state": "completed",
        "recording": {
            "schema_version": 1,
            "selected_backend": "unicorn_udp",
            "effective_backend": "unicorn_udp",
            "selection_source": "local_settings",
            "udp_host": "127.0.0.1",
            "udp_port": 1000,
            "operator_confirmed_raw_bdf_recording": True,
            "recording_association": "operator hint, not a Toolbox recording ID",
            "receiver_validation": "pending",
            "recorded_marker_integrity": "unknown",
            "physical_timing": "uncharacterized",
            "acquisition_status": "unknown",
        },
        "runs": [{
            "run_id": "run-1",
            "condition_id": "condition-1",
            "condition_name": "Test condition",
            "code_map": [{"code": 55, "label": "oddball"}, {"code": 2, "label": "condition"}],
            "planned_event_count": 3,
            "attempted_events": [
                {"trigger_index": i, "frame_index": i * 50, "time_s": i * 0.8,
                 "code": code, "label": "oddball" if code == 55 else "condition",
                 "backend_name": "unicorn_udp", "status": "sent"}
                for i, code in enumerate([55, 55, 2])
            ],
            "state": "completed",
            "completed_frames": 150,
        }],
        "uninterpreted_extra": {"items": ["retained", {"value": 1}]},
    }


def _association(**updates):
    values = {"execution_id": "execution-1", "recording_id": "recording-1",
              "raw_sha256": "a" * 64, "review_id": "review-1"}
    return ReviewedRecordingAssociation(**(values | updates))


def _letter_stream():
    payload = _payload()
    run = payload["runs"][0]
    run["code_map"] = [{"code": 1, "label": "condition_start"}, {"code": 57, "label": "distractor_onset"}]
    for event, frame in zip(run["attempted_events"], [-1, 0, 6], strict=True):
        event.update(frame_index=frame, **run["code_map"][0 if frame == -1 else 1])
    return payload


def test_unicorn_preserves_a_studio_letter_stream_start_before_frame_zero():
    evidence = parse_studio_acquisition_evidence(_letter_stream())
    assert [event.frame_index for event in evidence.attempted_events] == [-1, 0, 6]
    result = reconcile_studio_marker_codes(evidence, [1, 57, 57], association=_association())
    assert result.status == "code_sequence_match"


@pytest.mark.parametrize("frame,label", [(-1, "distractor_onset"), (-2, "condition_start"), (False, "condition_start")])
def test_only_valid_pre_stream_roles_can_use_negative_frames(frame, label):
    payload = _letter_stream()
    payload["runs"][0]["attempted_events"][0].update(frame_index=frame, label=label)
    with pytest.raises(StudioAcquisitionEvidenceError, match="frame_index"):
        parse_studio_acquisition_evidence(payload)


@pytest.mark.parametrize("frame", [-1, -120])
@pytest.mark.parametrize("fault", [None, "missing start", "late start", "wrong map", "shared", "lead only"])
def test_fixation_lead_in_precedes_the_frame_zero_start(frame, fault):
    payload = _payload()
    run = payload["runs"][0]
    run["code_map"] = [{"code": 101, "label": "fixation_lead_in"}, {"code": 3, "label": "condition_start"},
                       {"code": 55, "label": "oddball_onset"}]
    events = run["attempted_events"]
    for event, entry, position in zip(events, run["code_map"], (frame, 0, 40), strict=True):
        event.update(entry, frame_index=position)
    del events[0]["time_s"]
    if fault == "missing start":
        events[1].update(run["code_map"][2])
    elif fault == "late start":
        events[1]["frame_index"] = 1
    elif fault == "wrong map":
        run["code_map"][0]["label"] = "condition_start"
    elif fault == "shared":
        events[0]["code"] = run["code_map"][0]["code"] = 3
    elif fault == "lead only":
        del events[1:]
        run["planned_event_count"] = 1
    evidence = parse_studio_acquisition_evidence(payload)
    assert evidence.attempted_events[0].frame_index == frame
    codes = [event["code"] for event in events]
    result = reconcile_studio_marker_codes(evidence, codes, association=_association())
    assert result.code_sequence_equal
    assert result.status == ("incomplete_sender_evidence" if fault else "code_sequence_match")


@pytest.mark.parametrize("frame", [0, 1, False, -1.0])
def test_fixation_lead_in_requires_a_negative_integer_frame(frame):
    payload = _payload()
    payload["runs"][0]["attempted_events"][0].update(frame_index=frame, label="fixation_lead_in")
    with pytest.raises(StudioAcquisitionEvidenceError, match="frame_index"):
        parse_studio_acquisition_evidence(payload)


@pytest.mark.parametrize("fault", ["repeated", "zero frames", "stopped", "wrong role", "only lead"])
def test_pre_stream_evidence_does_not_imply_complete_presentation(fault):
    payload = _letter_stream()
    run = payload["runs"][0]
    events = run["attempted_events"]
    if fault == "repeated":
        events[1].update(frame_index=-1, code=1, label="condition_start")
    elif fault == "wrong role":
        run["code_map"][0]["label"] = "distractor_onset"
    else:
        del events[1:]
        run.update(completed_frames=0, planned_event_count=1)
        if fault == "only lead":
            run.pop("completed_frames")
        if fault == "stopped":
            payload["state"] = run["state"] = "aborted"
    evidence = parse_studio_acquisition_evidence(payload)
    codes = [attempt["code"] for attempt in events]
    result = reconcile_studio_marker_codes(evidence, codes, association=_association())
    assert result.status == "incomplete_sender_evidence"


def test_candidate_envelope_preserves_order_repeats_clocks_and_immutable_raw_data():
    payload = _payload()
    evidence = parse_studio_acquisition_evidence(payload)
    assert evidence.schema_version == "1.0"
    assert evidence.recording["schema_version"] == 1
    assert evidence.contract_status == CONTRACT_STATUS
    assert [event.code for event in evidence.attempted_events] == [55, 55, 2]
    assert [event.time_s for event in evidence.attempted_events] == [0.0, 0.8, 1.6]
    assert evidence.runs[0].code_map == ((55, "oddball"), (2, "condition"))
    payload["runs"][0]["attempted_events"][0]["code"] = 99
    payload["uninterpreted_extra"]["items"].append("later")
    assert evidence.attempted_events[0].code == 55
    assert len(evidence.raw_payload["uninterpreted_extra"]["items"]) == 2
    with pytest.raises(TypeError):
        evidence.raw_payload["uninterpreted_extra"]["items"][1]["value"] = 2
    with pytest.raises(FrozenInstanceError):
        evidence.attempted_events[0].code = 99
    assert not hasattr(evidence.attempted_events[0], "sample")
    assert not hasattr(evidence, "timing_offset")


@pytest.mark.parametrize("field,value", [
    ("schema_version", 1), ("schema_version", "2.0"),
    ("contract_status", "qualified"), ("callback_time_origin", "EEG time"),
    ("sent_status_meaning", "received"), ("state", "unknown"),
    ("created_at_utc", "2026-09-28T10:00:00"),
    ("created_at_utc", "2026-09-28T10:00:00+01:00"),
    ("participant_session_number", True), ("participant_number", ""),
])
def test_rejects_unknown_or_ambiguous_envelope(field, value):
    payload = _payload()
    payload[field] = value
    with pytest.raises(StudioAcquisitionEvidenceError):
        parse_studio_acquisition_evidence(payload)


@pytest.mark.parametrize("field,value", [
    ("schema_version", "1"), ("schema_version", True),
    ("selection_source", "unknown"), ("selected_backend", "serial"), ("effective_backend", "serial"),
    ("udp_host", "remote-host"), ("udp_port", True), ("udp_port", 65536),
    ("operator_confirmed_raw_bdf_recording", 1), ("receiver_validation", "passed"),
    ("recorded_marker_integrity", "verified"), ("physical_timing", "calibrated"),
])
def test_rejects_non_unicorn_or_promoted_recording_snapshot(field, value):
    payload = _payload()
    payload["recording"][field] = value
    with pytest.raises(StudioAcquisitionEvidenceError):
        parse_studio_acquisition_evidence(payload)


@pytest.mark.parametrize("field,value", [
    ("code", 0), ("code", 256), ("code", "55"), ("code", True),
    ("time_s", float("nan")), ("time_s", float("inf")), ("time_s", -1),
    ("time_s", True), ("frame_index", 1.5), ("trigger_index", -1),
    ("status", "skipped_disabled"), ("backend_name", "serial"),
])
def test_rejects_invalid_attempts_without_coercing_or_dropping_them(field, value):
    payload = _payload()
    payload["runs"][0]["attempted_events"][0][field] = value
    with pytest.raises(StudioAcquisitionEvidenceError):
        parse_studio_acquisition_evidence(payload)


def test_optional_none_fields_and_empty_message_are_preserved():
    payload = _payload()
    event = payload["runs"][0]["attempted_events"][0]
    event["time_s"] = None
    event["message"] = ""
    payload["session_id"] = None
    evidence = parse_studio_acquisition_evidence(payload)
    assert evidence.attempted_events[0].time_s is None
    assert evidence.attempted_events[0].message == ""


def test_load_is_read_only_and_duplicate_keys_are_rejected(tmp_path):
    path = tmp_path / "candidate.acquisition-v1.json"
    path.write_text(json.dumps(_payload()), encoding="utf-8")
    original = path.read_bytes()
    assert load_studio_acquisition_evidence(path).execution_id == "execution-1"
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]
    path.write_text('{"schema_version":"1.0", "schema_version":"2.0"}', encoding="utf-8")
    with pytest.raises(StudioAcquisitionEvidenceError, match="Duplicate JSON key"):
        load_studio_acquisition_evidence(path)
    path.write_text("{", encoding="utf-8")
    with pytest.raises(StudioAcquisitionEvidenceError, match="Cannot read"):
        load_studio_acquisition_evidence(path)
    with pytest.raises(StudioAcquisitionEvidenceError, match="Cannot read"):
        load_studio_acquisition_evidence(tmp_path / "missing.json")


def test_reconciliation_requires_review_and_never_promotes_candidate_state():
    evidence = parse_studio_acquisition_evidence(_payload())
    result = reconcile_studio_marker_codes(evidence, [55, 55, 2], association=_association())
    assert result.status == "code_sequence_match"
    assert result.code_sequence_equal
    assert result.attempted_count == result.recorded_count == 3
    assert evidence.recording["receiver_validation"] == "pending"
    assert evidence.recording["recorded_marker_integrity"] == "unknown"
    assert not hasattr(result, "scientific_eligible")
    assert reconcile_studio_marker_codes(evidence, [55, 2], association=_association()).status == "code_sequence_mismatch"
    for association in (None, _association(execution_id="different"),
                        _association(review_id=""), _association(raw_sha256="not-a-hash")):
        with pytest.raises(StudioAcquisitionEvidenceError):
            reconcile_studio_marker_codes(evidence, [55, 55, 2], association=association)
    with pytest.raises(StudioAcquisitionEvidenceError):
        reconcile_studio_marker_codes(evidence, [55, True, 2], association=_association())


def test_sender_error_is_not_discarded_even_when_sequence_matches():
    payload = _payload()
    payload["runs"][0]["attempted_events"][1]["status"] = "error"
    evidence = parse_studio_acquisition_evidence(payload)
    result = reconcile_studio_marker_codes(evidence, [55, 55, 2], association=_association())
    assert result.status == "sender_errors_unresolved"
    assert result.code_sequence_equal and result.send_error_count == 1
    assert evidence.attempted_events[1].status == "error"


@pytest.mark.parametrize("change", ["aborted", "count", "empty", "run_started"])
def test_partial_evidence_cannot_report_unqualified_match(change):
    payload = _payload()
    if change == "aborted":
        payload["state"] = "aborted"
    elif change == "count":
        payload["runs"][0]["planned_event_count"] = 4
    elif change == "run_started":
        payload["runs"][0]["state"] = "started"
    else:
        payload["runs"] = []
    evidence = parse_studio_acquisition_evidence(payload)
    codes = [event.code for event in evidence.attempted_events]
    result = reconcile_studio_marker_codes(evidence, codes, association=_association())
    assert result.code_sequence_equal
    assert result.status == "incomplete_sender_evidence"


@pytest.mark.parametrize("offset", [0, 2, 3, 4])
def test_equal_codes_do_not_hide_a_break_between_run_indices(offset):
    payload = _payload()
    first = payload["runs"][0]
    payload["runs"].append(dict(first, run_id="next", attempted_events=[
        dict(event, trigger_index=offset + i) for i, event in enumerate(first["attempted_events"])
    ]))
    evidence = parse_studio_acquisition_evidence(payload)
    result = reconcile_studio_marker_codes(evidence, [55, 55, 2] * 2, association=_association())
    assert result.code_sequence_equal
    assert result.status == ("code_sequence_match" if offset == 3 else "incomplete_sender_evidence")


@pytest.mark.parametrize("selection", ["project_settings", "legacy_project", "local_settings"])
def test_recognizes_studio_recording_selection_sources(selection):
    payload = _payload()
    payload["recording"]["selection_source"] = selection
    evidence = parse_studio_acquisition_evidence(payload)
    assert evidence.recording["selection_source"] == selection
    assert reconcile_studio_marker_codes(evidence, [55, 55, 2], association=_association()).status == "code_sequence_match"


@pytest.mark.parametrize("frames,complete", [(0, False), (100, False), (101, True), (None, True)])
def test_code_equality_preserves_but_flags_impossible_frame_receipts(frames, complete):
    payload = _payload()
    payload["runs"][0]["completed_frames"] = frames
    evidence = parse_studio_acquisition_evidence(payload)
    result = reconcile_studio_marker_codes(evidence, [55, 55, 2], association=_association())
    assert result.code_sequence_equal
    assert result.status == ("code_sequence_match" if complete else "incomplete_sender_evidence")
    assert evidence.raw_payload["runs"][0]["completed_frames"] == frames


@pytest.mark.parametrize("fault", ["empty", "index", "frame", "clock", "code_map", "wrong role", "late start", "export"])
def test_inconsistent_sender_evidence_stays_inspectable_even_if_recorded_codes_agree(fault):
    payload = _payload()
    run = payload["runs"][0]
    events = run["attempted_events"]
    if fault == "empty":
        run["planned_event_count"] = 0
        events.clear()
    elif fault == "index":
        events[-1]["trigger_index"] += 1
    elif fault == "frame":
        events[-1]["frame_index"] = events[-2]["frame_index"]
    elif fault == "clock":
        events[0]["time_s"] = 1.7
        events[1]["time_s"] = None
    elif fault == "code_map":
        run["code_map"][0]["code"] = 199
    elif fault == "wrong role":
        events[0]["label"] = "condition_start"
    elif fault == "late start":
        run["code_map"][1]["label"] = events[-1]["label"] = "condition_start"
    else:
        payload["export_error"] = "Incomplete write"
    evidence = parse_studio_acquisition_evidence(payload)
    codes = [item["code"] for item in events]
    result = reconcile_studio_marker_codes(evidence, codes, association=_association())
    assert result.code_sequence_equal and result.attempted_count == len(codes)
    assert result.status == "incomplete_sender_evidence"


def test_optional_times_and_session_wide_attempt_indices_reset_per_run():
    payload = _payload()
    second = _payload()["runs"][0]
    second["run_id"] = "run-2"
    second["attempted_events"][1]["time_s"] = None
    for attempt in second["attempted_events"]:
        attempt["trigger_index"] += 3
    payload["runs"].append(second)
    evidence = parse_studio_acquisition_evidence(payload)
    comparison = reconcile_studio_marker_codes(evidence, [55, 55, 2] * 2, association=_association())
    assert comparison.status == "code_sequence_match"


def test_disabled_backend_remains_inspectable_but_not_reconcilable():
    payload = _payload()
    payload["recording"]["effective_backend"] = "null"
    payload["runs"][0]["attempted_events"] = []
    evidence = parse_studio_acquisition_evidence(payload)
    with pytest.raises(StudioAcquisitionEvidenceError, match="Disabled"):
        reconcile_studio_marker_codes(evidence, [], association=_association())


def test_duplicate_run_id_is_rejected_and_per_run_clocks_are_not_flattened():
    payload = _payload()
    second = _payload()["runs"][0]
    payload["runs"].append(second)
    with pytest.raises(StudioAcquisitionEvidenceError, match="Duplicate run_id"):
        parse_studio_acquisition_evidence(payload)
    second["run_id"] = "run-2"
    evidence = parse_studio_acquisition_evidence(payload)
    assert [event.time_s for event in evidence.attempted_events] == [0.0, 0.8, 1.6] * 2


def test_retained_receiver_fixture_preserves_all_426_samples_and_adjacent_repeats():
    path = Path(__file__).parents[1] / "fixtures" / "unicorn_receiver" / "retained_426_marker_receipt.json"
    text = path.read_text(encoding="utf-8")
    receipt = json.loads(text)
    events = receipt["events"]
    assert len(events) == receipt["recorded_markers"] == receipt["expected_markers"] == 426
    assert receipt["sampling_hz"] == 250
    assert receipt["sample_count"] == 22621
    assert receipt["exact_sequence_match"] and receipt["bdf_csv_trigger_samples_exact_match"]
    assert set(event["code"] for event in events) == set(range(1, 256))
    assert all(a["sample"] < b["sample"] for a, b in zip(events, events[1:]))
    repeated_adjacent = [a["sample"] for a, b in zip(events, events[1:])
                         if a["code"] == b["code"] and b["sample"] == a["sample"] + 1]
    assert repeated_adjacent == [16663, 16679, 16764, 16780]
    assert receipt["format"]["reserved"] == "24BIT"
    assert receipt["format"]["eeg_dimension"] == "?V"
    assert not receipt["format"]["bdf_plus_annotations_present"]
    assert "sender_monotonic_s" not in text and "bdf_header_date" not in text
    assert all(set(event) == {"sample", "code"} for event in events)


def test_session_markers_reconcile_only_in_recorded_order():
    payload = _payload()
    payload["session_id"] = "continuation-" + "a" * 32 + "-" + "b" * 32
    restart = dict(code=59, label="linked_restart", backend_name="unicorn_udp", status="sent",
                   attempted_at_utc="2026-12-16T10:00:00Z")
    payload["session_markers"] = [restart]
    valid = parse_studio_acquisition_evidence(payload)
    result = reconcile_studio_marker_codes(valid, [59, 55, 55, 2], association=_association())
    assert result.status == "code_sequence_match" and result.attempted_count == 4
    assert len(valid.attempted_events) == 3
    for codes in ([55, 55, 2], [55, 59, 55, 2], [59, 59, 55, 55, 2]):
        assert not reconcile_studio_marker_codes(valid, codes, association=_association()).code_sequence_equal
    stop = dict(restart, code=58, label="early_stop")
    payload["session_markers"].append(stop)
    with pytest.raises(StudioAcquisitionEvidenceError):
        parse_studio_acquisition_evidence(payload)
    payload["state"] = "aborted"
    partial = parse_studio_acquisition_evidence(payload)
    result = reconcile_studio_marker_codes(partial, [59, 55, 55, 2, 58], association=_association())
    assert result.code_sequence_equal and result.status == "incomplete_sender_evidence"
    stop["status"] = "error"
    result = reconcile_studio_marker_codes(parse_studio_acquisition_evidence(payload),
                                           [59, 55, 55, 2], association=_association())
    assert result.status == "sender_errors_unresolved"
    payload["session_markers"].reverse()
    with pytest.raises(StudioAcquisitionEvidenceError):
        parse_studio_acquisition_evidence(payload)
