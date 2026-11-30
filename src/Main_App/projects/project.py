"""Project model and manifest persistence helpers."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Collection
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Mapping

from .manifest_store import manifest_file_path, project_manifest_transaction
from .hardware import (
    HARDWARE_SETTINGS_KEYS, brain_products_qc_defaults, hardware_supports_calibrated_qc,
    normalize_hardware_settings,
    resolve_hardware,
)

from .experimental_qc_settings import (
    ExperimentalQcSettings,
    normalize_experimental_qc_settings,
    normalize_project_experimental_qc_settings,
)
from .frequency_protocol import (
    FREQUENCY_PROTOCOL_STATUS_CONFIRMATION_REQUIRED,
    FrequencyProtocol,
    new_manual_frequency_protocol,
    normalize_frequency_protocol,
)
from .raw_identity import normalize_source_studies, validate_source_participants
from .condition_trigger_maps import validate_project_trigger_maps
from .grouping import (
    make_group_id as make_group_id,
    normalize_project_groups,
    normalize_project_participants,
)
from .preprocessing_settings import (
    OPTIONAL_PREPROCESSING_KEYS,
    PREPROCESSING_CANONICAL_KEYS,
    RECORDING_CACHE_SETTING_KEYS,
    REMOVED_ELECTRODE_DETECTION_CHOICE_CANONICAL_KEYS,
    REMOVED_ELECTRODE_DETECTION_CHOICE_SOURCE_USER_CONFIRMED,
    REMOVED_ELECTRODE_DETECTION_CHOICE_STATUS_CONFIRMATION_REQUIRED,
    REPEATED_SESSION_PREPROCESSING_KEYS,
    confirm_removed_electrode_detection_choice,
    new_project_preprocessing_settings,
    normalize_preprocessing_settings,
    removed_electrode_detection_choice_was_saved,
)
from Main_App.processing.pipeline_plan import normalize_pipeline_config
from .recordings import (
    normalize_project_recording_sources,
    normalize_project_recordings,
    normalize_project_sessions,
)

EXCEL_SUBFOLDER_NAME = "1 - Excel Data Files"
SNR_SUBFOLDER_NAME = "2 - SNR Plots"
STATS_SUBFOLDER_NAME = "3 - Statistical Analysis Results"
PROJECT_SCHEMA_VERSION = "2.1.0"
REPEATED_SESSION_PROJECT_SCHEMA_VERSION = "2.2.0"
_LEGACY_BANDPASS_WARNED: set[Path] = set()
logger = logging.getLogger(__name__)

_COMPATIBILITY_MANIFEST_KEY = "compatibility"
_PROCESSING_FINGERPRINT_V9_KEY = "processing_fingerprint_v9"
_PROCESSING_FINGERPRINT_V9_DEFAULTS = {
    "epoch_start_s": -1.0,
    "epoch_end_s": 125.0,
}

# Stable defaults used by GUI/processing
DEFAULTS: Dict[str, Any] = {
    "input_folder": "Input",
    "results_folder": ".",
    "options": {
        "mode": "batch",
    },
    # Friendly label; UI falls back to folder name if None/missing
    "name": None,
    # Event map expected by loadProject()
    "event_map": {},
    # Optional experimental groups + metadata
    "groups": {},
    # Placeholder for future participant → group mapping
    "participants": {},
    # Result subfolders relative to results_folder
    "subfolders": {
        "excel": EXCEL_SUBFOLDER_NAME,
        "snr": SNR_SUBFOLDER_NAME,
        "stats": STATS_SUBFOLDER_NAME,
    },
    # Preprocessing parameters expected by GUI (dict)
    "preprocessing": {},
}


def _preprocessing_manifest_payload(
    normalized: Mapping[str, Any],
    *,
    repeated_session: bool,
    include_removed_electrode_choice: bool = True,
) -> dict[str, Any]:
    """Persist legacy keys exactly and recording-scoped QC only for v2.2."""

    payload = {
        key: normalized[key] for key in PREPROCESSING_CANONICAL_KEYS
    }
    payload.update({key: normalized[key] for key in HARDWARE_SETTINGS_KEYS if key in normalized})
    payload.update({key: deepcopy(normalized[key]) for key in OPTIONAL_PREPROCESSING_KEYS if key in normalized})
    if not include_removed_electrode_choice:
        for key in REMOVED_ELECTRODE_DETECTION_CHOICE_CANONICAL_KEYS:
            payload.pop(key, None)
    if not repeated_session:
        return payload
    for key in REPEATED_SESSION_PREPROCESSING_KEYS:
        value = normalized.get(key)
        if value in (None, "", [], {}):
            continue
        payload[key] = value
    return payload


def _resolve_subpath(project_root: Path, value: str) -> Path:
    """Manifest -> absolute path. Relative values resolve against project_root."""
    p = Path(value)
    return p if p.is_absolute() else (project_root / p).resolve()


def _relativize(project_root: Path, p: Path) -> str:
    """
    Absolute runtime path -> manifest-safe string.
    If inside project_root, store as relative. Else keep absolute.
    """
    try:
        pr = project_root.resolve()
        pp = Path(p).resolve()
        if pr == pp or pr in pp.parents:
            return os.fspath(pp.relative_to(pr))
    except Exception:
        pass
    return os.fspath(p)


def _group_lock_fingerprint(groups: Mapping[str, Mapping[str, Any]]) -> str:
    """Return a stable fingerprint for the complete locked group definition."""

    payload = [
        {
            "group_id": group_id,
            "label": str(info.get("label") or ""),
            "folder_name": str(info.get("folder_name") or ""),
            "raw_input_folder": os.path.normcase(
                os.fspath(Path(info["raw_input_folder"]).resolve(strict=False))
            ),
            "description": str(info.get("description") or ""),
        }
        for group_id, info in sorted(groups.items())
    ]
    encoded = json.dumps(
        payload,
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _recordings_lock_fingerprint(
    sessions: Mapping[str, Mapping[str, Any]],
    sources: Mapping[str, Mapping[str, Any]],
    recordings: Mapping[str, Mapping[str, Any]],
) -> str:
    """Return a stable fingerprint for locked repeated-session assignments."""

    payload = {
        "sessions": [
            {
                "session_id": session_id,
                "label": str(info.get("label") or ""),
                "visit_index": int(info["visit_index"]),
            }
            for session_id, info in sorted(sessions.items())
        ],
        "recording_sources": [
            {
                **({"reviewed_files_only": True} if info.get("reviewed_files_only") else {}),
                "source_id": source_id,
                "group_id": str(info["group_id"]),
                "session_id": str(info["session_id"]),
                "raw_input_folder": os.path.normcase(
                    os.fspath(
                        Path(info["raw_input_folder"]).resolve(strict=False)
                    )
                ),
            }
            for source_id, info in sorted(sources.items())
        ],
        "recordings": [
            {
                "recording_id": recording_id,
                "participant_id": str(info["participant_id"]),
                "session_id": str(info["session_id"]),
                "source_id": str(info["source_id"]),
                "raw_file": os.path.normcase(
                    os.fspath(Path(info["raw_file"]).resolve(strict=False))
                ),
                "visit_index": int(info["visit_index"]),
                "days_from_baseline": (
                    float(info["days_from_baseline"])
                    if info.get("days_from_baseline") is not None
                    else None
                ),
            }
            for recording_id, info in sorted(recordings.items())
        ],
    }
    encoded = json.dumps(
        payload,
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _write_manifest_if_changed(manifest_path: Path, data: Dict[str, Any]) -> bool:
    with project_manifest_transaction(manifest_path) as transaction:
        return transaction.write(data)


def _replace_reviewed_manifest(
    manifest_path: Path,
    data: Dict[str, Any],
    expected_manifest_sha256: str,
) -> None:
    """Atomically replace the reviewed manifest, rejecting a changed disk copy."""

    with project_manifest_transaction(manifest_path):
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=manifest_path.parent,
                prefix=f".{manifest_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary_path = Path(stream.name)
                json.dump(data, stream, indent=2, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            if hashlib.sha256(manifest_path.read_bytes()).hexdigest() != expected_manifest_sha256:
                raise ValueError("Project metadata changed after registration review. Review the new inputs again.")
            temporary_path.replace(manifest_path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)


def _preserve_disk_tools_metadata(
    current: Mapping[str, Any] | None,
    data: Dict[str, Any],
    *,
    updated_tool_namespaces: Collection[str] = (),
) -> Dict[str, Any]:
    if not isinstance(current, Mapping):
        return data
    current_tools = current.get("tools")
    if not isinstance(current_tools, Mapping):
        return data
    merged_tools = dict(current_tools)
    in_memory_tools = data.get("tools")
    for tool_name in sorted({str(name) for name in updated_tool_namespaces if name}):
        if isinstance(in_memory_tools, Mapping) and tool_name in in_memory_tools:
            merged_tools[tool_name] = in_memory_tools[tool_name]
        else:
            merged_tools.pop(tool_name, None)
    data["tools"] = merged_tools
    return data


def _raw_registration_fingerprint(manifest: Mapping[str, Any] | None) -> str | None:
    """Read the durable append revision without importing processing code."""

    value: Any = manifest
    for key in ("tools", "processing", "pending_raw_registration", "registration_fingerprint"):
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return str(value).strip() if value else None


def _electrode_geometry_settings(preprocessing: Mapping[str, Any]) -> dict[str, Any]:
    # Compare semantic values even before a legacy manifest has been rewritten:
    # reference aliases and string channel limits must match the loaded policy.
    # Keep unrelated fields out of this normalizer so historical load fallback
    # for malformed filter/QC settings does not become a geometry-save failure.
    reference_and_limit_keys = {
        "max_chan_idx_keep", "max_idx_keep", "max_chan_idx",
        "ref_chan1", "ref_chan2", "ref_channel1", "ref_channel2",
    }
    keys = {*HARDWARE_SETTINGS_KEYS, *reference_and_limit_keys, "electrode_montage", "electrode_mapping_profile"}
    source = {key: value for key, value in preprocessing.items() if key in keys}
    try:
        normalized = normalize_preprocessing_settings(source)
    except ValueError:
        if "hardware_platform" in preprocessing:
            raise
        # Old projects already fall back to the default preprocessing policy
        # when these fields are malformed. Preserve that round-trip behavior;
        # invalid geometry still fails when the remaining subset is normalized.
        normalized = normalize_preprocessing_settings({
            key: value for key, value in source.items() if key not in reference_and_limit_keys
        })
    return {
        **{key: normalized[key] for key in (
            "electrode_montage", "electrode_mapping_profile", "max_chan_idx_keep", "ref_chan1", "ref_chan2",
        )},
        **normalize_hardware_settings(normalized),
    }


def _pipeline_settings(preprocessing: Mapping[str, Any]) -> dict[str, Any]:
    """Preserve absence for legacy manifests and validate explicit selections."""
    if "processing_pipeline" not in preprocessing:
        return {}
    return {"processing_pipeline": normalize_pipeline_config(preprocessing["processing_pipeline"])}


def _processing_fingerprint_v9_compatibility(
    manifest: Mapping[str, Any],
) -> dict[str, float]:
    """Extract retired epoch values solely for exact v9 fingerprint replay."""

    preprocessing = manifest.get("preprocessing")
    preprocessing_source = (
        preprocessing if isinstance(preprocessing, Mapping) else {}
    )
    compatibility = manifest.get(_COMPATIBILITY_MANIFEST_KEY)
    compatibility_source = (
        compatibility if isinstance(compatibility, Mapping) else {}
    )
    fingerprint_v9 = compatibility_source.get(_PROCESSING_FINGERPRINT_V9_KEY)
    fingerprint_source = (
        fingerprint_v9 if isinstance(fingerprint_v9, Mapping) else {}
    )

    values: dict[str, float] = {}
    for canonical_key, runtime_alias in (
        ("epoch_start_s", "epoch_start"),
        ("epoch_end_s", "epoch_end"),
    ):
        default = _PROCESSING_FINGERPRINT_V9_DEFAULTS[canonical_key]
        raw_value = fingerprint_source.get(canonical_key)
        if raw_value in (None, ""):
            raw_value = preprocessing_source.get(canonical_key)
        if raw_value in (None, ""):
            raw_value = preprocessing_source.get(runtime_alias)
        try:
            values[canonical_key] = float(raw_value)
        except (TypeError, ValueError):
            values[canonical_key] = float(default)
    return values


def _store_processing_fingerprint_v9_compatibility(
    manifest: Dict[str, Any],
    values: Mapping[str, Any],
) -> None:
    """Persist non-default v9 replay values outside active preprocessing."""

    normalized = {
        key: float(values.get(key, default))
        for key, default in _PROCESSING_FINGERPRINT_V9_DEFAULTS.items()
    }
    compatibility = manifest.get(_COMPATIBILITY_MANIFEST_KEY)
    compatibility_out = (
        dict(compatibility) if isinstance(compatibility, Mapping) else {}
    )
    if normalized != _PROCESSING_FINGERPRINT_V9_DEFAULTS:
        compatibility_out[_PROCESSING_FINGERPRINT_V9_KEY] = normalized
    else:
        compatibility_out.pop(_PROCESSING_FINGERPRINT_V9_KEY, None)

    if compatibility_out:
        manifest[_COMPATIBILITY_MANIFEST_KEY] = compatibility_out
    else:
        manifest.pop(_COMPATIBILITY_MANIFEST_KEY, None)


class Project:
    """
    Project model for PySide6 GUI.

    Public attributes:
      - project_root: Path
      - name: str
      - input_folder: Path | None (absolute for single-group projects; None when
        groups provide the canonical raw-data roots)
      - results_folder: Path (absolute)
      - subfolders: Dict[str, Path] (absolute paths under results_folder)
      - options: Dict[str, Any]
      - preprocessing: Dict[str, Any]
      - experimental_qc_settings: ExperimentalQcSettings
      - frequency_protocol: FrequencyProtocol
      - event_map: Dict[str, Any]
      - groups: Dict[str, Dict[str, Any]]
      - participants: Dict[str, Dict[str, Any]]
      - sessions: Dict[str, Dict[str, Any]]
      - recording_sources: Dict[str, Dict[str, Any]]
      - recordings: Dict[str, Dict[str, Any]]
      - processing_fingerprint_v9_compatibility: Dict[str, float]
      - manifest: Dict[str, Any]  (raw, for persistence)
    """

    def __init__(
        self,
        project_root: Path,
        manifest: Dict[str, Any],
        *,
        manifest_path: Path | None = None,
    ) -> None:
        self.project_root = project_root.resolve()
        self.manifest_path = (
            manifest_file_path(manifest_path if manifest_path is not None else self.project_root / "project.json")
        )
        self.manifest = manifest
        # Tool-only refreshes may replace manifest["tools"] without refreshing
        # registry attributes. Keep the loaded registration revision separate.
        self._raw_registration_baseline = _raw_registration_fingerprint(manifest)

        self.experimental_qc_settings = normalize_project_experimental_qc_settings(manifest)
        if (not hardware_supports_calibrated_qc(manifest.get("preprocessing", {}))
                and "experimental_qc" not in manifest):
            self.experimental_qc_settings = brain_products_qc_defaults(self.experimental_qc_settings)

        self._frequency_protocol_was_persisted = "frequency_protocol" in manifest
        raw_frequency_protocol = manifest.get("frequency_protocol")
        self._trigger_configuration_baseline = deepcopy({
            "frequency_protocol": raw_frequency_protocol,
            "event_map": manifest.get("event_map", {}),
        })
        self.frequency_protocol = (
            normalize_frequency_protocol(raw_frequency_protocol)
            if self._frequency_protocol_was_persisted
            else FrequencyProtocol.confirmation_required()
        )

        # Friendly name
        raw_name = manifest.get("name")
        self.name: str = str(raw_name) if raw_name else self.project_root.name

        # Resolve folders to absolute at runtime
        self.input_folder = _resolve_subpath(
            self.project_root, manifest.get("input_folder", DEFAULTS["input_folder"])
        )
        self.results_folder = _resolve_subpath(
            self.project_root, manifest.get("results_folder", DEFAULTS["results_folder"])
        )

        # Options with default keys ensured
        opts = manifest.get("options", {})
        if not isinstance(opts, dict):
            opts = {}
        merged_opts = DEFAULTS["options"].copy()
        merged_opts.update(opts)
        mode = str(merged_opts.get("mode", "batch")).strip().lower()
        if mode not in {"single", "batch"}:
            raise ValueError(
                "Project options.mode must be either 'single' or 'batch'."
            )
        merged_opts["mode"] = mode
        self.options = merged_opts

        # Preserve retired epoch values only for exact replay of existing v9
        # processing fingerprints. They are not active preprocessing settings.
        self.processing_fingerprint_v9_compatibility = (
            _processing_fingerprint_v9_compatibility(manifest)
        )

        # Preprocessing dict
        pp = manifest.get("preprocessing", {})
        raw_pp = pp if isinstance(pp, Mapping) else {}
        self._removed_electrode_detection_choice_was_persisted = (
            removed_electrode_detection_choice_was_saved(raw_pp)
        )
        legacy_inversion: dict[str, float] = {}
        try:
            self.preprocessing: Dict[str, Any] = normalize_preprocessing_settings(
                pp if isinstance(pp, Mapping) else {},
                allow_legacy_inversion=True,
                on_legacy_inversion=lambda original_high, original_low: legacy_inversion.update(
                    {"original_high": float(original_high), "original_low": float(original_low)}
                ),
            )
        except ValueError as exc:
            if "hardware_platform" in raw_pp or "processing_pipeline" in raw_pp:
                raise ValueError(f"Invalid project hardware or preprocessing settings: {exc}") from exc
            logger.warning(
                "Invalid preprocessing settings in manifest; using defaults: %s",
                exc,
                extra={"project_root": str(self.project_root), "manifest_path": str(self.manifest_path)},
            )
            self.preprocessing = normalize_preprocessing_settings({})
        else:
            if legacy_inversion and self.project_root not in _LEGACY_BANDPASS_WARNED:
                corrected_low = float(self.preprocessing.get("low_pass", 0))
                corrected_high = float(self.preprocessing.get("high_pass", 0))
                message = (
                    "Legacy preprocessing bandpass inverted in "
                    f"{self.manifest_path}: raw low_pass={legacy_inversion['original_low']} Hz, "
                    f"high_pass={legacy_inversion['original_high']} Hz -> corrected "
                    f"low_pass={corrected_low} Hz, high_pass={corrected_high} Hz."
                )
                logger.warning(
                    "legacy_preprocessing_bandpass_inverted",
                    extra={
                        "project_root": str(self.project_root),
                        "manifest_path": str(self.manifest_path),
                        "detail": message,
                    },
                )
                _LEGACY_BANDPASS_WARNED.add(self.project_root)
        self._legacy_inversion = legacy_inversion if legacy_inversion else None
        self._electrode_geometry_baseline = _electrode_geometry_settings(
            self.preprocessing
        )
        self._processing_pipeline_baseline = _pipeline_settings(self.preprocessing)
        manifest["preprocessing"] = _preprocessing_manifest_payload(
            self.preprocessing,
            repeated_session=bool(
                manifest.get("sessions")
                or manifest.get("recording_sources")
                or manifest.get("recordings")
            ),
            include_removed_electrode_choice=(
                self._removed_electrode_detection_choice_was_persisted
            ),
        )
        _store_processing_fingerprint_v9_compatibility(
            manifest,
            self.processing_fingerprint_v9_compatibility,
        )

        # Event map dict
        ev = manifest.get("event_map", {})
        self.event_map: Dict[str, Any] = ev if isinstance(ev, dict) else {}
        self.groups_locked = bool(manifest.get("groups_locked", False))
        locked_at = manifest.get("groups_locked_at")
        self.groups_locked_at = str(locked_at).strip() if locked_at else None

        # Canonical group/participant metadata. This pure normalizer is also the
        # read-only source consumed by project-aware downstream tools.
        self.groups, group_aliases = normalize_project_groups(
            self.project_root,
            manifest.get("groups", {}),
        )
        self.participants = normalize_project_participants(
            self.project_root,
            manifest.get("participants", {}),
            self.groups,
            group_aliases,
        )
        self.source_studies = normalize_source_studies(manifest.get("source_studies"))
        validate_source_participants(self.participants, self.source_studies)
        self.sessions = normalize_project_sessions(manifest.get("sessions", {}))
        self.recording_sources = normalize_project_recording_sources(
            self.project_root,
            manifest.get("recording_sources", {}),
            self.groups,
            self.sessions,
        )
        self.recordings = normalize_project_recordings(
            self.project_root,
            manifest.get("recordings", {}),
            self.groups,
            self.participants,
            self.sessions,
            self.recording_sources,
        )
        validate_project_trigger_maps(self)
        if self.groups:
            # Grouped projects have no project-level raw-data folder. Keeping a
            # synthesized ``<project>/Input`` path here would recreate the old
            # ambiguous fallback as runtime state even though it is omitted
            # from project.json.
            self.input_folder = None
        current_group_fingerprint = _group_lock_fingerprint(self.groups)
        stored_group_fingerprint = str(
            manifest.get("groups_lock_fingerprint") or ""
        ).strip()
        if (
            self.groups_locked
            and stored_group_fingerprint
            and stored_group_fingerprint != current_group_fingerprint
        ):
            raise ValueError(
                "Locked project group definitions do not match their stored "
                "fingerprint. Restore the original group IDs, labels, raw folders, "
                "and output folder names, or create a new project."
            )
        self._groups_lock_fingerprint = (
            current_group_fingerprint if self.groups_locked else None
        )
        has_recording_metadata = bool(
            self.sessions or self.recording_sources or self.recordings
        )
        current_recordings_fingerprint = _recordings_lock_fingerprint(
            self.sessions,
            self.recording_sources,
            self.recordings,
        )
        stored_recordings_fingerprint = str(
            manifest.get("recordings_lock_fingerprint") or ""
        ).strip()
        if (
            self.groups_locked
            and has_recording_metadata
            and stored_recordings_fingerprint
            and stored_recordings_fingerprint != current_recordings_fingerprint
        ):
            raise ValueError(
                "Locked project session, recording-source, or recording definitions "
                "do not match their stored fingerprint. Restore the registered "
                "repeated-session layout or create a new project."
            )
        self._recordings_lock_fingerprint = (
            current_recordings_fingerprint
            if self.groups_locked and has_recording_metadata
            else None
        )

        # Results subfolders (absolute paths under results_folder)
        sub = manifest.get("subfolders", {})
        if not isinstance(sub, dict):
            sub = {}
        merged_sub = DEFAULTS["subfolders"].copy()
        merged_sub.update(sub)
        self.subfolders: Dict[str, Path] = {}
        for key, rel_name in merged_sub.items():
            base = Path(rel_name)
            abs_path = base if base.is_absolute() else (self.results_folder / base)
            abs_path.mkdir(parents=True, exist_ok=True)
            self.subfolders[key] = abs_path

    @staticmethod
    def load(
        path: Path,
        *,
        manifest: Dict[str, Any] | None = None,
        manifest_path: Path | None = None,
        require_existing: bool = False,
    ) -> "Project":
        """
        Load a project from folder. Accepts absolute or relative manifest paths.
        Ensures Input/Results and subfolders exist.
        """
        project_root = Path(path).resolve()
        resolved_manifest_path = manifest_file_path(
            manifest_path if manifest_path is not None else project_root / "project.json",
            require_existing=require_existing,
        )
        manifest_exists = require_existing or resolved_manifest_path.exists()
        if os.path.lexists(project_root / ".openfpvs-dataset.json"):
            from .experiment_library import checked_library_project_manifest

            manifest = checked_library_project_manifest(project_root, resolved_manifest_path, manifest)

        data: Dict[str, Any] = {}
        if manifest is None:
            if manifest_exists:
                try:
                    data = json.loads(resolved_manifest_path.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, UnicodeError) as exc:
                    raise ValueError(
                        f"Project manifest contains invalid JSON: {resolved_manifest_path}"
                    ) from exc
                if not isinstance(data, dict):
                    raise ValueError(
                        f"Project manifest must contain a JSON object: {resolved_manifest_path}"
                    )
        else:
            if not isinstance(manifest, Mapping):
                raise ValueError(
                    f"Project manifest must contain a JSON object: {resolved_manifest_path}"
                )
            data = dict(manifest)
        raw_manifest: Dict[str, Any] = dict(data)

        from .condition_trigger_maps import loaded_event_map
        ev_map = loaded_event_map(data.get("event_map", {}))
        data["event_map"] = ev_map

        # A directory with no manifest is a new project. Seed canonical rates,
        # but leave the required analyzed-cycle count explicitly incomplete.
        # Existing manifests remain unconfirmed when the record is absent.
        if "frequency_protocol" not in data and not manifest_exists:
            data["frequency_protocol"] = new_manual_frequency_protocol().to_manifest()
        if "preprocessing" not in data and not manifest_exists:
            data["preprocessing"] = new_project_preprocessing_settings()
        if "experimental_qc" not in data and not manifest_exists:
            data["experimental_qc"] = ExperimentalQcSettings.for_new_project().to_manifest()

        # Shallow-merge defaults with existing data
        merged: Dict[str, Any] = dict(DEFAULTS)
        merged.update(data)

        # Ensure project-managed directories exist. Multi-group raw folders can
        # live outside the project and must not be silently recreated if moved.
        input_dir = _resolve_subpath(project_root, merged.get("input_folder", DEFAULTS["input_folder"]))
        results_dir = _resolve_subpath(project_root, merged.get("results_folder", DEFAULTS["results_folder"]))
        groups_raw = merged.get("groups", {})
        if not isinstance(groups_raw, Mapping) or not groups_raw:
            input_dir.mkdir(parents=True, exist_ok=True)
        results_dir.mkdir(parents=True, exist_ok=True)

        proj = Project(project_root, merged, manifest_path=resolved_manifest_path)
        proj._manifest_was_persisted = manifest_exists
        proj._trigger_configuration_baseline["event_map"] = deepcopy(raw_manifest.get("event_map", {}))
        proj.event_map = ev_map
        # Keep the merged view as the in-memory manifest so subsequent saves retain defaults
        proj.manifest = merged
        if proj._legacy_inversion is not None:
            with project_manifest_transaction(resolved_manifest_path):
                # Migration patches the latest manifest, including metadata
                # published after the original load snapshot was captured.
                if resolved_manifest_path.exists():
                    raw_manifest = json.loads(resolved_manifest_path.read_text(encoding="utf-8"))
                    if not isinstance(raw_manifest, dict):
                        raise ValueError("Project manifest must contain a JSON object.")
                compatibility = _processing_fingerprint_v9_compatibility(raw_manifest)
                current_preprocessing = normalize_preprocessing_settings(
                    raw_manifest.get("preprocessing", {}), allow_legacy_inversion=True,
                )
                raw_manifest["preprocessing"] = _preprocessing_manifest_payload(
                    current_preprocessing,
                    repeated_session=bool(
                        raw_manifest.get("sessions")
                        or raw_manifest.get("recording_sources")
                        or raw_manifest.get("recordings")
                    ),
                    include_removed_electrode_choice=removed_electrode_detection_choice_was_saved(
                        raw_manifest.get("preprocessing", {})
                    ),
                )
                _store_processing_fingerprint_v9_compatibility(
                    raw_manifest,
                    compatibility,
                )
                _write_manifest_if_changed(resolved_manifest_path, raw_manifest)
                proj._manifest_was_persisted = True
        return proj

    def _reconciled_electrode_geometry_settings(
        self, preprocessing: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], Mapping[str, Any] | None]:
        """Compare local geometry with the last observed and current disk values."""

        local = _electrode_geometry_settings(preprocessing)
        manifest_path = self.project_root / "project.json"
        try:
            current = json.loads(manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return local, dict(self._electrode_geometry_baseline), None
        if not isinstance(current, Mapping):
            raise ValueError(f"Project manifest must contain an object: {manifest_path}")
        disk_preprocessing = current.get("preprocessing", {})
        if not isinstance(disk_preprocessing, Mapping):
            raise ValueError(
                f"Project preprocessing settings must contain an object: {manifest_path}"
            )
        disk = _electrode_geometry_settings(disk_preprocessing)
        # Treat the hardware policy and montage as one unit: mixing newer disk
        # hardware with a stale editor's geometry could dispatch the wrong reader.
        if local == self._electrode_geometry_baseline:
            merged = disk
        elif disk != self._electrode_geometry_baseline and disk != local:
            raise ValueError("Project EEG hardware or montage changed in another window. Reload the project before saving.")
        else:
            merged = local
        return merged, disk, current

    def refresh_electrode_geometry_settings(self) -> None:
        """Read newer saved geometry without discarding explicit local edits.

        Only montage and label mapping are refreshed. Successful reads advance
        the observed disk baseline; this method does not save the project.
        """

        preprocessing = dict(self.preprocessing)
        merged, disk, current = self._reconciled_electrode_geometry_settings(
            preprocessing
        )
        if (current is not None and merged == disk and resolve_hardware(preprocessing).platform
                != resolve_hardware(merged).platform):
            self.experimental_qc_settings = normalize_project_experimental_qc_settings(current)
        for key in HARDWARE_SETTINGS_KEYS:
            preprocessing.pop(key, None)
        preprocessing.update(merged)
        preprocessing["max_idx_keep"] = preprocessing["max_chan_idx_keep"]
        self.preprocessing = preprocessing
        self._electrode_geometry_baseline = disk

    def _reconciled_pipeline_settings(
        self, preprocessing: Mapping[str, Any], current: Mapping[str, Any] | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Keep an unrelated stale save from overwriting a newer method choice."""
        local = _pipeline_settings(preprocessing)
        baseline = self._processing_pipeline_baseline
        if current is None:
            return local, baseline
        disk_preprocessing = current.get("preprocessing", {})
        if not isinstance(disk_preprocessing, Mapping):
            raise ValueError("Project preprocessing settings must contain an object.")
        disk = _pipeline_settings(disk_preprocessing)
        if local == baseline:
            return disk, disk
        if disk != baseline and disk != local:
            raise ValueError("Project processing pipeline changed in another window. Reload the project before saving.")
        return local, disk

    def refresh_processing_pipeline_settings(self) -> None:
        """Refresh untouched method selections without saving or discarding edits."""
        try:
            current = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        if not isinstance(current, Mapping):
            raise ValueError("Project manifest must contain an object.")
        merged, disk = self._reconciled_pipeline_settings(self.preprocessing, current)
        self.preprocessing.pop("processing_pipeline", None)
        self.preprocessing.update(merged)
        self._processing_pipeline_baseline = disk

    def append_registered_inputs(
        self,
        *,
        participants: Mapping[str, Mapping[str, Any]],
        recordings: Mapping[str, Mapping[str, Any]],
        expected_manifest_sha256: str,
        tool_namespace_updates: Mapping[str, Mapping[str, Any]],
        source_studies: Mapping[str, Mapping[str, Any]] | None = None,
        trigger_map_assignments: Mapping[str, str] | None = None,
    ) -> None:
        """Persist explicitly reviewed additions without changing existing ownership.

        The processing controller supplies additions only, the digest of the
        manifest used for review, and its downstream freshness invalidations.
        This is the sole append exception to a locked recording fingerprint;
        ordinary saves continue to reject changed locked assignments. Existing
        manifest entries are retained verbatim. No in-memory state is changed
        until the validated candidate has been atomically saved.
        """

        manifest_path = self.project_root / "project.json"
        reviewed_bytes = manifest_path.read_bytes()
        if hashlib.sha256(reviewed_bytes).hexdigest() != expected_manifest_sha256:
            raise ValueError("Project metadata changed after registration review. Review the new inputs again.")
        disk_manifest = json.loads(reviewed_bytes)
        if not isinstance(disk_manifest, dict):
            raise ValueError("Project manifest must contain a JSON object.")
        disk_project = Project(self.project_root, deepcopy(disk_manifest))
        for name in (
            "groups", "participants", "sessions", "recording_sources", "recordings",
            "groups_locked", "groups_locked_at", "source_studies", "frequency_protocol",
        ):
            if getattr(self, name) != getattr(disk_project, name):
                raise ValueError(
                    f"Project {name} changed before registration. Reload the project and review the new inputs again."
                )
        if (
            not disk_project.groups
            and not disk_project.recording_sources
            and self.input_folder != disk_project.input_folder
        ):
            raise ValueError(
                "Project input_folder changed before registration. Reload the project and review the new inputs again."
            )
        if not participants and not recordings:
            if source_studies or trigger_map_assignments:
                raise ValueError("Source identities and trigger assignments require reviewed new inputs.")
            return

        candidate = deepcopy(disk_manifest)
        normalized_sources = dict(disk_project.source_studies)
        new_sources = normalize_source_studies(source_studies)
        existing_sources = {key.casefold() for key in normalized_sources}
        if any(key.casefold() in existing_sources for key in new_sources):
            raise ValueError("Registration cannot replace an existing source study.")
        normalized_sources.update(new_sources)
        if normalized_sources:
            candidate["source_studies"] = normalized_sources
        additions = {"participants": participants, "recordings": recordings}
        for name, entries in additions.items():
            if not isinstance(entries, Mapping):
                raise ValueError(f"New {name} must be a mapping.")
            existing_ids = {key.casefold() for key in getattr(disk_project, name)}
            for identifier in entries:
                if not isinstance(identifier, str) or identifier != identifier.strip():
                    raise ValueError(f"New {name} require exact stable IDs.")
                if identifier.casefold() in existing_ids:
                    raise ValueError(f"Registration cannot replace existing {name} ID '{identifier}'.")
            if entries:
                candidate.setdefault(name, {}).update(deepcopy(entries))

        groups, aliases = normalize_project_groups(self.project_root, candidate.get("groups", {}))
        normalized_participants = normalize_project_participants(
            self.project_root, candidate.get("participants", {}), groups, aliases,
        )
        validate_source_participants(normalized_participants, normalized_sources)
        normalized_recordings = normalize_project_recordings(
            self.project_root, candidate.get("recordings", {}), groups,
            normalized_participants, disk_project.sessions, disk_project.recording_sources,
        )
        repeated_session = bool(disk_project.sessions or disk_project.recording_sources)
        candidate_protocol = disk_project.frequency_protocol
        assignments = trigger_map_assignments if trigger_map_assignments is not None else {}
        if not isinstance(assignments, Mapping):
            raise ValueError("New trigger assignments must map canonical processing IDs to saved source profiles.")
        if candidate_protocol.condition_trigger_maps is not None:
            new_processing_ids = set(recordings if repeated_session else participants)
            if set(assignments) != new_processing_ids:
                raise ValueError("Assign a saved source trigger profile explicitly to every new recording before registration.")
            mapping_payload = candidate_protocol.condition_trigger_maps.to_manifest()
            mapping_payload["recording_assignments"].update(assignments)
            candidate_protocol = candidate_protocol.with_condition_trigger_maps(mapping_payload)
            candidate["frequency_protocol"] = candidate_protocol.to_manifest()
        elif assignments:
            raise ValueError("Source trigger assignments require a source-mapped project.")
        new_recording_participants = {
            normalized_recordings[key]["participant_id"] for key in recordings
        }
        for participant_id in participants:
            entry = dict(normalized_participants[participant_id])
            if repeated_session:
                if participant_id not in new_recording_participants:
                    raise ValueError(f"New participant '{participant_id}' requires a new recording.")
            else:
                raw_file = entry.get("raw_file")
                if raw_file is None:
                    raise ValueError(f"New participant '{participant_id}' requires a raw_file.")
                if not groups and raw_file.parent != disk_project.input_folder:
                    raise ValueError(f"New raw file is outside the configured input folder: {raw_file}")
            if entry.get("raw_file") is not None:
                raw_file = Path(entry["raw_file"])
                if not raw_file.is_file():
                    raise ValueError(f"New raw file is unavailable: {raw_file}")
                entry["raw_file"] = _relativize(self.project_root, raw_file)
            candidate["participants"][participant_id] = entry
        for recording_id in recordings:
            entry = dict(normalized_recordings[recording_id])
            raw_file = Path(entry["raw_file"])
            if not raw_file.is_file():
                raise ValueError(f"New raw file is unavailable: {raw_file}")
            entry["raw_file"] = _relativize(self.project_root, raw_file)
            candidate["recordings"][recording_id] = entry

        fingerprint = disk_project._recordings_lock_fingerprint
        if repeated_session and disk_project.groups_locked:
            fingerprint = _recordings_lock_fingerprint(
                disk_project.sessions, disk_project.recording_sources, normalized_recordings,
            )
            candidate["recordings_lock_fingerprint"] = fingerprint
        if not isinstance(tool_namespace_updates, Mapping):
            raise ValueError("Registration freshness updates must be a mapping.")
        tools = candidate.setdefault("tools", {})
        if not isinstance(tools, dict):
            raise ValueError("Project tools metadata must be a mapping.")
        for name, namespace in tool_namespace_updates.items():
            if not isinstance(name, str) or not isinstance(namespace, Mapping):
                raise ValueError("Registration freshness updates require named mappings.")
            tools[name] = deepcopy(dict(namespace))
        validate_project_trigger_maps(candidate)
        if candidate_protocol.condition_trigger_maps is not None:
            from Main_App.processing.pipeline_settings_freshness import apply_pipeline_setup_freshness

            apply_pipeline_setup_freshness(candidate, disk_manifest)
        _replace_reviewed_manifest(manifest_path, candidate, expected_manifest_sha256)
        self.participants = normalized_participants
        self.recordings = normalized_recordings
        self.source_studies = normalized_sources
        self.frequency_protocol = candidate_protocol
        self._recordings_lock_fingerprint = fingerprint
        self.manifest = candidate
        self._raw_registration_baseline = _raw_registration_fingerprint(candidate)
        self._trigger_configuration_baseline = deepcopy({
            "frequency_protocol": candidate.get("frequency_protocol"),
            "event_map": candidate.get("event_map", {}),
        })

    def save(self, *, updated_tool_namespaces: Collection[str] = ()) -> None:
        """
        Persist manifest. Store relative paths when inside project_root.
        Keep absolute paths for out-of-project locations.

        Disk-authored tool namespaces remain authoritative unless their names
        are explicitly listed in ``updated_tool_namespaces``.
        Newer saved electrode geometry is retained when its local values have
        not changed since load, refresh, or the previous successful save.
        """
        manifest_path = self.project_root / "project.json"

        # Build from in-memory manifest once
        validate_project_trigger_maps(self)
        data: Dict[str, Any] = dict(self.manifest)
        data["schema_version"] = PROJECT_SCHEMA_VERSION

        # Friendly name handling
        folder_name = self.project_root.name
        name_value = getattr(self, "name", folder_name)
        if name_value and name_value != folder_name:
            data["name"] = name_value
        else:
            # Drop redundant name equal to folder to keep file clean
            try:
                if "name" in data and str(data["name"]) == folder_name:
                    data.pop("name", None)
            except Exception:
                pass

        # Normalize current runtime folders back into manifest form
        current_input = Path(self.input_folder) if hasattr(self, "input_folder") and self.input_folder else Path(
            data.get("input_folder", DEFAULTS["input_folder"])
        )
        current_results = Path(self.results_folder) if hasattr(self, "results_folder") and self.results_folder else Path(
            data.get("results_folder", DEFAULTS["results_folder"])
        )
        data["results_folder"] = _relativize(self.project_root, current_results)

        # Options: ensure default keys exist, keep user values
        opts = getattr(self, "options", data.get("options", {}))
        if not isinstance(opts, dict):
            opts = {}
        normalized_opts = DEFAULTS["options"].copy()
        normalized_opts.update(opts)
        mode = str(normalized_opts.get("mode", "batch")).strip().lower()
        if mode not in {"single", "batch"}:
            raise ValueError(
                "Project options.mode must be either 'single' or 'batch'."
            )
        normalized_opts["mode"] = mode
        self.options = normalized_opts
        data["options"] = normalized_opts

        # Preprocessing: ensure dict type
        normalized_pp = normalize_preprocessing_settings(
            self.preprocessing if isinstance(self.preprocessing, Mapping) else {}
        )
        detector_choice_unresolved = (
            normalized_pp["removed_electrode_detection_choice_status"]
            == REMOVED_ELECTRODE_DETECTION_CHOICE_STATUS_CONFIRMATION_REQUIRED
        )
        data["preprocessing"] = _preprocessing_manifest_payload(
            normalized_pp,
            repeated_session=bool(
                getattr(self, "sessions", {})
                or getattr(self, "recording_sources", {})
                or getattr(self, "recordings", {})
            ),
            include_removed_electrode_choice=(
                self._removed_electrode_detection_choice_was_persisted
                or not detector_choice_unresolved
            ),
        )
        _store_processing_fingerprint_v9_compatibility(
            data,
            self.processing_fingerprint_v9_compatibility,
        )

        live_frequency_protocol = getattr(
            self,
            "frequency_protocol",
            FrequencyProtocol.confirmation_required(),
        )
        normalized_frequency_protocol = normalize_frequency_protocol(
            live_frequency_protocol
        )
        self.frequency_protocol = normalized_frequency_protocol
        if (
            normalized_frequency_protocol.status
            == FREQUENCY_PROTOCOL_STATUS_CONFIRMATION_REQUIRED
            and not self._frequency_protocol_was_persisted
        ):
            # Do not silently label an older project's historical outputs with
            # guessed defaults merely because another setting was saved.
            data.pop("frequency_protocol", None)
        else:
            data["frequency_protocol"] = normalized_frequency_protocol.to_manifest()
            self._frequency_protocol_was_persisted = True

        normalized_experimental_qc = normalize_experimental_qc_settings(
            getattr(self, "experimental_qc_settings", None)
        )
        self.experimental_qc_settings = normalized_experimental_qc
        data["experimental_qc"] = normalized_experimental_qc.to_manifest()

        # Persist the live event map from runtime state, normalized to {str: int}
        live_map: Dict[str, Any] = getattr(self, "event_map", {}) or {}
        if not isinstance(live_map, dict):
            live_map = {}
        norm_map: Dict[str, int] = {}
        for k, v in live_map.items():
            try:
                norm_map[str(k)] = int(v)
            except Exception:
                # Skip malformed entries rather than crashing the save path.
                continue
        data["event_map"] = norm_map

        # Subfolders: persist relative names under results_folder when possible
        sub_out: Dict[str, str] = {}
        for key, abs_path in getattr(self, "subfolders", {}).items():
            try:
                rf = self.results_folder.resolve()
                sp = Path(abs_path).resolve()
                if rf == sp or rf in sp.parents:
                    rel = os.fspath(sp.relative_to(rf))
                    sub_out[key] = rel
                else:
                    sub_out[key] = os.fspath(sp)
            except Exception:
                sub_out[key] = os.fspath(abs_path)
        merged_sub = DEFAULTS["subfolders"].copy()
        merged_sub.update(sub_out)
        data["subfolders"] = merged_sub
        if getattr(self, "groups_locked", False):
            data["groups_locked"] = True
            if getattr(self, "groups_locked_at", None):
                data["groups_locked_at"] = str(self.groups_locked_at)
        else:
            data.pop("groups_locked", None)
            data.pop("groups_locked_at", None)
            data.pop("groups_lock_fingerprint", None)

        # Groups metadata persisted with stable relative paths when possible
        groups_out: Dict[str, Dict[str, Any]] = {}
        groups_live = getattr(self, "groups", {}) or {}
        normalized_groups, group_aliases = normalize_project_groups(
            self.project_root,
            groups_live,
        )
        current_group_fingerprint = _group_lock_fingerprint(normalized_groups)
        if getattr(self, "groups_locked", False):
            locked_fingerprint = getattr(
                self,
                "_groups_lock_fingerprint",
                None,
            )
            if (
                locked_fingerprint is not None
                and locked_fingerprint != current_group_fingerprint
            ):
                raise ValueError(
                    "Locked project group definitions cannot be changed. Restore "
                    "the registered group layout or create a new project."
                )
            self._groups_lock_fingerprint = current_group_fingerprint
            data["groups_lock_fingerprint"] = current_group_fingerprint
        self.groups = normalized_groups
        for group_id, info in normalized_groups.items():
            group_out: Dict[str, Any] = {
                "label": str(info["label"]),
                "folder_name": str(info["folder_name"]),
                "raw_input_folder": _relativize(
                    self.project_root,
                    Path(info["raw_input_folder"]),
                ),
            }
            if info.get("description"):
                group_out["description"] = str(info["description"])
            groups_out[group_id] = group_out
        if groups_out:
            data["groups"] = groups_out
            data.pop("input_folder", None)
        else:
            data.pop("groups", None)
            data["input_folder"] = _relativize(self.project_root, current_input)

        # Participants metadata
        participants_out: Dict[str, Dict[str, Any]] = {}
        participants_live = getattr(self, "participants", {}) or {}
        normalized_participants = normalize_project_participants(
            self.project_root,
            participants_live,
            normalized_groups,
            group_aliases,
        )
        self.participants = normalized_participants
        normalized_studies = normalize_source_studies(getattr(self, "source_studies", {}))
        validate_source_participants(normalized_participants, normalized_studies)
        if normalized_studies:
            data["source_studies"] = normalized_studies
        else:
            data.pop("source_studies", None)
        for participant_id, info in normalized_participants.items():
            participant_out: Dict[str, Any] = {}
            for key in ("source_study_id", "source_participant_id", "display_label"):
                if key in info:
                    participant_out[key] = info[key]
            if info.get("group_id"):
                participant_out["group_id"] = str(info["group_id"])
            if info.get("raw_file"):
                participant_out["raw_file"] = _relativize(
                    self.project_root,
                    Path(info["raw_file"]),
                )
            if participant_out:
                participants_out[participant_id] = participant_out
        if participants_out:
            data["participants"] = participants_out
        else:
            data.pop("participants", None)

        # Optional v2.2 repeated-session metadata. Legacy projects retain the
        # exact v2.1 persisted shape until at least one of these mappings is used.
        normalized_sessions = normalize_project_sessions(
            getattr(self, "sessions", {}) or {}
        )
        normalized_sources = normalize_project_recording_sources(
            self.project_root,
            getattr(self, "recording_sources", {}) or {},
            normalized_groups,
            normalized_sessions,
        )
        normalized_recordings = normalize_project_recordings(
            self.project_root,
            getattr(self, "recordings", {}) or {},
            normalized_groups,
            normalized_participants,
            normalized_sessions,
            normalized_sources,
        )
        self.sessions = normalized_sessions
        self.recording_sources = normalized_sources
        self.recordings = normalized_recordings
        has_recording_metadata = bool(
            normalized_sessions or normalized_sources or normalized_recordings
        )
        current_recordings_fingerprint = _recordings_lock_fingerprint(
            normalized_sessions,
            normalized_sources,
            normalized_recordings,
        )
        locked_recordings_fingerprint = getattr(
            self,
            "_recordings_lock_fingerprint",
            None,
        )
        if (
            getattr(self, "groups_locked", False)
            and locked_recordings_fingerprint is not None
            and locked_recordings_fingerprint != current_recordings_fingerprint
        ):
            raise ValueError(
                "Locked project session, recording-source, and recording assignments "
                "cannot be changed. Restore the registered repeated-session layout "
                "or create a new project."
            )
        if has_recording_metadata:
            data["schema_version"] = REPEATED_SESSION_PROJECT_SCHEMA_VERSION
            data["sessions"] = {
                session_id: {
                    "label": str(info["label"]),
                    "visit_index": int(info["visit_index"]),
                }
                for session_id, info in normalized_sessions.items()
            }
            data["recording_sources"] = {
                source_id: {
                    **({"reviewed_files_only": True} if info.get("reviewed_files_only") else {}),
                    "group_id": str(info["group_id"]),
                    "session_id": str(info["session_id"]),
                    "raw_input_folder": _relativize(
                        self.project_root,
                        Path(info["raw_input_folder"]),
                    ),
                }
                for source_id, info in normalized_sources.items()
            }
            recordings_out: Dict[str, Dict[str, Any]] = {}
            for recording_id, info in normalized_recordings.items():
                recording_out: Dict[str, Any] = {
                    "participant_id": str(info["participant_id"]),
                    "session_id": str(info["session_id"]),
                    "source_id": str(info["source_id"]),
                    "raw_file": _relativize(
                        self.project_root,
                        Path(info["raw_file"]),
                    ),
                    "visit_index": int(info["visit_index"]),
                }
                if info.get("days_from_baseline") is not None:
                    recording_out["days_from_baseline"] = float(
                        info["days_from_baseline"]
                    )
                recordings_out[recording_id] = recording_out
            data["recordings"] = recordings_out

            if getattr(self, "groups_locked", False):
                self._recordings_lock_fingerprint = current_recordings_fingerprint
                data["recordings_lock_fingerprint"] = (
                    current_recordings_fingerprint
                )
            else:
                self._recordings_lock_fingerprint = None
                data.pop("recordings_lock_fingerprint", None)
        else:
            data["schema_version"] = PROJECT_SCHEMA_VERSION
            data.pop("sessions", None)
            data.pop("recording_sources", None)
            data.pop("recordings", None)
            data.pop("recordings_lock_fingerprint", None)
            self._recordings_lock_fingerprint = None

        # Use one validated, late disk snapshot for geometry, worker metadata,
        # and change detection. Unreadable or invalid manifests must not be
        # overwritten using stale geometry or guessed defaults.
        with project_manifest_transaction(manifest_path):
            geometry, _disk_geometry, current = self._reconciled_electrode_geometry_settings(
                normalized_pp
            )
            pipeline, _disk_pipeline = self._reconciled_pipeline_settings(normalized_pp, current)
            disk_registration = _raw_registration_fingerprint(current)
            if disk_registration and disk_registration != self._raw_registration_baseline:
                raise ValueError(
                    "New raw inputs were registered after this project was loaded. "
                    "Reload the project before saving so its registered recordings are preserved."
                )
            for key in HARDWARE_SETTINGS_KEYS:
                normalized_pp.pop(key, None)
                data["preprocessing"].pop(key, None)
            normalized_pp.update(geometry)
            normalized_pp["max_idx_keep"] = normalized_pp["max_chan_idx_keep"]
            data["preprocessing"].update(geometry)
            normalized_pp.pop("processing_pipeline", None)
            data["preprocessing"].pop("processing_pipeline", None)
            normalized_pp.update(pipeline)
            data["preprocessing"].update(deepcopy(pipeline))
            if (current is not None and resolve_hardware(self._electrode_geometry_baseline).platform
                    != resolve_hardware(geometry).platform
                    and geometry == _disk_geometry):
                # A stale, unrelated save must also retain the new hardware's
                # reviewed QC settings, rather than resurrect BioSemi defaults.
                normalized_experimental_qc = normalize_project_experimental_qc_settings(current)
                data["experimental_qc"] = normalized_experimental_qc.to_manifest()
            data = _preserve_disk_tools_metadata(
                current,
                data,
                updated_tool_namespaces=updated_tool_namespaces,
            )

            if current is not None:
                old_protocol = (normalize_frequency_protocol(current["frequency_protocol"])
                                if "frequency_protocol" in current else FrequencyProtocol.confirmation_required())
                if old_protocol.condition_trigger_maps is not None and normalized_frequency_protocol.condition_trigger_maps is None:
                    raise ValueError("Source trigger maps cannot be removed by an ordinary project save.")
                if (old_protocol.condition_trigger_maps is not None
                        or normalized_frequency_protocol.condition_trigger_maps is not None):
                    current_triggers = {
                        "frequency_protocol": current.get("frequency_protocol"),
                        "event_map": current.get("event_map", {}),
                    }
                    if current_triggers != self._trigger_configuration_baseline:
                        raise ValueError("Trigger maps or protocol changed after this project was loaded. Reload before saving.")
                    if old_protocol.fingerprint != normalized_frequency_protocol.fingerprint:
                        from .condition_trigger_maps import apply_condition_catalog_transition
                        from Main_App.processing.pipeline_settings_freshness import apply_pipeline_setup_freshness
                        if apply_condition_catalog_transition(data, current):
                            normalized_pp = normalize_preprocessing_settings(data["preprocessing"])
                        apply_pipeline_setup_freshness(data, current)

            _write_manifest_if_changed(manifest_path, data)
            self._manifest_was_persisted = True

            # Rebase only after a successful write or verified no-op. A failed save
            # must leave local geometry edits available for a later retry.
            self.manifest = data
            self.preprocessing = normalized_pp
            self.experimental_qc_settings = normalized_experimental_qc
            self._electrode_geometry_baseline = geometry
            self._processing_pipeline_baseline = deepcopy(pipeline)
            self._trigger_configuration_baseline = deepcopy({
                "frequency_protocol": data.get("frequency_protocol"),
                "event_map": data.get("event_map", {}),
            })

    # ------------------------------------------------------------------
    def update_preprocessing(self, values: Mapping[str, Any]) -> Dict[str, Any]:
        """Update preprocessing settings using the shared normalizer."""

        candidate_values = dict(values)
        current_settings = normalize_preprocessing_settings(
            self.preprocessing if isinstance(self.preprocessing, Mapping) else {}
        )
        if "processing_pipeline" not in candidate_values and "processing_pipeline" in current_settings:
            candidate_values["processing_pipeline"] = deepcopy(current_settings["processing_pipeline"])
        for key in RECORDING_CACHE_SETTING_KEYS:
            if key in current_settings:
                candidate_values.setdefault(key, current_settings[key])
        current_choice_unresolved = (
            current_settings["removed_electrode_detection_choice_status"]
            == REMOVED_ELECTRODE_DETECTION_CHOICE_STATUS_CONFIRMATION_REQUIRED
        )
        if (
            current_choice_unresolved
            and not self._removed_electrode_detection_choice_was_persisted
        ):
            # Generic settings saves are not evidence that the user answered the
            # legacy migration question.  Only the explicit confirmation method
            # below may turn this provisional Off value into a saved choice.
            for key in REMOVED_ELECTRODE_DETECTION_CHOICE_CANONICAL_KEYS:
                candidate_values[key] = current_settings[key]
        normalized = normalize_preprocessing_settings(candidate_values)
        if (hardware_supports_calibrated_qc(current_settings)
                and not hardware_supports_calibrated_qc(normalized)):
            self.experimental_qc_settings = brain_products_qc_defaults(self.experimental_qc_settings)
            normalized = confirm_removed_electrode_detection_choice(normalized, "off")
        self.preprocessing = normalized
        detector_choice_unresolved = (
            normalized["removed_electrode_detection_choice_status"]
            == REMOVED_ELECTRODE_DETECTION_CHOICE_STATUS_CONFIRMATION_REQUIRED
        )
        if not detector_choice_unresolved:
            self._removed_electrode_detection_choice_was_persisted = True
        self.manifest["preprocessing"] = _preprocessing_manifest_payload(
            normalized,
            repeated_session=bool(
                getattr(self, "sessions", {})
                or getattr(self, "recording_sources", {})
                or getattr(self, "recordings", {})
            ),
            include_removed_electrode_choice=(
                self._removed_electrode_detection_choice_was_persisted
                or not detector_choice_unresolved
            ),
        )
        return normalized

    def confirm_removed_electrode_detection_choice(
        self,
        mode: Any,
        *,
        source: str = REMOVED_ELECTRODE_DETECTION_CHOICE_SOURCE_USER_CONFIRMED,
    ) -> Dict[str, Any]:
        """Record the user's detector choice without altering manual channel maps."""

        normalized = confirm_removed_electrode_detection_choice(
            self.preprocessing,
            mode,
            source=source,
        )
        self.preprocessing = normalized
        self._removed_electrode_detection_choice_was_persisted = True
        self.manifest["preprocessing"] = _preprocessing_manifest_payload(
            normalized,
            repeated_session=bool(
                getattr(self, "sessions", {})
                or getattr(self, "recording_sources", {})
                or getattr(self, "recordings", {})
            ),
        )
        return normalized

    def update_experimental_qc_settings(
        self,
        value: ExperimentalQcSettings | Mapping[str, Any],
    ) -> ExperimentalQcSettings:
        """Replace the versioned project-owned experimental QC settings."""

        normalized = normalize_experimental_qc_settings(value)
        self.experimental_qc_settings = normalized
        self.manifest["experimental_qc"] = normalized.to_manifest()
        return normalized

    def update_frequency_protocol(
        self,
        value: FrequencyProtocol | Mapping[str, Any],
    ) -> FrequencyProtocol:
        """Replace the project protocol with one validated immutable value."""

        normalized = normalize_frequency_protocol(value)
        if self.frequency_protocol.condition_trigger_maps is not None and normalized.condition_trigger_maps is None:
            raise ValueError("Source trigger maps cannot be removed by an ordinary protocol update.")
        self.frequency_protocol = normalized
        self.manifest["frequency_protocol"] = normalized.to_manifest()
        self._frequency_protocol_was_persisted = True
        return normalized
