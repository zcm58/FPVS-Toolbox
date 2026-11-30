"""Scientific settings for explicitly reviewed MNE Infomax artifact removal."""
from __future__ import annotations

from collections.abc import Mapping
import math
import re

ICA_KEY = "ica_artifact_review"
ICA_DEFAULTS = {"schema_version": "1.0", "method": "extended_infomax", "max_iter": 200, "learning_rate": None,
                "anneal_step": 0.9}
SHA256 = re.compile(r"[0-9a-f]{64}")


def normalize_ica_settings(value: Mapping) -> dict:
    if not isinstance(value, Mapping) or set(value) - {*ICA_DEFAULTS, "reviews"}:
        raise ValueError("Invalid ICA settings. Choose a supported solver and review its components.")
    settings = {**ICA_DEFAULTS, **value}
    if settings["schema_version"] != "1.0":
        raise ValueError("Unsupported ICA artifact-review schema version.")
    if settings["method"] not in ("infomax", "extended_infomax"):
        raise ValueError("Select Infomax or extended Infomax.")
    iterations = settings["max_iter"]
    if type(iterations) is not int or not 1 <= iterations <= 1000:
        raise ValueError("ICA maximum iterations must be a whole number from 1 to 1000.")
    for key in ("learning_rate", "anneal_step"):
        number = settings[key]
        if key == "learning_rate" and number is None:
            continue
        if type(number) not in (float, int) or not math.isfinite(number) or not 0 < number <= 1:
            raise ValueError(f"ICA {key.replace('_', ' ')} must be greater than zero and at most one.")
        settings[key] = float(number)
    reviews = settings.get("reviews", {})
    if not isinstance(reviews, Mapping):
        raise ValueError("ICA reviews must identify the fitted recording.")
    normalized = {}
    seen = set()
    for recording_id, decision in reviews.items():
        if (not isinstance(recording_id, str) or not recording_id.strip() or
                recording_id != recording_id.strip() or recording_id.casefold() in seen):
            raise ValueError("ICA reviews require unique recording IDs.")
        seen.add(recording_id.casefold())
        if not isinstance(decision, Mapping) or set(decision) != {"fit_id", "exclude"}:
            raise ValueError("ICA review requires a fitted-recording identity and exclusion list.")
        fit_id, indices = decision["fit_id"], decision["exclude"]
        if not isinstance(fit_id, str) or not SHA256.fullmatch(fit_id):
            raise ValueError("ICA review has an invalid fitted-recording identity.")
        if not isinstance(indices, list) or any(type(i) is not int or i < 0 for i in indices):
            raise ValueError("ICA exclusions must be nonnegative whole component numbers.")
        if len(indices) != len(set(indices)):
            raise ValueError("A component occurs more than once in the ICA exclusion list.")
        normalized[recording_id] = {"fit_id": fit_id, "exclude": sorted(indices)}
    return {**settings, "reviews": normalized}


def review_for_recording(reviews: Mapping, recording_id: str):
    return next((decision for name, decision in reviews.items() if name.casefold() == recording_id.casefold()), None)


def recording_ica_settings(config: Mapping, recording_id: str) -> dict:
    settings = normalize_ica_settings(config)
    decision = review_for_recording(settings["reviews"], recording_id)
    return {**settings, "reviews": {recording_id: decision} if decision is not None else {}}
