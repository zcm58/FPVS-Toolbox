"""Publish a new, self-describing occurrence table for one timing review."""

from __future__ import annotations

import csv
import os
from pathlib import Path
from statistics import median
from collections.abc import Callable
from typing import TYPE_CHECKING

from Main_App.io.atomic_write import atomic_write

if TYPE_CHECKING:
    from Main_App.io.photodiode_recording import PhotodiodeReview


def _label(text: str) -> str:
    # Recording and channel names are text, even when opened in a spreadsheet.
    if text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _report_destination(path: Path | str, suffix: str) -> Path:
    target = Path(path)
    if target.suffix.lower() != suffix or (os.name == "nt" and os.path.isreserved(target)):
        raise ValueError(f"Choose a new {suffix} file for the timing report.")
    if target.exists():
        raise FileExistsError(f"Choose a new filename. {target.name} already exists.")
    return target


def write_photodiode_csv(path: Path | str, report: PhotodiodeReview) -> None:
    """Stream the reviewed rows; concurrent exports cannot replace an existing file."""
    target = _report_destination(path, ".csv")
    preceding = dict(report.held_low_byte)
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
            *(("previous_status_if_low_byte_held",) if preceding else ()),
        ))
        settings = (
            _label(report.source.path.name), _label(report.channel), report.source.sfreq,
            report.source.n_samples, report.marker_code, report.polarity, report.low_uv,
            report.high_uv, report.min_delay_ms, report.max_delay_ms,
            report.minimum_uv, report.maximum_uv, report.edge_count,
        )
        for occurrence, match in enumerate(report.matches, start=1):
            row = (*settings, occurrence, match.marker_sample, match.candidate_count,
                   match.status, match.edge_sample, match.latency_ms)
            writer.writerow((*row, preceding.get(match.marker_sample)) if preceding else row)


def write_photodiode_workbook(
    path: Path | str, report: PhotodiodeReview, *, should_cancel: Callable[[], bool] | None = None,
) -> None:
    """Write the summary and individual occurrences into one new Excel workbook."""
    from xlsxwriter import Workbook

    target = _report_destination(path, ".xlsx")
    preceding = dict(report.held_low_byte)

    def check_cancel() -> None:
        if should_cancel is not None and should_cancel():
            raise InterruptedError("Report canceled.")

    check_cancel()
    with atomic_write(target, binary=True, replace=os.rename if os.name == "nt" else os.link) as stream:
        with Workbook(stream, {"constant_memory": True, "strings_to_formulas": False,
                               "strings_to_urls": False}) as book:
            summary = book.add_worksheet("Overview")
            detail = book.add_worksheet("Marker details")
            heading = book.add_format({"bold": True, "font_color": "white", "bg_color": "#175B60"})
            milliseconds = book.add_format({"num_format": "0.000"})
            detail.freeze_panes(1, 2)
            detail.set_column(0, 5, 21)
            detail.write_row(0, 0, ("Occurrence", "Result", "Delay (ms)", "Marker sample",
                                    "Light transition sample", "Possible transitions"), heading)
            if preceding:
                detail.set_column(6, 6, 38)
                detail.write(0, 6, "Previous Status if low byte held", heading)
            delays = []
            counts = {"matched": 0, "missing": 0, "ambiguous": 0}
            for index, match in enumerate(report.matches, start=1):
                if index % 256 == 0:
                    check_cancel()
                detail.write_row(index, 0, (index, match.status.capitalize()))
                if match.latency_ms is not None:
                    detail.write_number(index, 2, match.latency_ms, milliseconds)
                    delays.append(match.latency_ms)
                detail.write_row(index, 3, (match.marker_sample, match.edge_sample, match.candidate_count))
                if match.marker_sample in preceding:
                    detail.write_number(index, 6, preceding[match.marker_sample])
                counts[match.status] += 1
            detail.autofilter(0, 0, len(report.matches), 6 if preceding else 5)
            summary.hide_gridlines(2)
            summary.set_column(0, 0, 32)
            summary.set_column(1, 1, 76)
            warning = ()
            if preceding:
                noun = "marker" if len(preceding) == 1 else "markers"
                warning = (
                    ("Check trigger inputs", f"{len(preceding):,} {noun} changed only on inputs 9–16."),
                    ("Before using the median", "Check the previous Status in Marker details if Studio used inputs 1–8."),
                )
            overview = (
                ("Photodiode timing", "Result"),
                ("Recording", report.source.path.name),
                *warning,
                ("Markers reviewed", len(report.matches)),
                ("Matched", counts["matched"]),
                ("Missing", counts["missing"]),
                ("Ambiguous", counts["ambiguous"]),
                ("Median delay (ms)", median(delays) if delays else "No unique matches"),
                ("Reading the delay", "Positive means light followed the marker. Only matched markers contribute."),
                ("Why a marker is missing", "No qualifying light transition occurred in the selected time window."),
                ("Why a marker is ambiguous", "Multiple transitions, competing markers or an active BDF code at start."),
                ("Review settings", "Value"),
                ("Sensor channel", report.channel),
                ("Trigger code", report.marker_code),
                ("Light transition", report.polarity.capitalize()),
                ("Threshold selection", report.threshold_method.capitalize()),
                ("Low threshold (µV)", report.low_uv),
                ("High threshold (µV)", report.high_uv),
                ("Earliest delay (ms)", report.min_delay_ms),
                ("Latest delay (ms)", report.max_delay_ms),
                ("Sampling rate (Hz)", report.source.sfreq),
                ("Recording length (samples)", report.source.n_samples),
                ("Sensor minimum (µV)", report.minimum_uv),
                ("Sensor maximum (µV)", report.maximum_uv),
                ("Light transitions detected", report.edge_count),
            )
            for row, (label, value) in enumerate(overview):
                style = heading if label in {"Photodiode timing", "Review settings"} else None
                summary.write(row, 0, label, style)
                summary.write(row, 1, value, milliseconds if label == "Median delay (ms)" else style)
        check_cancel()
