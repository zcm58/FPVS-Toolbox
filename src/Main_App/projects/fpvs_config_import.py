"""Import FPVS Studio `.fpvsconfig` files into Toolbox project shells."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping

from Main_App.io.atomic_write import atomic_write, rename_with_retry, replace_with_retry
from Main_App.io.studio_acquisition_evidence import StudioAcquisitionEvidenceError, unique_studio_json_fields
from Main_App.projects.studio_handoff import (
    LEGACY_CONFIG_VERSIONS,
    STUDIO_RECORDER_PLATFORMS,
    StudioRecordingSelection,
    studio_presentation_cadence,
    validate_studio_handoff,
)
from Main_App.processing.removed_electrode_detection import (
    REMOVED_ELECTRODE_DETECTION_MODE_MANUAL,
    normalize_manual_removed_electrodes_map,
    parse_electrode_list,
)
from Main_App.projects.project import Project
from Main_App.projects.hardware import confirm_hardware_selection, hardware_evidence
from Main_App.projects.grouping import GroupConfigurationError, is_windows_device_name, validate_condition_output_names
from Main_App.projects.frequency_protocol import (
    EXPECTED_CYCLES_SOURCE_FPVS_STUDIO_IMPORT,
    ODDBALL_INPUT_MODE_DIRECT_HZ,
    ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT,
    FrequencyProtocol,
    FrequencyProtocolError,
    validate_protocol_condition_codes,
)
from Main_App.projects.preprocessing_settings import (
    REMOVED_ELECTRODE_DETECTION_CHOICE_SOURCE_FPVS_STUDIO_IMPORT,
    new_project_preprocessing_settings,
)

CONFIG_SUFFIX = ".fpvsconfig"
_FRACTIONAL_DISPLAY_REFRESH_HZ = 60.02
# Compatibility export for callers that inspect historical support.
SUPPORTED_CONFIG_VERSIONS = LEGACY_CONFIG_VERSIONS
WINDOWS_FORBIDDEN_PROJECT_CHARS = set('<>:"/\\|?*')


class FPVSConfigImportError(ValueError):
    """Raised when a Studio `.fpvsconfig` cannot seed a Toolbox project."""


@dataclass(frozen=True)
class FPVSConfigImport:
    """The Toolbox-owned subset of a Studio project config."""

    project_title: str
    event_map: dict[str, int]
    manual_removed_electrodes: dict[str, list[str]]
    oddball_marker_code: int
    frequency_protocol: FrequencyProtocol | None
    source_filename: str
    source_sha256: str
    provenance: dict[str, Any]
    recording_selection: StudioRecordingSelection | None = None
    study_recording_platform: str | None = None
    presentation_cadence: dict[str, Any] = field(default_factory=dict)

    @property
    def declared_recording_platform(self) -> str | None:
        """Resolve the recorder Studio named even if the cap is unknown."""
        if self.recording_selection:
            return self.recording_selection.platform
        return _declared_platform(self.provenance)


def _declared_platform(payload: Mapping[str, Any]) -> str | None:
    declared = payload.get("recording") or {}
    evidence = (payload.get("completed_session") or {}).get("acquisition_evidence") or {}
    captured = evidence.get("recording") or {}
    return STUDIO_RECORDER_PLATFORMS.get(captured.get("selected_backend") or declared.get("recording_backend"))


def read_fpvs_config(path: Path, *, pending_hardware: bool = False) -> FPVSConfigImport:
    """Validate a handoff, optionally deferring an unknown recorder's grid until hardware selection."""

    config_path = Path(path)
    try:
        source_bytes = config_path.read_bytes()
        # Fingerprint the same bytes we decode, including any BOM. Release each
        # file-sized buffer before building the next representation.
        source_sha256 = hashlib.sha256(source_bytes).hexdigest()
        source_text = source_bytes.decode("utf-8-sig")
        del source_bytes
        payload = json.loads(
            source_text, parse_constant=_reject_json_constant, object_pairs_hook=unique_studio_json_fields,
        )
        del source_text
    except StudioAcquisitionEvidenceError as exc:
        raise FPVSConfigImportError(str(exc)) from exc
    except OSError as exc:
        raise FPVSConfigImportError(f"Unable to read FPVS config: {config_path}") from exc
    except (ValueError, UnicodeError) as exc:
        raise FPVSConfigImportError(f"FPVS config is not valid JSON: {config_path}") from exc
    if not isinstance(payload, Mapping):
        raise FPVSConfigImportError("FPVS config must contain a JSON object.")

    if payload.get("format") == "fpvs-study-handoff":
        from Main_App.projects.studio_cohort import import_study_handoff

        try:
            return import_study_handoff(payload, config_path, source_sha256=source_sha256)
        except (KeyError, AttributeError, TypeError) as exc:
            raise FPVSConfigImportError("Invalid visit or setup in the Studio study roster.") from exc
    return _import_setup(payload, config_path, source_sha256, pending_hardware=pending_hardware)


def with_study_roster(imported: FPVSConfigImport, study: Mapping[str, Any]) -> FPVSConfigImport:
    """Bind validated visit evidence to a freshly read or reopened cohort."""
    from Main_App.projects.studio_cohort import study_recording_consensus

    platform, selection = study_recording_consensus(study)
    return replace(imported, project_title=study["project_title"], provenance=dict(study),
                   recording_selection=selection, study_recording_platform=platform,
                   presentation_cadence={})


def _import_setup(
    payload: Mapping[str, Any], config_path: Path, source_sha256: str, *, platform: str | None = None,
    pending_hardware: bool = False,
) -> FPVSConfigImport:
    """Apply the same scientific gates to historical configs and captured study setups."""
    try:
        # The importer already owns the decoded JSON, including long per-image logs.
        selection = validate_studio_handoff(payload)
    except ValueError as exc:
        raise FPVSConfigImportError(str(exc)) from exc
    project = payload.get("project")
    if not isinstance(project, Mapping):
        raise FPVSConfigImportError("FPVS config is missing a project object.")
    title = _required_text(project.get("name"), "project.name")

    conditions = payload.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        raise FPVSConfigImportError("FPVS config must contain at least one condition.")

    event_map: dict[str, int] = {}
    used_codes: set[int] = set()
    for index, raw_condition in enumerate(conditions):
        if not isinstance(raw_condition, Mapping):
            raise FPVSConfigImportError(f"conditions[{index}] must be an object.")
        name = _required_text(raw_condition.get("name"), f"conditions[{index}].name")
        if name in event_map:
            raise FPVSConfigImportError(f"Duplicate condition name in FPVS config: {name!r}.")
        code = _required_int(
            raw_condition.get("trigger_code"),
            f"conditions[{index}].trigger_code",
        )
        if code in used_codes:
            raise FPVSConfigImportError(f"Duplicate trigger code in FPVS config: {code}.")
        event_map[name] = code
        used_codes.add(code)

    try:
        validate_condition_output_names(event_map)
    except GroupConfigurationError as exc:
        raise FPVSConfigImportError(str(exc)) from exc

    manual_removed_electrodes = _manual_removed_electrodes_from_config(payload)
    oddball_marker_code = _oddball_marker_code_from_config(payload)
    frequency_protocol = _frequency_protocol_from_config(
        payload,
        oddball_marker_code=oddball_marker_code,
        platform=platform or _declared_platform(payload),
        pending_hardware=pending_hardware,
    )
    try:
        validate_protocol_condition_codes(
            frequency_protocol
            or FrequencyProtocol.from_recurrence(
                6,
                5,
                oddball_marker_code=oddball_marker_code,
                oddball_marker_code_source=ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT,
            ),
            event_map.values(),
        )
    except FrequencyProtocolError as exc:
        raise FPVSConfigImportError(str(exc)) from exc

    return FPVSConfigImport(
        recording_selection=selection,
        project_title=title,
        event_map=event_map,
        manual_removed_electrodes=manual_removed_electrodes,
        oddball_marker_code=oddball_marker_code,
        frequency_protocol=frequency_protocol,
        source_filename=config_path.name,
        source_sha256=source_sha256,
        provenance={key: payload[key] for key in (
            "format", "format_version", "schema_version", "kind", "producer", "metadata",
            "experiment_category", "project", "conditions", "condition_defaults", "protocol",
            "frequency_protocol", "session", "display", "recording", "triggers", "toolbox",
            "completed_session",
        ) if key in payload},
        presentation_cadence=studio_presentation_cadence(payload),
    )


def create_project_from_fpvs_config(
    projects_root: Path, config_path: Path, imported: FPVSConfigImport | None = None, *,
    confirmed_platform: str | None = None, input_folder: Path | None = None,
) -> Project:
    """Create and save a Toolbox project from the importable Studio config subset."""

    if imported is None:
        imported = read_fpvs_config(config_path, pending_hardware=confirmed_platform is not None)
    else:
        with Path(config_path).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != imported.source_sha256 or Path(config_path).name != imported.source_filename:
            raise FPVSConfigImportError("The selected Studio export changed. Reopen it before importing.")
    if imported.provenance.get("format") == "fpvs-study-handoff":
        raise FPVSConfigImportError("Review the study roster and select its recordings before creating a project.")
    declared_platform = imported.declared_recording_platform
    if declared_platform is None and "protocol" in imported.provenance:
        imported = replace(imported, frequency_protocol=_frequency_protocol_from_config(
            imported.provenance, oddball_marker_code=imported.oddball_marker_code, platform=confirmed_platform,
        ))
    if confirmed_platform is not None and declared_platform is not None and declared_platform != confirmed_platform:
        from Main_App.projects.hardware import HARDWARE_LABELS
        raise FPVSConfigImportError(
            f"Studio recorded this setup for {HARDWARE_LABELS[declared_platform]}. "
            "Choose its recording system or select the matching Studio export."
        )
    projects_root = Path(projects_root).resolve()
    projects_root.mkdir(parents=True, exist_ok=True)
    project_root = _unique_project_root(projects_root, imported.project_title)
    # Publish only after settings and provenance both succeed. Staging is owned
    # by this call and always stays below the selected Toolbox Projects Root.
    with tempfile.TemporaryDirectory(prefix=".studio-import-", dir=projects_root) as staging:
        staged_root = Path(staging) / "project"
        staged_root.mkdir()
        _create_imported_project(staged_root, imported, confirmed_platform=confirmed_platform, input_folder=input_folder)
        rename_with_retry(staged_root, project_root)
    return Project.load(project_root)


def _create_imported_project(
    project_root: Path, imported: FPVSConfigImport, *, confirmed_platform: str | None = None,
    input_folder: Path | None = None,
) -> None:
    settings = new_project_preprocessing_settings()
    if imported.recording_selection:
        settings = imported.recording_selection.apply(settings)
    elif confirmed_platform is not None:
        settings = confirm_hardware_selection(settings, confirmed_platform, confirmed_change=True)
    elif imported.declared_recording_platform:
        evidence = hardware_evidence(imported.declared_recording_platform, source="fpvs_studio_import")
        settings = confirm_hardware_selection(settings, evidence.platform, confirmed_change=True, source=evidence.source)
        settings["hardware_confirmed"] = evidence.confirmed
    project = Project.load(
        project_root,
        manifest={"preprocessing": settings},
    )
    project.name = imported.project_title
    project.event_map = imported.event_map
    imported_protocol = imported.frequency_protocol
    if imported_protocol is None:
        imported_protocol = project.frequency_protocol.with_oddball_marker_code(
            imported.oddball_marker_code,
            source=ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT,
        )
    project.update_frequency_protocol(imported_protocol)
    if settings.get("hardware_platform") == "unicorn":
        if any(imported.manual_removed_electrodes.values()):
            raise FPVSConfigImportError(
                "Unicorn processing requires all eight scalp channels. Check the removed electrodes in the Studio export."
            )
    elif imported.manual_removed_electrodes:
        project.confirm_removed_electrode_detection_choice(
            REMOVED_ELECTRODE_DETECTION_MODE_MANUAL,
            source=REMOVED_ELECTRODE_DETECTION_CHOICE_SOURCE_FPVS_STUDIO_IMPORT,
        )
        project.update_preprocessing(
            {
                **project.preprocessing,
                "removed_electrode_detection_mode": REMOVED_ELECTRODE_DETECTION_MODE_MANUAL,
                "manual_removed_electrodes": imported.manual_removed_electrodes,
            }
        )
    if input_folder is not None:
        project.input_folder = input_folder
    if imported.provenance.get("format") == "fpvs-study-handoff":
        # The first supported setup only seeds the staging project. Cohort
        # publication records the reviewed versions and the full source roster.
        project.save()
        return
    _write_import_provenance(project, imported)
    project.save(updated_tool_namespaces=("studio_import",))


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON number: {value}")


def _write_import_provenance(project: Project, imported: FPVSConfigImport) -> None:
    from Main_App.projects.studio_archive import studio_evidence_path

    target = studio_evidence_path(project.project_root, imported.source_sha256)
    relative_path = target.relative_to(project.project_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    provenance = {
        "source_filename": imported.source_filename,
        "source_sha256": imported.source_sha256,
        "handoff": imported.provenance,
    }
    if imported.presentation_cadence:
        provenance["presentation_cadence"] = imported.presentation_cadence
    with atomic_write(target, replace=replace_with_retry) as stream:
        json.dump(provenance, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    completed = imported.provenance.get("completed_session")
    receipt = {
        "source_filename": imported.source_filename,
        "source_sha256": imported.source_sha256,
        "provenance_file": relative_path.as_posix(),
        "producer": imported.provenance.get("producer"),
        "kind": imported.provenance.get("kind") or (
            "completed_session" if completed is not None else "setup"
        ),
        "recording_association": "unreviewed",
    }
    if isinstance(completed, Mapping):
        # Studio identifiers are evidence, not canonical Toolbox registrations.
        receipt["completed_session_review"] = {
            key: completed[key] for key in (
                "session_id", "execution_id", "participant_number",
                "participant_session_number", "manual_removed_electrodes",
            ) if key in completed
        }
    cadence = imported.presentation_cadence
    summaries = {
        key: cadence[key] for key in (
            "requested_base_hz", "requested_oddball_hz", "configured_refresh_hz",
            "compiled_refresh_hz",
        ) if key in cadence
    }
    compiled_runs = cadence.get("compiled_runs", [])
    if compiled_runs:
        summaries["compiled_run_count"] = len(compiled_runs)
        summaries["completed_run_count"] = cadence["completed_run_count"]
        summaries["compiled_schedule"] = {
            key: compiled_runs[0][key] for key in (
                "frames_per_stimulus", "frames_per_oddball", "base_hz", "oddball_hz",
            )
        }
    elif receipt["kind"] == "setup" and "configured_schedule" in cadence:
        summaries["configured_schedule"] = cadence["configured_schedule"]
    if summaries:
        receipt["presentation_cadence"] = summaries
    project.manifest.setdefault("tools", {})["studio_import"] = receipt


def fpvs_config_import_message(project: Project) -> str:
    """Explain the remaining recording/electrode review after project creation."""
    from Main_App.processing.spectral_eligibility import short_window_notice

    message = f"Created project '{project.name}' with {len(project.event_map)} condition(s)."
    if project.preprocessing.get("hardware_selection_source") == "fpvs_studio_import":
        from Main_App.projects.hardware import supported_electrode_montages

        choices = dict(supported_electrode_montages(project.preprocessing["hardware_platform"]))
        message += f"\nStudio electrode montage: {choices[project.preprocessing['electrode_montage']]}."
    notice = short_window_notice(project.frequency_protocol.expected_analyzed_oddball_cycles, planned=True)
    if notice:
        message += f"\n\n{notice}"
    receipt = project.manifest.get("tools", {}).get("studio_import", {})
    cadence = receipt.get("presentation_cadence", {})
    schedule_kind = "compiled" if receipt.get("kind") == "completed_session" else "configured"
    schedule = cadence.get(f"{schedule_kind}_schedule")
    if cadence.get(f"{schedule_kind}_refresh_hz") == _FRACTIONAL_DISPLAY_REFRESH_HZ:
        message += (
            "\n\n60.02 Hz is approximate for a nominal 60 Hz FPVS protocol. Over a nominal "
            "120-second run, the same frames finish about 40 ms early by calculation. "
            "Studio's software bench observed about 37 ms. In the 6 Hz example with an oddball "
            "every fifth stimulus, 50 frames per oddball gives 1.2004 Hz, 0.0004 Hz above the nominal "
            "1.2 Hz FFT target, so the response can fall between nominal FFT bins. "
            "Toolbox keeps the requested rates on its standard nominal FFT grid and uses "
            "the markers recorded in the EEG file. The display setting does not calibrate "
            "EEG or screen-light timing."
        )
    if schedule is not None and (
        schedule["base_hz"] != cadence["requested_base_hz"]
        or schedule["oddball_hz"] != cadence["requested_oddball_hz"]
    ):
        schedule_description = (
            "compiled frame schedule"
            if schedule_kind == "compiled" else "estimated frame schedule"
        )
        coverage = ""
        if schedule_kind == "compiled" and cadence["compiled_run_count"] < cadence["completed_run_count"]:
            coverage = (
                f" for {cadence['compiled_run_count']} of {cadence['completed_run_count']} runs"
            )
        message += (
            f"\n\nStudio's {schedule_description} gives {schedule['base_hz']:.8g} Hz base "
            f"and {schedule['oddball_hz']:.8g} Hz oddball{coverage}. Toolbox's standard FFT uses the "
            f"requested {cadence['requested_base_hz']:.8g} Hz base and "
            f"{cadence['requested_oddball_hz']:.8g} Hz oddball."
        )
    if receipt.get("kind") != "completed_session":
        return message
    review = receipt.get("completed_session_review", {})
    participant = review.get("participant_number")
    visit = review.get("participant_session_number")
    identity = f"Studio participant {participant}" if participant else "The Studio session"
    if visit is not None:
        identity += f", visit {visit}"
    message += f"\n\n{identity}: confirm the matching EEG recording and participant/session identity."
    electrodes = review.get("manual_removed_electrodes")
    if electrodes:
        message += (
            f"\nRecorded removed electrodes: {', '.join(electrodes)}. "
            "Apply these choices in Toolbox after confirming the recording."
        )
    elif electrodes == []:
        message += "\nStudio recorded no removed electrodes; confirm this for the selected recording."
    return message


def _oddball_marker_code_from_config(payload: Mapping[str, Any]) -> int:
    triggers = payload.get("triggers")
    if triggers is None:
        return 55
    if not isinstance(triggers, Mapping):
        raise FPVSConfigImportError("triggers must be an object when provided.")
    value = triggers.get("oddball_trigger_code", 55)
    return _required_int(value, "triggers.oddball_trigger_code")


def _frequency_protocol_from_config(
    payload: Mapping[str, Any],
    *,
    oddball_marker_code: int,
    platform: str | None,
    pending_hardware: bool = False,
) -> FrequencyProtocol | None:
    """Normalize rates and resolve current Studio's planned marker-window bound."""

    raw_protocol = payload.get("frequency_protocol")
    if "protocol" in payload:
        if raw_protocol is not None:
            raise FPVSConfigImportError(
                "FPVS config declares both protocol and frequency_protocol; provide one rate definition."
            )
        studio_protocol = payload["protocol"]
        if not isinstance(studio_protocol, Mapping):
            raise FPVSConfigImportError("protocol must be an object.")
        raw_protocol = {
            "presentation_rate_hz": studio_protocol.get("base_hz"),
            "oddball_every_n": studio_protocol.get("oddball_every_n"),
        }
    elif raw_protocol is None:
        if payload.get("schema_version") not in ("1.0.0", "1.1.0"):
            raise FPVSConfigImportError("FPVS config is missing its protocol object.")
        return None
    if not isinstance(raw_protocol, Mapping):
        raise FPVSConfigImportError("frequency_protocol must be an object.")

    presentation_rate = raw_protocol.get("presentation_rate_hz")
    cycles = raw_protocol.get("expected_analyzed_oddball_cycles")
    cycle_source = (
        EXPECTED_CYCLES_SOURCE_FPVS_STUDIO_IMPORT if cycles is not None else None
    )
    mode = str(raw_protocol.get("oddball_input_mode") or "").strip()
    try:
        if mode == ODDBALL_INPUT_MODE_DIRECT_HZ:
            return FrequencyProtocol.from_direct_hz(
                presentation_rate,
                raw_protocol.get(
                    "entered_oddball_rate_hz",
                    raw_protocol.get("oddball_rate_hz"),
                ),
                expected_analyzed_oddball_cycles=cycles,
                expected_analyzed_oddball_cycles_source=cycle_source,
                oddball_marker_code=oddball_marker_code,
                oddball_marker_code_source=ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT,
            )
        if mode and mode != "oddball_every_n":
            raise FPVSConfigImportError(
                f"Unsupported frequency_protocol.oddball_input_mode: {mode!r}."
            )
        protocol = FrequencyProtocol.from_recurrence(
            presentation_rate,
            raw_protocol.get("oddball_every_n"),
            expected_analyzed_oddball_cycles=cycles,
            expected_analyzed_oddball_cycles_source=cycle_source,
            oddball_marker_code=oddball_marker_code,
            oddball_marker_code_source=ODDBALL_MARKER_SOURCE_FPVS_STUDIO_IMPORT,
        )
        if "protocol" in payload:
            maximum_cycles = _studio_planned_cycle_bound(payload)
            if pending_hardware and platform is None:
                return protocol
            settings = new_project_preprocessing_settings()
            if platform:
                settings = confirm_hardware_selection(settings, platform, confirmed_change=True)
            return protocol.with_studio_window(
                maximum_cycles,
                target_sampling_rate_hz=settings["downsample"],
            )
        return protocol
    except FrequencyProtocolError as exc:
        raise FPVSConfigImportError(f"Invalid frequency_protocol: {exc}") from exc


def _studio_planned_cycle_bound(payload: Mapping[str, Any]) -> int:
    """M presented oddballs provide M-1 first-to-last marker intervals."""

    shared_counts: tuple[int, int] | None = None
    for index, condition in enumerate(payload["conditions"]):
        counts = (
            _required_int(condition.get("sequence_count"), f"conditions[{index}].sequence_count"),
            _required_int(
                condition.get("oddball_cycle_repeats_per_sequence"),
                f"conditions[{index}].oddball_cycle_repeats_per_sequence",
            ),
        )
        if shared_counts is not None and counts != shared_counts:
            raise FPVSConfigImportError(
                "Every Studio condition must declare the same sequence count and oddball repeats."
            )
        shared_counts = counts
    return shared_counts[0] * shared_counts[1] - 1


def _manual_removed_electrodes_from_config(
    payload: Mapping[str, Any],
) -> dict[str, list[str]]:
    """Extract optional Studio PID -> physically removed electrodes metadata."""

    direct = _first_mapping(
        payload,
        (
            "manual_removed_electrodes",
            "manually_removed_electrodes",
            "manual_removed_electrode_map",
            "excluded_electrodes_by_participant",
            "removed_electrodes_by_participant",
        ),
    )
    if direct:
        return normalize_manual_removed_electrodes_map(direct)

    participants = payload.get("participants")
    if isinstance(participants, Mapping):
        return _manual_removed_electrodes_from_participant_map(participants)
    if isinstance(participants, list):
        return _manual_removed_electrodes_from_participant_list(participants)
    return {}


def _first_mapping(
    source: Mapping[str, Any],
    keys: tuple[str, ...],
) -> Mapping[str, Any] | None:
    for key in keys:
        value = source.get(key)
        if isinstance(value, Mapping):
            return value
    return None


def _manual_removed_electrodes_from_participant_map(
    participants: Mapping[str, Any],
) -> dict[str, list[str]]:
    manual_map: dict[str, list[str]] = {}
    for raw_pid, raw_info in participants.items():
        pid = str(raw_pid or "").strip()
        if not pid:
            continue
        if isinstance(raw_info, Mapping):
            has_value, electrodes_value = _participant_removed_electrodes_value(
                raw_info
            )
            if has_value:
                manual_map[pid] = parse_electrode_list(electrodes_value)
        else:
            manual_map[pid] = parse_electrode_list(raw_info)
    return normalize_manual_removed_electrodes_map(manual_map)


def _manual_removed_electrodes_from_participant_list(
    participants: list[Any],
) -> dict[str, list[str]]:
    manual_map: dict[str, list[str]] = {}
    for raw_info in participants:
        if not isinstance(raw_info, Mapping):
            continue
        pid_value = (
            raw_info.get("participant_id")
            or raw_info.get("pid")
            or raw_info.get("subject_id")
            or raw_info.get("id")
        )
        pid = str(pid_value or "").strip()
        if not pid:
            continue
        has_value, electrodes_value = _participant_removed_electrodes_value(raw_info)
        if has_value:
            manual_map[pid] = parse_electrode_list(electrodes_value)
    return normalize_manual_removed_electrodes_map(manual_map)


def _participant_removed_electrodes_value(info: Mapping[str, Any]) -> tuple[bool, Any]:
    for key in (
        "manual_removed_electrodes",
        "manually_removed_electrodes",
        "removed_electrodes",
        "excluded_electrodes",
        "physically_removed_electrodes",
    ):
        if key in info:
            return True, info.get(key)
    return False, None


def _required_text(value: Any, location: str) -> str:
    text = str(value).strip() if value is not None else ""
    if not text:
        raise FPVSConfigImportError(f"FPVS config is missing {location}.")
    return text


def _required_int(value: Any, location: str) -> int:
    if isinstance(value, bool):
        raise FPVSConfigImportError(f"{location} must be an integer.")
    if isinstance(value, int):
        code = value
    elif isinstance(value, str) and value.strip().isdigit():
        code = int(value)
    else:
        raise FPVSConfigImportError(f"{location} must be an integer.")
    if code < 1:
        raise FPVSConfigImportError(f"{location} must be a positive integer.")
    return code


def _project_dir_name(project_title: str) -> str:
    cleaned = "".join(
        "_" if char in WINDOWS_FORBIDDEN_PROJECT_CHARS or ord(char) < 32 else char for char in project_title.strip()
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "Imported FPVS Project"
    if is_windows_device_name(cleaned):
        stem, dot, extension = cleaned.partition(".")
        cleaned = f"{stem}_Project{dot}{extension}"
    return cleaned


def _unique_project_root(projects_root: Path, project_title: str) -> Path:
    base_name = _project_dir_name(project_title)
    index = 1
    while True:
        suffix = "" if index == 1 else f" {index}"
        # A filesystem component can hold 255 bytes on Linux or 255 UTF-16
        # units on Windows. Cutting by UTF-8 bytes satisfies both limits.
        stem = base_name.encode("utf-8")[:255 - len(suffix)].decode("utf-8", errors="ignore").rstrip(" .")
        candidate = projects_root / f"{stem}{suffix}"
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        index += 1
