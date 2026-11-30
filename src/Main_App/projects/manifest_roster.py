"""Normalize and serialize group membership and repeated-session recording assignments."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping

from .grouping import normalize_project_groups, normalize_project_participants
from .raw_identity import normalize_source_studies, validate_source_participants
from .recordings import (
    normalize_project_recording_sources, normalize_project_recordings, normalize_project_sessions,
)

if TYPE_CHECKING:
    from .project import Project

PROJECT_SCHEMA_VERSION = "2.1.0"
REPEATED_SESSION_PROJECT_SCHEMA_VERSION = "2.2.0"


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
    except (OSError, RuntimeError, ValueError):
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


@dataclass(frozen=True, slots=True)
class PreparedRoster:
    groups: dict
    participants: dict
    sessions: dict
    recording_sources: dict
    recordings: dict

    def publish(self, project: Project, manifest: dict) -> None:
        """Install normalized identities and lock baselines after the manifest commits."""
        project.groups = self.groups
        project.participants = self.participants
        project.sessions = self.sessions
        project.recording_sources = self.recording_sources
        project.recordings = self.recordings
        project._groups_lock_fingerprint = manifest.get("groups_lock_fingerprint")
        project._recordings_lock_fingerprint = manifest.get("recordings_lock_fingerprint")


def prepare_manifest_roster(project: Project, data: dict, current_input: Path) -> PreparedRoster:
    """Populate a detached manifest, leaving the open project untouched during validation."""
    if project.groups_locked:
        data["groups_locked"] = True
        if getattr(project, "groups_locked_at", None):
            data["groups_locked_at"] = str(project.groups_locked_at)
    else:
        data.pop("groups_locked", None)
        data.pop("groups_locked_at", None)
        data.pop("groups_lock_fingerprint", None)

    # Groups metadata persisted with stable relative paths when possible
    groups_out: dict[str, dict[str, Any]] = {}
    groups_live = getattr(project, "groups", {}) or {}
    normalized_groups, group_aliases = normalize_project_groups(
        project.project_root,
        groups_live,
    )
    if project.groups_locked:
        current_group_fingerprint = _group_lock_fingerprint(normalized_groups)
        locked_fingerprint = project._groups_lock_fingerprint
        if (
            locked_fingerprint is not None
            and locked_fingerprint != current_group_fingerprint
        ):
            raise ValueError(
                "Locked project group definitions cannot be changed. Restore "
                "the registered group layout or create a new project."
            )
        data["groups_lock_fingerprint"] = current_group_fingerprint
    for group_id, info in normalized_groups.items():
        group_out: dict[str, Any] = {
            "label": str(info["label"]),
            "folder_name": str(info["folder_name"]),
            "raw_input_folder": _relativize(
                project.project_root,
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
        data["input_folder"] = _relativize(project.project_root, current_input)

    # Participants metadata
    participants_out: dict[str, dict[str, Any]] = {}
    participants_live = getattr(project, "participants", {}) or {}
    normalized_participants = normalize_project_participants(
        project.project_root,
        participants_live,
        normalized_groups,
        group_aliases,
    )
    normalized_studies = normalize_source_studies(getattr(project, "source_studies", {}))
    validate_source_participants(normalized_participants, normalized_studies)
    if normalized_studies:
        data["source_studies"] = normalized_studies
    else:
        data.pop("source_studies", None)
    for participant_id, info in normalized_participants.items():
        participant_out: dict[str, Any] = {}
        for key in ("source_study_id", "source_participant_id", "display_label"):
            if key in info:
                participant_out[key] = info[key]
        if info.get("group_id"):
            participant_out["group_id"] = str(info["group_id"])
        if info.get("raw_file"):
            participant_out["raw_file"] = _relativize(
                project.project_root,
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
        getattr(project, "sessions", {}) or {}
    )
    normalized_sources = normalize_project_recording_sources(
        project.project_root,
        getattr(project, "recording_sources", {}) or {},
        normalized_groups,
        normalized_sessions,
    )
    normalized_recordings = normalize_project_recordings(
        project.project_root,
        getattr(project, "recordings", {}) or {},
        normalized_groups,
        normalized_participants,
        normalized_sessions,
        normalized_sources,
    )
    has_recording_metadata = bool(
        normalized_sessions or normalized_sources or normalized_recordings
    )
    if project.groups_locked:
        current_recordings_fingerprint = _recordings_lock_fingerprint(
            normalized_sessions, normalized_sources, normalized_recordings,
        )
        locked_fingerprint = project._recordings_lock_fingerprint
        if locked_fingerprint is not None and locked_fingerprint != current_recordings_fingerprint:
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
                    project.project_root,
                    Path(info["raw_input_folder"]),
                ),
            }
            for source_id, info in normalized_sources.items()
        }
        recordings_out: dict[str, dict[str, Any]] = {}
        for recording_id, info in normalized_recordings.items():
            recording_out: dict[str, Any] = {
                "participant_id": str(info["participant_id"]),
                "session_id": str(info["session_id"]),
                "source_id": str(info["source_id"]),
                "raw_file": _relativize(
                    project.project_root,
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

        if project.groups_locked:
            data["recordings_lock_fingerprint"] = current_recordings_fingerprint
        else:
            data.pop("recordings_lock_fingerprint", None)
    else:
        data["schema_version"] = PROJECT_SCHEMA_VERSION
        data.pop("sessions", None)
        data.pop("recording_sources", None)
        data.pop("recordings", None)
        data.pop("recordings_lock_fingerprint", None)
    return PreparedRoster(
        normalized_groups, normalized_participants, normalized_sessions, normalized_sources, normalized_recordings,
    )
