"""Reconstruct continuous preprocessing for Rifon Experiment 2.

The deposited LW6 history begins with the import of an LW5 file whose name
records downsampling to 512 Hz, band-pass filtering and a notch. Rifon's
Experiment 1 methods specify an FFT band-pass (0.1–100 Hz). Section 3.3
describes different stimulation frequencies for Experiment 2 and does not
document its filter settings. The archive README describes fourth-order Butterworth
0.05–100 Hz; the early filter history/continuous intermediate is not supplied.
The accepted reconstruction uses the Experiment 1 FFT cutoffs and compares
historical LW5 GUI transition widths with widths inferred from the condition-50
spectrum on EXG5, C1, Fz, O2 and AF3. A 50-Hz notch with harmonics at 100 and
150 Hz reconstructs the spectrum. The 150-Hz notch acts only on numerical noise
left by the band-pass file round trip. The first epoch window and codes are
in the saved LW6 history.

Method: https://research.dial.uclouvain.be/server/api/core/bitstreams/9fe56a91-8b85-47d1-8a48-ad759f65918e/content
LW5 source and GUI settings (2017):
https://github.com/NOCIONS/Letswave5/tree/d56679cf23c9eaca6e33044f8b7d9afb75ffb3c8/LW
https://github.com/NOCIONS/Letswave5/tree/d56679cf23c9eaca6e33044f8b7d9afb75ffb3c8/GLW
See LW_downsample, LW_buildFFTbandpass, LW_FFTnotch, LW_save, LW_load,
GLW_FFTfilter.fig and GLW_FFTmultinotch.fig.
Epoch indexing (2016):
https://github.com/NOCIONS/letswave6/blob/640f59ce40ead8323ccd8f6306d56ca69f9de7f1/RLW/RLW_segmentation.m
"""

import numpy as np
from scipy.fft import irfft, rfft


REFERENCE_INFORMED_WIDTHS = (0.05, 5.0, 0.5)
LW5_GUI_WIDTHS = (0.25, 1.0, 1.0)


def _fft_bandpass(sample_count, sample_rate, low, high, low_width, high_width):
    """Nonnegative half of the real, even transfer vector in LW_buildFFTbandpass."""
    step = 1 / (sample_count / sample_rate)
    # LW5 applies fix(frequency/df + 1), then indexes dx + 1 in MATLAB.
    # The represented boundary is one bin higher than floor(frequency/df).
    lo, hi = (int(freq / step + 1) for freq in (low, high))
    left = min(int(low_width / step), lo)
    right = int(high_width / step)
    mask = np.ones(sample_count // 2 + 1)
    mask[:lo + 1] = 0
    if left:
        # MATLAB hanning(2*w) excludes both zero endpoints.
        mask[lo + 1 - left : lo + 1] = np.hanning(2 * left + 2)[1 : left + 1]
    mask[hi:] = 0
    if right:
        mask[hi : hi + right] = np.hanning(2 * right + 2)[right + 1 : -1]
    return mask


def _reviewed_events(raw_header, reference_header, event_labels, condition):
    # LW_segmentation takes matching raw markers in their original order. The saved
    # one-based arrange_epochs selection indexes this joint sequence, before separating
    # conditions. Selections can commute with spatial operations on individual trials.
    events = [e for e in raw_header["events"] if e["code"] in event_labels and e["epoch"] == 1]
    retained = np.arange(1, len(events) + 1)
    for item in reference_header["history"]:
        step = item["configuration"]
        if step["gui_info"]["function_name"] == "LW_arrange_epochs":
            indices = np.atleast_1d(step["parameters"]["epoch_idx"]).astype(int)
            if len(set(indices)) != len(indices) or np.any((indices < 1) | (indices > len(retained))):
                raise ValueError("Invalid saved one-based epoch selection.")
            retained = retained[indices - 1]
    selected = [int(i) for i in retained if events[i - 1]["code"] == condition]
    latencies = [float(events[i - 1]["latency"]) for i in selected]
    return retained.tolist(), selected, latencies


def preprocess(raw_2d, raw_header, reference_header, *, condition="50", use_gui_defaults=False, checkpoint=None):
    """Return the reviewed condition epochs in raw channel order and their selection history.

    raw_2d is the original channel-by-sample array in stored units. Headers are
    the dictionaries from scipy.io.loadmat(..., simplify_cells=True)['header'].
    use_gui_defaults selects the initial, independent GUI-width reconstruction.
    """
    raw = np.asarray(raw_2d)
    if (raw.ndim != 2 or raw.shape[0] != 73 or raw_header["xstep"] != 1 / 2048
            or tuple(raw_header["datasize"]) != (1, 73, 1, 1, 1, raw.shape[1])):
        raise ValueError("Expected the original 73-channel, 2048-Hz XP2 recording.")
    participant = raw_header["name"].split("_", 1)[0]
    if f"ds512 {participant} DL" not in reference_header["name"]:
        raise ValueError("The raw recording and the processing history identify different participants.")
    segment, = (
        item["configuration"]["parameters"] for item in reference_header["history"]
        if item["configuration"]["gui_info"]["function_name"] == "LW_segmentation"
    )
    if list(segment["event_labels"]) != ["50", "51"]:
        raise ValueError("Unexpected first segmentation event labels in the released history.")
    if condition not in segment["event_labels"] or f"epb2 {condition} " not in reference_header["name"]:
        raise ValueError(f"The archived spectrum header does not match condition {condition}.")
    sample_rate = 512
    epoch_start = float(segment["x_start"])
    epoch_length = int(np.floor(segment["x_duration"] * sample_rate + 0.5))
    retained, selected, latencies = _reviewed_events(raw_header, reference_header, segment["event_labels"], condition)
    starts = [
        int(np.floor((t + epoch_start - raw_header["xstart"]) * sample_rate + 0.5))
        for t in latencies
    ]
    continuous = raw[:, ::4]
    sample_count = continuous.shape[1]
    if (not starts or epoch_start != -2 or epoch_length != 33_792
            or any(i < 0 or i + epoch_length > sample_count for i in starts)):
        raise ValueError(f"Expected complete 66-second condition-{condition} epochs.")

    widths = LW5_GUI_WIDTHS if use_gui_defaults else REFERENCE_INFORMED_WIDTHS
    low_width, high_width, notch_width = widths
    bandpass = _fft_bandpass(sample_count, sample_rate, 0.1, 100, low_width, high_width)
    notch = np.ones_like(bandpass)
    for frequency in (50, 100, 150):
        notch *= 1 - _fft_bandpass(
            sample_count, sample_rate, frequency, frequency, notch_width, notch_width
        )

    epochs = np.empty((len(starts), len(raw), epoch_length), dtype=np.float32)
    for channel, signal in enumerate(continuous):
        if checkpoint is not None:
            checkpoint()
        # FFT of the entire continuous record, no padding. Separate inverses
        # preserve LW_save's single-precision round trip between operations.
        decimated = signal.astype(np.float64)
        filtered = irfft(rfft(decimated) * bandpass, n=sample_count).astype(np.float32)
        filtered = irfft(rfft(filtered.astype(np.float64)) * notch, n=sample_count)
        for trial, start in enumerate(starts):
            epochs[trial, channel] = filtered[start : start + epoch_length]

    return epochs, {
        "participant": participant,
        "retained_epochs_one_based": retained,
        "selected_epochs_one_based": selected,
        "raw_sample_rate_hz": 2048,
        "downsampled_rate_hz": sample_rate,
        "decimation_stride": 4,
        "continuous_samples_after_downsampling": sample_count,
        "bandpass_hz": [0.1, 100],
        "notch_centers_hz": [50, 100, 150],
        "frequency_settings_evidence": (
            "The XP2 history names downsampling to 512 Hz, bandpass and notch. "
            "The archive README describes a fourth-order 0.05–100 Hz Butterworth. "
            "This reconstruction uses an FFT bandpass; the original continuous filter history is absent. "
            "The FFT bandpass cutoffs come from Experiment 1. The number and locations "
            "of the notches are reconstructed. A third notch falls outside the passband."
        ),
        "transition_widths_source": "lw5_gui_defaults" if use_gui_defaults else "reference_informed",
        "transition_widths_hz": {
            "bandpass_low": low_width, "bandpass_high": high_width, "notch": notch_width,
        },
        "filter_domain": "FFT of whole continuous record, no padding",
        "condition": condition,
        "event_latencies_s": latencies,
        "epoch_start_offset_s": epoch_start,
        "epoch_start_samples_512hz_zero_based": starts,
        "epoch_length_samples": epoch_length,
    }
