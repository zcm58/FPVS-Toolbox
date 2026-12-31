"""Onset-locked epochs sampled directly from the filtered native recording."""
from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from math import ceil, floor, isfinite
from pathlib import Path
from types import SimpleNamespace


ONSET_METHOD = "onset_relative_linear_v1"
ONSET_KEY = "onset_epoch"
ACQUIRED_REFERENCE = "keep_acquired_reference_v1"


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number.")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite number.") from exc
    if not isfinite(number):
        raise ValueError(f"{name} must be a finite number.")
    return number


def _integer(value, name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    return value


def normalize_onset_epoch(value):
    fields = {"offset_seconds", "source_sample_offset", "sample_count"}
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError("Set the onset time offset, native sample offset and output sample count.")
    count = _integer(value["sample_count"], "Epoch sample count")
    if count < 2:
        raise ValueError("An onset-locked epoch requires at least two output samples.")
    return {"offset_seconds": _number(value["offset_seconds"], "Epoch offset"),
            "source_sample_offset": _integer(value["source_sample_offset"], "Native sample offset"),
            "sample_count": count}


def uses_onset_epochs(settings):
    return settings.get("processing_pipeline", {}).get("methods", {}).get("epoching") == ONSET_METHOD


def uses_acquired_reference(settings):
    return settings.get("processing_pipeline", {}).get("methods", {}).get("initial_reference") == ACQUIRED_REFERENCE


def keep_acquired_reference(context):
    context.params["_fpvs_initial_reference_mode"] = "as_acquired"
    context.log_func(f"Retained the acquired reference before filtering {context.filename_for_log}.")


def validate_onset_settings(settings):
    """Resolve one trial-file sampling request and reject unavailable review stages."""
    from Main_App.projects.experimental_qc_settings import normalize_raw_spectral_screening_settings

    if not uses_onset_epochs(settings):
        raise ValueError("Select the onset-relative epoch method in Guided Setup.")
    spec = normalize_onset_epoch(settings.get(ONSET_KEY))
    rate = _number(settings.get("downsample_rate", settings.get("downsample")), "Epoch sampling rate")
    if rate <= 0:
        raise ValueError("Epoch sampling rate must be positive.")
    unsupported = [title for key, title in (
        ("raw_signal_screening_enabled", "raw signal screening"),
        ("auto_detect_removed_electrodes", "automatic removed-electrode detection"),
        ("kurtosis_screening_enabled", "kurtosis review"),
        ("ica_artifact_review", "ICA review"),
        ("manual_interpolation_by_recording", "manual repair"),
        ("_fpvs_condition_interpolation_requests", "condition repairs"),
        ("condition_specific_interpolation_enabled", "condition-specific repair"),
        ("interpolation_burden_review_enabled", "interpolation burden review"),
        ("manual_removed_electrodes_enabled", "manual electrode removal"),
    ) if settings.get(key)]
    if normalize_raw_spectral_screening_settings(settings.get("raw_spectral_screening")).enabled:
        unsupported.append("raw spectral screening")
    if unsupported:
        raise ValueError("Trial-file onset epochs require disabling " + ", ".join(unsupported) + " in Guided Setup.")
    return spec, rate


def _event_sample(raw, code, stim):
    import numpy as np
    from Main_App.io.pipeline_events import canonical_recording_events

    code = _integer(code, "Onset code")
    if code <= 0:
        raise ValueError("Choose a positive onset code.")
    admitted = canonical_recording_events(raw)
    if admitted is not None:
        samples = admitted[admitted[:, 2] == code, 0] - raw.first_samp
    else:
        # In BioSemi's 24-bit Status word the low 16 bits are the trigger inputs.
        if not 0 < code <= 65535:
            raise ValueError("BioSemi onset codes must fit the 16 digital input bits.")
        signal = raw.get_data(picks=[stim])[0]
        # Limit the float and integer workspaces to one block. Find edges on
        # the complete boolean trace so a pulse spanning two blocks stays one.
        active = np.empty(signal.size, dtype=bool)
        for start in range(0, signal.size, 65536):
            block = signal[start:start + 65536]
            if not np.isfinite(block).all() or np.any(block != np.trunc(block)):
                raise ValueError("The Status channel must contain finite integer digital words.")
            words = block.astype(np.int64)
            words &= 0xffff
            np.equal(words, code, out=active[start:start + len(block)])
        active[1:] &= ~active[:-1]
        samples = np.flatnonzero(active)
    if len(samples) != 1:
        raise ValueError(f"Expected one onset for code {code} per trial file, found {len(samples)}.")
    return int(samples[0])


def _grid(raw, onset, spec, rate):
    from mne.annotations import _annotations_starts_stops

    source_rate = float(raw.info["sfreq"])
    if rate > source_rate:
        raise ValueError("The onset-epoch output rate cannot exceed the native sampling rate.")
    try:
        first = onset + spec["offset_seconds"] * source_rate + spec["source_sample_offset"]
        last = first + (spec["sample_count"] - 1) * (source_rate / rate)
    except OverflowError as exc:
        raise ValueError("The requested onset-locked epoch exceeds the available recording.") from exc
    # Rounding a decimal offset or a rate ratio can move an integral endpoint
    # one sample across a recording edge or an acquisition gap.
    native = Fraction(str(source_rate))
    start = onset + spec["source_sample_offset"] + native * Fraction(str(spec["offset_seconds"]))
    stop = start + (spec["sample_count"] - 1) * native / Fraction(str(rate))
    # MNE can expose a NumPy integer. Fraction's cross-product with a long
    # decimal denominator must use Python integers to avoid int64 overflow.
    if not isfinite(first) or not isfinite(last) or start < 0 or stop > int(raw.n_times) - 1:
        raise ValueError("The requested onset-locked epoch extends beyond the available recording.")
    # Preserve the existing interpolation arithmetic for fractional coordinates.
    if start.denominator == 1:
        first = float(start)
    if stop.denominator == 1:
        last = float(stop)
    # Include the samples needed for interpolation and the interval linking
    # the marker to the crop. A discontinuity there breaks marker alignment.
    left, right = min(onset, floor(start)), max(onset, ceil(stop))
    starts, stops = _annotations_starts_stops(raw, ("edge", "bad_acq_skip", "bad boundary"))
    if any(start <= right and stop > left for start, stop in zip(starts, stops)):
        raise ValueError("An acquisition discontinuity separates the onset or crosses the requested epoch.")
    return dict(source_onset_sample=int(raw.first_samp + onset), source_first_samp=int(raw.first_samp),
                source_start_coordinate=float(raw.first_samp + first), source_last_coordinate=float(raw.first_samp + last),
                source_sfreq_hz=source_rate, output_rate_hz=rate, N_used=spec["sample_count"],
                crop_mode=ONSET_METHOD, **spec)


def _sample_epoch(raw, grid):
    import mne
    import numpy as np

    first = grid["source_start_coordinate"] - grid["source_first_samp"]
    coords = first + np.arange(grid["N_used"]) * (grid["source_sfreq_hz"] / grid["output_rate_hz"])
    last = grid["source_last_coordinate"]
    if float(last).is_integer():
        coords[-1] = last - grid["source_first_samp"]
    samples = coords.astype(np.intp)
    following = np.ceil(coords).astype(np.intp)
    lower = floor(first)
    # An integral last point needs no following sample from the recording.
    upper = int(following[-1]) + 1
    picks = mne.pick_types(raw.info, eeg=True, exclude=[])
    if not len(picks):
        raise ValueError("The recording has no retained EEG channels to sample.")
    # A prepared Raw already owns the filtered native samples. Keep lazy
    # recordings on MNE's reader and never modify either source.
    if raw.preload:
        values = raw._data[:, lower:upper]
        rows = picks
    else:
        values = raw.get_data(picks=picks, start=lower, stop=upper)
        rows = range(len(picks))
    index = samples - lower
    right = following - lower
    fraction = coords - samples
    # Preserve the layout of the previous indexed expression, including a
    # single retained channel, while limiting temporaries to one row.
    order = "F" if len(picks) > 1 else "C"
    output = np.empty((len(picks), len(coords)), dtype=np.result_type(values, fraction), order=order)
    for channel, pick in enumerate(rows):
        source = values[pick]
        left = source[index]
        sampled = left + fraction * (source[right] - left)
        if not np.isfinite(sampled).all():
            raise ValueError("The onset-locked EEG epoch contains non-finite samples.")
        output[channel] = sampled
    info = mne.pick_info(raw.info, picks)
    with info._unlock():
        info["sfreq"] = grid["output_rate_hz"]
    return output, info


def _inspect(raw, settings, code, stim, spec, rate):
    from Main_App.processing.temporal_filters import validate_recording_filter

    source_rate = float(raw.info["sfreq"])
    validate_recording_filter({**settings, "downsample_rate": rate}, source_rate)
    low_pass = settings.get("low_pass")
    if low_pass is None:
        low_pass = raw.info["lowpass"]
    if rate < source_rate and (low_pass is None or not 0 < low_pass <= rate / 2):
        raise ValueError("Linear epoch downsampling requires a low-pass cutoff at or below the output Nyquist frequency.")
    onset = _event_sample(raw, code, stim)
    return _grid(raw, onset, spec, rate)


def inspect_recording_epoch(path: Path, settings: dict, onset_code: int):
    """Inspect the same admitted recording and native onset as the processing pass."""
    from Main_App.io.acquisition_metadata import source_load_kwargs
    from Main_App.io.load_utils import open_preflight_eeg_file

    spec, rate = validate_onset_settings(settings)
    args = source_load_kwargs(settings)
    with open_preflight_eeg_file(SimpleNamespace(log=lambda _: None), str(path),
                                 acquisition_settings=settings, raise_on_error=True, **args) as raw:
        if raw is None:
            raise ValueError(f"Could not admit trial recording {path}.")
        return _inspect(raw, settings, onset_code, args["stim_channel"], spec, rate)


def prepare_recording_epoch(path: Path, settings: dict, onset_code: int, log=lambda _: None):
    """Run ordinary recording admission and registered preprocessing before extracting one trial."""
    import mne
    import numpy as np
    import pandas as pd
    from Main_App.io.acquisition_metadata import resolve_recording_contract, source_load_kwargs
    from Main_App.io.load_utils import load_eeg_file
    from Main_App.processing.pipeline_plan import resolve_pipeline_plan
    from Main_App.processing.preprocess import perform_preprocessing

    spec, rate = validate_onset_settings(settings)
    args = source_load_kwargs(settings)
    params = {**settings, "downsample_rate": rate}
    # The native EEG grid must survive until marker-relative interpolation. Keep
    # the configured output rate in the procedure identity and filter-edge check.
    plan = resolve_pipeline_plan(params)
    with load_eeg_file(SimpleNamespace(log=log), str(path), preload_in_memory=True, raise_on_error=True,
                       acquisition_settings=params, **args) as raw:
        policy = resolve_recording_contract(params, raw)
        policy.validate(raw, params)
        grid = _inspect(raw, params, onset_code, args["stim_channel"], spec, rate)
        source_length = raw.n_times
        processed, _ = perform_preprocessing(raw, params, log, Path(path).name, recording_contract=policy)
        if processed is None:
            raise ValueError(f"{Path(path).name}: {params.get('_fpvs_preprocessing_error', 'Preprocessing failed.')}")
        if (processed.n_times != source_length or processed.first_samp != grid["source_first_samp"]
                or processed.info["sfreq"] != grid["source_sfreq_hz"]):
            raise ValueError("Preprocessing changed the native grid before onset-locked sampling.")
        if rate < grid["source_sfreq_hz"] and not 0 < processed.info["lowpass"] <= rate / 2:
            raise ValueError("The prepared recording's low-pass cutoff does not support the requested output rate.")
        output, info = plan.execute("epoching", _sample_epoch, processed, grid)
        metadata = {**grid, "onset_code": onset_code}
        epochs = mne.EpochsArray(output[None], info, events=np.array([[0, 0, onset_code]]),
                                 event_id={"onset": onset_code}, tmin=0, baseline=None,
                                 metadata=pd.DataFrame([metadata]), verbose=False)
        notch_centers = params["_fpvs_fft_multinotch_applied_centers_hz"] if params.get("line_noise_filter_enabled", True) else []
        return epochs, {**metadata, "geometry": params["_fpvs_geometry"], "pipeline": plan.to_config(),
                        "applied_notch_centers_hz": notch_centers}
