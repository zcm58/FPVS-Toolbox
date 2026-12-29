"""Shared filter design bounds, FIR duration, and versioned Butterworth methods."""
from __future__ import annotations

from collections.abc import Mapping
from functools import partial
import math
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from Main_App.processing.pipeline_plan import PipelineMethod
    from Main_App.processing.preprocessing_context import PreprocessingContext


FIR_METHOD = "fir_hamming_zero_double_v1"
FFT_HANN_METHOD = "fft_hann_lw6_v1"
FIR_EDGE_VERSION = "mne_fir_nominal_edges_v1"
FIR_TRANSITION_HZ = 0.1
BUTTERWORTH_ORDERS = {f"butterworth_order{order}_zero_phase_v1": order for order in (2, 4, 6)}


def temporal_filter_methods() -> tuple[PipelineMethod, ...]:
    from Main_App.processing.pipeline_plan import PipelineMethod
    from Main_App.processing.fft_hann_filter import apply_to_recording

    return tuple(
        PipelineMethod("temporal_filter", method_id, f"Butterworth IIR · order {order} · zero phase",
                       partial(_apply_butterworth, order=order))
        for method_id, order in BUTTERWORTH_ORDERS.items()
    ) + (PipelineMethod("temporal_filter", FFT_HANN_METHOD, "FFT bandpass · Letswave 6", apply_to_recording),)


def selected_temporal_filter(settings: Mapping[str, Any]) -> str:
    from Main_App.processing.pipeline_plan import PIPELINE_SETTINGS_KEY, resolve_pipeline_plan

    if PIPELINE_SETTINGS_KEY not in settings:
        return FIR_METHOD
    return next(method.method_id for method in resolve_pipeline_plan(settings).methods
                if method.stage_id == "temporal_filter")


def filter_edge_version(settings: Mapping[str, Any]) -> str:
    method = selected_temporal_filter(settings)
    return FIR_EDGE_VERSION if method == FIR_METHOD else method


def fir_requested(settings: Mapping[str, Any]) -> bool:
    high = settings.get("high_pass")
    enabled = (high is not None and float(high) > 0) or settings.get("low_pass") is not None
    return enabled and selected_temporal_filter(settings) == FIR_METHOD


def fir_filter_length(source_rate: float, target_rate: float | None) -> int:
    """Retain the historic kernel, including the 33 s minimum for a 0.1 Hz transition."""
    reference_rate = min(target_rate, 256.0) if target_rate and target_rate > 0 else 256.0
    if source_rate <= reference_rate:
        return 8449
    length = round(8448 * (source_rate / reference_rate)) + 1
    return length if length % 2 else length + 1


def validate_filter_edges(method: str, high: float | None, low: float | None, *,
                          source_rate: float | None = None, target_rate: float | None = None) -> None:
    """Check the nominal edges, and the fixed FIR transition where the source grid is known."""
    if any(edge is not None and not math.isfinite(edge) for edge in (high, low)):
        raise ValueError("Filter cutoffs must be finite numbers.")
    if (high is not None and high < 0) or (low is not None and low <= 0):
        raise ValueError("The high-pass cutoff must be non-negative and the low-pass cutoff positive.")
    if high is not None and low is not None and high >= low:
        raise ValueError("The high-pass cutoff must be below the low-pass cutoff.")
    if method == FIR_METHOD and high is not None and 0 < high < FIR_TRANSITION_HZ:
        raise ValueError("The FIR high-pass cutoff must be zero (off) or at least 0.1 Hz for its transition band.")
    if source_rate is not None:
        if not math.isfinite(source_rate) or source_rate <= 0:
            raise ValueError("The recording sampling rate must be finite and positive.")
        nyquist = source_rate / 2
        if any(edge is not None and edge >= nyquist for edge in (high, low)):
            raise ValueError(f"Filter cutoffs must be below the recording Nyquist ({nyquist:g} Hz).")
        if method == FIR_METHOD and low is not None and low + FIR_TRANSITION_HZ > nyquist:
            raise ValueError(f"The FIR low-pass cutoff needs a 0.1 Hz transition below the recording Nyquist ({nyquist:g} Hz).")
    if target_rate is not None:
        if not math.isfinite(target_rate) or target_rate <= 0:
            raise ValueError("The target sampling rate must be finite and positive.")
        nyquist = target_rate / 2
        if (high is not None and high >= nyquist) or (low is not None and low > nyquist):
            raise ValueError(f"The filter cutoffs exceed the target Nyquist ({nyquist:g} Hz). "
                             "Increase the target rate or lower the cutoffs.")


def validate_recording_filter(settings: Mapping[str, Any], source_rate: float | None) -> None:
    """Check stored settings against the original recording before skipping scientific work."""
    high, low = settings.get("high_pass"), settings.get("low_pass")
    if high is None and low is None:
        return
    method = selected_temporal_filter(settings)
    if method not in (FIR_METHOD, FFT_HANN_METHOD) and method not in BUTTERWORTH_ORDERS:
        return
    target = settings.get("downsample_rate", settings.get("downsample"))
    if source_rate is None and settings.get("hardware_platform") == "unicorn":
        from Main_App.io.acquisition_metadata import resolve_recording_contract
        source_rate = resolve_recording_contract(settings).required_sfreq
    validate_filter_edges(method, float(high) if high is not None else None,
                          float(low) if low is not None else None,
                          source_rate=float(source_rate) if source_rate is not None else None,
                          target_rate=float(target) if target else None)


def _apply_butterworth(context: PreprocessingContext, *, order: int) -> None:
    import mne
    import numpy as np

    from Main_App.processing.pipeline_plan import PipelineExecutionError
    from Main_App.processing.spectral_eligibility import validate_applied_filter_snapshot

    raw = context.raw
    source_rate = float(raw.info["sfreq"])
    output_rate = min(source_rate, float(context.downsample_rate or source_rate))
    high = None if context.high_pass is None else float(context.high_pass)
    low = None if context.low_pass is None else float(context.low_pass)
    if high == 0:
        high = None  # The project editor uses zero to disable the high-pass.
    try:
        validate_filter_edges(f"butterworth_order{order}_zero_phase_v1", high, low,
                              source_rate=source_rate, target_rate=output_rate)
    except ValueError as exc:
        raise PipelineExecutionError(str(exc)) from exc

    # A Butterworth roll-off has no finite upper stopband edge. Do not apply
    # the historical FIR's +0.1 Hz shortcut to a requested line-noise notch.
    context.effective_low_pass_for_notch = None
    context.filter_info_to_preserve = {}
    if high is None and low is None:
        context.log_func(f"Skip filter for {context.filename_for_log}.")
        return
    try:
        raw.filter(high, low, method="iir", phase="zero",
                   iir_params={"ftype": "butter", "order": order, "output": "sos"},
                   skip_by_annotation="edge", verbose=False)
        for pick in mne.pick_types(raw.info, eeg=True, exclude=[]):
            if not np.isfinite(raw._data[pick]).all():
                raise ValueError(f"Channel {raw.ch_names[pick]!r} contains nonfinite samples after filtering.")
        validate_applied_filter_snapshot(
            sampling_rate_hz=output_rate, requested_high_pass_hz=high, requested_low_pass_hz=low,
            applied_high_pass_hz=raw.info["highpass"],
            applied_low_pass_hz=(raw.info["lowpass"] if low is not None else min(raw.info["lowpass"], output_rate / 2)),
        )
    except (ValueError, RuntimeError) as exc:
        raise PipelineExecutionError(f"Butterworth filtering failed for {context.filename_for_log}: {exc}") from exc
    if high is not None:
        context.filter_info_to_preserve["highpass"] = raw.info["highpass"]
    if low is not None:
        context.filter_info_to_preserve["lowpass"] = raw.info["lowpass"]
    context.log_func(
        f"Applied zero-phase Butterworth IIR to {context.filename_for_log} "
        f"(order {order} per pass, high-pass {high} Hz, low-pass {low} Hz)."
    )
