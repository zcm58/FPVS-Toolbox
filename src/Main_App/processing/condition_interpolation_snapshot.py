"""Build, publish and reopen the reviewed inputs for incremental condition repairs."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path

from Main_App.io.recording_sources import recording_revision
from Main_App.processing.condition_interpolation_state import (
    SNAPSHOT_VERSION, ConditionInterpolationPendingError, atomic_json,
    condition_run_snapshot_path, project_processing_identity,
)
from Main_App.processing.pipeline_plan import PREPARED_RAW_QC_BY_FILE
from Main_App.processing.recording_settings_receipt import restore_retained_reviews


class ConditionInterpolationProcessingRequired(ConditionInterpolationPendingError):
    """A normal Processing run is needed to refresh the reviewed run snapshot."""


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


def _belongs_to_project(snapshot, root: Path) -> bool:
    return (
        isinstance(snapshot, dict)
        and snapshot.get("version") == SNAPSHOT_VERSION
        and snapshot.get("project_root") == str(root)
    )


def persist_condition_interpolation_run_snapshot(project_root, snapshot) -> None:
    """Publish reviewed marker plans from the background runner, before processing."""
    root = Path(project_root).resolve()
    payload = deepcopy(snapshot)
    payload["project_root"] = str(root)
    payload["project_processing_identity"] = project_processing_identity(root, reviewed_event_map=payload["event_map"])
    payload["save_folder"] = str(Path(payload["save_folder"]).resolve())
    previous_settings = {}
    if any(record.get("retained_review") for record in payload["records"]):
        try:
            previous = json.loads(condition_run_snapshot_path(root).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
        if _belongs_to_project(previous, root):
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
    atomic_json(condition_run_snapshot_path(root), payload)


def load_condition_interpolation_run_snapshot(root: Path) -> dict:
    """Require the original project and its reviewed processing settings."""
    try:
        snapshot = json.loads(condition_run_snapshot_path(root).read_text(encoding="utf-8"))
        if not _belongs_to_project(snapshot, root) or not isinstance(snapshot.get("event_map"), dict):
            raise ValueError("snapshot identity mismatch")
        if snapshot.get("project_processing_identity") != project_processing_identity(
            root, reviewed_event_map=snapshot["event_map"],
        ):
            raise ValueError("processing settings changed")
        return snapshot
    except (OSError, ValueError, TypeError) as exc:
        raise ConditionInterpolationProcessingRequired(
            "Accepted condition repairs are waiting for their reviewed processing inputs. "
            "Run Processing again; the saved repairs will be applied automatically."
        ) from exc
