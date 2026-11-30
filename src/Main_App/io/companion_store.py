"""Publication and manifest lookup for immutable processed NumPy companions."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import BinaryIO
from xml.etree.ElementTree import ParseError
import zipfile

from Main_App.io import xlsx_selected_reader as _xlsx
from Main_App.io.companion_schema import (
    CONDITION_COMPANION_VERSION, ConditionDataError, condition_descriptor,
    SPECTRAL_COMPANION_VERSION, SpectralDataError, spectral_descriptor,
)


@dataclass(frozen=True)
class CompanionStore:
    """Format-specific names and validation, with one publication protocol."""

    kind: str
    suffix: str
    sheet: str
    version: str
    validate: Callable[[Mapping], dict]
    error: type[ValueError]

    def publish(self, workbook: Path, sheets: list[str], write: Callable[[BinaryIO], None]) -> dict:
        temporary = None
        prefix = f".{workbook.stem}.{self.suffix}."
        try:
            with tempfile.NamedTemporaryFile(mode="w+b", prefix=prefix, suffix=".tmp",
                                             dir=workbook.parent, delete=False) as stream:
                temporary = Path(stream.name)
                write(stream)
                stream.flush()
                os.fsync(stream.fileno())
                stream.seek(0)
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            target = workbook.with_name(f"{workbook.stem}.{self.suffix}.{digest[:20]}.npz")
            descriptor = self.validate({
                "version": self.version, "path": target.name, "size_bytes": temporary.stat().st_size,
                "sha256": digest, "sheets": sheets,
            })
            if target.exists():
                with target.open("rb") as existing:
                    if hashlib.file_digest(existing, "sha256").hexdigest() != digest:
                        raise self.error(f"An existing immutable {self.kind} companion has changed.")
            else:
                os.replace(temporary, target)
                temporary = None
            return descriptor
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def read_manifest(self, workbook: Path) -> dict | None:
        from Main_App.io.result_manifest import is_result_manifest, read_result_manifest

        if is_result_manifest(workbook):
            return read_result_manifest(workbook)[f"{self.kind}_companion"]
        signature = _xlsx._workbook_signature_or_none(workbook)
        cache = _xlsx._ACTIVE_XLSX_READ_CACHE.get()
        manifests = None
        if cache is not None and signature is not None:
            manifests = cache.condition_manifests if self.kind == "condition" else cache.spectral_manifests
            if signature in manifests:
                return deepcopy(manifests[signature])
        try:
            frame = _xlsx._read_xlsx_sheet_selected_columns_raw(
                workbook, sheet_name=self.sheet, required_columns=["Field", "Value"]
            )
        except ValueError as exc:
            if str(exc) != f"Worksheet named '{self.sheet}' not found":
                raise self.error(f"Invalid {self.kind} declaration in {workbook.name}: {exc}") from exc
            descriptor = None
        except (OSError, zipfile.BadZipFile, ParseError) as exc:
            raise self.error(f"Cannot read {self.kind} declaration in {workbook.name}: {exc}") from exc
        else:
            try:
                if frame["Field"].duplicated().any():
                    raise ValueError("Repeated manifest fields.")
                decoded = {str(row["Field"]): json.loads(str(row["Value"])) for _, row in frame.iterrows()}
                # The legacy XML reader can return a float for a JSON integer.
                size = decoded.get("size_bytes")
                if isinstance(size, float) and size.is_integer():
                    decoded["size_bytes"] = int(size)
                descriptor = self.validate(decoded)
            except (TypeError, ValueError, KeyError) as exc:
                raise self.error(f"Invalid {self.kind} declaration in {workbook.name}: {exc}") from exc
        if manifests is not None and _xlsx._workbook_signature_or_none(workbook) == signature:
            manifests[signature] = deepcopy(descriptor)
        return descriptor


CONDITION_STORE = CompanionStore(
    "condition", "metrics", "Condition Data", CONDITION_COMPANION_VERSION, condition_descriptor, ConditionDataError,
)
SPECTRAL_STORE = CompanionStore(
    "spectral", "spectra", "Spectral Data", SPECTRAL_COMPANION_VERSION, spectral_descriptor, SpectralDataError,
)
