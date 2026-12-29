from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from Main_App.io.eeg_geometry import biosemi64_geometry_identity
from Main_App.processing.marker_integrity import (
    MARKER_REVIEW_DECISION_SCHEMA_VERSION,
    MARKER_REVIEWER_IDENTITY_STATUS_NOT_COLLECTED,
    MARKER_REVIEWER_STATE_EXPLICIT_GUI,
    build_marker_integrity_plan,
)
from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events
from Main_App.processing.processing_controller import RawFileInfo
from Main_App.processing.processing_ledger import (
    EXPECTED_CELL_ACTION_EXCLUDE_CONDITION,
    EXPECTED_CELL_ACTION_EXCLUDE_RECORDING,
    EXPECTED_CELL_ACTION_LEGACY_UNKNOWN,
    EXPECTED_CELL_ACTION_PROCESS,
    EXPECTED_PLANNING_STATE_LEGACY_UNKNOWN,
    EXPECTED_PLANNING_STATE_PLANNED,
    EXPECTED_RECORDING_ACTION_EXCLUDE,
    EXPECTED_RECORDING_ACTION_LEGACY_UNKNOWN,
    EXPECTED_RECORDING_ACTION_PROCESS,
    EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY,
    EXPECTED_WORKBOOK_NOT_REQUIRED,
    EXPECTED_WORKBOOK_REQUIRED,
    EXPECTED_WORKBOOK_UNRESOLVED,
    ExpectedRecordingConditionPlan,
    ExpectedRecordingConditionPlanError,
    ProcessingInputState,
    ProcessingPlan,
    additional_preflight_infos_for_chosen_scope,
    build_expected_recording_condition_plan,
    load_expected_recording_condition_plan,
    save_expected_recording_condition_plan,
    save_ledger,
)
from Main_App.projects.frequency_protocol import (
    EXPECTED_CYCLES_SOURCE_MANUAL,
    FrequencyProtocol,
)


def _protocol(*, cycles: int = 2) -> FrequencyProtocol:
    return FrequencyProtocol.from_recurrence(
        5,
        5,
        expected_analyzed_oddball_cycles=cycles,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )


def _processing_plan(
    tmp_path: Path,
    *,
    event_map: dict[str, int],
    infos: tuple[RawFileInfo, ...] | None = None,
    statuses: tuple[str, ...] | None = None,
) -> ProcessingPlan:
    if infos is None:
        raw_file = tmp_path / "P01.bdf"
        raw_file.write_bytes(b"raw-one")
        infos = (RawFileInfo(raw_file.resolve(), "P01"),)
    if statuses is None:
        statuses = tuple("new" for _info in infos)
    states: list[ProcessingInputState] = []
    for info, status in zip(infos, statuses, strict=True):
        outputs = tuple(
            (
                tmp_path
                / "1 - Excel Data Files"
                / label
                / f"{info.output_stem}_{label}_Results.xlsx"
            ).resolve()
            for label in event_map
        )
        states.append(
            ProcessingInputState(
                info=info,
                participant_id=info.subject_id,
                status=status,
                reason="test",
                expected_outputs=outputs,
            )
        )
    return ProcessingPlan(
        states=tuple(states),
        fingerprint="processing-fingerprint",
        condition_labels=tuple(event_map),
        geometry_identity=biosemi64_geometry_identity(),
    )


def test_additional_preflight_selects_only_unreviewed_files_in_the_chosen_scope(tmp_path):
    def recording(participant, visit="first"):
        recording_id = f"{participant}__{visit}"
        return RawFileInfo(tmp_path / f"{recording_id}.bdf", participant, recording_id=recording_id)

    by_id = recording("P1")
    by_path = recording("P2")
    excluded_participant = recording("P3")
    excluded_visit = recording("P4")
    other_visit = recording("P4", "second")
    header_only = recording("P5")
    excluded_state = recording("P6")
    completed = recording("P7")
    invalid_approval = recording("P8")
    plan = _processing_plan(
        tmp_path, event_map={"Faces": 1},
        infos=(by_id, by_path, other_visit, excluded_participant, excluded_visit,
               header_only, excluded_state, completed, invalid_approval),
        statuses=("new", "new", "new", "new", "new", "new", "excluded", "completed", "new"),
    )
    settings = {
        "_fpvs_preflight_event_plans_by_file": {
            by_id.processing_id.lower(): {},
            str(tmp_path / "subfolder" / ".." / by_path.path.name): {"reviewed": True},
            invalid_approval.processing_id: [],
        },
        "manual_excluded_participants": "p3",
        "manual_excluded_recordings": [excluded_visit.processing_id.lower()],
        "_fpvs_preflight_recording_not_started_files": str(header_only.path),
    }

    assert additional_preflight_infos_for_chosen_scope(plan, settings) == (other_visit, invalid_approval)
    assert additional_preflight_infos_for_chosen_scope(replace(plan, choice="reprocess_all"), settings) == (
        other_visit, completed, invalid_approval,
    )


def test_additional_preflight_treats_malformed_plan_collection_as_unreviewed(tmp_path):
    plan = _processing_plan(tmp_path, event_map={"Faces": 1})
    info = plan.states[0].info
    settings = {"_fpvs_preflight_event_plans_by_file": [info.processing_id]}
    assert additional_preflight_infos_for_chosen_scope(plan, settings) == (info,)


def _approved_event_plan(
    *,
    event_map: dict[str, int],
    events: list[list[int]],
    protocol: FrequencyProtocol | None = None,
    decisions: dict[str, dict[str, object]] | None = None,
    reviewed_path: Path | None = None,
    n_times: int = 100,
    first_samp: int = 0,
    recording_id: str | None = None,
) -> dict[str, object]:
    resolved_protocol = protocol or _protocol()
    event_array = np.asarray(events, dtype=np.int64)
    review_scope = {
        "source_file_path": str(reviewed_path.resolve()) if reviewed_path else None,
        "participant_id": "P01",
        "recording_id": None,
        "session_id": None,
        "session_label": None,
    }
    audited_decisions: dict[str, dict[str, object]] | None = None
    if decisions:
        marker_plan = build_marker_integrity_plan(
            events=event_array,
            event_map=event_map,
            sampling_rate_hz=10.0,
            n_times=n_times,
            first_samp=first_samp,
            protocol=resolved_protocol,
            recording_id=recording_id,
        )
        occurrences = {
            occurrence.occurrence_key: occurrence
            for occurrence in marker_plan.occurrences
        }
        audited_decisions = {}
        for occurrence_key, raw_decision in decisions.items():
            occurrence = occurrences[occurrence_key]
            audited_decisions[occurrence_key] = {
                **raw_decision,
                "schema_version": MARKER_REVIEW_DECISION_SCHEMA_VERSION,
                "reason": "Exclude this occurrence in the QC-20 fixture.",
                "reviewed_at_utc": "2026-09-04T12:00:00Z",
                "reviewer_state": MARKER_REVIEWER_STATE_EXPLICIT_GUI,
                "reviewer_identity": None,
                "reviewer_identity_status": (
                    MARKER_REVIEWER_IDENTITY_STATUS_NOT_COLLECTED
                ),
                **review_scope,
                "condition_label": occurrence.condition_label,
                "condition_code": occurrence.condition_code,
                "repetition_index": occurrence.repetition_index,
                "occurrence_key": occurrence.occurrence_key,
                "reviewed_marker_plan_fingerprint": marker_plan.fingerprint,
                "reviewed_occurrence_fingerprint": occurrence.fingerprint,
            }
    return plan_preflight_qc_events(
        events=event_array,
        event_map=event_map,
        sfreq=10.0,
        n_times=n_times,
        first_samp=first_samp,
        frequency_protocol=resolved_protocol,
        recording_id=recording_id,
        marker_review_decisions=audited_decisions,
        marker_review_scope=review_scope,
    ).to_payload()


def test_expected_matrix_checks_codes_and_samples_before_integer_conversion(tmp_path):
    event_map = {"Faces": 1}
    args = dict(
        processing_plan=_processing_plan(tmp_path, event_map=event_map),
        frequency_protocol=_protocol(),
        approved_event_plans={"P01": _approved_event_plan(
            event_map=event_map, events=[[0, 0, 1], [10, 0, 55], [20, 0, 55], [30, 0, 55]],
        )},
    )
    expected = build_expected_recording_condition_plan(event_map={"Faces": "01"}, **args)
    assert expected.event_map == (("Faces", 1),)
    for code in (True, 1.5):
        with pytest.raises(ExpectedRecordingConditionPlanError):
            build_expected_recording_condition_plan(event_map={"Faces": code}, **args)
    for section, field in (
        ("map", "condition_code"), ("cell", "condition_code"), ("occurrence", "condition_code"),
        ("occurrence", "repetition_index"), ("occurrence", "source_start_sample"), ("occurrence", "source_stop_sample"),
    ):
        payload = expected.to_payload()
        cell = payload["recordings"][0]["cells"][0]
        row = {"map": payload["event_map"][0], "cell": cell, "occurrence": cell["occurrences"][0]}[section]
        row[field] += 0.5
        with pytest.raises(ExpectedRecordingConditionPlanError):
            ExpectedRecordingConditionPlan.from_payload(payload)


def test_expected_matrix_preserves_nonzero_source_sample_origin(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [100, 0, 1],
            [110, 0, 55],
            [120, 0, 55],
            [130, 0, 55],
        ],
        first_samp=100,
    )

    expected = build_expected_recording_condition_plan(
        processing_plan=processing_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={"P01": event_plan},
    )

    recording = expected.recordings[0]
    assert recording.marker_plan_identity is not None
    assert recording.marker_plan_identity["first_samp"] == 100
    occurrence = recording.cells[0].occurrences[0]
    assert (occurrence.source_start_sample, occurrence.source_stop_sample) == (
        110,
        130,
    )


@pytest.mark.parametrize("labels", [
    ("1 - Faces", "2 - Faces"),
    ("1 - Faces", "2 - faces"),
])
def test_expected_matrix_rejects_colliding_condition_output_names(tmp_path, labels):
    event_map = {label: index + 1 for index, label in enumerate(labels)}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1], [10, 0, 55], [20, 0, 55], [30, 0, 55],
            [50, 0, 2], [60, 0, 55], [70, 0, 55], [80, 0, 55],
        ],
    )

    with pytest.raises(ExpectedRecordingConditionPlanError, match="same output name"):
        build_expected_recording_condition_plan(
            processing_plan=processing_plan,
            event_map=event_map,
            frequency_protocol=_protocol(),
            approved_event_plans={"P01": event_plan},
        )


def test_expected_matrix_binds_every_condition_and_exact_approved_span(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1, "Condition B": 2}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1],
            [10, 0, 55],
            [20, 0, 55],
            [30, 0, 55],
            [50, 0, 2],
            [60, 0, 55],
            [70, 0, 55],
            [80, 0, 55],
        ],
    )

    expected = build_expected_recording_condition_plan(
        processing_plan=processing_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={"P01": event_plan},
        run_id="run-001",
        created_at="2026-09-04T12:00:00Z",
    )

    assert expected.run_id == "run-001"
    assert expected.protocol_fingerprint == _protocol().fingerprint
    assert expected.event_map == (("Condition A", 1), ("Condition B", 2))
    recording = expected.recordings[0]
    assert recording.processing_id == "P01"
    assert recording.planning_state == EXPECTED_PLANNING_STATE_PLANNED
    assert recording.planned_recording_action == EXPECTED_RECORDING_ACTION_PROCESS
    assert recording.marker_plan_identity is not None
    assert [cell.condition_label for cell in recording.cells] == [
        "Condition A",
        "Condition B",
    ]
    assert all(
        cell.planned_workbook_requirement == EXPECTED_WORKBOOK_REQUIRED
        for cell in recording.cells
    )
    assert all(
        cell.planned_cell_action == EXPECTED_CELL_ACTION_PROCESS
        for cell in recording.cells
    )
    assert [
        (
            cell.occurrences[0].source_start_sample,
            cell.occurrences[0].source_stop_sample,
            cell.occurrences[0].source_sample_count,
        )
        for cell in recording.cells
    ] == [(10, 30, 20), (60, 80, 20)]
    assert all(cell.to_payload()["final_outcome"] is None for cell in recording.cells)
    assert all(
        cell.occurrences[0].to_payload()["final_outcome"] is None
        for cell in recording.cells
    )


def test_expected_matrix_preserves_each_conditions_configured_oddball_code(
    tmp_path: Path,
) -> None:
    event_map = {f"Condition {code}": code for code in range(1, 6)}
    protocol = _protocol().with_condition_oddball_marker_codes(
        {code: 50 + code for code in range(1, 6)}
    )
    events = []
    for code in range(1, 6):
        start = (code - 1) * 50
        events.extend([[start, 0, code], *[
            [start + offset, 0, 50 + code] for offset in (10, 20, 30)
        ]])
    event_plan = _approved_event_plan(
        event_map=event_map, events=events, protocol=protocol, n_times=250,
    )

    expected = build_expected_recording_condition_plan(
        processing_plan=_processing_plan(tmp_path, event_map=event_map),
        event_map=event_map,
        frequency_protocol=protocol,
        approved_event_plans={"P01": event_plan},
    )

    assert [
        item["oddball_marker_code"]
        for item in event_plan["marker_integrity_plan"]["occurrences"]
    ] == [51, 52, 53, 54, 55]
    assert all(
        cell.planned_cell_action == EXPECTED_CELL_ACTION_PROCESS
        for cell in expected.recordings[0].cells
    )
    assert [
        cell.occurrences[0].source_start_sample
        for cell in expected.recordings[0].cells
    ] == [10, 60, 110, 160, 210]
    assert expected.protocol_fingerprint == protocol.fingerprint
    assert ExpectedRecordingConditionPlan.from_payload(expected.to_payload()) == expected


def test_expected_matrix_rejects_approved_plan_from_changed_condition_marker_mapping(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1}
    protocol = _protocol().with_condition_oddball_marker_codes({1: 51})
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[[0, 0, 1], [10, 0, 51], [20, 0, 51], [30, 0, 51]],
        protocol=protocol,
    )

    with pytest.raises(ExpectedRecordingConditionPlanError, match="different project protocol"):
        build_expected_recording_condition_plan(
            processing_plan=_processing_plan(tmp_path, event_map=event_map),
            event_map=event_map,
            frequency_protocol=protocol.with_condition_oddball_marker_codes({1: 52}),
            approved_event_plans={"P01": event_plan},
        )


def test_expected_matrix_uses_recording_marker_maps_with_one_global_protocol(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1, "Condition B": 2}
    protocol = _protocol().with_recording_oddball_marker_codes({
        "P01": {1: 51, 2: 52}, "P02": {1: 55, 2: 55},
    })
    infos = []
    approved = {}
    for participant_id, codes in (("P01", (51, 52)), ("P02", (55, 55))):
        path = tmp_path / f"{participant_id}.bdf"
        path.write_bytes(b"raw")
        infos.append(RawFileInfo(path.resolve(), participant_id))
        approved[participant_id] = _approved_event_plan(
            event_map=event_map, protocol=protocol, recording_id=participant_id,
            events=[
                [0, 0, 1], [10, 0, codes[0]], [20, 0, codes[0]], [30, 0, codes[0]],
                [50, 0, 2], [60, 0, codes[1]], [70, 0, codes[1]], [80, 0, codes[1]],
            ],
        )

    expected = build_expected_recording_condition_plan(
        processing_plan=_processing_plan(tmp_path, event_map=event_map, infos=tuple(infos)),
        event_map=event_map, frequency_protocol=protocol,
        approved_event_plans=approved,
    )

    assert expected.protocol_fingerprint == protocol.fingerprint
    assert expected.protocol_payload == protocol.to_manifest()
    assert all(
        cell.planned_cell_action == EXPECTED_CELL_ACTION_PROCESS
        for recording in expected.recordings for cell in recording.cells
    )
    assert [
        [cell.occurrences[0].source_start_sample for cell in recording.cells]
        for recording in expected.recordings
    ] == [[10, 60], [10, 60]]
    assert all(
        plan["marker_integrity_plan"]["protocol_fingerprint"] == protocol.fingerprint
        for plan in approved.values()
    )
    assert ExpectedRecordingConditionPlan.from_payload(expected.to_payload()) == expected

    with pytest.raises(ExpectedRecordingConditionPlanError, match="recording identity"):
        build_expected_recording_condition_plan(
            processing_plan=_processing_plan(tmp_path, event_map=event_map, infos=tuple(infos)),
            event_map=event_map, frequency_protocol=protocol,
            approved_event_plans={"P01": approved["P02"], "P02": approved["P02"]},
        )


def test_expected_matrix_preserves_missing_condition_as_unresolved_cell(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1, "Condition B": 2}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1],
            [10, 0, 55],
            [20, 0, 55],
            [30, 0, 55],
        ],
    )

    expected = build_expected_recording_condition_plan(
        processing_plan=processing_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={"P01": event_plan},
    )

    missing = expected.recordings[0].cells[1]
    assert missing.condition_label == "Condition B"
    assert missing.planning_state == EXPECTED_PLANNING_STATE_PLANNED
    assert missing.planned_workbook_requirement == EXPECTED_WORKBOOK_UNRESOLVED
    assert missing.occurrences == ()
    assert missing.planning_issues == (
        "no_marker_occurrence_for_expected_condition",
    )


def test_marker_review_exclusion_plans_no_workbook_but_not_a_final_outcome(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1],
            [10, 0, 55],
            [12, 0, 55],
            [20, 0, 55],
            [30, 0, 55],
        ],
        decisions={"1:0": {"decision": "exclude_occurrence"}},
        reviewed_path=processing_plan.states[0].info.path,
    )

    expected = build_expected_recording_condition_plan(
        processing_plan=processing_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={"P01": event_plan},
    )

    cell = expected.recordings[0].cells[0]
    occurrence = cell.occurrences[0]
    assert cell.planned_workbook_requirement == EXPECTED_WORKBOOK_NOT_REQUIRED
    assert cell.planned_excluded_occurrence_count == 1
    assert occurrence.planned_disposition == "exclude_occurrence"
    assert occurrence.source_start_sample is None
    assert occurrence.source_stop_sample is None
    assert occurrence.to_payload()["final_outcome"] is None


@pytest.mark.parametrize("mismatch", ["file", "participant", "visit"])
def test_matching_trigger_times_cannot_transfer_a_manual_exclusion(tmp_path, mismatch):
    raw = tmp_path / "P01.bdf"
    raw.write_bytes(b"synthetic")
    info = RawFileInfo(raw, "P02" if mismatch == "participant" else "P01")
    if mismatch == "visit":
        info = replace(info, recording_id="P01_V2", session_id="V2", session_label="Follow-up",
                       visit_index=2, source_id="P01")
    event_map = {"Condition A": 1}
    processing_plan = _processing_plan(tmp_path, event_map=event_map, infos=(info,))
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[[0, 0, 1], [10, 0, 55], [12, 0, 55], [20, 0, 55], [30, 0, 55]],
        decisions={"1:0": {"decision": "exclude_occurrence"}},
        reviewed_path=tmp_path / "other.bdf" if mismatch == "file" else raw,
    )
    with pytest.raises(ExpectedRecordingConditionPlanError, match="different recording|source file"):
        build_expected_recording_condition_plan(
            processing_plan=processing_plan, event_map=event_map, frequency_protocol=_protocol(),
            approved_event_plans={info.processing_id: event_plan},
        )


def test_current_run_rejects_unresolved_or_missing_marker_plan(tmp_path: Path) -> None:
    event_map = {"Condition A": 1}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    unresolved = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1],
            [10, 0, 55],
            [12, 0, 55],
            [20, 0, 55],
            [30, 0, 55],
        ],
    )

    with pytest.raises(
        ExpectedRecordingConditionPlanError,
        match="reviewed before building",
    ):
        build_expected_recording_condition_plan(
            processing_plan=processing_plan,
            event_map=event_map,
            frequency_protocol=_protocol(),
            approved_event_plans={"P01": unresolved},
        )

    with pytest.raises(
        ExpectedRecordingConditionPlanError,
        match="no reviewed marker plan",
    ):
        build_expected_recording_condition_plan(
            processing_plan=processing_plan,
            event_map=event_map,
            frequency_protocol=_protocol(),
            approved_event_plans={},
        )


def test_current_recording_exclusion_is_planned_without_marker_or_workbook(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1, "Condition B": 2}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)

    expected = build_expected_recording_condition_plan(
        processing_plan=processing_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={},
        planning_settings={"manual_excluded_participants": ["P01"]},
        created_at="2026-09-04T12:00:00Z",
    )

    recording = expected.recordings[0]
    assert recording.planning_state == EXPECTED_PLANNING_STATE_PLANNED
    assert recording.planned_recording_action == EXPECTED_RECORDING_ACTION_EXCLUDE
    assert recording.marker_plan_identity is None
    assert recording.no_output_decision is not None
    assert recording.no_output_decision["reviewer_identity"] is None
    assert (
        recording.no_output_decision["reviewer_identity_status"]
        == "not_collected"
    )
    assert all(
        cell.planned_cell_action == EXPECTED_CELL_ACTION_EXCLUDE_RECORDING
        and cell.planned_workbook_requirement == EXPECTED_WORKBOOK_NOT_REQUIRED
        and cell.no_output_decision == recording.no_output_decision
        for cell in recording.cells
    )


@pytest.mark.parametrize("has_condition_input", [True, False])
def test_current_condition_exclusion_preserves_occurrences_but_plans_no_output(
    tmp_path: Path,
    has_condition_input: bool,
) -> None:
    event_map = {"Condition A": 1, "Condition B": 2}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1],
            [10, 0, 55],
            [20, 0, 55],
            [30, 0, 55],
        ] + ([[50, 0, 2], [60, 0, 55], [70, 0, 55], [80, 0, 55]]
             if has_condition_input else []),
    )

    expected = build_expected_recording_condition_plan(
        processing_plan=processing_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={"P01": event_plan},
        planning_settings={
            "manual_excluded_participant_conditions": {
                "P01": ["Condition B"]
            }
        },
        created_at="2026-09-04T12:00:00Z",
    )

    retained, excluded = expected.recordings[0].cells
    assert retained.planned_cell_action == EXPECTED_CELL_ACTION_PROCESS
    assert retained.planned_workbook_requirement == EXPECTED_WORKBOOK_REQUIRED
    assert excluded.planned_cell_action == EXPECTED_CELL_ACTION_EXCLUDE_CONDITION
    assert excluded.planned_workbook_requirement == EXPECTED_WORKBOOK_NOT_REQUIRED
    assert excluded.planned_occurrence_count == int(has_condition_input)
    assert excluded.planned_contributing_occurrence_count == 0
    assert excluded.planned_excluded_occurrence_count == int(has_condition_input)
    assert excluded.no_output_decision is not None
    assert excluded.no_output_decision["decision"] == "exclude_condition"
    from Main_App.processing.recording_condition_outcomes import reconcile_recording_condition_outputs

    outcomes = reconcile_recording_condition_outputs(expected, [])
    assert outcomes.cells[1].status == "excluded"
    assert outcomes.cells[1].contributor_count == 0
    assert outcomes.cells[0].status == "blocked"  # Other cells still require valid outputs.

def test_expected_matrix_rejects_stale_protocol_and_span_evidence(tmp_path: Path) -> None:
    event_map = {"Condition A": 1}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1],
            [10, 0, 55],
            [20, 0, 55],
            [30, 0, 55],
        ],
    )

    with pytest.raises(
        ExpectedRecordingConditionPlanError,
        match="different project protocol",
    ):
        build_expected_recording_condition_plan(
            processing_plan=processing_plan,
            event_map=event_map,
            frequency_protocol=_protocol(cycles=3),
            approved_event_plans={"P01": event_plan},
        )

    stale_span_plan = json.loads(json.dumps(event_plan))
    stale_span_plan["spans"][0]["time_stop_sample"] = 29
    with pytest.raises(
        ExpectedRecordingConditionPlanError,
        match="analyzed-interval plan is missing or stale",
    ):
        build_expected_recording_condition_plan(
            processing_plan=processing_plan,
            event_map=event_map,
            frequency_protocol=_protocol(),
            approved_event_plans={"P01": stale_span_plan},
        )

    stale_embedded_plan = json.loads(json.dumps(event_plan))
    stale_embedded_plan["source_analysis_span_plan"]["spans"][0][
        "source_coordinates"
    ]["stop_sample"] = 29
    with pytest.raises(
        ExpectedRecordingConditionPlanError,
        match="analyzed-interval plan is missing or stale",
    ):
        build_expected_recording_condition_plan(
            processing_plan=processing_plan,
            event_map=event_map,
            frequency_protocol=_protocol(),
            approved_event_plans={"P01": stale_embedded_plan},
        )


def test_repeated_sessions_keep_recording_identity_and_do_not_collapse_visits(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1}
    raw_one = tmp_path / "P01_visit_1.bdf"
    raw_two = tmp_path / "P01_visit_2.bdf"
    raw_one.write_bytes(b"visit-one")
    raw_two.write_bytes(b"visit-two")
    infos = (
        RawFileInfo(
            raw_one.resolve(),
            "P01",
            "control",
            "rec_p01_v1",
            "visit_1",
            "Visit 1",
            1,
            "control_v1",
        ),
        RawFileInfo(
            raw_two.resolve(),
            "P01",
            "control",
            "rec_p01_v2",
            "visit_2",
            "Visit 2",
            2,
            "control_v2",
        ),
    )
    processing_plan = _processing_plan(
        tmp_path,
        event_map=event_map,
        infos=infos,
    )
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1],
            [10, 0, 55],
            [20, 0, 55],
            [30, 0, 55],
        ],
    )

    expected = build_expected_recording_condition_plan(
        processing_plan=processing_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={
            "rec_p01_v1": event_plan,
            str(raw_two.resolve()): event_plan,
        },
    )

    assert [recording.processing_id for recording in expected.recordings] == [
        "rec_p01_v1",
        "rec_p01_v2",
    ]
    assert [recording.participant_id for recording in expected.recordings] == [
        "P01",
        "P01",
    ]
    assert [recording.session_id for recording in expected.recordings] == [
        "visit_1",
        "visit_2",
    ]


def test_skipped_legacy_entry_stays_unknown_and_partial_is_never_upgraded(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1}
    current = _processing_plan(tmp_path, event_map=event_map)
    skipped_state = replace(current.states[0], status="completed")
    skipped_plan = replace(current, states=(skipped_state,))

    expected = build_expected_recording_condition_plan(
        processing_plan=skipped_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={},
    )

    cell = expected.recordings[0].cells[0]
    assert expected.recordings[0].planning_state == EXPECTED_PLANNING_STATE_LEGACY_UNKNOWN
    assert (
        expected.recordings[0].planned_recording_action
        == EXPECTED_RECORDING_ACTION_LEGACY_UNKNOWN
    )
    assert cell.planning_state == EXPECTED_PLANNING_STATE_LEGACY_UNKNOWN
    assert cell.planned_cell_action == EXPECTED_CELL_ACTION_LEGACY_UNKNOWN
    assert cell.planned_workbook_requirement == EXPECTED_WORKBOOK_UNRESOLVED
    assert "partially_retained" not in json.dumps(expected.to_payload())

    project_root = tmp_path / "legacy-project"
    save_ledger(
        project_root,
        {
            "schema_version": 1,
            "entries": {
                "P01": {
                    "status": "completed",
                    "condition_completeness": "partial",
                    "completion_warning": "missing_expected_outputs",
                }
            },
        },
    )
    assert load_expected_recording_condition_plan(project_root) is None


def test_expected_matrix_round_trips_atomically_and_detects_tampering(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1],
            [10, 0, 55],
            [20, 0, 55],
            [30, 0, 55],
        ],
    )
    expected = build_expected_recording_condition_plan(
        processing_plan=processing_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={"P01": event_plan},
        run_id="round-trip",
        created_at="2026-09-04T12:00:00Z",
    )
    project_root = tmp_path / "project"

    save_expected_recording_condition_plan(project_root, expected)

    reloaded = load_expected_recording_condition_plan(project_root)
    assert reloaded == expected
    payload = json.loads(
        (
            project_root / ".fpvs_processing" / "processing_ledger.json"
        ).read_text(encoding="utf-8")
    )
    assert payload[EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY][
        "fingerprint"
    ] == expected.fingerprint

    stored = payload[EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY]
    stored["recordings"][0]["cells"][0]["expected_workbook"] = str(
        (tmp_path / "wrong.xlsx").resolve()
    )
    (
        project_root / ".fpvs_processing" / "processing_ledger.json"
    ).write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(
        ExpectedRecordingConditionPlanError,
        match="fingerprint mismatch",
    ):
        load_expected_recording_condition_plan(project_root)


def test_current_payload_cannot_be_loaded_with_invented_final_outcome(
    tmp_path: Path,
) -> None:
    event_map = {"Condition A": 1}
    processing_plan = _processing_plan(tmp_path, event_map=event_map)
    event_plan = _approved_event_plan(
        event_map=event_map,
        events=[
            [0, 0, 1],
            [10, 0, 55],
            [20, 0, 55],
            [30, 0, 55],
        ],
    )
    expected = build_expected_recording_condition_plan(
        processing_plan=processing_plan,
        event_map=event_map,
        frequency_protocol=_protocol(),
        approved_event_plans={"P01": event_plan},
    )
    payload = expected.to_payload()
    payload["recordings"][0]["cells"][0]["final_outcome"] = "ready"

    with pytest.raises(
        ExpectedRecordingConditionPlanError,
        match="cannot claim a final processing outcome",
    ):
        ExpectedRecordingConditionPlan.from_payload(payload)


def _registration_fixture(tmp_path: Path, *, repeated: bool = False, exclude: bool = True):
    """Actual expected-plan/outcome schemas, with no EEG or GUI execution."""
    from Main_App.processing.raw_registration_state import registration_tool_updates
    from Main_App.processing.recording_condition_outcomes import reconcile_recording_condition_outputs

    event_map = {"Condition A": 1}
    infos = []
    participants = {}
    recordings = {}
    sessions = {}
    sources = {}
    for visit in (1, 2):
        participant = "P01" if repeated else f"P{visit:02d}"
        raw_root = tmp_path / f"visit_{visit}" if repeated else tmp_path
        raw_root.mkdir(exist_ok=True)
        raw_file = raw_root / f"P{visit:02d}.bdf"
        raw_file.write_bytes(f"raw-{visit}".encode())
        participants[participant] = {"group_id": "control"}
        if repeated:
            session_id = f"visit_{visit}"
            source_id = f"control_v{visit}"
            recording_id = f"rec_p01_v{visit}"
            sessions[session_id] = {"label": f"Visit {visit}", "visit_index": visit}
            sources[source_id] = {"group_id": "control", "session_id": session_id, "raw_input_folder": str(raw_root)}
            recordings[recording_id] = {
                "participant_id": participant, "session_id": session_id,
                "source_id": source_id, "raw_file": str(raw_file), "visit_index": visit,
            }
            infos.append(RawFileInfo(raw_file, participant, "control", recording_id, session_id, f"Visit {visit}", visit, source_id))
        else:
            participants[participant]["raw_file"] = str(raw_file)
            infos.append(RawFileInfo(raw_file, participant, "control"))
    processing = _processing_plan(tmp_path, event_map=event_map, infos=tuple(infos))
    event_plan = _approved_event_plan(event_map=event_map, events=[[0, 0, 1], [10, 0, 55], [20, 0, 55], [30, 0, 55]])
    ids = tuple(info.recording_id or info.subject_id for info in infos)
    expected = build_expected_recording_condition_plan(
        processing_plan=processing, event_map=event_map, frequency_protocol=_protocol(),
        approved_event_plans={} if exclude else {identity: event_plan for identity in ids},
        planning_settings=(
            {"manual_excluded_recordings" if repeated else "manual_excluded_participants": list(ids)} if exclude else {}
        ),
    )
    manifest = {
        "groups": {"control": {"label": "Control", "folder_name": "Control", "raw_input_folder": str(tmp_path)}},
        "participants": participants, "event_map": event_map,
        "sessions": sessions, "recording_sources": sources, "recordings": recordings,
        "frequency_protocol": _protocol().to_manifest(),
        "tools": {
            "frequency_domain_qc": {"review_complete": True, "review_decisions": [{"decision": "retain"}], "last_review": {"saved": "history"}},
            "processing": {"full_fft_provenance": {"status": "current", "source_fingerprint": "old"}},
            "stats": {"group_significant_harmonics_cache": {"entries": {"old": {"preserve": True}}}},
        },
    }
    manifest_path = tmp_path / "project.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    manifest["tools"].update(registration_tool_updates(tmp_path, [ids[-1]]))
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    receipts = [] if exclude else _registration_receipts(expected)
    outcomes = reconcile_recording_condition_outputs(expected, receipts, validate_artifacts=False)
    ledger = {"entries": {ids[0]: {"status": "completed", "untouched": True}},
              EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY: expected.to_payload(),
              "recording_condition_outcomes": outcomes.to_payload()}
    save_ledger(tmp_path, ledger)
    return manifest, expected, outcomes, ledger


def _registration_receipts(plan):
    """Valid accounting evidence; normal release must still reject absent files."""
    from Main_App.Shared.post_process import _fingerprinted_export_receipt
    from Main_App.processing.output_integrity import OutputIntegrityReceipt

    receipts = []
    for recording in plan.recordings:
        for cell in recording.cells:
            spans = [occurrence.approved_span_fingerprint for occurrence in cell.occurrences if occurrence.plans_workbook_contribution]
            receipts.append(_fingerprinted_export_receipt({
                "version": "recording_condition_export_receipt_v1", "status": "written",
                "run_id": plan.run_id, "processing_fingerprint": plan.processing_fingerprint,
                "processing_fingerprint_version": plan.processing_fingerprint_version,
                "recording_id": recording.processing_id, "condition_label": cell.condition_label,
                "protocol_fingerprint": plan.protocol_fingerprint, "geometry": dict(plan.geometry_identity),
                "path": cell.expected_workbook, "spectral_eligibility_fingerprint": "eligibility",
                "retained_occurrence_count": len(spans),
                "retained_occurrences": [{"approved_span_fingerprint": span} for span in spans],
                "workbook_write": {"version": "workbook_write_receipt_v1", "status": "written", "schema_validation": {"status": "passed"}},
                "finite_integrity": [OutputIntegrityReceipt(
                    stage=stage, recording_id=recording.processing_id,
                    condition_label=cell.condition_label, value_category=category,
                    inspected_value_count=1,
                ).to_payload() for stage, category in (("retained_signal", "retained_eeg"), ("computable_bca", "bca"))],
            }))
    return receipts


def _incremental_fixture(tmp_path, layout, *, source_spans=False):
    """Publish one real native cell, then register a second recording."""
    from Main_App.projects.project import Project

    project = Project.load(tmp_path)
    event_map = {"Condition A": 1}
    project.event_map = event_map
    project.save()
    infos = []
    for visit in (1, 2):
        raw = tmp_path / f"P{visit:02d}.bdf"
        raw.write_bytes(f"recording {visit}".encode())
        if layout == "repeated":
            info = RawFileInfo(raw, "P01", "controls", f"rec_{visit}", f"v{visit}", f"Visit {visit}", visit, "recorder")
        else:
            info = RawFileInfo(raw, f"P{visit:02d}", "controls" if layout == "grouped" else None)
        infos.append(info)
    matrix = _processing_plan(tmp_path, event_map=event_map, infos=tuple(infos), statuses=("completed", "new"))
    states = []
    for state in matrix.states:
        directory = tmp_path / "1 - Excel Data Files" / "Condition A"
        if state.info.group:
            directory = directory / "Controls"
        directory.mkdir(parents=True, exist_ok=True)
        anchor = directory / f"{state.info.output_stem}_Condition A_Results.fpvs"
        states.append(replace(state, expected_outputs=(anchor,)))
    matrix = replace(matrix, states=tuple(states), pipeline_settings_identity="b" * 64)
    first = replace(matrix, states=(replace(states[0], status="new"),))
    markers = _approved_event_plan(event_map=event_map, events=[[0, 0, 1], [10, 0, 55], [20, 0, 55], [30, 0, 55]])
    old = build_expected_recording_condition_plan(
        processing_plan=first, event_map=event_map, frequency_protocol=_protocol(),
        approved_event_plans={states[0].processing_id: markers}, run_id="initial-publication",
    )
    save_expected_recording_condition_plan(tmp_path, old)
    _publish_incremental_record(project, first, old, states[0], source_spans=source_spans)
    from Main_App.processing.processing_ledger import load_ledger
    from Main_App.processing.recording_condition_outcomes import load_recording_condition_outcomes

    initial = load_recording_condition_outcomes(load_ledger(tmp_path))
    assert initial.is_pre_review_ready
    return project, matrix, old, markers


def _publish_incremental_record(project, matrix, expected, state, *, source_spans=False):
    import pandas as pd
    from Main_App.exports.post_process import _fingerprinted_export_receipt
    from Main_App.exports.post_process_excel import write_results_workbook
    from Main_App.processing.processing_ledger import record_processing_results

    anchor = state.expected_outputs[0]
    content = write_results_workbook(str(anchor), {
        "FullFFT Amplitude (uV)": pd.DataFrame({"Electrode": ["Oz"], "0.0000_Hz": [2.0]}),
        "BCA (uV)": pd.DataFrame({"Electrode": ["Oz"], "0.3000_Hz": [0.5]}),
    })
    candidates = _registration_receipts(expected)
    row = next(dict(value) for value in candidates if value["recording_id"] == state.processing_id)
    row.pop("fingerprint")
    row["workbook_write"] = content
    if source_spans:
        row.update(participant_id=state.participant_id, source_analysis_span_plan_fingerprint="1" * 64,
                   target_analysis_span_plan_fingerprint="2" * 64)
    receipt = _fingerprinted_export_receipt(row)
    record_processing_results(
        project, matrix, [{"file": str(state.info.path), "status": "ok", "geometry": matrix.geometry_identity,
                           "export_receipts": [receipt]}],
        run_mode="Batch", user_choice="incremental", cancelled=False,
    )


def test_retained_source_requires_unchanged_original_and_matching_released_cell(tmp_path):
    import copy
    import hashlib
    from Main_App.processing.processing_ledger import (
        SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT, load_ledger, refresh_skipped_ledger_fingerprints,
    )
    from Main_App.processing.retained_source_derivatives import STAMP, RetainedSourceReader
    from Tools.LORETA_Visualizer.source_producers.project_time_domain_inputs import ExpectedProjectTimeDomainInput

    project, matrix, old, markers = _incremental_fixture(tmp_path, "flat", source_spans=True)
    previous, added = matrix.states
    matrix = replace(matrix, fingerprint="new-cohort", states=(
        replace(previous, pre_qc_fingerprint=old.processing_fingerprint), added,
    ))
    manifest = tmp_path / SOURCE_READY_TIME_DOMAIN_RELATIVE_ROOT / "manifests" / "P01.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(b'{"participant_id":"P01"}')
    relative = manifest.relative_to(tmp_path).as_posix()
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    prior = load_ledger(tmp_path)
    prior["entries"][previous.processing_id].update(
        source_derivative_status="complete", source_derivative_manifest=relative, source_derivative_outputs=[relative]
    )
    save_ledger(tmp_path, prior)
    current = build_expected_recording_condition_plan(
        processing_plan=matrix, frequency_protocol=_protocol(), event_map=project.event_map,
        approved_event_plans={added.processing_id: markers}, prior_ledger=prior, run_id="add-participant",
    )
    save_expected_recording_condition_plan(tmp_path, current)
    assert refresh_skipped_ledger_fingerprints(project, matrix) == 1
    assert not RetainedSourceReader(tmp_path, matrix.fingerprint).bindings
    _publish_incremental_record(project, matrix, current, added)
    released = load_ledger(tmp_path)
    entry = released["entries"][previous.processing_id]
    assert STAMP not in released["entries"][added.processing_id]
    assert entry[STAMP]["manifest_sha256"] == digest
    recording = current.recordings[0]
    cell = ExpectedProjectTimeDomainInput(participant_id=previous.participant_id, condition_id="1",
                                         condition_label="Condition A", group_id=None, group_folder=None)
    origin = entry["export_receipts"][0]
    sidecar = {
        "source_signature": recording.raw_file_identity, "geometry": entry["geometry"],
        "processing": {"provenance": {
            "geometry": origin["geometry"], "processing_fingerprint": old.processing_fingerprint,
            "processing_fingerprint_version": old.processing_fingerprint_version,
            "source_analysis_span_plan": {"fingerprint": "1" * 64},
            "realized_analysis_span_plan": {"fingerprint": "2" * 64},
        }},
    }
    def accepts(expected=cell, signature=digest, payload=sidecar):
        return RetainedSourceReader(tmp_path, matrix.fingerprint).accepts(
            expected, manifest, signature, payload, old.processing_fingerprint, old.processing_fingerprint_version)

    assert accepts()
    assert not accepts(replace(cell, participant_id=added.participant_id))
    assert not accepts(replace(cell, group_id="another-group"))
    assert not accepts(replace(cell, condition_id="2"))
    assert not accepts(signature="a" * 64)
    assert not accepts(payload={**sidecar, "source_signature": {**recording.raw_file_identity, "raw_mtime_ns": 0}})
    assert not accepts(payload={**sidecar, "geometry": {}})
    for key in ("source_analysis_span_plan", "realized_analysis_span_plan"):
        altered = copy.deepcopy(sidecar)
        altered["processing"]["provenance"][key]["fingerprint"] = "f" * 64
        assert not accepts(payload=altered)
    for key in ("original_exports_sha256", "recording_id", "plan_fingerprint", "processing_fingerprint"):
        altered = copy.deepcopy(released)
        altered["entries"][previous.processing_id][STAMP][key] = "different"
        save_ledger(tmp_path, altered)
        assert not accepts()
    unstamped = copy.deepcopy(released)
    del unstamped["entries"][previous.processing_id][STAMP]
    save_ledger(tmp_path, unstamped)
    assert not accepts()
    changed_outcome = copy.deepcopy(released)
    changed_outcome["recording_condition_outcomes"]["fingerprint"] = "0" * 64
    save_ledger(tmp_path, changed_outcome)
    assert not accepts()


@pytest.mark.parametrize("layout", ["flat", "grouped", "repeated"])
def test_incremental_addition_retains_verified_science_and_original_publication(tmp_path, layout):
    from Main_App.processing.processing_ledger import load_ledger
    from Main_App.processing.recording_condition_outcomes import load_recording_condition_outcomes

    project, matrix, old, markers = _incremental_fixture(tmp_path, layout)
    previous, added = matrix.states
    anchor = previous.expected_outputs[0]
    published = {file: (file.read_bytes(), file.stat().st_mtime_ns) for file in anchor.parent.glob(anchor.stem + ".*")}
    prior_ledger = load_ledger(tmp_path)
    prior_receipt = prior_ledger["entries"][previous.processing_id]["export_receipts"][0]
    current = build_expected_recording_condition_plan(
        processing_plan=matrix, frequency_protocol=_protocol(), event_map=project.event_map,
        approved_event_plans={added.processing_id: markers}, prior_ledger=prior_ledger, run_id="incremental-addition",
    )
    save_expected_recording_condition_plan(tmp_path, current)
    _publish_incremental_record(project, matrix, current, added)
    ledger = load_ledger(tmp_path)
    outcome = load_recording_condition_outcomes(ledger)
    assert outcome.expected_plan_run_id == current.run_id
    assert outcome.is_pre_review_ready, [(cell.processing_id, cell.reason_codes) for cell in outcome.cells]
    assert [(cell.processing_id, cell.contributor_count) for cell in outcome.cells] == [
        (previous.processing_id, 1), (added.processing_id, 1)]
    assert outcome.cells[0].export_receipt == prior_receipt
    assert outcome.cells[1].export_receipt["run_id"] == current.run_id
    assert ledger["entries"][previous.processing_id]["export_receipts"][0] == prior_receipt
    assert prior_receipt["run_id"] == old.run_id
    assert {file: (file.read_bytes(), file.stat().st_mtime_ns) for file in published} == published


@pytest.mark.parametrize("damage", [
    "anchor_same_size_and_mtime", "missing_spectral_companion", "missing_condition_companion",
    "source_changed", "output_route_changed", "missing_prior_evidence", "invalid_prior_fingerprint",
    "failed_previous_recording", "unreadable_anchor",
])
def test_incremental_does_not_upgrade_unproven_skipped_cell(tmp_path, monkeypatch, damage):
    import os
    from Main_App.io.result_manifest import read_result_manifest
    from Main_App.processing.processing_ledger import load_ledger
    from Main_App.processing.recording_condition_outcomes import RecordingConditionOutcomeError, load_recording_condition_outcomes

    project, matrix, _old, markers = _incremental_fixture(tmp_path, "grouped")
    previous, added = matrix.states
    prior = load_ledger(tmp_path)
    anchor = previous.expected_outputs[0]
    if damage == "anchor_same_size_and_mtime":
        original_stat = anchor.stat()
        original = anchor.read_bytes()
        # Reordering native JSON keys preserves all declarations, path, size
        # and mtime; the original byte-level publication digest still matters.
        declaration = json.loads(original)
        modified = json.dumps(dict(reversed(declaration.items())), ensure_ascii=False, separators=(",", ":")).encode()
        assert modified != original and len(modified) == len(original)
        anchor.write_bytes(modified)
        os.utime(anchor, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        assert read_result_manifest(anchor) == declaration
    elif damage in {"missing_spectral_companion", "missing_condition_companion"}:
        companion = read_result_manifest(anchor)[damage.removeprefix("missing_")]
        (anchor.parent / companion["path"]).unlink()
    elif damage == "source_changed":
        previous.info.path.write_bytes(b"replacement EEG acquisition")
    elif damage == "output_route_changed":
        replacement = anchor.parent / "other-group" / anchor.name
        matrix = replace(matrix, states=(replace(previous, expected_outputs=(replacement,)), added))
    elif damage == "missing_prior_evidence":
        prior.pop(EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY)
        prior.pop("recording_condition_outcomes")
    elif damage == "invalid_prior_fingerprint":
        prior["recording_condition_outcomes"]["fingerprint"] = "0" * 64
    elif damage == "failed_previous_recording":
        prior["entries"][previous.processing_id]["status"] = "failed"
    else:
        original_open = Path.open
        def checked_open(path, mode="r", *args, **kwargs):
            if path == anchor and "r" in mode:
                raise PermissionError(str(path))
            return original_open(path, mode, *args, **kwargs)
        monkeypatch.setattr(Path, "open", checked_open)
    save_ledger(tmp_path, prior)
    try:
        current = build_expected_recording_condition_plan(
            processing_plan=matrix, frequency_protocol=_protocol(), event_map=project.event_map,
            approved_event_plans={added.processing_id: markers}, prior_ledger=prior, run_id="incremental-addition",
        )
        save_expected_recording_condition_plan(tmp_path, current)
        _publish_incremental_record(project, matrix, current, added)
        final = load_recording_condition_outcomes(load_ledger(tmp_path))
    except (ExpectedRecordingConditionPlanError, RecordingConditionOutcomeError, PermissionError):
        return
    assert not final.is_pre_review_ready
    blocked = next(cell for cell in final.cells if cell.processing_id == previous.processing_id)
    assert blocked.status not in {"ready", "partially_retained"}


def test_successive_incremental_additions_keep_the_origin_of_each_export(tmp_path):
    from Main_App.processing.processing_ledger import load_ledger
    from Main_App.processing.recording_condition_outcomes import load_recording_condition_outcomes

    project, matrix, first, markers = _incremental_fixture(tmp_path, "repeated")
    old, second = matrix.states
    def append_one(plan, added, run_id):
        previous_ledger = load_ledger(tmp_path)
        expected = build_expected_recording_condition_plan(
            processing_plan=plan, frequency_protocol=_protocol(), event_map=project.event_map,
            approved_event_plans={added.processing_id: markers}, prior_ledger=previous_ledger, run_id=run_id,
        )
        save_expected_recording_condition_plan(tmp_path, expected)
        _publish_incremental_record(project, plan, expected, added)
        outcome = load_recording_condition_outcomes(load_ledger(tmp_path))
        assert outcome.is_pre_review_ready
        return outcome
    middle = append_one(matrix, second, "add-visit-two")
    third_path = tmp_path / "third.bdf"
    third_path.write_bytes(b"third acquisition")
    info = replace(second.info, path=third_path, recording_id="rec_3", session_id="v3", session_label="Visit 3", visit_index=3)
    third = replace(second, info=info, expected_outputs=(second.expected_outputs[0].with_name(f"{info.output_stem}_Condition A_Results.fpvs"),))
    extended = replace(matrix, states=(old, replace(second, status="completed"), third))
    final = append_one(extended, third, "add-visit-three")
    assert [cell.export_receipt["run_id"] for cell in final.cells] == [first.run_id, "add-visit-two", "add-visit-three"]
    assert [cell.export_receipt for cell in final.cells[:2]] == [cell.export_receipt for cell in middle.cells]


def test_studio_subset_reconciles_only_the_retained_visit_without_rewriting_exports(tmp_path):
    from Main_App.io.recording_sources import bdf_change_identity, recording_revision
    from Main_App.processing import condition_interpolation_snapshot as snapshot
    from Main_App.processing.incremental_recording_plan import RetainedStudioBatch
    from Main_App.processing.processing_ledger import load_ledger
    from Main_App.processing.recording_condition_outcomes import load_recording_condition_outcomes
    from Main_App.projects.studio_cohort import StudioVisitOrder
    from Main_App.projects.studio_recording_identity import studio_source_approvals

    project, matrix, first, markers = _incremental_fixture(tmp_path, "repeated")
    old, added = matrix.states
    both = build_expected_recording_condition_plan(
        processing_plan=matrix, frequency_protocol=_protocol(), event_map=project.event_map,
        approved_event_plans={added.processing_id: markers}, prior_ledger=load_ledger(tmp_path),
    )
    save_expected_recording_condition_plan(tmp_path, both)
    _publish_incremental_record(project, matrix, both, added)
    ledger = load_ledger(tmp_path)
    visit = StudioVisitOrder("a" * 64, (1,))
    ledger["entries"][old.processing_id]["studio_visit_sha256"] = visit.evidence_sha256
    save_ledger(tmp_path, ledger)
    stat = old.info.path.stat()
    cohort = {
        "versions": ["v1"], "previous_processing_run": both.run_id, "raw_folder": str(tmp_path),
        "visits": {
            "one": {"decision": "matched", "recording_id": old.processing_id, "raw_file": old.info.path.name,
                    "file_identity": [stat.st_size, stat.st_mtime_ns],
                    "bdf_change_identity": bdf_change_identity(old.info.path, stat),
                    "protocol_version_id": "v1", "evidence_sha256": visit.evidence_sha256},
            "two": {"decision": "awaiting_eeg"},
        },
    }
    path = tmp_path / "project.json"
    manifest = json.loads(path.read_bytes())
    manifest.setdefault("tools", {})["studio_cohort"] = cohort
    project.manifest = manifest
    path.write_text(json.dumps(manifest), encoding="utf-8")
    retained = replace(old, info=replace(old.info, studio_order=visit))
    plan = replace(matrix, states=(retained,), studio_source_approvals=studio_source_approvals(manifest))
    batch = RetainedStudioBatch(plan, {"frequency_protocol": _protocol()}, project.event_map)
    previous = snapshot.build_condition_interpolation_run_snapshot(
        batch.settings, batch.event_map, matrix, tmp_path / "1 - Excel Data Files",
    )
    snapshot.persist_condition_interpolation_run_snapshot(tmp_path, previous)
    original = {s.expected_outputs[0]: s.expected_outputs[0].read_bytes() for s in matrix.states}
    with pytest.raises(ValueError, match="roster"):
        replace(batch, plan=matrix).prepare(project)
    with pytest.raises(ValueError, match="evidence changed"):
        batch.prepare(project)
    assert load_ledger(tmp_path) == ledger
    ledger["entries"][old.processing_id]["source_revision"] = recording_revision(old.info.path)
    save_ledger(tmp_path, ledger)
    batch.prepare(project)
    after = load_ledger(tmp_path)
    reviewed = load_recording_condition_outcomes(after)
    assert reviewed.is_pre_review_ready and reviewed.expected_plan_run_id != both.run_id
    cell, = reviewed.cells
    assert cell.processing_id == old.processing_id and cell.export_receipt["run_id"] == first.run_id
    updated = snapshot.load_condition_interpolation_run_snapshot(tmp_path)
    record, = updated["records"]
    assert record["processing_id"] == old.processing_id
    assert record["info"]["studio_order"]["evidence_sha256"] == visit.evidence_sha256
    assert updated["processing_fingerprint"] == plan.fingerprint
    assert all(p.read_bytes() == data for p, data in original.items())
    batch.prepare(project)
    assert load_ledger(tmp_path) == after
    old.info.path.rename(tmp_path / "unmounted.bdf")
    batch.prepare(project)
    for key in ("source_revision", "studio_visit_sha256"):
        changed = load_ledger(tmp_path)
        del changed["entries"][old.processing_id][key]
        save_ledger(tmp_path, changed)
        with pytest.raises(ValueError, match="approved Studio source"):
            batch.prepare(project)
        assert load_ledger(tmp_path) == changed
        save_ledger(tmp_path, after)
    for key, value in (("evidence_sha256", "b" * 64), ("file_identity", [1, 1])):
        previous = cohort["visits"]["one"][key]
        cohort["visits"]["one"][key] = value
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with pytest.raises(ValueError, match="roster"):
            batch.prepare(project)
        cohort["visits"]["one"][key] = previous
    assert all(p.read_bytes() == data for p, data in original.items())


def test_new_explicit_condition_exclusion_cannot_reuse_previous_written_cell(tmp_path):
    from Main_App.processing.processing_ledger import load_ledger
    from Main_App.processing.recording_condition_outcomes import CELL_BLOCKED, CELL_EXCLUDED, load_recording_condition_outcomes

    project, matrix, _old, markers = _incremental_fixture(tmp_path, "flat")
    previous, added = matrix.states
    current = build_expected_recording_condition_plan(
        processing_plan=matrix, frequency_protocol=_protocol(), event_map=project.event_map,
        approved_event_plans={added.processing_id: markers}, prior_ledger=load_ledger(tmp_path),
        planning_settings={"manual_excluded_participant_conditions": {previous.processing_id: ["Condition A"]}},
        run_id="new-condition-exclusion",
    )
    save_expected_recording_condition_plan(tmp_path, current)
    _publish_incremental_record(project, matrix, current, added)
    outcome = load_recording_condition_outcomes(load_ledger(tmp_path))
    cell = next(row for row in outcome.cells if row.processing_id == previous.processing_id)
    assert cell.status in {CELL_EXCLUDED, CELL_BLOCKED} and cell.contributor_count == 0
    assert cell.export_receipt is None
    if cell.status == CELL_BLOCKED:
        assert not outcome.is_pre_review_ready


@pytest.mark.parametrize("result_kind", ["omitted", "failed", "unrelated_prior_receipt"])
def test_incremental_no_old_receipt_substitutes_for_new_required_output(tmp_path, result_kind):
    from Main_App.processing.processing_ledger import load_ledger, record_processing_results
    from Main_App.processing.recording_condition_outcomes import CELL_READY, load_recording_condition_outcomes

    project, matrix, _old, markers = _incremental_fixture(tmp_path, "flat")
    previous, added = matrix.states
    prior = load_ledger(tmp_path)
    expected = build_expected_recording_condition_plan(
        processing_plan=matrix, frequency_protocol=_protocol(), event_map=project.event_map,
        approved_event_plans={added.processing_id: markers}, prior_ledger=prior, run_id="addition-needs-evidence",
    )
    save_expected_recording_condition_plan(tmp_path, expected)
    results = []
    if result_kind == "failed":
        results.append({"file": str(added.info.path), "status": "error", "error": "read failed"})
    if result_kind == "unrelated_prior_receipt":
        original = prior["entries"][previous.processing_id]["export_receipts"][0]
        results.append({"file": str(added.info.path), "status": "ok", "geometry": matrix.geometry_identity,
                        "export_receipts": [original]})
    record_processing_results(project, matrix, results, run_mode="Batch", user_choice="incremental", cancelled=False)
    ledger = load_ledger(tmp_path)
    from Main_App.processing.recording_condition_outcomes import RecordingConditionOutcomeError
    try:
        outcome = load_recording_condition_outcomes(ledger)
    except RecordingConditionOutcomeError:
        # A cross-wired duplicate may invalidate the entire submitted envelope.
        assert result_kind == "unrelated_prior_receipt"
        return
    assert not outcome.is_pre_review_ready
    assert next(cell for cell in outcome.cells if cell.processing_id == added.processing_id).status != CELL_READY
    if result_kind != "unrelated_prior_receipt":
        assert next(cell for cell in outcome.cells if cell.processing_id == previous.processing_id).status == CELL_READY


def test_registering_one_more_raw_accepts_its_subset_after_incremental_release(tmp_path):
    from Main_App.processing.processing_controller import (
        commit_raw_registration_review, prepare_raw_registration_review, register_participants,
    )
    from Main_App.processing.processing_ledger import load_ledger
    from Main_App.processing.raw_registration_state import RawRegistrationPendingError, require_registered_raw_processing_complete
    from Main_App.processing.recording_condition_outcomes import load_recording_condition_outcomes

    project, matrix, first, markers = _incremental_fixture(tmp_path, "flat")
    previous, added = matrix.states
    project.input_folder = tmp_path
    project.frequency_protocol = _protocol()
    project.save()
    register_participants(project, [previous.info])
    proposal = prepare_raw_registration_review(project, selected_path=added.info.path)
    assert proposal.review_rows
    commit_raw_registration_review(project, proposal)
    with pytest.raises(RawRegistrationPendingError):
        require_registered_raw_processing_complete(tmp_path)
    current = build_expected_recording_condition_plan(
        processing_plan=matrix, frequency_protocol=_protocol(), event_map=project.event_map,
        approved_event_plans={added.processing_id: markers}, prior_ledger=load_ledger(tmp_path), run_id="post-registration",
    )
    assert current.retained_from_plan == first.fingerprint
    assert previous.processing_id in current.retained_export_fingerprints
    assert added.processing_id not in current.retained_export_fingerprints
    save_expected_recording_condition_plan(tmp_path, current)
    _publish_incremental_record(project, matrix, current, added)
    require_registered_raw_processing_complete(tmp_path)
    ledger = load_ledger(tmp_path)
    outcomes = load_recording_condition_outcomes(ledger)
    original_cell, new_cell = outcomes.cells
    forged = replace(new_cell, export_receipt=original_cell.export_receipt)
    wrong_origin = replace(outcomes, cells=(original_cell, forged)).to_payload()
    with pytest.raises(RawRegistrationPendingError):
        require_registered_raw_processing_complete(tmp_path, ledger={**ledger, "recording_condition_outcomes": wrong_origin})


def test_older_gui_settings_require_exact_original_run_and_reviewed_outputs(tmp_path):
    from Main_App.processing.condition_interpolation_executor import (
        build_condition_interpolation_run_snapshot, persist_condition_interpolation_run_snapshot,
    )
    from Main_App.processing.processing_ledger import classify_processing_inputs, load_ledger, with_processing_choice
    from Main_App.projects.project import Project

    project = Project.load(tmp_path)
    project.frequency_protocol = _protocol()
    project.event_map = {"Condition A": 1}
    project.save()
    source = tmp_path / "P01.bdf"
    source.write_bytes(b"first recording")
    info = RawFileInfo(source, "P01")
    markers = _approved_event_plan(event_map=project.event_map, events=[[0, 0, 1], [10, 0, 55], [20, 0, 55], [30, 0, 55]])
    basic = {"high_pass": 0.1, "manual_removed_electrodes": dict(project.preprocessing["manual_removed_electrodes"])}
    reviewed = {**basic, "_fpvs_preflight_event_plans_by_file": {str(source): markers}}
    plan = with_processing_choice(classify_processing_inputs(project, [info], reviewed, project.event_map), "incremental")
    expected = build_expected_recording_condition_plan(
        processing_plan=plan, event_map=project.event_map, frequency_protocol=_protocol(),
        approved_event_plans={str(source): markers},
    )
    save_expected_recording_condition_plan(tmp_path, expected)
    run_settings = {**reviewed, "_fpvs_expected_plan_run_id": expected.run_id}
    snapshot = build_condition_interpolation_run_snapshot(run_settings, project.event_map, plan, tmp_path / "outputs")
    persist_condition_interpolation_run_snapshot(tmp_path, snapshot)
    plan.states[0].expected_outputs[0].parent.mkdir(parents=True, exist_ok=True)
    _publish_incremental_record(project, plan, expected, plan.states[0])
    ledger = load_ledger(tmp_path)
    del ledger["entries"]["P01"]["recording_settings"]
    save_ledger(tmp_path, ledger)

    def classify():
        return classify_processing_inputs(project, [info], basic, project.event_map).states[0].status

    assert classify() == "completed"
    project.update_preprocessing({**project.preprocessing, "manual_removed_electrodes": {"P02": ["P7"]}})
    assert classify() == "completed"
    snapshot["settings"]["high_pass"] = 0.9
    persist_condition_interpolation_run_snapshot(tmp_path, snapshot)
    assert classify() == "changed_settings"


def test_classification_binds_owned_review_settings_across_addition_and_no_change(tmp_path):
    from Main_App.processing.processing_ledger import classify_processing_inputs, load_ledger
    from Main_App.processing.recording_condition_outcomes import load_recording_condition_outcomes
    from Main_App.projects.project import Project

    project = Project.load(tmp_path)
    project.input_folder = tmp_path / "raw"
    project.input_folder.mkdir()
    project.event_map = {"Condition A": 1}
    project.save()
    raw = project.input_folder / "P01.bdf"
    raw.write_bytes(b"original EEG")
    original = RawFileInfo(raw, "P01")
    markers = _approved_event_plan(event_map=project.event_map, events=[[0, 0, 1], [10, 0, 55], [20, 0, 55], [30, 0, 55]])
    settings = {"high_pass": 0.1, "low_pass": 50.0, "downsample": 256}
    reviewed = {**settings, "_fpvs_preflight_event_plans_by_file": {raw.name: markers},
                "_fpvs_removed_electrode_review_by_pid": {"P01": {"manual": []}}}
    def classify(config, *files):
        return classify_processing_inputs(project, list(files), config, project.event_map)
    first = classify(reviewed, original)
    expected = build_expected_recording_condition_plan(
        processing_plan=first, event_map=project.event_map, frequency_protocol=_protocol(),
        approved_event_plans={str(raw): markers}, run_id="original-reviewed",
    )
    first.states[0].expected_outputs[0].parent.mkdir(parents=True, exist_ok=True)
    save_expected_recording_condition_plan(tmp_path, expected)
    _publish_incremental_record(project, first, expected, first.states[0])
    assert load_recording_condition_outcomes(load_ledger(tmp_path)).is_pre_review_ready
    assert classify(settings, original).incremental_files == ()

    added_path = project.input_folder / "P02.bdf"
    added_path.write_bytes(b"new EEG")
    added = RawFileInfo(added_path, "P02")
    project.update_preprocessing({**project.preprocessing, "manual_removed_electrodes": {"P02": ["P9"]},
                                  "manual_excluded_participant_conditions": {"P02": ["Condition A"]}})
    project.save()
    review_added = {**settings, "_fpvs_preflight_event_plans_by_file": {str(added_path): markers}}
    assert classify(review_added, original, added).incremental_files == (added_path,)
    reviews = {
        "global filter": {"high_pass": 0.3},
        "original channel decision": {"manual_removed_electrodes": {"P01": ["P7"]}},
        "original condition exclusion": {"manual_excluded_participant_conditions": {"P01": ["Condition A"]}},
        "original reviewed electrodes": {"_fpvs_removed_electrode_review_by_pid": {"P01": {"manual": ["P7"]}}},
        "original filename-bound marker": {"_fpvs_preflight_event_plans_by_file": {raw.name: {**markers, "first_samp": 1}}},
        "original absolute-path marker": {"_fpvs_preflight_event_plans_by_file": {str(raw): {**markers, "first_samp": 1}}},
    }
    for label, change in reviews.items():
        assert raw in classify({**review_added, **change}, original, added).incremental_files, label
    first.states[0].expected_outputs[0].unlink()
    assert raw in classify(settings, original, added).incremental_files


@pytest.mark.parametrize("repeated", [False, True])
@pytest.mark.parametrize("exclude", [False, True])
def test_registration_gate_accepts_current_accounting_without_mutating_history(tmp_path, monkeypatch, repeated, exclude):
    from Main_App.processing import recording_condition_outcomes
    from Main_App.processing.processing_ledger import ledger_path
    from Main_App.processing.raw_registration_state import require_registered_raw_processing_complete

    _manifest, _plan, outcomes, _ledger = _registration_fixture(tmp_path, repeated=repeated, exclude=exclude)
    assert outcomes.is_pre_review_ready
    before = [(path, path.read_bytes()) for path in (tmp_path / "project.json", ledger_path(tmp_path))]
    monkeypatch.setattr(recording_condition_outcomes, "_artifact_identity", lambda *_args: pytest.fail("registration gate must not hash workbooks"))
    require_registered_raw_processing_complete(tmp_path)
    require_registered_raw_processing_complete(tmp_path)
    assert all(path.read_bytes() == contents for path, contents in before)


def test_revised_studio_enrollment_requires_the_reviewed_visit_and_recording(tmp_path):
    from Main_App.io.recording_sources import bdf_change_identity, recording_revision
    from Main_App.processing.raw_registration_state import (
        RawRegistrationPendingError, record_registered_raw_processing_completion,
        registration_tool_updates, require_registered_raw_processing_complete,
    )
    from Main_App.processing.roi_coverage import require_current_final_release

    manifest, plan, outcomes, ledger = _registration_fixture(tmp_path, repeated=True, exclude=False)
    visits = {}
    for n, recording in enumerate(plan.recordings, 1):
        raw = Path(recording.raw_file_identity["raw_file"])
        stat = raw.stat()
        key = recording.processing_id
        visits[key] = {
            "decision": "matched", "recording_id": key, "protocol_version_id": "v1",
            "evidence_sha256": str(n) * 64, "condition_start_codes": [1],
            "file_identity": [stat.st_size, stat.st_mtime_ns],
            "bdf_change_identity": bdf_change_identity(raw, stat),
        }
        ledger["entries"][key] = {
            **recording.raw_file_identity, "status": "completed", "source_revision": recording_revision(raw),
            "studio_visit_sha256": visits[key]["evidence_sha256"],
        }
        raw.unlink()  # Releasing the results does not require a mounted EEG drive.
    tools = manifest["tools"]
    tools.update(registration_tool_updates(tmp_path, list(visits), revised_cohort=True))
    tools["studio_cohort"] = {"versions": ["v1"], "visits": visits}
    save_ledger(tmp_path, ledger)
    path = tmp_path / "project.json"
    visit = visits[key]
    original = dict(visit)
    for field, value in (
        ("evidence_sha256", "a" * 64),
        ("bdf_change_identity", {**visit["bdf_change_identity"], "inode": -1}),
        ("file_identity", [stat.st_size + 1, stat.st_mtime_ns]),
    ):
        visit[field] = value
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with pytest.raises(RawRegistrationPendingError, match="Studio"):
            record_registered_raw_processing_completion(tmp_path)
        assert json.loads(path.read_bytes()) == manifest
        visit[field] = original[field]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert record_registered_raw_processing_completion(tmp_path) == tuple(sorted(visits))
    require_registered_raw_processing_complete(tmp_path)
    require_registered_raw_processing_complete(tmp_path, ledger=ledger, outcome_ledger=outcomes)
    for field in ("studio_visit_sha256", "source_revision"):
        saved = ledger["entries"][key].pop(field)
        save_ledger(tmp_path, ledger)
        with pytest.raises(RawRegistrationPendingError, match="Studio"):
            require_registered_raw_processing_complete(tmp_path, ledger=ledger, outcome_ledger=outcomes)
        with pytest.raises(RawRegistrationPendingError, match="Studio"):
            require_current_final_release(tmp_path, expected_decision_fingerprint="prior")
        ledger["entries"][key][field] = saved
    save_ledger(tmp_path, ledger)
    completed = json.loads(path.read_bytes())
    completed["tools"]["studio_cohort"]["visits"][key]["evidence_sha256"] = "b" * 64
    with pytest.raises(RawRegistrationPendingError, match="Studio"):
        require_registered_raw_processing_complete(tmp_path, manifest=completed)
    # A release before visit-order checks still has comparable recording metadata.
    from Main_App.processing.raw_registration_state import require_studio_scope

    del visits[key]["condition_start_codes"]
    entry = ledger["entries"][key]
    del entry["studio_visit_sha256"]
    require_studio_scope(manifest, outcomes, ledger=ledger)
    entry["source_revision"][0]["inode"] = -1
    with pytest.raises(RawRegistrationPendingError, match="Studio"):
        require_studio_scope(manifest, outcomes, ledger=ledger)
    del entry["source_revision"]
    require_studio_scope(manifest, outcomes, ledger=ledger)


@pytest.mark.parametrize("excluded", [True, False])
def test_studio_registration_skips_source_proof_only_for_planned_exclusions(tmp_path, excluded):
    from Main_App.processing.raw_registration_state import RawRegistrationPendingError, require_registered_raw_processing_complete

    manifest, plan, _, ledger = _registration_fixture(tmp_path, repeated=True, exclude=excluded)
    recording = plan.recordings[-1]
    raw = recording.raw_file_identity
    key = recording.processing_id
    manifest["tools"]["studio_cohort"] = {
        "versions": ["v1"], "visits": {"other": {
            "decision": "matched", "recording_id": plan.recordings[0].processing_id, "protocol_version_id": "v1",
        }, "visit": {
            "decision": "matched", "recording_id": key, "protocol_version_id": "v1",
            "file_identity": [raw["raw_size"], raw["raw_mtime_ns"]],
        }},
    }
    ledger["entries"][key] = {"status": "excluded", "exclusion_reason": "manual_recording_exclusion"}
    if excluded:
        require_registered_raw_processing_complete(tmp_path, manifest=manifest, ledger=ledger)
    else:
        with pytest.raises(RawRegistrationPendingError, match="Studio"):
            require_registered_raw_processing_complete(tmp_path, manifest=manifest, ledger=ledger)


def test_smaller_studio_cohort_never_releases_a_previous_superset(tmp_path):
    from Main_App.processing.raw_registration_state import (
        RawRegistrationPendingError, record_registered_raw_processing_completion, require_registered_raw_processing_complete,
    )
    from Main_App.processing.roi_coverage import require_current_final_release

    manifest, plan, outcomes, ledger = _registration_fixture(tmp_path, repeated=True, exclude=True)
    visits = {}
    for row in plan.recordings:
        raw = row.raw_file_identity
        visits[row.processing_id] = {
            "decision": "matched", "recording_id": row.processing_id, "protocol_version_id": "v1",
            "file_identity": [raw["raw_size"], raw["raw_mtime_ns"]],
        }
        ledger["entries"][row.processing_id] = {"status": "excluded", "exclusion_reason": "manual_recording_exclusion"}
    save_ledger(tmp_path, ledger)
    state = manifest["tools"]["studio_cohort"] = {"versions": ["v1"], "visits": visits}
    path = tmp_path / "project.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert record_registered_raw_processing_completion(tmp_path)
    completed = json.loads(path.read_bytes())
    key = plan.recordings[0].processing_id
    for doc in (manifest, completed):
        doc["tools"]["studio_cohort"]["visits"][key]["decision"] = "awaiting_eeg"
        path.write_text(json.dumps(doc), encoding="utf-8")
        with pytest.raises(RawRegistrationPendingError, match="reviewed Studio cohort"):
            require_current_final_release(tmp_path, expected_decision_fingerprint="prior")
        with pytest.raises(RawRegistrationPendingError, match="reviewed Studio cohort"):
            require_registered_raw_processing_complete(tmp_path, ledger=ledger, outcome_ledger=outcomes)
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RawRegistrationPendingError, match="reviewed Studio cohort"):
        record_registered_raw_processing_completion(tmp_path)
    visits[key]["decision"] = "matched"
    state["previous_processing_run"] = plan.run_id
    with pytest.raises(RawRegistrationPendingError, match="reviewed Studio cohort"):
        require_registered_raw_processing_complete(tmp_path, manifest=manifest, ledger=ledger, outcome_ledger=outcomes)


def test_registration_metadata_accounting_does_not_weaken_normal_artifact_release(tmp_path):
    from Main_App.processing.recording_condition_outcomes import CELL_BLOCKED, reconcile_recording_condition_outputs

    _manifest, plan, outcomes, _ledger = _registration_fixture(tmp_path, exclude=False)
    assert outcomes.is_pre_review_ready
    checked = reconcile_recording_condition_outputs(plan, [cell.export_receipt for cell in outcomes.cells])
    assert all(cell.status == CELL_BLOCKED for cell in checked.cells)
    assert all("workbook_artifact_not_current" in cell.reason_codes for cell in checked.cells)


@pytest.mark.parametrize("repeated", [False, True])
def test_registration_gate_rejects_old_completed_subset(tmp_path, repeated):
    from Main_App.processing.raw_registration_state import RawRegistrationPendingError, require_registered_raw_processing_complete
    from Main_App.processing.recording_condition_outcomes import reconcile_recording_condition_outputs

    _manifest, expected, _outcomes, ledger = _registration_fixture(tmp_path, repeated=repeated)
    old = replace(expected, recordings=expected.recordings[:1])
    ledger[EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY] = old.to_payload()
    ledger["recording_condition_outcomes"] = reconcile_recording_condition_outputs(old, []).to_payload()
    save_ledger(tmp_path, ledger)
    with pytest.raises(RawRegistrationPendingError, match="absent from the processing plan"):
        require_registered_raw_processing_complete(tmp_path)


@pytest.mark.parametrize("change", ["run", "fingerprint", "missing_cell", "duplicate_cell", "wrong_source", "wrong_group", "condition", "protocol", "blocked", "invented_exclusion"])
def test_registration_gate_rejects_stale_or_incomplete_accounting(tmp_path, change):
    from Main_App.processing.raw_registration_state import RawRegistrationPendingError, require_registered_raw_processing_complete
    from Main_App.processing.recording_condition_outcomes import CELL_EXCLUDED, reconcile_recording_condition_outputs

    manifest, plan, outcomes, ledger = _registration_fixture(tmp_path, exclude=change != "invented_exclusion")
    if change == "run":
        outcomes = replace(outcomes, expected_plan_run_id="old-run")
    elif change == "fingerprint":
        outcomes = replace(outcomes, expected_plan_fingerprint="old-plan")
    elif change == "missing_cell":
        outcomes = replace(outcomes, cells=outcomes.cells[:1])
    elif change == "duplicate_cell":
        outcomes = replace(outcomes, cells=(*outcomes.cells, outcomes.cells[-1]))
    elif change == "wrong_source":
        manifest["participants"]["P02"]["raw_file"] = str(tmp_path / "different.bdf")
    elif change == "wrong_group":
        manifest["participants"]["P02"]["group_id"] = "unknown"
    elif change == "condition":
        manifest["event_map"]["Condition B"] = 2
    elif change == "protocol":
        manifest["frequency_protocol"] = _protocol(cycles=3).to_manifest()
    elif change == "blocked":
        plan = replace(plan, recordings=tuple(replace(recording, cells=tuple(
            replace(cell, planning_issues=("missing_input",)) for cell in recording.cells
        )) for recording in plan.recordings))
        # A valid excluded plan with stale cell fingerprints cannot masquerade as
        # the original run after its source planning evidence changed.
        ledger[EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY] = plan.to_payload()
    elif change == "invented_exclusion":
        cells = tuple(replace(cell, status=CELL_EXCLUDED, contributor_count=0, retained_occurrence_count=0,
                              excluded_occurrence_count=cell.planned_occurrence_count, export_receipt=None) for cell in outcomes.cells)
        outcomes = replace(outcomes, cells=cells)
        assert not reconcile_recording_condition_outputs(plan, []).is_pre_review_ready
    ledger["recording_condition_outcomes"] = outcomes.to_payload()
    save_ledger(tmp_path, ledger)
    (tmp_path / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RawRegistrationPendingError):
        require_registered_raw_processing_complete(tmp_path)


def test_registration_tool_updates_are_read_only_cumulative_and_preserve_decisions(tmp_path):
    from Main_App.processing.artifact_freshness import HARMONIC_SELECTION_SUMMARY_ARTIFACT, SELECTION_DEPENDENT_ARTIFACTS
    from Main_App.processing.raw_registration_state import registration_tool_updates

    manifest, _plan, _outcomes, _ledger = _registration_fixture(tmp_path)
    path = tmp_path / "project.json"
    before = path.read_bytes()
    updates = registration_tool_updates(tmp_path, ["P03"])
    assert path.read_bytes() == before
    state = updates["processing"]["pending_raw_registration"]
    assert state["processing_ids"] == ["P02", "P03"]
    assert state["registration_fingerprint"] != manifest["tools"]["processing"]["pending_raw_registration"]["registration_fingerprint"]
    assert updates["frequency_domain_qc"]["review_decisions"] == manifest["tools"]["frequency_domain_qc"]["review_decisions"]
    assert updates["frequency_domain_qc"]["last_review"] == {"saved": "history"}
    assert updates["frequency_domain_qc"]["downstream_outputs_stale"] is True
    assert updates["processing"]["full_fft_provenance"]["status"] == "stale"
    assert updates["stats"]["group_significant_harmonics_cache"]["entries"] == {}
    artifacts = updates["post_processing"]["artifact_freshness"]["artifacts"]
    assert all(artifacts[key]["status"] == "stale" for key in (HARMONIC_SELECTION_SUMMARY_ARTIFACT, *SELECTION_DEPENDENT_ARTIFACTS))
    updates["frequency_domain_qc"]["review_decisions"].clear()
    assert json.loads(path.read_text())["tools"]["frequency_domain_qc"]["review_decisions"]


def test_registration_gate_preserves_legacy_no_marker_path(tmp_path, monkeypatch):
    from Main_App.processing import processing_ledger
    from Main_App.processing.raw_registration_state import require_registered_raw_processing_complete

    monkeypatch.setattr(processing_ledger, "load_ledger", lambda *_args: pytest.fail("no marker requires no completion read"))
    require_registered_raw_processing_complete(tmp_path)


@pytest.mark.parametrize("change", ["empty", "fingerprint", "version", "case_duplicate", "session"])
def test_registration_gate_rejects_invalid_registration_receipt_or_session(tmp_path, change):
    from Main_App.processing.raw_registration_state import RawRegistrationPendingError, require_registered_raw_processing_complete

    manifest, _plan, _outcomes, _ledger = _registration_fixture(tmp_path, repeated=True)
    marker = manifest["tools"]["processing"]["pending_raw_registration"]
    if change == "empty":
        marker["processing_ids"] = []
    elif change == "fingerprint":
        marker["registration_fingerprint"] = "old"
    elif change == "version":
        marker["version"] = True
    elif change == "case_duplicate":
        marker["processing_ids"].append(marker["processing_ids"][0].upper())
    else:
        manifest["sessions"]["visit_2"]["label"] = "Changed session"
    (tmp_path / "project.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RawRegistrationPendingError):
        require_registered_raw_processing_complete(tmp_path)


def test_registration_gate_rejects_supplied_old_outcomes(tmp_path):
    from Main_App.processing.raw_registration_state import RawRegistrationPendingError, require_registered_raw_processing_complete

    _manifest, _plan, outcomes, ledger = _registration_fixture(tmp_path)
    with pytest.raises(RawRegistrationPendingError, match="supplied outcomes are stale"):
        require_registered_raw_processing_complete(tmp_path, ledger=ledger, outcome_ledger=replace(outcomes, cells=outcomes.cells[:1]))


def test_registration_completion_does_not_require_raw_files_to_remain_mounted(tmp_path):
    from Main_App.processing.raw_registration_state import require_registered_raw_processing_complete

    _manifest, plan, _outcomes, _ledger = _registration_fixture(tmp_path)
    for recording in plan.recordings:
        Path(recording.raw_file_identity["raw_file"]).unlink()
    require_registered_raw_processing_complete(tmp_path)


def _save_single_registration_plan(root, plan, index):
    from Main_App.processing.recording_condition_outcomes import reconcile_recording_condition_outputs

    single = replace(plan, recordings=(plan.recordings[index],))
    outcomes = reconcile_recording_condition_outputs(single, [])
    ledger = {"entries": {"old": {"status": "completed"}},
              EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY: single.to_payload(),
              "recording_condition_outcomes": outcomes.to_payload()}
    save_ledger(root, ledger)
    return outcomes


@pytest.mark.parametrize("repeated", [False, True])
def test_registration_completion_accumulates_single_runs_then_allows_later_single(tmp_path, repeated):
    from Main_App.processing.raw_registration_state import (
        RawRegistrationPendingError, record_registered_raw_processing_completion,
        registration_tool_updates, require_registered_raw_processing_complete,
    )

    manifest, plan, _outcomes, _ledger = _registration_fixture(tmp_path, repeated=repeated)
    ids = tuple(recording.processing_id for recording in plan.recordings)
    manifest["tools"].update(registration_tool_updates(tmp_path, [ids[0]]))
    path = tmp_path / "project.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    revision = manifest["tools"]["processing"]["pending_raw_registration"]["registration_fingerprint"]
    first = _save_single_registration_plan(tmp_path, plan, 0)
    assert record_registered_raw_processing_completion(tmp_path, outcome_ledger=first) == (ids[0],)
    with pytest.raises(RawRegistrationPendingError, match="absent from the processing plan"):
        require_registered_raw_processing_complete(tmp_path)
    # A is safely accounted for although B still prevents post-processing.
    marker = json.loads(path.read_text())["tools"]["processing"]["pending_raw_registration"]
    assert set(marker["completed"]) == {ids[0]}
    assert marker["registration_fingerprint"] == revision
    second = _save_single_registration_plan(tmp_path, plan, 1)
    assert record_registered_raw_processing_completion(tmp_path, outcome_ledger=second) == (ids[1],)
    require_registered_raw_processing_complete(tmp_path)
    before = path.read_bytes()
    later = _save_single_registration_plan(tmp_path, plan, 0)
    assert record_registered_raw_processing_completion(tmp_path, outcome_ledger=later) == ()
    require_registered_raw_processing_complete(tmp_path)
    assert path.read_bytes() == before


def test_new_append_preserves_prior_completion_but_old_subset_cannot_complete_addition(tmp_path):
    from Main_App.processing.raw_registration_state import (
        RawRegistrationPendingError, record_registered_raw_processing_completion,
        registration_tool_updates, require_registered_raw_processing_complete,
    )

    _manifest, plan, _outcomes, _ledger = _registration_fixture(tmp_path)
    record_registered_raw_processing_completion(tmp_path)
    path = tmp_path / "project.json"
    manifest = json.loads(path.read_text())
    completed = manifest["tools"]["processing"]["pending_raw_registration"]["completed"]
    # Register the other fixture identity in a later append transaction.
    manifest["tools"].update(registration_tool_updates(tmp_path, ["P01"]))
    assert manifest["tools"]["processing"]["pending_raw_registration"]["completed"] == completed
    path.write_text(json.dumps(manifest), encoding="utf-8")
    _save_single_registration_plan(tmp_path, plan, 1)
    before = path.read_bytes()
    assert record_registered_raw_processing_completion(tmp_path) == ()
    assert path.read_bytes() == before
    with pytest.raises(RawRegistrationPendingError, match="absent from the processing plan"):
        require_registered_raw_processing_complete(tmp_path)
    _save_single_registration_plan(tmp_path, plan, 0)
    assert record_registered_raw_processing_completion(tmp_path) == ("P01",)
    require_registered_raw_processing_complete(tmp_path)


def test_registration_completion_save_failure_preserves_manifest_and_ledger(tmp_path, monkeypatch):
    from Main_App.processing import raw_registration_state as registration
    from Main_App.processing.processing_ledger import ledger_path

    _manifest, _plan, _outcomes, _ledger = _registration_fixture(tmp_path)
    paths = (tmp_path / "project.json", ledger_path(tmp_path))
    before = [path.read_bytes() for path in paths]
    def fail_replace(*_args):
        raise PermissionError("registration save denied")
    monkeypatch.setattr(registration.os, "replace", fail_replace)
    with pytest.raises(PermissionError, match="registration save denied"):
        registration.record_registered_raw_processing_completion(tmp_path)
    assert [path.read_bytes() for path in paths] == before
    assert not list(tmp_path.glob(".raw-registration-*.tmp"))


@pytest.mark.parametrize("changed_file", ["manifest", "ledger"])
def test_registration_completion_rejects_concurrent_state_change(tmp_path, monkeypatch, changed_file):
    from Main_App.processing import raw_registration_state as registration
    from Main_App.processing.processing_ledger import ledger_path

    _manifest, _plan, _outcomes, _ledger = _registration_fixture(tmp_path)
    manifest_path = tmp_path / "project.json"
    before = manifest_path.read_bytes()
    target = manifest_path if changed_file == "manifest" else ledger_path(tmp_path)
    def concurrent_write(_descriptor):
        value = json.loads(target.read_text())
        value["concurrent_change"] = True
        target.write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setattr(registration.os, "fsync", concurrent_write)
    with pytest.raises(registration.RawRegistrationPendingError, match="state changed"):
        registration.record_registered_raw_processing_completion(tmp_path)
    assert json.loads(target.read_text())["concurrent_change"] is True
    if changed_file == "ledger":
        assert manifest_path.read_bytes() == before
    assert not json.loads(manifest_path.read_text())["tools"]["processing"]["pending_raw_registration"]["completed"]
    assert not list(tmp_path.glob(".raw-registration-*.tmp"))


def test_registration_completion_is_portable_for_internal_raw_paths(tmp_path):
    from Main_App.processing.raw_registration_state import record_registered_raw_processing_completion, require_registered_raw_processing_complete

    manifest, _plan, _outcomes, _ledger = _registration_fixture(tmp_path)
    manifest["groups"]["control"]["raw_input_folder"] = "."
    for participant in manifest["participants"].values():
        participant["raw_file"] = Path(participant["raw_file"]).relative_to(tmp_path).as_posix()
    path = tmp_path / "project.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    record_registered_raw_processing_completion(tmp_path)
    moved = tmp_path / "copied-project"
    moved.mkdir()
    (moved / "project.json").write_bytes(path.read_bytes())
    # The copied project needs neither the old absolute root nor a full plan to
    # prove historical enrollment. Scientific release still validates its files.
    require_registered_raw_processing_complete(moved)


def test_corrupt_completion_cannot_satisfy_an_absent_registration(tmp_path):
    from Main_App.processing.raw_registration_state import RawRegistrationPendingError, record_registered_raw_processing_completion, require_registered_raw_processing_complete

    _manifest, plan, _outcomes, _ledger = _registration_fixture(tmp_path)
    record_registered_raw_processing_completion(tmp_path)
    path = tmp_path / "project.json"
    manifest = json.loads(path.read_text())
    manifest["tools"]["processing"]["pending_raw_registration"]["completed"]["P02"]["outcomes_fingerprint"] = "corrupt"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    _save_single_registration_plan(tmp_path, plan, 0)
    with pytest.raises(RawRegistrationPendingError, match="absent from the processing plan"):
        require_registered_raw_processing_complete(tmp_path)


def test_nonpersisting_pre_review_keeps_registration_receipts_read_only(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from Main_App.processing import raw_registration_state, roi_coverage

    _manifest, _plan, outcomes, ledger = _registration_fixture(tmp_path)
    path = tmp_path / "project.json"
    before = path.read_bytes()
    monkeypatch.setattr(raw_registration_state, "record_registered_raw_processing_completion", lambda *_args, **_kwargs: pytest.fail("persist=False must not write enrollment"))
    with pytest.raises(roi_coverage.RoiCoverageGateError, match="At least one frozen ROI"):
        roi_coverage.build_pre_review_roi_coverage(
            SimpleNamespace(project_root=tmp_path), outcome_ledger=outcomes,
            processing_ledger=ledger, roi_snapshot=SimpleNamespace(rois=()), persist=False,
        )
    assert path.read_bytes() == before


@pytest.mark.parametrize("consumer", ["canonical", "pre_review", "final", "full_fft", "current"])
def test_pending_registration_blocks_all_release_seams_before_side_effects(tmp_path, monkeypatch, consumer):
    from types import SimpleNamespace
    from Main_App.processing import frequency_domain_qc, full_fft_provenance, roi_coverage
    from Main_App.processing import post_processing_context
    from Main_App.processing.raw_registration_state import RawRegistrationPendingError

    _manifest, _plan, outcomes, ledger = _registration_fixture(tmp_path)
    ledger.pop(EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY)
    save_ledger(tmp_path, ledger)
    before = (tmp_path / "project.json").read_bytes()
    monkeypatch.setattr(post_processing_context, "cached_validation", lambda *_args: pytest.fail("pending enrollment must precede cache lookup"))
    monkeypatch.setattr(roi_coverage, "persist_roi_coverage", lambda *_args: pytest.fail("pending enrollment must precede coverage writes"))
    with pytest.raises((RawRegistrationPendingError, full_fft_provenance.FullFftProvenanceStaleError)):
        if consumer == "canonical":
            roi_coverage.require_canonical_released_dataset_index(tmp_path)
        elif consumer == "pre_review":
            roi_coverage.build_pre_review_roi_coverage(SimpleNamespace(project_root=tmp_path), outcome_ledger=outcomes)
        elif consumer == "final":
            roi_coverage.require_current_final_release(tmp_path, expected_decision_fingerprint="old")
        elif consumer == "full_fft":
            full_fft_provenance._source_snapshot(tmp_path, SimpleNamespace())
        else:
            frequency_domain_qc.mark_frequency_domain_outputs_current(tmp_path)
    assert (tmp_path / "project.json").read_bytes() == before
