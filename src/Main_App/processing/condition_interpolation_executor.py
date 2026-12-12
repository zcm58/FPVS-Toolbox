"""Resume accepted condition repairs through the normal, process-based runner."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime
import json
from pathlib import Path
from queue import SimpleQueue

import psutil

from Main_App.processing.condition_interpolation_state import (
    ConditionInterpolationPendingError, artifact_identity, atomic_json,
    completion_is_current, load_condition_interpolation_state, request_fingerprint,
    save_condition_interpolation_state, active_condition_requests,
    reconcile_condition_interpolation_sources,
    project_processing_identity,
)
from Main_App.io.recording_sources import recording_revision
from Main_App.processing.pipeline_plan import PREPARED_RAW_QC_BY_FILE
from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY, studio_source_approval


SNAPSHOT_VERSION = "condition_interpolation_run_snapshot_v1"


class ConditionInterpolationProcessingRequired(ConditionInterpolationPendingError):
    """A normal Processing run is needed to refresh the reviewed run snapshot."""


def _snapshot_path(root: Path) -> Path:
    return root / ".fpvs_processing" / "condition_interpolation_run.json"


def _json_value(value):
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if callable(getattr(value, "to_manifest", None)):
        return _json_value(value.to_manifest())
    if callable(getattr(value, "item", None)):
        return value.item()
    return value


def build_condition_interpolation_run_snapshot(settings, event_map, plan, save_folder) -> dict:
    """Capture plain reviewed run inputs without doing GUI-thread file I/O."""
    records = []
    run_paths = set(plan.run_files)
    for state in plan.states:
        info = _json_value(asdict(state.info))
        record = {
            "info": info, "processing_id": state.processing_id,
            "expected_outputs": [str(path) for path in state.expected_outputs],
        }
        if state.info.path not in run_paths:
            review = plan.recording_settings.get(state.processing_id, {}).get("review")
            if review:
                record["retained_review"] = dict(review)
        records.append(record)
    return {
        "version": SNAPSHOT_VERSION,
        "settings": _json_value({key: value for key, value in settings.items() if key != PREPARED_RAW_QC_BY_FILE}),
        "event_map": dict(event_map),
        "processing_fingerprint": plan.fingerprint,
        "save_folder": str(save_folder), "records": records,
    }


def persist_condition_interpolation_run_snapshot(project_root, snapshot) -> None:
    """Publish reviewed marker plans from the background runner, before processing."""
    root = Path(project_root).resolve()
    payload = deepcopy(snapshot)
    payload["project_root"] = str(root)
    payload["project_processing_identity"] = project_processing_identity(root)
    payload["save_folder"] = str(Path(payload["save_folder"]).resolve())
    previous_settings = {}
    if any(record.get("retained_review") for record in payload["records"]):
        from Main_App.processing.recording_settings_receipt import restore_retained_reviews

        try:
            previous = json.loads(_snapshot_path(root).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
        if isinstance(previous, Mapping) and previous.get("version") == SNAPSHOT_VERSION and previous.get("project_root") == str(root):
            previous_settings = previous.get("settings", {})
    for record in payload["records"]:
        source = Path(record["info"]["path"]).resolve()
        stat = source.stat()
        record["source_revision"] = recording_revision(source)
        record["raw_file_identity"] = {
            "raw_file": str(source), "raw_size": stat.st_size, "raw_mtime_ns": stat.st_mtime_ns,
        }
        if record.get("retained_review"):
            missing = restore_retained_reviews(
                payload["settings"], previous_settings if isinstance(previous_settings, Mapping) else {}, record,
            )
            if missing:
                record["missing_retained_review_inputs"] = missing
    # Fail before publishing if any transient value cannot be stored losslessly.
    json.dumps(payload, allow_nan=False)
    atomic_json(_snapshot_path(root), payload)


def _load_snapshot(root: Path) -> dict:
    try:
        snapshot = json.loads(_snapshot_path(root).read_text(encoding="utf-8"))
        if snapshot.get("version") != SNAPSHOT_VERSION or snapshot.get("project_root") != str(root):
            raise ValueError("snapshot identity mismatch")
        if snapshot.get("project_processing_identity") != project_processing_identity(root):
            raise ValueError("processing settings changed")
        return snapshot
    except (OSError, ValueError, TypeError) as exc:
        raise ConditionInterpolationProcessingRequired(
            "Accepted condition repairs are waiting for their reviewed processing inputs. "
            "Run Processing again; the saved repairs will be applied automatically."
        ) from exc


def _validation_workers(root: Path, snapshot: dict | None, expected) -> int:
    """Use only a reviewed snapshot's still-bound project worker ceiling."""
    if snapshot is None or snapshot.get("processing_fingerprint") != expected.processing_fingerprint:
        return 1
    try:
        path = root / "project.json"
        before = path.read_bytes()
        if snapshot.get("project_processing_identity") != project_processing_identity(root):
            return 1
        if path.read_bytes() != before:
            return 1
        manifest = json.loads(before)
        from Main_App.projects.preprocessing_settings import normalize_preprocessing_settings
        from Main_App.workers.cell_validation_pool import _usable_cpus
        from Main_App.workers.mp_env import compute_dynamic_worker_ceiling

        preprocessing = normalize_preprocessing_settings(manifest.get("preprocessing") or {})
        desired = preprocessing.get("max_parallel_workers_override", 0)
        if desired <= 0:
            desired = (manifest.get("options") or {}).get("max_workers")
            if desired is not None:
                if isinstance(desired, bool) or int(desired) != float(desired) or int(desired) <= 0:
                    return 1
                desired = int(desired)
        return compute_dynamic_worker_ceiling(desired, cpu_count=_usable_cpus())
    except (AttributeError, MemoryError, OSError, OverflowError, RuntimeError, TypeError, ValueError, psutil.Error):
        return 1


def _run_recording(root, snapshot, record, requests, *, log_func):
    from Main_App.workers.process_runner import RunParams, run_project_parallel

    settings = deepcopy(snapshot["settings"])
    identity = record["processing_id"]
    if record.get("missing_retained_review_inputs"):
        raise ConditionInterpolationProcessingRequired(
            f"Original reviewed inputs for {identity} could not be verified. Reprocess this recording before repairing its conditions."
        )
    info = record["info"]
    source = str(Path(info["path"]).resolve())
    settings["condition_electrode_interpolation_requests"] = requests
    requested = next(value for key, value in requests.items() if key.casefold() == identity.casefold())
    settings["_fpvs_export_only_conditions"] = list(requested)
    for field, key in (
        ("subject_id", "participant_id"), ("recording_id", "recording_id"),
        ("session_id", "session_id"), ("session_label", "session_label"),
        ("visit_index", "visit_index"), ("days_from_baseline", "days_from_baseline"),
        ("group", "group_id"),
    ):
        if info.get(field) is not None:
            settings.setdefault(f"_fpvs_{key}_by_file", {})[source] = info[field]
    settings.setdefault("_fpvs_output_stem_by_file", {})[source] = info.get("recording_id") or info["subject_id"]
    queue = SimpleQueue()
    summary = run_project_parallel(RunParams(
        project_root=root, data_files=[Path(source)], settings=settings,
        event_map=snapshot["event_map"], save_folder=Path(snapshot["save_folder"]), max_workers=1,
    ), progress_queue=queue)
    controller_error = str(summary.get("controller_error") or "")
    if controller_error or summary["status"] != "success":
        detail = controller_error or next(
            (str(error["error"]) for error in summary.get("errors", []) if error.get("error")),
            f"processing ended with status {summary['status']}",
        )
        raise ConditionInterpolationPendingError(f"Condition repair failed for {identity}: {detail}")
    results = []
    while not queue.empty():
        message = queue.get()
        if isinstance(message, dict) and isinstance(message.get("result"), dict):
            results.append(message["result"])
    if len(results) != 1 or results[0].get("status") not in {"ok", "success"}:
        detail = next((str(result.get("error")) for result in results if result.get("error")), "processing did not return one successful recording")
        raise ConditionInterpolationPendingError(f"Condition repair failed for {identity}: {detail}")
    log_func(f"Condition-electrode repair processed {identity}.")
    return results[0]


def execute_pending_condition_interpolations(project_root, *, log_func=None) -> bool:
    """Repair pending recordings, validate receipts, then allow QC to recompute."""
    root = Path(project_root).resolve()
    log = log_func or (lambda _message: None)
    state = load_condition_interpolation_state(root)
    if not state["requests"]:
        return False
    _requests, retired = reconcile_condition_interpolation_sources(root)
    if retired:
        for message in retired:
            log(message)
        raise ConditionInterpolationProcessingRequired(
            "A source recording changed; its previous condition repairs were retired. Run Processing again."
        )
    state = load_condition_interpolation_state(root)
    baseline = deepcopy(state)
    from Main_App.io.result_manifest import result_manifest_path
    from Main_App.processing.processing_ledger import load_ledger, save_ledger
    from Main_App.processing.expected_processing_ledger import (
        load_expected_recording_condition_plan, save_expected_recording_condition_plan,
    )
    from Main_App.processing.recording_condition_outcomes import (
        reconcile_recording_condition_outputs, require_pre_review_readiness,
        RECORDING_CONDITION_OUTCOME_LEDGER_KEY,
        RecordingConditionOutcomeError,
    )

    needed = [identity for identity in state["requests"]
              if identity in state["pending"] or not completion_is_current(root, identity, state)]
    if not needed:
        return False
    expected = load_expected_recording_condition_plan(root)
    adopted = False
    # A full normal Processing run may already have applied these requests.
    # Accept its current reconciled receipts instead of processing it twice.
    if expected is not None:
        try:
            adoption_snapshot = _load_snapshot(root)
        except ConditionInterpolationProcessingRequired:
            adoption_snapshot = None
        adoption_workers = _validation_workers(root, adoption_snapshot, expected)
        ledger = load_ledger(root)
        payload = ledger.get(RECORDING_CONDITION_OUTCOME_LEDGER_KEY, {})
        try:
            all_receipts = [cell["export_receipt"] for cell in payload.get("cells", []) if cell.get("export_receipt")]
            require_pre_review_readiness(reconcile_recording_condition_outputs(
                expected, all_receipts,
                **({"validation_workers": adoption_workers} if adoption_workers > 1 else {}),
            ))
            adoption_ready = payload.get("reconciliation_status") == "complete"
        except RecordingConditionOutcomeError:
            adoption_ready = False
        for identity in list(needed):
            active = active_condition_requests(expected, identity, state["requests"][identity])
            receipts = [cell.get("export_receipt", {}) for cell in payload.get("cells", [])
                        if str(cell.get("processing_id") or "").casefold() == identity.casefold()
                        and cell.get("condition_label") in active]
            # Snapshot verification also prevents adopting old receipts after
            # project filter/protocol changes that have not been processed yet.
            try:
                reviewed = _load_snapshot(root)
                entry = next((row for key, row in ledger.get("entries", {}).items()
                              if key.casefold() == identity.casefold()), {})
                snapshot_current = _repair_source_matches(reviewed, state["source_identities"].get(identity, {}), entry)
            except ConditionInterpolationProcessingRequired:
                snapshot_current = False
            if adoption_ready and snapshot_current and _receipts_match_requests(
                receipts, active, expected,
            ):
                try:
                    _complete_receipts(root, identity, state, expected, receipts, entry)
                except (KeyError, OSError, TypeError, ValueError):
                    continue
                save_condition_interpolation_state(root, state, expected_state=baseline)
                baseline = deepcopy(state)
                needed.remove(identity)
                adopted = True
    if not needed:
        return adopted
    snapshot = _load_snapshot(root)
    if expected is None or expected.processing_fingerprint != snapshot["processing_fingerprint"]:
        raise ConditionInterpolationProcessingRequired("Processing settings changed. Run Processing again before applying condition repairs.")
    records = {row["processing_id"].casefold(): row for row in snapshot["records"]}
    save_folder = Path(snapshot["save_folder"]).resolve()
    if save_folder == root or root not in save_folder.parents:
        raise ConditionInterpolationPendingError("The repair output folder must remain inside this project.")
    for identity in needed:
        record = records.get(identity.casefold())
        if record is None:
            raise ConditionInterpolationProcessingRequired(f"No reviewed processing input is saved for {identity}. Run Processing again.")
        raw = record["raw_file_identity"]
        source = state["source_identities"].get(identity, {})
        entry = ledger.get("entries", {}).get(record["processing_id"], {})
        if not _repair_source_matches(snapshot, source, entry) or (
            source.get("source_sha256_by_file") is not None
            and Path(record["info"]["path"]).resolve() != Path(source["raw_file"]).resolve()
        ):
            raise ConditionInterpolationProcessingRequired(
                f"The reviewed inputs for {identity} differ from its approved Studio source. Run Processing again."
            )
        stat = Path(raw["raw_file"]).stat()
        revision = recording_revision(Path(raw["raw_file"]))
        if (stat.st_size != raw["raw_size"] or stat.st_mtime_ns != raw["raw_mtime_ns"]
                or any("source_revision" in evidence and evidence["source_revision"] != revision
                       for evidence in (record, entry))):
            raise ConditionInterpolationProcessingRequired(f"The source recording changed for {identity}. Run Processing again.")
    # Persist intent before any output changes. Errors/cancellation leave it pending.
    for identity in needed:
        state["pending"].setdefault(identity, {"request_fingerprint": request_fingerprint(state["requests"][identity])})
    save_condition_interpolation_state(root, state, expected_state=baseline)
    baseline = deepcopy(state)
    for identity in needed:
        active = active_condition_requests(expected, identity, state["requests"][identity])
        conditions = set(active)
        recording = next((row for row in expected.recordings if row.processing_id.casefold() == identity.casefold()), None)
        if recording is None or not conditions <= {cell.condition_label for cell in recording.cells}:
            raise ConditionInterpolationPendingError(f"Repair conditions do not match the reviewed marker plan for {identity}.")
        updated_recording = replace(recording, cells=tuple(
            replace(cell, expected_workbook=str(result_manifest_path(cell.expected_workbook)))
            if cell.condition_label in conditions else cell for cell in recording.cells
        ))
        retained = dict(expected.retained_export_fingerprints)
        if recording.processing_id in retained:
            # Repaired conditions require a new receipt from this run. Other
            # conditions retain their original, independently verified exports.
            retained[recording.processing_id] = {
                label: digest for label, digest in retained[recording.processing_id].items()
                if label not in conditions
            }
        expected = replace(
            expected,
            recordings=tuple(updated_recording if row is recording else row for row in expected.recordings),
            retained_export_fingerprints=retained,
        )
        save_expected_recording_condition_plan(root, expected)
        snapshot["settings"]["_fpvs_expected_plan_run_id"] = expected.run_id
        snapshot["settings"]["_fpvs_processing_fingerprint"] = expected.processing_fingerprint
        snapshot["settings"]["_fpvs_processing_fingerprint_version"] = expected.processing_fingerprint_version
        log(f"Applying condition-electrode repairs for {identity}: {', '.join(sorted(conditions))}…")
        if not active:
            raise ConditionInterpolationPendingError("Run Processing again to reconcile the explicit recording-condition exclusions.")
        result = _run_recording(root, snapshot, records[identity.casefold()], {identity: active}, log_func=log)
        if not _repair_source_matches(snapshot, state["source_identities"].get(identity, {}), result):
            raise ConditionInterpolationProcessingRequired(
                f"The repair did not attest the approved Studio recording for {identity}. Run Processing again."
            )
        receipts = result.get("export_receipts") or result.get("audit", {}).get("export_receipts") or []
        if not _receipts_match_requests(receipts, active, expected):
            raise ConditionInterpolationPendingError(f"Not every requested condition was exported for {identity}.")
        ledger = load_ledger(root)
        original_outcomes = ledger.get(RECORDING_CONDITION_OUTCOME_LEDGER_KEY, {}).get("cells", [])
        merged = [cell["export_receipt"] for cell in original_outcomes
                  if cell.get("export_receipt") and not (
                      str(cell.get("processing_id") or "").casefold() == identity.casefold()
                      and cell.get("condition_label") in conditions)]
        merged.extend(receipts)
        validation_workers = _validation_workers(root, snapshot, expected)
        outcomes = reconcile_recording_condition_outputs(
            expected, merged,
            **({"validation_workers": validation_workers} if validation_workers > 1 else {}),
        )
        require_pre_review_readiness(outcomes)
        entry = ledger["entries"][recording.processing_id]
        entry["export_receipts"] = [row for row in merged if str(
            row.get("recording_id") or row.get("processing_id") or row.get("participant_id") or ""
        ).casefold() == identity.casefold()]
        entry["expected_outputs"] = [cell.expected_workbook for cell in updated_recording.cells]
        entry["condition_electrode_interpolation"] = result.get("condition_electrode_interpolation", {})
        _refresh_analysis_windows(entry, result.get("audit") or {}, updated_recording, conditions)
        for key in ("source_derivative_status", "source_derivative_manifest", "source_derivative_outputs", "source_derivative_warning"):
            if key in result:
                entry[key] = result[key]
        ledger[RECORDING_CONDITION_OUTCOME_LEDGER_KEY] = {**outcomes.to_payload(), "reconciliation_status": "complete"}
        save_ledger(root, ledger)
        _complete_receipts(root, identity, state, expected, receipts,
                           records[identity.casefold()]["raw_file_identity"])
        save_condition_interpolation_state(root, state, expected_state=baseline)
        baseline = deepcopy(state)
    return True


def _refresh_analysis_windows(entry, audit, recording, repaired) -> None:
    """Keep window evidence from the same export as each recording-condition result."""
    from Main_App.processing.expected_processing_ledger import EXPECTED_CELL_ACTION_PROCESS

    key = "analysis_window_diagnostics"
    # A focused worker may measure every condition. Only trust its rows for
    # newly exported conditions, even when a previously measured run is absent.
    indexed = {}
    for source, fresh in ((entry, False), (audit, True)):
        for row in source.get(key) or ():
            if not isinstance(row, Mapping):
                continue
            label, run = row.get("condition"), row.get("run")
            if isinstance(label, str) and type(run) is int and (label in repaired) == fresh:
                indexed[label, run] = row

    rows = []
    for cell in recording.cells:
        if cell.planned_cell_action != EXPECTED_CELL_ACTION_PROCESS:
            continue
        for occurrence in cell.occurrences:
            if occurrence.plans_workbook_contribution:
                row = indexed.get((cell.condition_label, occurrence.repetition_index + 1))
                if row is not None:
                    rows.append(row)
    if rows:
        entry[key] = rows
    else:
        entry.pop(key, None)


def _repair_source_matches(snapshot, source, evidence) -> bool:
    approved = source.get("source_sha256_by_file")
    if not source.get("raw_file"):
        return False
    saved = studio_source_approval(snapshot["settings"].get(STUDIO_SOURCE_APPROVALS_KEY), source["raw_file"])
    return saved == approved and (approved is None or evidence.get("source_sha256_by_file") == approved)


def _receipts_match_requests(receipts, requests, expected) -> bool:
    from Main_App.processing.condition_electrode_interpolation import CONDITION_INTERPOLATION_VERSION
    if len(receipts) != len(requests) or {row.get("condition_label") for row in receipts} != set(requests):
        return False
    for receipt in receipts:
        proof = receipt.get("condition_electrode_interpolation") or {}
        if (receipt.get("status") != "written" or receipt.get("run_id") != expected.run_id
                or receipt.get("processing_fingerprint") != expected.processing_fingerprint
                or proof.get("status") != "completed"
                or proof.get("version") != CONDITION_INTERPOLATION_VERSION
                or set(proof.get("requested_channels", [])) != set(requests[receipt["condition_label"]])
                or not proof.get("spans")):
            return False
    return True


def _complete_receipts(root, identity, state, expected, receipts, raw):
    from Main_App.io.condition_data import condition_companion_identity
    from Main_App.io.spectral_data import spectral_companion_identity

    raw_path = Path(raw["raw_file"])
    stat = raw_path.stat()
    if stat.st_size != raw["raw_size"] or stat.st_mtime_ns != raw["raw_mtime_ns"]:
        raise ValueError("Raw recording no longer matches the completed repair.")
    state["completed"][identity] = {
        "request_fingerprint": request_fingerprint(state["requests"][identity]),
        "processing_fingerprint": expected.processing_fingerprint,
        "project_processing_identity": project_processing_identity(root),
        "raw_file_identity": {key: raw[key] for key in ("raw_file", "raw_size", "raw_mtime_ns")},
        "completed_at": datetime.now(UTC).isoformat(),
        "excluded_conditions": sorted(set(state["requests"][identity]) - set(
            active_condition_requests(expected, identity, state["requests"][identity]))),
        "outputs": [{"artifact": artifact_identity(row["path"], project_root=root),
                     "condition_companion": condition_companion_identity(row["path"]),
                     "spectral_companion": spectral_companion_identity(row["path"])} for row in receipts],
    }
    state["pending"].pop(identity, None)
