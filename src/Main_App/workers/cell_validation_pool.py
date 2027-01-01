"""Ordered, memory-bounded read-only validation; no scientific/cache authority.

Credits inspect only ordinary managed declaration/ZIP/NPY headers. Unsupported
inputs and exhausted parallel headroom retain native serial validation. Full
artifact checks remain owned by the supplied validator on every invocation.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import Context
import json
import math
import os
from pathlib import Path
import struct
from typing import Any, BinaryIO
import zipfile

import numpy as np
import psutil

from Main_App.io.numpy_companion import validation_buffer_bytes
from Main_App.io.result_manifest import RESULT_MANIFEST_VERSION, _validate_manifest
from Main_App.workers.mp_env import compute_dynamic_worker_ceiling
from Main_App.workers.review_resource_budget import probe_memory_snapshot

_MIB = 1024**2
_BASE_CREDIT = 32 * _MIB
_MAX_MANIFEST = _MIB
_MAX_COMPANION = 64 * _MIB
_MAX_MEMBERS = 128
_MAX_MATERIALIZED = 8 * _MIB
_MAX_NPY_HEADER = 10_000


def _signature(path: Path) -> tuple:
    value = path.stat()
    return value.st_size, value.st_mtime_ns, value.st_ctime_ns, value.st_dev, value.st_ino


def _bounded_metadata_bytes(source: BinaryIO, size_bytes: int, *, spectral: bool) -> int:
    """Check the directory bound before ZipFile allocates its member table."""
    source.seek(-22, os.SEEK_END)
    marker, disk, start_disk, disk_count, count, size, offset, comment = struct.unpack("<4s4H2LH", source.read(22))
    if (marker != b"PK\x05\x06" or disk or start_disk or comment or disk_count != count
            or not 0 < count <= _MAX_MEMBERS or size > _MIB or offset + size != size_bytes - 22):
        raise ValueError("Uncharacterized ZIP directory")
    materialized = 0
    with zipfile.ZipFile(source) as archive:
        members = archive.infolist()
        if len(members) != count or len({item.filename for item in members}) != count:
            raise ValueError("Uncharacterized ZIP members")
        for member in members:
            name = member.filename
            needed = name == "metadata_json.npy" or spectral and (
                name == "fullfft_frequencies_hz.npy"
                or name.endswith("_columns.npy") or name.endswith("_electrodes.npy")
            )
            if not needed:
                continue
            if not 0 < member.file_size <= _MAX_MATERIALIZED:
                raise ValueError("Unbounded metadata member")
            with archive.open(member) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1, 0):
                    shape, _, dtype = np.lib.format.read_array_header_1_0(stream, max_header_size=_MAX_NPY_HEADER)
                elif version == (2, 0):
                    shape, _, dtype = np.lib.format.read_array_header_2_0(stream, max_header_size=_MAX_NPY_HEADER)
                else:
                    raise ValueError("Uncharacterized NPY header")
                if (dtype.hasobject or any(type(n) is not int or n < 0 for n in shape)
                        or math.prod(shape) * dtype.itemsize + stream.tell() != member.file_size):
                    raise ValueError("Unbounded NPY metadata geometry")
            materialized += member.file_size
            if materialized > _MAX_MATERIALIZED:
                raise ValueError("Unbounded metadata workspace")
    return materialized


def _metadata_bytes(path: Path, *, expected_size: int, spectral: bool) -> int:
    before = _signature(path)
    if before[0] != expected_size or not 22 <= expected_size <= _MAX_COMPANION:
        raise ValueError("Uncharacterized companion size")
    with path.open("rb") as source:
        materialized = _bounded_metadata_bytes(source, expected_size, spectral=spectral)
    if before != _signature(path):
        raise ValueError("Companion changed while budgeting")
    return materialized


def cell_validation_credit(workbook_path: str | Path) -> int | None:
    """Return a conservative metadata/hash credit, never an integrity receipt."""
    try:
        workbook = Path(workbook_path).resolve()
        before = _signature(workbook)
        if workbook.suffix.lower() != ".fpvs" or not 0 < before[0] <= _MAX_MANIFEST:
            return None
        with workbook.open("rb") as stream:
            # Bound the allocation by the observed size. One extra byte
            # still detects growth before the closing signature check.
            data = stream.read(before[0] + 1)
        if len(data) != before[0] or before != _signature(workbook):
            return None
        value = json.loads(data)
        if value.get("version") != RESULT_MANIFEST_VERSION:
            return None
        manifest = _validate_manifest(value)
        materialized = 0
        largest_buffer = 0
        for key in ("spectral_companion", "condition_companion"):
            descriptor = manifest[key]
            if descriptor is None:
                continue
            path = workbook.parent / descriptor["path"]
            if path.resolve().parent != workbook.parent:
                return None
            materialized += _metadata_bytes(path, expected_size=descriptor["size_bytes"], spectral=key == "spectral_companion")
            largest_buffer = max(largest_buffer, validation_buffer_bytes(descriptor["size_bytes"]))
        if before != _signature(workbook):
            return None
        # Headers/Unicode arrays, Python strings/JSON objects and detached
        # descriptors have materially greater overhead than their stored bytes.
        # The two archives validate sequentially. Allow for a transient copy
        # of the larger byte buffer without allocating any dense numeric arrays.
        return _BASE_CREDIT + 16 * materialized + 4 * len(data) + 2 * largest_buffer
    except (AttributeError, MemoryError, OSError, OverflowError, TypeError, ValueError, KeyError,
            EOFError, struct.error, zipfile.BadZipFile):
        return None


def _headroom(snapshot) -> int | None:
    if (type(snapshot.total_bytes) is not int or snapshot.total_bytes <= 0
            or type(snapshot.physical_available_bytes) is not int
            or not 0 <= snapshot.physical_available_bytes <= snapshot.total_bytes):
        return None
    available = snapshot.physical_available_bytes
    if snapshot.commit_required:
        if type(snapshot.commit_available_bytes) is not int or snapshot.commit_available_bytes < 0:
            return None
        available = min(available, snapshot.commit_available_bytes)
    return max(0, available - max(1024**3, snapshot.total_bytes // 16))


def ordered_cell_validation(
    items: Sequence[Any], validator: Callable[[Any], Any],
    credit_for_item: Callable[[Any], int | None], *, max_workers: int,
) -> list[Any]:
    """Preserve canonical result/error order while admitting small read owners."""
    if len(items) < 2 or type(max_workers) is not int or max_workers <= 1:
        return [validator(item) for item in items]
    try:
        snapshot = probe_memory_snapshot()
        ceiling = 1 if _headroom(snapshot) is None else min(
            len(items), compute_dynamic_worker_ceiling(max_workers, total_ram_bytes=snapshot.total_bytes),
        )
    except (AttributeError, MemoryError, OSError, OverflowError, RuntimeError, TypeError, ValueError, psutil.Error):
        ceiling = 1
    if ceiling <= 1:
        return [Context().run(validator, item) for item in items]

    values: dict[int, Any] = {}
    failures: dict[int, BaseException] = {}
    futures: dict[Any, tuple[int, int]] = {}
    next_index = 0
    reserved = 0
    with ThreadPoolExecutor(max_workers=ceiling) as pool:
        while next_index < len(items) or futures:
            while next_index < len(items) and len(futures) < ceiling:
                if failures and next_index >= min(failures):
                    break
                try:
                    credit = credit_for_item(items[next_index])
                    snapshot = probe_memory_snapshot()
                    headroom = _headroom(snapshot)
                    if futures and headroom is not None and not snapshot.permits_workers(len(futures) + 1):
                        break
                except (AttributeError, MemoryError, OSError, OverflowError, RuntimeError, TypeError, ValueError, psutil.Error):
                    credit, headroom = None, None
                permitted = (type(credit) is int and credit > 0 and headroom is not None
                             and reserved + credit <= headroom)
                if not permitted:
                    if futures:
                        break  # Drain before an unsupported or pressured serial call.
                    values[next_index] = Context().run(validator, items[next_index])
                else:
                    future = pool.submit(Context().run, validator, items[next_index])
                    futures[future] = next_index, credit
                    reserved += credit
                next_index += 1
            if not futures:
                break  # Completed, or every earlier cell precedes the first failure.
            done, _ = wait(futures, return_when=FIRST_COMPLETED)
            for future in done:
                index, credit = futures.pop(future)
                reserved -= credit
                try:
                    values[index] = future.result()
                except BaseException as error:
                    failures[index] = error
            if failures:
                first = min(failures)
                for future, (index, _) in futures.items():
                    if index > first:
                        future.cancel()
        if failures:
            raise failures[min(failures)]
    return [values[index] for index in range(len(items))]
