"""Managed destinations, staged publication and checksummed receipts shared by all FHC exports."""

from __future__ import annotations

from contextlib import contextmanager
import csv
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from typing import Callable, Iterable, Iterator, Mapping, Sequence
from uuid import uuid4

from .models import ExportArtifact, ExportReceipt, FreeHarmonicCancelledError, FreeHarmonicInputError, PreparedContrast


TOOL_TITLE = "Free Harmonic Clustering Analysis"
DEFAULT_RESULTS_SUBFOLDER = Path(
    "3 - Statistical Analysis Results",
    TOOL_TITLE,
)
MANIFEST_FILENAME = "manifest.json"
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _validate_run_id(value: object) -> str:
    run_id = str(value or "").strip()
    if run_id in {".", ".."} or _RUN_ID.fullmatch(run_id) is None:
        raise ValueError(
            "run_id must start with an ASCII letter or digit and contain only letters, digits, '.', '_', or '-'."
        )
    return run_id


def _default_run_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{timestamp}-{uuid4().hex[:8]}"


def project_relative_path(path: Path, root: Path, *, label: str) -> Path:
    try:
        return path.relative_to(root)
    except ValueError as exc:
        raise FreeHarmonicInputError(f"{label} must remain beneath the managed project root: {root}") from exc


def resolve_project_root(prepared: PreparedContrast) -> Path:
    root = Path(prepared.project_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise FreeHarmonicInputError(f"Managed project root is not a directory: {root}")
    request_root = Path(prepared.request.project_root).expanduser().resolve(strict=True)
    if request_root != root:
        raise FreeHarmonicInputError("Prepared contrast and request refer to different managed project roots.")
    return root


def resolve_run_destination(
    prepared: PreparedContrast,
    *,
    run_id: str | None = None,
    destination: str | Path | None = None,
) -> tuple[str, Path]:
    """Resolve one never-overwritten run directory beneath the managed project."""

    root = resolve_project_root(prepared)
    if destination is None:
        resolved_run_id = _validate_run_id(run_id or _default_run_id())
        target = root / DEFAULT_RESULTS_SUBFOLDER / resolved_run_id
    else:
        raw_target = Path(destination).expanduser()
        if not raw_target.is_absolute():
            raw_target = root / raw_target
        target = raw_target.resolve(strict=False)
        resolved_run_id = _validate_run_id(run_id or target.name)
        if target.name != resolved_run_id:
            raise ValueError("destination directory name must equal run_id.")

    target = target.resolve(strict=False)
    relative = project_relative_path(target, root, label="Run destination")
    if not relative.parts:
        raise FreeHarmonicInputError("Run destination cannot be the project root itself.")
    return resolved_run_id, target


def write_csv(path: Path, fieldnames: Sequence[str], rows: Iterable[Mapping[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)
        stream.flush()
        os.fsync(stream.fileno())


def write_manifest(path: Path, payload: Mapping[str, object]) -> None:
    encoded = json.dumps(
        payload,
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    with path.open("wb") as stream:
        stream.write(encoded)
        stream.write(b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


class RunBundle:
    """Stage one run, record its published paths in order, and return the verified receipt."""

    def __init__(self, project_root: Path, destination: Path, run_id: str) -> None:
        self.project_root = project_root
        self.destination = destination
        self.artifacts: list[dict[str, object]] = []
        self.staging = destination.parent / f".{run_id}.staging-{uuid4().hex}"

    def record(self, path: Path, role: str) -> None:
        digest, size = _sha256_file(path)
        published = self.destination / path.relative_to(self.staging)
        self.artifacts.append({
            "role": role,
            "path": published.relative_to(self.project_root).as_posix(),
            "sha256": digest,
            "size_bytes": size,
        })

    @contextmanager
    def publishing(self, cancel_check: Callable[[], bool] | None, *, kind: str = "run") -> Iterator[None]:
        project_relative_path(self.staging.parent.resolve(strict=False), self.project_root, label="Output parent")
        project_relative_path(self.staging.resolve(strict=False), self.project_root, label="Staging directory")
        self.staging.parent.mkdir(parents=True, exist_ok=True)
        self.staging.mkdir(exist_ok=False)
        try:
            yield
            check_export_cancelled(cancel_check)
            if self.destination.exists():
                raise FileExistsError(f"Free-harmonic {kind} appeared during export: {self.destination}")
            os.replace(self.staging, self.destination)
        except BaseException:
            if self.staging.exists():
                shutil.rmtree(self.staging)
            raise

    def receipt(self) -> ExportReceipt:
        artifacts = [
            ExportArtifact(
                role=str(row["role"]), path=self.project_root / str(row["path"]),
                sha256=str(row["sha256"]), size_bytes=int(row["size_bytes"]),
            )
            for row in self.artifacts
        ]
        manifest = self.destination / MANIFEST_FILENAME
        digest, size = _sha256_file(manifest)
        artifacts.append(ExportArtifact(role="manifest", path=manifest, sha256=digest, size_bytes=size))
        return ExportReceipt(output_directory=self.destination, manifest_path=manifest, artifacts=tuple(artifacts))


def check_export_cancelled(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise FreeHarmonicCancelledError("Free Harmonic Clustering export was cancelled.")
