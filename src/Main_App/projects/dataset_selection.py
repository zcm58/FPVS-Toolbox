"""Apply the saved Studio roster and project QC exclusions to discovered workbooks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .dataset_paths import DatasetIndexError
from .grouping import ParticipantInfo
from .preprocessing_settings import (
    normalize_manual_excluded_participant_conditions,
    normalize_manual_excluded_recording_conditions,
    normalize_manual_excluded_recordings,
)
from .recordings import RecordingInfo, RecordingSourceInfo, SessionInfo

if TYPE_CHECKING:
    from .dataset_index import WorkbookRecord


@dataclass(frozen=True, slots=True)
class DatasetCohort:
    recording_ids: set[str] | None
    participants: dict[str, ParticipantInfo]
    sessions: dict[str, SessionInfo]
    sources: dict[str, RecordingSourceInfo]
    recordings: dict[str, RecordingInfo]


def matched_cohort(
    manifest: Mapping[str, Any] | None,
    participants: dict[str, ParticipantInfo],
    sessions: dict[str, SessionInfo],
    sources: dict[str, RecordingSourceInfo],
    recordings: dict[str, RecordingInfo],
) -> DatasetCohort:
    from .studio_cohort import selected_recording_ids

    selected = selected_recording_ids(manifest)
    if selected is not None:
        recordings = {key: item for key, item in recordings.items() if key in selected}
        people = {item.participant_id for item in recordings.values()}
        visits = {item.session_id for item in recordings.values()}
        source_ids = {item.source_id for item in recordings.values()}
        participants = {key: item for key, item in participants.items() if key in people}
        sessions = {key: item for key, item in sessions.items() if key in visits}
        sources = {key: item for key, item in sources.items() if key in source_ids}
    return DatasetCohort(selected, participants, sessions, sources, recordings)


@dataclass(frozen=True, slots=True)
class WorkbookExclusions:
    participant_conditions: set[tuple[str, str]]
    recordings: set[str]
    recording_conditions: set[tuple[str, str]]

    @classmethod
    def from_manifest(cls, manifest: Mapping[str, Any] | None, project_root: Path) -> WorkbookExclusions:
        preprocessing = (manifest or {}).get("preprocessing")
        if not isinstance(preprocessing, Mapping):
            return cls(set(), set(), set())
        aliases = (
            "manual_excluded_participant_conditions",
            "excluded_participant_conditions",
            "participant_condition_exclusions",
        )
        key = next((alias for alias in aliases if alias in preprocessing), aliases[0])
        try:
            participants = normalize_manual_excluded_participant_conditions(preprocessing.get(key))
        except ValueError as exc:
            raise DatasetIndexError(
                f"Invalid project.json preprocessing setting '{key}' for {project_root}: {exc}"
            ) from exc
        try:
            recordings = normalize_manual_excluded_recordings(preprocessing.get("manual_excluded_recordings"))
            conditions = normalize_manual_excluded_recording_conditions(
                preprocessing.get("manual_excluded_recording_conditions")
            )
        except ValueError as exc:
            raise DatasetIndexError(
                f"Invalid recording-scoped preprocessing exclusion in project.json for {project_root}: {exc}"
            ) from exc
        return cls(
            {(pid.casefold(), name.casefold()) for pid, names in participants.items() for name in names},
            {recording.casefold() for recording in recordings},
            {(rid.casefold(), name.casefold()) for rid, names in conditions.items() for name in names},
        )

    def reason(self, record: WorkbookRecord) -> tuple[str, str] | None:
        condition = record.condition.casefold()
        recording = record.recording_id.casefold() if record.recording_id is not None else None
        if (record.participant_id.casefold(), condition) in self.participant_conditions:
            return (
                "excluded_participant_condition",
                f"Excluded {record.participant_id} / {record.condition} from "
                "downstream workbook analyses by project QC decision.",
            )
        if recording is None:
            return None
        if recording in self.recordings:
            return (
                "excluded_recording",
                f"Excluded recording {record.recording_id} from downstream "
                "workbook analyses by project QC decision.",
            )
        if (recording, condition) in self.recording_conditions:
            return (
                "excluded_recording_condition",
                f"Excluded {record.recording_id} / {record.condition} from "
                "downstream workbook analyses by project QC decision.",
            )
        return None
