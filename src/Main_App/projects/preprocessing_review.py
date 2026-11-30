"""Publish preprocessing review choices to the project before they enter a run."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .project_publication import staged_project_edit
from .preprocessing_settings import KURTOSIS_REVIEW_DECISIONS_BY_RECORDING_KEY


def save_reviewed_preprocessing(project, settings):
    """Publish normalized project state to the open instance only after its disk commit."""
    with staged_project_edit(project) as staged:
        return staged.update_preprocessing(settings)


def merge_kurtosis_review_receipts(
    existing: object,
    *,
    scanned_recording_ids: Sequence[str],
    current_scanned_receipts: Mapping[str, Mapping[str, Mapping[str, object]]],
) -> dict[str, dict[str, dict[str, object]]]:
    """Replace active receipts only for the recordings rescored in this run."""

    scanned_keys = {
        str(recording_id).strip().casefold()
        for recording_id in scanned_recording_ids
        if str(recording_id).strip()
    }
    merged: dict[str, dict[str, dict[str, object]]] = {}
    if isinstance(existing, Mapping):
        for raw_recording, raw_channels in existing.items():
            recording_id = str(raw_recording).strip()
            if not recording_id or recording_id.casefold() in scanned_keys:
                continue
            if not isinstance(raw_channels, Mapping):
                continue
            merged[recording_id] = {
                str(channel): dict(receipt)
                for channel, receipt in raw_channels.items()
                if str(channel).strip() and isinstance(receipt, Mapping)
            }
    for recording_id, channels in current_scanned_receipts.items():
        normalized_recording = str(recording_id).strip()
        if normalized_recording.casefold() not in scanned_keys:
            raise ValueError(
                "QC-16 produced a decision for an unscanned recording: "
                f"{normalized_recording!r}."
            )
        merged[normalized_recording] = {
            str(channel): dict(receipt)
            for channel, receipt in channels.items()
            if str(channel).strip() and isinstance(receipt, Mapping)
        }
    return merged


def save_kurtosis_review(project, receipts, *, auto_interpolate_all=None):
    """Return the saved run settings and whether downstream outputs need a rebuild."""
    key = KURTOSIS_REVIEW_DECISIONS_BY_RECORDING_KEY
    auto = "kurtosis_auto_interpolate_all"
    updated = dict(project.preprocessing)
    previous = (updated.get(key) or {}, bool(updated.get(auto, False)))
    updated[key] = {
        str(recording): {str(channel): dict(receipt) for channel, receipt in channels.items()}
        for recording, channels in receipts.items()
    }
    if auto_interpolate_all is not None:
        updated[auto] = bool(auto_interpolate_all)
    normalized = save_reviewed_preprocessing(project, updated)
    saved = dict(normalized.get(key) or {})
    policy = bool(normalized.get(auto, False))
    return {key: saved, auto: policy}, previous != (saved, policy)
