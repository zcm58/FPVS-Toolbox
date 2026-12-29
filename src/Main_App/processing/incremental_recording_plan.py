"""Carry reviewed per-recording plans and original exports into an incremental run."""

from dataclasses import dataclass, replace
import json
from pathlib import Path
from typing import Any, Mapping

from Main_App.processing.expected_processing_ledger import (
    EXPECTED_CELL_ACTION_EXCLUDE_CONDITION,
    EXPECTED_PLANNING_STATE_PLANNED,
    EXPECTED_RECORDING_ACTION_EXCLUDE,
    EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY,
    ExpectedRecordingConditionCell,
    ExpectedRecordingConditionPlan,
    ExpectedRecordingConditionPlanError,
    ExpectedRecordingPlan,
    build_expected_recording_condition_plan,
    save_expected_recording_condition_plan,
)
from Main_App.processing.processing_ledger import (
    ProcessingInputState,
    ProcessingPlan,
    _excel_root,
    _state_still_matches_ledger,
    entry_matches_studio_approval,
    load_ledger,
    output_group_folder_by_file,
    raw_file_metadata,
    record_processing_results,
    refresh_skipped_ledger_fingerprints,
)
from Main_App.processing.recording_condition_outcomes import (
    CELL_BLOCKED,
    RecordingConditionCellOutcome,
    RecordingConditionOutcomeError,
    load_recording_condition_outcomes,
)


@dataclass(frozen=True)
class RetainedStudioBatch:
    """Reconcile a reviewed roster change when no EEG worker needs to run."""

    plan: ProcessingPlan
    settings: Mapping
    event_map: Mapping

    def prepare(self, project) -> None:
        from Main_App.projects.studio_cohort import selected_recording_visits
        from Main_App.projects.studio_recording_identity import studio_source_approvals

        root = Path(project.project_root)
        manifest = json.loads((root / "project.json").read_bytes())
        visits = selected_recording_visits(manifest) or {}
        cohort = manifest.get("tools", {}).get("studio_cohort")
        selected = visits.keys()
        if (not selected or self.plan.run_files or len(self.plan.states) != len(selected)
                or cohort != project.manifest["tools"]["studio_cohort"]
                or self.plan.studio_source_approvals != studio_source_approvals(manifest)
                or selected != {s.processing_id for s in self.plan.states}
                or any(
                    s.info.studio_order is None
                    or s.info.studio_order.evidence_sha256 != cohort["visits"][visits[s.processing_id]].get("evidence_sha256")
                    for s in self.plan.states
                )):
            raise ValueError("The Studio roster changed. Check the current Batch Processing inputs again.")
        ledger = load_ledger(root)
        prior = load_recording_condition_outcomes(ledger)
        if (prior is not None and prior.expected_plan_run_id != cohort.get("previous_processing_run")
                and {c.processing_id for c in prior.cells} == selected):
            require_retained_studio_sources(self.plan, ledger, self.plan.studio_source_approvals, set())
            return
        for state in self.plan.states:
            if not _state_still_matches_ledger(
                project, state, ledger["entries"], approvals=self.plan.studio_source_approvals,
            ):
                raise ValueError(f"Processing evidence changed for {state.processing_id}. Run Processing again.")
        expected = build_expected_recording_condition_plan(
            processing_plan=self.plan, event_map=self.event_map,
            frequency_protocol=self.settings.get("frequency_protocol"),
            approved_event_plans=self.settings.get("_fpvs_preflight_event_plans_by_file", {}),
            planning_settings=self.settings, prior_ledger=ledger,
        )
        if expected.retained_export_fingerprints.keys() != selected:
            raise ValueError("The reviewed Studio cohort lacks verified processing evidence. Run Processing again.")
        self._refresh_repair_snapshot(project, root)
        save_expected_recording_condition_plan(root, expected)
        refresh_skipped_ledger_fingerprints(project, self.plan)
        record_processing_results(project, self.plan, (), run_mode="Batch", user_choice="incremental", cancelled=False)

    def _refresh_repair_snapshot(self, project, root: Path) -> None:
        """No worker runs for this roster, so carry its verified reviews forward here."""
        from Main_App.processing.condition_interpolation_snapshot import (
            build_condition_interpolation_run_snapshot, persist_condition_interpolation_run_snapshot,
        )
        from Main_App.processing.condition_interpolation_state import condition_run_snapshot_path
        from Main_App.projects.grouping import project_group_context
        from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY

        if not condition_run_snapshot_path(root).is_file():
            return
        settings = {**self.settings, STUDIO_SOURCE_APPROVALS_KEY: self.plan.studio_source_approvals}
        settings["_fpvs_grouped_project"] = project_group_context(project).has_group_metadata
        if settings["_fpvs_grouped_project"]:
            settings["_fpvs_output_group_by_file"] = output_group_folder_by_file(project, [s.info for s in self.plan.states])
        snapshot = build_condition_interpolation_run_snapshot(settings, self.event_map, self.plan, _excel_root(project))
        persist_condition_interpolation_run_snapshot(root, snapshot)


def _cell_route(cell: ExpectedRecordingConditionCell) -> tuple:
    return (
        cell.condition_label, cell.condition_code, cell.canonical_condition_id,
        cell.trigger_map_fingerprint, cell.expected_workbook,
    )


def _same_recording(
    old: ExpectedRecordingPlan,
    new: ExpectedRecordingPlan,
    state: ProcessingInputState,
    entry: Mapping[str, Any],
    exclusions: Mapping[str, Any],
) -> bool:
    """Check the current inputs and decisions independently of previous outputs."""
    identity_fields = (
        "processing_id", "participant_id", "group_id", "recording_id", "session_id",
        "session_label", "visit_index", "source_id", "days_from_baseline", "raw_file_identity",
    )
    if any(getattr(old, key) != getattr(new, key) for key in identity_fields):
        return False
    if any(entry.get(key) != value for key, value in raw_file_metadata(state.info.path).items()):
        return False
    if tuple(map(_cell_route, old.cells)) != tuple(map(_cell_route, new.cells)):
        return False
    if old.planning_state != EXPECTED_PLANNING_STATE_PLANNED:
        return False
    if new.marker_plan_identity is not None and new.marker_plan_identity != old.marker_plan_identity:
        return False
    if new.planned_recording_action == EXPECTED_RECORDING_ACTION_EXCLUDE:
        if old.planned_recording_action != EXPECTED_RECORDING_ACTION_EXCLUDE:
            return False
        manual = {"manual_participant_exclusion", "manual_recording_exclusion"}
        old_reasons = (old.no_output_decision or {}).get("evidence", {}).get("reason_codes", ())
        new_reasons = (new.no_output_decision or {}).get("evidence", {}).get("reason_codes", ())
        return manual.intersection(old_reasons) == manual.intersection(new_reasons)
    if old.planned_recording_action == EXPECTED_RECORDING_ACTION_EXCLUDE:
        return False
    excluded = exclusions["participant_conditions"].get(new.participant_id.casefold(), frozenset())
    excluded |= exclusions["recording_conditions"].get(new.processing_id.casefold(), frozenset())
    return all(
        (cell.condition_label.casefold() in excluded)
        == (cell.planned_cell_action == EXPECTED_CELL_ACTION_EXCLUDE_CONDITION)
        for cell in old.cells
    )


def _original_exports(
    recording: ExpectedRecordingPlan,
    entry: Mapping[str, Any],
    outcomes: Mapping[str, RecordingConditionCellOutcome],
) -> dict[str, str] | None:
    """Pin exactly the receipts that contributed to the previous reconciled cells."""
    receipts = entry.get("export_receipts", [])
    if not isinstance(receipts, list):
        return None
    by_condition = {}
    for receipt in receipts:
        if not isinstance(receipt, Mapping):
            return None
        label = receipt.get("condition_label")
        if not isinstance(label, str) or label in by_condition:
            return None
        by_condition[label] = receipt
    pins = {}
    for cell in recording.cells:
        outcome = outcomes.get(cell.cell_id)
        if (
            outcome is None or outcome.status == CELL_BLOCKED
            or outcome.expected_cell_fingerprint != cell.fingerprint
            or outcome.processing_id != recording.processing_id
            or outcome.participant_id != recording.participant_id
            or outcome.group_id != recording.group_id
            or outcome.condition_label != cell.condition_label
            or outcome.condition_code != cell.condition_code
        ):
            return None
        receipt = outcome.export_receipt
        if receipt is not None:
            if not isinstance(receipt.get("fingerprint"), str) or receipt != by_condition.get(cell.condition_label):
                return None
            pins[cell.condition_label] = receipt["fingerprint"]
    return pins


def _verified_history(ledger: Mapping):
    payload = ledger.get(EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY)
    if payload is None:
        return None
    previous = ExpectedRecordingConditionPlan.from_payload(payload)
    outcomes = load_recording_condition_outcomes(ledger)
    if outcomes is None:
        return None
    completed = (
        outcomes.expected_plan_fingerprint == previous.fingerprint
        and outcomes.expected_plan_run_id == previous.run_id
    )
    # An interruption can leave a frozen incremental plan alongside its parent's
    # outcomes. Only recordings pinned before that interruption remain eligible.
    if not completed and outcomes.expected_plan_fingerprint != previous.retained_from_plan:
        return None
    cells = {cell.cell_id: cell for cell in outcomes.cells}
    if len(cells) != len(outcomes.cells):
        return None
    return previous, outcomes.expected_plan_fingerprint, completed, cells


def unverified_completed_recordings(ledger: Mapping, states: list[ProcessingInputState]) -> set[str]:
    """Route incomplete native evidence back through this recording's own QC and worker."""
    entries = ledger.get("entries", {})
    candidates = {
        state.processing_id: state for state in states if state.status == "completed"
        and (
            entries[state.processing_id].get("recording_settings")
            or (EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY in ledger and entries[state.processing_id].get("export_receipts"))
        )
    }
    missing = set(candidates)
    if not missing:
        return missing
    try:
        history = _verified_history(ledger)
    except (ExpectedRecordingConditionPlanError, RecordingConditionOutcomeError):
        return missing
    if history is None:
        return missing
    previous, _parent_sha, completed, cells = history
    for row in previous.recordings:
        state = candidates.get(row.processing_id)
        if state is None or [cell.expected_workbook for cell in row.cells] != [str(path) for path in state.expected_outputs]:
            continue
        pins = _original_exports(row, entries[row.processing_id], cells)
        if pins is not None and (completed or previous.retained_export_fingerprints.get(row.processing_id) == pins):
            missing.discard(row.processing_id)
    return missing


def require_retained_studio_sources(processing_plan, prior_ledger, approvals, run_paths):
    """Recheck the ledger read for this freeze before accepting any skipped decision."""
    entries = (prior_ledger or {}).get("entries", {})
    for state in processing_plan.states:
        if not approvals and state.info.studio_order is None:
            continue
        if run_paths and state.info.path.resolve(strict=False) in run_paths:
            continue
        entry = entries.get(state.processing_id) if isinstance(entries, Mapping) else None
        if not entry_matches_studio_approval(approvals, state.info, entry if isinstance(entry, Mapping) else {}):
            raise ExpectedRecordingConditionPlanError(
                f"Prior processing evidence for {state.processing_id} differs from the approved Studio source. "
                "Run Processing again."
            )


def bind_retained_recordings(
    current: ExpectedRecordingConditionPlan,
    processing_plan: ProcessingPlan,
    prior_ledger: Mapping[str, Any],
    exclusions: Mapping[str, Any],
) -> ExpectedRecordingConditionPlan:
    entries = prior_ledger.get("entries")
    if not isinstance(entries, Mapping):
        return current
    history = _verified_history(prior_ledger)
    if history is None:
        return current
    previous, parent_sha, completed_parent, verified_cells = history
    if (
        previous.geometry_identity != current.geometry_identity
        or previous.protocol_fingerprint != current.protocol_fingerprint
        or previous.event_map != current.event_map
    ):
        return current
    previous_by_id = {row.processing_id: row for row in previous.recordings}
    retained = {}
    records = []
    for new, state in zip(current.recordings, processing_plan.states, strict=True):
        old = previous_by_id.get(new.processing_id)
        entry = entries.get(new.processing_id)
        if (
            state.should_run_incremental or old is None or not isinstance(entry, Mapping)
            or entry.get("status") != state.status
            or entry.get("processing_fingerprint_version") != current.processing_fingerprint_version
            or entry.get("processing_fingerprint") != (state.pre_qc_fingerprint or current.processing_fingerprint)
            or not _same_recording(old, new, state, entry, exclusions)
        ):
            records.append(new)
            continue
        pins = _original_exports(old, entry, verified_cells)
        if pins is None or (not completed_parent and pins != previous.retained_export_fingerprints.get(new.processing_id)):
            records.append(new)
            continue
        records.append(old)
        retained[new.processing_id] = pins
    if not retained:
        return current
    return replace(
        current, recordings=tuple(records), retained_export_fingerprints=retained,
        retained_from_plan=parent_sha,
    )
