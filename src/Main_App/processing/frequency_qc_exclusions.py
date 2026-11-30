"""Decode saved frequency-domain QC exclusions without running a project review."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

FREQUENCY_DOMAIN_QC_DECISION_VERSION = "frequency_qc_review_decision_v2"
DECISION_RETAIN = "retain"
# Retained for reading historical receipts.
DECISION_EXCLUDE_CONDITION_ELECTRODE = "exclude_condition_electrode"
DECISION_INTERPOLATE_CONDITION_ELECTRODE = "interpolate_condition_electrode"
DECISION_EXCLUDE_CONDITION = "exclude_condition"
DECISION_EXCLUDE_RECORDING = "exclude_recording"
DECISION_EXCLUDE_PARTICIPANT = "exclude_participant"
REVIEW_DECISIONS = (
    DECISION_RETAIN,
    DECISION_INTERPOLATE_CONDITION_ELECTRODE,
    DECISION_EXCLUDE_CONDITION,
    DECISION_EXCLUDE_RECORDING,
    DECISION_EXCLUDE_PARTICIPANT,
)
WARNING_REASON_UNUSUAL_VALUES = "Unusual frequency-domain values"
WARNING_REASON_NOISY_SPECTRUM = "Noisy spectrum"
WARNING_REASON_KNOWN_ACQUISITION = "Known acquisition issue"
WARNING_REASON_OTHER = "Other reviewed concern"
MANUAL_EXCLUSION_REASONS = (
    WARNING_REASON_UNUSUAL_VALUES,
    WARNING_REASON_NOISY_SPECTRUM,
    WARNING_REASON_KNOWN_ACQUISITION,
    WARNING_REASON_OTHER,
)


@dataclass(frozen=True)
class FrequencyDomainExclusions:
    excluded_participants: frozenset[str]
    auto_excluded_participants: frozenset[str]
    manual_excluded_participants: frozenset[str]
    auto_excluded_electrodes_by_participant: dict[str, frozenset[str]]
    downstream_outputs_stale: bool
    excluded_recordings: frozenset[str] = frozenset()
    auto_excluded_recordings: frozenset[str] = frozenset()
    manual_excluded_recordings: frozenset[str] = frozenset()
    auto_excluded_electrodes_by_recording: dict[str, frozenset[str]] = field(
        default_factory=dict
    )
    excluded_participant_conditions: frozenset[tuple[str, str]] = frozenset()
    excluded_recording_conditions: frozenset[tuple[str, str]] = frozenset()
    excluded_electrodes_by_participant_condition: dict[
        tuple[str, str], frozenset[str]
    ] = field(default_factory=dict)
    excluded_electrodes_by_recording_condition: dict[
        tuple[str, str], frozenset[str]
    ] = field(default_factory=dict)


def frequency_domain_exclusions_from_state(
    state: Mapping[str, object],
) -> FrequencyDomainExclusions:
    """Resolve an already-read QC state using the same active-decision guards."""

    return frequency_domain_exclusions_from_rows(
        state=state,
        decisions=review_decisions_from_state(state),
        manual_entries=manual_entries_from_state(state),
        manual_recording_entries=manual_recording_entries_from_state(state),
    )


def frequency_domain_exclusions_from_rows(
    *,
    state: Mapping[str, object],
    decisions: Sequence[Mapping[str, object]],
    manual_entries: Sequence[Mapping[str, object]],
    manual_recording_entries: Sequence[Mapping[str, object]],
) -> FrequencyDomainExclusions:
    manual_participants = {
        normalize_participant_id(entry.get("participant_id"))
        for entry in manual_entries
        if normalize_participant_id(entry.get("participant_id"))
    }
    manual_recordings = {
        normalize_recording_id(entry.get("recording_id"))
        for entry in manual_recording_entries
        if normalize_recording_id(entry.get("recording_id"))
    }
    participant_conditions: set[tuple[str, str]] = set()
    recording_conditions: set[tuple[str, str]] = set()
    for decision in decisions:
        if is_roi_frequency_qc_entry(decision):
            continue
        action = str(decision.get("decision") or "")
        participant_id = normalize_participant_id(decision.get("participant_id"))
        recording_id = normalize_recording_id(decision.get("recording_id"))
        condition = str(decision.get("condition") or "").strip()
        if action == DECISION_EXCLUDE_PARTICIPANT and participant_id:
            manual_participants.add(participant_id)
        elif action == DECISION_EXCLUDE_RECORDING and recording_id:
            manual_recordings.add(recording_id)
        elif action == DECISION_EXCLUDE_CONDITION:
            if recording_id and condition:
                recording_conditions.add((recording_id, condition))
            elif participant_id and condition:
                participant_conditions.add((participant_id, condition))
    return FrequencyDomainExclusions(
        excluded_participants=frozenset(manual_participants),
        auto_excluded_participants=frozenset(),
        manual_excluded_participants=frozenset(manual_participants),
        auto_excluded_electrodes_by_participant={},
        downstream_outputs_stale=bool(state.get("downstream_outputs_stale", False)),
        excluded_recordings=frozenset(manual_recordings),
        auto_excluded_recordings=frozenset(),
        manual_excluded_recordings=frozenset(manual_recordings),
        auto_excluded_electrodes_by_recording={},
        excluded_participant_conditions=frozenset(participant_conditions),
        excluded_recording_conditions=frozenset(recording_conditions),
    )


def is_roi_frequency_qc_entry(row: Mapping[str, object]) -> bool:
    """Identify retired ROI review evidence, including historical decision rows."""

    if str(row.get("roi") or "").strip():
        return True
    if any(
        str(row.get(key) or "").strip().casefold().replace("-", "_")
        in {"roi", "condition_roi", "participant_condition_roi", "recording_condition_roi"}
        for key in ("scope", "decision_scope", "target_type", "target_scope")
    ):
        return True
    metric = str(row.get("metric") or "").strip().casefold()
    finding_type = str(row.get("finding_type") or "").strip().casefold()
    if "roi" in metric.split("_") or "roi" in finding_type.split("_"):
        return True
    if (
        finding_type == "cohort_relative_summed_bca_context"
        and not str(row.get("electrode") or "").strip()
    ):
        return True
    evidence = row.get("evidence")
    return isinstance(evidence, Mapping) and is_roi_frequency_qc_entry(
        {"electrode": row.get("electrode"), **evidence}
    )


def review_decisions_from_state(
    state: Mapping[str, object],
    *, include_retired_roi: bool = False,
) -> list[dict[str, object]]:
    if not bool(state.get("review_complete")):
        return []
    normalized: list[dict[str, object]] = []
    for raw in iter_mapping_entries(state.get("review_decisions")):
        if not include_retired_roi and is_roi_frequency_qc_entry(raw):
            continue
        row = dict(raw)
        if row.get("version") != FREQUENCY_DOMAIN_QC_DECISION_VERSION:
            continue
        recorded = str(row.pop("decision_fingerprint", "") or "")
        reviewed_at = row.pop("reviewed_at", None)
        if not recorded or hash_payload(row) != recorded:
            continue
        row["decision_fingerprint"] = recorded
        if reviewed_at not in (None, ""):
            row["reviewed_at"] = reviewed_at
        normalized.append(row)
    return sorted(
        normalized,
        key=lambda item: str(item.get("finding_fingerprint") or ""),
    )


def manual_entries_from_state(state: Mapping[str, object]) -> list[dict[str, object]]:
    return normalize_manual_entries(state.get("manual_participant_exclusions"))


def manual_recording_entries_from_state(
    state: Mapping[str, object],
) -> list[dict[str, object]]:
    return normalize_manual_recording_entries(state.get("manual_recording_exclusions"))


def normalize_manual_entries(value: object) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for item in iter_mapping_entries(value):
        pid = normalize_participant_id(item.get("participant_id"))
        if not pid:
            continue
        reason = str(item.get("reason") or WARNING_REASON_UNUSUAL_VALUES)
        if reason not in MANUAL_EXCLUSION_REASONS and reason != "No reason provided":
            reason = WARNING_REASON_UNUSUAL_VALUES
        entry = {
            "participant_id": pid,
            "reason": reason,
            "source": str(item.get("source") or "manual_qc_review"),
        }
        if item.get("added_at"):
            entry["added_at"] = str(item.get("added_at"))
        if item.get("updated_at"):
            entry["updated_at"] = str(item.get("updated_at"))
        entries.append(entry)
    return sorted(entries, key=lambda entry: entry["participant_id"])


def normalize_manual_recording_entries(value: object) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for item in iter_mapping_entries(value):
        recording_id = str(item.get("recording_id") or "").strip()
        if not recording_id:
            continue
        reason = str(item.get("reason") or WARNING_REASON_UNUSUAL_VALUES)
        if reason not in MANUAL_EXCLUSION_REASONS and reason != "No reason provided":
            reason = WARNING_REASON_UNUSUAL_VALUES
        entry: dict[str, object] = {
            "recording_id": recording_id,
            "participant_id": str(item.get("participant_id") or "").strip(),
            "session_id": str(item.get("session_id") or ""),
            "reason": reason,
            "source": str(item.get("source") or "manual_qc_review"),
        }
        if item.get("added_at"):
            entry["added_at"] = str(item.get("added_at"))
        if item.get("updated_at"):
            entry["updated_at"] = str(item.get("updated_at"))
        entries.append(entry)
    return sorted(entries, key=lambda entry: str(entry["recording_id"]).casefold())


def iter_mapping_entries(value: object) -> list[Mapping[str, object]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def normalize_participant_id(value: object) -> str:
    text = str(value or "").strip().upper()
    return text


def normalize_recording_id(value: object) -> str:
    return str(value or "").strip().upper()


def hash_payload(payload: Mapping[str, object]) -> str:
    normalized = json.dumps(json_safe(dict(payload)), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [json_safe(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, float):
        if not np.isfinite(value):
            return None
        return float(value)
    return value
