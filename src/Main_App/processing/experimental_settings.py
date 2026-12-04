"""Optional recording transformations. An absent key retains historical behavior."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from Main_App.processing.ica_settings import ICA_KEY, normalize_ica_settings, recording_ica_settings
from Main_App.processing.interpolation_methods import (
    MANUAL_INTERPOLATION_KEY as MANUAL_REPAIR_KEY, normalize_manual_interpolation,
)
from Main_App.processing.onset_epochs import ONSET_KEY, normalize_onset_epoch


EXPERIMENTAL_METHOD_KEYS = (ICA_KEY, MANUAL_REPAIR_KEY, ONSET_KEY)


def experimental_method_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    result = {}
    if ONSET_KEY in settings:
        result[ONSET_KEY] = normalize_onset_epoch(settings[ONSET_KEY])
    if ICA_KEY in settings:
        result[ICA_KEY] = normalize_ica_settings(settings[ICA_KEY])
    if MANUAL_REPAIR_KEY in settings:
        repairs = normalize_manual_interpolation(settings[MANUAL_REPAIR_KEY])
        if repairs:
            result[MANUAL_REPAIR_KEY] = repairs
    return result


def separate_recording_reviews(settings: dict) -> dict[str, dict]:
    """Keep solver parameters shared and move each decision to its recording."""
    decisions: dict[str, dict] = {}
    manual = settings.pop(MANUAL_REPAIR_KEY, {})
    ica_reviews = {}
    if ICA_KEY in settings:
        config = dict(settings[ICA_KEY])
        ica_reviews = config.pop("reviews", {})
        settings[ICA_KEY] = {**config, "reviews": {}}
    for key, mapping in ((MANUAL_REPAIR_KEY, manual), (ICA_KEY, ica_reviews)):
        for owner, decision in mapping.items():
            decisions.setdefault(owner.casefold(), {})[key] = decision
    return decisions


def scope_recording_methods(settings: dict, recording_id: str) -> None:
    """Bind preflight and the final worker to identical review inputs."""
    if ICA_KEY in settings:
        settings[ICA_KEY] = recording_ica_settings(settings[ICA_KEY], recording_id)
    if MANUAL_REPAIR_KEY in settings:
        decisions = normalize_manual_interpolation(settings.pop(MANUAL_REPAIR_KEY))
        matching = {key: value for key, value in decisions.items() if key.casefold() == recording_id.casefold()}
        if matching:
            settings[MANUAL_REPAIR_KEY] = matching
