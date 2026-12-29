"""Resolve one processing job's project identity, routing and reviewed settings."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Mapping

from Main_App.processing.condition_electrode_interpolation import normalize_condition_interpolation_requests
from Main_App.processing.experimental_settings import scope_recording_methods
from Main_App.processing.pipeline_plan import PREPARED_RAW_QC_BY_FILE
from Main_App.processing.removed_electrode_detection import (
    REMOVED_ELECTRODE_DETECTION_MODE_AUTO,
    manual_removed_electrodes_for_recording,
    normalize_removed_electrode_detection_mode,
    removed_electrode_agreement_status,
)
from Main_App.projects.frequency_protocol import (
    FrequencyProtocol,
    FrequencyProtocolError,
    normalize_frequency_protocol,
)
from Main_App.projects.grouping import validate_group_folder_name
from Main_App.projects.preprocessing_settings import (
    is_participant_condition_excluded,
    is_recording_condition_excluded,
    normalize_manual_excluded_participants,
    normalize_manual_excluded_recordings,
)
from Main_App.projects.studio_recording_identity import (
    STUDIO_SOURCE_APPROVALS_KEY,
    studio_source_path_key,
)

REMOVED_ELECTRODE_REVIEW_LIST_KEYS = (
    "removed_electrode_original_auto_flagged",
    "removed_electrode_accepted_auto_flagged",
    "removed_electrode_rejected_auto_flagged",
    "removed_electrode_manual_additions",
    "removed_electrode_final_confirmed_removed",
    "removed_electrode_manual_only_missed_by_auto",
    "removed_electrode_auto_manual_overlap",
)
REMOVED_ELECTRODE_REVIEW_SCALAR_KEYS = ("removed_electrode_agreement_status",)


def string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item).strip()]
    return []


def mapping_list(value: Any) -> list[dict[str, object]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def string_list_mapping(value: Any) -> dict[str, list[str]]:
    if not isinstance(value, Mapping):
        return {}
    return {
        str(key): string_list(items)
        for key, items in value.items()
        if str(key).strip()
    }


def project_frequency_protocol(settings: Mapping[str, object]) -> FrequencyProtocol:
    raw_protocol = settings.get("frequency_protocol")
    if raw_protocol is None:
        raise RuntimeError(
            "A confirmed project FPVS protocol is required for processing."
        )
    try:
        protocol = normalize_frequency_protocol(raw_protocol)
    except FrequencyProtocolError as exc:
        raise RuntimeError(f"Invalid project FPVS protocol: {exc}") from exc
    if not protocol.is_ready:
        raise RuntimeError(
            "The project FPVS protocol requires confirmation and an expected "
            "analyzed oddball-cycle count before processing."
        )
    return protocol


def preflight_event_plan_for_file(
    file_path: Path,
    settings: Mapping[str, object],
) -> Mapping[str, Any]:
    plans = settings.get("_fpvs_preflight_event_plans_by_file")
    if not isinstance(plans, Mapping):
        raise RuntimeError(
            "Processing requires the reviewed preflight marker plan for every file."
        )
    for candidate in event_plan_keys(file_path):
        value = plans.get(candidate)
        if isinstance(value, Mapping):
            return value
    raise RuntimeError(
        f"No reviewed preflight marker plan was supplied for {file_path.name}."
    )


def event_plan_keys(file_path: Path) -> list[str]:
    candidates = [str(file_path), file_path.name]
    try:
        candidates.insert(0, str(file_path.resolve()))
    except (OSError, RuntimeError):
        pass
    return candidates


def participant_id_for_file(file_path: Path, settings: Dict[str, object]) -> str:
    mapping = settings.get("_fpvs_participant_id_by_file")
    if isinstance(mapping, dict):
        direct = mapping.get(str(file_path.resolve()))
        if direct:
            return str(direct)
        for raw_path, participant_id in mapping.items():
            try:
                if Path(str(raw_path)).resolve() == file_path.resolve():
                    return str(participant_id)
            except (OSError, RuntimeError, TypeError, ValueError):
                continue
    return file_path.stem


def mapped_text_for_file(
    file_path: Path,
    settings: Mapping[str, object],
    setting_key: str,
) -> str | None:
    mapping = settings.get(setting_key)
    if not isinstance(mapping, Mapping):
        return None
    file_key = str(file_path.resolve())
    direct = mapping.get(file_key)
    if direct is not None and str(direct).strip():
        return str(direct).strip()
    for raw_path, value in mapping.items():
        try:
            if Path(str(raw_path)).resolve() == file_path.resolve():
                text = str(value).strip()
                return text or None
        except (OSError, RuntimeError, TypeError, ValueError):
            continue
    return None


def recording_id_for_file(
    file_path: Path,
    settings: Mapping[str, object],
) -> str | None:
    return mapped_text_for_file(file_path, settings, "_fpvs_recording_id_by_file")


def excluded_condition_labels_for_file(
    file_path: Path,
    settings: Mapping[str, object],
    event_map: Mapping[str, int],
) -> tuple[str, ...]:
    """Resolve the exact project conditions omitted from one recording."""

    participant_id = participant_id_for_file(file_path, dict(settings))
    recording_id = recording_id_for_file(file_path, settings)
    participant_exclusions = settings.get("manual_excluded_participant_conditions")
    recording_exclusions = settings.get("manual_excluded_recording_conditions")
    excluded: list[str] = []
    for label in event_map:
        if is_participant_condition_excluded(
            participant_exclusions if isinstance(participant_exclusions, Mapping) else None,
            participant_id,
            label,
        ) or (
            recording_id is not None
            and is_recording_condition_excluded(
                recording_exclusions if isinstance(recording_exclusions, Mapping) else None,
                recording_id,
                label,
            )
        ):
            excluded.append(str(label))
    return tuple(excluded)


def recording_mapping_payload(
    value: object,
    recording_id: str,
) -> dict[str, object]:
    """Return one case-insensitive recording payload from a persisted map."""

    if not isinstance(value, Mapping):
        return {}
    lookup = recording_id.casefold()
    for raw_id, raw_payload in value.items():
        if str(raw_id).strip().casefold() != lookup:
            continue
        if isinstance(raw_payload, Mapping):
            return {str(key): item for key, item in raw_payload.items()}
        return {}
    return {}


def recording_job_settings(file_path: Path, settings: Dict[str, object]) -> Dict[str, object]:
    """Keep the full run identity and send only this recording's reviewed evidence."""
    local = dict(settings)
    if "_fpvs_run_presets_by_recording" in local:
        identity = recording_id_for_file(file_path, settings) or participant_id_for_file(file_path, settings)
        local["_fpvs_run_pipeline_preset"] = local.pop("_fpvs_run_presets_by_recording")[identity]
    if "manual_interpolation_by_recording" in local or "ica_artifact_review" in local:
        identity = recording_id_for_file(file_path, settings) or participant_id_for_file(file_path, settings)
        scope_recording_methods(local, identity)
    approvals = local.get(STUDIO_SOURCE_APPROVALS_KEY)
    if approvals:
        local[STUDIO_SOURCE_APPROVALS_KEY] = {}
        if file_path.suffix.lower() in {".vhdr", ".bvrh"}:
            key = studio_source_path_key(file_path)
            if key not in approvals:
                key = studio_source_path_key(file_path.resolve())
            if key in approvals:
                local[STUDIO_SOURCE_APPROVALS_KEY] = {key: approvals[key]}
    plans = settings.get("_fpvs_preflight_event_plans_by_file")
    if type(plans) is dict:
        local["_fpvs_preflight_event_plans_by_file"] = {
            key: plans[key] for key in event_plan_keys(file_path) if key in plans
        }
    decisions = settings.get("kurtosis_review_decisions_by_recording")
    if type(decisions) is dict and decisions and all(type(key) is str for key in decisions):
        identity = recording_id_for_file(file_path, settings) or participant_id_for_file(file_path, settings)
        lookup = identity.casefold()
        matched = {}
        for key, value in decisions.items():
            if key.strip().casefold() == lookup:
                matched[key] = value
                break
        local["kurtosis_review_decisions_by_recording"] = matched
    prepared_raw_qc = local.pop(PREPARED_RAW_QC_BY_FILE, None)
    if isinstance(prepared_raw_qc, Mapping):
        path = str(file_path.resolve())
        if path in prepared_raw_qc:
            local[PREPARED_RAW_QC_BY_FILE] = {path: prepared_raw_qc[path]}
    return local


def session_id_for_file(
    file_path: Path,
    settings: Mapping[str, object],
) -> str | None:
    return mapped_text_for_file(file_path, settings, "_fpvs_session_id_by_file")


def output_stem_for_file(
    file_path: Path,
    settings: Mapping[str, object],
) -> str:
    return (
        mapped_text_for_file(file_path, settings, "_fpvs_output_stem_by_file")
        or participant_id_for_file(file_path, dict(settings))
    )


def group_id_for_file(
    file_path: Path,
    settings: Dict[str, object],
) -> str | None:
    return mapped_text_for_file(file_path, settings, "_fpvs_group_id_by_file")


def manual_removed_electrodes_for_file(
    file_path: Path,
    settings: Dict[str, object],
) -> list[str]:
    return list(
        manual_removed_electrodes_for_recording(
            settings,
            participant_id=participant_id_for_file(file_path, settings),
            recording_id=recording_id_for_file(file_path, settings),
        )
    )


def manual_excluded_participants(settings: Dict[str, object]) -> set[str]:
    return {
        participant.casefold()
        for participant in normalize_manual_excluded_participants(
            settings.get("manual_excluded_participants")
        )
    }


def manual_excluded_recordings(settings: Dict[str, object]) -> set[str]:
    return {
        recording.casefold()
        for recording in normalize_manual_excluded_recordings(
            settings.get("manual_excluded_recordings")
        )
    }


def removed_electrode_review_for_file(
    file_path: Path,
    settings: Dict[str, object],
) -> dict[str, object]:
    return removed_electrode_review_for_recording(
        settings, participant_id_for_file(file_path, settings), recording_id_for_file(file_path, settings),
    )


def removed_electrode_review_for_recording(
    settings: Mapping[str, object], participant_id: str, recording_id: str | None,
) -> dict[str, object]:
    recording_source = settings.get("_fpvs_removed_electrode_review_by_recording")
    if recording_id and isinstance(recording_source, dict):
        direct = recording_source.get(recording_id)
        if isinstance(direct, dict):
            return dict(direct)
        recording_key = recording_id.casefold()
        for raw_id, payload in recording_source.items():
            if str(raw_id).casefold() == recording_key and isinstance(payload, dict):
                return dict(payload)

    source = settings.get("_fpvs_removed_electrode_review_by_pid")
    if not isinstance(source, dict):
        return {}
    direct = source.get(participant_id)
    if isinstance(direct, dict):
        return dict(direct)
    participant_key = participant_id.casefold()
    for raw_pid, payload in source.items():
        if str(raw_pid).casefold() == participant_key and isinstance(payload, dict):
            return dict(payload)
    return {}


def rejected_auto_removals(review: Mapping[str, object]) -> list[str]:
    """Return only dismissals of detector suggestions from this review."""
    def names(key: str) -> set[str]:
        value = review.get(f"removed_electrode_{key}", review.get(key))
        return {item.strip().casefold() for item in string_list(value)}

    return sorted(names("original_auto_flagged") & names("rejected_auto_flagged"))


def reviewed_raw_qc_channels(candidates, manual, review: Mapping[str, object]) -> tuple[str, ...]:
    """A dismissed suggestion cannot override independent manual repairs."""
    rejected = set(rejected_auto_removals(review))
    rejected.difference_update(name.casefold() for name in manual)
    return tuple(name for name in candidates if name.casefold() not in rejected)


def apply_removed_electrode_review_metadata(
    file_path: Path,
    settings: Dict[str, object],
) -> dict[str, object]:
    review = removed_electrode_review_for_file(file_path, settings)
    for key in REMOVED_ELECTRODE_REVIEW_LIST_KEYS:
        short_key = key.removeprefix("removed_electrode_")
        settings[f"_fpvs_{key}"] = string_list(
            review.get(key, review.get(short_key))
        )
    for key in REMOVED_ELECTRODE_REVIEW_SCALAR_KEYS:
        short_key = key.removeprefix("removed_electrode_")
        settings[f"_fpvs_{key}"] = str(review.get(key, review.get(short_key)) or "")

    prefix = "_fpvs_removed_electrode_"
    if not settings.get("auto_detect_removed_electrodes"):
        settings[prefix + "manual_only_missed_by_auto"] = []
        settings[prefix + "auto_manual_overlap"] = []
        settings[prefix + "agreement_status"] = "Not evaluated (disabled)"
        return review
    if not review:
        return review
    # Previously saved removals are hidden from the preflight suggestions.
    # Count their detector evidence without inventing a review decision.
    confirmed = string_list(settings[prefix + "final_confirmed_removed"])
    original = string_list(settings[prefix + "original_auto_flagged"])
    detected = {name.casefold() for name in string_list(settings.get("_fpvs_raw_qc_low_variance_channels"))}
    flags = original + [name for name in confirmed if name.casefold() in detected]
    matches = {name.casefold() for name in flags}
    settings[prefix + "manual_only_missed_by_auto"] = [
        name for name in confirmed if name.casefold() not in matches
    ]
    settings[prefix + "auto_manual_overlap"] = [
        name for name in confirmed if name.casefold() in matches
    ]
    settings[prefix + "agreement_status"] = removed_electrode_agreement_status(
        original_auto_flagged=flags, final_confirmed=confirmed,
    )
    return review


def review_metadata_from_settings(settings: Dict[str, object]) -> dict[str, object]:
    payload: dict[str, object] = {}
    for key in REMOVED_ELECTRODE_REVIEW_LIST_KEYS:
        payload[key] = string_list(settings.get(f"_fpvs_{key}"))
    for key in REMOVED_ELECTRODE_REVIEW_SCALAR_KEYS:
        payload[key] = str(settings.get(f"_fpvs_{key}") or "")
    return payload


def raw_channel_qc_payload_with_review(
    payload: Dict[str, object],
    settings: Dict[str, object],
) -> Dict[str, object]:
    enriched = dict(payload)
    enriched.update(review_metadata_from_settings(settings))
    return enriched


def participant_is_manually_excluded(
    file_path: Path,
    settings: Dict[str, object],
) -> tuple[bool, str]:
    participant_id = participant_id_for_file(file_path, settings)
    excluded = manual_excluded_participants(settings)
    return participant_id.casefold() in excluded, participant_id


def recording_is_manually_excluded(
    file_path: Path,
    settings: Dict[str, object],
) -> tuple[bool, str | None]:
    recording_id = recording_id_for_file(file_path, settings)
    if not recording_id:
        return False, None
    return recording_id.casefold() in manual_excluded_recordings(settings), recording_id


def preflight_recording_exclusion_paths(settings: Dict[str, object]) -> set[str]:
    paths = string_list(settings.get("_fpvs_preflight_recording_not_started_files"))
    resolved: set[str] = set()
    for raw_path in paths:
        try:
            resolved.add(str(Path(raw_path).resolve()).casefold())
        except (OSError, RuntimeError, TypeError, ValueError):
            resolved.add(str(raw_path).casefold())
    return resolved


def file_in_preflight_recording_exclusions(
    file_path: Path,
    settings: Dict[str, object],
) -> bool:
    exclusions = preflight_recording_exclusion_paths(settings)
    if not exclusions:
        return False
    try:
        key = str(file_path.resolve()).casefold()
    except (OSError, RuntimeError, ValueError):
        key = str(file_path).casefold()
    return key in exclusions


def settings_for_file(
    file_path: Path,
    settings: Mapping[str, object],
) -> Dict[str, object]:
    """Return per-file settings with strict canonical group output routing."""

    file_settings = dict(settings)
    effective_detector_mode = normalize_removed_electrode_detection_mode(
        file_settings.get("removed_electrode_detection_mode"),
        auto_detect_removed_electrodes=file_settings.get(
            "auto_detect_removed_electrodes",
            False,
        ),
    )
    file_settings["removed_electrode_detection_mode"] = effective_detector_mode
    file_settings["auto_detect_removed_electrodes"] = (
        effective_detector_mode == REMOVED_ELECTRODE_DETECTION_MODE_AUTO
    )
    participant_id = participant_id_for_file(file_path, file_settings)
    file_settings["_fpvs_source_file_path"] = str(file_path.resolve())
    file_settings["_fpvs_participant_id"] = participant_id
    file_settings["output_recording_stem"] = output_stem_for_file(
        file_path,
        file_settings,
    )
    recording_id = recording_id_for_file(file_path, file_settings)
    session_id = session_id_for_file(file_path, file_settings)
    session_label = mapped_text_for_file(
        file_path,
        file_settings,
        "_fpvs_session_label_by_file",
    )
    visit_index = mapped_text_for_file(
        file_path,
        file_settings,
        "_fpvs_visit_index_by_file",
    )
    days_from_baseline = mapped_text_for_file(
        file_path,
        file_settings,
        "_fpvs_days_from_baseline_by_file",
    )
    if recording_id:
        file_settings["_fpvs_recording_id"] = recording_id
    processing_id = recording_id or participant_id
    scope_recording_methods(file_settings, processing_id)
    if "condition_electrode_interpolation_requests" in file_settings:
        file_settings["_fpvs_condition_interpolation_requests"] = normalize_condition_interpolation_requests(
            recording_mapping_payload(
                file_settings.get("condition_electrode_interpolation_requests"), processing_id,
            )
        )
    if "kurtosis_review_decisions_by_recording" in file_settings:
        file_settings["_fpvs_kurtosis_review_decisions"] = (
            recording_mapping_payload(
                file_settings.get("kurtosis_review_decisions_by_recording"),
                processing_id,
            )
        )
    if session_id:
        file_settings["_fpvs_session_id"] = session_id
    if session_label:
        file_settings["_fpvs_session_label"] = session_label
    if visit_index:
        file_settings["_fpvs_visit_index"] = int(visit_index)
    if days_from_baseline:
        file_settings["_fpvs_days_from_baseline"] = float(days_from_baseline)
    grouped_project = bool(file_settings.get("_fpvs_grouped_project", False))
    output_group_by_file = file_settings.get("_fpvs_output_group_by_file")
    if output_group_by_file is None:
        if grouped_project:
            raise ValueError(
                "Grouped processing requires a canonical per-file output-folder "
                "mapping."
            )
        return file_settings
    if not isinstance(output_group_by_file, Mapping):
        raise ValueError("_fpvs_output_group_by_file must be a path-to-folder mapping.")

    file_key = str(file_path.resolve())
    if file_key not in output_group_by_file:
        raise ValueError(
            "Grouped processing has no output-folder assignment for raw file: "
            f"{file_key}"
        )
    file_settings["output_group_folder"] = validate_group_folder_name(
        output_group_by_file[file_key]
    )
    return file_settings
