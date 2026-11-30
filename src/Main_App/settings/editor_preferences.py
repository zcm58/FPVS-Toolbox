"""Application preferences saved by the Settings editor."""

from copy import deepcopy
import json

import config
from Main_App.projects.preprocessing_settings import PREPROCESSING_DEFAULTS


# The original INI spelling and display order are part of the Settings contract.
PREPROCESSING_OPTIONS = {
    "low_pass": "low_pass", "high_pass": "high_pass", "downsample": "downsample",
    "rejection_z": "reject_thresh", "ref_chan1": "ref_chan1", "ref_chan2": "ref_chan2",
    "max_chan_idx_keep": "max_idx_keep", "max_bad_chans": "max_bad_chans",
    "max_parallel_workers_override": "max_parallel_workers",
}


def _apply_preprocessing_defaults(manager, preprocessing):
    manager.set("stim", "channel", config.DEFAULT_STIM_CHANNEL)
    for key, option in PREPROCESSING_OPTIONS.items():
        manager.set("preprocessing", option, str(preprocessing.get(key, "")))
    manager.set("preprocessing", "manual_excluded_participants",
                json.dumps(preprocessing.get("manual_excluded_participants", [])))
    manager.set("preprocessing", "line_noise_filter_enabled",
                str(bool(preprocessing.get("line_noise_filter_enabled"))))
    manager.set("preprocessing", "line_noise_frequency_hz",
                str(int(preprocessing.get("line_noise_frequency_hz", 60))))
    for key in (
        "harmonic_selection_policy", "harmonic_selection_profile", "harmonic_selection_profile_version",
        "group_significant_electrode_scope", "group_significant_selection_electrodes",
        "group_significant_summation_method", "fixed_harmonic_frequencies_hz", "fixed_harmonic_input_mode",
        "fixed_harmonic_upper_harmonic_index", "fixed_harmonic_upper_frequency_hz", "fixed_harmonic_auto_exclude_base",
    ):
        manager.set("preprocessing", key, str(preprocessing.get(key, PREPROCESSING_DEFAULTS.get(key, ""))))


def save_application_preferences(manager, *, alpha, montage, roi_pairs, debug, beta_tools, appearance, preprocessing=None):
    """Publish preferences together, restoring the manager's draft after any failure."""
    snapshot = deepcopy(manager.config)
    try:
        if preprocessing is not None:
            _apply_preprocessing_defaults(manager, preprocessing)
        manager.set("analysis", "alpha", alpha)
        manager.set_roi_montage(montage)
        manager.set_roi_pairs(roi_pairs)
        manager.set("debug", "enabled", str(debug))
        manager.set_beta_tools_enabled(beta_tools)
        if appearance is not None:
            manager.set_appearance_mode(appearance)
        manager.save()
    except Exception:  # noqa: BLE001 - restore preferences after any failed setter or write, then re-raise
        manager.config = snapshot
        raise
