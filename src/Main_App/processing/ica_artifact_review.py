"""Prepare recording-bound ICA evidence and apply reviewed exclusions to scalp EEG."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import mne
import numpy as np
import scipy
from mne.io.constants import FIFF
from scipy.signal import resample_poly, welch

from Main_App.processing.analysis_spans import relative_spans_from_plan
from Main_App.processing.ica_review_store import (
    confirm_source_revision, load_evidence, load_model, publish_fit, read_index, recording_source_key, source_folder,
)
from Main_App.processing.ica_settings import (
    ICA_KEY, ICLABEL_METHOD, ica_fit_settings, iclabel_exclusion_for_review, normalize_ica_settings,
    review_for_recording,
)
from Main_App.processing.interpolation_methods import source_revision

_MAX_TRAIN_SAMPLES = 160_000
_MAX_TRAIN_VALUES = 8_000_000
_APPLY_CHUNK = 8192


def _ranges(spans, budget, rate):
    """Retain all short recordings or sample up to 12 distributed continuous windows."""
    total = sum(stop - start for start, stop in spans)
    if total <= budget:
        return list(spans)
    windows = max(1, min(12, int(budget / (rate * 8))))
    width = budget // windows
    result = []
    for index in range(windows):
        start = int((index + 0.5) * total / windows - width / 2)
        stop = start + width
        offset = 0
        for left, right in spans:
            count = right - left
            lo, hi = max(start, offset), min(stop, offset + count)
            if hi > lo:
                result.append((left + lo - offset, left + hi - offset))
            offset += count
    return result


def _usable_training_intervals(raw, intervals):
    """Split at acquisition joins and discard annotated or too-short intervals."""
    rate = raw.info["sfreq"]
    minimum = max(16, math.ceil(2 * rate))
    gaps = []
    for onset, duration, description in zip(raw.annotations.onset, raw.annotations.duration, raw.annotations.description):
        kind = str(description).lower()
        if kind.startswith(("bad", "edge")):
            relative = onset - raw.first_time
            left, right = round(relative * rate), round((relative + duration) * rate)
            if right > left or kind.startswith(("edge", "bad boundary")):
                gaps.append((left, right))
    kept = []
    first_gap = 0
    for start, stop in intervals:
        while first_gap < len(gaps) and gaps[first_gap][1] <= start:
            first_gap += 1
        cursor = start
        for pos in range(first_gap, len(gaps)):
            left, right = gaps[pos]
            if left >= stop:
                break
            if left - cursor >= minimum:
                kept.append((cursor, left))
            cursor = max(cursor, right)
            if cursor >= stop:
                break
        if stop - cursor >= minimum:
            kept.append((cursor, stop))
    return kept


def _training_intervals(raw, spans, budget, n_channels):
    rate = raw.info["sfreq"]
    windows = _ranges(spans, budget, rate)
    usable = _usable_training_intervals(raw, windows)
    if sum(b - a for a, b in usable) > n_channels or sum(b - a for a, b in spans) <= budget:
        return usable
    # Every distributed window can land in a movement annotation or at a join.
    # Redistribute the same bounded budget over the actual usable recording.
    eligible = _usable_training_intervals(raw, spans)
    minimum = max(16, math.ceil(2 * rate))
    split = [(a, b) for a, b in _ranges(eligible, budget, rate) if b - a >= minimum]
    if sum(b - a for a, b in split) > n_channels:
        return split
    # A window crossing several short trials can cut them all below the minimum.
    remaining = budget
    selected = []
    for start, stop in eligible:
        count = min(remaining, stop - start)
        if count < minimum:
            break
        selected.append((start, start + count))
        remaining -= count
    return selected


def _uncropped_training_segments(raw, picks, intervals):
    info = mne.pick_info(raw.info, picks, copy=True)
    parts = []
    varying = np.zeros(len(picks), dtype=bool)
    for start, stop in intervals:
        data = raw.get_data(picks=picks, start=start, stop=stop)
        if not varying.all():
            varying |= np.ptp(data, axis=1) > 0
        part = mne.io.RawArray(data, info, verbose=False)
        if part.info["highpass"] < 1.0:
            part.filter(1., None, method="iir", iir_params={"order": 4, "ftype": "butter"},
                        picks="eeg", verbose=False)
        parts.append((part, start))
    return parts, varying


def _legacy_fit_has_training_signals(raw, index):
    """Old fits could amplify filter roundoff on channels flat within every interval."""
    if index.get("verified_training_variation"):
        return True
    names = index["channels"]
    varying = np.zeros(len(names), dtype=bool)
    for start, stop in index["training_ranges"]:
        for pos in range(start, stop, _APPLY_CHUNK):
            block = raw.get_data(picks=names, start=pos, stop=min(pos + _APPLY_CHUNK, stop))
            if pos == start:
                first = block[:, :1].copy()
            varying |= np.any(block != first, axis=1)
            if varying.all():
                return True
    return False


def _fit(raw, picks, settings, spans):
    rate = float(raw.info["sfreq"])
    if rate <= 2:
        raise ValueError("ICA requires a sampling rate above 2 Hz for the training high-pass.")
    budget = min(_MAX_TRAIN_SAMPLES, _MAX_TRAIN_VALUES // len(picks))
    classified = settings["method"] == ICLABEL_METHOD
    if classified:
        from Main_App.processing import iclabel_fit

        rate = iclabel_fit.validate_bandwidth(raw)
        source_budget = int(budget * raw.info["sfreq"] / rate)
        intervals = _training_intervals(raw, spans, source_budget, len(picks))
        training, picks, training_ranges, lengths = iclabel_fit.training_epochs(raw, picks, intervals, rate)
    else:
        parts, varying = _uncropped_training_segments(raw, picks, _training_intervals(raw, spans, budget, len(picks)))
        lengths = [int(part.n_times) for part, _ in parts]
        if not parts or sum(lengths) <= len(picks):
            raise ValueError("ICA needs enough retained EEG, with continuous intervals of at least two seconds.")
        if np.count_nonzero(varying) < 2:
            raise ValueError("ICA requires at least two scalp EEG channels that vary within the retained training intervals.")
        if not varying.all():
            picks = [pick for pick, active in zip(picks, varying) if active]
            for part, _ in parts:
                part.pick(np.flatnonzero(varying))
        training_ranges = [[start, start + length] for (_, start), length in zip(parts, lengths)]
        training = mne.io.RawArray(np.concatenate([part.get_data() for part, _ in parts], axis=1),
                                   parts[0][0].info, verbose=False)
        del parts
    fit_params = {"extended": settings["method"] != "infomax", "anneal_step": settings["anneal_step"]}
    if settings["learning_rate"] is not None:
        fit_params["l_rate"] = settings["learning_rate"]
    model = mne.preprocessing.ICA(n_components=0.999999, method="infomax", random_state=97,
                                  fit_params=fit_params, max_iter=settings["max_iter"], verbose=False)
    try:
        model.fit(training, picks="eeg", reject_by_annotation=True, verbose=False)
    except RuntimeError as exc:
        if "results in 1 component" in str(exc):
            raise ValueError("ICA requires at least two independent scalp EEG signals.") from exc
        raise
    if model.n_components_ < 2:
        raise ValueError("ICA requires at least two independent scalp EEG signals.")
    sources = model.get_sources(training).get_data()
    if classified:
        sources = sources.transpose(1, 0, 2).reshape(model.n_components_, -1)
    weights = model.get_components().T
    if not np.isfinite(sources).all() or not np.isfinite(weights).all():
        raise ValueError("ICA produced nonfinite components. Check channel quality and fit settings.")
    # Spectrum uses independent continuous windows. Never include a step at a segment join.
    nperseg = min(min(lengths), max(8, round(rate * 2)))
    spectral_sum, start = 0., 0
    for length in lengths:
        freq, density = welch(sources[:, start:start + length], fs=rate, nperseg=nperseg)
        spectral_sum += length * density
        start += length
    band = freq <= 100
    trace = sources[:, :min(lengths[0], max(1, round(rate * 5)))]
    stride = max(1, math.ceil(rate / 150))
    trace = resample_poly(trace, 1, stride, axis=1) if stride > 1 else trace
    positions = [raw.info["chs"][p]["loc"][:2] if raw.info["chs"][p]["coord_frame"] == FIFF.FIFFV_COORD_HEAD
                 else [np.nan, np.nan] for p in picks]
    arrays = {"weights": weights, "xy": np.asarray(positions),
              "trace": trace, "times": training_ranges[0][0] / raw.info["sfreq"] + np.arange(trace.shape[1]) * stride / rate,
              "freq": freq[band], "psd": (spectral_sum / sum(lengths))[:, band]}
    if classified:
        arrays["iclabel_probabilities"] = iclabel_fit.probabilities(training, model)
    details = {"n_components": int(model.n_components_), "n_iter": int(model.n_iter_),
               "fit_samples": int(model.n_samples_), "sfreq": rate,
               "channels": list(model.ch_names), "training_ranges": training_ranges, "random_seed": 97,
               "verified_training_variation": True}
    if classified:
        details["source_sfreq"] = float(raw.info["sfreq"])
    return model, arrays, details


def _check_cancel(params):
    should_cancel = params.get("_fpvs_kurtosis_checkpoint_should_cancel")
    if callable(should_cancel) and should_cancel():
        raise RuntimeError("ICA preparation cancelled.")


def _input_identity(raw, picks, metadata, params):
    digest = hashlib.sha256(json.dumps(metadata, sort_keys=True, allow_nan=False).encode())
    # The scalp display and the ICA whitening projector are part of what was reviewed.
    for pick in picks:
        channel = raw.info["chs"][pick]
        xyz = np.asarray(channel["loc"][:3], dtype="<f8")
        digest.update(np.asarray(np.where(np.isfinite(xyz), xyz, np.nan), dtype="<f8"))
        digest.update(int(channel["coord_frame"]).to_bytes(4, "little", signed=True))
    for projector in raw.info["projs"]:
        if projector["active"]:
            data = projector["data"]
            digest.update(json.dumps(data["col_names"]).encode())
            digest.update(np.ascontiguousarray(data["data"], dtype="<f8"))
    minimum = np.full(len(picks), np.inf)
    maximum = np.full(len(picks), -np.inf)
    for start in range(0, raw.n_times, _APPLY_CHUNK):
        _check_cancel(params)
        chunk = raw.get_data(picks=picks, start=start, stop=min(start + _APPLY_CHUNK, raw.n_times))
        if not np.isfinite(chunk).all():
            raise ValueError("ICA requires finite EEG samples. Review the recording and its bad channels.")
        digest.update(np.ascontiguousarray(chunk, dtype="<f8"))
        np.minimum(minimum, chunk.min(axis=1), out=minimum)
        np.maximum(maximum, chunk.max(axis=1), out=maximum)
    return digest.hexdigest(), [p for p, active in zip(picks, maximum > minimum) if active]


def process_reviewed_ica(raw, params, contract, log):
    config = normalize_ica_settings(params[ICA_KEY])
    settings = ica_fit_settings(config)
    classified = settings["method"] == ICLABEL_METHOD
    if not params.get("project_root") or not params.get("_fpvs_source_file_path"):
        raise ValueError("ICA review requires an active project and an identified source recording.")
    root = Path(params["project_root"]).resolve()
    source = Path(params["_fpvs_source_file_path"]).resolve()
    revision = source_revision(source) if source.is_file() else None
    source_key = recording_source_key(root, source)
    recording_id = str(params.get("_fpvs_recording_id") or params.get("_fpvs_participant_id") or source_key)
    folder = source_folder(root, source_key)
    scalp = set(contract.scalp_channels(raw))
    excluded = set(raw.info["bads"]) | set(contract.initial_reference_channels)
    if params.get("manual_interpolation_by_recording"):
        from Main_App.processing.interpolation_methods import reviewed_manual_targets

        excluded.update(reviewed_manual_targets(raw, params, contract))
    picks = [int(i) for i in mne.pick_types(raw.info, eeg=True, exclude="bads")
             if raw.ch_names[i] in scalp and raw.ch_names[i] not in excluded]
    plan = params.get("_fpvs_source_analysis_span_plan")
    if plan is None and params.get("_fpvs_require_analysis_spans"):
        raise ValueError("ICA requires the reviewed source analysis intervals.")
    spans = relative_spans_from_plan(plan) if plan is not None else ((0, int(raw.n_times)),)
    if not spans or any(a < 0 or a >= b or b > raw.n_times for a, b in spans):
        raise ValueError("ICA requires valid retained source intervals.")
    if len(picks) < 2:
        raise ValueError("ICA requires at least two usable scalp EEG channels.")
    metadata = {"version": 1, "source": source_key, "recording": recording_id, "options": settings,
                "spans": spans, "channels": [raw.ch_names[p] for p in picks], "first": int(raw.first_samp),
                "sfreq": raw.info["sfreq"], "highpass": raw.info["highpass"], "lowpass": raw.info["lowpass"],
                "geometry": contract.geometry_fingerprint, "annotations": list(zip(raw.annotations.onset.tolist(),
                    raw.annotations.duration.tolist(), raw.annotations.description.tolist())),
                "software": [mne.__version__, np.__version__, scipy.__version__]}
    classifier = {}
    if classified:
        from Main_App.processing import iclabel_fit
        from Main_App.processing.iclabel_provenance import classifier_provenance

        iclabel_fit.validate_bandwidth(raw)
        classifier = {"iclabel": classifier_provenance()}
        metadata.update(classifier)
    input_id, picks = _input_identity(raw, picks, metadata, params)
    if len(picks) < 2:
        raise ValueError("ICA requires at least two nonconstant scalp EEG channels.")
    index = read_index(folder)
    model = None
    if index and index["input_id"] == input_id and _legacy_fit_has_training_signals(raw, index):
        if classified:
            fitted_picks = [raw.ch_names.index(name) for name in index["channels"]]
            iclabel_fit.validate_scalp(mne.pick_info(raw.info, fitted_picks, copy=True))
        try:
            # Also verify the evidence the operator used to make the decision.
            arrays = load_evidence(folder, index)
            model = load_model(folder, index)
        except (OSError, ValueError, EOFError):
            log("Rebuilding incomplete or changed ICA review artifacts.")
    if model is None:
        _check_cancel(params)
        model, arrays, details = _fit(raw, picks, settings, spans)
        _check_cancel(params)
        index = publish_fit(folder, model, arrays, {"input_id": input_id, "recording_id": recording_id,
            "label": source.name, "settings": settings, **classifier, **details})
    if revision is not None:
        confirm_source_revision(folder, index["fit_id"], source, revision)
    decision = review_for_recording(config["reviews"], recording_id)
    if not decision or decision["fit_id"] != index["fit_id"]:
        raise ValueError(f"Review ICA components for {source.name} in Guided Setup, save your decision, then rerun.")
    excluded_components = (iclabel_exclusion_for_review(arrays["iclabel_probabilities"], config["thresholds"], decision)
                           if classified else decision["exclude"])
    if any(i >= model.n_components_ for i in excluded_components) or len(excluded_components) >= model.n_components_:
        raise ValueError("ICA exclusion must refer to this fit and retain at least one fitted component.")
    if excluded_components:
        for start in range(0, raw.n_times, _APPLY_CHUNK):
            _check_cancel(params)
            stop = min(start + _APPLY_CHUNK, raw.n_times)
            if classified:
                iclabel_fit.apply_in_original_reference(raw, model, excluded_components, start, stop)
            else:
                model.apply(raw, exclude=excluded_components, start=start, stop=stop, verbose=False)
    log(f"ICA {settings['method']} for {source.name}: fit {index['fit_id']}, excluded {excluded_components}.")
