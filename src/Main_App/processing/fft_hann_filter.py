"""Zero-phase FFT bandpass with the Letswave 6 frequency grid and Hann ramps."""
from __future__ import annotations


def bandpass_mask(n, rate, high_pass, low_pass):
    """Return real-FFT gains for an unpadded contiguous signal segment."""
    import numpy as np

    df = rate / n
    mask = np.ones(n // 2 + 1)
    if high_pass:
        low = int(np.floor(high_pass / df + .5))
        width = min(low, int(.01 / df))
        mask[:low + 1] = 0
        if width:
            mask[low + 1 - width:low + 1] = np.hanning(2 * width + 2)[1:width + 1]
    if low_pass is not None:
        high = int(np.floor(low_pass / df + .5))
        width = int(1 / df)
        mask[high:] = 0
        if width:
            count = min(width, len(mask) - high)
            mask[high:high + count] = np.hanning(2 * width + 2)[width + 1:width + 1 + count]
    return mask


def filter_segment(data, mask):
    """Filter one or more real channels using a shared gain vector."""
    from scipy.fft import irfft, rfft

    return irfft(rfft(data, axis=-1) * mask, n=data.shape[-1], axis=-1)


def apply_to_recording(context):
    """Filter admitted EEG in place, respecting acquisition and concatenation boundaries."""
    import mne
    import numpy as np
    from mne.annotations import _annotations_starts_stops

    from Main_App.processing.temporal_filters import FFT_HANN_METHOD, validate_filter_edges
    from Main_App.processing.pipeline_plan import PipelineExecutionError

    raw = context.raw
    rate = float(raw.info["sfreq"])
    high, low = context.high_pass or None, context.low_pass
    context.effective_low_pass_for_notch = None
    context.filter_info_to_preserve = {}
    try:
        validate_filter_edges(FFT_HANN_METHOD, high, low, source_rate=rate, target_rate=context.downsample_rate or rate)
        if high is None and low is None:
            return
        starts, stops = _annotations_starts_stops(raw, ("edge", "bad_acq_skip"), invert=True)
        picks = mne.pick_types(raw.info, eeg=True, exclude=[])
        for start, stop in zip(starts, stops, strict=True):
            if stop <= start:
                continue
            mask = bandpass_mask(stop - start, rate, high, low)
            for ch in picks:
                block = raw._data[ch, start:stop]
                if not np.isfinite(block).all():
                    raise ValueError(f"Non-finite EEG samples in channel {raw.ch_names[ch]}.")
                block[:] = filter_segment(block, mask)
        with raw.info._unlock():
            if high is not None:
                raw.info["highpass"] = max(high, raw.info["highpass"])
                context.filter_info_to_preserve["highpass"] = raw.info["highpass"]
            if low is not None:
                raw.info["lowpass"] = min(low, raw.info["lowpass"])
                context.filter_info_to_preserve["lowpass"] = raw.info["lowpass"]
    except (ValueError, RuntimeError) as exc:
        raise PipelineExecutionError(f"FFT filtering failed for {context.filename_for_log}: {exc}") from exc
    context.log_func(f"Applied the Letswave 6 FFT filter to {context.filename_for_log} ({high}–{low} Hz).")
