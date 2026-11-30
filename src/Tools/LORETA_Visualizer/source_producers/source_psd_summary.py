"""Shared cohort and validation-report assembly for project source-PSD exports."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Protocol, TypeVar

import numpy as np

from .hauk_source_psd import (
    DEFAULT_HAUK_SOURCE_PSD_NOISE_OFFSETS, DEFAULT_HAUK_SOURCE_PSD_REQUIRED_NOISE_BIN_COUNT,
    DEFAULT_HAUK_SOURCE_PSD_RETAINED_NOISE_BIN_COUNT,
)
from .project_source_psd_inputs import (
    ProjectHaukSourcePsdInputPlan, SOURCE_PARTICIPANT_ELIGIBILITY_POLICY, SOURCE_SAMPLE_COUNT_SELECTION_POLICY,
)
from .project_time_domain_inputs import ProjectTimeDomainInputSet


class ParticipantRow(Protocol):
    participant_id: str


class GroupCondition(Protocol):
    label: str
    participant_values: Sequence[ParticipantRow]


_Condition = TypeVar("_Condition")


@dataclass(frozen=True)
class _ValidationBinPlan:
    frequency_resolution_hz: float
    noise_window_bins: int = 10
    excluded_offsets: tuple[int, ...] = (-1, 0, 1)
    candidate_noise_offsets: tuple[int, ...] = DEFAULT_HAUK_SOURCE_PSD_NOISE_OFFSETS
    min_noise_bins: int = DEFAULT_HAUK_SOURCE_PSD_REQUIRED_NOISE_BIN_COUNT
    required_candidate_noise_bin_count: int = DEFAULT_HAUK_SOURCE_PSD_REQUIRED_NOISE_BIN_COUNT
    retained_noise_bin_count_after_extreme_drop: int = DEFAULT_HAUK_SOURCE_PSD_RETAINED_NOISE_BIN_COUNT


@dataclass(frozen=True)
class _ValidationConditionSummary:
    condition: str
    input_file_count: int
    workbook_count: int
    included_subject_count: int
    included_subjects: tuple[str, ...]
    flagged_subjects: tuple[str, ...]


@dataclass(frozen=True)
class _ValidationReportInputs:
    project_root: Path
    selected_harmonics_hz: tuple[float, ...]
    conditions: tuple[GroupCondition, ...]
    excluded_subjects: tuple[str, ...]
    flagged_subjects: tuple[str, ...]
    source_ineligible_participants: tuple[Mapping[str, Any], ...]
    source_condition_omissions: tuple[Mapping[str, Any], ...]
    diagnostics: tuple[str, ...]
    bin_plan: _ValidationBinPlan
    participant_eligibility_policy: str = SOURCE_PARTICIPANT_ELIGIBILITY_POLICY
    sheet_name: str = "source-ready signed time-domain FIF"
    summaries: tuple[_ValidationConditionSummary, ...] = ()


def array_sha256(values: Any) -> str:
    array = np.ascontiguousarray(np.asarray(values))
    descriptor = json.dumps(
        {"dtype": array.dtype.str, "shape": list(array.shape)},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(descriptor)
    digest.update(array.tobytes(order="C"))
    return digest.hexdigest()


def precomputed_conditions(
    plan: ProjectHaukSourcePsdInputPlan,
    rows_by_condition: Mapping[str, Sequence[ParticipantRow]],
    *,
    make_condition: Callable[..., _Condition],
    source_name: str,
    error: type[RuntimeError],
) -> tuple[_Condition, ...]:
    """Build summaries in exact planned participant, group and condition order."""
    result = []
    for condition in plan.conditions:
        rows = tuple(rows_by_condition.get(condition.condition_id, ()))
        expected = tuple(plan.participants_by_condition.get(condition.condition_id, ()))
        if len(rows) != len(expected):
            raise error(
                f"{source_name} participant set for {condition.label} is incomplete: "
                f"{len(rows)} of {len(expected)} planned maps."
            )
        if tuple(row.participant_id for row in rows) != expected:
            raise error(
                f"{source_name} participant order for {condition.label} does not match the condition-specific ledger plan."
            )
        if not rows:
            continue
        if plan.split_group_summaries:
            by_participant = {row.participant_id: row for row in rows}
            groups = (
                (group, tuple(by_participant[pid] for pid in group.participants if pid in by_participant))
                for group in plan.groups
            )
        else:
            groups = ((plan.groups[0] if len(plan.groups) == 1 else None, rows),)

        for group, participants in groups:
            if not participants:
                continue
            split = plan.split_group_summaries
            participant_ids = [row.participant_id for row in participants]
            result.append(make_condition(
                condition_id=f"{group.group_id}_{condition.condition_id}" if split else condition.condition_id,
                label=f"{group.label} - {condition.label}" if split else condition.label,
                participant_values=participants,
                metadata={
                    "source_input": "signed_time_domain_derivative",
                    "processing_fingerprint": plan.processing_fingerprint,
                    "canonical_condition_id": condition.condition_id,
                    "canonical_condition_label": condition.label,
                    "group_split_applied": split,
                    "group_id": None if group is None else group.group_id,
                    "group_label": None if group is None else group.label,
                    "group_folder": None if group is None else group.folder,
                    "participant_ids": participant_ids,
                    "participant_group_ids": {pid: plan.group_id_by_participant.get(pid) for pid in participant_ids},
                    "participant_group_folders": {pid: plan.group_folder_by_participant.get(pid) for pid in participant_ids},
                },
            ))
    return tuple(result)


def validation_report_inputs(
    root: Path,
    selected_harmonics_hz: tuple[float, ...],
    prepared_conditions: tuple[GroupCondition, ...],
    input_plan: ProjectHaukSourcePsdInputPlan,
    project_inputs: ProjectTimeDomainInputSet,
    sampling_omission_count: int,
    extra_diagnostics: tuple[str, ...],
) -> _ValidationReportInputs:
    """Describe the exact cohorts, frequency grid and omissions used by the producer."""
    return _ValidationReportInputs(
        project_root=root,
        selected_harmonics_hz=selected_harmonics_hz,
        conditions=prepared_conditions,
        excluded_subjects=input_plan.participant_selection.excluded_subjects,
        flagged_subjects=input_plan.participant_selection.flagged_subjects,
        source_ineligible_participants=tuple(item.to_metadata() for item in input_plan.source_ineligible_participants),
        source_condition_omissions=tuple(item.to_metadata() for item in input_plan.source_condition_omissions),
        diagnostics=(
            f"validated_time_domain_derivatives={len(project_inputs.records)}",
            f"included_participants={len(input_plan.participants)}",
            f"source_ineligible_participants={len(input_plan.source_ineligible_participants)}",
            f"source_condition_omissions={len(input_plan.source_condition_omissions)}",
            "source_sample_count_selection_policy="
            + SOURCE_SAMPLE_COUNT_SELECTION_POLICY,
            f"source_sample_count_n_times={project_inputs.n_times}",
            f"source_sample_count_omissions={sampling_omission_count}",
            f"prepared_group_conditions={len(prepared_conditions)}",
            *extra_diagnostics,
        ),
        bin_plan=_ValidationBinPlan(
            frequency_resolution_hz=project_inputs.frequency_resolution_hz,
        ),
        summaries=tuple(
            _ValidationConditionSummary(
                condition=condition.label,
                input_file_count=len(condition.participant_values),
                workbook_count=0,
                included_subject_count=len(condition.participant_values),
                included_subjects=tuple(row.participant_id for row in condition.participant_values),
                flagged_subjects=tuple(
                    row.participant_id
                    for row in condition.participant_values
                    if row.participant_id in input_plan.participant_selection.flagged_subjects
                ),
            )
            for condition in prepared_conditions
        ),
    )
