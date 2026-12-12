"""Guard continuous EEG and the signal shared by waveform and spectral analyses."""

from __future__ import annotations

from collections.abc import Mapping
import math

import mne
from mne._fiff.constants import FIFF
import numpy as np

from Main_App.io.acquisition_metadata import resolve_recording_contract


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


def average_reference_channels(raw) -> list[str]:
    picks = mne.pick_types(raw.info, eeg=True, exclude="bads")
    names = [raw.ch_names[i] for i in picks]
    if len(names) < 2:
        raise ValueError("Average-reference processing requires at least two usable EEG channels.")
    if not any(
        proj["active"]
        and proj["kind"] == FIFF.FIFFV_PROJ_ITEM_EEG_AVREF
        and set(proj["data"]["col_names"]) == set(names)
        for proj in raw.info["projs"]
    ):
        raise ValueError("Missing active average reference for the retained EEG channels.")
    return names


def signal_evidence(raw, settings: Mapping[str, object], *, restoring: bool = False) -> dict:
    """Verify the requested operation, realized grid, projector and actual signal."""
    require_continuous_recording(raw)
    source = settings.get("_fpvs_source_analysis_span_plan")
    if isinstance(source, Mapping):
        grid = source["source_grid"]
        validate_resample_grid(
            raw, settings.get("downsample_rate", settings.get("downsample")), grid["sfreq_hz"],
            (grid["n_times"],), grid["first_samp"],
        )
    contract = resolve_recording_contract(settings)
    initial = list(contract.initial_reference_channels)
    if not restoring:
        if initial and (
            settings.get("_fpvs_initial_ref_ok") is not True
            or list(settings.get("_fpvs_initial_ref_pair") or ()) != initial
        ):
            raise ValueError("Missing evidence of the requested initial reference.")
        if settings.get("_fpvs_average_reference_applied") is not True:
            raise ValueError("Missing evidence of completed average reference.")
    names = average_reference_channels(raw)
    # All worker and warm-cache inputs are preloaded float64 volts. Accumulate
    # a single trace to avoid a second recording-sized copy. 0.1 pV allows
    # floating-point cancellation of large shared offsets, not an EEG QC cutoff.
    residual = np.zeros(raw.n_times, dtype=np.float64)
    for name in names:
        residual += raw._data[raw.ch_names.index(name)]
    if not np.max(np.abs(residual)) <= 1e-13 * len(names):
        raise ValueError("EEG samples disagree with the applied average reference.")
    return {
        "initial_reference_mode": contract.initial_reference_mode,
        "initial_reference_channels": initial,
        "average_reference_channels": names,
        "sfreq": float(raw.info["sfreq"]),
        "first_samp": int(raw.first_samp),
        "n_times": int(raw.n_times),
    }
