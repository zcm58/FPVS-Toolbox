"""Fit and apply explicitly reviewed ICA in the acquisition reference on scalp EEG."""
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
from Main_App.processing.ica_review_store import load_evidence, load_model, publish_fit, read_index, source_folder
from Main_App.processing.ica_settings import ICA_KEY, normalize_ica_settings, review_for_recording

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


def _uncropped_training_segments(raw, picks, intervals):
    rate = raw.info["sfreq"]
    info = mne.pick_info(raw.info, picks, copy=True)
    parts = []
    for start, stop in intervals:
        data = raw.get_data(picks=picks, start=start, stop=stop, reject_by_annotation="NaN", verbose=False)
        good = np.all(np.isfinite(data), axis=0)
        # MNE masks positive BAD spans above. Also honor acquisition edges, including zero-duration joins.
        edges = set()
        for onset, duration, description in zip(raw.annotations.onset, raw.annotations.duration, raw.annotations.description):
            if not str(description).lower().startswith(("edge", "bad boundary")):
                continue
            bounds = [int(round((time - raw.first_time) * rate)) - start for time in (onset, onset + duration)]
            left, right = np.clip(bounds, 0, stop - start)
            good[left:right] = False
            edges.add(int(left))
        boundaries = np.flatnonzero(np.diff(good.astype(int), prepend=0, append=0))
        for left, right in boundaries.reshape(-1, 2):
            cuts = [left, *sorted(point for point in edges if left < point < right), right]
            for lo, hi in zip(cuts, cuts[1:]):
                if hi - lo < max(16, math.ceil(2 * rate)):
                    continue
                part = mne.io.RawArray(data[:, lo:hi].copy(), info, verbose=False)
                if part.info["highpass"] < 1.0:
                    part.filter(1., None, method="iir", iir_params={"order": 4, "ftype": "butter"},
                                picks="eeg", verbose=False)
                parts.append((part, start + int(lo)))
    return parts


def _fit(raw, picks, settings, spans):
    rate = float(raw.info["sfreq"])
    if rate <= 2:
        raise ValueError("ICA requires a sampling rate above 2 Hz for the training high-pass.")
    budget = min(_MAX_TRAIN_SAMPLES, _MAX_TRAIN_VALUES // len(picks))
    parts = _uncropped_training_segments(raw, picks, _ranges(spans, budget, rate))
    lengths = [int(part.n_times) for part, _ in parts]
    if not parts or sum(lengths) <= len(picks):
        raise ValueError("ICA needs enough retained EEG, with continuous intervals of at least two seconds.")
    first_start = parts[0][1]
    training_ranges = [[start, start + length] for (_, start), length in zip(parts, lengths)]
    training = mne.io.RawArray(np.concatenate([part.get_data() for part, _ in parts], axis=1),
                               parts[0][0].info, verbose=False)
    del parts
    fit_params = {"extended": settings["method"] == "extended_infomax", "anneal_step": settings["anneal_step"]}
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
              "trace": trace, "times": first_start / rate + np.arange(trace.shape[1]) * stride / rate,
              "freq": freq[band], "psd": (spectral_sum / sum(lengths))[:, band]}
    details = {"n_components": int(model.n_components_), "n_iter": int(model.n_iter_),
               "fit_samples": int(model.n_samples_), "sfreq": rate,
               "channels": list(model.ch_names), "training_ranges": training_ranges, "random_seed": 97}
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
    settings = normalize_ica_settings(params[ICA_KEY])
    reviews = settings.pop("reviews")
    if not params.get("project_root") or not params.get("_fpvs_source_file_path"):
        raise ValueError("ICA review requires an active project and an identified source recording.")
    root = Path(params["project_root"]).resolve()
    source = Path(params["_fpvs_source_file_path"]).resolve()
    locator = source.relative_to(root).as_posix() if source.is_relative_to(root) else str(source)
    source_key = hashlib.sha256(locator.encode()).hexdigest()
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
    input_id, picks = _input_identity(raw, picks, metadata, params)
    if len(picks) < 2:
        raise ValueError("ICA requires at least two nonconstant scalp EEG channels.")
    index = read_index(folder)
    model = None
    if index and index["input_id"] == input_id:
        try:
            # Also verify the evidence the operator used to make the decision.
            load_evidence(folder, index)
            model = load_model(folder, index)
        except (OSError, ValueError, EOFError):
            log("Rebuilding incomplete or changed ICA review artifacts.")
    if model is None:
        _check_cancel(params)
        model, arrays, details = _fit(raw, picks, settings, spans)
        _check_cancel(params)
        index = publish_fit(folder, model, arrays, {"input_id": input_id, "recording_id": recording_id,
            "label": source.name, "settings": settings, **details})
    decision = review_for_recording(reviews, recording_id)
    if not decision or decision["fit_id"] != index["fit_id"]:
        raise ValueError(f"Review ICA components for {source.name} in Guided Setup, save your decision, then rerun.")
    excluded_components = decision["exclude"]
    if any(i >= model.n_components_ for i in excluded_components) or len(excluded_components) >= model.n_components_:
        raise ValueError("ICA exclusion must refer to this fit and retain at least one fitted component.")
    if excluded_components:
        for start in range(0, raw.n_times, _APPLY_CHUNK):
            _check_cancel(params)
            model.apply(raw, exclude=excluded_components, start=start,
                        stop=min(start + _APPLY_CHUNK, raw.n_times), verbose=False)
    log(f"ICA {settings['method']} for {source.name}: fit {index['fit_id']}, excluded {excluded_components}.")
