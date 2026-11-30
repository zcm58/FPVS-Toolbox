"""Read and publish processing state and completed-run records in the project."""

from __future__ import annotations

from datetime import UTC, datetime
import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Mapping

from Main_App.io.atomic_write import atomic_write
from Main_App.io.safe_file import open_regular_file
from Main_App.processing.preflight_qc_pruning import safe_cache_directory

logger = logging.getLogger("Main_App.processing.processing_ledger")

PROCESSING_STATE_DIR = ".fpvs_processing"
LEDGER_FILENAME = "processing_ledger.json"
RUNS_FILENAME = "processing_runs.jsonl"


def processing_state_dir(project_root: Path) -> Path:
    return Path(project_root) / PROCESSING_STATE_DIR


def ledger_path(project_root: Path) -> Path:
    return processing_state_dir(project_root) / LEDGER_FILENAME


def runs_path(project_root: Path) -> Path:
    return processing_state_dir(project_root) / RUNS_FILENAME


def utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_ledger(project_root: Path) -> dict[str, Any]:
    path = ledger_path(project_root)
    if not path.exists():
        return {"schema_version": 1, "entries": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("processing_ledger_unreadable", extra={"path": str(path)})
        return {"schema_version": 1, "entries": {}}
    if not isinstance(data, dict):
        return {"schema_version": 1, "entries": {}}
    entries = data.get("entries")
    if not isinstance(entries, dict):
        data["entries"] = {}
    data.setdefault("schema_version", 1)
    return data


def save_ledger(project_root: Path, ledger: Mapping[str, Any]) -> None:
    _ensure_processing_state_dir(project_root)
    path = ledger_path(project_root)
    with atomic_write(path, replace=_replace_ledger_with_retry) as stream:
        stream.write(json.dumps(ledger, indent=2, default=str))


def _replace_ledger_with_retry(temporary_path: Path, ledger_path: Path) -> None:
    """Tolerate brief Windows scanner/indexer locks around the ledger."""

    delays_s = (0.0, 0.01, 0.02, 0.05, 0.1, 0.1)
    for attempt, delay_s in enumerate(delays_s, start=1):
        if delay_s:
            time.sleep(delay_s)
        try:
            os.replace(temporary_path, ledger_path)
            return
        except PermissionError:
            if attempt == len(delays_s):
                raise


def append_run_log(project_root: Path, record: Mapping[str, Any]) -> None:
    _ensure_processing_state_dir(project_root)
    payload = dict(record)
    payload.setdefault("timestamp", utc_timestamp())
    with open_regular_file(runs_path(project_root), append=True) as stream:
        stream.write(json.dumps(payload, sort_keys=True, default=str) + "\n")


def _ensure_processing_state_dir(project_root: Path) -> None:
    root = Path(project_root).absolute()
    directory = processing_state_dir(root)
    if not safe_cache_directory(root, directory):
        raise OSError(f"Refusing a redirected processing state directory: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    if not safe_cache_directory(root, directory):
        raise OSError(f"Refusing a redirected processing state directory: {directory}")
