"""Replay the published Rifon XP2 participant 301 spatial decisions.

The reference header (https://osf.io/jesy8/) records the participant-specific
ICA matrices and kept components, electrode repairs, reference and epoch crop.
It is an input to this replay. The reference amplitude values are never read.
Source study: https://doi.org/10.1016/j.cortex.2026.01.011.
Letswave functions at the time of publication:
https://github.com/NOCIONS/letswave6/tree/7680c65d48b974e6dae6c207128d70b017250b68/RLW
"""

import numpy as np


def _loaded_signal(values, file_roundtrip):
    """Model CLW_save's single-precision data and CLW_load's double arithmetic."""
    if file_roundtrip:
        values = np.asarray(values, dtype=np.float32)
    return np.asarray(values, dtype=np.float64)


def apply_author_decisions(epochs, raw_header, reference_header, *, condition="50", file_roundtrip=True):
    """Return the mean time waveform in µV, channel labels, and replay details.

    `epochs` must contain the three trials from the selected condition, in source order,
    with raw channel order, 512 Hz sampling and a start time of -2 seconds.
    Both headers are decoded using scipy.io.loadmat(..., simplify_cells=True).
    Set file_roundtrip=False for the continuous double-precision sensitivity
    check. The released headers cannot establish which intermediate results
    were actually saved and reloaded.
    """
    history = [step["configuration"] for step in reference_header["history"]]
    steps = {}
    for step in history:
        name = step["gui_info"]["function_name"]
        steps.setdefault(name, []).append(step["parameters"])

    raw_labels = [channel["labels"] for channel in raw_header["chanlocs"]]
    labels = list(steps["LW_arrange_channels"][0]["channel_lbl"])
    if labels != [ch["labels"] for ch in reference_header["chanlocs"]]:
        raise ValueError("ICA channel order differs from the published spectrum")
    if raw_labels != [*labels, "Status"] or len(labels) != 72:
        raise ValueError("Expected the 72 participant 301 channels followed by Status")

    rate = 512
    first = steps["LW_segmentation"][0]
    second = steps["LW_segmentation2"][0]
    if condition not in second["event_labels"] or f"epb2 {condition} " not in reference_header["name"]:
        raise ValueError(f"The saved segmentation does not match condition {condition}.")
    epoch_samples = round(first["x_duration"] * rate)
    crop_start = round((second["x_start"] - first["x_start"]) * rate)
    crop_samples = round(second["x_duration"] * rate)
    crop_stop = crop_start + crop_samples
    # The 2016–2025 segmentation code used a half-open interval. The archived
    # FFT bin width and bin count also specify exactly 30,720 input samples.
    if (first["x_start"], crop_start, crop_samples) != (-2, 2048, 30720):
        raise ValueError("Unexpected participant 301 epoch bounds")
    trials = np.asarray(epochs)
    if trials.shape != (3, len(raw_labels), epoch_samples):
        raise ValueError(f"Expected three {epoch_samples}-sample, 73-channel condition-{condition} trials")
    fft = steps["LW_FFT"][0]
    if (fft["output"], fft["normalize"], fft["half_spectrum"]) != ("amplitude", 2, 1):
        raise ValueError("The author reference is not a one-sided 2/N amplitude spectrum")
    if (reference_header["xstep"] != rate / crop_samples
            or reference_header["datasize"][-1] != crop_samples // 2):
        raise ValueError("The reference frequency axis disagrees with the crop")

    # RLW_ICA_apply_filter zeros the columns of the mixing matrix whose
    # one-based indices are absent from IC_list. No extra centering is done.
    ica = steps["LW_ICA_apply_filter"][0]
    mixing = np.array(ica["ICA_mm"], dtype=np.float64, copy=True)
    unmixing = np.asarray(ica["ICA_um"], dtype=np.float64)
    retained = np.asarray(ica["IC_list"], dtype=int)
    n_channels = len(labels)
    if mixing.shape != (n_channels, n_channels) or unmixing.shape != mixing.shape:
        raise ValueError("Unexpected ICA dimensions for participant 301")
    excluded = np.setdiff1d(np.arange(1, n_channels + 1), retained)
    if np.unique(retained).size != retained.size or np.any((retained < 1) | (retained > n_channels)):
        raise ValueError("The saved ICA component indices contain duplicates or are out of range")
    mixing[:, excluded - 1] = 0

    repairs = [(repair["channel_to_interpolate"], list(repair["channels_to_average"]))
               for repair in steps["LW_interpolate_channel"]]
    reference = steps["LW_rereference"][0]
    reference_rows = [labels.index(name) for name in reference["reference_list"]]
    apply_rows = [labels.index(name) for name in reference["apply_list"]]
    if steps["LW_average_epochs"][0]["operation"] != "average":
        raise ValueError(f"Expected the arithmetic mean of condition-{condition} trials")

    summed = np.zeros((n_channels, crop_samples), dtype=np.float64)
    for trial in trials:
        # The published channel selection drops only the final Status row.
        arranged = _loaded_signal(trial[:-1], file_roundtrip)
        cleaned = _loaded_signal(mixing @ (unmixing @ arranged), file_roundtrip)
        for target, neighbors in repairs:
            repaired = cleaned[[labels.index(n) for n in neighbors]].mean(axis=0)
            # Only the target row changed in this single-channel repair step.
            cleaned[labels.index(target)] = _loaded_signal(repaired, file_roundtrip)
        common = cleaned[reference_rows].mean(axis=0)
        cleaned[apply_rows] -= common
        # Referencing and the following sample-only crop share one roundtrip.
        summed += _loaded_signal(cleaned[:, crop_start:crop_stop], file_roundtrip)

    info = {
        "excluded_ica_components_one_based": excluded.tolist(),
        "interpolated_channels_and_neighbors": dict(repairs),
        "reference_channels": list(reference["reference_list"]),
        "reference_applied_to": list(reference["apply_list"]),
        "dropped_raw_channels": ["Status"],
        "crop_start_in_epoch_samples": crop_start,
        "crop_samples": crop_samples,
        "condition": condition,
        "averaged_trials": len(trials),
        "sampling_frequency_hz": rate,
        "frequency_step_hz": float(reference_header["xstep"]),
        "one_sided_amplitude_normalization": "2/N including DC, excluding Nyquist",
        "lw6_intermediate_file_roundtrip": file_roundtrip,
    }
    return _loaded_signal(summed / len(trials), file_roundtrip), labels, info
