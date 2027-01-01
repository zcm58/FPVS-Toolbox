"""Project-local cache primitives for condition-aware preflight QC.

The cache is intentionally independent of project models, BDF readers, and GUI
code.  Callers provide every input that affects a QC result, including the raw
file identity and resolved event plan.  This module only fingerprints those
inputs and persists the matching JSON result beneath the explicit project root.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from Main_App.processing.preflight_qc_pruning import (
    namespace_cache_publication_lock,
    prepare_pruning_candidates,
    prune_after_publication,
    replace_cache_file,
    safe_cache_directory,
)

logger = logging.getLogger(__name__)

# Earlier entries predate the native BDF+ continuity and acquisition-skip checks.
PREFLIGHT_QC_CACHE_SCHEMA_VERSION = 3
PREFLIGHT_QC_CACHE_METHOD_DIRECTORY = "v7_analyzed_condition_scope"
PREFLIGHT_QC_CACHE_RELATIVE_DIRECTORY = (
    Path(".fpvs_processing")
    / "preflight_qc"
    / PREFLIGHT_QC_CACHE_METHOD_DIRECTORY
)
_CACHE_WRITE_LOCK = threading.Lock()
_REVIEW_PUBLICATION_GATE = None


def set_review_publication_gate(lock, cancel_event) -> None:
    """Install a lock shared only by the spawned workers in one review pool."""
    global _REVIEW_PUBLICATION_GATE
    _REVIEW_PUBLICATION_GATE = (lock, cancel_event)


def _check_review_cancellation(cancelled) -> None:
    if cancelled is not None and cancelled.is_set():
        raise InterruptedError("Review cancelled while caching diagnostics")


@contextmanager
def _review_publication(namespace: str):
    if namespace != "raw_diagnostics" or _REVIEW_PUBLICATION_GATE is None:
        yield
        return
    lock, cancelled = _REVIEW_PUBLICATION_GATE
    # Peers frequently finish together. Bound the wait even if one crashes.
    acquired = not cancelled.is_set() and lock.acquire(timeout=0.25)
    try:
        _check_review_cancellation(cancelled)
        if not acquired:
            raise OSError("Review publication gate is busy")
        yield cancelled
    finally:
        if acquired:
            lock.release()


def preflight_qc_cache_directory(project_root: Path, *, namespace: str = "") -> Path:
    """Return the current cache directory beneath an explicit project root."""

    root = Path(project_root)
    if not root.is_absolute():
        raise ValueError("project_root must be an explicit absolute path")
    if namespace not in {"", "events", "occurrences", "raw_diagnostics"}:
        raise ValueError("Unknown preflight cache namespace")
    directory = root / PREFLIGHT_QC_CACHE_RELATIVE_DIRECTORY
    return directory / namespace if namespace else directory


def _canonical_json(value: object) -> str:
    """Serialize JSON-compatible data deterministically and strictly."""

    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _json_snapshot(value: object) -> Any:
    """Detach caller-owned containers and normalize tuples to JSON arrays."""

    return json.loads(_canonical_json(value))


def _cache_key_payload(
    *,
    file_identity: Mapping[str, object],
    settings: Mapping[str, object],
    method: Mapping[str, object],
    event_plan: Sequence[Mapping[str, object]] | Mapping[str, object],
) -> dict[str, Any]:
    from Main_App.processing.pipeline_plan import fingerprint_settings

    return _json_snapshot(
        {
            "file_identity": dict(file_identity),
            "settings": fingerprint_settings(settings),
            "method": dict(method),
            "event_plan": event_plan,
        }
    )


def build_preflight_qc_cache_fingerprint(
    *,
    file_identity: Mapping[str, object],
    settings: Mapping[str, object],
    method: Mapping[str, object],
    event_plan: Sequence[Mapping[str, object]] | Mapping[str, object],
) -> str:
    """Return a deterministic SHA-256 key for all caller-supplied QC inputs."""

    payload = _cache_key_payload(
        file_identity=file_identity,
        settings=settings,
        method=method,
        event_plan=event_plan,
    )
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def preflight_qc_cache_path(
    project_root: Path,
    *,
    file_identity: Mapping[str, object],
    settings: Mapping[str, object],
    method: Mapping[str, object],
    event_plan: Sequence[Mapping[str, object]] | Mapping[str, object],
    namespace: str = "",
) -> Path:
    """Return the cache path without creating project directories."""

    fingerprint = build_preflight_qc_cache_fingerprint(
        file_identity=file_identity,
        settings=settings,
        method=method,
        event_plan=event_plan,
    )
    return preflight_qc_cache_directory(project_root, namespace=namespace) / f"{fingerprint}.json"


def load_preflight_qc_cache(
    project_root: Path,
    *,
    file_identity: Mapping[str, object],
    settings: Mapping[str, object],
    method: Mapping[str, object],
    event_plan: Sequence[Mapping[str, object]] | Mapping[str, object],
    namespace: str = "",
) -> dict[str, Any] | None:
    """Return a validated cached result, or ``None`` for every cache miss."""

    key_payload = _cache_key_payload(
        file_identity=file_identity,
        settings=settings,
        method=method,
        event_plan=event_plan,
    )
    fingerprint = hashlib.sha256(
        _canonical_json(key_payload).encode("utf-8")
    ).hexdigest()
    path = preflight_qc_cache_directory(project_root, namespace=namespace) / f"{fingerprint}.json"
    try:
        if not path.is_file():
            return None
        envelope = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        logger.warning(
            "preflight_qc_cache_unreadable path=%s error=%s",
            path,
            exc,
        )
        return None

    if not isinstance(envelope, dict):
        return None
    if envelope.get("schema_version") != PREFLIGHT_QC_CACHE_SCHEMA_VERSION:
        return None
    if envelope.get("fingerprint") != fingerprint:
        return None
    if envelope.get("key") != key_payload:
        return None

    result = envelope.get("result")
    if not isinstance(result, dict):
        return None
    try:
        result_digest = hashlib.sha256(_canonical_json(result).encode("utf-8")).hexdigest()
    except (TypeError, ValueError, RecursionError):
        return None
    if envelope.get("result_sha256") != result_digest:
        return None
    return result


def save_preflight_qc_cache(
    project_root: Path,
    *,
    file_identity: Mapping[str, object],
    settings: Mapping[str, object],
    method: Mapping[str, object],
    event_plan: Sequence[Mapping[str, object]] | Mapping[str, object],
    result: Mapping[str, object],
    namespace: str = "",
) -> Path:
    """Atomically save one JSON QC result and return its project-local path."""

    key_payload = _cache_key_payload(
        file_identity=file_identity,
        settings=settings,
        method=method,
        event_plan=event_plan,
    )
    result_payload = _json_snapshot(dict(result))
    fingerprint = hashlib.sha256(
        _canonical_json(key_payload).encode("utf-8")
    ).hexdigest()
    cache_directory = preflight_qc_cache_directory(project_root, namespace=namespace)
    destination = cache_directory / f"{fingerprint}.json"
    envelope = {
        "schema_version": PREFLIGHT_QC_CACHE_SCHEMA_VERSION,
        "fingerprint": fingerprint,
        "key": key_payload,
        "result": result_payload,
        "result_sha256": hashlib.sha256(
            _canonical_json(result_payload).encode("utf-8")
        ).hexdigest(),
    }
    serialized = json.dumps(
        envelope,
        sort_keys=True,
        indent=2,
        ensure_ascii=False,
        allow_nan=False,
    ) + "\n"

    with _CACHE_WRITE_LOCK, _review_publication(namespace) as cancelled:
        if not safe_cache_directory(Path(project_root), cache_directory):
            raise OSError("Preflight cache directory is not a safe project-local directory")
        cache_directory.mkdir(parents=True, exist_ok=True)
        with namespace_cache_publication_lock(cache_directory) as acquired:
            if not acquired:
                raise OSError("Preflight cache publication is busy or unavailable")
            prepared = prepare_pruning_candidates(
                Path(project_root), cache_directory, key_payload,
                namespace=namespace, schema_version=PREFLIGHT_QC_CACHE_SCHEMA_VERSION,
                method_directory=PREFLIGHT_QC_CACHE_METHOD_DIRECTORY,
            )
            _check_review_cancellation(cancelled)
            _publish_cache_file(cache_directory, destination, fingerprint, serialized, cancelled)
            _check_review_cancellation(cancelled)
            prune_after_publication(
                Path(project_root), destination, prepared,
                namespace=namespace, schema_version=PREFLIGHT_QC_CACHE_SCHEMA_VERSION,
                method_directory=PREFLIGHT_QC_CACHE_METHOD_DIRECTORY,
            )

    return destination


def _publish_cache_file(
    cache_directory: Path, destination: Path, fingerprint: str, serialized: str, cancelled,
) -> None:
    """Publish the completed cache while its namespace lock remains held."""

    file_descriptor, temporary_name = tempfile.mkstemp(
        dir=cache_directory,
        prefix=f".{fingerprint}.",
        suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(
            file_descriptor,
            "w",
            encoding="utf-8",
            newline="\n",
        ) as stream:
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        _check_review_cancellation(cancelled)
        replace_cache_file(temporary_path, destination)
    finally:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            logger.warning(
                "preflight_qc_cache_temp_cleanup_failed path=%s",
                temporary_path,
            )



__all__ = [
    "PREFLIGHT_QC_CACHE_METHOD_DIRECTORY",
    "PREFLIGHT_QC_CACHE_RELATIVE_DIRECTORY",
    "PREFLIGHT_QC_CACHE_SCHEMA_VERSION",
    "build_preflight_qc_cache_fingerprint",
    "load_preflight_qc_cache",
    "preflight_qc_cache_directory",
    "preflight_qc_cache_path",
    "save_preflight_qc_cache",
]
