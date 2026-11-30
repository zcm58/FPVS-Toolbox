"""Review discovered recordings and publish confirmed project membership."""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from Main_App.processing.recording_discovery import (
    RawFileInfo,
    discover_raw_files,
    discover_repeated_recordings,
    participant_group_id,
    participant_record,
    raw_file_info_for_path,
    validate_repeated_recording_sources_for_processing,
)
from Main_App.projects.grouping import project_group_context
from Main_App.projects.project_publication import staged_project_edit
from Main_App.projects.recordings import project_recording_context

if TYPE_CHECKING:
    from Main_App.projects.project import Project

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ParticipantReviewRow:
    """One participant manifest update that needs user review before processing."""

    participant_id: str
    group_id: str | None
    group_label: str
    raw_file: Path
    status: str
    recording_id: str | None = None
    session_id: str | None = None
    session_label: str | None = None
    visit_index: int | None = None
    source_study_id: str | None = None
    source_participant_id: str | None = None
    display_label: str | None = None


@dataclass(frozen=True)
class RawRegistrationReview:
    """Immutable folder-derived proposal; staging never changes membership."""

    files: tuple[RawFileInfo, ...]
    source_files: tuple[RawFileInfo, ...]
    review_rows: tuple[ParticipantReviewRow, ...]
    manifest_sha256: str
    selected_path: Path | None = None


def _recording_record(
    project: "Project",
    recording_id: str,
) -> tuple[str | None, Mapping[str, Any] | None]:
    recordings = getattr(project, "recordings", {}) or {}
    if not isinstance(recordings, Mapping):
        return None, None
    key = recording_id.casefold()
    for raw_id, raw_entry in recordings.items():
        if str(raw_id).casefold() == key:
            return str(raw_id), raw_entry if isinstance(raw_entry, Mapping) else {}
    return None, None


def _participant_raw_file(project: "Project", entry: Mapping[str, Any] | None) -> Path | None:
    if not entry:
        return None
    raw_file_value = entry.get("raw_file")
    if not raw_file_value:
        return None
    raw_path = Path(raw_file_value)
    if raw_path.is_absolute():
        return raw_path
    return Path(getattr(project, "project_root", Path.cwd())) / raw_path


def _same_path(left: Path | None, right: Path) -> bool:
    if left is None:
        return False
    try:
        return left.resolve() == right.resolve()
    except (OSError, RuntimeError):
        return left == right


def _group_label(project: "Project", group_id: str | None) -> str:
    if not group_id:
        return "Single group"
    return project_group_context(project).group(group_id).label


def participant_review_rows(
    project: "Project",
    files: Sequence[RawFileInfo],
) -> list[ParticipantReviewRow]:
    recording_context = project_recording_context(project)
    if recording_context.is_repeated_session:
        return _recording_review_rows(project, files)

    rows: list[ParticipantReviewRow] = []
    for info in files:
        participant_id = info.subject_id.strip()
        if not participant_id:
            continue
        _participant_key, existing = participant_record(project, participant_id)
        existing_group = participant_group_id(existing)
        existing_raw_file = _participant_raw_file(project, existing)
        if existing is None:
            status = "New participant"
        elif info.group and existing_group != info.group:
            status = "Group assignment conflict"
        elif not _same_path(existing_raw_file, info.path):
            status = "Update raw file path"
        else:
            continue
        rows.append(
            ParticipantReviewRow(
                participant_id=participant_id,
                group_id=info.group,
                group_label=_group_label(project, info.group),
                raw_file=info.path,
                status=status,
                source_study_id=(existing or {}).get("source_study_id"),
                source_participant_id=(existing or {}).get("source_participant_id"),
                display_label=(existing or {}).get("display_label"),
            )
        )
    return rows


def _recording_review_rows(
    project: "Project",
    files: Sequence[RawFileInfo],
) -> list[ParticipantReviewRow]:
    rows: list[ParticipantReviewRow] = []
    for info in files:
        participant_id = info.subject_id.strip()
        recording_id = str(info.recording_id or "").strip()
        if not participant_id or not recording_id:
            continue
        participant_key, participant_entry = participant_record(
            project,
            participant_id,
        )
        existing_group = participant_group_id(participant_entry)
        recording_key, recording_entry = _recording_record(
            project,
            recording_id,
        )
        if participant_key is None:
            status = "New participant and recording"
        elif info.group and existing_group != info.group:
            status = "Stable group assignment conflict"
        elif recording_key is None:
            status = "New session recording"
        elif str(recording_entry.get("participant_id") or "").casefold() != (
            participant_id.casefold()
        ):
            status = "Recording participant conflict"
        elif str(recording_entry.get("session_id") or "").casefold() != str(
            info.session_id or ""
        ).casefold():
            status = "Recording session conflict"
        elif str(recording_entry.get("source_id") or "").casefold() != str(
            info.source_id or ""
        ).casefold():
            status = "Recording source conflict"
        elif not _same_path(
            _participant_raw_file(project, recording_entry),
            info.path,
        ):
            status = "Update recording raw file path"
        else:
            continue
        rows.append(
            ParticipantReviewRow(
                participant_id=participant_id,
                group_id=info.group,
                group_label=_group_label(project, info.group),
                raw_file=info.path,
                status=status,
                recording_id=recording_id,
                session_id=info.session_id,
                session_label=info.session_label,
                visit_index=info.visit_index,
                source_study_id=(participant_entry or {}).get("source_study_id"),
                source_participant_id=(participant_entry or {}).get("source_participant_id"),
                display_label=(participant_entry or {}).get("display_label"),
            )
        )
    return rows


def register_participants(project: "Project", files: Sequence[RawFileInfo]) -> bool:
    """
    Merge subject→group assignments from the given files into project.participants.

    Conflicting assignments hard-fail so no caller can silently preserve an
    ambiguous participant/group mapping.
    """
    if not files:
        return False
    if project_recording_context(project).is_repeated_session:
        return _update_project_recordings(project, files)

    participants: dict[str, dict[str, Any]] = {}
    if isinstance(getattr(project, "participants", None), dict):
        participants = dict(project.participants)

    changed = False
    for info in files:
        group = info.group
        participant_id = info.subject_id.strip()
        if not participant_id:
            continue
        existing_key, existing = participant_record(project, participant_id)
        participant_key = existing_key or participant_id
        existing_group = participant_group_id(existing)
        if group and existing_group and existing_group != group:
            raise ValueError(
                f"Participant '{participant_key}' is already assigned to group "
                f"'{existing_group}' and cannot be registered to '{group}'."
            )
        existing_entry = dict(existing or {})
        existing_entry.pop("group", None)
        updated_entry = dict(existing_entry)
        if group:
            updated_entry["group_id"] = group
        elif not getattr(project, "groups", {}) and "group_id" in updated_entry:
            updated_entry.pop("group_id", None)
        updated_entry["raw_file"] = info.path
        if updated_entry != existing_entry:
            participants[participant_key] = updated_entry
            changed = True

    if changed:
        logger.info(
            "participants_updated",
            extra={
                "project_root": str(getattr(project, "project_root", "")),
                "n_participants": len(participants),
            },
        )
        with staged_project_edit(project) as staged:
            staged.participants = participants
    return changed


def _case_insensitive_mapping_key(
    mapping: Mapping[str, object],
    requested: str,
) -> str | None:
    key = requested.casefold()
    for candidate in mapping:
        if str(candidate).casefold() == key:
            return str(candidate)
    return None


def _update_project_recordings(
    project: "Project",
    files: Sequence[RawFileInfo],
) -> bool:
    participants: dict[str, dict[str, Any]] = {
        str(key): dict(value) if isinstance(value, Mapping) else {}
        for key, value in (getattr(project, "participants", {}) or {}).items()
    }
    recordings: dict[str, dict[str, Any]] = {
        str(key): dict(value) if isinstance(value, Mapping) else {}
        for key, value in (getattr(project, "recordings", {}) or {}).items()
    }
    changed = False
    for info in files:
        participant_id = info.subject_id.strip()
        recording_id = str(info.recording_id or "").strip()
        session_id = str(info.session_id or "").strip()
        source_id = str(info.source_id or "").strip()
        if not participant_id or not recording_id or not session_id or not source_id:
            raise ValueError(
                f"Repeated-session raw file '{info.path}' is missing canonical "
                "participant, recording, session, or source identity."
            )

        participant_key = (
            _case_insensitive_mapping_key(participants, participant_id)
            or participant_id
        )
        participant_entry = dict(participants.get(participant_key, {}))
        existing_group = participant_group_id(participant_entry)
        if info.group and existing_group and existing_group != info.group:
            raise ValueError(
                f"Participant '{participant_key}' is already assigned to stable "
                f"group '{existing_group}' and cannot register recording "
                f"'{recording_id}' from group '{info.group}'."
            )
        updated_participant = dict(participant_entry)
        updated_participant.pop("group", None)
        updated_participant.pop("raw_file", None)
        if info.group:
            updated_participant["group_id"] = info.group
        if updated_participant != participant_entry:
            participants[participant_key] = updated_participant
            changed = True

        recording_key = (
            _case_insensitive_mapping_key(recordings, recording_id)
            or recording_id
        )
        existing_recording = dict(recordings.get(recording_key, {}))
        updated_recording: dict[str, Any] = {
            "participant_id": participant_key,
            "session_id": session_id,
            "source_id": source_id,
            "raw_file": info.path,
            "visit_index": int(info.visit_index or 0),
        }
        if updated_recording["visit_index"] < 1:
            raise ValueError(
                f"Recording '{recording_id}' requires a positive visit_index."
            )
        if info.days_from_baseline is not None:
            updated_recording["days_from_baseline"] = float(
                info.days_from_baseline
            )
        if updated_recording != existing_recording:
            recordings[recording_key] = updated_recording
            changed = True

    if not changed:
        return False
    if bool(getattr(project, "groups_locked", False)):
        raise ValueError(
            "Processed project recording assignments are locked. Restore the "
            "registered raw files or create a new repeated-session project."
        )
    logger.info(
        "recordings_updated",
        extra={
            "project_root": str(getattr(project, "project_root", "")),
            "n_participants": len(participants),
            "n_recordings": len(recordings),
        },
    )
    with staged_project_edit(project) as staged:
        staged.participants = participants
        staged.recordings = recordings
    return True


def prepare_raw_registration_review(
    project: "Project", *, selected_path: Path | None = None,
) -> RawRegistrationReview:
    """Stage additions from canonical input folders while preserving every lock.

    Only this review path permits discovering unregistered repeated recordings.
    Ordinary batch discovery and individual raw selection remain strict until
    the user confirms and the model durably appends the proposed identities.
    """
    manifest_path = Path(project.project_root) / "project.json"
    manifest_sha256 = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    context = project_recording_context(project)
    selected = Path(selected_path).resolve() if selected_path is not None else None
    if context.is_repeated_session:
        source_files = tuple(discover_repeated_recordings(
            project, context, allow_unregistered=True,
        ))
        validate_repeated_recording_sources_for_processing(project, source_files)
        files = tuple(info for info in source_files if selected is None or info.path == selected)
        if selected is not None and not files:
            raise ValueError("Selected BDF must be in a registered recording-source folder.")
    elif selected is not None:
        files = source_files = (raw_file_info_for_path(project, selected),)
    else:
        files = source_files = tuple(discover_raw_files(project))
    rows = tuple(participant_review_rows(project, files))
    if any(not row.status.startswith("New ") for row in rows):
        raise ValueError(
            "New-file registration cannot change existing participant, group, "
            "session or raw-file assignments. Resolve the conflicting file first."
        )
    if hashlib.sha256(manifest_path.read_bytes()).hexdigest() != manifest_sha256:
        raise ValueError("Project changed while discovering new files. Review the additions again.")
    return RawRegistrationReview(files, source_files, rows, manifest_sha256, selected)


def commit_raw_registration_review(
    project: "Project", review: RawRegistrationReview,
    *, trigger_map_assignments: Mapping[str, str] | None = None,
) -> list[RawFileInfo]:
    """Revalidate exactly what was confirmed, then atomically append membership."""
    if not review.review_rows:
        return list(review.files)
    manifest_path = Path(project.project_root) / "project.json"
    if hashlib.sha256(manifest_path.read_bytes()).hexdigest() != review.manifest_sha256:
        raise ValueError("Project changed after the review opened. Review the additions again.")
    refreshed = prepare_raw_registration_review(project, selected_path=review.selected_path)
    if refreshed != review:
        raise ValueError("Raw files or assignments changed after review. Review the additions again.")

    repeated = project_recording_context(project).is_repeated_session
    participants: dict[str, dict[str, Any]] = {}
    recordings: dict[str, dict[str, Any]] = {}
    new_paths = {row.raw_file for row in review.review_rows}
    new_infos = [info for info in review.files if info.path in new_paths]
    for info in new_infos:
        existing_key, existing = participant_record(project, info.subject_id)
        participant_id = existing_key or info.subject_id
        if existing is None:
            entry: dict[str, Any] = {"group_id": info.group} if info.group else {}
            if not repeated:
                entry["raw_file"] = info.path
            participants[participant_id] = entry
        if repeated:
            recordings[str(info.recording_id)] = {
                "participant_id": participant_id,
                "session_id": info.session_id,
                "source_id": info.source_id,
                "raw_file": info.path,
                "visit_index": info.visit_index,
            }

    from Main_App.processing.raw_registration_state import registration_tool_updates

    tool_updates = registration_tool_updates(
        project.project_root, [info.processing_id for info in new_infos],
    )
    project.append_registered_inputs(
        participants=participants,
        recordings=recordings,
        expected_manifest_sha256=review.manifest_sha256,
        tool_namespace_updates=tool_updates,
        trigger_map_assignments=trigger_map_assignments,
    )
    logger.info(
        "raw_recordings_registered",
        extra={"project_root": str(project.project_root), "added_files": len(new_infos)},
    )
    return [raw_file_info_for_path(project, info.path) for info in review.files]
