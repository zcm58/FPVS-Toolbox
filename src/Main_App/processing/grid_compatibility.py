"""Cohort grid decisions shared by crop preflight and processed FullFFT review."""

from __future__ import annotations

from collections import Counter
from typing import Mapping, Protocol, Sequence


class _GridObservation(Protocol):
    already_excluded: bool
    issue: str | None
    oddball_cycles: int | None

    @property
    def participant_pair_key(self) -> tuple[str, str]: ...

    @property
    def recording_pair_key(self) -> tuple[str, str] | None: ...


def excluded_condition_keys(exclusions: Mapping[str, Sequence[str]]) -> set[tuple[str, str]]:
    return {
        (str(identity).strip().casefold(), str(condition).strip().casefold())
        for identity, conditions in exclusions.items()
        for condition in conditions
        if str(identity).strip() and str(condition).strip()
    }


def strict_majority_cycles(observations: Sequence[_GridObservation]) -> tuple[int | None, int, int]:
    cycles = [
        int(row.oddball_cycles) for row in observations
        if not row.already_excluded and row.issue is None and row.oddball_cycles is not None
    ]
    total = len(cycles)
    if total < 2:
        return None, 0, total
    reference, support = Counter(cycles).most_common(1)[0]
    return (reference if support * 2 > total else None), support, total


def unresolved_grid_conflict(reference: int | None, observations: Sequence[_GridObservation]) -> bool:
    return reference is None and len({
        row.oddball_cycles for row in observations
        if not row.already_excluded and row.issue is None and row.oddball_cycles is not None
    }) > 1


def compatible_with_exclusions(
    observations: Sequence[_GridObservation],
    exclusions: Mapping[str, Sequence[str]],
    recording_exclusions: Mapping[str, Sequence[str]] | None,
    *,
    skip_already_excluded: bool,
) -> bool:
    participant_keys = excluded_condition_keys(exclusions)
    recording_keys = excluded_condition_keys(recording_exclusions or {})
    cycles = set()
    for row in observations:
        if skip_already_excluded and row.already_excluded:
            continue
        if row.participant_pair_key in participant_keys or row.recording_pair_key in recording_keys:
            continue
        if row.issue is not None:
            return False
        if row.oddball_cycles is not None:
            cycles.add(row.oddball_cycles)
    return len(cycles) == 1
