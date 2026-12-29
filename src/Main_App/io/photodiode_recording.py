"""Read-only, native-clock photodiode review for continuous BioSemi and BrainVision sources."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from fractions import Fraction
from math import ceil, floor, isfinite
from numbers import Integral
from pathlib import Path
import re
from stat import S_ISREG

import numpy as np

from Main_App.io.bdf_format import BdfSignal, _read_header, decode_biosemi_status
from Main_App.io.brain_products import (
    _require_continuous_source, decode_brain_products_events, open_brain_products_recording,
)
from Main_App.io.brain_products_files import _linked_file, read_brainvision_header, source_files
from Main_App.io.photodiode import PhotodiodeMatch, _finite, detect_edges, match_edges
from Main_App.io.photodiode_thresholds import estimate_thresholds

_MAX_METADATA_BYTES = 8 * 1024 * 1024
_MAX_MARKERS = 100_000
_MAX_CHANNEL_VALUES = 262_144
_VOLT_UNITS = {"V", "mV", "uV", "µV", "nV"}


@dataclass(frozen=True)
class PhotodiodeSource:
    path: Path
    channels: tuple[str, ...]
    sfreq: float
    n_samples: int
    identity: tuple[tuple[str, int, int, int, int, int], ...]
    marker_codes: tuple[int, ...] = field(default=(), compare=False)


@dataclass(frozen=True)
class PhotodiodeReview:
    source: PhotodiodeSource
    channel: str
    marker_code: int
    low_uv: float
    high_uv: float
    polarity: str
    min_delay_ms: float
    max_delay_ms: float
    minimum_uv: float
    maximum_uv: float
    edge_count: int
    matches: tuple[PhotodiodeMatch, ...]
    threshold_method: str = "manual"
    held_low_byte: tuple[tuple[int, int], ...] = ()  # (marker sample, preceding Status word)


def _identity(root, members):
    rows = []
    for member in members:
        info = member.stat()
        if not S_ISREG(info.st_mode):
            raise ValueError("Select a recording file.")
        name = member.name if member.parent == root else member.relative_to(root).as_posix()
        rows.append((name, info.st_size, info.st_mtime_ns,
                     info.st_ctime_ns, info.st_dev, info.st_ino))
    return tuple(rows)


def _limit_metadata(path):
    if path.stat().st_size > _MAX_METADATA_BYTES:
        raise ValueError(f"Recording metadata exceeds the review limit of 8 MiB: {path.name}")


def _bdf_info(path, file_size):
    with path.open("rb") as stream:
        header, _ = _read_header(stream)
    if header.variant != "BDF":
        raise ValueError("Photodiode review requires a classic continuous BioSemi BDF. BDF+ is unsupported.")
    if not header.data_records or file_size != header.header_bytes + header.data_records * header.record_bytes:
        raise ValueError("The BDF recording is empty, truncated or has an incorrect record count.")
    counts = {signal.samples_per_record for signal in header.signals}
    if len(counts) != 1:
        raise ValueError("BDF channels must use one native sample grid. Resampling is unsupported.")
    if not any(signal.label == "Status" for signal in header.signals):
        raise ValueError("BioSemi photodiode review requires a recorded Status channel.")
    count, = counts
    seconds = float(header.record_duration)
    if not isfinite(seconds) or seconds <= 0 or not isfinite(count / seconds):
        raise ValueError("BDF record duration must give a finite, positive sampling rate.")
    # The native MNE BDF reader scales these ASCII voltage units to volts.
    sensors = {s.label: s for s in header.signals
               if s.label != "Status" and s.physical_dimension in {"V", "mV", "uV"}}
    return sensors, count / Fraction(header.record_duration), count * header.data_records, len(header.signals)


def _bdf_thresholds(sensor: BdfSignal, low_uv: float, high_uv: float) -> tuple[float, float]:
    """Resolve inclusive thresholds on the exact BDF voltage grid before comparing MNE floats."""
    low, high = _finite(low_uv, "Low threshold"), _finite(high_uv, "High threshold")
    if low >= high:
        raise ValueError("Use low < high and choose rising or falling polarity.")
    scale = {"V": 1_000_000, "mV": 1_000, "uV": 1}[sensor.physical_dimension]
    # Compare a quarter count into the gap between native levels. This avoids
    # conversion roundoff and leaves distinct limits even on adjacent codes.
    if scale == 1 and sensor.identity_scaling:
        return floor(low) + 0.25, ceil(high) - 0.25
    start, stop = sorted((Fraction(sensor.physical_minimum), Fraction(sensor.physical_maximum)))
    step = (stop - start) * scale / (sensor.digital_maximum - sensor.digital_minimum)
    zero = start * scale

    def level_index(bound: float, *, upper: bool) -> int:
        position = (Fraction(bound) - zero) / step
        nearest = round(position)
        # A recurring voltage can only be given as its nearest float.
        if float(zero + nearest * step) == bound:
            return nearest
        return ceil(position) if upper else floor(position)

    last_low = level_index(low, upper=False)
    first_high = level_index(high, upper=True)
    return float(zero + step * last_low + step / 4), float(zero + step * first_high - step / 4)


def _vhdr_channels(path):
    header = read_brainvision_header(path)
    if not header.has_section("Channel Infos") or not header.has_option("Common Infos", "MarkerFile"):
        raise ValueError("BrainVision header must declare Channel Infos and a marker file.")
    common = header["Common Infos"]
    if common.get("DataFormat", "").upper() != "BINARY":
        raise ValueError("Use binary BrainVision data for a bounded native-sample review.")
    _limit_metadata(_linked_file(path, common["MarkerFile"], path.parent, native_paths=True))
    # MNE defaults missing units to µV and can rename duplicate channels. Neither
    # assumption is appropriate for a sensor the user must identify and calibrate.
    names, voltage = set(), set()
    for definition in header["Channel Infos"].values():
        fields = definition.split(",")
        name = fields[0].replace(r"\1", ",")
        if name.casefold() in names:
            raise ValueError("BrainVision channel labels must be unique for photodiode review.")
        names.add(name.casefold())
        if len(fields) >= 4 and fields[3] in _VOLT_UNITS:
            try:
                resolution = float(fields[2])
            except ValueError:
                continue
            if isfinite(resolution) and resolution > 0:
                voltage.add(name)
    return voltage


@contextmanager
def _source(path, *, channel=None):
    import mne
    from contextlib import ExitStack

    path = Path(path).resolve(strict=True)
    ext = path.suffix.lower()
    if ext not in {".bdf", ".vhdr", ".bvrh"}:
        raise ValueError("Select a BioSemi .bdf or a BrainVision .vhdr or .bvrh recording.")
    initial_header = _identity(path.parent, (path,))[0]
    with ExitStack() as stack:
        raw = sensor = None
        if ext == ".bdf":
            members = (path,)
            # A recurring rate can move a flash outside an inclusive delay limit.
            sensors, rate, n_samples, width = _bdf_info(path, initial_header[1])
            sfreq = float(rate)
            channels = tuple(sensors)
            sensor = sensors.get(channel)
            if channel is not None and channel in channels:
                raw = stack.enter_context(mne.io.read_raw_bdf(
                    path, include=[channel, "Status"], stim_channel="Status", preload=False, verbose=False,
                ))
                if raw.n_times != n_samples or not np.isclose(raw.info["sfreq"], sfreq, atol=0, rtol=1e-12):
                    raise ValueError("The BDF reader grid disagrees with the recording header.")
            identity = _identity(path.parent, members)
        else:
            _limit_metadata(path)
            declared = _vhdr_channels(path) if ext == ".vhdr" else None
            members = source_files(path, native_paths=True)
            for metadata in (members[2], *members[3:]):
                _limit_metadata(metadata)
            identity = _identity(path.parent, members)
            raw = stack.enter_context(open_brain_products_recording(path, preload=False, synthesize_status=False))
            _require_continuous_source(raw, path)
            if declared is None:
                declared = raw.calibrated_voltage_channels
            channels = tuple(name for name, kind in zip(raw.ch_names, raw.get_channel_types(), strict=True)
                             if name.casefold() != "status" and kind != "stim" and name in declared)
            width, sfreq, n_samples = len(raw.ch_names), float(raw.info["sfreq"]), int(raw.n_times)
            rate = sfreq
        if initial_header != identity[0]:
            raise OSError("The recording header changed during inspection. Open the source again.")
        if not channels or (channel is not None and channel not in channels):
            raise ValueError("Select a calibrated sensor channel with a supported voltage unit.")
        if not np.isfinite(sfreq) or sfreq <= 0 or n_samples <= 0:
            raise ValueError("Review requires a finite positive sample rate and a nonempty recording.")
        yield PhotodiodeSource(path, channels, sfreq, n_samples, identity), raw, width, sensor, rate
        if _identity(path.parent, members) != identity:
            raise OSError("Recording files changed during photodiode review. Inspect the source again.")


def _preview_bdf_codes(source: PhotodiodeSource) -> tuple[int, ...]:
    """Read only the packed Status row of an initial, bounded set of records."""
    codes: set[int] = set()
    with source.path.open("rb") as stream:
        header, _ = _read_header(stream)
        offset = 0
        for signal in header.signals:
            if signal.label == "Status":
                break
            offset += signal.samples_per_record * 3
        remaining = min(1_000_000, source.n_samples, max(1, int(min(source.sfreq, 1_000_000) * 30)))
        for index in range(min(256, header.data_records)):
            count = min(remaining, signal.samples_per_record)
            stream.seek(header.header_bytes + index * header.record_bytes + offset)
            packed = stream.read(3 * count)
            if len(packed) != 3 * count:
                raise ValueError("The BDF Status preview is incomplete.")
            octets = np.frombuffer(packed, dtype=np.uint8).reshape(-1, 3).astype(np.uint32)
            words = octets[:, 0] | (octets[:, 1] << 8)
            codes.update(map(int, np.unique(words)))
            remaining -= count
            if not remaining or len(codes) > 128:
                break
    return tuple(sorted(codes - {0})[:128])


def inspect_photodiode_source(path: str | Path, *, include_marker_codes: bool = False) -> PhotodiodeSource:
    """List candidate voltage channels without preloading the signals."""
    with _source(path) as (source, raw, _width, _sensor, _rate):
        if not include_marker_codes:
            return source
        if raw is None:
            codes = _preview_bdf_codes(source)
        else:
            available = set()
            for name in raw.annotations.description:
                match = re.fullmatch(r"Stimulus/S\s*(\d+)", str(name))
                if match and len(match[1]) <= 8 and 0 < (code := int(match[1])) < 2**24:
                    available.add(code)
            codes = tuple(sorted(available)[:128])
        return replace(source, marker_codes=codes)


def review_photodiode(
    path: str | Path, *, channel: str, marker_code: int, low_uv: float | None, high_uv: float | None,
    polarity: str, min_delay_ms: float, max_delay_ms: float, should_cancel=None,
    expected_source: PhotodiodeSource | None = None,
) -> PhotodiodeReview:
    """Review one selected marker code and calibrated channel on their original grid."""
    if not isinstance(channel, str) or not channel.strip():
        raise ValueError("Select a recorded sensor channel.")
    if (low_uv is None) != (high_uv is None):
        raise ValueError("Enter both voltage thresholds or use automatic thresholds.")
    if isinstance(marker_code, bool) or not isinstance(marker_code, Integral) or not 0 < marker_code < 2**24:
        raise ValueError("Enter a positive integer marker code below 2^24.")

    def check_cancel():
        if should_cancel is not None and should_cancel():
            raise InterruptedError("Photodiode review cancelled.")

    check_cancel()
    with _source(path, channel=channel) as (source, raw, width, sensor, rate):
        if expected_source is not None and expected_source != source:
            raise ValueError("The selected recording changed. Inspect it again before review.")
        is_bdf = source.path.suffix.lower() == ".bdf"
        if is_bdf and marker_code > 65535:
            raise ValueError("BioSemi BDF uses trigger input codes from 1 to 65535.")
        match_edges((), (), sfreq=rate, min_delay_ms=min_delay_ms, max_delay_ms=max_delay_ms)
        markers = [] if is_bdf else decode_brain_products_events(raw, [marker_code])[:, 0].tolist()
        held_low_byte = []
        if len(markers) > _MAX_MARKERS:
            raise ValueError("The selected code exceeds the 100,000-marker review limit.")
        picks = [raw.ch_names.index(channel)]
        if is_bdf:
            picks.append(raw.ch_names.index("Status"))
        # Multiplexed readers may unpack every channel for a selected slice.
        step = max(1, min(65_536, _MAX_CHANNEL_VALUES // width))
        if sensor is not None and sensor.samples_per_record <= step:
            # MNE unpacks full BDF records. Avoid rereading a partial record.
            step -= step % sensor.samples_per_record
        starts = range(0, source.n_samples, step)

        def read_block(start):
            check_cancel()
            return raw.get_data(picks=picks, start=start, stop=min(start + step, source.n_samples))

        automatic = low_uv is None
        cached = []
        if automatic:
            window = min(2048, step)
            if source.n_samples <= 16 * window:
                # The full recording fits the preview budget. Keep its contiguous
                # transitions across read boundaries and reuse the same samples.
                cached = [read_block(start) for start in starts]
                previews = [np.concatenate([block[0] for block in cached]) * 1e6]
            else:
                previews = []
                for start in np.linspace(0, source.n_samples - window, 16, dtype=int):
                    check_cancel()
                    previews.append(raw.get_data(picks=picks[:1], start=int(start), stop=int(start) + window)[0] * 1e6)
            low_uv, high_uv = estimate_thresholds(previews)
        minimum, maximum = np.inf, -np.inf

        def blocks():
            nonlocal minimum, maximum
            previous = 0
            initial_epoch = True
            for index, start in enumerate(starts):
                data = cached[index] if cached else read_block(start)
                if is_bdf:
                    # The Toolbox BIDS Status table retains each nonzero change,
                    # including sample zero. Carry the previous value across reads.
                    status = data[1]
                    initial_epoch = decode_biosemi_status(status, initial_epoch=initial_epoch) == len(status)
                    active = status == marker_code
                    active[1:] &= ~active[:-1]
                    active[0] &= previous != marker_code
                    hits = np.flatnonzero(active)
                    if len(markers) + len(hits) > _MAX_MARKERS:
                        raise ValueError("The selected code exceeds the 100,000-marker review limit.")
                    # Studio's eight-bit code can be held while an auxiliary
                    # input changes. Preserve the full word and its predecessor.
                    if hits.size and marker_code & 255:
                        prior = status[hits - 1].astype(np.uint16)
                        if hits[0] == 0:
                            prior[0] = previous
                        for i in np.flatnonzero((prior & 255) == (marker_code & 255)):
                            held_low_byte.append((start + int(hits[i]), int(prior[i])))
                    markers.extend((hits + start).tolist())
                    previous = status[-1]
                signal_uv = data[0] * 1e6
                minimum = min(minimum, float(signal_uv.min()))
                maximum = max(maximum, float(signal_uv.max()))
                yield signal_uv

        low, high = (low_uv, high_uv) if sensor is None else _bdf_thresholds(sensor, low_uv, high_uv)
        edges = detect_edges(blocks(), low=low, high=high, polarity=polarity)
        check_cancel()
        if not markers:
            raise ValueError(f"Marker code {marker_code} was not found in this recording.")
        matches = match_edges(markers, edges, sfreq=rate,
                              min_delay_ms=min_delay_ms, max_delay_ms=max_delay_ms)
        if is_bdf and markers[0] == 0 and matches[0].status == "matched":
            # An active level at recording start has no observed entry edge.
            # Keep it in the candidate search so another marker cannot claim its light.
            first = replace(matches[0], status="ambiguous", edge_sample=None, latency_ms=None)
            matches = (first, *matches[1:])
        return PhotodiodeReview(source, channel, marker_code, low_uv, high_uv, polarity,
                                min_delay_ms, max_delay_ms, minimum, maximum, len(edges), matches,
                                "automatic" if automatic else "manual", tuple(held_low_byte))
