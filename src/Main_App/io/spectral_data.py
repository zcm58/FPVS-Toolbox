"""Lossless, uncompressed spectral arrays owned by a processed workbook.

Only a workbook's explicit ``Spectral Data`` declaration selects a companion.
Legacy workbooks continue using their physical spectral worksheets.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
import json
import math
from pathlib import Path
import tempfile as tempfile  # Existing publication-failure injection point.
from time import perf_counter
import zipfile

import numpy as np
import pandas as pd

from Main_App.io import xlsx_worksheet as _xlsx
from Main_App.io.companion_schema import (
    SPECTRAL_COMPANION_VERSION, SPECTRAL_SHEET_NAMES, SpectralDataError, spectral_descriptor as _descriptor,
)
from Main_App.io.companion_store import SPECTRAL_STORE
from Main_App.io.numpy_companion import NPZ_READ_ERRORS, member_signature, open_npz_archive, open_verified_schema, read_npz_array

SPECTRAL_MANIFEST_SHEET = SPECTRAL_STORE.sheet
_MAX_CACHED_COMPANIONS = 4
# Keep the metadata for a full multi-condition study across ordered passes.
_MAX_CACHED_VERIFICATIONS = 1536
_MAX_CACHED_HEADER_LABELS = 262_144


@dataclass(frozen=True)
class _SpectralPayload:
    descriptor: dict
    columns: dict[str, tuple[str, ...]]
    electrodes: dict[str, np.ndarray]
    values: dict[str, np.ndarray]
    metadata: dict
    workbook_signature: object
    companion_signature: object
    members: tuple = ()


def _json_default(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"Spectral metadata cannot encode {type(value).__name__}.")


def _json_text(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=_json_default)


@lru_cache(maxsize=1)
def _label_parts() -> tuple[np.ndarray, np.ndarray]:
    # Build the 10,000 possible fractional parts once, without a Python loop over bins.
    prefix = np.array([f".{i:02d}" for i in range(100)])
    suffix = np.array([f"{i:02d}_Hz" for i in range(100)])
    return np.arange(10_000).astype("U4"), np.strings.add(prefix[:, None], suffix).ravel()


def _format_frequency_names(raw: bytes) -> np.ndarray:
    axis = np.frombuffer(raw, dtype=np.float64)
    # The common four-decimal grid is strictly increasing after rounding.
    # Four-place ties are exactly representable in binary at multiples of
    # 1/32 Hz. Use Python formatting when multiplication itself creates a tie.
    scaled = axis * 10_000
    rounded = np.rint(scaled)
    ties = axis[np.abs(scaled - rounded) == 0.5] * 32
    if (len(axis) >= 128 and not np.signbit(axis[0]) and rounded[-1] < 100_000_000
            and np.all(np.diff(rounded) > 0) and np.all(ties == np.rint(ties))):
        whole, fraction = np.divmod(rounded.astype(np.uint32), 10_000)
        integers, decimals = _label_parts()
        return np.strings.add(integers[whole], decimals[fraction])
    numeric = axis.tolist()
    for places in range(4, 13):
        labels = tuple(f"{value:.{places}f}_Hz" for value in numeric)
        if len(labels) == len(set(labels)):
            return np.asarray(labels, dtype=np.str_)
    raise SpectralDataError(
        "The realized FFT grid cannot be represented by unique workbook frequency "
        "headers through 12 decimal places."
    )


# A cohort repeatedly uses the same target and FullFFT grids. Retain only
# deterministic labels, never participant values or an unbounded axis.
_cached_frequency_names = lru_cache(maxsize=4)(_format_frequency_names)


def _native_labels(frequencies: np.ndarray) -> np.ndarray:
    axis = np.asarray(frequencies, dtype=np.float64)
    render = _cached_frequency_names if axis.size <= 65_536 else _format_frequency_names
    return render(axis.tobytes())


def frequency_column_names(frequencies: np.ndarray) -> tuple[str, ...]:
    """Use four-decimal labels when unique and expand only to avoid collisions."""
    return tuple(_native_labels(frequencies).tolist())


def oddball_bin_from_labels(frequencies: Sequence[float], rate: float) -> int | None:
    """Locate one oddball bin on an increasing, zero-based FullFFT axis."""
    radius = 5e-5 + math.ulp(rate)
    k = bisect_left(frequencies, rate - radius)
    if k == 0 or bisect_right(frequencies, rate + radius) != k + 1:
        return None
    # Only a decimal midpoint can have two different four-place labels.
    # Do not bless one edited label just because it is half a decimal away.
    for harmonic, label in enumerate(frequencies[k::k], 1):
        target = harmonic * rate
        if abs(abs(label - target) - 5e-5) > 2 * math.ulp(target):
            continue
        # Recover the exact half-step before formatting a recurring rate
        # (e.g. H27 of 55/96 Hz is 15.46875 Hz).
        midpoint = round(target * 20_000) / 20_000
        if label == round(midpoint, 4):
            continue
        # rfftfreq evaluates 1 / (N * (1 / fs)). Rounding each operation
        # can shift the spacing by a few ulps relative to rate / k.
        step = rate / k
        for shift in (0, -1, 1, -2, 2, -3, 3):
            spacing = step + shift * math.ulp(step)
            if all(round(i * spacing, 4) == f for i, f in enumerate(frequencies)):
                return k
        return None
    return k


def _check_grid_labels(columns: np.ndarray, grid: np.ndarray | None) -> None:
    labels = columns[1:]
    if grid is not None and np.array_equal(labels, _native_labels(grid)):
        return  # The rendered labels already passed the uniqueness check.
    columns = columns.tolist()
    if len(set(columns)) != len(columns):
        raise SpectralDataError("Invalid spectral array dimensions or types for FullFFT.")
    if grid is None or not any(label.endswith("_Hz") for label in columns):
        return  # Generic matrices do not necessarily declare frequency labels.
    # Additional digits and omitted trailing zeroes are valid if they still identify this bin.
    for label, hz in zip(columns[1:], grid.tolist(), strict=True):
        number = label.removesuffix("_Hz")
        try:
            displayed = float(number)
        except ValueError as exc:
            raise SpectralDataError(f"Invalid FullFFT frequency label {label!r}.") from exc
        places = max(4, len(number.partition(".")[2]))
        if (not label.endswith("_Hz") or "_" in number
                or (displayed != hz and displayed != float(f"{hz:.{places}f}"))):
            raise SpectralDataError(f"FullFFT column {label!r} conflicts with its exact frequency grid.")


def _sampling_grid(metadata: Mapping, width: int, grid: np.ndarray | None) -> np.ndarray | None:
    """Validate a supplied FullFFT axis or derive it from the recorded sample grid."""
    if "sampling_frequency_hz" not in metadata or "fft_sample_count" not in metadata:
        return grid
    rate = metadata["sampling_frequency_hz"]
    samples = metadata["fft_sample_count"]
    try:
        hz, count = float(rate), int(samples)
    except (TypeError, ValueError, OverflowError) as exc:
        raise SpectralDataError("Invalid FullFFT sampling metadata.") from exc
    if (isinstance(rate, (bool, np.bool_)) or isinstance(samples, (bool, np.bool_))
            or not math.isfinite(hz) or hz <= 0 or count <= 0 or count != samples
            or count // 2 + 1 != width):
        raise SpectralDataError("Invalid FullFFT sampling rate or sample count for its width.")
    expected = np.fft.rfftfreq(count, d=1.0 / hz)
    if grid is None:
        return expected
    if np.array_equal(grid, expected):
        return grid
    # Permit arithmetic roundoff but retain the original exact values.
    if grid.shape != expected.shape or not np.allclose(
        grid, expected, rtol=8 * np.finfo(np.float64).eps, atol=0,
    ):
        raise SpectralDataError("FullFFT frequencies conflict with the sampling rate or sample count.")
    return grid


def _has_flags(cells: np.ndarray) -> bool:
    return cells.dtype.kind == "b" or (
        cells.dtype.kind == "O" and any(isinstance(v, (bool, np.bool_)) for v in cells.flat)
    )


def _spectral_values(frame: pd.DataFrame, name: str) -> np.ndarray:
    # Slicing a mixed frame can copy its entire numeric block. Drop the label
    # column on a shallow copy so the read-only ZIP writer can borrow that block.
    # Below 1 MiB, copying is cheaper than checking for shared storage.
    if len(frame) * (len(frame.columns) - 1) >= 131_072:
        raw = frame.copy(deep=False)
        del raw[raw.columns[0]]
        values = raw.to_numpy(copy=False)
        if (values.dtype == np.dtype(np.float64)
                and (values.flags.c_contiguous or values.flags.f_contiguous)
                and np.shares_memory(values, frame.iloc[:, 1].to_numpy(copy=False))):
            return values
        del raw, values

    # Strided inputs need the original slice and conversion to preserve NPY
    # storage order. Mixed types also need the original flag and numeric checks.
    raw = frame.iloc[:, 1:]
    if _has_flags(raw.to_numpy(copy=False)):
        raise SpectralDataError(f"{name} contains boolean flags in spectral values.")
    try:
        return raw.to_numpy(dtype=np.float64, copy=True)
    except (TypeError, ValueError) as exc:
        raise SpectralDataError(f"{name} contains nonnumeric spectral values.") from exc


def _spectral_arrays(
    frames: Mapping[str, pd.DataFrame], sheets: list[str], metadata: Mapping | None,
) -> Iterator[tuple[str, np.ndarray]]:
    """Yield the ordered NPZ members and release each sheet before converting the next."""
    for index, name in enumerate(sheets):
        frame = frames[name]
        columns = [str(column) for column in frame.columns]
        if not columns or columns[0] != "Electrode" or len(set(columns)) != len(columns):
            raise SpectralDataError(f"{name} must have unique columns starting with Electrode.")
        if frame.empty or len(columns) < 2 or frame.iloc[:, 0].isna().any():
            raise SpectralDataError(f"{name} must contain electrode labels and spectral values.")
        electrodes = np.asarray(frame.iloc[:, 0].astype(str).tolist(), dtype=np.str_)
        if any(not label.strip() for label in electrodes) or len(set(electrodes)) != len(electrodes):
            raise SpectralDataError(f"{name} electrode labels must be nonempty and unique.")
        values = _spectral_values(frame, name)
        names = np.asarray(columns, dtype=np.str_)
        if index == 0:
            fullfft_width = values.shape[1]
            fullfft_columns = names
        yield f"sheet{index}_columns", names
        yield f"sheet{index}_electrodes", electrodes
        yield f"sheet{index}_values", values
        del values
    details = dict(metadata or {})
    frequency_grid = details.pop("frequencies_hz", None)
    if frequency_grid is not None:
        if not isinstance(frequency_grid, np.ndarray):
            frequency_grid = np.asarray(frequency_grid, dtype=object)
        if _has_flags(frequency_grid):
            raise SpectralDataError("Boolean flags cannot identify exact FullFFT frequencies.")
    grid = _sampling_grid(
        details, fullfft_width,
        None if frequency_grid is None else np.asarray(frequency_grid, dtype=np.float64),
    )
    if grid is not None and (grid.shape != (fullfft_width,) or not np.isfinite(grid).all()):
        raise SpectralDataError("Exact FullFFT frequencies do not match its spectral columns.")
    if grid is not None:
        _check_grid_labels(fullfft_columns, grid)
    metadata_json = np.asarray(_json_text({
        "version": SPECTRAL_COMPANION_VERSION, "sheets": sheets, "metadata": details,
        "has_exact_fullfft_frequencies": grid is not None,
    }), dtype=np.str_)
    if grid is not None:
        yield "fullfft_frequencies_hz", grid
    yield "metadata_json", metadata_json


def write_spectral_companion(
    workbook_path: str | Path,
    frames: Mapping[str, pd.DataFrame],
    *,
    metadata: Mapping | None = None,
) -> dict:
    """Atomically publish immutable float64 arrays beside their workbook."""

    workbook = Path(workbook_path)
    if SPECTRAL_SHEET_NAMES[0] not in frames or any(name not in SPECTRAL_SHEET_NAMES for name in frames):
        raise SpectralDataError("Spectral frames must contain FullFFT and optionally FullSNR.")
    sheets = [name for name in SPECTRAL_SHEET_NAMES if name in frames]
    input_error = None

    def validated_arrays():
        nonlocal input_error
        try:
            yield from _spectral_arrays(frames, sheets, metadata)
        except Exception as exc:
            # A later ZIP close failure must not replace the original input error.
            input_error = exc
            raise

    arrays = validated_arrays()
    try:
        return _publish_spectral_archive(workbook, sheets, arrays)
    except Exception as exc:
        archive_error = exc
    if input_error is not None:
        raise input_error
    # A write can fail before validation finishes. Invalid inputs historically
    # take priority, even when the destination is unavailable or out of space.
    for _key, array in arrays:
        del array
    raise archive_error


def _publish_spectral_archive(workbook: Path, sheets: list[str], arrays: Iterator[tuple[str, np.ndarray]]) -> dict:
    def write_arrays(stream):
        # Match np.savez's member order, NPY encoding and ZIP64 local headers.
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
            for key, array in arrays:
                with archive.open(f"{key}.npy", "w", force_zip64=True) as member:
                    np.lib.format.write_array(member, array, allow_pickle=False)
                del array

    return SPECTRAL_STORE.publish(workbook, sheets, write_arrays)


def spectral_manifest_frame(descriptor: Mapping) -> pd.DataFrame:
    """Return the small declaration to write as the ``Spectral Data`` sheet."""

    validated = _descriptor(descriptor)
    return pd.DataFrame({"Field": list(validated), "Value": [_json_text(value) for value in validated.values()]})


_read_manifest = SPECTRAL_STORE.read_manifest


def _companion_location(workbook: Path, descriptor: Mapping) -> tuple:
    identity = _descriptor(descriptor)
    parent = workbook.parent.resolve()
    path = parent / identity["path"]
    if path.resolve().parent != parent:
        raise SpectralDataError("Spectral companion resolves outside its workbook directory.")
    workbook_signature = _xlsx.workbook_signature(workbook)
    signature = _xlsx.workbook_signature(path)
    if signature is None or signature.size_bytes != identity["size_bytes"]:
        raise SpectralDataError(f"Spectral companion is missing or has changed: {path.name}")
    key = (workbook_signature, signature, _json_text(identity))
    return identity, path, workbook_signature, signature, key


def _dense_shape(container: zipfile.ZipFile, key: str) -> tuple[int, ...]:
    """Validate a dense member's header and byte length without allocating it."""
    member = container.getinfo(f"{key}.npy")
    with container.open(member) as stream:
        version = np.lib.format.read_magic(stream)
        if version == (1, 0):
            shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
        elif version == (2, 0):
            shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
        else:
            raise SpectralDataError("Unsupported spectral array format version.")
        if (dtype != np.dtype(np.float64) or len(shape) != 2
                or member.file_size != stream.tell() + math.prod(shape) * dtype.itemsize):
            raise SpectralDataError("Invalid spectral array dimensions, type, or byte length.")
    return shape


def _companion_payload(workbook: Path, descriptor: Mapping, *, expected_workbook: object = None) -> _SpectralPayload:
    identity, path, workbook_signature, signature, key = _companion_location(workbook, descriptor)
    if expected_workbook is not None and workbook_signature != expected_workbook:
        raise SpectralDataError("Spectral data changed while it was being read; retry the operation.")
    cache = _xlsx.ACTIVE_READ_CACHE.get()
    if cache is not None and key in cache.spectral_payloads:
        cache.spectral_payloads.move_to_end(key)
        return cache.spectral_payloads[key]
    try:
        with path.open("rb") as stream:
            with open_verified_schema(
                stream, identity,
                SpectralDataError(f"Spectral companion checksum does not match: {path.name}"),
            ) as (archive, previously_checked):
                metadata_array = read_npz_array(archive, "metadata_json")
                if metadata_array.dtype.kind != "U" or metadata_array.shape != ():
                    raise SpectralDataError("Invalid spectral archive metadata.")
                manifest = json.loads(metadata_array.item())
                del metadata_array
                if not isinstance(manifest, dict):
                    raise SpectralDataError("Invalid spectral archive metadata.")
                if manifest.get("version") != SPECTRAL_COMPANION_VERSION or manifest.get("sheets") != identity["sheets"]:
                    raise SpectralDataError("Spectral archive disagrees with its workbook declaration.")
                has_grid = manifest.get("has_exact_fullfft_frequencies", False)
                if not isinstance(has_grid, bool) or has_grid != ("fullfft_frequencies_hz" in archive.files):
                    raise SpectralDataError("Invalid exact FullFFT frequency grid metadata.")
                columns, electrodes = {}, {}
                for index, name in enumerate(identity["sheets"]):
                    labels = read_npz_array(archive, f"sheet{index}_columns")
                    if index == 0:
                        fullfft_columns = labels
                    rows = read_npz_array(archive, f"sheet{index}_electrodes")
                    if not previously_checked:
                        shape = _dense_shape(archive.zip, f"sheet{index}_values")
                        if (labels.dtype.kind != "U" or rows.dtype.kind != "U" or labels.ndim != 1 or rows.ndim != 1
                                or len(labels) < 2 or labels[0] != "Electrode"
                                or shape != (len(rows), len(labels) - 1)):
                            raise SpectralDataError(f"Invalid spectral array dimensions or types for {name}.")
                    # Check the decoded labels we retain, avoiding a separate
                    # iteration that boxes every frequency as a NumPy scalar.
                    header = tuple(labels.tolist())
                    if not previously_checked and (
                        (index != 0 and len(set(header)) != len(header)) or len(set(rows.tolist())) != len(rows)
                    ):
                        raise SpectralDataError(f"Invalid spectral array dimensions or types for {name}.")
                    columns[name], electrodes[name] = header, rows
                    rows.setflags(write=False)
                metadata = manifest.get("metadata")
                if not isinstance(metadata, dict):
                    raise SpectralDataError("Invalid spectral metadata.")
                if "frequencies_hz" in metadata:
                    raise SpectralDataError("Exact FullFFT frequencies must be stored in the grid array.")
                if has_grid:
                    grid = read_npz_array(archive, "fullfft_frequencies_hz")
                    if grid.dtype != np.dtype(np.float64) or grid.shape != (len(columns[SPECTRAL_SHEET_NAMES[0]]) - 1,) or not np.isfinite(grid).all():
                        raise SpectralDataError("Invalid exact FullFFT frequency grid.")
                    if not previously_checked:
                        _sampling_grid(metadata, len(grid), grid)
                        _check_grid_labels(fullfft_columns, grid)
                    # Keep DataFrame attrs comparable by pandas concatenation;
                    # the authoritative NPZ grid remains exact float64 data.
                    metadata["frequencies_hz"] = grid.tolist()
                elif "sampling_frequency_hz" in metadata and "fft_sample_count" in metadata:
                    raise SpectralDataError("FullFFT sampling metadata is missing its frequency grid.")
                elif not previously_checked:
                    _check_grid_labels(fullfft_columns, None)
                members = member_signature(archive.zip)
    except NPZ_READ_ERRORS as exc:
        if isinstance(exc, SpectralDataError):
            raise
        raise SpectralDataError(f"Cannot read spectral companion {path.name}: {exc}") from exc
    if _xlsx.workbook_signature(path) != signature or _xlsx.workbook_signature(workbook) != workbook_signature:
        raise SpectralDataError("Spectral data changed while it was being read; retry the operation.")
    payload = _SpectralPayload(identity, columns, electrodes, {}, metadata, workbook_signature, signature, members)
    if cache is not None:
        # Repeated grids share immutable header tuples; keep no dense arrays in
        # the longer-lived verification cache after the four-payload LRU evicts.
        for name, header in columns.items():
            for verified in cache.spectral_verified_headers.values():
                if verified.get(name) == header:
                    columns[name] = verified[name]
                    break
        cache.spectral_verified_headers[key] = dict(columns)
        cache.spectral_verified_headers.move_to_end(key)
        while (
            len(cache.spectral_verified_headers) > _MAX_CACHED_VERIFICATIONS
            or sum({
                id(header): len(header)
                for verified in cache.spectral_verified_headers.values()
                for header in verified.values()
            }.values()) > _MAX_CACHED_HEADER_LABELS
        ):
            cache.spectral_verified_headers.popitem(last=False)
        cache.spectral_payloads[key] = payload
        while len(cache.spectral_payloads) > _MAX_CACHED_COMPANIONS:
            cache.spectral_payloads.popitem(last=False)
    return payload


def _checked_companion_path(workbook: Path, payload: _SpectralPayload) -> Path:
    path = workbook.parent.resolve() / payload.descriptor["path"]
    if (_xlsx.workbook_signature(path) != payload.companion_signature
            or _xlsx.workbook_signature(workbook) != payload.workbook_signature):
        raise SpectralDataError("Spectral data changed while it was being read; retry the operation.")
    return path


def _sheet_values(workbook: Path, payload: _SpectralPayload, sheet_name: str) -> np.ndarray:
    """Load only the requested, already schema-validated dense sheet."""
    path = _checked_companion_path(workbook, payload)
    if sheet_name not in payload.values:
        index = payload.descriptor["sheets"].index(sheet_name)
        try:
            with path.open("rb") as stream, open_npz_archive(stream) as archive:
                if member_signature(archive.zip) != payload.members:
                    raise SpectralDataError(f"Spectral companion member checksum or layout changed: {path.name}")
                data = read_npz_array(archive, f"sheet{index}_values")
            if data.dtype != np.dtype(np.float64) or data.shape != (
                len(payload.electrodes[sheet_name]), len(payload.columns[sheet_name]) - 1,
            ):
                raise SpectralDataError(f"Invalid spectral array dimensions or types for {sheet_name}.")
            _checked_companion_path(workbook, payload)
        except NPZ_READ_ERRORS as exc:
            if isinstance(exc, SpectralDataError):
                raise
            raise SpectralDataError(f"Cannot read spectral values in {path.name}: {exc}") from exc
        data.setflags(write=False)
        payload.values[sheet_name] = data
    return payload.values[sheet_name]


def _verified_headers(workbook: Path, descriptor: Mapping) -> dict[str, tuple[str, ...]]:
    # The key rechecks both current file signatures and the exact declaration.
    # Only a completed full checksum/schema/grid validation populates this map.
    _identity, _path, _workbook_signature, _signature, key = _companion_location(workbook, descriptor)
    cache = _xlsx.ACTIVE_READ_CACHE.get()
    if cache is not None and key in cache.spectral_verified_headers:
        cache.spectral_verified_headers.move_to_end(key)
        return cache.spectral_verified_headers[key]
    return _companion_payload(workbook, descriptor).columns


def validate_spectral_companion(workbook_path: str | Path, descriptor: Mapping) -> dict:
    """Validate a declaration relative to the intended workbook directory."""

    return deepcopy(_companion_payload(Path(workbook_path), descriptor).descriptor)


def spectral_companion_identity(workbook_path: str | Path) -> dict | None:
    """Return validated identity; only undeclared legacy workbooks return None."""

    workbook = Path(workbook_path)
    return _identity_from_descriptor(workbook, _read_manifest(workbook))


def _identity_from_descriptor(workbook: Path, descriptor: dict | None) -> dict | None:
    if descriptor is None:
        return None
    _verified_headers(workbook, descriptor)
    return deepcopy(descriptor)


def read_spectral_sheet_header(workbook_path: str | Path, *, sheet_name: str = SPECTRAL_SHEET_NAMES[0]) -> list[object]:
    workbook = Path(workbook_path)
    descriptor = _read_manifest(workbook)
    if descriptor is None:
        return _xlsx.read_worksheet_header(workbook, sheet_name=sheet_name)
    columns = _verified_headers(workbook, descriptor)
    if sheet_name not in columns:
        raise SpectralDataError(f"Spectral companion has no sheet named {sheet_name!r}.")
    return list(columns[sheet_name])


def _detached_metadata(payload: _SpectralPayload) -> dict:
    # The decoded float64 grid only contains immutable floats. Detach its
    # list once, without visiting thousands of individual bins in deepcopy.
    grid = payload.metadata.get("frequencies_hz")
    memo = {id(grid): grid.copy()} if grid is not None else {}
    return deepcopy(payload.metadata, memo)


def read_full_fft_layout(workbook_path: str | Path) -> tuple[list[object], dict]:
    """Read column labels and exact grid metadata together before selecting bins."""
    workbook = Path(workbook_path)
    sheet = SPECTRAL_SHEET_NAMES[0]
    payload = _declared_sheet(workbook, sheet)
    if payload is None:
        return _xlsx.read_worksheet_header(workbook, sheet_name=sheet), {}
    return list(payload.columns[sheet]), _detached_metadata(payload)


def _declared_sheet(workbook: Path, sheet_name: str) -> _SpectralPayload | None:
    # Publication can replace the declaration while its old companion remains intact.
    signature = _xlsx.workbook_signature(workbook)
    descriptor = _read_manifest(workbook)
    if descriptor is None:
        return None
    if signature is None:
        raise SpectralDataError("Spectral data changed while it was being read; retry the operation.")
    payload = _companion_payload(workbook, descriptor, expected_workbook=signature)
    if sheet_name not in payload.columns:
        raise SpectralDataError(f"Spectral companion has no sheet named {sheet_name!r}.")
    return payload


def read_spectral_sheet_selected_columns(
    workbook_path: str | Path,
    *,
    sheet_name: str = SPECTRAL_SHEET_NAMES[0],
    required_columns: Sequence[str],
    require_all: bool = True,
    included_electrodes_upper: set[str] | None = None,
    electrode_column: str = "Electrode",
    timing_details: dict[str, float] | None = None,
) -> pd.DataFrame:
    started = perf_counter()
    workbook = Path(workbook_path)
    payload = _declared_sheet(workbook, sheet_name)
    if payload is None:
        return _xlsx.read_worksheet_selected_columns(
            workbook, sheet_name=sheet_name, required_columns=required_columns, require_all=require_all,
            included_electrodes_upper=included_electrodes_upper, electrode_column=electrode_column, timing_details=timing_details,
        )
    frame = _select_sheet_columns(
        workbook, payload, sheet_name, required_columns, require_all=require_all,
        included_electrodes_upper=included_electrodes_upper, electrode_column=electrode_column,
    )
    _xlsx.add_timing_detail(timing_details, "spectral_companion", started)
    return frame


def _select_sheet_columns(
    workbook: Path,
    payload: _SpectralPayload,
    sheet_name: str,
    required_columns: Sequence[str],
    *,
    require_all: bool = True,
    included_electrodes_upper: set[str] | None = None,
    electrode_column: str = "Electrode",
) -> pd.DataFrame:
    columns = payload.columns[sheet_name]
    requested = _xlsx.unique_requested_columns(required_columns)
    rows = payload.electrodes[sheet_name]
    if included_electrodes_upper is None and tuple(requested) == columns:
        # Detach the complete float64 block once and keep each column contiguous.
        values = _sheet_values(workbook, payload, sheet_name)
        frame = pd.DataFrame(values.copy(order="F"), columns=columns[1:], copy=False)
        frame.insert(0, "Electrode", rows)
    else:
        positions = dict.fromkeys(requested, -1)
        for index, label in enumerate(columns):
            if label in positions:
                positions[label] = index
        missing = [column for column, index in positions.items() if index < 0]
        if require_all and missing:
            raise _xlsx.MissingXlsxColumnsError(sheet_name, missing)
        if included_electrodes_upper is not None and electrode_column != "Electrode":
            raise _xlsx.MissingXlsxColumnsError(sheet_name, [electrode_column])
        mask = slice(None) if included_electrodes_upper is None else np.asarray([
            str(label).upper().strip() in included_electrodes_upper for label in rows
        ])
        selected = [column for column, index in positions.items() if index >= 0]
        numeric = [column for column in selected if column != "Electrode"]
        if numeric:
            values = _sheet_values(workbook, payload, sheet_name)
            indices = [positions[column] - 1 for column in numeric]
            # Gather directly into the detached block pandas will return.
            if included_electrodes_upper is None:
                block = values.T[indices]
            else:
                block = values.T[np.ix_(indices, np.arange(len(rows))[mask])]
            frame = pd.DataFrame(block.T, columns=numeric, copy=False)
        else:
            frame = pd.DataFrame()
        if "Electrode" in selected:
            frame.insert(selected.index("Electrode"), "Electrode", rows[mask])
    frame.attrs["spectral_metadata"] = _detached_metadata(payload)
    return frame


def read_spectral_sheet(workbook_path: str | Path, *, sheet_name: str = SPECTRAL_SHEET_NAMES[0]) -> pd.DataFrame:
    """Read the complete stored sheet without recomputing any spectral values."""

    if _xlsx.ACTIVE_READ_CACHE.get() is None:
        with _xlsx.xlsx_read_cache_scope():
            return read_spectral_sheet(workbook_path, sheet_name=sheet_name)
    workbook = Path(workbook_path)
    payload = _declared_sheet(workbook, sheet_name)
    if payload is not None:
        return _select_sheet_columns(workbook, payload, sheet_name, payload.columns[sheet_name])
    return _xlsx.read_worksheet_selected_columns(
        workbook, sheet_name=sheet_name,
        required_columns=_xlsx.read_worksheet_header(workbook, sheet_name=sheet_name),
    )


__all__ = [
    "SPECTRAL_COMPANION_VERSION", "SPECTRAL_MANIFEST_SHEET", "SPECTRAL_SHEET_NAMES", "SpectralDataError",
    "write_spectral_companion", "spectral_manifest_frame", "spectral_companion_identity", "validate_spectral_companion",
    "read_full_fft_layout", "read_spectral_sheet", "read_spectral_sheet_header", "read_spectral_sheet_selected_columns",
]
