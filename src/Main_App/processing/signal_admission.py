"""Guard continuous EEG and the signal shared by waveform and spectral analyses."""

from __future__ import annotations

import math

import mne
from mne._fiff.constants import FIFF


def require_continuous_recording(raw) -> None:
    """A missing acquisition buffer is not a measured interval of zero voltage."""
    descriptions = getattr(getattr(raw, "annotations", None), "description", ())
    if any(label.strip().casefold().startswith("bad_acq_skip") for label in descriptions):
        raise ValueError(
            "The recording contains a BAD_ACQ_SKIP acquisition gap. "
            "Continuous filtering and resampling require an uninterrupted recording."
        )


def validate_resample_grid(raw, target, native_hz, lengths, first_samp) -> None:
    """MNE rounds each source segment separately and never upsamples here."""
    native_hz = float(native_hz)
    limit = float(target) if target else native_hz
    if not math.isfinite(limit) or limit <= 0 or isinstance(target, bool):
        raise ValueError("Invalid resampling target.")
    expected = min(native_hz, limit)
    ratio = expected / native_hz
    samples = sum(max(1, round(int(n) * ratio)) for n in lengths)
    origin = round(int(first_samp) * ratio)
    if (raw.info["sfreq"], raw.n_times, raw.first_samp) != (expected, samples, origin):
        raise ValueError(
            f"Incorrect resampling result. Expected {expected:g} Hz, {samples} samples "
            f"starting at {origin}. Got {raw.info['sfreq']:g} Hz, {raw.n_times} samples "
            f"starting at {raw.first_samp}."
        )


def usable_reference_channels(raw) -> list[str]:
    picks = mne.pick_types(raw.info, eeg=True, exclude="bads")
    if len(picks) < 2:
        raise ValueError("Average-reference processing requires at least two usable EEG channels.")
    channels = raw.ch_names
    return [channels[i] for i in picks]


def require_active_average_reference(raw, names: list[str]) -> None:
    if not any(
        proj["active"]
        and proj["kind"] == FIFF.FIFFV_PROJ_ITEM_EEG_AVREF
        and set(proj["data"]["col_names"]) == set(names)
        for proj in raw.info["projs"]
    ):
        raise ValueError("Missing active average reference for the retained EEG channels.")
