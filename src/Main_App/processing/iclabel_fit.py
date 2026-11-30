"""ICLabel training domain, native probability evidence and reference transfer."""
from __future__ import annotations

import math

import mne
import numpy as np
from mne.io.constants import FIFF

from Main_App.processing.iclabel_policy import validated_iclabel_probabilities

_MAX_NATIVE_WINDOW_VALUES = 16_000_000


def validate_bandwidth(raw):
    sfreq = float(raw.info["sfreq"])
    if sfreq <= 200 or raw.info["highpass"] > 1 or raw.info["lowpass"] < 100:
        raise ValueError("ICLabel needs an input sampling rate above 200 Hz and recorded EEG "
                         "covering the 1–100 Hz training band. Choose manual ICA for this recording.")
    return min(256., sfreq)


def validate_scalp(info):
    if len(info["chs"]) < 3:
        raise ValueError("ICLabel needs at least three varying scalp electrodes for average-referenced ICA.")
    xyz = []
    for ch in info["chs"]:
        position = ch["loc"][:3]
        if (ch["unit"] != FIFF.FIFF_UNIT_V or ch["coord_frame"] != FIFF.FIFFV_COORD_HEAD or
                not np.isfinite(position).all() or np.linalg.norm(position) == 0):
            raise ValueError("ICLabel needs EEG in volts and measured or montage-based head coordinates "
                             f"for each fitted electrode. Check {ch['ch_name']} or choose manual ICA.")
        xyz.append(position / np.linalg.norm(position))
    directions = np.asarray(xyz)
    if (len(np.unique(directions.round(7), axis=0)) < len(xyz) or
            np.linalg.matrix_rank(directions[:, :2] - directions[:, :2].mean(axis=0)) < 2):
        raise ValueError("ICLabel needs distinct scalp electrode positions spanning a two-dimensional map.")


def _bounded_native_windows(intervals, n_channels, source_rate):
    """Bound reads before resampling. Long windows split at whole training epochs."""
    minimum = math.ceil(2 * source_rate)
    maximum = _MAX_NATIVE_WINDOW_VALUES // n_channels
    if maximum < minimum:
        raise ValueError("A two-second ICLabel training epoch exceeds the native memory budget "
                         "at this recording's sampling rate and channel count.")
    step = maximum - maximum % minimum
    bounded = []
    for start, stop in intervals:
        if stop - start <= maximum:
            if stop - start >= minimum:
                bounded.append((start, stop))
            continue
        for left in range(start, stop, step):
            right = min(left + step, stop)
            if right - left >= minimum:
                bounded.append((left, right))
    return bounded


def training_epochs(raw, picks, intervals, training_rate):
    source_rate = float(raw.info["sfreq"])
    intervals = _bounded_native_windows(intervals, len(picks), source_rate)
    if not intervals:
        raise ValueError("ICLabel needs continuous retained EEG windows of at least two seconds.")
    varying = np.zeros(len(picks), dtype=bool)
    for start, stop in intervals:
        varying |= np.ptp(raw.get_data(picks=picks, start=start, stop=stop), axis=1) > 0
        if varying.all():
            break
    picks = [p for p, active in zip(picks, varying) if active]
    if len(picks) < 3:
        raise ValueError("ICLabel needs at least three varying scalp electrodes for average-referenced ICA.")
    info = mne.pick_info(raw.info, picks, copy=True)
    validate_scalp(info)
    # The source samples already contain all applied projectors. Carrying a pending SSP
    # onto a new EpochsArray could silently change the ICA domain.
    info["projs"].clear()
    samples = round(training_rate * 2)
    chunks, ranges, lengths = [], [], []
    for start, stop in intervals:
        block = raw.get_data(picks=picks, start=start, stop=stop)
        part = mne.io.RawArray(block, info, verbose=False)
        part.set_eeg_reference("average", projection=False, verbose=False)
        low = 1. if info["highpass"] < 1. else None
        high = 100. if info["lowpass"] > 100. else None
        if low is not None or high is not None:
            part.filter(low, high, method="iir", iir_params={"order": 4, "ftype": "butter"},
                        picks="eeg", verbose=False)
        if source_rate != training_rate:
            part.resample(training_rate, method="polyphase", verbose=False)
        count = part.n_times // samples
        if count:
            used = count * samples
            chunks.append(part.get_data(stop=used).reshape(len(picks), count, samples).transpose(1, 0, 2))
            ranges.append([start, min(stop, start + round(used * source_rate / training_rate))])
            lengths.append(used)
    if not chunks:
        raise ValueError("ICLabel needs continuous retained EEG windows of at least two seconds.")
    # Fit and label the same samples. Epoch boundaries keep the classifier's PSD and
    # autocorrelation from treating gaps between retained windows as physiological signal.
    epochs = mne.EpochsArray(np.concatenate(chunks), part.info, baseline=None, proj=False, verbose=False)
    return epochs, picks, ranges, lengths


def probabilities(training, model):
    try:
        from mne_icalabel.iclabel import iclabel_label_components

        scores = iclabel_label_components(training, model, inplace=False, backend="onnx")
    except (ImportError, OSError) as exc:
        raise ValueError("ICLabel could not load its ONNX model or inference runtime. "
                         "Repair the Toolbox installation or choose manual ICA.") from exc
    return validated_iclabel_probabilities(scores, model.n_components_)


def apply_in_original_reference(raw, model, exclude, start, stop):
    """Remove only the reconstructed CAR-domain difference, preserving the source common mode."""
    picks = [raw.ch_names.index(name) for name in model.ch_names]
    block = raw.get_data(picks=picks, start=start, stop=stop)
    common = block.mean(axis=0)
    block -= common
    aligned = mne.io.RawArray(block, model.info, verbose=False)
    model.apply(aligned, exclude=exclude, verbose=False)
    cleaned = aligned.get_data()
    cleaned -= cleaned.mean(axis=0)
    raw[picks, start:stop] = cleaned + common
