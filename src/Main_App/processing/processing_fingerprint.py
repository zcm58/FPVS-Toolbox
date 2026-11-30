"""Canonical numerical settings identities shared by planning and recording receipts."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
from typing import Any

from Main_App.processing.pipeline_plan import fingerprint_settings as pipeline_fingerprint_settings
from Main_App.processing.experimental_settings import EXPERIMENTAL_METHOD_KEYS
from Main_App.projects.frequency_protocol import (
    FrequencyProtocol,
    FrequencyProtocolError,
    normalize_frequency_protocol,
)


PROCESSING_FINGERPRINT_VERSION = "processing_fingerprint_v13_v3_trigger_alignment"

DOWNSTREAM_ONLY_PREPROCESSING_KEYS = frozenset(
    {
        # Loader storage changes neither EEG values nor processing identity.
        "experimental_ram_preload",
        "interpolation_burden_review_decisions",
        # These describe how a detector choice was obtained, not the signal
        # transformation. The effective mode remains fingerprinted separately.
        "removed_electrode_detection_choice_schema_version",
        "removed_electrode_detection_choice_status",
        "removed_electrode_detection_choice_source",
    }
)
_REPEATED_SESSION_PREPROCESSING_KEYS = frozenset(
    {
        "manual_removed_electrodes_by_recording",
        "manual_excluded_recordings",
        "manual_excluded_recording_conditions",
    }
)
_FINGERPRINT_V9_EPOCH_DEFAULTS = {
    "epoch_start_s": -1.0,
    "epoch_end_s": 125.0,
}


def fingerprint_digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _canonical_frequency_protocol_identity(
    project: Any,
    settings: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Resolve one canonical project protocol without hashing object reprs."""

    candidates: list[tuple[str, FrequencyProtocol]] = []
    for source, raw_value in (
        ("processing settings", settings.get("frequency_protocol")),
        ("project", getattr(project, "frequency_protocol", None)),
    ):
        if raw_value is None:
            continue
        try:
            candidates.append((source, normalize_frequency_protocol(raw_value)))
        except FrequencyProtocolError as exc:
            raise ValueError(f"Invalid {source} frequency protocol: {exc}") from exc
    if not candidates:
        return None
    selected_source, selected = candidates[0]
    for source, candidate in candidates[1:]:
        if candidate.fingerprint != selected.fingerprint:
            raise ValueError(
                "Processing settings and project frequency protocols disagree: "
                f"{selected_source}={selected.fingerprint}, "
                f"{source}={candidate.fingerprint}."
            )
    return {
        "canonical_payload": selected.canonical_payload(),
        "fingerprint": selected.fingerprint,
    }


def build_processing_fingerprint(
    project: Any,
    settings: Mapping[str, Any],
    event_map: Mapping[str, int],
) -> str:
    payload = processing_fingerprint_payload(project, settings, event_map)
    return fingerprint_digest(payload)


def processing_fingerprint_payload(
    project: Any, settings: Mapping[str, Any], event_map: Mapping[str, int],
) -> dict[str, Any]:
    from Main_App.io.geometry_metadata import configured_geometry_identity
    from Main_App.processing.fft_multinotch import (
        FFT_MULTINOTCH_COMPONENT_COUNT, FFT_MULTINOTCH_HALF_WIDTH_HZ, FFT_MULTINOTCH_METHOD_VERSION,
    )

    project_preprocessing = pipeline_fingerprint_settings(getattr(project, "preprocessing", {}) or {})
    settings = pipeline_fingerprint_settings(settings)
    analysis = settings.get("analysis")
    if isinstance(analysis, Mapping) and analysis.get("frequency_protocol") is not None:
        nested_protocol = normalize_frequency_protocol(analysis["frequency_protocol"])
        if nested_protocol.condition_trigger_maps is not None:
            settings["analysis"] = {**analysis, "frequency_protocol": nested_protocol.canonical_payload()}
    if any(settings.get(key) != project_preprocessing.get(key)
           for key in ("processing_pipeline", *EXPERIMENTAL_METHOD_KEYS)):
        raise ValueError("Processing settings and project pipeline method selections disagree.")
    repeated_session_project = bool(
        getattr(project, "sessions", {})
        or getattr(project, "recording_sources", {})
        or getattr(project, "recordings", {})
    )
    fingerprint_settings = {
        key: value
        for key, value in settings.items()
        if key not in DOWNSTREAM_ONLY_PREPROCESSING_KEYS
        and key != "frequency_protocol"
        # Repairs are governed by per-recording cache and condition receipts;
        # their addition must not obsolete unrelated recordings.
        and key not in {"condition_electrode_interpolation_requests", "_fpvs_condition_interpolation_requests", "_fpvs_condition_interpolation_provenance", "_fpvs_export_only_conditions", "_fpvs_condition_interpolation_run_snapshot"}
        and (
            repeated_session_project
            or key not in _REPEATED_SESSION_PREPROCESSING_KEYS
        )
    }
    # These screens were always on before they had switches. Preserve the
    # historical hash when their effective behavior has not changed.
    for key in ("raw_signal_screening_enabled", "kurtosis_screening_enabled"):
        if fingerprint_settings.get(key, True) is True:
            fingerprint_settings.pop(key, None)
    compatibility = getattr(
        project,
        "processing_fingerprint_v9_compatibility",
        {},
    )
    compatibility_source = compatibility if isinstance(compatibility, Mapping) else {}
    replay_values: dict[str, float] = {}
    for runtime_key, canonical_key in (
        ("epoch_start", "epoch_start_s"),
        ("epoch_end", "epoch_end_s"),
    ):
        raw_value = compatibility_source.get(canonical_key)
        if raw_value in (None, ""):
            raw_value = project_preprocessing.get(canonical_key)
        if raw_value in (None, ""):
            raw_value = project_preprocessing.get(runtime_key)
        if raw_value in (None, ""):
            raw_value = _FINGERPRINT_V9_EPOCH_DEFAULTS[canonical_key]
        replay_values[canonical_key] = float(raw_value)
        if runtime_key in fingerprint_settings:
            continue
        fingerprint_settings[runtime_key] = replay_values[canonical_key]
    fingerprint_project_preprocessing = {
        key: value
        for key, value in project_preprocessing.items()
        if key not in DOWNSTREAM_ONLY_PREPROCESSING_KEYS
        and (
            repeated_session_project
            or key not in _REPEATED_SESSION_PREPROCESSING_KEYS
        )
    }
    # Reconstruct only the retired fields in the temporary hash payload. Active
    # project preprocessing remains clean while existing v9 ledger/sidecar
    # identities retain their exact historical shape.
    fingerprint_project_preprocessing.update(
        {
            "epoch_start_s": replay_values["epoch_start_s"],
            "epoch_start": replay_values["epoch_start_s"],
            "epoch_end_s": replay_values["epoch_end_s"],
            "epoch_end": replay_values["epoch_end_s"],
        }
    )
    geometry_identity = configured_geometry_identity(settings)
    frequency_protocol_identity = _canonical_frequency_protocol_identity(
        project,
        settings,
    )
    if (frequency_protocol_identity is not None
            and frequency_protocol_identity["canonical_payload"].get("condition_trigger_maps") is not None
            and event_map):
        raise ValueError("Source-mapped processing uses the shared condition catalog, not a global onset map.")
    payload = {
        "version": PROCESSING_FINGERPRINT_VERSION,
        "geometry": geometry_identity,
        "frequency_protocol": frequency_protocol_identity,
        "settings": fingerprint_settings,
        "fft_multinotch": {
            "enabled": settings.get("line_noise_filter_enabled", True),
            "mains_frequency_hz": settings.get("line_noise_frequency_hz", 60),
            "method_version": FFT_MULTINOTCH_METHOD_VERSION,
            "half_width_hz": FFT_MULTINOTCH_HALF_WIDTH_HZ,
            "component_count": FFT_MULTINOTCH_COMPONENT_COUNT,
        },
        "event_map": {str(key): int(value) for key, value in event_map.items()},
        "project_preprocessing": fingerprint_project_preprocessing,
        "project_options": getattr(project, "options", {}) or {},
        "project_subfolders": getattr(project, "subfolders", {}) or {},
        "project_groups": getattr(project, "groups", {}) or {},
    }
    if repeated_session_project:
        payload["project_recording_design"] = {
            "sessions": getattr(project, "sessions", {}) or {},
            "recording_sources": getattr(project, "recording_sources", {}) or {},
            "recordings": getattr(project, "recordings", {}) or {},
        }
    return payload
