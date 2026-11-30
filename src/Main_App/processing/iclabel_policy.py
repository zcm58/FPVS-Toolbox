"""ICLabel score thresholds and recording-bound human overrides."""
from __future__ import annotations

from collections.abc import Mapping
import re

ICLABEL_METHOD = "iclabel_extended_infomax"
ICLABEL_CLASSES = ("brain", "muscle", "eye", "heart", "line_noise", "channel_noise", "other")
ICLABEL_ARTIFACTS = ICLABEL_CLASSES[1:6]
ICLABEL_DEFAULT_THRESHOLDS = {"muscle": 0.9, "eye": 0.9, "heart": 0.9,
                             "line_noise": None, "channel_noise": None}
ICLABEL_POLICY_VERSION = "iclabel_artifact_thresholds_v1"
SHA256 = re.compile(r"[0-9a-f]{64}")


def normalize_thresholds(value: Mapping) -> dict:
    if not isinstance(value, Mapping) or set(value) != set(ICLABEL_ARTIFACTS):
        raise ValueError("Set one ICLabel threshold for each artifact class, or turn that class off.")
    result = {}
    for key in ICLABEL_ARTIFACTS:
        cutoff = value[key]
        if cutoff is not None:
            if type(cutoff) not in (float, int) or not 0 <= cutoff <= 1:
                raise ValueError(f"ICLabel {key.replace('_', ' ')} threshold must be between 0 and 1, or off.")
            cutoff = float(cutoff)
        result[key] = cutoff
    return result


def validated_iclabel_probabilities(probabilities, n_components=None):
    """Validate the official seven-column probability matrix before use or display."""
    import numpy as np

    scores = np.asarray(probabilities)
    if (scores.ndim != 2 or scores.shape[0] < 2 or scores.shape[1] != len(ICLABEL_CLASSES)
            or (n_components is not None and len(scores) != n_components)
            or scores.dtype.kind not in "fiu"
            or not np.isfinite(scores).all() or (scores < 0).any() or (scores > 1).any()
            or not np.allclose(scores.sum(axis=1), 1, rtol=0, atol=1e-5)):
        raise ValueError("Invalid ICLabel probabilities for this fit. Run processing again to rebuild the evidence.")
    return scores


def iclabel_suggestions(probabilities, thresholds):
    """Flag a component if any enabled artifact score meets its inclusive cutoff."""
    import numpy as np

    cutoffs = normalize_thresholds(thresholds)
    scores = validated_iclabel_probabilities(probabilities)
    matches = np.zeros(len(scores), dtype=bool)
    for column, artifact in enumerate(ICLABEL_ARTIFACTS, start=1):
        if cutoffs[artifact] is not None:
            matches |= scores[:, column].astype(float, copy=False) >= cutoffs[artifact]
    return np.flatnonzero(matches).tolist()


def component_indices(indices):
    if not isinstance(indices, list) or any(type(i) is not int or i < 0 for i in indices):
        raise ValueError("ICA selections must be nonnegative whole component numbers.")
    if len(set(indices)) != len(indices):
        raise ValueError("A component occurs more than once in an ICA selection.")
    return sorted(indices)


def normalize_iclabel_review(decision: Mapping) -> dict:
    required = {"fit_id", "exclude", "suggested", "manual_keep", "manual_remove", "thresholds", "policy_version"}
    if not isinstance(decision, Mapping) or set(decision) != required:
        raise ValueError("ICLabel review requires the fit, thresholds, suggestions and manual decisions.")
    fit_id = decision["fit_id"]
    if not isinstance(fit_id, str) or not SHA256.fullmatch(fit_id):
        raise ValueError("ICA review has an invalid fitted-recording identity.")
    if decision["policy_version"] != ICLABEL_POLICY_VERSION:
        raise ValueError("Unsupported ICLabel review policy. Review the fitted components again.")
    indices = {k: component_indices(decision[k]) for k in ("exclude", "suggested", "manual_keep", "manual_remove")}
    keep, remove = set(indices["manual_keep"]), set(indices["manual_remove"])
    if keep & remove:
        raise ValueError("A component cannot have both a manual keep and a manual remove decision.")
    if set(indices["exclude"]) != (set(indices["suggested"]) - keep) | remove:
        raise ValueError("The saved ICLabel exclusions disagree with the suggestions and manual decisions.")
    return {**indices, "fit_id": fit_id, "thresholds": normalize_thresholds(decision["thresholds"]),
            "policy_version": ICLABEL_POLICY_VERSION}


def make_iclabel_review(fit_id, probabilities, thresholds, *, manual_keep=(), manual_remove=()):
    suggested = iclabel_suggestions(probabilities, thresholds)
    keep, remove = list(manual_keep), list(manual_remove)
    keep, remove = component_indices(keep), component_indices(remove)
    n_components = len(probabilities)
    if any(i >= n_components for i in (*keep, *remove)):
        raise ValueError("An override refers to a component outside this ICA fit.")
    exclude = sorted((set(suggested) - set(keep)) | set(remove))
    if len(exclude) == n_components:
        raise ValueError("Retain at least one fitted ICA component.")
    return normalize_iclabel_review({"policy_version": ICLABEL_POLICY_VERSION, "fit_id": fit_id,
                                    "thresholds": thresholds, "suggested": suggested, "manual_keep": keep,
                                    "manual_remove": remove, "exclude": exclude})


def iclabel_review_current(decision, fit_id, thresholds):
    """A threshold change preserves same-fit overrides for the next review."""
    return (isinstance(decision, Mapping) and decision.get("fit_id") == fit_id
            and decision.get("policy_version") == ICLABEL_POLICY_VERSION
            and decision.get("thresholds") == thresholds)


def iclabel_exclusion_for_review(probabilities, thresholds, decision):
    """Recompute the human-confirmed exclusions from the fitted model's evidence."""
    decision = normalize_iclabel_review(decision)
    if decision["thresholds"] != normalize_thresholds(thresholds):
        raise ValueError("Review ICA components with the current ICLabel thresholds, save your decision, then rerun.")
    current = make_iclabel_review(decision["fit_id"], probabilities, thresholds, manual_keep=decision["manual_keep"],
                                  manual_remove=decision["manual_remove"])
    if current != decision:
        raise ValueError("The saved ICLabel review disagrees with this fit's scores. Review the components again.")
    return current["exclude"]
