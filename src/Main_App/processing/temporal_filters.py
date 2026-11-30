"""Versioned Butterworth designs for the existing temporal-filter slot."""
from __future__ import annotations

from collections.abc import Mapping
from functools import partial
import math
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from Main_App.processing.pipeline_plan import PipelineMethod
    from Main_App.processing.preprocessing_context import PreprocessingContext


FIR_METHOD = "fir_hamming_zero_double_v1"
FIR_EDGE_VERSION = "mne_fir_nominal_edges_v1"
BUTTERWORTH_ORDERS = {f"butterworth_order{order}_zero_phase_v1": order for order in (2, 4, 6)}


def temporal_filter_methods() -> tuple[PipelineMethod, ...]:
    from Main_App.processing.pipeline_plan import PipelineMethod

    return tuple(
        PipelineMethod("temporal_filter", method_id, f"Butterworth IIR · order {order} · zero phase",
                       partial(_apply_butterworth, order=order))
        for method_id, order in BUTTERWORTH_ORDERS.items()
    )


def selected_temporal_filter(settings: Mapping[str, Any]) -> str:
    from Main_App.processing.pipeline_plan import PIPELINE_SETTINGS_KEY, resolve_pipeline_plan

    if PIPELINE_SETTINGS_KEY not in settings:
        return FIR_METHOD
    return next(method.method_id for method in resolve_pipeline_plan(settings).methods
                if method.stage_id == "temporal_filter")


def filter_edge_version(settings: Mapping[str, Any]) -> str:
    method = selected_temporal_filter(settings)
    return FIR_EDGE_VERSION if method == FIR_METHOD else method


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
    for edge in (high, low):
        if edge is not None and not (math.isfinite(edge) and 0 < edge < source_rate / 2):
            raise PipelineExecutionError(
                f"Butterworth cutoffs must be positive and below the recording Nyquist ({source_rate / 2:g} Hz)."
            )
    if (high is not None and high >= output_rate / 2) or (low is not None and low > output_rate / 2):
        raise PipelineExecutionError(f"The requested filter exceeds the output Nyquist ({output_rate / 2:g} Hz).")
    if high is not None and low is not None and high >= low:
        raise PipelineExecutionError("The Butterworth high-pass cutoff must be below the low-pass cutoff.")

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
