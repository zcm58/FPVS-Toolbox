"""QC-20 reconciliation of expected cells with current atomic export receipts."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from Main_App.io.result_manifest import result_artifact_identity as _artifact_identity
from Main_App.processing.marker_integrity import marker_integer
from Main_App.processing.expected_processing_ledger import (
    EXPECTED_CELL_ACTION_EXCLUDE_CONDITION,
    EXPECTED_CELL_ACTION_EXCLUDE_RECORDING,
    EXPECTED_CELL_ACTION_PROCESS,
    EXPECTED_PLANNING_STATE_PLANNED,
    EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY,
    ExpectedRecordingConditionPlan,
)


if TYPE_CHECKING:
    from Main_App.projects import ProjectDatasetIndex


RECORDING_CONDITION_OUTCOME_VERSION = "recording_condition_outcome_v1"
RECORDING_CONDITION_OUTCOME_LEDGER_KEY = "recording_condition_outcomes"
CELL_READY = "ready"
CELL_PARTIALLY_RETAINED = "partially_retained"
CELL_EXCLUDED = "excluded"
CELL_UNAVAILABLE = "unavailable"
CELL_BLOCKED = "blocked"
_CELL_STATES = frozenset(
    {
        CELL_READY,
        CELL_PARTIALLY_RETAINED,
        CELL_EXCLUDED,
        CELL_UNAVAILABLE,
        CELL_BLOCKED,
    }
)


class RecordingConditionOutcomeError(ValueError):
    """Raised when a QC-20 outcome or readiness assertion is invalid."""


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _fingerprint(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _receipt_is_current(value: Mapping[str, Any]) -> bool:
    raw_fingerprint = str(value.get("fingerprint") or "")
    canonical = dict(value)
    canonical.pop("fingerprint", None)
    try:
        return bool(raw_fingerprint) and raw_fingerprint == _fingerprint(canonical)
    except (TypeError, ValueError):
        return False


def _integrity_receipt_is_current(value: Mapping[str, Any]) -> bool:
    raw_fingerprint = str(value.get("fingerprint") or "")
    canonical = dict(value)
    canonical.pop("fingerprint", None)
    try:
        return (
            value.get("status") == "passed"
            and bool(raw_fingerprint)
            and raw_fingerprint == _fingerprint(canonical)
        )
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True, slots=True)
class RecordingConditionCellOutcome:
    """Current outcome for one canonical expected recording-condition cell."""

    cell_id: str
    processing_id: str
    participant_id: str
    group_id: str | None
    condition_label: str
    condition_code: int
    status: str
    reason_codes: tuple[str, ...]
    planned_occurrence_count: int
    retained_occurrence_count: int
    excluded_occurrence_count: int
    unavailable_occurrence_count: int
    failed_or_unresolved_occurrence_count: int
    contributor_count: int
    expected_cell_fingerprint: str
    export_receipt: Mapping[str, Any] | None

    def __post_init__(self) -> None:
        if self.status not in _CELL_STATES:
            raise RecordingConditionOutcomeError(
                f"Unsupported recording-condition state {self.status!r}."
            )
        counts = (
            self.planned_occurrence_count,
            self.retained_occurrence_count,
            self.excluded_occurrence_count,
            self.unavailable_occurrence_count,
            self.failed_or_unresolved_occurrence_count,
            self.contributor_count,
        )
        if any(value < 0 for value in counts):
            raise RecordingConditionOutcomeError("QC-20 counts cannot be negative.")
        if (
            self.retained_occurrence_count
            + self.excluded_occurrence_count
            + self.unavailable_occurrence_count
            + self.failed_or_unresolved_occurrence_count
            != self.planned_occurrence_count
        ):
            raise RecordingConditionOutcomeError(
                "Occurrence outcomes do not account for the complete expected cell."
            )
        if self.status in {CELL_READY, CELL_PARTIALLY_RETAINED}:
            if self.export_receipt is None or self.contributor_count != 1:
                raise RecordingConditionOutcomeError(
                    "A contributing QC-20 cell requires one validated workbook receipt."
                )
        elif self.contributor_count:
            raise RecordingConditionOutcomeError(
                "A noncontributing QC-20 cell cannot claim a contributor."
            )

    def canonical_payload(self) -> dict[str, object]:
        return {
            "version": RECORDING_CONDITION_OUTCOME_VERSION,
            "cell_id": self.cell_id,
            "processing_id": self.processing_id,
            "participant_id": self.participant_id,
            "group_id": self.group_id,
            "condition_label": self.condition_label,
            "condition_code": self.condition_code,
            "status": self.status,
            "reason_codes": list(self.reason_codes),
            "planned_occurrence_count": self.planned_occurrence_count,
            "retained_occurrence_count": self.retained_occurrence_count,
            "excluded_occurrence_count": self.excluded_occurrence_count,
            "unavailable_occurrence_count": self.unavailable_occurrence_count,
            "failed_or_unresolved_occurrence_count": (
                self.failed_or_unresolved_occurrence_count
            ),
            "contributor_count": self.contributor_count,
            "expected_cell_fingerprint": self.expected_cell_fingerprint,
            "export_receipt": (
                dict(self.export_receipt)
                if self.export_receipt is not None
                else None
            ),
        }

    @property
    def fingerprint(self) -> str:
        return _fingerprint(self.canonical_payload())

    def to_payload(self) -> dict[str, object]:
        payload = self.canonical_payload()
        payload["fingerprint"] = _fingerprint(payload)
        return payload

    @classmethod
    def from_payload(
        cls,
        value: Mapping[str, Any],
    ) -> "RecordingConditionCellOutcome":
        if value.get("version") != RECORDING_CONDITION_OUTCOME_VERSION:
            raise RecordingConditionOutcomeError(
                "Recording-condition cell outcome version is stale."
            )
        raw_reasons = value.get("reason_codes")
        raw_receipt = value.get("export_receipt")
        if not isinstance(raw_reasons, Sequence) or isinstance(
            raw_reasons,
            (str, bytes),
        ):
            raise RecordingConditionOutcomeError(
                "Recording-condition reason codes must be a list."
            )
        if raw_receipt is not None and not isinstance(raw_receipt, Mapping):
            raise RecordingConditionOutcomeError(
                "Recording-condition export receipt must be an object."
            )

        def integer(field: str) -> int:
            return marker_integer(value[field], field)

        try:
            result = cls(
                cell_id=str(value["cell_id"]),
                processing_id=str(value["processing_id"]),
                participant_id=str(value["participant_id"]),
                group_id=(
                    str(value["group_id"])
                    if value.get("group_id") is not None
                    else None
                ),
                condition_label=str(value["condition_label"]),
                condition_code=integer("condition_code"),
                status=str(value["status"]),
                reason_codes=tuple(str(item) for item in raw_reasons),
                planned_occurrence_count=integer("planned_occurrence_count"),
                retained_occurrence_count=integer("retained_occurrence_count"),
                excluded_occurrence_count=integer("excluded_occurrence_count"),
                unavailable_occurrence_count=integer("unavailable_occurrence_count"),
                failed_or_unresolved_occurrence_count=integer("failed_or_unresolved_occurrence_count"),
                contributor_count=integer("contributor_count"),
                expected_cell_fingerprint=str(
                    value["expected_cell_fingerprint"]
                ),
                export_receipt=(
                    dict(raw_receipt)
                    if isinstance(raw_receipt, Mapping)
                    else None
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RecordingConditionOutcomeError(
                "Recording-condition cell outcome is malformed."
            ) from exc
        if str(value.get("fingerprint") or "") != result.fingerprint:
            raise RecordingConditionOutcomeError(
                "Recording-condition cell outcome fingerprint is stale."
            )
        return result


@dataclass(frozen=True, slots=True)
class RecordingConditionOutcomeLedger:
    """One complete expected-plan reconciliation and its readiness state."""

    expected_plan_run_id: str
    expected_plan_fingerprint: str
    cells: tuple[RecordingConditionCellOutcome, ...]
    method_version: str = RECORDING_CONDITION_OUTCOME_VERSION

    @property
    def status_counts(self) -> dict[str, int]:
        counts = Counter(cell.status for cell in self.cells)
        return {status: int(counts.get(status, 0)) for status in sorted(_CELL_STATES)}

    @property
    def is_pre_review_ready(self) -> bool:
        return bool(self.cells) and not any(
            cell.status == CELL_BLOCKED for cell in self.cells
        )

    def canonical_payload(self) -> dict[str, object]:
        return {
            "version": self.method_version,
            "expected_plan_run_id": self.expected_plan_run_id,
            "expected_plan_fingerprint": self.expected_plan_fingerprint,
            "is_pre_review_ready": self.is_pre_review_ready,
            "status_counts": self.status_counts,
            "cells": [cell.to_payload() for cell in self.cells],
        }

    @property
    def fingerprint(self) -> str:
        return _fingerprint(self.canonical_payload())

    def to_payload(self) -> dict[str, object]:
        payload = self.canonical_payload()
        payload["fingerprint"] = _fingerprint(payload)
        return payload

    @classmethod
    def from_payload(
        cls,
        value: Mapping[str, Any],
    ) -> "RecordingConditionOutcomeLedger":
        if value.get("version") != RECORDING_CONDITION_OUTCOME_VERSION:
            raise RecordingConditionOutcomeError(
                "Recording-condition outcome ledger version is stale."
            )
        if value.get("reconciliation_status", "complete") != "complete":
            raise RecordingConditionOutcomeError(
                str(value.get("reason") or "Recording-condition reconciliation is blocked.")
            )
        raw_cells = value.get("cells")
        if not isinstance(raw_cells, Sequence) or isinstance(
            raw_cells,
            (str, bytes),
        ):
            raise RecordingConditionOutcomeError(
                "Recording-condition outcome cells must be a list."
            )
        try:
            result = cls(
                expected_plan_run_id=str(value["expected_plan_run_id"]),
                expected_plan_fingerprint=str(value["expected_plan_fingerprint"]),
                cells=tuple(
                    RecordingConditionCellOutcome.from_payload(item)
                    for item in raw_cells
                    if isinstance(item, Mapping)
                ),
                method_version=str(value["version"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RecordingConditionOutcomeError(
                "Recording-condition outcome ledger is malformed."
            ) from exc
        if len(result.cells) != len(raw_cells):
            raise RecordingConditionOutcomeError(
                "Recording-condition outcome cell is malformed."
            )
        if value.get("status_counts") != result.status_counts:
            raise RecordingConditionOutcomeError(
                "Recording-condition outcome counts are stale."
            )
        if value.get("is_pre_review_ready") is not result.is_pre_review_ready:
            raise RecordingConditionOutcomeError(
                "Recording-condition readiness status is stale."
            )
        if str(value.get("fingerprint") or "") != result.fingerprint:
            raise RecordingConditionOutcomeError(
                "Recording-condition outcome ledger fingerprint is stale."
            )
        return result


def _blocked_cell(
    *,
    recording: object,
    cell: object,
    reasons: Sequence[str],
    receipt: Mapping[str, Any] | None = None,
) -> RecordingConditionCellOutcome:
    planned = int(getattr(cell, "planned_occurrence_count"))
    excluded = int(getattr(cell, "planned_excluded_occurrence_count"))
    unresolved = planned - excluded
    return RecordingConditionCellOutcome(
        cell_id=str(getattr(cell, "cell_id")),
        processing_id=str(getattr(recording, "processing_id")),
        participant_id=str(getattr(recording, "participant_id")),
        group_id=getattr(recording, "group_id"),
        condition_label=str(getattr(cell, "condition_label")),
        condition_code=int(getattr(cell, "condition_code")),
        status=CELL_BLOCKED,
        reason_codes=tuple(dict.fromkeys(str(reason) for reason in reasons)),
        planned_occurrence_count=planned,
        retained_occurrence_count=0,
        excluded_occurrence_count=excluded,
        unavailable_occurrence_count=0,
        failed_or_unresolved_occurrence_count=unresolved,
        contributor_count=0,
        expected_cell_fingerprint=str(getattr(cell, "fingerprint")),
        export_receipt=receipt,
    )


def _export_identity_problems(
    *,
    plan: ExpectedRecordingConditionPlan,
    recording: object,
    cell: object,
    receipt: Mapping[str, Any],
) -> list[str]:
    reasons: list[str] = []
    if not _receipt_is_current(receipt):
        reasons.append("export_receipt_fingerprint_mismatch")
    if receipt.get("version") != "recording_condition_export_receipt_v1":
        reasons.append("export_receipt_version_mismatch")
    recording_id = str(getattr(recording, "processing_id"))
    condition = str(getattr(cell, "condition_label"))
    retained = getattr(plan, "retained_export_fingerprints", {}).get(recording_id, {}).get(condition)
    expected_identity = {
        "processing_fingerprint_version": plan.processing_fingerprint_version,
        "recording_id": recording_id,
        "condition_label": condition,
        "protocol_fingerprint": plan.protocol_fingerprint,
    }
    # A carried export keeps its producing run and project settings fingerprint.
    # The new plan pins that entire, previously reconciled receipt for this cell.
    if not retained or receipt.get("fingerprint") != retained:
        expected_identity.update(run_id=plan.run_id, processing_fingerprint=plan.processing_fingerprint)
    elif not receipt.get("run_id") or not receipt.get("processing_fingerprint"):
        reasons.append("retained_export_origin_missing")
    if getattr(cell, "canonical_condition_id", None) is not None:
        expected_identity.update({
            "canonical_condition_id": cell.canonical_condition_id,
            "trigger_map_fingerprint": cell.trigger_map_fingerprint,
            "source_onset_code": cell.condition_code,
        })
    for key, expected in expected_identity.items():
        if str(receipt.get(key) or "") != str(expected):
            reasons.append(f"{key}_mismatch")
    return reasons


def _validate_written_receipt(
    *,
    plan: ExpectedRecordingConditionPlan,
    recording: object,
    cell: object,
    receipt: Mapping[str, Any],
    validate_artifacts: bool = True,
) -> tuple[str, ...]:
    reasons = _export_identity_problems(plan=plan, recording=recording, cell=cell, receipt=receipt)
    from Main_App.io.hardware_identity import geometry_matches_configuration

    if not geometry_matches_configuration(receipt.get("geometry"), plan.geometry_identity):
        reasons.append("geometry_identity_mismatch")

    expected_path = Path(str(getattr(cell, "expected_workbook"))).resolve()
    if str(receipt.get("path") or "") != str(expected_path):
        reasons.append("workbook_path_mismatch")
    workbook_write = receipt.get("workbook_write")
    if not isinstance(workbook_write, Mapping):
        reasons.append("workbook_write_receipt_missing")
    else:
        if workbook_write.get("version") != "workbook_write_receipt_v1":
            reasons.append("workbook_write_receipt_version_mismatch")
        if workbook_write.get("status") != "written":
            reasons.append("workbook_not_written")
        schema = workbook_write.get("schema_validation")
        if not isinstance(schema, Mapping) or schema.get("status") != "passed":
            reasons.append("workbook_schema_not_validated")
        if validate_artifacts:
            recorded_artifact = workbook_write.get("artifact")
            try:
                actual_artifact = _artifact_identity(expected_path)
            except OSError:
                actual_artifact = None
                reasons.append("workbook_artifact_unreadable")
            if not isinstance(recorded_artifact, Mapping) or actual_artifact != dict(
                recorded_artifact
            ):
                reasons.append("workbook_artifact_not_current")
            from Main_App.io.condition_data import condition_companion_identity
            from Main_App.io.spectral_data import spectral_companion_identity

            for key, reader in (
                ("spectral_companion", spectral_companion_identity),
                ("condition_companion", condition_companion_identity),
            ):
                if key not in workbook_write:
                    continue  # Historical workbook-only receipts remain valid.
                companion = workbook_write[key]
                try:
                    actual_companion = reader(expected_path)
                    if not isinstance(companion, Mapping) or actual_companion != dict(companion):
                        reasons.append(f"{key}_not_current")
                except (OSError, ValueError):
                    reasons.append(f"{key}_not_current")

    integrity = receipt.get("finite_integrity")
    if not isinstance(integrity, Sequence) or isinstance(integrity, (str, bytes)):
        reasons.append("finite_integrity_receipts_missing")
    else:
        valid_integrity = [
            item
            for item in integrity
            if isinstance(item, Mapping) and _integrity_receipt_is_current(item)
        ]
        if len(valid_integrity) != len(integrity):
            reasons.append("finite_integrity_receipt_invalid")
        if not any(item.get("value_category") == "bca" for item in valid_integrity):
            reasons.append("computable_bca_integrity_not_validated")
        if not any(
            item.get("value_category") == "retained_eeg"
            for item in valid_integrity
        ):
            reasons.append("retained_signal_integrity_not_validated")
    if not str(receipt.get("spectral_eligibility_fingerprint") or ""):
        reasons.append("spectral_eligibility_identity_missing")
    return tuple(dict.fromkeys(reasons))


def _reconcile_cell(
    *,
    plan: ExpectedRecordingConditionPlan,
    recording: object,
    cell: object,
    receipts: Sequence[Mapping[str, Any]],
    validate_artifacts: bool = True,
) -> RecordingConditionCellOutcome:
    action = str(getattr(cell, "planned_cell_action"))
    planned = int(getattr(cell, "planned_occurrence_count"))
    planned_excluded = int(getattr(cell, "planned_excluded_occurrence_count"))
    expected_fingerprint = str(getattr(cell, "fingerprint"))
    common = {
        "cell_id": str(getattr(cell, "cell_id")),
        "processing_id": str(getattr(recording, "processing_id")),
        "participant_id": str(getattr(recording, "participant_id")),
        "group_id": getattr(recording, "group_id"),
        "condition_label": str(getattr(cell, "condition_label")),
        "condition_code": int(getattr(cell, "condition_code")),
        "planned_occurrence_count": planned,
        "expected_cell_fingerprint": expected_fingerprint,
    }
    if str(getattr(cell, "planning_state")) != EXPECTED_PLANNING_STATE_PLANNED:
        return _blocked_cell(
            recording=recording,
            cell=cell,
            reasons=("legacy_or_unresolved_expected_plan",),
        )
    if action in {
        EXPECTED_CELL_ACTION_EXCLUDE_CONDITION,
        EXPECTED_CELL_ACTION_EXCLUDE_RECORDING,
    }:
        return RecordingConditionCellOutcome(
            **common,
            status=CELL_EXCLUDED,
            reason_codes=("explicit_no_output_exclusion",),
            retained_occurrence_count=0,
            excluded_occurrence_count=planned,
            unavailable_occurrence_count=0,
            failed_or_unresolved_occurrence_count=0,
            contributor_count=0,
            export_receipt=None,
        )
    if action != EXPECTED_CELL_ACTION_PROCESS:
        return _blocked_cell(
            recording=recording,
            cell=cell,
            reasons=("unsupported_expected_cell_action",),
        )

    if planned and planned == planned_excluded:
        return RecordingConditionCellOutcome(
            **common,
            status=CELL_EXCLUDED,
            reason_codes=("explicit_occurrence_exclusions",),
            retained_occurrence_count=0,
            excluded_occurrence_count=planned,
            unavailable_occurrence_count=0,
            failed_or_unresolved_occurrence_count=0,
            contributor_count=0,
            export_receipt=None,
        )

    if len(receipts) != 1:
        return _blocked_cell(
            recording=recording,
            cell=cell,
            reasons=(
                "current_export_receipt_missing"
                if not receipts
                else "duplicate_current_export_receipts",
            ),
        )
    receipt = receipts[0]
    if receipt.get("status") == "unavailable":
        reason = str(receipt.get("reason") or "").strip()
        evidence = receipt.get("evidence")
        problems = _export_identity_problems(plan=plan, recording=recording, cell=cell, receipt=receipt)
        if problems or not reason or not isinstance(evidence, Mapping):
            return _blocked_cell(
                recording=recording,
                cell=cell,
                reasons=("unavailable_receipt_invalid", *problems),
                receipt=receipt,
            )
        return RecordingConditionCellOutcome(
            **common,
            status=CELL_UNAVAILABLE,
            reason_codes=(reason,),
            retained_occurrence_count=0,
            excluded_occurrence_count=planned_excluded,
            unavailable_occurrence_count=planned - planned_excluded,
            failed_or_unresolved_occurrence_count=0,
            contributor_count=0,
            export_receipt=receipt,
        )
    if receipt.get("status") != "written":
        return _blocked_cell(
            recording=recording,
            cell=cell,
            reasons=(
                str(receipt.get("failure_stage") or "current_export_blocked"),
            ),
            receipt=receipt,
        )

    receipt_problems = list(
        _validate_written_receipt(
            plan=plan,
            recording=recording,
            cell=cell,
            receipt=receipt,
            validate_artifacts=validate_artifacts,
        )
    )
    expected_occurrences = [
        occurrence
        for occurrence in getattr(cell, "occurrences")
        if bool(getattr(occurrence, "plans_workbook_contribution"))
    ]
    raw_retained = receipt.get("retained_occurrences")
    if not isinstance(raw_retained, Sequence) or isinstance(
        raw_retained,
        (str, bytes),
    ):
        receipt_problems.append("retained_occurrence_receipts_missing")
        retained_rows: list[Mapping[str, Any]] = []
    else:
        retained_rows = [
            row for row in raw_retained if isinstance(row, Mapping)
        ]
        if len(retained_rows) != len(raw_retained):
            receipt_problems.append("retained_occurrence_receipt_malformed")
    retained_count = receipt.get("retained_occurrence_count")
    if isinstance(retained_count, bool) or retained_count != len(retained_rows):
        receipt_problems.append("retained_occurrence_count_mismatch")
    expected_spans = sorted(
        str(getattr(occurrence, "approved_span_fingerprint"))
        for occurrence in expected_occurrences
    )
    actual_spans = sorted(
        str(row.get("approved_span_fingerprint") or "")
        for row in retained_rows
    )
    if actual_spans != expected_spans:
        receipt_problems.append("retained_occurrence_identity_mismatch")
    if receipt_problems:
        return _blocked_cell(
            recording=recording,
            cell=cell,
            reasons=receipt_problems,
            receipt=receipt,
        )

    retained_count = len(expected_occurrences)
    return RecordingConditionCellOutcome(
        **common,
        status=(
            CELL_PARTIALLY_RETAINED if planned_excluded else CELL_READY
        ),
        reason_codes=(
            ("explicit_occurrence_exclusion",) if planned_excluded else ()
        ),
        retained_occurrence_count=retained_count,
        excluded_occurrence_count=planned_excluded,
        unavailable_occurrence_count=0,
        failed_or_unresolved_occurrence_count=0,
        contributor_count=1,
        export_receipt=receipt,
    )


def reconcile_recording_condition_outputs(
    expected_plan: ExpectedRecordingConditionPlan,
    export_receipts: Sequence[Mapping[str, Any]],
    *,
    validate_artifacts: bool = True,
    validation_workers: int = 1,
) -> RecordingConditionOutcomeLedger:
    """Account for every expected cell from current receipts and explicit plans.

    Registration enrollment gates may check metadata with ``validate_artifacts``
    false. That mode is not scientific release: normal source and final-release
    gates must still validate workbook and companion artifacts.
    """

    by_cell: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for receipt in export_receipts:
        if not isinstance(receipt, Mapping):
            continue
        key = (
            str(receipt.get("recording_id") or "").casefold(),
            str(receipt.get("condition_label") or "").casefold(),
        )
        by_cell.setdefault(key, []).append(receipt)

    cells: list[RecordingConditionCellOutcome] = []
    expected_keys: set[tuple[str, str]] = set()
    if type(validation_workers) is int and validation_workers > 1 and validate_artifacts:
        from Main_App.workers.cell_validation_pool import cell_validation_credit, ordered_cell_validation

        items = [(recording, cell) for recording in expected_plan.recordings for cell in recording.cells]

        def validate(item):
            recording, cell = item
            key = (
                recording.processing_id.casefold(),
                cell.condition_label.casefold(),
            )
            return key, _reconcile_cell(
                plan=expected_plan, recording=recording, cell=cell,
                receipts=by_cell.get(key, ()), validate_artifacts=validate_artifacts,
            )

        def credit(item):
            return cell_validation_credit(item[1].expected_workbook)

        for key, outcome in ordered_cell_validation(items, validate, credit, max_workers=validation_workers):
            expected_keys.add(key)
            cells.append(outcome)
    else:
        for recording in expected_plan.recordings:
            for cell in recording.cells:
                key = (
                    recording.processing_id.casefold(),
                    cell.condition_label.casefold(),
                )
                expected_keys.add(key)
                cells.append(
                    _reconcile_cell(
                        plan=expected_plan,
                        recording=recording,
                        cell=cell,
                        receipts=by_cell.get(key, ()),
                        validate_artifacts=validate_artifacts,
                    )
                )

    unexpected = sorted(set(by_cell).difference(expected_keys))
    if unexpected:
        raise RecordingConditionOutcomeError(
            "Export receipts contain recording-condition identities absent from "
            f"the current expected plan: {unexpected!r}."
        )
    return RecordingConditionOutcomeLedger(
        expected_plan_run_id=expected_plan.run_id,
        expected_plan_fingerprint=expected_plan.fingerprint,
        cells=tuple(cells),
    )


def require_pre_review_readiness(
    outcomes: RecordingConditionOutcomeLedger,
) -> None:
    """Block scientific review while any expected cell is unresolved."""

    blocked = [cell for cell in outcomes.cells if cell.status == CELL_BLOCKED]
    if blocked:
        details = []
        has_missing_input = False
        for cell in blocked:
            reason = ", ".join(cell.reason_codes)
            if "condition_input" in cell.reason_codes:
                has_missing_input = True
                if cell.planned_occurrence_count == 0:
                    reason = (
                        "no condition occurrence was planned and no retained "
                        "data reached export"
                    )
                else:
                    receipt = cell.export_receipt or {}
                    reason = str(
                        receipt.get("reason") or "No retained condition data reached export"
                    )
            label = f"{cell.processing_id}/{cell.condition_label}"
            if cell.participant_id != cell.processing_id:
                label = f"Participant {cell.participant_id} ({label})"
            details.append(f"{label}: {reason}")
        scope = (
            'choose "This recording" for the affected visit. Use "Participant (all visits)" '
            "only if the exclusion applies to every visit"
            if any(cell.participant_id != cell.processing_id for cell in blocked)
            else "record a participant-condition exclusion"
        )
        recovery = (
            f" If a condition was intentionally absent or removed, {scope}. "
            "Rerun processing after saving the exclusion. For unexpected gaps, "
            "check the condition-start triggers and the earlier processing log."
            if has_missing_input
            else ""
        )
        raise RecordingConditionOutcomeError(
            "Frequency review is blocked because current recording-condition "
            f"outputs are incomplete: {'; '.join(details).rstrip('.')}.{recovery}"
        )


def require_indexed_condition_outputs(
    index: ProjectDatasetIndex, ledger: Mapping[str, Any],
) -> RecordingConditionOutcomeLedger | None:
    """Reconcile every contributed condition against the project-wide index.

    A legacy project may predate QC-20. A later explicit exclusion still
    accounts for a workbook and must never revive it as an active observation.
    """
    from Main_App.processing.raw_registration_state import require_registered_raw_processing_complete

    outcomes = load_recording_condition_outcomes(ledger, require_current_plan=True)
    manifest = index.manifest or {}
    require_registered_raw_processing_complete(
        index.project_root, manifest=manifest, ledger=ledger, outcome_ledger=outcomes,
    )
    if outcomes is None:
        if "studio_cohort" in (manifest.get("tools") or {}):
            raise RecordingConditionOutcomeError("Run Batch Processing for the current Studio cohort.")
        return None
    from Main_App.projects.condition_trigger_maps import comparable_event_map, validate_project_trigger_maps

    maps = validate_project_trigger_maps(manifest)
    event_map = comparable_event_map(manifest.get("event_map", {}))
    resolved_maps = {}
    entries = ledger.get("entries") or {}
    indexed = {
        ((row.recording_id or row.participant_id).casefold(), row.condition): row
        for row in (*index.workbooks, *index.excluded_workbooks)
    }
    for cell in outcomes.cells:
        if cell.status not in {CELL_READY, CELL_PARTIALLY_RETAINED}:
            continue
        if maps is not None:
            if cell.processing_id not in resolved_maps:
                resolved_maps[cell.processing_id] = maps.resolve(cell.processing_id).event_map
            event_map = resolved_maps[cell.processing_id]
        row = indexed.pop((cell.processing_id.casefold(), cell.condition_label), None)
        receipt = cell.export_receipt or {}
        entry = entries.get(cell.processing_id) or {}
        if (
            row is None
            or (event_map and event_map.get(cell.condition_label) != cell.condition_code)
            or cell.condition_label in (entry.get("missing_condition_labels") or ())
            or (entries and entry.get("status") != "completed")
            or row.participant_id.casefold() != cell.participant_id.casefold()
            or row.path != Path(str(receipt.get("path", "")))
        ):
            raise RecordingConditionOutcomeError(
                f"Processed result for {cell.processing_id}/{cell.condition_label} "
                "is missing or has changed identity. Check the condition names, "
                "trigger codes and result paths, then refresh Processing."
            )
    if indexed:
        for row in index.workbooks:
            owner = row.recording_id or row.participant_id
            if (owner.casefold(), row.condition) in indexed:
                raise RecordingConditionOutcomeError(
                    f"Unexpected result for {owner}/{row.condition}. Check the result folder and refresh Processing."
                )
    return outcomes


def load_recording_condition_outcomes(
    ledger: Mapping[str, Any],
    *,
    require_current_plan: bool = False,
) -> RecordingConditionOutcomeLedger | None:
    """Read QC-20 outcomes, retaining earlier receipts for incremental processing only."""

    raw = ledger.get(RECORDING_CONDITION_OUTCOME_LEDGER_KEY)
    if require_current_plan and EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY in ledger:
        plan = ledger[EXPECTED_RECORDING_CONDITION_PLAN_LEDGER_KEY]
        if (not isinstance(plan, Mapping) or not isinstance(raw, Mapping)
                or raw.get("expected_plan_run_id") != plan.get("run_id")
                or raw.get("expected_plan_fingerprint") != plan.get("fingerprint")):
            raise RecordingConditionOutcomeError(
                "Finish Processing for the current recording plan before using these results."
            )
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise RecordingConditionOutcomeError(
            "Recording-condition outcome ledger payload must be an object."
        )
    return RecordingConditionOutcomeLedger.from_payload(raw)


__all__ = [
    "CELL_BLOCKED",
    "CELL_EXCLUDED",
    "CELL_PARTIALLY_RETAINED",
    "CELL_READY",
    "CELL_UNAVAILABLE",
    "RECORDING_CONDITION_OUTCOME_LEDGER_KEY",
    "RECORDING_CONDITION_OUTCOME_VERSION",
    "RecordingConditionCellOutcome",
    "RecordingConditionOutcomeError",
    "RecordingConditionOutcomeLedger",
    "reconcile_recording_condition_outputs",
    "load_recording_condition_outcomes",
    "require_pre_review_readiness",
    "require_indexed_condition_outputs",
]
