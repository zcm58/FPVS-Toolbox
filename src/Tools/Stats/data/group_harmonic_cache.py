"""Project-manifest cache helpers for Stats group-significant harmonics."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from Main_App.projects import project_manifest_transaction

from Main_App.projects.preprocessing_settings import (
    PREPROCESSING_CANONICAL_KEYS,
    normalize_preprocessing_settings,
)
from Main_App.projects.project import PROJECT_SCHEMA_VERSION
from Main_App.projects.frequency_protocol import (
    FrequencyProtocol,
    FrequencyProtocolError,
    normalize_frequency_protocol,
)
from Main_App.processing.canonical_harmonics import compute_selection_fingerprint
from Main_App.processing.processing_fingerprint import (
    PROCESSING_FINGERPRINT_VERSION as PROCESSING_FINGERPRINT_VERSION_LABEL,
)
from Main_App.processing.harmonic_settings import (
    DVPolicySettings,
    GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN,
    frozen_selection_matches,
    HARMONIC_PROFILE_FIXED_ID,
    HARMONIC_PROFILE_LEGACY_ID,
    LOCKED_ODDBALL_FREQUENCY_HZ,
)
from Tools.Stats.analysis.harmonic_selection_domain import REPEATED_SESSION_POOLING_METHOD_VERSION

logger = logging.getLogger(__name__)

CACHE_SCHEMA_VERSION = 2
CACHE_MAX_ENTRIES = 8
CACHE_MANIFEST_PATH = ("tools", "stats", "group_significant_harmonics_cache")
GROUP_HARMONIC_METHOD_VERSION = (
    "group_significant_harmonics_roi_union_through_highest_gap_guard_common_grid_v4"
)
REPEATED_SESSION_RECORDING_IDENTITY_VERSION = (
    "recording_participant_session_source_identity_v1"
)
PREPROCESSING_ORDER_VERSION_LABEL = "filter_then_optional_fft_multinotch_then_downsample_v2"
SPECTRAL_DOMAIN_CACHE_METHOD_VERSION = "project_protocol_spectral_eligibility_qc14_v1"
_PROFILE_KEYS_OUTSIDE_LEGACY_PROCESSING_SIGNATURE = {
    "harmonic_selection_profile",
    "harmonic_selection_profile_version",
    "fixed_harmonic_input_mode",
    "fixed_harmonic_upper_harmonic_index",
    "fixed_harmonic_upper_frequency_hz",
    "group_significant_selection_electrodes",
}


@dataclass(frozen=True)
class WorkbookFingerprint:
    subject: str
    condition: str
    path: str
    size_bytes: int | None
    mtime_ns: int | None
    recording_id: str | None = None
    participant_id: str | None = None
    session_id: str | None = None
    source_id: str | None = None
    group_id: str | None = None
    visit_index: int | None = None
    days_from_baseline: float | None = None
    spectral_companion: Mapping[str, object] | None = None
    condition_companion: Mapping[str, object] | None = None

    def to_manifest(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "subject": self.subject,
            "condition": self.condition,
            "path": self.path,
            "size_bytes": self.size_bytes,
            "mtime_ns": self.mtime_ns,
        }
        if self.spectral_companion is not None:
            payload["spectral_companion"] = dict(self.spectral_companion)
        if self.condition_companion is not None:
            payload["condition_companion"] = dict(self.condition_companion)
        if self.recording_id is not None:
            payload.update(
                {
                    "recording_id": self.recording_id,
                    "participant_id": self.participant_id,
                    "session_id": self.session_id,
                    "source_id": self.source_id,
                    "group_id": self.group_id,
                    "visit_index": self.visit_index,
                    "days_from_baseline": self.days_from_baseline,
                }
            )
        return payload


@dataclass(frozen=True)
class GroupHarmonicCacheRequest:
    project_root: Path
    manifest_path: Path
    cache_key: str
    fingerprint: dict[str, object]
    project_processing_signature: dict[str, object]
    project_processing_signature_hash: str
    ledger_warnings: tuple[str, ...] = ()

    def with_calculation_constraints(self, **constraints: object) -> GroupHarmonicCacheRequest:
        """Separate a constrained request from the project's canonical selection."""
        identity = {
            **self.fingerprint,
            "calculation_constraints_hash": _hash_payload(constraints),
        }
        return replace(self, fingerprint=identity, cache_key=_hash_payload(identity))

    def matches_scientific_inputs(self, other: GroupHarmonicCacheRequest) -> bool:
        """Apply the same ordering and workflow compatibility as durable lookup."""
        return self.project_root == other.project_root and (
            self.cache_key == other.cache_key
            or _fingerprint_without_workflow_state(self.fingerprint)
            == _fingerprint_without_workflow_state(other.fingerprint)
        )


@dataclass(frozen=True)
class GroupHarmonicCacheHit:
    cache_key: str
    saved_at: str
    selection_metadata: dict[str, object]


@dataclass(frozen=True)
class GroupHarmonicCacheLookup:
    hit: GroupHarmonicCacheHit | None
    reason: str


def build_group_harmonic_cache_request(
    *,
    project_root: str | Path | None,
    subjects: Sequence[object],
    conditions: Sequence[object],
    subject_data: Mapping[str, Mapping[str, str]],
    base_frequency_hz: float,
    max_freq_hz: float | None,
    settings: DVPolicySettings,
    rois: Mapping[str, Sequence[object]] | None = None,
    recording_assignments: Mapping[str, Mapping[str, object]] | None = None,
    declared_session_ids: Sequence[object] | None = None,
    oddball_frequency_hz: float | None = None,
) -> GroupHarmonicCacheRequest | None:
    """Build the exact manifest-cache request for the current Stats selection."""

    if project_root in (None, ""):
        return None
    root = Path(project_root).resolve()
    manifest_path = root / "project.json"
    manifest = _read_manifest(manifest_path)
    if manifest is None:
        return None
    subject_key = tuple(
        str(subject)
        for subject in _canonical_ordered_items(
            [str(subject) for subject in subjects]
        )
    )
    condition_key = tuple(
        str(condition)
        for condition in _canonical_ordered_items(
            [str(condition) for condition in conditions]
        )
    )
    normalized_recordings = _normalize_recording_assignments(
        recording_assignments,
        subject_key,
    )
    repeated_session = bool(normalized_recordings)
    protocol, protocol_identity = _project_frequency_protocol(manifest)
    if protocol is not None:
        protocol_base_hz = float(protocol.presentation_rate_hz)
        if not math.isclose(
            float(base_frequency_hz),
            protocol_base_hz,
            rel_tol=0.0,
            abs_tol=1e-9,
        ):
            raise ValueError(
                "Stats base frequency does not match the active project frequency "
                "protocol. Reload the project before harmonic selection."
            )
        protocol_oddball_hz = float(protocol.oddball_rate_hz)
        if oddball_frequency_hz is not None and not math.isclose(
            float(oddball_frequency_hz),
            protocol_oddball_hz,
            rel_tol=0.0,
            abs_tol=1e-9,
        ):
            raise ValueError(
                "Stats oddball frequency does not match the active project frequency "
                "protocol. Reload the project before harmonic selection."
            )
        resolved_oddball_hz = protocol_oddball_hz
        spectral_domain_method = SPECTRAL_DOMAIN_CACHE_METHOD_VERSION
    else:
        resolved_oddball_hz = float(
            LOCKED_ODDBALL_FREQUENCY_HZ
            if oddball_frequency_hz is None
            else oddball_frequency_hz
        )
        spectral_domain_method = None
    processing_signature = build_project_processing_signature(manifest)
    processing_signature_hash = _hash_payload(processing_signature)
    workbooks = [
        _workbook_fingerprint(
            root,
            subject=subject,
            condition=condition,
            file_path=(subject_data.get(subject, {}) or {}).get(condition),
            recording_assignment=normalized_recordings.get(subject),
        ).to_manifest()
        for subject in subject_key
        for condition in condition_key
    ]
    method_version = _method_version_for_settings(
        settings,
        repeated_session=repeated_session,
        spectral_domain_method=spectral_domain_method,
    )
    selection_inputs: dict[str, object] = {
        "subjects": list(subject_key),
        "conditions": list(condition_key),
        "roi_definitions": (
            _normalize_rois(rois)
            if settings.harmonic_selection_profile == HARMONIC_PROFILE_LEGACY_ID
            else []
        ),
    }
    if repeated_session:
        selection_inputs.update(
            _repeated_session_selection_inputs(
                manifest,
                normalized_recordings,
                declared_session_ids=declared_session_ids,
            )
        )
    stats_settings: dict[str, object] = {
        "base_frequency_hz": float(base_frequency_hz),
        "oddball_frequency_hz": resolved_oddball_hz,
        "max_freq_hz": float(max_freq_hz) if max_freq_hz is not None else None,
        "z_threshold": float(settings.group_significant_z_threshold),
        "electrode_scope": str(settings.group_significant_electrode_scope),
        "summation_method": str(settings.group_significant_summation_method),
    }
    # Frozen Legacy selections do not derive their mask from ROI definitions.
    # Keep the historical cache identity for unfrozen Legacy workflows.
    if (
        settings.harmonic_selection_profile != HARMONIC_PROFILE_LEGACY_ID
        or settings.group_significant_electrode_scope == GROUP_SIGNIFICANT_ELECTRODE_SCOPE_FROZEN
    ):
        stats_settings["selection_electrodes"] = list(settings.group_significant_selection_electrodes)
    if settings.harmonic_selection_profile != HARMONIC_PROFILE_LEGACY_ID:
        if not repeated_session:
            selection_inputs.update(
                _manifest_group_selection_inputs(manifest, subject_key)
            )
        stats_settings.update(
            {
                "harmonic_selection_profile": settings.harmonic_selection_profile,
                "harmonic_selection_profile_version": (
                    settings.harmonic_selection_profile_version
                ),
                "pooling_method": settings.profile.pooling_method,
            }
        )
        if repeated_session and settings.harmonic_selection_profile != HARMONIC_PROFILE_FIXED_ID:
            stats_settings["pooling_method"] = (
                REPEATED_SESSION_POOLING_METHOD_VERSION
            )
            stats_settings["repeated_session_pooling_version"] = (
                REPEATED_SESSION_POOLING_METHOD_VERSION
            )
    fingerprint: dict[str, object] = {
        "schema_version": CACHE_SCHEMA_VERSION,
        "method_version": method_version,
        "selection_inputs": selection_inputs,
        "source_workbooks": workbooks,
        "stats_settings": stats_settings,
        "project_processing_signature": processing_signature,
        "project_processing_signature_hash": processing_signature_hash,
    }
    if protocol_identity is not None:
        fingerprint["frequency_protocol"] = protocol_identity
    cache_key = _hash_payload(fingerprint)
    return GroupHarmonicCacheRequest(
        project_root=root,
        manifest_path=manifest_path,
        cache_key=cache_key,
        fingerprint=fingerprint,
        project_processing_signature=processing_signature,
        project_processing_signature_hash=processing_signature_hash,
        ledger_warnings=_processing_ledger_warnings(root, subject_key),
    )


def build_project_processing_signature(manifest: Mapping[str, object] | None) -> dict[str, object]:
    """Return the project settings identity that invalidates saved harmonics."""

    source = manifest if isinstance(manifest, Mapping) else {}
    preprocessing_raw = source.get("preprocessing")
    preprocessing = normalize_preprocessing_settings(
        preprocessing_raw if isinstance(preprocessing_raw, Mapping) else {}
    )
    canonical_preprocessing = {
        key: _json_safe(preprocessing.get(key))
        for key in PREPROCESSING_CANONICAL_KEYS
        if key not in _PROFILE_KEYS_OUTSIDE_LEGACY_PROCESSING_SIGNATURE
    }
    event_map_raw = source.get("event_map")
    event_map: dict[str, int] = {}
    if isinstance(event_map_raw, Mapping):
        for key, value in event_map_raw.items():
            try:
                event_map[str(key)] = int(value)
            except (TypeError, ValueError):
                continue
    protocol_identity = source.get("frequency_protocol")
    if isinstance(protocol_identity, Mapping) and protocol_identity.get("condition_trigger_maps") is not None:
        # Source names and defaults for future registration do not reinterpret
        # existing EEG. Preserve the exact legacy signature for unmapped data.
        protocol_identity = normalize_frequency_protocol(protocol_identity).canonical_payload()
    return {
        "project_schema_version": str(source.get("schema_version") or PROJECT_SCHEMA_VERSION),
        "preprocessing_order_version": PREPROCESSING_ORDER_VERSION_LABEL,
        "processing_fingerprint_version": PROCESSING_FINGERPRINT_VERSION_LABEL,
        "preprocessing": canonical_preprocessing,
        "event_map": dict(sorted(event_map.items())),
        "frequency_protocol": _json_safe(protocol_identity),
        "frequency_domain_qc": _frequency_domain_qc_signature(source),
    }


def _frequency_domain_qc_signature(manifest: Mapping[str, object]) -> dict[str, object]:
    tools = manifest.get("tools")
    if not isinstance(tools, Mapping):
        return {}
    state = tools.get("frequency_domain_qc")
    if not isinstance(state, Mapping):
        return {}
    signature: dict[str, object] = {
        "method_version": str(state.get("method_version") or ""),
        "thresholds": _json_safe(state.get("thresholds") or {}),
        "auto_participant_electrode_exclusions": _json_safe(
            state.get("auto_participant_electrode_exclusions") or []
        ),
        "auto_participant_exclusions": _json_safe(
            state.get("auto_participant_exclusions") or []
        ),
        "manual_participant_exclusions": _json_safe(
            state.get("manual_participant_exclusions") or []
        ),
        "review_complete": bool(state.get("review_complete")),
        "review_decisions": _json_safe(state.get("review_decisions") or []),
        "last_review": _json_safe(state.get("last_review") or {}),
    }
    for key in (
        "auto_recording_electrode_exclusions",
        "auto_recording_exclusions",
        "manual_recording_exclusions",
        "manual_participant_condition_exclusions",
        "manual_recording_condition_exclusions",
        "manual_participant_condition_electrode_exclusions",
        "manual_recording_condition_electrode_exclusions",
    ):
        if key in state:
            signature[key] = _json_safe(state.get(key) or [])
    return signature


def project_processing_signature_hash(project_root: str | Path | None) -> str | None:
    """Return the current project processing signature hash for in-memory caches."""

    if project_root in (None, ""):
        return None
    manifest = _read_manifest(Path(project_root).resolve() / "project.json")
    if manifest is None:
        return None
    return _hash_payload(build_project_processing_signature(manifest))


def lookup_cached_group_harmonic_selection(
    request: GroupHarmonicCacheRequest | None,
) -> GroupHarmonicCacheLookup:
    """Return a saved selection metadata match for this request, if any."""

    if request is None:
        return GroupHarmonicCacheLookup(hit=None, reason="No project manifest cache context.")
    manifest = _read_manifest(request.manifest_path)
    cache = _cache_from_manifest(manifest)
    entries = cache.get("entries")
    if not isinstance(entries, Mapping):
        return GroupHarmonicCacheLookup(hit=None, reason="No saved group-significant harmonics.")
    requested = request.fingerprint.get("stats_settings")
    if not isinstance(requested, Mapping):
        return GroupHarmonicCacheLookup(hit=None, reason="Missing harmonic selection settings.")
    exact_hit = _cache_hit_from_entry(
        request.cache_key, entries.get(request.cache_key), requested,
    )
    if exact_hit is not None:
        return GroupHarmonicCacheLookup(
            hit=exact_hit,
            reason="Saved harmonics match current inputs.",
        )
    if request.cache_key in entries:
        return GroupHarmonicCacheLookup(
            hit=None, reason="Saved harmonics are inconsistent with their inputs or evidence.",
        )

    current_scientific_fingerprint = _fingerprint_without_workflow_state(
        request.fingerprint
    )
    for saved_key, candidate in entries.items():
        if not isinstance(candidate, Mapping):
            continue
        saved_fingerprint = candidate.get("fingerprint")
        if not isinstance(saved_fingerprint, Mapping):
            continue
        if (
            _fingerprint_without_workflow_state(saved_fingerprint)
            != current_scientific_fingerprint
        ):
            continue
        compatible_hit = _cache_hit_from_entry(str(saved_key), candidate, requested)
        if compatible_hit is not None:
            return GroupHarmonicCacheLookup(
                hit=compatible_hit,
                reason=(
                    "Saved harmonics match current scientific inputs after "
                    "normalizing legacy cache ordering or downstream-output "
                    "workflow status."
                ),
            )
    return GroupHarmonicCacheLookup(
        hit=None,
        reason=_cache_miss_reason(entries, request),
    )


def _cache_hit_from_entry(
    cache_key: str,
    entry: object,
    requested: Mapping[str, object],
) -> GroupHarmonicCacheHit | None:
    if not isinstance(entry, Mapping):
        return None
    if entry.get("cache_key") != cache_key or _hash_payload(entry.get("fingerprint")) != cache_key:
        return None
    selection_metadata = entry.get("selection_metadata")
    if not isinstance(selection_metadata, Mapping) or not frozen_selection_matches(
        requested.get("electrode_scope"), requested.get("selection_electrodes"), selection_metadata,
    ):
        return None
    if entry.get("selected_harmonics_hz") != selection_metadata.get("selected_harmonics_hz"):
        return None
    # Pre-fingerprint entries used the input key in place of a selection fingerprint.
    if "selection_fingerprint" in selection_metadata:
        saved = selection_metadata["selection_fingerprint"]
        if saved != entry.get("selection_fingerprint") or saved != compute_selection_fingerprint(
            selection_metadata
        ):
            return None
    elif entry.get("selection_fingerprint") != cache_key:
        return None
    return GroupHarmonicCacheHit(
        cache_key=str(cache_key),
        saved_at=str(entry.get("saved_at") or ""),
        selection_metadata=copy.deepcopy(dict(selection_metadata)),
    )


def save_cached_group_harmonic_selection(
    request: GroupHarmonicCacheRequest | None,
    selection_metadata: Mapping[str, object],
) -> str | None:
    """Persist a successful group-significant selection in project.json."""

    if request is None or not request.manifest_path.is_file():
        return None
    if "selection_fingerprint" not in selection_metadata:
        selection_metadata = {
            **selection_metadata,
            "selection_fingerprint": compute_selection_fingerprint(selection_metadata),
        }
    with project_manifest_transaction(request.manifest_path):
        manifest = _read_manifest(request.manifest_path)
        if manifest is None:
            return None
        cache = _cache_from_manifest(manifest)
        entries = cache.get("entries")
        if not isinstance(entries, dict):
            entries = {}
        saved_at = _now_utc_iso()
        entry = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "cache_key": request.cache_key,
            "saved_at": saved_at,
            "fingerprint": _json_safe(request.fingerprint),
            "project_processing_signature": _json_safe(request.project_processing_signature),
            "project_processing_signature_hash": request.project_processing_signature_hash,
            "selected_harmonics_hz": _json_safe(selection_metadata.get("selected_harmonics_hz", [])),
            "detected_significant_harmonics_hz": _json_safe(
                selection_metadata.get("detected_significant_harmonics_hz", [])
            ),
            "included_harmonics_hz": _json_safe(selection_metadata.get("included_harmonics_hz", [])),
            "selection_fingerprint": selection_metadata["selection_fingerprint"],
            "highest_significant_harmonic_hz": _json_safe(
                selection_metadata.get("highest_significant_harmonic_hz")
            ),
            "highest_significant_harmonic_index": _json_safe(
                selection_metadata.get("highest_significant_harmonic_index")
            ),
            "selection_metadata": _json_safe(dict(selection_metadata)),
        }
        entries[request.cache_key] = entry
        _prune_entries(entries)
        cache["schema_version"] = CACHE_SCHEMA_VERSION
        cache["entries"] = entries
        _set_manifest_cache(manifest, cache)
        _write_manifest_if_changed(request.manifest_path, manifest)
        return saved_at


def clear_cached_group_harmonic_selections(project_root: str | Path | None) -> int:
    """Clear saved group-significant harmonic entries for the project."""

    if project_root in (None, ""):
        return 0
    manifest_path = Path(project_root).resolve() / "project.json"
    if not manifest_path.is_file():
        return 0
    with project_manifest_transaction(manifest_path):
        manifest = _read_manifest(manifest_path)
        if manifest is None:
            return 0
        cache = _cache_from_manifest(manifest)
        entries = cache.get("entries")
        count = len(entries) if isinstance(entries, Mapping) else 0
        cache["schema_version"] = CACHE_SCHEMA_VERSION
        cache["entries"] = {}
        _set_manifest_cache(manifest, cache)
        _write_manifest_if_changed(manifest_path, manifest)
        return int(count)


def _workbook_fingerprint(
    project_root: Path,
    *,
    subject: str,
    condition: str,
    file_path: str | None,
    recording_assignment: Mapping[str, object] | None = None,
) -> WorkbookFingerprint:
    from Main_App.io.result_manifest import result_companion_identities

    identity = _workbook_recording_identity(subject, recording_assignment)
    if not file_path:
        return WorkbookFingerprint(
            str(subject),
            str(condition),
            "",
            None,
            None,
            **identity,
        )
    path = Path(file_path)
    try:
        resolved = path.resolve(strict=False)
    except OSError:
        resolved = path
    path_value = _manifest_safe_path(project_root, resolved)
    try:
        stat = path.stat()
    except OSError:
        return WorkbookFingerprint(
            str(subject),
            str(condition),
            path_value,
            None,
            None,
            **identity,
        )
    spectral, condition_identity = result_companion_identities(resolved)
    return WorkbookFingerprint(
        str(subject),
        str(condition),
        path_value,
        int(stat.st_size),
        int(stat.st_mtime_ns),
        spectral_companion=spectral,
        condition_companion=condition_identity,
        **identity,
    )


def _workbook_recording_identity(
    subject: str,
    recording_assignment: Mapping[str, object] | None,
) -> dict[str, object]:
    if recording_assignment is None:
        return {}
    visit_index = recording_assignment.get("visit_index")
    try:
        normalized_visit = int(visit_index) if visit_index is not None else None
    except (TypeError, ValueError):
        normalized_visit = None
    days_from_baseline = recording_assignment.get("days_from_baseline")
    try:
        normalized_days = (
            float(days_from_baseline) if days_from_baseline is not None else None
        )
    except (TypeError, ValueError):
        normalized_days = None
    return {
        "recording_id": str(recording_assignment.get("recording_id") or subject),
        "participant_id": str(recording_assignment.get("participant_id") or ""),
        "session_id": str(recording_assignment.get("session_id") or ""),
        "source_id": str(recording_assignment.get("source_id") or ""),
        "group_id": str(recording_assignment.get("group_id") or ""),
        "visit_index": normalized_visit,
        "days_from_baseline": normalized_days,
    }


def _normalize_rois(rois: Mapping[str, Sequence[object]] | None) -> list[dict[str, object]]:
    if not isinstance(rois, Mapping):
        return []
    normalized: list[dict[str, object]] = []
    for raw_name, raw_channels in sorted(rois.items(), key=lambda item: str(item[0])):
        name = str(raw_name).strip()
        if not name:
            continue
        channels = sorted(
            {
                str(channel).strip().upper()
                for channel in (raw_channels or ())
                if str(channel).strip()
            }
        )
        normalized.append({"name": name, "channels": channels})
    return normalized


def _method_version_for_settings(
    settings: DVPolicySettings,
    *,
    repeated_session: bool = False,
    spectral_domain_method: str | None = None,
) -> str:
    if settings.harmonic_selection_profile == HARMONIC_PROFILE_LEGACY_ID:
        method_version = GROUP_HARMONIC_METHOD_VERSION
        method_version = (
            f"{method_version}_{REPEATED_SESSION_RECORDING_IDENTITY_VERSION}"
            if repeated_session
            else method_version
        )
    else:
        method_version = (
            "group_significant_harmonic_profiles_"
            f"{settings.harmonic_selection_profile}_v"
            f"{settings.harmonic_selection_profile_version}"
        )
        if repeated_session:
            repeated_version = (
                REPEATED_SESSION_RECORDING_IDENTITY_VERSION
                if settings.harmonic_selection_profile == HARMONIC_PROFILE_FIXED_ID
                else REPEATED_SESSION_POOLING_METHOD_VERSION
            )
            method_version = f"{method_version}_{repeated_version}"
    if spectral_domain_method:
        method_version = f"{method_version}_{spectral_domain_method}"
    return method_version


def _project_frequency_protocol(
    manifest: Mapping[str, object],
) -> tuple[FrequencyProtocol | None, object | None]:
    raw = manifest.get("frequency_protocol")
    if raw is None:
        return None, None
    if not isinstance(raw, Mapping):
        raise ValueError(
            "The project frequency protocol is invalid; reload or repair the project "
            "before harmonic selection."
        )
    try:
        protocol = normalize_frequency_protocol(raw)
    except (FrequencyProtocolError, TypeError, ValueError) as exc:
        raise ValueError(
            "The project frequency protocol is invalid; reload or repair the project "
            "before harmonic selection."
        ) from exc
    if (
        not protocol.is_ready
        or protocol.presentation_rate_hz is None
        or protocol.oddball_rate_hz is None
    ):
        raise ValueError(
            "Confirm the project frequency protocol and expected analyzed oddball "
            "cycles before harmonic selection."
        )
    return protocol, protocol.to_manifest()


def _normalize_recording_assignments(
    value: Mapping[str, Mapping[str, object]] | None,
    recording_ids: Sequence[str],
) -> dict[str, dict[str, object]]:
    if not isinstance(value, Mapping) or not value:
        return {}
    lookup = {
        str(recording_id).strip().casefold(): row
        for recording_id, row in value.items()
        if str(recording_id).strip() and isinstance(row, Mapping)
    }
    normalized: dict[str, dict[str, object]] = {}
    missing: list[str] = []
    for recording_id in recording_ids:
        row = lookup.get(str(recording_id).casefold())
        if row is None:
            missing.append(str(recording_id))
            continue
        participant_id = str(row.get("participant_id") or "").strip()
        session_id = str(row.get("session_id") or "").strip()
        source_id = str(row.get("source_id") or "").strip()
        group_id = str(row.get("group_id") or "").strip()
        if not participant_id or not session_id or not source_id or not group_id:
            missing.append(str(recording_id))
            continue
        visit_index = row.get("visit_index")
        try:
            normalized_visit = int(visit_index) if visit_index is not None else None
        except (TypeError, ValueError):
            normalized_visit = None
        days_from_baseline = row.get("days_from_baseline")
        try:
            normalized_days = (
                float(days_from_baseline) if days_from_baseline is not None else None
            )
        except (TypeError, ValueError):
            normalized_days = None
        normalized[str(recording_id)] = {
            "recording_id": str(recording_id),
            "participant_id": participant_id,
            "session_id": session_id,
            "source_id": source_id,
            "group_id": group_id,
            "visit_index": normalized_visit,
            "days_from_baseline": normalized_days,
        }
    if missing:
        raise ValueError(
            "Repeated-session harmonic cache identity requires participant, group, "
            "session, and source assignments for every recording. Missing: "
            + ", ".join(sorted(set(missing), key=str.casefold))
        )
    return normalized


def _repeated_session_selection_inputs(
    manifest: Mapping[str, object],
    recording_assignments: Mapping[str, Mapping[str, object]],
    *,
    declared_session_ids: Sequence[object] | None,
) -> dict[str, object]:
    raw_groups = manifest.get("groups")
    declared_groups = (
        sorted((str(group_id) for group_id in raw_groups), key=str.casefold)
        if isinstance(raw_groups, Mapping) and raw_groups
        else sorted(
            {
                str(row.get("group_id") or "")
                for row in recording_assignments.values()
                if str(row.get("group_id") or "")
            },
            key=str.casefold,
        )
    )
    if declared_session_ids is None:
        raw_sessions = manifest.get("sessions")
        sessions = (
            [str(session_id) for session_id in raw_sessions]
            if isinstance(raw_sessions, Mapping)
            else []
        )
    else:
        sessions = [str(session_id) for session_id in declared_session_ids]
    sessions = [
        str(value)
        for value in _canonical_ordered_items(
            [session_id for session_id in sessions if session_id]
        )
    ]
    assignments = [
        dict(recording_assignments[recording_id])
        for recording_id in sorted(recording_assignments, key=str.casefold)
    ]
    participant_assignments = {
        str(row["participant_id"]): str(row["group_id"])
        for row in assignments
    }
    return {
        "identity_level": "recording",
        "declared_group_ids": declared_groups,
        "declared_session_ids": sessions,
        "participant_group_assignments": [
            {"participant_id": participant_id, "group_id": group_id}
            for participant_id, group_id in sorted(
                participant_assignments.items(),
                key=lambda item: item[0].casefold(),
            )
        ],
        "recording_assignments": assignments,
    }


def _manifest_group_selection_inputs(
    manifest: Mapping[str, object],
    subjects: Sequence[str],
) -> dict[str, object]:
    raw_groups = manifest.get("groups")
    declared_group_ids = (
        sorted((str(group_id) for group_id in raw_groups), key=str.casefold)
        if isinstance(raw_groups, Mapping) and raw_groups
        else ["all_participants"]
    )
    raw_participants = manifest.get("participants")
    participant_lookup = {
        str(participant_id).casefold(): row
        for participant_id, row in (
            raw_participants.items() if isinstance(raw_participants, Mapping) else ()
        )
        if isinstance(row, Mapping)
    }
    assignments: list[dict[str, str]] = []
    for subject in subjects:
        row = participant_lookup.get(str(subject).casefold())
        group_id = str(row.get("group_id") or "") if isinstance(row, Mapping) else ""
        if not group_id and declared_group_ids == ["all_participants"]:
            group_id = "all_participants"
        assignments.append({"participant_id": str(subject), "group_id": group_id})
    return {
        "declared_group_ids": declared_group_ids,
        "participant_group_assignments": assignments,
    }


def _manifest_safe_path(project_root: Path, path: Path) -> str:
    try:
        resolved_root = project_root.resolve()
        resolved_path = path.resolve(strict=False)
        if resolved_path == resolved_root or resolved_root in resolved_path.parents:
            return str(resolved_path.relative_to(resolved_root))
        return str(resolved_path)
    except OSError:
        return str(path)


def _processing_ledger_warnings(project_root: Path, subjects: Sequence[str]) -> tuple[str, ...]:
    ledger_path = project_root / ".fpvs_processing" / "processing_ledger.json"
    if not ledger_path.exists():
        return ()
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ("Processing ledger could not be read; verify Excel outputs are current.",)
    entries = ledger.get("entries") if isinstance(ledger, Mapping) else None
    if not isinstance(entries, Mapping):
        return ()
    stale_subjects: list[str] = []
    incomplete_subjects: list[str] = []
    for subject in subjects:
        entry = entries.get(subject) or entries.get(str(subject).upper())
        if not isinstance(entry, Mapping):
            continue
        if entry.get("processing_fingerprint_version") != PROCESSING_FINGERPRINT_VERSION_LABEL:
            stale_subjects.append(str(subject))
        if entry.get("status") not in (None, "completed"):
            incomplete_subjects.append(str(subject))
    warnings: list[str] = []
    if stale_subjects:
        warnings.append(
            "Processing metadata version changed for selected participant(s); "
            "rerun preprocessing before relying on Stats output: "
            + ", ".join(stale_subjects[:12])
        )
    if incomplete_subjects:
        warnings.append(
            "Processing ledger does not mark selected participant(s) complete; "
            "verify preprocessing outputs before relying on Stats output: "
            + ", ".join(incomplete_subjects[:12])
        )
    return tuple(warnings)


def _cache_miss_reason(
    entries: Mapping[object, object],
    request: GroupHarmonicCacheRequest,
) -> str:
    if not entries:
        return "No saved group-significant harmonics."
    current = request.fingerprint
    current_without_processing = _fingerprint_without_processing(current)
    fingerprints = [
        fingerprint
        for entry in entries.values()
        if isinstance(entry, Mapping)
        and isinstance((fingerprint := entry.get("fingerprint")), Mapping)
    ]
    for fingerprint in fingerprints:
        if _fingerprint_without_processing(fingerprint) == current_without_processing:
            return (
                "Project preprocessing/settings changed since saved harmonics; "
                "recalculating group-level significant harmonics."
            )

    matching_inputs = [
        fingerprint
        for fingerprint in fingerprints
        if _selection_inputs(fingerprint) == _selection_inputs(current)
    ]
    if not matching_inputs:
        return "Saved harmonics do not match current participants, conditions, settings, or workbooks."

    matching_method = [
        fingerprint
        for fingerprint in matching_inputs
        if _method_version(fingerprint) == _method_version(current)
    ]
    if not matching_method:
        return "Harmonic-selection method version changed since saved harmonics."

    matching_settings = [
        fingerprint
        for fingerprint in matching_method
        if _stats_settings(fingerprint) == _stats_settings(current)
    ]
    if not matching_settings:
        return "Stats harmonic settings changed since saved harmonics; recalculating."

    if not any(
        _source_workbooks(fingerprint) == _source_workbooks(current)
        for fingerprint in matching_settings
    ):
        return "Source workbook files changed since saved harmonics; recalculating."
    return "Saved harmonics do not match current participants, conditions, settings, or workbooks."


def _fingerprint_without_processing(fingerprint: Mapping[str, object]) -> dict[str, object]:
    out = _fingerprint_with_canonical_input_order(fingerprint)
    out.pop("project_processing_signature", None)
    out.pop("project_processing_signature_hash", None)
    return _json_safe(out)


def _fingerprint_without_workflow_state(
    fingerprint: Mapping[str, object],
) -> dict[str, object]:
    """Normalize legacy fingerprints by removing non-scientific status state."""

    out = _fingerprint_with_canonical_input_order(fingerprint)
    processing_signature = out.get("project_processing_signature")
    if isinstance(processing_signature, Mapping):
        normalized_signature = copy.deepcopy(dict(processing_signature))
        frequency_domain_qc = normalized_signature.get("frequency_domain_qc")
        if isinstance(frequency_domain_qc, Mapping):
            normalized_qc = copy.deepcopy(dict(frequency_domain_qc))
            normalized_qc.pop("downstream_outputs_stale", None)
            normalized_signature["frequency_domain_qc"] = normalized_qc
        out["project_processing_signature"] = normalized_signature
    out.pop("project_processing_signature_hash", None)
    return _json_safe(out)


def _fingerprint_with_canonical_input_order(
    fingerprint: Mapping[str, object],
) -> dict[str, object]:
    """Treat participant, condition, and workbook ordering as non-scientific."""

    out = copy.deepcopy(dict(fingerprint))
    selection_inputs = out.get("selection_inputs")
    if isinstance(selection_inputs, Mapping):
        normalized_inputs = copy.deepcopy(dict(selection_inputs))
        for key in ("subjects", "conditions"):
            values = normalized_inputs.get(key)
            if isinstance(values, (list, tuple)):
                normalized_inputs[key] = _canonical_ordered_items(values)
        for key in (
            "declared_group_ids",
            "declared_session_ids",
            "participant_group_assignments",
            "recording_assignments",
        ):
            values = normalized_inputs.get(key)
            if isinstance(values, (list, tuple)):
                normalized_inputs[key] = _canonical_ordered_items(values)
        out["selection_inputs"] = normalized_inputs

    source_workbooks = out.get("source_workbooks")
    if isinstance(source_workbooks, (list, tuple)):
        out["source_workbooks"] = _canonical_ordered_items(source_workbooks)
    return out


def _canonical_ordered_items(values: Sequence[object]) -> list[object]:
    normalized = [_json_safe(value) for value in values]
    return sorted(
        normalized,
        key=lambda value: json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ),
    )


def _selection_inputs(fingerprint: Mapping[str, object]) -> object:
    normalized = _fingerprint_with_canonical_input_order(fingerprint)
    return _json_safe(normalized.get("selection_inputs"))


def _method_version(fingerprint: Mapping[str, object]) -> str:
    return str(fingerprint.get("method_version") or "")


def _stats_settings(fingerprint: Mapping[str, object]) -> object:
    return _json_safe(fingerprint.get("stats_settings"))


def _source_workbooks(fingerprint: Mapping[str, object]) -> object:
    normalized = _fingerprint_with_canonical_input_order(fingerprint)
    return _json_safe(normalized.get("source_workbooks"))


def _cache_from_manifest(manifest: Mapping[str, object] | None) -> dict[str, object]:
    current: object = manifest
    for key in CACHE_MANIFEST_PATH:
        if not isinstance(current, Mapping):
            return {"schema_version": CACHE_SCHEMA_VERSION, "entries": {}}
        current = current.get(key)
    if not isinstance(current, Mapping):
        return {"schema_version": CACHE_SCHEMA_VERSION, "entries": {}}
    cache = dict(current)
    if not isinstance(cache.get("entries"), dict):
        cache["entries"] = {}
    cache["schema_version"] = CACHE_SCHEMA_VERSION
    return cache


def _set_manifest_cache(manifest: dict[str, object], cache: Mapping[str, object]) -> None:
    node = manifest
    for key in CACHE_MANIFEST_PATH[:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            child = {}
            node[key] = child
        node = child
    node[CACHE_MANIFEST_PATH[-1]] = dict(cache)


def _prune_entries(entries: dict[str, object]) -> None:
    while len(entries) > CACHE_MAX_ENTRIES:
        oldest_key = min(
            entries,
            key=lambda key: str((entries.get(key) if isinstance(entries.get(key), Mapping) else {}).get("saved_at", "")),
        )
        entries.pop(oldest_key, None)


def _read_manifest(manifest_path: Path) -> dict[str, object] | None:
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read project manifest for harmonic cache: %s", exc)
        return None
    return data if isinstance(data, dict) else None


def _write_manifest_if_changed(manifest_path: Path, data: Mapping[str, object]) -> None:
    with project_manifest_transaction(manifest_path) as transaction:
        transaction.write(_json_safe(dict(data)))


def _json_safe(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value) if math.isfinite(value) else None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return str(value)
    return float(number) if math.isfinite(number) else None


def _hash_payload(payload: object) -> str:
    encoded = json.dumps(_json_safe(payload), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _now_utc_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
