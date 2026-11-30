"""Interpret source producer results from a project source-map rebuild."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from .manifest_selection import (
    SOURCE_METHOD_ELORETA_VOLUME, SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD,
    SOURCE_METHOD_L2_MNE_SOURCE_PSD, SOURCE_METHOD_L2_MNE_SURFACE,
)


PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD = "l2_mne_source_psd"
PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD = "eloreta_volume_source_psd"
PROJECT_SOURCE_EXPORT_HAUK_ZSCORE = "hauk_zscore"
PROJECT_SOURCE_EXPORT_ELORETA_VOLUME = "eloreta_volume_hauk_zscore"
PROJECT_SOURCE_EXPORT_ALL_ZSCORE = "all_zscore"
PROJECT_SOURCE_EXPORT_DEFAULT_MODES = (
    PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD,
    PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD,
)
PROJECT_ZSCORE_MODEL_PARTICIPANT_FIRST = "participant_first"


@dataclass(frozen=True)
class ProjectSourceMapExportFailure:
    """One failed source-map export within a batch rebuild."""

    export_mode: str
    message: str


@dataclass(frozen=True)
class ProjectSourceMapExportBatchResult:
    """One user-facing source-map rebuild action, potentially spanning methods."""

    requested_modes: tuple[str, ...]
    results: tuple[object, ...]
    failures: tuple[ProjectSourceMapExportFailure, ...] = ()

    def _last_path(self, field: str) -> Path | None:
        for result in reversed(self.results):
            path = getattr(result, field, None)
            if isinstance(path, Path):
                return path
        return None

    @property
    def output_dir(self) -> Path | None:
        return self._last_path("output_dir")

    @property
    def manifest_path(self) -> Path | None:
        return self._last_path("manifest_path")


_EXPORT_LABELS = {
    PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD: "Hauk-informed time-domain L2-MNE source maps",
    PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD: "Hauk-informed time-domain eLORETA volume source maps",
    PROJECT_SOURCE_EXPORT_HAUK_ZSCORE: "legacy amplitude-derived L2-MNE source maps",
    PROJECT_SOURCE_EXPORT_ELORETA_VOLUME: "legacy amplitude-derived eLORETA volume source maps",
}


def _source_export_mode_label(export_mode: str) -> str:
    return _EXPORT_LABELS.get(export_mode, "source maps")


@dataclass(frozen=True)
class SourceBuildSummary:
    manifests: tuple[Path, ...]
    output_dir: Path
    selected_method: str
    status: str
    variant: str
    partial_failure: bool


def _result_items(result: object, field: str, fallback: object | None = None) -> tuple:
    return tuple(getattr(result, field, getattr(fallback, field, ())) or ())


def summarize_source_build(
    result: object, *, selected_method: str, include_flagged_subjects: bool, logger: logging.Logger,
) -> SourceBuildSummary | None:
    """Describe completed methods and unique omissions across historical and current exporters."""
    results = result.results if isinstance(result, ProjectSourceMapExportBatchResult) else (result,)
    failures = result.failures if isinstance(result, ProjectSourceMapExportBatchResult) else ()
    manifests: list[Path] = []
    method_ids: list[str] = []
    output_dir = None
    total_payload_count = 0
    participants: set[str] = set()
    ineligible: set[str] = set()
    omissions: set[tuple[str, str]] = set()
    for exported in results:
        manifest = getattr(exported, "manifest_path", None)
        directory = getattr(exported, "output_dir", None)
        if not isinstance(manifest, Path) or not isinstance(directory, Path):
            continue
        output_dir = directory
        manifests.append(manifest)
        producer = getattr(exported, "producer_result", None)
        payload_count = len(_result_items(producer, "payloads"))
        total_payload_count += payload_count
        method = str(getattr(producer, "method_id", ""))
        if method:
            method_ids.append(method)
        inputs = getattr(exported, "project_inputs", None)
        excluded = _result_items(exported, "source_ineligible_participants")
        missing = _result_items(exported, "source_condition_omissions", inputs)
        for participant_id in _result_items(exported, "included_participants"):
            if identifier := str(participant_id).strip():
                participants.add(identifier)
        for item in excluded:
            if identifier := str(getattr(item, "participant_id", "")).strip():
                ineligible.add(identifier)
        for item in missing:
            participant = str(getattr(item, "participant_id", "")).strip()
            condition = str(getattr(item, "condition_id", "")).strip()
            if participant and condition:
                omissions.add((participant, condition))
        logger.info(
            "loreta_project_source_maps_export_complete",
            extra={
                "manifest_path": str(manifest), "method_id": method, "condition_count": payload_count,
                "include_flagged_subjects": include_flagged_subjects,
                "zscore_model": str(getattr(exported, "export_model", PROJECT_ZSCORE_MODEL_PARTICIPANT_FIRST)),
                "flagged_subject_count": len(_result_items(exported, "flagged_subjects", inputs)),
                "excluded_subject_count": len(_result_items(exported, "excluded_subjects", inputs)),
                "source_ineligible_participant_count": len(excluded), "source_condition_omission_count": len(missing),
            },
        )
    if output_dir is None:
        return None
    if failures:
        failure_labels = ", ".join(_source_export_mode_label(failure.export_mode) for failure in failures)
        status_variant = "warning"
        status_text = (
            f"Prepared {total_payload_count} source-map condition summaries, but {failure_labels} failed. "
            "Loaded available regenerated maps."
        )
    elif omissions or ineligible:
        status_variant = "warning"
        eligible_text = f" using condition-specific cohorts from {len(participants)} participant(s)" if participants else ""
        omission_parts = []
        if omissions:
            omission_parts.append(f"Omitted {len(omissions)} unavailable participant-condition input(s)")
        if ineligible:
            omission_parts.append(f"excluded {len(ineligible)} participant(s) from every source condition")
        status_text = (
            f"Prepared {total_payload_count} source-map condition summaries{eligible_text}. "
            + "; ".join(omission_parts)
            + ". See the validation report. Loaded regenerated maps."
        )
    else:
        status_variant = "success"
        status_text = (
            "Prepared Hauk-informed time-domain source-space z-score maps for "
            f"{total_payload_count} condition summaries. Loaded regenerated maps."
        )
    selected_method = _preferred_method(selected_method, manifests, method_ids)
    return SourceBuildSummary(tuple(manifests), output_dir, selected_method, status_text, status_variant, bool(failures))


def _preferred_method(preferred_method: str, manifests: list[Path], method_ids: list[str]) -> str:
    if len(manifests) > 1:
        supported = {SOURCE_METHOD_L2_MNE_SOURCE_PSD, SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD,
                     SOURCE_METHOD_L2_MNE_SURFACE, SOURCE_METHOD_ELORETA_VOLUME}
        return preferred_method if preferred_method in supported else SOURCE_METHOD_L2_MNE_SOURCE_PSD
    methods = " ".join(method_ids).lower()
    manifest = str(manifests[0]).lower()
    if "eloreta_volume_hauk_source_psd" in methods or "eloreta_volume_hauk_source_psd" in manifest:
        return SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD
    if "eloreta" in methods or "eloreta" in manifest:
        return SOURCE_METHOD_ELORETA_VOLUME
    if "source_psd" in methods or "source psd" in methods:
        return SOURCE_METHOD_L2_MNE_SOURCE_PSD
    return SOURCE_METHOD_L2_MNE_SURFACE
