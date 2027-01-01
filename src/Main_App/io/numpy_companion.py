"""Checksum a NumPy result archive before reading its declared arrays."""

from contextlib import contextmanager
import hashlib
from io import BytesIO
import os
from pathlib import Path
from types import SimpleNamespace
from typing import BinaryIO
from zipfile import BadZipFile, ZipFile

import numpy as np

from Main_App.io.companion_schema import checked_schema


# A worker holds at most one such buffer during archive validation. Larger
# spectra retain the streaming checksum path regardless of cohort size.
_MAX_BUFFER_BYTES = 16 * 1024 * 1024
NPZ_READ_ERRORS = (OSError, ValueError, KeyError, TypeError, EOFError, BadZipFile, NotImplementedError)


def read_npz_array(archive, key: str) -> np.ndarray:
    """NumPy can return plain bytes or raise TypeError for a non-NPY member."""
    try:
        value = archive[key]
    except TypeError as exc:
        raise BadZipFile(f"Invalid array member {key}: {exc}") from exc
    if not isinstance(value, np.ndarray):
        raise BadZipFile(f"Invalid array member {key}.")
    return value


def open_npz_archive(stream: BinaryIO):
    """Use only the lazy ZIP reader, even when a deferred file has been replaced."""
    if stream.read(4) not in (b"PK\x03\x04", b"PK\x05\x06"):
        raise ValueError("NPZ checksum validation requires a ZIP archive.")
    try:
        return np.lib.npyio.NpzFile(stream, allow_pickle=False)
    except NotImplementedError as exc:
        raise BadZipFile(f"Unsupported NPZ directory: {exc}") from exc


def member_signature(directory: ZipFile) -> tuple[tuple[str, int, int], ...]:
    """Detect live ZIP member changes after the archive's SHA-256 check.

    An in-place rewrite can preserve a file's stat fields and carry fresh,
    internally valid CRCs. Compare the directory with the verified one before
    NumPy reads a deferred array and ZIP checks its data against that CRC.
    """
    return tuple((info.filename, info.file_size, info.CRC) for info in directory.infolist())


def validation_buffer_bytes(size_bytes: int, *, limit: int | None = None) -> int:
    """Size of the optional in-memory archive during this validation."""
    if limit is None:
        limit = _MAX_BUFFER_BYTES
    return size_bytes if 0 < size_bytes <= limit else 0


def _read_buffer(stream: BinaryIO, size_bytes: int, checksum_error: ValueError) -> BytesIO:
    contents = stream.read(size_bytes + 1)
    if len(contents) != size_bytes:
        raise checksum_error
    return BytesIO(contents)


@contextmanager
def open_verified_npz(stream: BinaryIO, size_bytes: int, expected_sha256: str, checksum_error: ValueError,
                      *, buffer_limit: int | None = None):
    """Parse admitted archives from the same file bytes that passed the checksum."""
    with open_verified_npz_with_buffer_status(
        stream, size_bytes, expected_sha256, checksum_error, buffer_limit,
    ) as (archive, _):
        yield archive


@contextmanager
def open_verified_schema(stream: BinaryIO, identity: dict, checksum_error: ValueError):
    """Expose a prior schema check only for freshly hashed, immutable input."""
    with open_verified_npz_with_buffer_status(
        stream, identity["size_bytes"], identity["sha256"], checksum_error,
    ) as (archive, immutable):
        with checked_schema(identity, immutable=immutable) as previously_checked:
            yield archive, previously_checked


@contextmanager
def _stream_verified_npz(stream: BinaryIO, size_bytes: int, expected_sha256: str, checksum_error: ValueError):
    """Index the ZIP once, then recheck the exact directory bytes after hashing."""
    reads = []

    def remember(size=-1):
        offset = stream.tell()
        data = stream.read(size)
        reads.append((offset, data))
        return data

    def verify():
        stream.seek(0)
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha256 or stream.seek(0, 2) != size_bytes:
            raise checksum_error

    reader = SimpleNamespace(read=remember, seek=stream.seek, tell=stream.tell, seekable=stream.seekable)
    try:
        archive = open_npz_archive(reader)
    except (BadZipFile, ValueError):
        verify()  # Preserve the checksum diagnosis when the directory itself changed.
        raise
    with archive:
        reader.read = stream.read
        verify()
        while reads:
            offset, data = reads.pop()
            stream.seek(offset)
            if stream.read(len(data)) != data:
                raise checksum_error
        yield archive


@contextmanager
def open_verified_npz_with_buffer_status(
    stream: BinaryIO, size_bytes: int, expected_sha256: str, checksum_error: ValueError, buffer_limit: int | None = None,
):
    """Yield the validated NPZ and whether its reads use the verified memory snapshot."""
    source = stream
    try:
        if validation_buffer_bytes(size_bytes, limit=buffer_limit):
            try:
                source = _read_buffer(stream, size_bytes, checksum_error)
                digest = hashlib.file_digest(source, "sha256")
            except MemoryError:
                if source is not stream:
                    source.close()
                source = stream
                stream.seek(0)
        if source is stream:
            with _stream_verified_npz(stream, size_bytes, expected_sha256, checksum_error) as archive:
                yield archive, False
            return
        if digest.hexdigest() != expected_sha256:
            raise checksum_error
        source.seek(0)
        with open_npz_archive(source) as archive:
            yield archive, True
    finally:
        if source is not stream:
            source.close()


def open_replaceable_companion(path: Path) -> BinaryIO:
    """Read live bytes while another process can still rename or replace the file."""
    # An unbuffered handle cannot serve stale read-ahead across sheet boundaries.
    if os.name != "nt":
        return path.open("rb", buffering=0)

    def opener(name: str, flags: int) -> int:
        import _winapi
        import msvcrt

        # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE. Ordinary
        # Python open() on Windows denies rename until the last reader closes.
        handle = _winapi.CreateFile(name, _winapi.GENERIC_READ, 7, 0, _winapi.OPEN_EXISTING, 0, 0)
        try:
            return msvcrt.open_osfhandle(handle, flags | os.O_BINARY)
        except BaseException:
            _winapi.CloseHandle(handle)
            raise

    return open(path, "rb", buffering=0, opener=opener)
