"""Atomic registration freshness updates and read-only processing release guard.

The cumulative registration revision remains after processing. Compact enrollment
completion receipts survive later Single runs, whose expected plan contains only
the selected recording. Neither old per-file flags nor workbook presence proves
that a newly registered input has completed processing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile

REGISTRATION_STATE_KEY = "pending_raw_registration"
REGISTRATION_STATE_VERSION = 1
_REASON = "New raw recordings were registered. Run Processing before resuming post-processing."


class RawRegistrationPendingError(RuntimeError):
    """Registered additions have not been accounted for by current processing."""


def _read_manifest(root: Path) -> dict:
    try:
        value = json.loads((root / "project.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, ValueError) as exc:
        raise RawRegistrationPendingError("Cannot validate raw registration metadata.") from exc
    if not isinstance(value, dict):
        raise RawRegistrationPendingError("Project registration metadata must be an object.")
    return value


def _mapping(value: object) -> dict:
    return deepcopy(dict(value)) if isinstance(value, Mapping) else {}


def _fingerprint(processing_ids: Sequence[str]) -> str:
    payload = {"version": REGISTRATION_STATE_VERSION, "processing_ids": list(processing_ids)}
    return _payload_fingerprint(payload)


def _payload_fingerprint(payload: object) -> str:
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")).hexdigest()


def _registered_ids(manifest: Mapping) -> tuple[str, ...]:
    tools = manifest.get("tools")
    processing = tools.get("processing") if isinstance(tools, Mapping) else None
    state = processing.get(REGISTRATION_STATE_KEY) if isinstance(processing, Mapping) else None
    if state is None:
        return ()
    if (
        not isinstance(state, Mapping)
        or type(state.get("version")) is not int
        or state.get("version") != REGISTRATION_STATE_VERSION
    ):
        raise RawRegistrationPendingError("Raw registration receipt is invalid.")
    ids = state.get("processing_ids")
    if (
        not isinstance(ids, list) or not ids
        or any(not isinstance(item, str) or not item or item != item.strip() for item in ids)
        or ids != sorted(ids)
        or len({item.casefold() for item in ids}) != len(ids)
        or state.get("registration_fingerprint") != _fingerprint(ids)
    ):
        raise RawRegistrationPendingError("Raw registration identity is invalid.")
    return tuple(ids)


def registration_tool_updates(
    project_root: str | Path,
    added_processing_ids: Sequence[str],
    *, revised_cohort: bool = False,
) -> dict:
    """Return replacement tool namespaces; the append transaction owns the write."""
    from Main_App.processing.artifact_freshness import (
        ARTIFACT_FRESHNESS_SCHEMA_VERSION,
        HARMONIC_SELECTION_SUMMARY_ARTIFACT,
        SELECTION_DEPENDENT_ARTIFACTS,
        canonical_artifact_path,
    )

    root = Path(project_root).expanduser().resolve(strict=False)
    manifest = _read_manifest(root)
    if not manifest:
        raise ValueError("Raw registration requires an existing project manifest.")
    if isinstance(added_processing_ids, (str, bytes)) or (not added_processing_ids and not revised_cohort):
        raise ValueError("At least one new processing identity is required.")
    additions = list(added_processing_ids)
    if any(not isinstance(item, str) or not item or item != item.strip() for item in additions):
        raise ValueError("New processing identities must be nonblank canonical strings.")
    previous = _registered_ids(manifest)
    identities = additions if revised_cohort else [*previous, *additions]
    by_fold: dict[str, str] = {}
    for identity in identities:
        existing = by_fold.setdefault(identity.casefold(), identity)
        if existing != identity:
            raise ValueError("Processing identities differ only by case.")
    ids = sorted(by_fold.values())
    now = datetime.now(UTC).isoformat()
    tools = _mapping(manifest.get("tools"))
    processing = _mapping(tools.get("processing"))
    processing[REGISTRATION_STATE_KEY] = {
        "version": REGISTRATION_STATE_VERSION,
        "processing_ids": ids,
        "registration_fingerprint": _fingerprint(ids),
        "completed": {} if revised_cohort else _mapping(_mapping(processing.get(REGISTRATION_STATE_KEY)).get("completed")),
    }
    if revised_cohort and not ids:
        processing.pop(REGISTRATION_STATE_KEY)
    provenance = processing.get("full_fft_provenance")
    if isinstance(provenance, Mapping):
        processing["full_fft_provenance"] = {
            **deepcopy(dict(provenance)), "status": "stale",
            "stale_reason": _REASON, "stale_at": now,
        }
    qc = _mapping(tools.get("frequency_domain_qc"))
    qc.update(downstream_outputs_stale=True, stale_reason=_REASON, stale_at=now)
    stats = _mapping(tools.get("stats"))
    cache = stats.get("group_significant_harmonics_cache")
    if isinstance(cache, Mapping):
        stats["group_significant_harmonics_cache"] = {**deepcopy(dict(cache)), "entries": {}}
    post = _mapping(tools.get("post_processing"))
    registry = _mapping(post.get("artifact_freshness"))
    artifacts = _mapping(registry.get("artifacts"))
    for artifact_id in (HARMONIC_SELECTION_SUMMARY_ARTIFACT, *SELECTION_DEPENDENT_ARTIFACTS):
        record = _mapping(artifacts.get(artifact_id))
        record.update(
            status="stale",
            path=record.get("path") or canonical_artifact_path(root, artifact_id).relative_to(root).as_posix(),
            built_from_selection_fingerprint=(
                record.get("built_from_selection_fingerprint") or registry.get("selection_fingerprint")
            ),
            required_selection_fingerprint=None,
            updated_at=now, reason=_REASON, last_error="",
            archives=record.get("archives", []),
        )
        artifacts[artifact_id] = record
    registry.update(schema_version=ARTIFACT_FRESHNESS_SCHEMA_VERSION, updated_at=now, artifacts=artifacts)
    post["artifact_freshness"] = registry
    return {"processing": processing, "frequency_domain_qc": qc, "stats": stats, "post_processing": post}


def _canonical_identities(root: Path, manifest: Mapping) -> dict[str, dict]:
    from Main_App.projects import project_recording_context_from_manifest

    context = project_recording_context_from_manifest(root, manifest)
    participants = {row.participant_id: row for row in context.participants}
    identities = {}
    if context.is_repeated_session:
        for recording in context.recordings:
            session = context.session(recording.session_id)
            identities[recording.recording_id] = {
                "processing_id": recording.recording_id,
                "participant_id": recording.participant_id,
                "group_id": participants[recording.participant_id].group_id,
                "recording_id": recording.recording_id, "session_id": recording.session_id,
                "session_label": session.label, "visit_index": recording.visit_index,
                "source_id": recording.source_id, "days_from_baseline": recording.days_from_baseline,
                "raw_file": str(recording.raw_file),
            }
    else:
        for participant in context.participants:
            identities[participant.participant_id] = {
                "processing_id": participant.participant_id, "participant_id": participant.participant_id,
                "group_id": participant.group_id, "recording_id": None, "session_id": None,
                "session_label": None, "visit_index": None, "source_id": None, "days_from_baseline": None,
                "raw_file": str(participant.raw_file) if participant.raw_file is not None else None,
            }
    return identities


def _planned_identity(recording: object) -> dict:
    return {
        **{key: getattr(recording, key) for key in (
            "processing_id", "participant_id", "group_id", "recording_id", "session_id",
            "session_label", "visit_index", "source_id", "days_from_baseline",
        )},
        "raw_file": str(Path(recording.raw_file_identity["raw_file"]).resolve(strict=False)),
    }


def _canonical_identity_fingerprint(root: Path, identity: Mapping) -> str:
    portable = dict(identity)
    raw_file = identity.get("raw_file")
    if raw_file is not None:
        path = Path(raw_file)
        try:
            portable["raw_file"] = {"project_relative": path.relative_to(root).as_posix()}
        except ValueError:
            portable["raw_file"] = {"external": path.as_posix()}
    return _payload_fingerprint(portable)


def _studio_reviews(manifest: Mapping) -> dict[str, Mapping]:
    from Main_App.projects.studio_cohort import selected_recording_visits

    selected = selected_recording_visits(manifest)
    if not selected:
        return {}
    visits = manifest["tools"]["studio_cohort"]["visits"]
    return {identity: visits[key] for identity, key in selected.items()}


def _matches_studio_review(
    visit: Mapping, entry: Mapping, *, excluded: bool, planned_raw: Mapping | None = None,
) -> bool:
    """Compare the approved visit with frozen processing evidence, even offline."""
    from Main_App.processing.processing_ledger import excluded_before_source_admission
    from Main_App.projects.studio_recording_identity import (
        approved_bdf_revision, matches_bdf_revision, require_studio_source_hashes,
    )

    if not isinstance(entry, Mapping):
        return False
    raw = entry if planned_raw is None else planned_raw
    # Only existing releases can predate the visit evidence. Compare any
    # available recording evidence without requiring new fields retroactively.
    legacy = planned_raw is None and "condition_start_codes" not in visit and "studio_visit_sha256" not in entry
    if not legacy or ("file_identity" in visit and "raw_size" in raw and "raw_mtime_ns" in raw):
        if visit.get("file_identity") != [raw.get("raw_size"), raw.get("raw_mtime_ns")]:
            return False
    if excluded_before_source_admission(entry):
        return excluded
    if not legacy and (not visit.get("evidence_sha256") or entry.get("studio_visit_sha256") != visit["evidence_sha256"]):
        return False
    if not isinstance(raw.get("raw_file"), str):
        return legacy and "raw_file" not in raw
    if Path(raw["raw_file"]).suffix.lower() == ".bdf":
        if legacy and ("bdf_change_identity" not in visit or "source_revision" not in entry):
            return True
        return matches_bdf_revision(approved_bdf_revision(visit), entry.get("source_revision"))
    if legacy and ("source_sha256_by_file" not in visit or "source_sha256_by_file" not in entry):
        return True
    return entry.get("source_sha256_by_file") == require_studio_source_hashes(visit.get("source_sha256_by_file"))


def _pending_ids(root: Path, manifest: Mapping) -> tuple[str, ...]:
    ids = _registered_ids(manifest)
    if not ids:
        return ()
    completed = manifest["tools"]["processing"][REGISTRATION_STATE_KEY].get("completed", {})
    if not isinstance(completed, Mapping) or not completed:
        return ids
    identities = _canonical_identities(root, manifest)
    reviews = _studio_reviews(manifest)
    pending = []
    for identity in ids:
        saved = completed.get(identity)
        if not isinstance(saved, Mapping):
            pending.append(identity)
            continue
        receipt = dict(saved)
        saved_fingerprint = receipt.pop("fingerprint", None)
        review = reviews.get(identity)
        # A completed historical release can predate both visit-order fields.
        if review is not None and ("condition_start_codes" in review or "studio_review" in receipt):
            if receipt.get("studio_review") != _payload_fingerprint(review):
                pending.append(identity)
                continue
        valid = (
            type(receipt.get("version")) is int and receipt.get("version") == 1
            and receipt.get("processing_id") == identity
            and identity in identities
            and receipt.get("canonical_identity_fingerprint") == _canonical_identity_fingerprint(root, identities[identity])
            and all(isinstance(receipt.get(key), str) and receipt[key] for key in (
                "expected_plan_run_id", "expected_plan_fingerprint", "expected_recording_fingerprint",
                "outcomes_fingerprint", "completed_at",
            ))
            and saved_fingerprint == _payload_fingerprint(receipt)
        )
        if not valid:
            pending.append(identity)
    return tuple(pending)


def require_studio_scope(manifest: Mapping, outcomes, *, partial: bool = False, ledger: Mapping | None = None) -> None:
    """A Single run can enroll part of the roster, never a deferred recording."""
    cohort = (manifest.get("tools") or {}).get("studio_cohort")
    if cohort is None:
        return
    reviews = _studio_reviews(manifest)
    selected = reviews.keys()
    processed = {cell.processing_id for cell in outcomes.cells}
    if (processed - selected or (not partial and processed != selected)
            or outcomes.expected_plan_run_id == cohort.get("previous_processing_run")):
        raise RawRegistrationPendingError("Run Batch Processing for the current reviewed Studio cohort.")
    if ledger is None:
        return
    from Main_App.processing.recording_condition_outcomes import CELL_EXCLUDED

    entries = ledger.get("entries")
    admitted = {cell.processing_id for cell in outcomes.cells if cell.status != CELL_EXCLUDED}
    for identity in processed:
        review = reviews[identity]
        entry = entries.get(identity, {}) if isinstance(entries, Mapping) else {}
        if not _matches_studio_review(review, entry, excluded=identity not in admitted):
            raise RawRegistrationPendingError(f"The reviewed Studio visit or EEG differs from processing for {identity}.")


def require_registered_raw_processing_complete(
    project_root: str | Path,
    *,
    manifest: Mapping | None = None,
    ledger: Mapping | None = None,
    outcome_ledger: object | None = None,
) -> Mapping:
    """Return the checked manifest once processing accounts for every addition.

    No receipt means no behavior change for existing projects. This guard does
    not require raw files to remain mounted after processing; canonical source
    paths and the plan's validated raw identity remain the processing evidence.
    """
    root = Path(project_root).expanduser().resolve(strict=False)
    current_manifest = _read_manifest(root) if manifest is None else manifest
    ids = _pending_ids(root, current_manifest)
    if ids:
        _validate_accounting(root, current_manifest, ids, ledger=ledger, outcome_ledger=outcome_ledger)
    elif outcome_ledger is not None:
        require_studio_scope(current_manifest, outcome_ledger, ledger=ledger)
    return current_manifest


def _validate_accounting(
    root: Path, manifest: Mapping, ids: Sequence[str], *, ledger: Mapping | None,
    outcome_ledger: object | None, require_all: bool = True,
):
    from Main_App.processing.expected_processing_ledger import (
        EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY,
        ExpectedRecordingConditionPlan,
    )
    from Main_App.processing.processing_ledger import load_ledger
    from Main_App.processing.recording_condition_outcomes import (
        load_recording_condition_outcomes,
        reconcile_recording_condition_outputs,
        require_pre_review_readiness,
    )
    from Main_App.projects.frequency_protocol import normalize_frequency_protocol

    try:
        state = load_ledger(root) if ledger is None else ledger
        plan = ExpectedRecordingConditionPlan.from_payload(state.get(EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY))
        outcomes = load_recording_condition_outcomes(state)
        if outcomes is None or (
            outcomes.expected_plan_run_id != plan.run_id
            or outcomes.expected_plan_fingerprint != plan.fingerprint
        ):
            raise RawRegistrationPendingError("The current plan and outcomes do not belong to the same processing run.")
        if outcome_ledger is not None and outcomes != outcome_ledger:
            raise RawRegistrationPendingError("The supplied outcomes are stale; reload the current processing run.")
        require_studio_scope(manifest, outcomes, partial=not require_all)
        by_id = {recording.processing_id: recording for recording in plan.recordings}
        missing = [identity for identity in ids if identity not in by_id]
        if missing and require_all:
            raise RawRegistrationPendingError(f"Added recordings are absent from the processing plan: {', '.join(missing)}.")
        marked = tuple(by_id[identity] for identity in ids if identity in by_id)
        if not marked:
            return plan, outcomes, marked
        identities = _canonical_identities(root, manifest)
        reviews = _studio_reviews(manifest)
        entries = state.get("entries")
        for recording in marked:
            if identities.get(recording.processing_id) != _planned_identity(recording):
                raise RawRegistrationPendingError("Registered participant/group/session/raw source identity differs from the processing plan.")
            review = reviews.get(recording.processing_id)
            if review is not None and (
                not isinstance(entries, Mapping) or not _matches_studio_review(
                    review, entries.get(recording.processing_id, {}), planned_raw=recording.raw_file_identity,
                    excluded=all(cell.no_output_decision is not None for cell in recording.cells),
                )
            ):
                raise RawRegistrationPendingError(
                    f"The reviewed Studio visit or EEG differs from processing for {recording.processing_id}."
                )
        event_map = manifest.get("event_map")
        if not isinstance(event_map, Mapping) or dict(plan.event_map) != dict(event_map):
            raise RawRegistrationPendingError("The processing plan does not cover the current project conditions.")
        protocol = normalize_frequency_protocol(manifest.get("frequency_protocol"))
        if protocol.fingerprint != plan.protocol_fingerprint:
            raise RawRegistrationPendingError("The processing plan uses a different project frequency protocol.")
        expected_cells = {cell.cell_id: cell for recording in plan.recordings for cell in recording.cells}
        saved_cells = {cell.cell_id: cell for cell in outcomes.cells}
        if len(saved_cells) != len(outcomes.cells) or set(saved_cells) != set(expected_cells):
            raise RawRegistrationPendingError("The current outcomes do not account for the complete expected condition matrix.")
        for cell_id, cell in expected_cells.items():
            if saved_cells[cell_id].expected_cell_fingerprint != cell.fingerprint:
                raise RawRegistrationPendingError("The current condition outcomes do not match the processing plan.")
        for recording in marked:
            expected_map = dict(plan.event_map)
            if protocol.condition_trigger_maps is not None:
                from Main_App.projects.condition_trigger_maps import resolve_recording_event_schema
                expected_map = resolve_recording_event_schema(protocol, recording.processing_id).event_map
            if {(cell.condition_label, cell.condition_code) for cell in recording.cells} != set(expected_map.items()):
                raise RawRegistrationPendingError("An added recording has an incomplete expected condition matrix.")
        marked_cells = tuple(saved_cells[cell.cell_id] for recording in marked for cell in recording.cells)
        receipts = [cell.export_receipt for cell in marked_cells if cell.export_receipt is not None]
        # This is enrollment accounting, not a replacement for artifact release.
        # Normal source/release gates retain the complete workbook/companion checks.
        retained = {
            row.processing_id: plan.retained_export_fingerprints[row.processing_id]
            for row in marked if row.processing_id in plan.retained_export_fingerprints
        }
        marked_plan = replace(
            plan, recordings=marked, retained_export_fingerprints=retained,
            retained_from_plan=plan.retained_from_plan if retained else None,
        )
        reconciled = reconcile_recording_condition_outputs(marked_plan, receipts, validate_artifacts=False)
        if reconciled.cells != marked_cells:
            raise RawRegistrationPendingError("Added recording outcomes no longer match their processing evidence.")
        require_pre_review_readiness(reconciled)
        return plan, outcomes, marked
    except (KeyError, TypeError, ValueError, RuntimeError, OSError) as exc:
        raise RawRegistrationPendingError(f"{_REASON} {exc}") from exc


def record_registered_raw_processing_completion(
    project_root: str | Path, *, outcome_ledger: object | None = None,
) -> tuple[str, ...]:
    """Persist validated enrollment before review; partial Single runs accumulate.

    This does not release scientific outputs. Missing registered inputs remain
    pending, and the caller must still run the enrollment and normal review gates.
    """
    from Main_App.processing.processing_ledger import ledger_path, load_ledger

    root = Path(project_root).expanduser().resolve(strict=False)
    manifest_path = root / "project.json"
    try:
        before = manifest_path.read_bytes()
    except FileNotFoundError:
        return ()
    manifest = json.loads(before)
    if not isinstance(manifest, Mapping):
        raise RawRegistrationPendingError("Project registration metadata must be an object.")
    ids = _pending_ids(root, manifest)
    if not ids:
        return ()
    processing_path = ledger_path(root)
    ledger_before = processing_path.read_bytes() if processing_path.exists() else None
    plan, outcomes, marked = _validate_accounting(
        root, manifest, ids, ledger=load_ledger(root), outcome_ledger=outcome_ledger, require_all=False,
    )
    if not marked:
        return ()
    state = manifest["tools"]["processing"][REGISTRATION_STATE_KEY]
    completed = _mapping(state.get("completed"))
    reviews = _studio_reviews(manifest)
    for recording in marked:
        receipt = {
            "version": 1, "processing_id": recording.processing_id,
            "canonical_identity_fingerprint": _canonical_identity_fingerprint(root, _planned_identity(recording)),
            "expected_plan_run_id": plan.run_id, "expected_plan_fingerprint": plan.fingerprint,
            "expected_recording_fingerprint": recording.fingerprint,
            "outcomes_fingerprint": _payload_fingerprint([
                cell.fingerprint for cell in outcomes.cells if cell.processing_id == recording.processing_id
            ]),
            "completed_at": datetime.now(UTC).isoformat(),
        }
        if recording.processing_id in reviews:
            receipt["studio_review"] = _payload_fingerprint(reviews[recording.processing_id])
        completed[recording.processing_id] = {**receipt, "fingerprint": _payload_fingerprint(receipt)}
    state["completed"] = completed
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=".raw-registration-", suffix=".tmp", dir=root, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(manifest, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        if manifest_path.read_bytes() != before or (
            (processing_path.read_bytes() if processing_path.exists() else None) != ledger_before
        ):
            raise RawRegistrationPendingError("Project or processing state changed while recording enrollment. Reload the project.")
        os.replace(temporary, manifest_path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return tuple(recording.processing_id for recording in marked)


__all__ = [
    "REGISTRATION_STATE_KEY", "REGISTRATION_STATE_VERSION", "RawRegistrationPendingError",
    "registration_tool_updates", "require_registered_raw_processing_complete",
    "record_registered_raw_processing_completion", "require_studio_scope",
]
