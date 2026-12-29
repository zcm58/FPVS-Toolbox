"""Resolve project recording paths and identities without starting the desktop or EEG pipeline."""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from Main_App.io.file_filters import is_eeg_recording_file
from Main_App.projects.grouping import project_group_context
from Main_App.projects.studio_cohort import StudioVisitOrder, reviewed_visit_order, selected_recording_visits
from Main_App.projects.recordings import (
    ProjectRecordingContext,
    RecordingConfigurationError,
    RecordingSourceInfo,
    project_recording_context,
)
from Main_App.projects.raw_identity import infer_raw_participant_id, registered_raw_identities
from Main_App.projects.recording_preflight import (
    RecordingPreflightReport,
    derive_filename_token_rules,
    preflight_repeated_recording_sources,
)

if TYPE_CHECKING:
    from Main_App.projects.project import Project

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RawFileInfo:
    """
    Metadata tracked for each discovered raw file.

    - path: absolute path to the source recording.
    - subject_id: registered participant label, or filename-derived identity
      for a raw file that has not been registered yet.
    - group: optional experimental group_id, inferred from the folder
      where the file was discovered (for multi-group projects).
    """

    path: Path
    subject_id: str
    group: str | None = None
    recording_id: str | None = None
    session_id: str | None = None
    session_label: str | None = None
    visit_index: int | None = None
    source_id: str | None = None
    days_from_baseline: float | None = None
    studio_order: StudioVisitOrder | None = None

    @property
    def processing_id(self) -> str:
        """Return the durable per-raw-file identity used by processing state."""

        return self.recording_id or self.subject_id

    @property
    def output_stem(self) -> str:
        """Return the collision-safe workbook/derivative stem."""

        if self.recording_id:
            return self.recording_id
        return self.subject_id


def _iter_group_folders(project: "Project") -> Iterable[tuple[str | None, Path]]:
    """
    Yield (group_id, folder_path) pairs for all configured input folders.

    For legacy/single-group projects, yields a single (None, project.input_folder)
    entry so callers can treat the iteration uniformly.
    """
    context = project_group_context(project)
    if context.groups:
        for group in context.groups:
            yield group.group_id, group.raw_input_folder
    else:
        if project.input_folder is None:
            raise ValueError(
                "Single-group project is missing its canonical input_folder."
            )
        yield None, Path(project.input_folder)


def validate_repeated_recording_sources_for_processing(
    project: "Project",
    discovered_files: Sequence[RawFileInfo],
) -> RecordingPreflightReport | None:
    """Re-audit already discovered repeated raw sources before registration.

    The GUI supplies the canonical direct-child discovery result so this check
    does not perform a second recursive filesystem scan on the UI thread.
    """

    context = project_recording_context(project)
    if not context.is_repeated_session:
        return None
    reviewed = selected_recording_visits(getattr(project, "manifest", None))
    if reviewed is not None:
        supplied = {info.recording_id: info for info in discovered_files}
        if (len(discovered_files) != len(reviewed) or supplied.keys() != reviewed.keys()
                or any(supplied[row.recording_id] != row for row in _studio_batch(project, context, reviewed))):
            raise ValueError("Processing inputs disagree with the reviewed Studio roster.")
        return None
    source_files: dict[str, list[Path]] = {
        source.source_id: [] for source in context.sources
    }
    for info in discovered_files:
        source_id = str(info.source_id or "").strip()
        if not source_id:
            raise ValueError(
                f"Repeated-session raw file '{info.path}' has no canonical source_id."
            )
        try:
            source = context.source(source_id)
        except RecordingConfigurationError as exc:
            raise ValueError(
                f"Repeated-session raw file '{info.path}' references unknown "
                f"source_id '{source_id}'."
            ) from exc
        if str(info.group or "").casefold() != source.group_id.casefold():
            raise ValueError(
                f"Repeated-session raw file '{info.path}' group '{info.group}' "
                f"does not match canonical source group '{source.group_id}'."
            )
        if str(info.session_id or "").casefold() != source.session_id.casefold():
            raise ValueError(
                f"Repeated-session raw file '{info.path}' session "
                f"'{info.session_id}' does not match canonical source session "
                f"'{source.session_id}'."
            )
        source_files[source.source_id].append(info.path)
    group_tokens = derive_filename_token_rules(
        {
            group.group_id: (
                group.group_id,
                group.label,
                group.folder_name,
            )
            for group in context.groups
        }
    )
    session_tokens = derive_filename_token_rules(
        {
            session.session_id: (session.session_id, session.label)
            for session in context.sessions
        }
    )
    report = preflight_repeated_recording_sources(
        context,
        group_filename_tokens=group_tokens,
        session_filename_tokens=session_tokens,
        require_nonempty_cells=True,
        discovered_source_files=source_files,
    )
    if report.is_blocked:
        error_details = "\n".join(
            f"- {issue.code}: {issue.message}" for issue in report.errors
        )
        raise ValueError(
            "Repeated-session source preflight blocked processing before raw "
            "registration or BDF loading.\n\n"
            + report.summary_text()
            + "\n\nBlocking findings:\n"
            + error_details
        )
    if report.warnings:
        logger.warning(
            "repeated_source_preflight_processing_warnings",
            extra={
                "project_root": str(context.project_root),
                "warning_codes": [issue.code for issue in report.warnings],
            },
        )
    return report


def raw_selection_start_folder(project: "Project") -> Path:
    """Return a real registered raw root for file-dialog navigation only."""

    recording_context = project_recording_context(project)
    if recording_context.is_repeated_session:
        if not recording_context.sources:
            raise ValueError(
                "Repeated-session project is missing canonical recording sources."
            )
        return recording_context.sources[0].raw_input_folder
    context = project_group_context(project)
    if context.groups:
        return context.groups[0].raw_input_folder
    if project.input_folder is None:
        raise ValueError("Project is missing its canonical input_folder.")
    return Path(project.input_folder)


def _is_within_path(parent: Path, child: Path) -> bool:
    try:
        parent_resolved = parent.resolve()
        child_resolved = child.resolve()
    except (OSError, RuntimeError):
        return False
    return parent_resolved == child_resolved or parent_resolved in child_resolved.parents


def participant_record(
    project: "Project",
    subject_id: str,
) -> tuple[str | None, Mapping[str, Any] | None]:
    participants = getattr(project, "participants", {}) or {}
    if not isinstance(participants, Mapping):
        return None, None

    for candidate in (subject_id, subject_id.upper()):
        if candidate in participants:
            entry = participants[candidate]
            return candidate, entry if isinstance(entry, Mapping) else {}

    subject_key = subject_id.casefold()
    for raw_key, raw_entry in participants.items():
        if str(raw_key).casefold() == subject_key:
            return str(raw_key), raw_entry if isinstance(raw_entry, Mapping) else {}
    return None, None


def participant_group_id(entry: Mapping[str, Any] | None) -> str | None:
    if not entry:
        return None
    group_value = entry.get("group_id")
    if group_value is None:
        group_value = entry.get("group")
    if group_value is None:
        return None
    group_id = str(group_value).strip()
    return group_id or None


def _registered_participant_ids_by_path(project: "Project") -> dict[Path, str]:
    """Keep registered raw-file ownership independent of filename heuristics."""

    return {
        path: identity.participant_id
        for path, identity in registered_raw_identities(project).items()
    }


def _recording_source_for_path(
    context: ProjectRecordingContext,
    file_path: Path,
) -> RecordingSourceInfo | None:
    file_resolved = file_path.resolve(strict=False)
    for source in context.sources:
        source_root = source.raw_input_folder.resolve(strict=False)
        if file_resolved.parent == source_root:
            return source
    return None


def _recording_info_for_source_path(
    context: ProjectRecordingContext,
    source: RecordingSourceInfo,
    file_path: Path,
) -> RawFileInfo:
    resolved = file_path.resolve(strict=False)
    session = context.session(source.session_id)
    try:
        registered = context.recording_for_raw_path(resolved)
    except RecordingConfigurationError:
        registered = None
    if registered is not None:
        if registered.source_id != source.source_id:
            raise ValueError(
                f"Recording '{registered.recording_id}' is registered to source "
                f"'{registered.source_id}', but its raw file was discovered in "
                f"source '{source.source_id}'."
            )
        recording_id = registered.recording_id
        subject_id = registered.participant_id
        days_from_baseline = registered.days_from_baseline
    else:
        subject_id = infer_raw_participant_id(resolved)
        recording_id = f"{subject_id}__{session.session_id}"
        days_from_baseline = None
    return RawFileInfo(
        path=resolved,
        subject_id=subject_id,
        group=source.group_id,
        recording_id=recording_id,
        session_id=session.session_id,
        session_label=session.label,
        visit_index=session.visit_index,
        source_id=source.source_id,
        days_from_baseline=days_from_baseline,
    )


def _format_raw_paths(entries: list[tuple[str, Path]]) -> str:
    return "; ".join(f"{identity}: {path}" for identity, path in sorted(entries, key=lambda item: item[0].casefold()))


def _validate_known_raw_files(
    project: "Project",
    discovered_files: Sequence[RawFileInfo],
) -> None:
    recording_context = project_recording_context(project)
    if recording_context.is_repeated_session:
        _validate_known_recordings(recording_context, discovered_files)
        return
    context = project_group_context(project)
    discovered_by_path = {
        info.path.resolve(strict=False): info for info in discovered_files
    }
    missing_files: list[tuple[str, Path]] = []
    missing_metadata: list[str] = []
    undiscovered_files: list[tuple[str, Path]] = []
    for participant in context.participants:
        participant_id = participant.participant_id
        raw_file = participant.raw_file
        if raw_file is None:
            missing_metadata.append(str(participant_id))
            continue
        try:
            raw_exists = raw_file.is_file()
        except OSError:
            raw_exists = False
        if not raw_exists:
            missing_files.append((str(participant_id), raw_file))
            continue
        discovered = discovered_by_path.get(raw_file.resolve(strict=False))
        if discovered is None:
            undiscovered_files.append((str(participant_id), raw_file))
            continue
        if participant.group_id != discovered.group:
            raise ValueError(
                f"Participant '{participant_id}' is assigned to group "
                f"'{participant.group_id}', but its registered raw file was "
                f"discovered in group '{discovered.group}'."
            )
        if participant_id.casefold() != discovered.subject_id.casefold():
            raise ValueError(
                f"Participant '{participant_id}' is registered to {raw_file.name}, "
                "but discovery returned participant ID "
                f"'{discovered.subject_id}'. Repair the participant registry."
            )

    if missing_metadata:
        participant_list = ", ".join(sorted(missing_metadata, key=str.casefold))
        raise ValueError(
            "Registered participant metadata is missing raw_file for: "
            f"{participant_list}. Repair project.json before processing."
        )
    if missing_files:
        details = _format_raw_paths(missing_files)
        raise FileNotFoundError(
            "Registered participant has a missing raw EEG recording. "
            f"Restore or correct the registered path(s): {details}"
        )
    if undiscovered_files:
        details = _format_raw_paths(undiscovered_files)
        raise ValueError(
            "Registered participant raw file was not found by canonical group "
            f"discovery: {details}"
        )


def _validate_known_recordings(
    context: ProjectRecordingContext,
    discovered_files: Sequence[RawFileInfo],
) -> None:
    discovered_by_path = {
        info.path.resolve(strict=False): info for info in discovered_files
    }
    missing_files: list[tuple[str, Path]] = []
    undiscovered_files: list[tuple[str, Path]] = []
    for recording in context.recordings:
        try:
            raw_exists = recording.raw_file.is_file()
        except OSError:
            raw_exists = False
        if not raw_exists:
            missing_files.append((recording.recording_id, recording.raw_file))
            continue
        discovered = discovered_by_path.get(
            recording.raw_file.resolve(strict=False)
        )
        if discovered is None:
            undiscovered_files.append(
                (recording.recording_id, recording.raw_file)
            )
            continue
        if discovered.recording_id != recording.recording_id:
            raise ValueError(
                f"Registered recording '{recording.recording_id}' was discovered "
                f"as '{discovered.recording_id}'. Repair the recording registry."
            )

    if missing_files:
        details = _format_raw_paths(missing_files)
        raise FileNotFoundError(
            "Registered recording has a missing raw EEG recording. Restore or "
            f"correct the registered path(s): {details}"
        )
    if undiscovered_files:
        details = _format_raw_paths(undiscovered_files)
        raise ValueError(
            "Registered recording raw file was not found by canonical source "
            f"discovery: {details}"
        )


def _validate_locked_assignment(project: "Project", info: RawFileInfo) -> None:
    if not bool(getattr(project, "groups_locked", False)):
        return
    participant_key, existing = participant_record(project, info.subject_id)
    if participant_key is None:
        return
    existing_group = participant_group_id(existing)
    if existing_group and info.group and existing_group != info.group:
        raise ValueError(
            "Participant "
            f"{participant_key} is registered in group '{existing_group}' but "
            f"the selected raw file is in group '{info.group}'. Restore the "
            "registered raw folder layout or create a new project and reprocess."
        )


def _studio_file_info(context: ProjectRecordingContext, state: Mapping, key: str) -> RawFileInfo:
    row = state["visits"][key]
    recording = context.recording(row["recording_id"])
    path = recording.raw_file
    stat = path.stat()
    if [stat.st_size, stat.st_mtime_ns] != row["file_identity"]:
        raise ValueError(f"Recording {path.name} changed after review. Review the study handoff again.")
    if path.suffix.lower() == ".bdf":
        from Main_App.io.recording_sources import bdf_change_identity

        if row.get("bdf_change_identity") != bdf_change_identity(path, stat):
            raise ValueError(f"Confirm the current BDF {path.name} by reviewing the Studio handoff again.")
    info = _recording_info_for_source_path(context, context.source(recording.source_id), path)
    if info.recording_id != row["recording_id"]:
        raise ValueError("Processing inputs disagree with the reviewed Studio roster.")
    return replace(info, studio_order=reviewed_visit_order(state, key))


def _studio_batch(project: "Project", context: ProjectRecordingContext, reviewed: Mapping[str, str]) -> Iterable[RawFileInfo]:
    state = project.manifest["tools"]["studio_cohort"]
    for identity in sorted(reviewed):
        yield _studio_file_info(context, state, reviewed[identity])


def raw_file_info_for_path(project: "Project", file_path: Path) -> RawFileInfo:
    selected_path = Path(file_path).resolve()
    if not is_eeg_recording_file(selected_path):
        raise ValueError(f"Selected file is not a supported EEG recording: {selected_path}")

    recording_context = project_recording_context(project)
    reviewed = selected_recording_visits(getattr(project, "manifest", None))
    if reviewed is not None:
        recording = recording_context.recording_for_raw_path(selected_path)
        if recording.recording_id not in reviewed:
            raise ValueError("This recording is outside the reviewed Studio cohort or version.")
        state = project.manifest["tools"]["studio_cohort"]
        return _studio_file_info(recording_context, state, reviewed[recording.recording_id])
    if recording_context.is_repeated_session:
        source = _recording_source_for_path(recording_context, selected_path)
        if source is None:
            raise ValueError(
                "Selected EEG recording is outside the registered recording-source "
                "folders for this repeated-session project."
            )
        info = _recording_info_for_source_path(
            recording_context,
            source,
            selected_path,
        )
        if bool(getattr(project, "groups_locked", False)):
            try:
                recording_context.recording_for_raw_path(selected_path)
            except RecordingConfigurationError as exc:
                raise ValueError(
                    "Processed project recording assignments are locked; the "
                    f"selected file is not registered: {selected_path}"
                ) from exc
        _validate_locked_assignment(project, info)
        return info

    groups = getattr(project, "groups", {}) or {}
    group_id: str | None = None
    if isinstance(groups, Mapping) and groups:
        group_id = _group_for_path(project, selected_path)
        if not group_id:
            raise ValueError(
                "Selected EEG recording is outside the registered raw folders for "
                "this multi-group project."
            )
    else:
        input_folder = Path(project.input_folder)
        if not _is_within_path(input_folder, selected_path):
            raise ValueError(
                "Selected EEG recording is outside this project's registered input folder."
            )

    registered_subject_id = _registered_participant_ids_by_path(project).get(
        selected_path
    )
    info = RawFileInfo(
        path=selected_path,
        subject_id=(
            registered_subject_id
            if registered_subject_id is not None
            else infer_raw_participant_id(selected_path)
        ),
        group=group_id,
    )
    _validate_locked_assignment(project, info)
    return info


def discover_raw_files(project: "Project") -> list[RawFileInfo]:
    """
    Discover all EEG recordings across the project's configured input folders.

    For multi-group projects, this walks every group-specific folder. For
    legacy projects, this is equivalent to scanning project.input_folder.
    """
    recording_context = project_recording_context(project)
    if recording_context.is_repeated_session:
        return discover_repeated_recordings(project, recording_context)

    files: list[RawFileInfo] = []
    seen_subjects: dict[str, RawFileInfo] = {}
    registered_participant_ids = _registered_participant_ids_by_path(project)
    for group_name, folder in _iter_group_folders(project):
        folder_path = Path(folder)
        if not folder_path.is_dir():
            raise FileNotFoundError(
                "Registered raw input folder is missing or is not a directory: "
                f"{folder_path}. Restore the folder or update the project definition."
            )
        for candidate in sorted(folder_path.iterdir()):
            if not candidate.is_file() or not is_eeg_recording_file(candidate):
                continue
            file_path = candidate.resolve()
            registered_subject_id = registered_participant_ids.get(file_path)
            info = RawFileInfo(
                path=file_path,
                subject_id=(
                    registered_subject_id
                    if registered_subject_id is not None
                    else infer_raw_participant_id(file_path)
                ),
                group=group_name,
            )
            subject_key = info.subject_id.casefold()
            if subject_key in seen_subjects:
                previous = seen_subjects[subject_key]
                raise ValueError(
                    "Duplicate participant ID detected: "
                    f"{info.subject_id}. Files '{previous.path}' and "
                    f"'{info.path}' resolve to the same participant ID. A project "
                    "cannot process more than one .bdf per participant in v2.1."
                )
            _validate_locked_assignment(project, info)
            seen_subjects[subject_key] = info
            files.append(info)
    _validate_known_raw_files(project, files)
    logger.debug(
        "discover_raw_files",
        extra={
            "project_root": str(getattr(project, "project_root", "")),
            "n_files": len(files),
            "groups": list({f.group for f in files}),
        },
    )
    return files


def discover_repeated_recordings(
    project: "Project",
    context: ProjectRecordingContext,
    *,
    allow_unregistered: bool = False,
) -> list[RawFileInfo]:
    reviewed = selected_recording_visits(getattr(project, "manifest", None))
    if reviewed is not None:
        return list(_studio_batch(project, context, reviewed))
    if not context.sessions:
        raise ValueError(
            "Repeated-session project has no declared sessions."
        )
    if not context.sources:
        raise ValueError(
            "Repeated-session project has no declared recording sources."
        )

    files: list[RawFileInfo] = []
    seen_recordings: dict[str, RawFileInfo] = {}
    seen_participant_sessions: dict[tuple[str, str], RawFileInfo] = {}
    participant_groups: dict[str, tuple[str, Path]] = {}
    registered_paths = {
        recording.raw_file.resolve(strict=False)
        for recording in context.recordings
    }
    for source in context.sources:
        folder_path = source.raw_input_folder
        if not folder_path.is_dir():
            raise FileNotFoundError(
                "Registered recording-source folder is missing or is not a "
                f"directory: {folder_path}. Restore it or update the project."
            )
        for candidate in sorted(folder_path.iterdir()):
            if not candidate.is_file() or not is_eeg_recording_file(candidate):
                continue
            info = _recording_info_for_source_path(context, source, candidate)
            if (
                bool(getattr(project, "groups_locked", False))
                and not allow_unregistered
                and info.path.resolve(strict=False) not in registered_paths
            ):
                raise ValueError(
                    "Processed project recording assignments are locked; an "
                    f"unregistered BDF was discovered: {info.path}"
                )
            recording_key = info.processing_id.casefold()
            participant_session_key = (
                info.subject_id.casefold(),
                str(info.session_id).casefold(),
            )
            if participant_session_key in seen_participant_sessions:
                previous = seen_participant_sessions[participant_session_key]
                raise ValueError(
                    f"Participant '{info.subject_id}' has more than one BDF for "
                    f"session '{info.session_id}': '{previous.path}' and "
                    f"'{info.path}'."
                )
            if recording_key in seen_recordings:
                previous = seen_recordings[recording_key]
                raise ValueError(
                    f"Duplicate recording ID '{info.processing_id}' detected for "
                    f"'{previous.path}' and '{info.path}'."
                )
            participant_key = info.subject_id.casefold()
            prior_group = participant_groups.get(participant_key)
            if prior_group is not None and prior_group[0] != info.group:
                raise ValueError(
                    f"Participant '{info.subject_id}' was discovered in stable "
                    f"group '{prior_group[0]}' at '{prior_group[1]}' and group "
                    f"'{info.group}' at '{info.path}'. Repeated sessions cannot "
                    "change between-participant group assignment."
                )
            participant_groups[participant_key] = (str(info.group), info.path)
            _validate_locked_assignment(project, info)
            seen_recordings[recording_key] = info
            seen_participant_sessions[participant_session_key] = info
            files.append(info)

    _validate_known_raw_files(project, files)
    logger.debug(
        "discover_raw_recordings",
        extra={
            "project_root": str(getattr(project, "project_root", "")),
            "n_recordings": len(files),
            "n_participants": len(participant_groups),
            "sessions": sorted(
                {str(info.session_id) for info in files},
                key=str.casefold,
            ),
        },
    )
    return files


def _group_for_path(project: "Project", file_path: Path) -> str | None:
    """
    Infer the group name for a manually selected file based on its parent folder.
    """
    file_resolved = file_path.resolve()
    for group_name, folder in _iter_group_folders(project):
        if not group_name:
            continue
        try:
            folder_resolved = Path(folder).resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if folder_resolved == file_resolved.parent or folder_resolved in file_resolved.parents:
            return group_name
    return None


def prepare_batch_file_infos(project: "Project") -> list[RawFileInfo]:
    """Collect the canonical group or single-folder batch without changing the project."""
    infos = discover_raw_files(project)
    groups = getattr(project, "groups", {})
    details = {"project_root": str(getattr(project, "project_root", "")), "n_files": len(infos)}
    if isinstance(groups, dict) and groups:
        logger.debug("prepare_batch_files_multi_group", extra=details)
    else:
        details["input_folder"] = str(getattr(project, "input_folder", ""))
        logger.debug("prepare_batch_files_single_group", extra=details)
    return infos


def prepare_batch_files(project: "Project") -> list[Path]:
    """Build the list of EEG recordings for batch processing."""
    return [info.path for info in prepare_batch_file_infos(project)]
