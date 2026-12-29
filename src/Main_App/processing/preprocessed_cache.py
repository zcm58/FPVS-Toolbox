"""Persist and restore a recording's exact preprocessed Raw, geometry and review evidence."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

import numpy as np

from Main_App.io.acquisition_metadata import (
    STUDIO_TRIGGER_EDGES_VERSION,
    attach_processed_geometry,
    cache_acquisition_identity,
    configured_channel_limit,
    geometry_identity_for_channels,
    restore_processed_geometry,
    uses_studio_trigger_bytes,
)
from Main_App.io.atomic_write import atomic_write
from Main_App.io.bdf_format import adjacent_bdf_clock
from Main_App.io.buffered_fif import save_raw_fif
from Main_App.io.memmap_paths import file_memmap_path
from Main_App.io.pipeline_events import (
    restore_canonical_event_metadata,
    snapshot_canonical_event_metadata,
)
from Main_App.io.recording_sources import companion_identity, file_revision, recording_revision
from Main_App.io.safe_file import regular_file_info
from Main_App.processing.analysis_spans import (
    AnalysisSpanPlanError,
    canonical_condition_event_map,
    validate_realized_target_analysis_span_plan,
)
from Main_App.processing.condition_electrode_interpolation import (
    CONDITION_INTERPOLATION_VERSION,
    normalize_condition_interpolation_requests,
    validate_condition_interpolation_provenance,
)
from Main_App.processing.fft_multinotch import (
    FFT_MULTINOTCH_COMPONENT_COUNT,
    FFT_MULTINOTCH_HALF_WIDTH_HZ,
    FFT_MULTINOTCH_METHOD_VERSION,
)
from Main_App.processing.kurtosis_qc import (
    KURTOSIS_AUTHORITY_POLICY_VERSION,
    KURTOSIS_CORROBORATOR_REGISTRY_VERSION,
    KURTOSIS_QC_METHOD_VERSION,
)
from Main_App.processing.interpolation_methods import (
    MANUAL_INTERPOLATION_KEY, STALE_REPAIR_SOURCE, manual_review_matches_source,
    require_stored_scalp_donors,
)
from Main_App.processing.pipeline_plan import pipeline_fingerprint_payload
from Main_App.processing.preflight_qc_pruning import safe_cache_directory
from Main_App.processing.preprocessed_cache_info import (
    restore_preprocessed_filter_info,
    snapshot_preprocessed_filter_info,
)
from Main_App.processing.raw_channel_qc import RAW_CHANNEL_QC_METHOD_VERSION
from Main_App.processing.signal_admission import signal_evidence
from Main_App.processing.recording_job_settings import (
    REMOVED_ELECTRODE_REVIEW_LIST_KEYS,
    REMOVED_ELECTRODE_REVIEW_SCALAR_KEYS,
    manual_removed_electrodes_for_file,
    mapping_list,
    participant_id_for_file,
    recording_id_for_file,
    recording_mapping_payload,
    rejected_auto_removals,
    removed_electrode_review_for_file,
    review_metadata_from_settings,
    string_list,
    string_list_mapping,
)
from Main_App.processing.removed_electrode_detection import (
    REMOVED_ELECTRODE_DETECTION_MODE_AUTO,
    manual_removed_electrodes_are_enabled,
    normalize_removed_electrode_detection_mode,
)
from Main_App.processing.toolbox_cache_paths import PREPROCESSED_CACHE_RELATIVE_DIRECTORY
from Main_App.projects.frequency_protocol import FrequencyProtocol
from Main_App.projects.studio_recording_identity import (
    STUDIO_SOURCE_APPROVALS_KEY,
    studio_source_approval,
)

logger = logging.getLogger("Main_App.Performance.process_runner")
PREPROC_CACHE_VERSION = "preprocessed-raw-v17-reviewed-electrodes"
KURTOSIS_REVIEW_AUDIT_KEYS = (
    "kurtosis_review_required_channels",
    "kurtosis_corroborated_channels",
    "kurtosis_user_approved_channels",
    "kurtosis_user_rejected_channels",
    "kurtosis_qc_evidence",
    "kurtosis_decision_plan",
)


def float_or_zero(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def float_list(value: Any) -> list[float]:
    if not isinstance(value, (list, tuple)):
        return []
    values: list[float] = []
    for item in value:
        try:
            number = float(item)
        except (TypeError, ValueError):
            continue
        if np.isfinite(number):
            values.append(number)
    return values


def fft_multinotch_skipped_list(value: Any) -> list[dict[str, object]]:
    if not isinstance(value, (list, tuple)):
        return []
    skipped: list[dict[str, object]] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        centers = float_list([item.get("center_hz")])
        reason = str(item.get("reason") or "").strip()
        if centers and reason:
            skipped.append({"center_hz": centers[0], "reason": reason})
    return skipped


def _text_or_empty(value: object) -> str:
    return str(value or "")


# These fields have the same normalization on cold publication and warm restoration.
_CHANNEL_QC_CACHE_FIELDS = (
    ("kurtosis_bad_channels", string_list),
    ("interpolated_channels", string_list),
    ("fft_multinotch_requested_centers_hz", float_list),
    ("fft_multinotch_applied_centers_hz", float_list),
    ("fft_multinotch_skipped_centers", fft_multinotch_skipped_list),
    ("raw_qc_bad_channels", string_list),
    ("raw_qc_low_variance_channels", string_list),
    ("raw_qc_high_amplitude_channels", string_list),
    ("raw_qc_rare_burst_channels", string_list),
    ("raw_qc_spatial_outlier_channels", string_list),
    ("raw_qc_manual_removed_channels", string_list),
    ("raw_qc_warning_rules", string_list),
    ("raw_qc_method_version", _text_or_empty),
    ("raw_qc_review_rules", string_list),
    ("raw_qc_candidate_sources", string_list_mapping),
    ("raw_qc_candidate_burden_findings", mapping_list),
    ("raw_qc_amplitude_review_findings", mapping_list),
    ("raw_qc_baseline_severe_review", bool),
    ("raw_qc_baseline_median_std_uv", float_or_zero),
    ("raw_qc_baseline_median_p2p_99_uv", float_or_zero),
    ("raw_qc_baseline_warning", bool),
    ("raw_qc_baseline_excluded", bool),
    ("raw_qc_scoring_scope", _text_or_empty),
)


def preprocessed_cache_enabled(settings: Dict[str, object]) -> bool:
    value = settings.get("enable_preprocessed_cache", True)
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off"}
    return bool(value)


def preprocessed_cache_payload(
    file_path: Path,
    settings: Dict[str, object],
    *,
    mne_version: str,
    frequency_protocol: FrequencyProtocol | None = None,
    event_map: Mapping[str, int] | None = None,
    source_revision: list[dict[str, object]] | None = None,
) -> Dict[str, object]:
    pipeline_identity = pipeline_fingerprint_payload(settings)
    if repairs := pipeline_identity.get(MANUAL_INTERPOLATION_KEY):
        owner = (settings.get("_fpvs_recording_id") or recording_id_for_file(file_path, settings)
                 or settings.get("_fpvs_participant_id") or participant_id_for_file(file_path, settings))
        if not manual_review_matches_source(file_path, recording_mapping_payload(repairs, owner)):
            raise ValueError(STALE_REPAIR_SOURCE)
    stat = file_path.stat()
    channel_limit = configured_channel_limit(settings)
    source_span_plan = settings.get("_fpvs_source_analysis_span_plan")
    if isinstance(source_span_plan, Mapping):
        analysis_span_identity: dict[str, object] | None = {
            "version": str(source_span_plan.get("version") or ""),
            "fingerprint": str(source_span_plan.get("fingerprint") or ""),
            "event_plan_fingerprint": str(
                source_span_plan.get("event_plan_fingerprint") or ""
            ),
            "protocol_fingerprint": str(
                source_span_plan.get("protocol_fingerprint") or ""
            ),
        }
    else:
        analysis_span_identity = None
    protocol_identity = (
        {
            "canonical_payload": frequency_protocol.canonical_payload(),
            "fingerprint": frequency_protocol.fingerprint,
        }
        if frequency_protocol is not None
        else None
    )
    condition_event_map_identity = (
        canonical_condition_event_map(event_map)
        if event_map is not None
        else None
    )
    effective_detector_mode = normalize_removed_electrode_detection_mode(
        settings.get("removed_electrode_detection_mode"),
        auto_detect_removed_electrodes=settings.get(
            "auto_detect_removed_electrodes",
            False,
        ),
    )
    relevant_settings = {
        "high_pass": settings.get("high_pass"),
        "low_pass": settings.get("low_pass"),
        "downsample_rate": settings.get("downsample_rate", settings.get("downsample")),
        "reject_thresh": settings.get("reject_thresh"),
        "kurtosis_auto_interpolate_all": settings.get("kurtosis_auto_interpolate_all", False),
        "kurtosis_screening_enabled": settings.get("kurtosis_screening_enabled", True),
        "raw_signal_screening_enabled": settings.get("raw_signal_screening_enabled", True),
        "ref_channel1": settings.get("ref_channel1", settings.get("ref_ch1")),
        "ref_channel2": settings.get("ref_channel2", settings.get("ref_ch2")),
        "stim_channel": settings.get("stim_channel"),
        "line_noise_filter_enabled": settings.get(
            "line_noise_filter_enabled",
            True,
        ),
        "line_noise_frequency_hz": settings.get("line_noise_frequency_hz", 60),
        "line_noise_filter_method_version": FFT_MULTINOTCH_METHOD_VERSION,
        "line_noise_filter_half_width_hz": FFT_MULTINOTCH_HALF_WIDTH_HZ,
        "line_noise_filter_component_count": FFT_MULTINOTCH_COMPONENT_COUNT,
        "max_idx_keep": channel_limit,
        "max_bad_chans": settings.get(
            "max_bad_chans",
            settings.get("max_bad_channels_alert_thresh"),
        ),
        "raw_channel_qc_method_version": RAW_CHANNEL_QC_METHOD_VERSION,
        "auto_detect_removed_electrodes": (
            effective_detector_mode == REMOVED_ELECTRODE_DETECTION_MODE_AUTO
        ),
        "removed_electrode_detection_mode": effective_detector_mode,
        "rejected_auto_removals": (
            rejected_auto_removals(removed_electrode_review_for_file(file_path, settings))
            if effective_detector_mode == REMOVED_ELECTRODE_DETECTION_MODE_AUTO else []
        ),
        "manual_removed_electrodes_enabled": (
            manual_removed_electrodes_are_enabled(settings)
        ),
        "removed_electrode_detection_choice_schema_version": settings.get(
            "removed_electrode_detection_choice_schema_version"
        ),
        "removed_electrode_detection_choice_status": settings.get(
            "removed_electrode_detection_choice_status"
        ),
        "removed_electrode_detection_choice_source": settings.get(
            "removed_electrode_detection_choice_source"
        ),
        "manual_removed_electrodes_for_file": manual_removed_electrodes_for_file(
            file_path,
            settings,
        ),
        "kurtosis_qc_method_version": KURTOSIS_QC_METHOD_VERSION,
        "kurtosis_authority_policy_version": KURTOSIS_AUTHORITY_POLICY_VERSION,
        "kurtosis_corroborator_registry_version": (
            KURTOSIS_CORROBORATOR_REGISTRY_VERSION
        ),
        "kurtosis_review_decisions_for_file": settings.get(
            "_fpvs_kurtosis_review_decisions",
            {},
        ),
    }
    for key in ("raw_signal_screening_enabled", "kurtosis_screening_enabled"):
        if relevant_settings.get(key) is True:
            relevant_settings.pop(key)
    condition_requests = normalize_condition_interpolation_requests(
        settings.get("_fpvs_condition_interpolation_requests"),
        excluded_condition_labels=settings.get("_fpvs_excluded_condition_labels", ()),
    )
    if condition_requests:
        relevant_settings["condition_electrode_interpolation"] = {
            "version": CONDITION_INTERPOLATION_VERSION,
            "requests": condition_requests,
        }
    acquisition_identity = cache_acquisition_identity(settings)
    if acquisition_identity is not None:
        relevant_settings["acquisition"] = acquisition_identity
    if uses_studio_trigger_bytes(settings):
        # Old processed FIFs lack the native predecessor of each Studio byte.
        relevant_settings["studio_trigger_edges"] = STUDIO_TRIGGER_EDGES_VERSION
    approved = studio_source_approval(settings.get(STUDIO_SOURCE_APPROVALS_KEY), file_path)
    return {
        **companion_identity(file_path),
        **({"source_sha256_by_file": approved} if approved is not None else {}),
        "version": PREPROC_CACHE_VERSION,
        "mne_version": mne_version,
        "source_path": str(file_path.resolve()),
        "source_size": int(stat.st_size),
        "source_mtime_ns": int(stat.st_mtime_ns),
        "source_revision": recording_revision(file_path) if source_revision is None else source_revision,
        "loader_profile": {
            "bdf_first_n_channels": channel_limit,
            "ref_channels": [
                relevant_settings["ref_channel1"],
                relevant_settings["ref_channel2"],
            ],
            "stim_channel": relevant_settings["stim_channel"],
        },
        "geometry": geometry_identity_for_channels(settings),
        "frequency_protocol": protocol_identity,
        "condition_event_map": condition_event_map_identity,
        "analysis_span_plan": analysis_span_identity,
        "preprocessing_settings": relevant_settings,
        **pipeline_identity,
    }


def preprocessed_cache_key(payload: Dict[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def preprocessed_cache_safe_stem(file_path: Path) -> str:
    return "".join(
        ch if ch.isalnum() or ch in {"-", "_"} else "_"
        for ch in file_path.stem
    )


def preprocessed_cache_paths(
    project_root: Path,
    file_path: Path,
    cache_key: str,
) -> Tuple[Path, Path]:
    safe_stem = preprocessed_cache_safe_stem(file_path)
    cache_dir = project_root / PREPROCESSED_CACHE_RELATIVE_DIRECTORY
    raw_path = cache_dir / f"{safe_stem}_{cache_key[:16]}_raw.fif"
    meta_path = cache_dir / f"{safe_stem}_{cache_key[:16]}.json"
    return raw_path, meta_path


def raw_cache_path_for_meta(meta_path: Path) -> Path:
    return meta_path.with_name(f"{meta_path.stem}_raw.fif")


def prune_stale_preprocessed_cache(
    *,
    cache_dir: Path,
    source_path: str,
    keep_meta_path: Path,
) -> int:
    if not cache_dir.exists():
        return 0

    pruned = 0
    safe_stem = preprocessed_cache_safe_stem(Path(source_path))
    for meta_path in cache_dir.glob(f"{safe_stem}_*.json"):
        if meta_path == keep_meta_path:
            continue
        try:
            metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning(
                "preproc_cache_prune_skip_unreadable_meta meta=%s error=%s",
                meta_path,
                exc,
            )
            continue

        payload = metadata.get("payload")
        if not isinstance(payload, dict) or payload.get("source_path") != source_path:
            continue

        raw_path = raw_cache_path_for_meta(meta_path)
        try:
            if raw_path.exists():
                raw_path.unlink()
            meta_path.unlink()
            pruned += 1
        except OSError as exc:
            logger.warning(
                "preproc_cache_prune_failed meta=%s raw=%s error=%s",
                meta_path,
                raw_path,
                exc,
            )
    return pruned


def _fif_revisions(raw_path: Path, parts) -> list[dict[str, object]]:
    """Bind all MNE parts to the sidecar without rereading the EEG payload."""
    revisions = []
    for index, part in enumerate(parts):
        expected = raw_path if index == 0 else raw_path.with_name(f"{raw_path.stem}-{index}.fif")
        if Path(part).absolute() != expected.absolute():
            raise ValueError("Unexpected split FIF cache file.")
        stat = regular_file_info(expected)
        if stat is None:
            raise FileNotFoundError(expected)
        revisions.append(file_revision(expected, stat))
    if not revisions:
        raise ValueError("Missing preprocessed FIF cache file.")
    return revisions


def load_preprocessed_cache(
    *,
    file_path: Path,
    settings: Dict[str, object],
    project_root: Path,
    mne_module: Any,
    frequency_protocol: FrequencyProtocol | None = None,
    event_map: Mapping[str, int] | None = None,
    source_revision: list[dict[str, object]] | None = None,
) -> Tuple[Optional[Any], Optional[Dict[str, Any]], int, str]:
    if not preprocessed_cache_enabled(settings):
        return None, None, 0, "disabled"

    payload = preprocessed_cache_payload(
        file_path,
        settings,
        mne_version=str(getattr(mne_module, "__version__", "unknown")),
        frequency_protocol=frequency_protocol,
        event_map=event_map,
        source_revision=source_revision,
    )
    cache_key = preprocessed_cache_key(payload)
    raw_path, meta_path = preprocessed_cache_paths(project_root, file_path, cache_key)
    if not raw_path.exists() or not meta_path.exists():
        return None, None, 0, "miss"

    try:
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        if metadata.get("cache_key") != cache_key or metadata.get("payload") != payload:
            return None, None, 0, "miss_metadata_mismatch"
        audit_before = metadata.get("audit_before")
        if not isinstance(audit_before, dict):
            return None, None, 0, "miss_missing_audit"
        if file_path.suffix.lower() == ".bdf" and adjacent_bdf_clock(audit_before.get("sfreq")):
            return None, None, 0, "miss_native_bdf_clock"
        from Main_App.processing.temporal_filters import validate_recording_filter
        try:
            validate_recording_filter(settings, audit_before.get("sfreq"))
        except (ValueError, TypeError, OverflowError):
            return None, None, 0, "miss_invalid_filter_design"
        if audit_before.get("source_sha256_by_file") != payload.get("source_sha256_by_file"):
            return None, None, 0, "miss_studio_source_evidence"
        exact_filter_info = metadata.get("exact_filter_info")
        if not isinstance(exact_filter_info, Mapping):
            return None, None, 0, "miss_missing_filter_metadata"
        revisions = metadata.get("fif_revisions")
        if not isinstance(revisions, list) or not revisions:
            return None, None, 0, "miss_missing_fif_identity"
        if _fif_revisions(raw_path, [raw_path])[0] != revisions[0]:
            return None, None, 0, "miss_fif_changed"
        memmap_path = str(file_memmap_path(raw_path))
        raw = mne_module.io.read_raw_fif(
            str(raw_path),
            preload=memmap_path,
            verbose=False,
        )
        if _fif_revisions(raw_path, raw.filenames) != revisions:
            raw.close()
            return None, None, 0, "miss_fif_changed"
        try:
            restore_preprocessed_filter_info(
                raw, exact_filter_info, settings, cache_key=cache_key,
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raw.close()
            return None, None, 0, "miss_filter_metadata_mismatch"
        try:
            require_stored_scalp_donors(metadata)
            proof = signal_evidence(raw, settings, restoring=True)
            if proof != metadata.get("signal_evidence"):
                raise ValueError("Missing or mismatched signal evidence.")
        except (KeyError, TypeError, ValueError, OverflowError):
            raw.close()
            return None, None, 0, "miss_signal_evidence"
        cached_geometry = metadata.get("geometry")
        observed_geometry = restore_processed_geometry(raw, settings, cached_geometry)
        if (
            not isinstance(cached_geometry, Mapping)
            or dict(cached_geometry) != observed_geometry
        ):
            close = getattr(raw, "close", None)
            if callable(close):
                close()
            return None, None, 0, "miss_geometry_mismatch"
        try:
            restore_canonical_event_metadata(
                raw, metadata.get("canonical_events"), cache_key=cache_key,
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raw.close()
            return None, None, 0, "miss_event_metadata_mismatch"
        source_span_plan = settings.get("_fpvs_source_analysis_span_plan")
        cached_source_span_plan = metadata.get("source_analysis_span_plan")
        cached_target_span_plan = metadata.get("realized_analysis_span_plan")
        require_analysis_spans = bool(
            settings.get("_fpvs_require_analysis_spans", False)
            or settings.get("_fpvs_condition_interpolation_requests")
        )
        if require_analysis_spans:
            if (
                not isinstance(source_span_plan, Mapping)
                or not isinstance(cached_source_span_plan, Mapping)
                or dict(cached_source_span_plan) != dict(source_span_plan)
                or not isinstance(
                cached_target_span_plan,
                Mapping,
                )
            ):
                close = getattr(raw, "close", None)
                if callable(close):
                    close()
                return None, None, 0, "miss_missing_analysis_spans"
            try:
                realized_span_plan = validate_realized_target_analysis_span_plan(
                    cached_target_span_plan,
                    source_plan=source_span_plan,
                    target_sfreq_hz=float(raw.info["sfreq"]),
                    target_n_times=int(raw.n_times),
                    target_first_samp=int(raw.first_samp),
                )
            except AnalysisSpanPlanError:
                close = getattr(raw, "close", None)
                if callable(close):
                    close()
                return None, None, 0, "miss_analysis_span_mismatch"
            settings["_fpvs_realized_analysis_span_plan"] = realized_span_plan
            settings["_fpvs_analysis_scoring_sample_count"] = int(
                realized_span_plan["unique_sample_count"]
            )
        for key, normalize in _CHANNEL_QC_CACHE_FIELDS:
            settings[f"_fpvs_{key}"] = normalize(metadata.get(key))
        settings["_fpvs_raw_qc_scoring_spans"] = [
            list(span)
            for span in metadata.get("raw_qc_scoring_spans", [])
            if isinstance(span, list) and len(span) == 2
        ]
        settings["_fpvs_raw_qc_scoring_sample_count"] = int(
            metadata.get("raw_qc_scoring_sample_count") or 0
        )
        settings["_fpvs_geometry"] = observed_geometry
        settings["_fpvs_retained_scalp_channels"] = list(
            observed_geometry["retained_scalp_channels"]
        )
        settings["_fpvs_retained_scalp_set_fingerprint"] = str(
            observed_geometry["retained_scalp_set_fingerprint"]
        )
        settings["_fpvs_interpolation_status"] = str(
            metadata.get("interpolation_status") or ""
        )
        settings["_fpvs_interpolation_requested_channels"] = string_list(
            metadata.get("interpolation_requested_channels")
        )
        settings["_fpvs_interpolation_error"] = str(
            metadata.get("interpolation_error") or ""
        )
        condition_proof = validate_condition_interpolation_provenance(
            metadata.get("condition_electrode_interpolation"),
            requests=settings.get("_fpvs_condition_interpolation_requests"),
            analysis_span_plan=settings.get("_fpvs_realized_analysis_span_plan"),
            geometry=observed_geometry,
        )
        settings.pop("_fpvs_condition_interpolation_provenance", None)
        if condition_proof is not None:
            settings["_fpvs_condition_interpolation_provenance"] = condition_proof
        for key in REMOVED_ELECTRODE_REVIEW_LIST_KEYS:
            settings[f"_fpvs_{key}"] = string_list(metadata.get(key))
        for key in REMOVED_ELECTRODE_REVIEW_SCALAR_KEYS:
            settings[f"_fpvs_{key}"] = str(metadata.get(key) or "")
        settings.update({f"_fpvs_{key}": metadata.get(key) for key in KURTOSIS_REVIEW_AUDIT_KEYS})
        settings["_fpvs_fir_applied"] = exact_filter_info["fir_applied"]
        settings["_fpvs_average_reference_applied"] = True
        settings["_fpvs_initial_reference_mode"] = proof["initial_reference_mode"]
        settings["_fpvs_initial_ref_pair"] = tuple(proof["initial_reference_channels"])
        settings["_fpvs_initial_ref_ok"] = bool(settings["_fpvs_initial_ref_pair"])
        return raw, audit_before, int(metadata.get("n_rejected", 0)), "hit"
    except Exception as exc:
        logger.warning(
            "preproc_cache_read_failed file=%s cache=%s error=%s",
            file_path.name,
            raw_path,
            exc,
        )
        if "raw" in locals() and raw is not None:
            raw.close()
        return None, None, 0, "read_error"


def store_preprocessed_cache(
    *,
    raw: Any,
    file_path: Path,
    settings: Dict[str, object],
    project_root: Path,
    mne_module: Any,
    audit_before: Dict[str, Any],
    n_rejected: int,
    frequency_protocol: FrequencyProtocol | None = None,
    event_map: Mapping[str, int] | None = None,
    source_revision: list[dict[str, object]] | None = None,
    verified_signal: dict | None = None,
) -> str:
    if not preprocessed_cache_enabled(settings):
        return "disabled"

    payload = preprocessed_cache_payload(
        file_path,
        settings,
        mne_version=str(getattr(mne_module, "__version__", "unknown")),
        frequency_protocol=frequency_protocol,
        event_map=event_map,
        source_revision=source_revision,
    )
    cache_key = preprocessed_cache_key(payload)
    raw_path, meta_path = preprocessed_cache_paths(project_root, file_path, cache_key)

    try:
        if audit_before.get("source_sha256_by_file") != payload.get("source_sha256_by_file"):
            raise ValueError("Preprocessing cache requires matching Studio recording admission evidence.")
        if not safe_cache_directory(project_root.absolute(), raw_path.parent.absolute()):
            raise OSError(f"Refusing a redirected preprocessed cache directory: {raw_path.parent}")
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        if not safe_cache_directory(project_root.absolute(), raw_path.parent.absolute()):
            raise OSError(f"Refusing a redirected preprocessed cache directory: {raw_path.parent}")
        if verified_signal is None:
            verified_signal = signal_evidence(raw, settings)
        exact_filter_info = snapshot_preprocessed_filter_info(
            raw.info, settings, cache_key=cache_key,
        )
        if settings.get("_fpvs_require_analysis_spans", False) or settings.get("_fpvs_condition_interpolation_requests"):
            source_span_plan = settings.get("_fpvs_source_analysis_span_plan")
            target_span_plan = settings.get("_fpvs_realized_analysis_span_plan")
            if not isinstance(source_span_plan, Mapping) or not isinstance(
                target_span_plan,
                Mapping,
            ):
                raise AnalysisSpanPlanError(
                    "Preprocessed cache requires current source and target span plans."
                )
            validate_realized_target_analysis_span_plan(
                target_span_plan,
                source_plan=source_span_plan,
                target_sfreq_hz=float(raw.info["sfreq"]),
                target_n_times=int(raw.n_times),
                target_first_samp=int(raw.first_samp),
            )
        geometry_identity = attach_processed_geometry(raw, settings)
        settings["_fpvs_geometry"] = geometry_identity
        settings["_fpvs_retained_scalp_channels"] = list(
            geometry_identity["retained_scalp_channels"]
        )
        settings["_fpvs_retained_scalp_set_fingerprint"] = str(
            geometry_identity["retained_scalp_set_fingerprint"]
        )
        condition_proof = validate_condition_interpolation_provenance(
            settings.get("_fpvs_condition_interpolation_provenance"),
            requests=settings.get("_fpvs_condition_interpolation_requests"),
            analysis_span_plan=settings.get("_fpvs_realized_analysis_span_plan"),
            geometry=geometry_identity,
        )
        regular_file_info(raw_path)
        for split_path in raw_path.parent.glob(f"{raw_path.stem}-*.fif"):
            regular_file_info(split_path)
        # Preserve the established layout for condition-local repairs.
        buffer_size_sec = None if condition_proof is not None else 4.0
        parts = save_raw_fif(
            raw, str(raw_path), fmt="double", buffer_size_sec=buffer_size_sec,
            overwrite=True, verbose=False,
        )
        metadata = {
            "cache_key": cache_key,
            "payload": payload,
            "exact_filter_info": exact_filter_info,
            "signal_evidence": verified_signal,
            "fif_revisions": _fif_revisions(raw_path, parts),
            "geometry": geometry_identity,
            "retained_scalp_channels": list(
                geometry_identity["retained_scalp_channels"]
            ),
            "retained_scalp_set_fingerprint": str(
                geometry_identity["retained_scalp_set_fingerprint"]
            ),
            "source_analysis_span_plan": settings.get(
                "_fpvs_source_analysis_span_plan"
            ),
            "realized_analysis_span_plan": settings.get(
                "_fpvs_realized_analysis_span_plan"
            ),
            "audit_before": audit_before,
            "n_rejected": int(n_rejected),
            **{key: normalize(settings.get(f"_fpvs_{key}")) for key, normalize in _CHANNEL_QC_CACHE_FIELDS},
            "interpolation_status": str(
                settings.get("_fpvs_interpolation_status") or ""
            ),
            "interpolation_requested_channels": string_list(
                settings.get("_fpvs_interpolation_requested_channels")
            ),
            "interpolation_error": str(
                settings.get("_fpvs_interpolation_error") or ""
            ),
            "condition_electrode_interpolation": condition_proof,
            "raw_signal_screening_enabled": settings.get("raw_signal_screening_enabled", True),
            "raw_qc_scoring_spans": settings.get(
                "_fpvs_raw_qc_scoring_spans",
                [],
            ),
            "raw_qc_scoring_sample_count": int(
                settings.get("_fpvs_raw_qc_scoring_sample_count") or 0
            ),
            **review_metadata_from_settings(settings),
            **{key: settings.get(f"_fpvs_{key}") for key in KURTOSIS_REVIEW_AUDIT_KEYS},
        }
        canonical_metadata = snapshot_canonical_event_metadata(raw, cache_key=cache_key)
        if canonical_metadata is not None:
            metadata["canonical_events"] = canonical_metadata
        with atomic_write(meta_path) as stream:
            stream.write(json.dumps(metadata, sort_keys=True, default=str))
        pruned = prune_stale_preprocessed_cache(
            cache_dir=raw_path.parent,
            source_path=str(file_path.resolve()),
            keep_meta_path=meta_path,
        )
        if pruned:
            logger.debug(
                "preproc_cache_pruned file=%s count=%d",
                file_path.name,
                pruned,
            )
        return "stored"
    except Exception as exc:
        logger.warning(
            "preproc_cache_write_failed file=%s cache=%s error=%s",
            file_path.name,
            raw_path,
            exc,
        )
        return "write_error"
