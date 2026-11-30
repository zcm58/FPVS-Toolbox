"""Read and verify the processing-owned harmonic selection used by released exports."""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
from pathlib import Path
import re

import pandas as pd

from Main_App.exports.analysis_ready_schema import HARMONIC_SELECTION_SHEET, SELECTION_SUMMARY_SHEET
from Tools.Stats.io.harmonic_selection_export import build_harmonic_selection_frames


def load_selection_frames(
    project_root: Path,
    *,
    selection_metadata: Mapping[str, object] | None,
    expected_release_fingerprint: str,
) -> tuple[dict[str, pd.DataFrame], str]:
    accepted_metadata = _load_current_processing_selection_metadata(project_root)
    source = "processing-time metadata"
    if selection_metadata is None:
        selection_metadata = accepted_metadata
        source = "saved processing-time metadata"
    elif _semantic_metadata_json(selection_metadata) != _semantic_metadata_json(
        accepted_metadata
    ):
        raise RuntimeError(
            "Analysis-ready export rejected caller-supplied harmonic metadata "
            "because it differs from the current persisted accepted selection."
        )
    recorded_release = str(
        selection_metadata.get("final_release_receipt_fingerprint") or ""
    )
    if recorded_release != expected_release_fingerprint:
        raise RuntimeError(
            "Analysis-ready export requires harmonic selection produced from "
            "the current QC-20 final-release receipt. Recalculate harmonics."
        )
    frames = build_harmonic_selection_frames(selection_metadata)
    return {str(name): frame.copy() for name, frame in frames.items()}, source


def _load_current_processing_selection_metadata(
    project_root: Path,
) -> dict[str, object]:
    from Main_App.processing.harmonic_selection_qc import (
        load_processing_harmonic_selection_metadata,
    )
    from Main_App.projects.project import Project

    return load_processing_harmonic_selection_metadata(Project.load(project_root))


def _semantic_metadata_json(value: Mapping[str, object]) -> str:
    try:
        return json.dumps(
            dict(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=True,
        )
    except (TypeError, ValueError) as error:
        raise RuntimeError("Harmonic selection metadata is not serializable.") from error


def selection_frame(
    frames: Mapping[str, pd.DataFrame],
    *candidate_names: str,
) -> pd.DataFrame:
    wanted = {normalized_header(name) for name in candidate_names}
    for name, frame in frames.items():
        if normalized_header(name) in wanted:
            return frame.copy()
    return pd.DataFrame()


def selected_harmonics_from_frames(
    frames: Mapping[str, pd.DataFrame],
) -> list[float]:
    harmonic_frame = selection_frame(
        frames,
        "Harmonic_Selection",
        HARMONIC_SELECTION_SHEET,
    )
    frequencies: list[float] = []
    if not harmonic_frame.empty:
        frequency_column = find_column(
            harmonic_frame,
            "requested_harmonic_hz",
            "harmonic_hz",
            "harmonic (hz)",
            "requested_frequency_hz",
        )
        included_column = find_column(
            harmonic_frame,
            "included_in_summation",
            "included in summed bca",
            "included",
        )
        if frequency_column is not None and included_column is not None:
            for _, row in harmonic_frame.iterrows():
                if not _truthy(row.get(included_column)):
                    continue
                frequency = finite_float(row.get(frequency_column))
                if frequency is not None and frequency > 0:
                    frequencies.append(frequency)

    summary = selection_frame(
        frames,
        "Selection_Summary",
        SELECTION_SUMMARY_SHEET,
    )
    item_column = find_column(summary, "Summary Item", "Item")
    value_column = find_column(summary, "Value")
    if item_column is not None and value_column is not None:
        accepted_items = {
            normalized_header("Included harmonic frequencies (Hz)"),
            normalized_header("Selected harmonics (Hz)"),
        }
        for _, row in summary.iterrows():
            if normalized_header(row.get(item_column)) not in accepted_items:
                continue
            frequencies.extend(_frequency_list(row.get(value_column)))
    return sorted({round(float(value), 4) for value in frequencies})


def find_column(frame: pd.DataFrame, *candidates: str) -> object | None:
    lookup = {normalized_header(column): column for column in frame.columns}
    for candidate in candidates:
        column = lookup.get(normalized_header(candidate))
        if column is not None:
            return column
    return None


def normalized_header(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _frequency_list(value: object) -> list[float]:
    if isinstance(value, (list, tuple, set)):
        values = value
    else:
        values = re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", str(value or ""))
    frequencies: list[float] = []
    for item in values:
        number = finite_float(item)
        if number is not None and number > 0:
            frequencies.append(number)
    return frequencies


def finite_float(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return bool(value)
    return str(value or "").strip().casefold() in {
        "1",
        "true",
        "yes",
        "y",
        "included",
    }
