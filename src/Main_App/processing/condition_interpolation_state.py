"""Durable, explicit condition-electrode repair requests and completion receipts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile

from Main_App.io.atomic_write import replace_with_retry
from Main_App.io.recording_sources import recording_revision
from Main_App.projects import project_manifest_transaction
from Main_App.projects.studio_recording_identity import (
    matches_bdf_revision, studio_bdf_approval, studio_source_approval, studio_source_approvals,
)

STATE_KEY = "condition_electrode_interpolation"
STATE_VERSION = "condition_electrode_interpolation_v1"
REPAIR_DECISION = "interpolate_condition_electrode"
SNAPSHOT_VERSION = "condition_interpolation_run_snapshot_v1"


def condition_run_snapshot_path(root: Path) -> Path:
    return root / ".fpvs_processing" / "condition_interpolation_run.json"


class ConditionInterpolationPendingError(RuntimeError):
    """Accepted EEG repairs have not produced validated current outputs yet."""


class ConditionInterpolationStateConflictError(ConditionInterpolationPendingError):
    """New accepted repair state superseded a caller's captured snapshot."""


def request_fingerprint(requests: Mapping) -> str:
    return hashlib.sha256(json.dumps(
        requests, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")).hexdigest()


def _empty_state() -> dict:
    return {"version": STATE_VERSION, "requests": {}, "pending": {},
            "completed": {}, "review_decisions": [], "source_identities": {}, "retired_requests": []}


def _state_from_manifest(manifest: Mapping) -> dict:
    tools = manifest.get("tools") or {}
    state = tools.get(STATE_KEY) if isinstance(tools, Mapping) else None
    if state is None:
        return _empty_state()
    if not isinstance(state, Mapping) or state.get("version") != STATE_VERSION:
        raise ConditionInterpolationPendingError("Condition interpolation metadata is invalid.")
    result = deepcopy(dict(state))
    for key in ("requests", "pending", "completed"):
        result.setdefault(key, {})
        if not isinstance(result[key], dict):
            raise ConditionInterpolationPendingError(f"Condition interpolation {key} is invalid.")
    result.setdefault("review_decisions", [])
    result.setdefault("source_identities", {})
    result.setdefault("retired_requests", [])
    return result


def _active_visits(manifest: Mapping, identities: Mapping) -> dict[str, tuple[str, Path] | None]:
    """Keep deferred visits in the saved history, outside the current repair queue."""
    if not identities:
        return {}
    from Main_App.projects.studio_cohort import selected_recording_visits

    selected = selected_recording_visits(manifest)
    if selected is None:
        return dict.fromkeys(identities)
    cohort = manifest["tools"]["studio_cohort"]
    visits = {}
    for key in identities:
        if key in selected:
            visit = cohort["visits"][selected[key]]
            visits[key] = visit["evidence_sha256"], Path(cohort["raw_folder"]) / visit["raw_file"]
    return visits


def _source_matches_visit(source: Mapping, visit: tuple[str, Path] | None) -> bool:
    if visit is None:
        return "studio_visit_sha256" not in source
    evidence, path = visit
    return bool(evidence and source.get("studio_visit_sha256") == evidence and source.get("raw_file")
                and Path(source["raw_file"]).resolve() == path.resolve())


def queue_condition_interpolation_decisions(
    manifest: dict, decisions: Sequence[Mapping], report: Mapping,
) -> None:
    """Update the supplied manifest; its caller owns the single atomic save."""
    from Main_App.io.geometry_metadata import condition_repair_channel_order

    state = _state_from_manifest(manifest)
    from Main_App.processing.ledger_store import load_ledger

    root_text = str(report.get("project_root") or "")
    entries = load_ledger(Path(root_text)).get("entries", {}) if root_text else {}
    approvals = studio_source_approvals(manifest)
    visits = _active_visits(manifest, entries)
    channel_order = None
    canonical = {}
    changed: set[str] = set()
    for decision in decisions:
        if decision.get("decision") != REPAIR_DECISION:
            continue
        if channel_order is None:
            channel_order = condition_repair_channel_order(manifest.get("preprocessing") or {})
            canonical = {channel.casefold(): channel for channel in channel_order}
        identity = str(decision.get("recording_id") or decision.get("participant_id") or "").strip()
        condition = str(decision.get("condition") or "").strip()
        electrode = canonical.get(str(decision.get("electrode") or "").strip().casefold())
        if not identity or not condition or electrode is None or decision.get("roi"):
            raise ValueError("Interpolation requires one recording, condition, and scalp electrode.")
        ledger_identity = next((key for key in entries if key.casefold() == identity.casefold()), identity)
        existing_identity = next((key for key in state["requests"] if key.casefold() == identity.casefold()), ledger_identity)
        entry = entries.get(ledger_identity, {})
        source = {key: entry[key] for key in (
            "raw_file", "raw_size", "raw_mtime_ns", "source_revision", "studio_visit_sha256",
        ) if key in entry}
        approved = studio_source_approval(approvals, source["raw_file"]) if source.get("raw_file") else None
        if approved is not None:
            source["source_sha256_by_file"] = entry.get("source_sha256_by_file")
            source["recording_sources"] = entry.get("recording_sources")
        if (ledger_identity not in visits or not _source_matches_visit(source, visits[ledger_identity])
                or not _source_is_current(source, approvals)):
            raise ValueError("The reviewed source recording changed or its identity is unavailable. Run Processing before requesting a repair.")
        previous_source = state["source_identities"].get(existing_identity)
        if previous_source is not None and previous_source != source:
            raise ValueError("Previous repairs belong to a different source recording. Run Processing to refresh the review.")
        state["source_identities"][existing_identity] = source
        conditions = state["requests"].setdefault(existing_identity, {})
        channels = conditions.setdefault(condition, [])
        if electrode not in channels:
            channels.append(electrode)
            channels.sort(key=channel_order.index)
            changed.add(existing_identity)
        state["review_decisions"].append({
            **deepcopy(dict(decision)),
            "analysis_fingerprint": str(report.get("analysis_fingerprint") or ""),
        })
    now = datetime.now(UTC).isoformat()
    for identity in changed:
        state["pending"][identity] = {
            "request_fingerprint": request_fingerprint(state["requests"][identity]),
            "queued_at": now,
        }
    if changed or state["review_decisions"]:
        manifest.setdefault("tools", {})[STATE_KEY] = state


def load_condition_interpolation_state(project_root: str | Path) -> dict:
    path = Path(project_root) / "project.json"
    if not path.exists():
        return _empty_state()
    with path.open("r", encoding="utf-8") as stream:
        return _state_from_manifest(json.load(stream))


def save_condition_interpolation_state(
    project_root: str | Path, state: Mapping, *, expected_state: Mapping,
) -> None:
    """Save only when the captured repair state still matches the latest state."""
    path = Path(project_root) / "project.json"
    with project_manifest_transaction(path) as transaction:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if request_fingerprint(_state_from_manifest(manifest)) != request_fingerprint(expected_state):
            raise ConditionInterpolationStateConflictError(
                "Condition interpolation requests or completion receipts changed while work was "
                "in progress. Newer accepted repairs were preserved. Resume processing to retry."
            )
        manifest.setdefault("tools", {})[STATE_KEY] = deepcopy(dict(state))
        payload = json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False)
        transaction.write_bytes(payload.encode("utf-8"))


def _source_is_current(source: Mapping, approvals: Mapping | None = None) -> bool:
    try:
        path = Path(source["raw_file"])
        approved = studio_source_approval(approvals, path)
        bdf = studio_bdf_approval(approvals, path)
        if bdf is not None and not matches_bdf_revision(bdf, source.get("source_revision")):
            return False
        if "studio_visit_sha256" in source and approved is None and bdf is None:
            return False
        if source.get("source_sha256_by_file") != approved:
            return False
        if approved is not None:
            from Main_App.io.recording_sources import companion_identity

            if source.get("recording_sources") != companion_identity(path).get("recording_sources"):
                return False
        stat = path.stat()
        return (stat.st_size == source["raw_size"] and stat.st_mtime_ns == source["raw_mtime_ns"]
                and ("source_revision" not in source or source["source_revision"] == recording_revision(path)))
    except (KeyError, TypeError, OSError):
        return False


def _source_matches_active_path(source: Mapping, identity: str, current_sources: Mapping | None, approvals) -> bool:
    if not _source_is_current(source, approvals):
        return False
    if current_sources is None:
        return True
    current = next((value for key, value in current_sources.items() if key.casefold() == identity.casefold()), None)
    return current is None or Path(current).resolve() == Path(source["raw_file"]).resolve()


def _checked_requests(manifest: Mapping, state: Mapping, current_sources: Mapping | None) -> tuple[dict, list[str]]:
    approvals = studio_source_approvals(manifest) if state["requests"] else {}
    active, stale = {}, []
    for identity, visit in _active_visits(manifest, state["requests"]).items():
        source = state["source_identities"].get(identity, {})
        if (_source_matches_visit(source, visit)
                and _source_matches_active_path(source, identity, current_sources, approvals)):
            active[identity] = state["requests"][identity]
        else:
            stale.append(identity)
    return active, stale


def active_condition_interpolation_requests(project_root: str | Path, *, current_sources: Mapping | None = None) -> dict:
    """Read-only source guard used by individual child processes."""
    path = Path(project_root) / "project.json"
    if not path.exists():
        return {}
    manifest = json.loads(path.read_text(encoding="utf-8"))
    return _checked_requests(manifest, _state_from_manifest(manifest), current_sources)[0]


def reconcile_condition_interpolation_sources(project_root: str | Path, *, current_sources: Mapping | None = None) -> tuple[dict, list[str]]:
    """Retire old-source approvals once in the parent runner before child writes."""
    path = Path(project_root) / "project.json"
    if not path.exists():
        return {}, []
    with project_manifest_transaction(path):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        state = _state_from_manifest(manifest)
        active, stale = _checked_requests(manifest, state, current_sources)
        baseline = deepcopy(state)
        warnings = []
        for identity in stale:
            state["retired_requests"].append({
                "processing_id": identity, "requests": state["requests"].pop(identity),
                "source_identity": state["source_identities"].pop(identity, {}),
                "reason": "source_recording_changed_or_unavailable", "retired_at": datetime.now(UTC).isoformat(),
                "completion": state["completed"].pop(identity, None),
            })
            state["pending"].pop(identity, None)
            warnings.append(f"{identity}: previous condition-electrode repair approvals were retired because the visit or source recording could not be verified. Review any new QC findings.")
        if warnings:
            save_condition_interpolation_state(project_root, state, expected_state=baseline)
            from Main_App.processing.frequency_domain_qc import mark_frequency_domain_outputs_stale

            mark_frequency_domain_outputs_stale(
                project_root, reason="Condition-repair approvals were retired after a source recording changed. Run Processing and review the new data.",
            )
        return active, warnings


def atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=f".{path.stem}.", suffix=".tmp",
            dir=path.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        replace_with_retry(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def artifact_identity(path: str | Path, *, project_root: str | Path | None = None) -> dict:
    target = Path(path).resolve()
    digest = hashlib.sha256()
    with target.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    stat = target.stat()
    stored_path = str(target.relative_to(Path(project_root).resolve())) if project_root is not None else str(target)
    return {"path": stored_path, "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns, "sha256": digest.hexdigest()}


def active_condition_requests(expected, identity: str, requests: Mapping) -> dict:
    """Only explicit exclusions suspend approved repairs; missing input does not."""
    if expected is None:
        return dict(requests)
    recording = next((row for row in expected.recordings
                      if row.processing_id.casefold() == identity.casefold()), None)
    excluded = {cell.condition_label.casefold() for cell in recording.cells
                if cell.planned_cell_action in {"exclude_condition", "exclude_with_recording"}} if recording else set()
    return {condition: channels for condition, channels in requests.items() if condition.casefold() not in excluded}


def project_processing_identity(project_root: str | Path, *, reviewed_event_map: Mapping | None = None) -> str:
    """Track processing-affecting project settings separately from review metadata."""
    from Main_App.processing.pipeline_plan import fingerprint_settings
    from Main_App.processing.processing_fingerprint import DOWNSTREAM_ONLY_PREPROCESSING_KEYS
    from Main_App.projects.condition_trigger_maps import comparable_event_map
    from Main_App.projects.experimental_qc_settings import normalize_experimental_qc_settings

    manifest = json.loads((Path(project_root) / "project.json").read_text(encoding="utf-8"))
    # The saved plan already carries this map. Compare it directly so an
    # unchanged historical review retains its original settings fingerprint.
    if reviewed_event_map is not None and "event_map" in manifest:
        if comparable_event_map(manifest["event_map"]) != comparable_event_map(reviewed_event_map):
            raise ValueError("The reviewed condition trigger codes changed. Run Processing again.")
    preprocessing = fingerprint_settings(manifest.get("preprocessing") or {})
    payload = {key: manifest.get(key) for key in (
        "frequency_protocol", "options", "subfolders", "groups", "participants", "sessions", "recording_sources", "recordings",
    )}
    if payload["frequency_protocol"] is not None:
        from Main_App.projects.frequency_protocol import normalize_frequency_protocol
        protocol = normalize_frequency_protocol(payload["frequency_protocol"])
        if protocol.condition_trigger_maps is not None:
            payload["frequency_protocol"] = protocol.canonical_payload()
    payload["preprocessing"] = {key: value for key, value in preprocessing.items()
                                if key not in DOWNSTREAM_ONLY_PREPROCESSING_KEYS}
    experimental = normalize_experimental_qc_settings(manifest.get("experimental_qc"))
    disabled_processing_screens = {
        key: False for key in ("raw_signal_screening_enabled", "kurtosis_screening_enabled")
        if not getattr(experimental, key)
    }
    # Keep historical identities when the old always-on behavior is unchanged.
    # New review permissions do not invalidate already accepted repairs.
    if disabled_processing_screens:
        payload["experimental_processing_screens"] = disabled_processing_screens
    return request_fingerprint(payload)


def completion_is_current(project_root: str | Path, identity: str, state: Mapping) -> bool:
    completed = state.get("completed", {}).get(identity)
    requests = state.get("requests", {}).get(identity)
    if not isinstance(completed, Mapping) or not requests:
        return False
    if completed.get("request_fingerprint") != request_fingerprint(requests):
        return False
    source = state.get("source_identities", {}).get(identity, {})
    approvals = {}
    if "studio_visit_sha256" in source or Path(source.get("raw_file") or "").suffix.lower() in {".vhdr", ".bvrh"}:
        manifest = json.loads((Path(project_root) / "project.json").read_text(encoding="utf-8"))
        visits = _active_visits(manifest, {identity: requests})
        if identity not in visits or not _source_matches_visit(source, visits[identity]):
            return False
        approvals = studio_source_approvals(manifest)
    if not _source_is_current(source, approvals):
        return False
    from Main_App.io.condition_data import condition_companion_identity
    from Main_App.io.spectral_data import spectral_companion_identity
    from Main_App.processing.ledger_store import load_ledger
    from Main_App.processing.expected_processing_ledger import load_expected_recording_condition_plan

    entries = load_ledger(Path(project_root)).get("entries", {})
    entry = next((row for key, row in entries.items() if key.casefold() == identity.casefold()), {})
    if entry.get("studio_visit_sha256") != source.get("studio_visit_sha256"):
        return False
    if source.get("source_sha256_by_file") is not None and entry.get("source_sha256_by_file") != source["source_sha256_by_file"]:
        return False
    if completed.get("processing_fingerprint") != entry.get("processing_fingerprint"):
        return False
    try:
        expected = load_expected_recording_condition_plan(Path(project_root))
        reviewed = dict(expected.event_map) if expected is not None else None
        if completed.get("project_processing_identity") != project_processing_identity(
            project_root, reviewed_event_map=reviewed,
        ):
            return False
        active = active_condition_requests(expected, identity, requests)
        if set(completed.get("excluded_conditions", [])) != set(requests) - set(active):
            return False
        raw = completed["raw_file_identity"]
        stat = Path(raw["raw_file"]).stat()
        if stat.st_size != raw["raw_size"] or stat.st_mtime_ns != raw["raw_mtime_ns"]:
            return False
        for output in completed["outputs"]:
            path = (Path(project_root) / output["artifact"]["path"]).resolve()
            if Path(project_root).resolve() not in path.parents:
                return False
            if artifact_identity(path, project_root=project_root) != output["artifact"]:
                return False
            if condition_companion_identity(path) != output.get("condition_companion"):
                return False
            if spectral_companion_identity(path) != output.get("spectral_companion"):
                return False
        return bool(completed["outputs"]) or not active
    except (KeyError, OSError, TypeError, ValueError):
        return False


def require_no_pending_condition_interpolation(project_root: str | Path) -> None:
    path = Path(project_root) / "project.json"
    if not path.exists():
        return
    manifest = json.loads(path.read_bytes())
    state = _state_from_manifest(manifest)
    unresolved = [identity for identity in _active_visits(manifest, state["requests"])
                  if identity in state["pending"] or not completion_is_current(project_root, identity, state)]
    if unresolved:
        raise ConditionInterpolationPendingError(
            "Condition-electrode interpolation must finish before analysis continues: "
            + ", ".join(unresolved) + ". Resume processing to apply the accepted repairs."
        )
