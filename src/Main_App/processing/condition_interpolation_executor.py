"""Resume accepted condition repairs through the normal, process-based runner."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
import json
from pathlib import Path
from queue import SimpleQueue

import psutil

from Main_App.io.recording_sources import recording_revision
from Main_App.processing.condition_interpolation_state import (
    SNAPSHOT_VERSION as SNAPSHOT_VERSION,
    ConditionInterpolationPendingError, artifact_identity,
    completion_is_current, load_condition_interpolation_state, request_fingerprint,
    save_condition_interpolation_state, active_condition_requests,
    reconcile_condition_interpolation_sources,
    project_processing_identity,
)
from Main_App.processing.condition_interpolation_snapshot import (
    ConditionInterpolationProcessingRequired,
    build_condition_interpolation_run_snapshot as build_condition_interpolation_run_snapshot,
    load_condition_interpolation_run_snapshot as _load_snapshot,
    persist_condition_interpolation_run_snapshot as persist_condition_interpolation_run_snapshot,
)
from Main_App.projects.studio_recording_identity import (
    STUDIO_SOURCE_APPROVALS_KEY, matches_bdf_revision, studio_bdf_approval, studio_source_approval,
)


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
    requests, retired = reconcile_condition_interpolation_sources(root)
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

    needed = [identity for identity in requests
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
        path = Path(raw["raw_file"])
        stat = path.stat()
        revision = recording_revision(path)
        if (stat.st_size != raw["raw_size"] or stat.st_mtime_ns != raw["raw_mtime_ns"]
                or any("source_revision" in item and item["source_revision"] != revision for item in (record, entry))):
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
        if not _repair_source_matches(snapshot, state["source_identities"].get(identity, {}), result, worker=True):
            raise ConditionInterpolationProcessingRequired(
                f"The repair did not verify the approved recording for {identity}. Run Processing again."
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
        for key in ("source_derivative_status", "source_derivative_manifest", "source_derivative_outputs", "source_derivative_warning"):
            if key in result:
                entry[key] = result[key]
        ledger[RECORDING_CONDITION_OUTCOME_LEDGER_KEY] = {**outcomes.to_payload(), "reconciliation_status": "complete"}
        _complete_receipts(root, identity, state, expected, receipts,
                           records[identity.casefold()]["raw_file_identity"])
        save_ledger(root, ledger)
        save_condition_interpolation_state(root, state, expected_state=baseline)
        baseline = deepcopy(state)
    return True


def _repair_source_matches(snapshot, source, evidence, *, worker=False) -> bool:
    approved = source.get("source_sha256_by_file")
    if not source.get("raw_file"):
        return False
    if "source_revision" in source and evidence.get("source_revision") != source["source_revision"]:
        return False
    approvals = snapshot["settings"].get(STUDIO_SOURCE_APPROVALS_KEY)
    path = Path(source["raw_file"])
    saved = studio_source_approval(approvals, path)
    bdf = studio_bdf_approval(approvals, path)
    if bdf is not None and not matches_bdf_revision(bdf, source.get("source_revision")):
        return False
    visit = source.get("studio_visit_sha256")
    if visit is not None:
        # The ledger binds the visit. A worker returns source evidence only.
        if (saved is None and bdf is None) or (not worker and evidence.get("studio_visit_sha256") != visit):
            return False
        if not any(
            Path(info["path"]) == path and (info.get("studio_order") or {}).get("evidence_sha256") == visit
            for record in snapshot.get("records", ()) if (info := record.get("info"))
        ):
            return False
    return saved == approved and (approved is None or evidence.get("source_sha256_by_file") == approved)


def _receipts_match_requests(receipts, requests, expected) -> bool:
    from Main_App.processing.condition_electrode_interpolation import CONDITION_INTERPOLATION_VERSION
    if len(receipts) != len(requests) or {row.get("condition_label") for row in receipts} != set(requests):
        return False
    for receipt in receipts:
        proof = receipt.get("condition_electrode_interpolation") or {}
        # Reconciliation pins a retained cell's entire original export, including
        # its producing run. A new repair drops the pin before the worker runs.
        pin = expected.retained_export_fingerprints.get(receipt.get("recording_id"), {}).get(receipt["condition_label"])
        current = (receipt.get("run_id") == expected.run_id
                   and receipt.get("processing_fingerprint") == expected.processing_fingerprint)
        if (receipt.get("status") != "written" or not receipt.get("run_id") or not receipt.get("processing_fingerprint")
                or not (current or (pin and receipt.get("fingerprint") == pin))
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
    source = state["source_identities"][identity]
    if (stat.st_size != raw["raw_size"] or stat.st_mtime_ns != raw["raw_mtime_ns"]
            or ("source_revision" in source and source["source_revision"] != recording_revision(raw_path))):
        raise ValueError("Raw recording no longer matches the completed repair.")
    state["completed"][identity] = {
        "request_fingerprint": request_fingerprint(state["requests"][identity]),
        "processing_fingerprint": expected.processing_fingerprint,
        "project_processing_identity": project_processing_identity(root, reviewed_event_map=dict(expected.event_map)),
        "raw_file_identity": {key: raw[key] for key in ("raw_file", "raw_size", "raw_mtime_ns")},
        "completed_at": datetime.now(UTC).isoformat(),
        "excluded_conditions": sorted(set(state["requests"][identity]) - set(
            active_condition_requests(expected, identity, state["requests"][identity]))),
        "outputs": [{"artifact": artifact_identity(row["path"], project_root=root),
                     "condition_companion": condition_companion_identity(row["path"]),
                     "spectral_companion": spectral_companion_identity(row["path"])} for row in receipts],
    }
    state["pending"].pop(identity, None)
