"""Publish a new, self-describing occurrence table for one timing review."""

from __future__ import annotations

import csv
import os
from pathlib import Path
from typing import TYPE_CHECKING

from Main_App.io.atomic_write import atomic_write

if TYPE_CHECKING:
    from Main_App.io.photodiode_recording import PhotodiodeReview


def _label(text: str) -> str:
    # Recording and channel names are text, even when opened in a spreadsheet.
    if text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def write_photodiode_csv(path: Path | str, report: PhotodiodeReview) -> None:
    """Stream the reviewed rows; concurrent exports cannot replace an existing file."""
    target = Path(path)
    if target.suffix.lower() != ".csv" or (os.name == "nt" and os.path.isreserved(target)):
        raise ValueError("Choose a new .csv file for the timing report.")
    if target.exists():
        raise FileExistsError(f"Choose a new filename. {target.name} already exists.")
    # Windows rename refuses an existing target. On POSIX a hard link gives
    # the same exclusive publication; atomic_write cleans up the staging name.
    publish = os.rename if os.name == "nt" else os.link
    with atomic_write(target, replace=publish) as stream:
        writer = csv.writer(stream, lineterminator="\n", quoting=csv.QUOTE_ALL)
        writer.writerow((
            "recording", "channel", "sampling_hz", "recording_samples", "marker_code",
            "polarity", "low_uv", "high_uv", "min_delay_ms", "max_delay_ms",
            "observed_min_uv", "observed_max_uv", "detected_edges", "occurrence",
            "marker_sample", "candidate_count", "status", "edge_sample", "latency_ms",
        ))
        settings = (
            _label(report.source.path.name), _label(report.channel), report.source.sfreq,
            report.source.n_samples, report.marker_code, report.polarity, report.low_uv,
            report.high_uv, report.min_delay_ms, report.max_delay_ms,
            report.minimum_uv, report.maximum_uv, report.edge_count,
        )
        for occurrence, match in enumerate(report.matches, start=1):
            writer.writerow((*settings, occurrence, match.marker_sample, match.candidate_count,
                             match.status, match.edge_sample, match.latency_ms))
