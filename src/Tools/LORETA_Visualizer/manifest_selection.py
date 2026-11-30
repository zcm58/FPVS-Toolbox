"""Select methods, conditions and exact summaries from prepared source manifests."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .comparison_selection import METRIC_Z_SCORE
from .prepared_payload_importer import PreparedSourceManifestEntry


SOURCE_METHOD_L2_MNE_SOURCE_PSD = "l2_mne_source_psd"
SOURCE_METHOD_L2_MNE_SURFACE = "l2_mne_surface"
SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD = "eloreta_volume_source_psd"
SOURCE_METHOD_ELORETA_VOLUME = "eloreta_volume"
SOURCE_METHOD_PREPARED = "prepared_source"
SOURCE_METHOD_OPTIONS: tuple[tuple[str, str], ...] = (
    ("L2-MNE cortical source PSD", SOURCE_METHOD_L2_MNE_SOURCE_PSD),
    (
        "eLORETA volumetric source PSD (Toolbox extension)",
        SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD,
    ),
    ("Legacy amplitude-derived L2-MNE", SOURCE_METHOD_L2_MNE_SURFACE),
    ("Legacy amplitude-derived eLORETA", SOURCE_METHOD_ELORETA_VOLUME),
)
SOURCE_SUMMARY_RAW_MEAN = "mean"
SOURCE_SUMMARY_MEDIAN = "median"
SOURCE_SUMMARY_TRIMMED_MEAN = "trimmed_mean"
SOURCE_SUMMARY_DIRECT = "__source_map__"
SOURCE_SUMMARY_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Raw mean z-score", SOURCE_SUMMARY_RAW_MEAN),
    ("Median z-score", SOURCE_SUMMARY_MEDIAN),
    ("20% trimmed mean z-score", SOURCE_SUMMARY_TRIMMED_MEAN),
)
SOURCE_SUMMARY_ORDER = tuple(summary_id for _label, summary_id in SOURCE_SUMMARY_OPTIONS)


@dataclass
class _ManifestConditionGroup:
    condition_id: str
    label: str
    entries_by_summary: dict[str, PreparedSourceManifestEntry]


@dataclass
class _ManifestMethodGroup:
    method_id: str
    label: str
    condition_groups: dict[str, _ManifestConditionGroup]


def _source_summary_label(summary_id: str, metric: str = METRIC_Z_SCORE) -> str:
    for label, candidate_id in SOURCE_SUMMARY_OPTIONS:
        if candidate_id == summary_id:
            return label if metric == METRIC_Z_SCORE else label.replace(" z-score", "")
    return "Source map"


def _source_method_label(method_id: str) -> str:
    for label, candidate_id in SOURCE_METHOD_OPTIONS:
        if candidate_id == method_id:
            return label
    return "Prepared source"


def _manifest_entry_source_method_id(entry: PreparedSourceManifestEntry) -> str:
    metadata = entry.metadata
    identifiers = (
        metadata.get("source_method"),
        metadata.get("producer_method"),
        metadata.get("base_producer_method"),
        metadata.get("source_model"),
        entry.label,
        entry.condition_id,
    )
    joined = " ".join(str(value).lower() for value in identifiers if value is not None)
    if "eloreta" in joined and "source_psd" in joined:
        return SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD
    if "eloreta" in joined:
        return SOURCE_METHOD_ELORETA_VOLUME
    if "source_psd" in joined:
        return SOURCE_METHOD_L2_MNE_SOURCE_PSD
    if "l2_mne" in joined or "l2-mne" in joined or "hauk_zscore" in joined:
        return SOURCE_METHOD_L2_MNE_SURFACE
    return SOURCE_METHOD_PREPARED


def _manifest_entry_summary_id(entry: PreparedSourceManifestEntry) -> str:
    summary_id = str(entry.metadata.get("participant_zscore_aggregation", "")).strip().lower()
    if summary_id in SOURCE_SUMMARY_ORDER:
        return summary_id
    return SOURCE_SUMMARY_DIRECT


def _manifest_entry_raw_id(entry: PreparedSourceManifestEntry) -> str:
    condition_id = str(entry.condition_id).strip()
    manifest_match = re.match(r"^manifest:\d+:(?P<raw_id>.+)$", condition_id)
    if manifest_match is not None:
        return manifest_match.group("raw_id")
    return condition_id


def _manifest_entry_condition_id(entry: PreparedSourceManifestEntry) -> str:
    cell_id = entry.metadata.get("source_cell_id")
    if isinstance(cell_id, str) and cell_id.strip():
        return cell_id.strip()
    summary_id = _manifest_entry_summary_id(entry)
    condition_id = _manifest_entry_raw_id(entry)
    if summary_id != SOURCE_SUMMARY_DIRECT:
        suffixes = {
            SOURCE_SUMMARY_RAW_MEAN: ("_raw_mean", "_mean"),
            SOURCE_SUMMARY_MEDIAN: ("_median",),
            SOURCE_SUMMARY_TRIMMED_MEAN: ("_20_trimmed_mean", "_trimmed_mean"),
        }.get(summary_id, (f"_{summary_id}",))
        for suffix in suffixes:
            if condition_id.endswith(suffix):
                return condition_id[: -len(suffix)] or condition_id
    return condition_id


def _manifest_entry_condition_label(entry: PreparedSourceManifestEntry) -> str:
    canonical_label = entry.metadata.get("source_cell_label")
    if isinstance(canonical_label, str) and canonical_label.strip():
        return canonical_label.strip()
    label = str(entry.label).strip()
    if _manifest_entry_summary_id(entry) == SOURCE_SUMMARY_DIRECT:
        return label
    return re.sub(
        r"\s+(raw mean|median|\d+%\s+trimmed mean)\s+z-score$",
        "",
        label,
        flags=re.IGNORECASE,
    ).strip() or label


def _group_manifest_conditions(
    entries: tuple[PreparedSourceManifestEntry, ...],
) -> dict[str, _ManifestConditionGroup]:
    groups: dict[str, _ManifestConditionGroup] = {}
    for entry in entries:
        condition_id = _manifest_entry_condition_id(entry)
        summary_id = _manifest_entry_summary_id(entry)
        group = groups.get(condition_id)
        if group is None:
            group = _ManifestConditionGroup(condition_id, _manifest_entry_condition_label(entry), {})
            groups[condition_id] = group
        if summary_id in group.entries_by_summary:
            summary_id = entry.condition_id
        group.entries_by_summary[summary_id] = entry
    return groups


def _group_manifest_methods(
    entries: tuple[PreparedSourceManifestEntry, ...],
) -> dict[str, _ManifestMethodGroup]:
    grouped_entries: dict[str, list[PreparedSourceManifestEntry]] = {}
    for entry in entries:
        grouped_entries.setdefault(_manifest_entry_source_method_id(entry), []).append(entry)
    return {
        method_id: _ManifestMethodGroup(method_id, _source_method_label(method_id), _group_manifest_conditions(tuple(items)))
        for method_id, items in grouped_entries.items()
    }


def _ordered_source_summary_ids(group: _ManifestConditionGroup) -> tuple[str, ...]:
    known = [summary_id for summary_id in SOURCE_SUMMARY_ORDER if summary_id in group.entries_by_summary]
    unknown = [summary_id for summary_id in group.entries_by_summary if summary_id not in SOURCE_SUMMARY_ORDER]
    return tuple(known + unknown)


def exact_summary_entries(
    groups: dict[str, _ManifestConditionGroup], summary_id: str,
) -> tuple[tuple[str, PreparedSourceManifestEntry], ...]:
    """Return only conditions that contain this summary, in manifest order."""
    return tuple(
        (condition_id, group.entries_by_summary[summary_id])
        for condition_id, group in groups.items()
        if summary_id in group.entries_by_summary
    )
