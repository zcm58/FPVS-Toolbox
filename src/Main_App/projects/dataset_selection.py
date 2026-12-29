"""Apply the saved Studio roster and project QC exclusions to discovered workbooks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .dataset_paths import DatasetIndexError
from .grouping import ParticipantInfo
from .preprocessing_settings import normalize_preprocessing_exclusions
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
    participants: set[str]
    participant_conditions: set[tuple[str, str]]
    recordings: set[str]
    recording_conditions: set[tuple[str, str]]

    @classmethod
    def from_manifest(cls, manifest: Mapping[str, Any] | None, project_root: Path) -> WorkbookExclusions:
        preprocessing = (manifest or {}).get("preprocessing")
        try:
            exclusions = normalize_preprocessing_exclusions(
                preprocessing if isinstance(preprocessing, Mapping) else {}
            )
        except ValueError as exc:
            raise DatasetIndexError(f"Invalid project.json preprocessing for {project_root}: {exc}") from exc
        participants = exclusions["manual_excluded_participant_conditions"]
        conditions = exclusions["manual_excluded_recording_conditions"]
        return cls(
            {pid.casefold() for pid in exclusions["manual_excluded_participants"]},
            {(pid.casefold(), name.casefold()) for pid, names in participants.items() for name in names},
            {rid.casefold() for rid in exclusions["manual_excluded_recordings"]},
            {(rid.casefold(), name.casefold()) for rid, names in conditions.items() for name in names},
        )

    def reason(self, record: WorkbookRecord) -> tuple[str, str] | None:
        return self.reason_for(record.participant_id, record.recording_id, record.condition)

    def reason_for(
        self, participant_id: str, recording_id: str | None, label: str,
    ) -> tuple[str, str] | None:
        condition = label.casefold()
        participant = participant_id.casefold()
        identity = recording_id or participant_id
        recording = identity.casefold()
        if participant in self.participants:
            code, reason = "excluded_participant", f"participant {participant_id}"
        elif (participant, condition) in self.participant_conditions:
            code, reason = "excluded_participant_condition", f"{participant_id} / {label}"
        elif recording in self.recordings:
            code, reason = "excluded_recording", f"recording {identity}"
        elif (recording, condition) in self.recording_conditions:
            code, reason = "excluded_recording_condition", f"{identity} / {label}"
        else:
            return None
        return code, f"Excluded {reason} from downstream workbook analyses by project QC decision."
