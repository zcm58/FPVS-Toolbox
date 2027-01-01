# post_process.py
from bisect import bisect_right
import logging
from math import isfinite
import os
import hashlib
import json
import pandas as pd
import numpy as np
import traceback
import gc
import mne
import re
from contextvars import ContextVar
from fractions import Fraction
from pathlib import Path
from time import perf_counter
from config import DEFAULT_ELECTRODE_NAMES_64  # Ensure these are correct
from typing import Any, Dict, List, NamedTuple, Sequence
from Tools.Stats.analysis.full_snr import (
    compute_full_snr_from_amplitudes,
    compute_full_snr_prefix_from_amplitudes,
)
from Tools.Stats.analysis.noise_utils import (
    QC14NoiseMetricResult,
    compute_qc14_standard_metrics,
    compute_qc14_standard_metrics_for_channels,
)
from Main_App.processing.fft_crop_utils import compute_onbin_step
from Main_App.processing.marker_integrity import (
    MarkerIntegrityPlan, build_marker_integrity_plan, first_off_grid_harmonic, validate_approved_marker_evidence,
)
from Main_App.processing.baker_noise_domain import BAKER_TARGET_METRICS_METHOD
from Main_App.processing.pipeline_plan import (
    PipelineExecutionError,
    pipeline_fingerprint_payload,
    resolve_pipeline_plan,
)
from Main_App.io.acquisition_metadata import (
    event_detection_kwargs, resolve_recording_contract, validate_native_trigger_edges,
)
from Main_App.io.pipeline_events import canonical_recording_events
from Main_App.io.spectral_data import frequency_column_names
from Main_App.processing.fft_multinotch import (
    FFT_MULTINOTCH_HALF_WIDTH_HZ,
    FFT_MULTINOTCH_METHOD_VERSION,
)
from Main_App.processing.spectral_eligibility import (
    eligibility_version_for_plan,
    SpectralEligibilityError,
    SpectralEligibilityResult,
    resolve_spectral_eligibility,
)
from Main_App.processing.temporal_filters import filter_edge_version
from Main_App.processing.output_integrity import (
    OutputIntegrityError,
    require_finite_computable_bca,
    require_finite_retained_signal,
)
from Main_App.processing.condition_electrode_interpolation import condition_interpolation_export_provenance
from Main_App.projects.frequency_protocol import (
    FrequencyProtocol,
    FrequencyProtocolError,
    normalize_frequency_protocol,
)
from Main_App.projects.grouping import (
    condition_output_folder_name,
    resolve_group_output_directory,
    resolve_output_directory,
    validate_condition_output_names,
)


from Main_App.exports.post_process_excel import (
    build_fft_neighbors_rows,
    workbook_artifact_identity,
    write_results_workbook,
)


logger = logging.getLogger("Main_App.Shared.post_process")
_STANDARD_TARGET_METRIC = compute_qc14_standard_metrics
_MAX_STAGED_TARGET_METRICS = 4096
_EXPORT_TIMING_SINK: ContextVar[list[dict[str, object]] | None] = ContextVar(
    "_EXPORT_TIMING_SINK",
    default=None,
)
RECORDING_CONDITION_EXPORT_RECEIPT_VERSION = (
    "recording_condition_export_receipt_v1"
)


def _export_receipt_sink(app: Any) -> list[dict[str, object]]:
    sink = getattr(app, "export_receipts", None)
    if isinstance(sink, list):
        return sink
    sink = []
    setattr(app, "export_receipts", sink)
    return sink


def _run_identity_payload(app: Any, *, fallback_recording_id: str) -> dict[str, object]:
    settings = getattr(app, "settings", None)
    settings = settings if isinstance(settings, dict) else {}
    geometry = settings.get("_fpvs_geometry")
    source_spans = settings.get("_fpvs_source_analysis_span_plan")
    target_spans = settings.get("_fpvs_realized_analysis_span_plan")
    return {
        "run_id": str(settings.get("_fpvs_expected_plan_run_id") or ""),
        "processing_fingerprint": str(
            settings.get("_fpvs_processing_fingerprint") or ""
        ),
        "processing_fingerprint_version": str(
            settings.get("_fpvs_processing_fingerprint_version") or ""
        ),
        # Single-session plans use the registered participant ID, not a raw filename alias.
        "recording_id": str(
            settings.get("_fpvs_recording_id")
            or settings.get("_fpvs_participant_id")
            or fallback_recording_id
        ),
        "participant_id": str(
            settings.get("_fpvs_participant_id") or fallback_recording_id
        ),
        "session_id": str(settings.get("_fpvs_session_id") or ""),
        "geometry": dict(geometry) if isinstance(geometry, dict) else None,
        "source_analysis_span_plan_fingerprint": str(
            source_spans.get("fingerprint")
            if isinstance(source_spans, dict)
            else ""
        ),
        "target_analysis_span_plan_fingerprint": str(
            target_spans.get("fingerprint")
            if isinstance(target_spans, dict)
            else ""
        ),
    }


def _fingerprinted_export_receipt(
    payload: dict[str, object],
) -> dict[str, object]:
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return {
        **payload,
        "fingerprint": hashlib.sha256(canonical).hexdigest(),
    }


def _retained_occurrence_receipts(data_object: Any, object_index: int) -> list[dict[str, object]]:
    """Extract exact retained spans already carried by active Epochs metadata."""

    metadata = getattr(data_object, "metadata", None)
    if not isinstance(metadata, pd.DataFrame) or metadata.empty:
        return [
            {
                "status": "retained",
                "object_index": int(object_index),
                "occurrence_index": 1,
                "span_status": "legacy_unknown",
            }
        ]

    receipts: list[dict[str, object]] = []
    for row_position, (_, row) in enumerate(metadata.iterrows(), start=1):
        def _integer(name: str) -> int | None:
            value = row.get(name)
            if value is None or pd.isna(value):
                return None
            return int(value)

        receipts.append(
            {
                "status": "retained",
                "object_index": int(object_index),
                "occurrence_index": row_position,
                "span_status": (
                    "exact"
                    if row.get("approved_span_fingerprint")
                    else ("onset_relative" if row.get("crop_mode") == "onset_relative_linear_v1" else "legacy_unknown")
                ),
                "approved_span_fingerprint": str(
                    row.get("approved_span_fingerprint") or ""
                ),
                "marker_plan_fingerprint": str(
                    row.get("marker_plan_fingerprint") or ""
                ),
                "source_start_sample": _integer("source_start_sample"),
                "source_stop_sample": _integer("source_stop_sample"),
                "target_start_sample": _integer("target_start_sample"),
                "target_stop_sample": _integer("target_stop_sample"),
                "marker_disposition": str(row.get("marker_disposition") or ""),
                **({
                    "trial_source": str(row["trial_source"]), "trial_sha256": str(row["trial_sha256"]),
                    "trial_scalp_banks": str(row["trial_scalp_banks"]),
                    "trial_repetition": _integer("trial_repetition"), "trial_onset_code": _integer("trial_onset_code"),
                    "source_onset_sample": _integer("source_onset_sample"), "analyzed_samples": _integer("N_used"),
                    **{key: float(row[key]) for key in ("source_start_coordinate", "source_last_coordinate",
                                                       "source_sfreq_hz", "output_rate_hz") if key in row},
                } if "trial_repetition" in row else {}),
            }
        )
    return receipts


def _blocked_export_receipt(
    app: Any,
    *,
    pid: str,
    condition_label: str,
    path: str | None,
    stage: str,
    reason: str,
    integrity_failure: dict[str, object] | None = None,
) -> dict[str, object]:
    """Record a current-run failure without treating an older file as output."""

    return _fingerprinted_export_receipt({
        "version": RECORDING_CONDITION_EXPORT_RECEIPT_VERSION,
        "status": "blocked",
        **_run_identity_payload(app, fallback_recording_id=pid),
        "condition_label": str(condition_label),
        "path": str(Path(path).resolve()) if path else None,
        "failure_stage": stage,
        "reason": str(reason),
        "integrity_failure": integrity_failure,
        "prior_artifact": workbook_artifact_identity(path) if path else None,
        "current_run_artifact": None,
    })


def _elapsed_ms(started_at: float) -> int:
    return int((perf_counter() - started_at) * 1000)


def _epochs_for_average(epochs, picks: np.ndarray, *, custom: bool) -> np.ndarray:
    """Only the built-in mean may borrow the complete resident EEG array."""
    if not custom and np.array_equal(picks, np.arange(len(epochs.ch_names))):
        data = epochs.get_data(copy=False)
        # Keep MNE's indexed layout for unusual strides and for a single time
        # point, where the reduction over epochs can become contiguous.
        if data.flags.c_contiguous and data.shape[-1] > 1:
            return data
        return data[:, picks]
    return epochs.get_data(picks=picks, copy=True)


def _mean_epochs_float64(epoch_data: np.ndarray) -> np.ndarray:
    """Average epochs without copying a contiguous native-float64 array."""

    epoch_array = np.asarray(epoch_data)
    if epoch_array.dtype == np.dtype(np.float64) and (
        epoch_array.flags.c_contiguous or epoch_array.flags.f_contiguous
        # MNE's advanced channel selection is dense in channel, epoch, time order.
        or (epoch_array.ndim == 3 and epoch_array.swapaxes(0, 1).flags.c_contiguous)
    ):
        averaging_data = epoch_array
    else:
        # Preserve the established copy/layout for strided and broadcast
        # arrays, whose reduction can otherwise differ at the final bit.
        averaging_data = epoch_array.astype(np.float64)
    return np.mean(averaging_data, axis=0)


def _full_snr_grid(max_hz: float) -> np.ndarray:
    """Keep the original interpolation points, capped at the final whole hundredth."""
    last = int(Fraction(str(max_hz)) * 100)
    return np.arange(0.5, max_hz + 0.01, 0.01)[:max(0, last - 49)]


def _biosemi64_indices(names: list[str]) -> list[int]:
    """Never assign a canonical name to an unrelated channel by position."""
    positions = {name.strip().casefold(): i for i, name in enumerate(names)}
    if len(positions) != len(DEFAULT_ELECTRODE_NAMES_64):
        raise SpectralEligibilityError("Expected unique BioSemi64 scalp electrodes.")
    try:
        return [positions[name.casefold()] for name in DEFAULT_ELECTRODE_NAMES_64]
    except KeyError as exc:
        raise SpectralEligibilityError(f"Missing BioSemi64 electrode {exc.args[0]}.") from exc


class _MarkerTiming(NamedTuple):
    first_order: int | None
    repetition: int
    phase_warning: str


def _marker_timing(
    samples: Sequence[int], size: int, cycles: int, every: int, repetition: int,
    previous: _MarkerTiming | None,
) -> _MarkerTiming | None:
    """Keep endpoint drift and an interior timing shift as independent findings."""
    first = first_off_grid_harmonic(samples, size, cycles)
    phase = previous.phase_warning if previous else ""
    if not phase:
        # Remove uniform rate drift. Compare interior markers with the line
        # between the same endpoints, multiplying through by interval count.
        start = samples[0]
        end = bisect_right(samples, start + size) - 1
        if end > 1:
            span = samples[end] - start
            # At least half a base period and strictly beyond one sample of rounding.
            limit = max(end, (span - 1) // (2 * every))
            for index in range(1, end):
                residual = (samples[index] - start) * end - index * span
                if abs(residual) > limit:
                    phase = (
                        f"Repetition {repetition + 1} oddball {index + 1} is at least half a base "
                        "cycle from uniform marker spacing within the FFT window. Check stimulus timing."
                    )
                    break
    if previous and previous.first_order is not None and (first is None or first >= previous.first_order):
        first, repetition = previous.first_order, previous.repetition
    return _MarkerTiming(first, repetition, phase) if first is not None or phase else None


def _reviewed_epoch_rows(
    settings: dict, protocol: FrequencyProtocol, sfreq: float,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, _MarkerTiming]]:
    """Index retained repetitions and marker timing findings on the source grid."""
    from Main_App.processing.analysis_spans import (
        marker_epoch_metadata, reviewed_source_selection, validate_realized_target_analysis_span_plan,
    )
    from Main_App.processing.recording_job_settings import preflight_event_plan_for_file

    try:
        recording_id = settings.get("_fpvs_recording_id") or settings["_fpvs_participant_id"]
        evidence = preflight_event_plan_for_file(Path(settings["_fpvs_source_file_path"]), settings)
        if evidence.get("studio_visit_sha256") != settings.get("_fpvs_studio_visit_sha256"):
            raise ValueError("Marker evidence belongs to a different Studio visit.")
        source = reviewed_source_selection(
            event_plan_payload=evidence, protocol=protocol, recording_id=recording_id,
            excluded_condition_labels=settings["_fpvs_excluded_condition_labels"],
            exclusion_scope={"participant_id": settings["_fpvs_participant_id"], "recording_id": recording_id},
        )
        if source != settings["_fpvs_source_analysis_span_plan"]:
            raise ValueError("The selected source intervals differ from preflight.")
        target = settings["_fpvs_realized_analysis_span_plan"]
        grid = target["target_grid"]
        validate_realized_target_analysis_span_plan(
            target, source_plan=source, target_sfreq_hz=sfreq,
            target_n_times=grid["n_times"], target_first_samp=grid["first_samp"],
        )
        _, step, error = compute_onbin_step(sfreq, protocol.oddball_rate_hz)
        if error or not step:
            raise ValueError("The target rate has no locked FFT grid.")
        occurrences = {
            f"{item['condition_code']}:{item['repetition_index']}": item
            for item in evidence["marker_integrity_plan"]["occurrences"]
        }
        rows: dict[str, list[dict[str, Any]]] = {}
        drift: dict[str, _MarkerTiming] = {}
        for span in target["spans"]:
            markers = occurrences[span["occurrence_key"]]
            label = span["condition_label"]
            rows.setdefault(label, []).append(marker_epoch_metadata(
                span, markers["retained_marker_samples"], len(markers["raw_marker_samples"]),
                n_step=step, source_plan=source, target_plan=target,
            ))
            if not markers["review_reasons"]:
                finding = _marker_timing(
                    markers["retained_marker_samples"], markers["expected_analyzed_samples"],
                    markers["expected_analyzed_cycles"], protocol.oddball_every_n,
                    span["repetition_index"], drift.get(label),
                )
                if finding is not None:
                    drift[label] = finding
        return rows, drift
    except (KeyError, IndexError, TypeError, ValueError, RuntimeError) as exc:
        raise SpectralEligibilityError(f"Cannot verify reviewed epoch metadata: {exc}") from exc


def _validate_onset_epoch_metadata(
    rows: pd.DataFrame, settings: dict, condition: str, n_epochs: int, n_samples: int, sfreq: float,
) -> None:
    """Match original file onsets, before MNE's combined event indices replace them."""
    roster = settings.get("_fpvs_trial_roster")
    expected = roster.get(condition) if isinstance(roster, dict) else None
    if (not expected or len(expected) != n_epochs or len(rows) != n_epochs or not rows.columns.is_unique
            or n_samples != settings["onset_epoch"]["sample_count"]
            or sfreq != settings.get("downsample_rate", settings.get("downsample"))):
        raise SpectralEligibilityError("Onset-relative epochs do not match the reviewed trials or FFT grid.")
    for i, (row, grid) in enumerate(zip(rows.to_dict("records"), expected, strict=True), 1):
        if (row.keys() != grid.keys() or row.get("crop_mode") != "onset_relative_linear_v1"
                or row.get("N_used") != n_samples or row.get("output_rate_hz") != sfreq
                or any(type(row.get(k)) is not type(v) or row[k] != v for k, v in grid.items())
                or any(row.get(k) != v for k, v in settings["onset_epoch"].items())):
            raise SpectralEligibilityError(f"Onset epoch {i} differs from its reviewed trial or sampling grid.")


def _validate_target_epoch_metadata(
    rows: pd.DataFrame, n_epochs: int, n_samples: int, sfreq: float, rate: Fraction, *,
    events: np.ndarray | None = None, protocol: FrequencyProtocol | None = None,
    recording_id: str | None = None, condition_code: int | None = None,
    expected: list[dict[str, Any]] | None = None,
) -> tuple[str, int, int, int, int]:
    """Validate each periodic crop before reducing metadata across repetitions."""
    _, step, error = compute_onbin_step(sfreq, rate)
    if (error or not step or n_samples % step or len(rows) != n_epochs or not n_epochs
            or not rows.columns.is_unique):
        raise SpectralEligibilityError("Invalid target epoch grid or metadata dimensions.")
    if expected is not None and len(expected) != n_epochs:
        raise SpectralEligibilityError("Epoch count disagrees with the reviewed repetitions.")
    columns = set(rows.columns)
    if not columns.isdisjoint({
        "trial_source", "trial_sha256", "trial_scalp_banks", "trial_repetition", "trial_onset_code",
    }):
        raise SpectralEligibilityError("Periodic epochs cannot carry single-onset trial identities.")
    approved = not columns.isdisjoint({
        "approved_span_fingerprint", "marker_plan_fingerprint", "marker_disposition", "occurrence_key",
        "target_start_sample", "target_stop_sample", "source_start_sample", "source_stop_sample",
        "marker_raw_count", "marker_retained_count", "marker_duplicate_count",
    })
    mode = "project_marker_plan_target_grid_v2" if approved else "55_onbin"
    identified = not columns.isdisjoint({"oddball_id", "occurrence_key", "repetition_index"})
    if identified:
        if (events is None or events.shape != (n_epochs, 3)
                or not np.issubdtype(events.dtype, np.integer) or protocol is None):
            raise SpectralEligibilityError("Missing event identity for marker-derived epochs.")
        code = int(events[0, 2])
        if ((condition_code is not None and code != condition_code) or np.any(events[:, 2] != code)):
            raise SpectralEligibilityError("Epoch events disagree with the condition code.")
        try:
            marker = protocol.oddball_marker_code_for_condition(code, recording_id=recording_id)
        except FrequencyProtocolError as exc:
            raise SpectralEligibilityError(str(exc)) from exc
    cycles = n_samples * rate / Fraction(str(sfreq))
    source_length = None
    seen = set()
    occurrences = set()
    counts, firsts, lasts = [], [], []
    for index, row in enumerate(rows.to_dict("records")):
        if expected is not None and any(
            type(row.get(key)) is not type(value) or row[key] != value
            for key, value in expected[index].items()
        ):
            raise SpectralEligibilityError(f"Epoch {index + 1} differs from its reviewed recording.")

        def integer(key: str) -> int:
            value = row.get(key)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not np.isfinite(value) or int(value) != value):
                raise SpectralEligibilityError(f"Invalid or missing {key} in marker-derived epoch.")
            return int(value)

        count, first, last = integer("n55"), integer("first55_samp"), integer("last55_samp")
        if (row.get("crop_mode") != mode or integer("N_step") != step or count < 2
                or first >= last or row.get("fallback_reason") not in (None, "")
                or ("N_mod_step" in row and integer("N_mod_step") != 0)
                or ("N_used" in row and integer("N_used") != n_samples)):
            raise SpectralEligibilityError("Contradictory marker-derived crop or FFT grid.")
        if identified:
            start = integer("target_start_sample") if approved else first
            if integer("oddball_id") != marker or events[index, 0] != start:
                raise SpectralEligibilityError("Epoch start or oddball code disagrees with its recording.")
            if approved:
                repetition = integer("repetition_index")
                if (repetition < 0 or repetition in occurrences
                        or row.get("occurrence_key") != f"{code}:{repetition}"):
                    raise SpectralEligibilityError("Invalid or repeated epoch occurrence.")
                occurrences.add(repetition)
        counts.append(count)
        firsts.append(first)
        lasts.append(last)
        if not approved:
            if last - first < n_samples or count <= cycles:
                raise SpectralEligibilityError("Legacy oddball markers do not cover the FFT window.")
            continue
        disposition = row.get("marker_disposition")
        left, right = integer("source_start_sample"), integer("source_stop_sample")
        if source_length is None:
            source_length = right - left
        if (integer("target_stop_sample") - integer("target_start_sample") != n_samples
                or right <= left or right - left != source_length or disposition not in {
                    "complete", "automatic_clean", "retain_full_occurrence", "use_verified_contiguous_span",
                }):
            raise SpectralEligibilityError("Contradictory approved epoch crop or disposition.")
        if disposition != "complete" and (
            left < first or right > last
            or (disposition != "use_verified_contiguous_span" and left != first)
            or (disposition != "retain_full_occurrence" and count <= cycles)
        ):
            raise SpectralEligibilityError("Source markers do not cover the approved epoch.")
        for grid in ("source", "target"):
            if f"{grid}_first_samp" in row and integer(f"{grid}_start_sample") < integer(f"{grid}_first_samp"):
                raise SpectralEligibilityError(f"Epoch starts before the {grid} recording.")
        if "marker_retained_count" in row and integer("marker_retained_count") != count:
            raise SpectralEligibilityError("Contradictory approved epoch marker count.")
        if "marker_raw_count" in row or "marker_duplicate_count" in row:
            duplicates = integer("marker_duplicate_count")
            if duplicates < 0 or integer("marker_raw_count") != count + duplicates:
                raise SpectralEligibilityError("Inconsistent raw and duplicate marker counts.")
        for key in ("approved_span_fingerprint", "marker_plan_fingerprint"):
            if not isinstance(row.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", row[key]):
                raise SpectralEligibilityError(f"Invalid {key} in approved epoch.")
        identity = row["approved_span_fingerprint"]
        if identity in seen:
            raise SpectralEligibilityError("Duplicate approved epoch in one recording.")
        seen.add(identity)
    return mode, min(counts), min(firsts), max(lasts), step


def _amplitude_spectrum(
    averaged_microvolts: np.ndarray, sampling_rate_hz: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Retain the established FFT, normalization and one-sided bin selection."""
    from Main_App.processing.amplitude_spectrum import undoubled_spectrum

    frequencies, amplitudes = undoubled_spectrum(averaged_microvolts, sampling_rate_hz)
    amplitudes *= 2
    return frequencies, amplitudes


def _full_snr(
    amplitudes: np.ndarray, *, output_bin_count: int | None = None,
) -> np.ndarray:
    """One method contract for the exact full-spectrum and prefix paths."""
    if output_bin_count is None:
        return compute_full_snr_from_amplitudes(amplitudes)
    return compute_full_snr_prefix_from_amplitudes(
        amplitudes, output_bin_count=output_bin_count,
    )


def _average_accumulated(accumulated: np.ndarray, count: int) -> np.ndarray:
    """Preserve the current equal-object arithmetic mean after accumulation."""
    return accumulated / count


def _capture_occurrence_values(
    destinations: dict[str, list[np.ndarray]], **metrics: np.ndarray,
) -> None:
    """Retain detached inputs only when an alternative aggregator needs them."""
    for name, values in metrics.items():
        snapshot = values.copy()
        snapshot.flags.writeable = False
        destinations[name].append(snapshot)


def _aggregate_occurrences(
    plan, accumulated: np.ndarray, count: int, *, metric_name: str,
    occurrence_values: dict[str, list[np.ndarray]] | None,
) -> np.ndarray:
    """Custom methods also receive each original metric array in input order.

    The built-in path retains only the existing running sum and passes no new
    keyword arguments. A custom implementation accepts ``occurrence_values``
    (a tuple of detached read-only arrays) and ``metric_name`` in addition to
    the historical sum and count; it can therefore compute a median or another
    qualified aggregation without changing the export orchestration.
    """
    shape = accumulated.shape
    if occurrence_values is None:
        return _pipeline_array(
            plan.execute("occurrence_average", _average_accumulated, accumulated, count),
            shape=shape, stage="occurrence_average",
        )
    values = tuple(occurrence_values[metric_name])
    if len(values) != count:
        raise PipelineExecutionError("Occurrence aggregation inputs do not match the contributing count.")
    # Capture availability before a replacement can mutate its accumulator.
    missing = None if metric_name in {"full_fft", "full_snr"} else np.isnan(accumulated)
    result = _pipeline_array(
        plan.execute(
            "occurrence_average", _average_accumulated, accumulated, count,
            occurrence_values=values, metric_name=metric_name,
        ),
        shape=shape, stage="occurrence_average",
    )
    if missing is None:
        _require_nonnegative_spectrum(result, metric_name)
    elif (not np.array_equal(np.isnan(result), missing) or np.isinf(result).any()
          or (metric_name in {"fft", "snr"} and np.any(result < 0))):
        raise PipelineExecutionError(f"Occurrence aggregation changed availability or returned invalid {metric_name} values.")
    return result


def _pipeline_array(value: Any, *, shape: tuple[int, ...], stage: str) -> np.ndarray:
    """Enforce the array boundary without changing valid scientific values."""
    if (not isinstance(value, np.ndarray) or np.ma.isMaskedArray(value)
            or value.shape != shape or value.dtype != np.dtype(np.float64)):
        raise PipelineExecutionError(
            f"Processing step {stage!r} must return a float64 array with shape {shape}."
        )
    return value


def _require_nonnegative_spectrum(values: np.ndarray, metric: str) -> None:
    # Both reductions propagate NaN and avoid allocating full-size masks.
    if values.size and not (values.min() >= 0 and values.max() < np.inf):
        raise PipelineExecutionError(f"{metric} must contain finite nonnegative values.")


def _validate_target_metrics(result: QC14NoiseMetricResult) -> None:
    for name, value, status in (
        ("amplitude", result.target_amplitude, result.target_amplitude_status),
        ("snr", result.snr, result.snr_status),
        ("bca", result.bca, result.bca_status),
        ("local_z", result.local_z, result.local_z_status),
    ):
        if name == "amplitude" and status == "unavailable":
            continue  # The raw bin can still be present but is never published.
        if status == "unavailable" and value is None:
            continue
        if ((status != "available" and not (name == "amplitude" and status == "audit_only"))
                or not isinstance(value, (float, np.floating, int, np.integer))
                or isinstance(value, bool) or not isfinite(value)
                or (name in {"amplitude", "snr"} and value < 0)):
            raise PipelineExecutionError(f"target_metrics returned an invalid {name} value or availability.")


def _eeg_pick_indices(data_object: Any, *, is_evoked: bool) -> np.ndarray:
    """Return the same ordered EEG picks used by ``copy().pick('eeg')``."""

    return mne.pick_types(
        data_object.info,
        meg=False,
        eeg=True,
        exclude=[] if is_evoked else "bads",
    )


def _can_batch_target_noise(
    amplitudes: np.ndarray,
    target_bin_indices: np.ndarray,
    *,
    window_size: int = 10,
) -> bool:
    """Return whether every target window can use the exact batch reduction."""

    amplitude_matrix = np.asarray(amplitudes)
    if (
        amplitude_matrix.dtype != np.dtype(np.float64)
        or not amplitude_matrix.flags.c_contiguous
    ):
        return False
    num_bins = amplitude_matrix.shape[1]
    for target_index in target_bin_indices:
        target = int(target_index)
        if target < 0:
            continue
        low = max(0, target - window_size)
        high = min(num_bins - 1, target + window_size)
        noise_indices = [
            index
            for index in range(low, high + 1)
            if index not in {target - 1, target, target + 1}
        ]
        if len(noise_indices) < 4:
            continue
        noise_values = amplitude_matrix[:, noise_indices]
        absolute_values = np.abs(noise_values)
        if (
            not np.all(np.isfinite(absolute_values))
            or not np.all(absolute_values >= 1e-100)
            or not np.all(absolute_values <= 1e100)
            or np.any(np.ptp(noise_values, axis=1) == 0.0)
        ):
            return False
    return True


def _create_output_subfolder(
    app: Any,
    parent_folder: str | os.PathLike[str],
    condition_folder: object,
    group_folder: object | None,
) -> str:
    """Create one strict condition/group export folder or raise."""

    output_path = resolve_output_directory(Path(parent_folder), condition_folder)
    if group_folder:
        output_path = resolve_group_output_directory(output_path, group_folder)
    try:
        os.makedirs(output_path, exist_ok=True)
    except OSError as exc:
        app.log(
            f"Error creating required output folder {output_path}: {exc}. "
            "Processing cannot continue."
        )
        raise
    return os.fspath(output_path)


def _log_export_timing(
    stage: str,
    started_at: float,
    *,
    pid: str | None = None,
    condition: str | None = None,
    object_index: int | None = None,
    path: str | None = None,
    extra: str | None = None,
) -> None:
    elapsed_ms = _elapsed_ms(started_at)
    record = {
        "source": "post_process",
        "stage": stage,
        "elapsed_ms": elapsed_ms,
        "pid": pid,
        "condition": condition,
        "object_index": object_index,
        "path": path,
        "extra": extra,
    }
    timing_sink = _EXPORT_TIMING_SINK.get()
    if timing_sink is not None:
        timing_sink.append(record)
    logger.debug(
        "[EXPORT TIMING] stage=%s elapsed_ms=%d pid=%r condition=%r object_index=%s path=%r extra=%r",
        stage,
        elapsed_ms,
        pid,
        condition,
        object_index,
        path,
        extra,
    )


def _read_analysis_setting(app: Any, option: str, default: float | str) -> Any:
    """Return analysis setting from SettingsManager-like objects or plain dict payloads."""
    settings = getattr(app, "settings", None)
    if settings is None:
        return default

    getter = getattr(settings, "get", None)
    if callable(getter):
        try:
            # SettingsManager signature: get(section, option, fallback)
            return getter("analysis", option, str(default))
        except TypeError:
            # dict-like getter may not accept 3 args
            pass
        except Exception:
            pass

    if isinstance(settings, dict):
        analysis_section = settings.get("analysis")
        if isinstance(analysis_section, dict) and option in analysis_section:
            return analysis_section.get(option, default)
        if option in settings:
            return settings.get(option, default)

    if hasattr(settings, option):
        try:
            return getattr(settings, option)
        except Exception:
            pass

    return default


def _read_analysis_float(app: Any, option: str, default: float) -> float:
    value = _read_analysis_setting(app, option, default)
    try:
        return float(value)
    except Exception:
        return float(default)


def _resolve_frequency_protocol(app: Any) -> FrequencyProtocol:
    """Return the required immutable project protocol from the run snapshot."""

    settings = getattr(app, "settings", None)
    raw_protocol = settings.get("frequency_protocol") if isinstance(settings, dict) else None
    if raw_protocol is None and isinstance(settings, dict):
        analysis = settings.get("analysis")
        if isinstance(analysis, dict):
            raw_protocol = analysis.get("frequency_protocol")
    if raw_protocol is None:
        raise SpectralEligibilityError(
            "Post-processing requires the immutable project frequency protocol; "
            "global 1.2-Hz and BCA-ceiling fallbacks are retired."
        )
    protocol = normalize_frequency_protocol(raw_protocol)
    if not protocol.is_ready and protocol.status != "onset_only":
        raise SpectralEligibilityError(
            "Post-processing requires a ready project frequency protocol with an "
            "expected analyzed oddball-cycle count."
        )
    if protocol.recording_oddball_marker_codes or protocol.condition_trigger_maps is not None:
        try:
            protocol.recording_marker_codes(
                settings.get("_fpvs_recording_id")
                or settings.get("_fpvs_participant_id")
            )
        except FrequencyProtocolError as exc:
            raise SpectralEligibilityError(str(exc)) from exc
    return protocol


def _trigger_interpretation_payload(protocol: FrequencyProtocol, settings: dict, condition: str) -> dict:
    if protocol.condition_trigger_maps is None:
        return {}
    from Main_App.projects.condition_trigger_maps import resolve_recording_event_schema
    schema = resolve_recording_event_schema(
        protocol, settings.get("_fpvs_recording_id") or settings.get("_fpvs_participant_id"),
    )
    item = next(item for item in schema.conditions if item.label == condition)
    return {
        "canonical_condition_id": item.condition_id,
        "source_trigger_profile_id": schema.profile_id,
        "source_onset_code": item.onset_code,
        "source_oddball_code": item.oddball_code,
        "trigger_map_fingerprint": schema.interpretation_fingerprint,
    }


def _applied_notch_centers(settings: Any) -> tuple[float, ...]:
    if not isinstance(settings, dict):
        raise SpectralEligibilityError(
            "Post-processing requires the immutable preprocessing settings snapshot."
        )
    if not bool(settings.get("line_noise_filter_enabled", True)):
        return ()
    if "_fpvs_fft_multinotch_applied_centers_hz" not in settings:
        raise SpectralEligibilityError(
            "Applied line-noise notch metadata is missing; affected spectral "
            "frequencies cannot be inferred from the requested setting."
        )
    raw_centers = settings.get("_fpvs_fft_multinotch_applied_centers_hz")
    if raw_centers in (None, ""):
        return ()
    if not isinstance(raw_centers, (list, tuple)):
        raise SpectralEligibilityError(
            "Applied line-noise notch centers must be a sequence."
        )
    return tuple(float(value) for value in raw_centers)


def _resolve_condition_id(event_id_map: dict[str, int], condition_label: str) -> int | None:
    if condition_label in event_id_map:
        return event_id_map[condition_label]

    def _normalize(lbl: str) -> str:
        return re.sub(r"^\d+\s*-\s*", "", str(lbl)).strip().lower()

    target = _normalize(condition_label)
    matches = {code for label, code in event_id_map.items() if _normalize(label) == target}
    return matches.pop() if len(matches) == 1 else None


def _load_events_for_file(
    raw_path: str, event_id_map: Dict[str, Any], stim_channel_name: str | None = None, *, app: Any,
):
    from Main_App.io.load_utils import open_preflight_eeg_file

    settings = getattr(app, "settings", None)
    validated = getattr(app, "validated_params", None)
    acquisition_settings = {
        **(settings if isinstance(settings, dict) else {}),
        **(validated if isinstance(validated, dict) else {}),
    }
    if stim_channel_name is None:
        stim_channel_name = resolve_recording_contract(acquisition_settings).stim_channel
    with open_preflight_eeg_file(
        app, raw_path, stim_channel=stim_channel_name,
        acquisition_settings=acquisition_settings,
    ) as raw:
        if raw is None:
            raise RuntimeError("Could not load the normalized recording for event recovery.")
        canonical = canonical_recording_events(raw)
        if canonical is not None:
            events = canonical
        elif stim_channel_name in raw.ch_names:
            events = mne.find_events(
                raw, stim_channel=stim_channel_name, shortest_event=1,
                **{"consecutive": True, **event_detection_kwargs(raw=raw)}, verbose=False,
            )
        else:
            events, _ = mne.events_from_annotations(raw, event_id=event_id_map, verbose=False)
        return events, int(raw.n_times), int(raw.first_samp), float(raw.info["sfreq"])


def _evoked_source_plan(
    app: Any, protocol: FrequencyProtocol, recording_id: str | None,
) -> tuple[MarkerIntegrityPlan, dict[str, int], dict[str, int]]:
    from Main_App.processing.marker_integrity import validate_configured_condition_exclusions
    from Main_App.processing.recording_job_settings import (
        mapped_text_for_file, participant_id_for_file, preflight_event_plan_for_file,
        recording_id_for_file, session_id_for_file,
    )
    from Main_App.projects.condition_trigger_maps import resolve_recording_event_schema

    if len(app.data_paths or ()) != 1:
        raise ValueError("Evoked crop requires a single identified source recording.")
    path = app.data_paths[0]
    settings = {**app.settings, **(getattr(app, "validated_params", None) or {})}
    event_map = resolve_recording_event_schema(
        protocol, recording_id, event_map=settings.get("event_id_map", {}),
    ).event_map
    events, count, first, rate = _load_events_for_file(raw_path=path, event_id_map=event_map, app=app)
    evidence = dict(
        events=events, event_map=event_map, sampling_rate_hz=rate, n_times=count,
        first_samp=first, protocol=protocol, recording_id=recording_id,
    )
    visit = settings.get("_fpvs_studio_visit_sha256")
    if visit or "_fpvs_preflight_event_plans_by_file" in settings:
        reviewed = preflight_event_plan_for_file(Path(path), settings)
        if visit and reviewed.get("studio_visit_sha256") != visit:
            raise ValueError("Evoked marker evidence belongs to a different Studio visit.")
        plan, spans = validate_approved_marker_evidence(event_plan_payload=reviewed, **evidence)
        source = Path(path)
        validate_configured_condition_exclusions(
            reviewed, settings=settings, source_file_path=source,
            participant_id=settings.get("_fpvs_participant_id") or participant_id_for_file(source, settings),
            recording_id=settings.get("_fpvs_recording_id") or recording_id_for_file(source, settings),
            session_id=session_id_for_file(source, settings),
            session_label=mapped_text_for_file(source, settings, "_fpvs_session_label_by_file"),
        )
        starts = {item.occurrence_key: item.start_sample for item in spans if item.start_sample is not None}
    else:
        plan = build_marker_integrity_plan(**evidence)
        starts = {
            item.occurrence_key: item.proposed_start_sample for item in plan.occurrences
            if not item.requires_review and item.proposed_start_sample is not None
        }
    # Older run snapshots carry the validated protocol under analysis.
    settings["frequency_protocol"] = protocol
    validate_native_trigger_edges(settings, events, plan.to_payload)
    return plan, event_map, starts


def _attempt_legacy_55_onbin_crop(
    avg_data: np.ndarray,
    sfreq: float,
    data_idx: int,
    condition_id: int,
    plan: MarkerIntegrityPlan,
    approved_starts: dict[str, int],
    epoch_first: int,
    object_count: int,
    nave: int,
    oddball_rate_hz: Fraction,
    oddball_marker_code: int,
    oddball_every_n: int,
):
    """An Evoked average can be cropped only on its own verified sample grid."""
    if plan.sampling_rate_hz != Fraction(str(sfreq)):
        raise ValueError("Evoked and source markers have different sampling grids. Use the original Epochs.")
    matches = [item for item in plan.occurrences if item.condition_code == condition_id]
    if len(matches) == object_count and nave == 1:
        matches = [matches[data_idx]]
    elif not matches or object_count != 1 or nave != len(matches):
        raise ValueError("Evoked objects do not match the recorded repetitions. Use the original Epochs.")
    drift = None
    for item in matches:
        if item.oddball_marker_code != oddball_marker_code or item.occurrence_key not in approved_starts:
            raise ValueError(f"Evoked markers excluded or unapproved for {item.occurrence_key}: {item.review_reasons}.")
        if not item.requires_review:
            drift = _marker_timing(
                item.retained_marker_samples, item.expected_analyzed_samples, item.expected_analyzed_cycles,
                oddball_every_n, item.repetition_index, drift,
            )
    offsets = {approved_starts[item.occurrence_key] - item.onset_sample - epoch_first for item in matches}
    if len(offsets) != 1:
        raise ValueError("Evoked repetitions have different first oddball offsets. Align the original Epochs.")
    start = offsets.pop()
    stop = start + matches[0].expected_analyzed_samples
    if start < 0 or stop > avg_data.shape[1]:
        raise ValueError("Evoked data do not cover the approved first-oddball window.")
    _, step, error = compute_onbin_step(fs=sfreq, f_oddball=oddball_rate_hz)
    if error or not step:
        raise ValueError(f"Locked FFT crop unavailable: {error or 'step_error'}")
    return (
        avg_data[:, start:stop], "55_onbin", min(item.retained_marker_count for item in matches),
        min(item.retained_marker_samples[0] for item in matches),
        max(item.retained_marker_samples[-1] for item in matches), step, "", drift,
    )

def post_process(app: Any, condition_labels_present: List[str]) -> None:
    """
    Calculate FFT, SNR, Z-score and BCA metrics for the supplied conditions.

    Standard recording results use native .fpvs manifests and NumPy companions.
    Per-participant recipe outputs use their configured workbook names.
    """
    # Resolve every slot before any output folder or artifact is published.
    pipeline_plan = resolve_pipeline_plan(getattr(app, "settings", None) or {})
    pipeline_identity = pipeline_fingerprint_payload(getattr(app, "settings", None), plan=pipeline_plan)
    preset = (getattr(app, "settings", None) or {}).get("_fpvs_run_pipeline_preset")
    preset_metadata = {"pipeline_preset": preset} if preset is not None else {}
    custom_repetition_average = any(
        method.stage_id == "repetition_average" and method.implementation is not None
        for method in pipeline_plan.methods
    )
    custom_occurrence_aggregation = any(
        method.stage_id == "occurrence_average" and method.implementation is not None
        for method in pipeline_plan.methods
    )
    target_method = next(method for method in pipeline_plan.methods if method.stage_id == "target_metrics")
    eligibility_version = eligibility_version_for_plan(pipeline_plan)
    custom_target_metrics = target_method.implementation is not None
    baker_baseline = target_method.method_id == BAKER_TARGET_METRICS_METHOD
    pipeline_plan.validate_capabilities(resolve_recording_contract(
        app.settings if isinstance(getattr(app, "settings", None), dict) else {}
    ))
    validate_condition_output_names(
        label for label in condition_labels_present
        if label != getattr(app, "group_name_for_output", None)
    )
    post_started = perf_counter()
    export_timing_sink = getattr(app, "export_timing_records", None)
    export_receipts = _export_receipt_sink(app)
    _EXPORT_TIMING_SINK.set(
        export_timing_sink if isinstance(export_timing_sink, list) else None
    )
    app.log("--- Post-processing: Calculating Metrics & Saving Results ---")
    parent_folder = app.save_folder_path.get()
    logger.debug(
        "[EXPORT STAGE] post_process_start conditions=%d parent_folder=%r",
        len(condition_labels_present),
        parent_folder,
    )
    if not parent_folder or not os.path.isdir(parent_folder):
        app.log(f"Error: Invalid save folder: '{parent_folder}'")
        _log_export_timing(
            "post_process_invalid_save_folder",
            post_started,
            path=parent_folder,
        )
        return

    frequency_protocol = _resolve_frequency_protocol(app)
    if (
        frequency_protocol.oddball_rate_hz is None
        or frequency_protocol.presentation_rate_hz is None
        or (frequency_protocol.status != "onset_only" and frequency_protocol.oddball_marker_code is None
            and frequency_protocol.condition_trigger_maps is None)
    ):
        raise SpectralEligibilityError(
            "The project frequency protocol is missing canonical rate or marker identity."
        )
    app.log(
        "Using the project FPVS protocol: "
        f"presentation={float(frequency_protocol.presentation_rate_hz):g} Hz, "
        f"oddball={float(frequency_protocol.oddball_rate_hz):g} Hz, "
        f"expected_cycles={frequency_protocol.expected_analyzed_oddball_cycles}."
    )

    # --- PID Determination ---
    pid = "UnknownPID"
    # Recipe exports can supply the participant ID directly.
    if hasattr(app, "pid_for_group") and app.pid_for_group:
        pid = app.pid_for_group  # This should be "P1", "P2", etc.
        app.log(f"Using PID from context: {pid}")
    elif getattr(app, "settings", {}).get("_fpvs_trial_roster"):
        pid = app.settings["_fpvs_participant_id"]
    elif app.data_paths:
        try:
            first_file_path = app.data_paths[0]
            first_file_basename = os.path.basename(first_file_path)
            pid_base = os.path.splitext(first_file_basename)[0]
            pid_regex = r"\b(P\d+|Sub\d+|S\d+)\b"
            match = re.search(pid_regex, pid_base, re.IGNORECASE)
            if match:
                pid = match.group(1).upper()
            else:
                pid_cleaned = re.sub(
                    r"(_unamb|_ambig|_mid|_run\d*|_sess\d*|_task\w*|_eeg|_fpvs|_raw|_preproc|_ica).*$",
                    "",
                    pid_base,
                    flags=re.IGNORECASE,
                )
                pid_cleaned = re.sub(r"[^a-zA-Z0-9]", "", pid_cleaned)
                pid = pid_cleaned if pid_cleaned else pid_base
            app.log(f"Extracted PID for single file processing: {pid}")
        except Exception as e:
            app.log(f"Warn: Could not extract PID from app.data_paths[0]: {e}")
    else:
        app.log("Warning: Could not determine PID. Using default 'UnknownPID'.")

    any_results_saved = False
    current_epochs_data_source = app.preprocessed_data
    onset_epoching = pipeline_plan.to_config()["methods"]["epoching"] == "onset_relative_linear_v1"
    has_span_plan = any(key in app.settings for key in (
        "_fpvs_source_analysis_span_plan", "_fpvs_realized_analysis_span_plan",
    ))
    reviewed_rows = None
    drift_by_condition = {}
    recording_id = app.settings.get("_fpvs_recording_id") or app.settings.get("_fpvs_participant_id")
    evoked_plan: MarkerIntegrityPlan | None = None
    event_id_map: dict[str, int] = {}
    approved_starts: dict[str, int] = {}

    for cond_label_from_keys in condition_labels_present:
        condition_started = perf_counter()
        data_list = current_epochs_data_source.get(cond_label_from_keys, [])
        if not data_list:
            app.log(f"\nSkipping post-processing for '{cond_label_from_keys}': No data found.")
            export_receipts.append(
                _blocked_export_receipt(
                    app,
                    pid=pid,
                    condition_label=cond_label_from_keys,
                    path=None,
                    stage="condition_input",
                    reason=(
                        "No retained data object reached post-processing. The "
                        "processing ledger must reconcile this with an explicit "
                        "excluded or unavailable occurrence outcome."
                    ),
                )
            )
            _log_export_timing(
                "condition_skip_no_data",
                condition_started,
                pid=pid,
                condition=cond_label_from_keys,
            )
            continue

        app.log(
            f"\nPost-processing '{cond_label_from_keys}' (PID: {pid}, {len(data_list)} data object(s))..."
        )
        logger.debug(
            "[EXPORT STAGE] condition_start pid=%r condition=%r objects=%d",
            pid,
            cond_label_from_keys,
            len(data_list),
        )

        # --- Output Naming Logic ---
        folder_name_base = ""
        filename_condition_part = ""
        excel_final_suffix = ".xlsx"  # Desired suffix for advanced outputs

        # Check if this is an output from the advanced analysis per-participant flow
        is_advanced_output = (
            hasattr(app, "group_name_for_output")
            and app.group_name_for_output
            and app.group_name_for_output == cond_label_from_keys
        )

        if is_advanced_output:
            # Use the recipe name (e.g., "Average A") from the context
            condition_recipe_name = app.group_name_for_output
            # Sanitize for folder and file: replace spaces with underscores, etc.
            sanitized_recipe_name = (
                condition_recipe_name.replace(" ", "_")
                .replace("/", "-")
                .replace("\\", "-")
                .strip()
            )
            sanitized_recipe_name = re.sub(
                r"^\d+\s*-\s*", "", sanitized_recipe_name
            )  # Remove "1 - " prefixes etc.

            folder_name_base = sanitized_recipe_name  # Subfolder e.g., "Average_A"
            filename_condition_part = sanitized_recipe_name  # File part e.g., "Average_A"
            # pid is already the participant_pid, e.g., "P1"
            excel_filename = f"{pid}_{filename_condition_part}{excel_final_suffix}"  # e.g., "P1_Average_A.xlsx"
        else:
            # Standard per-recording condition output.
            raw_condition_label = cond_label_from_keys
            sanitized_condition_label = condition_output_folder_name(raw_condition_label)

            folder_name_base = sanitized_condition_label
            filename_condition_part = sanitized_condition_label
            output_stem = pid
            settings = getattr(app, "settings", None)
            if isinstance(settings, dict):
                configured_stem = str(
                    settings.get("output_recording_stem") or ""
                ).strip()
                if configured_stem:
                    if (
                        configured_stem in {".", ".."}
                        or Path(configured_stem).name != configured_stem
                        or "/" in configured_stem
                        or "\\" in configured_stem
                    ):
                        raise ValueError(
                            "Repeated-session output identity must be one safe "
                            "filename component."
                        )
                    output_stem = configured_stem
            # Legacy projects keep the exact PID-based filename. Repeated-
            # session projects supply a canonical participant__session stem.
            excel_filename = (
                f"{output_stem}_{filename_condition_part}_Results.fpvs"
            )

        output_group_folder = None
        grouped_project = False
        settings = getattr(app, "settings", None)
        if isinstance(settings, dict):
            output_group_folder = settings.get("output_group_folder")
            grouped_project = bool(settings.get("_fpvs_grouped_project", False))
        if grouped_project and not output_group_folder:
            raise ValueError(
                "Grouped processing is missing its canonical output group folder."
            )

        output_subfolder_path = _create_output_subfolder(
            app,
            parent_folder,
            folder_name_base,
            output_group_folder,
        )

        full_excel_path = os.path.join(output_subfolder_path, excel_filename)
        app.log(f"Target results path for '{cond_label_from_keys}': {full_excel_path}")

        # --- Metrics Calculation (largely unchanged) ---
        accum = {"fft": None, "snr": None, "z": None, "bca": None}
        occurrence_values = (
            {name: [] for name in (*accum, "full_snr", "full_fft")}
            if custom_occurrence_aggregation else None
        )
        full_snr_accum = None
        full_snr_frequencies = None
        full_fft_accum = None
        fft_neighbors_rows: List[Dict[str, Any]] = []
        spectral_metric_qc_rows: List[Dict[str, Any]] = []
        tied_noise_cells: set[tuple[int, int]] = set()
        condition_eligibility: SpectralEligibilityResult | None = None
        target_frequencies = np.asarray([], dtype=float)
        full_snr_max_frequency = 0.0
        valid_data_count = 0
        final_num_channels = 0
        final_electrode_names_ordered = []
        source_integrity_receipts: list[dict[str, object]] = []
        retained_occurrences: list[dict[str, object]] = []

        for data_idx, data_object in enumerate(data_list):  # Should be one Evoked for advanced
            is_evoked = isinstance(data_object, mne.Evoked)
            drift = None
            if not (hasattr(data_object, "info") and (is_evoked or hasattr(data_object, "get_data"))):
                app.log(
                    f"    Item {data_idx + 1} is not a valid MNE data object. Skipping."
                )
                continue
            app.log(
                f"  Processing data object {data_idx + 1}/{len(data_list)} for '{cond_label_from_keys}'..."
            )
            # Only lazy epochs need to load a recording here. Every object
            # still gets its own collection on exit.
            if not is_evoked and not data_object.preload:
                gc.collect()
            object_started = perf_counter()
            data_eeg = None
            try:
                if not is_evoked:  # Epochs
                    if not data_object.preload:
                        data_object.load_data()
                    if len(data_object.events) == 0:
                        app.log("    Epochs object 0 events. Skip.")
                        continue

                    # ...
                pick_started = perf_counter()
                eeg_pick_indices = None
                if is_evoked or isinstance(data_object, mne.BaseEpochs):
                    candidate_indices = _eeg_pick_indices(
                        data_object,
                        is_evoked=is_evoked,
                    )
                    if candidate_indices.size:
                        eeg_pick_indices = candidate_indices
                        current_ch_names_from_obj = [
                            data_object.ch_names[int(index)]
                            for index in eeg_pick_indices
                        ]
                    else:
                        # Preserve MNE's established exception/warning behavior
                        # for the unusual no-EEG/all-bad case.
                        data_eeg = data_object.copy().pick(
                            "eeg", exclude="bads" if not is_evoked else []
                        )
                        current_ch_names_from_obj = list(data_eeg.info["ch_names"])
                else:
                    # Custom MNE-like objects may implement pick semantics that
                    # cannot be reproduced safely from their Info structure.
                    data_eeg = data_object.copy().pick(
                        "eeg", exclude="bads" if not is_evoked else []
                    )
                    current_ch_names_from_obj = list(data_eeg.info["ch_names"])
                _log_export_timing(
                    "object_pick_eeg",
                    pick_started,
                    pid=pid,
                    condition=cond_label_from_keys,
                    object_index=data_idx + 1,
                )
                if not current_ch_names_from_obj:
                    app.log("    No good EEG channels. Skip.")
                    continue

                sfreq = (
                    data_object.info["sfreq"]
                    if data_eeg is None
                    else data_eeg.info["sfreq"]
                )
                if onset_epoching and (is_evoked or frequency_protocol.status != "onset_only" or len(data_list) != 1):
                    raise SpectralEligibilityError("Expected one group of reviewed onset epochs per condition.")
                if is_evoked:
                    if custom_repetition_average:
                        raise PipelineExecutionError(
                            "A different repetition-averaging method requires the original Epochs; this Evoked input is already averaged."
                        )
                    avg_data = (
                        data_object.data[eeg_pick_indices, :]
                        if data_eeg is None
                        else data_eeg.data
                    )
                else:  # Epochs
                    read_started = perf_counter()
                    ep_data = (
                        _epochs_for_average(
                            data_object, eeg_pick_indices, custom=custom_repetition_average,
                        )
                        if data_eeg is None
                        else data_eeg.get_data()
                    )
                    metadata_started = perf_counter()
                    read_seconds = metadata_started - read_started
                    md = getattr(data_object, "metadata", None)
                    if md is None or md.empty:
                        raise SpectralEligibilityError("Locked FFT crop metadata is required for every epoch.")
                    if onset_epoching:
                        crop_mode = "onset_relative_linear_v1"
                        _validate_onset_epoch_metadata(
                            md, app.settings, cond_label_from_keys, len(ep_data), ep_data.shape[-1], sfreq,
                        )
                        n55 = first55_samp = last55_samp = n_step = None
                    else:
                        if frequency_protocol.oddball_rate_hz is None:
                            raise SpectralEligibilityError("Periodic epoch metadata requires an oddball rate.")
                        if has_span_plan or "analysis_span_plan_version" in md:
                            if len(data_list) != 1:
                                raise SpectralEligibilityError("Expected one reviewed Epochs object per condition.")
                            if reviewed_rows is None:
                                reviewed_rows, drift_by_condition = _reviewed_epoch_rows(
                                    app.settings, frequency_protocol, sfreq,
                                )
                            drift = drift_by_condition.get(cond_label_from_keys)
                        crop_mode, n55, first55_samp, last55_samp, n_step = _validate_target_epoch_metadata(
                            md, len(ep_data), ep_data.shape[-1], sfreq, frequency_protocol.oddball_rate_hz,
                            protocol=frequency_protocol, events=data_object.events, recording_id=recording_id,
                            condition_code=getattr(data_object, "event_id", {}).get(cond_label_from_keys),
                            expected=reviewed_rows.get(cond_label_from_keys, []) if reviewed_rows is not None else None,
                        )
                    fallback_reason = ""
                    _log_export_timing(
                        "epochs_metadata_crop", metadata_started, pid=pid, condition=cond_label_from_keys,
                        object_index=data_idx + 1, extra=f"crop_mode={crop_mode}",
                    )
                    average_started = perf_counter() - read_seconds
                    avg_data = pipeline_plan.execute(
                        "repetition_average", _mean_epochs_float64, ep_data,
                    )
                    avg_data = _pipeline_array(
                        avg_data, shape=ep_data.shape[1:], stage="repetition_average",
                    )
                    del ep_data
                    _log_export_timing(
                        "epochs_get_data_average",
                        average_started,
                        pid=pid,
                        condition=cond_label_from_keys,
                        object_index=data_idx + 1,
                    )
                num_channels, num_times = avg_data.shape
                channel_keys = {str(name).strip().casefold() for name in current_ch_names_from_obj}
                if "" in channel_keys or len(channel_keys) != num_channels:
                    raise SpectralEligibilityError("Each retained EEG channel must have one unique name.")
                ordered_electrode_names_for_df = []

                if resolve_recording_contract(
                    app.settings if isinstance(getattr(app, "settings", None), dict) else {}
                ).recorded_channel_geometry:
                    ordered_electrode_names_for_df = current_ch_names_from_obj
                elif num_channels == len(DEFAULT_ELECTRODE_NAMES_64):
                    order = _biosemi64_indices(current_ch_names_from_obj)
                    if not avg_data.flags.c_contiguous or order != list(range(num_channels)):
                        avg_data = avg_data[order, :]
                    ordered_electrode_names_for_df = list(DEFAULT_ELECTRODE_NAMES_64)
                    app.log(f"    Standardized channel order to {num_channels} channels.")
                else:
                    app.log(
                        f"    Warn: Found {num_channels} channels. Using actual names/order."
                    )
                    ordered_electrode_names_for_df = current_ch_names_from_obj

                if valid_data_count == 0:
                    final_num_channels = num_channels
                    final_electrode_names_ordered = ordered_electrode_names_for_df
                if (
                    num_channels != final_num_channels
                    or ordered_electrode_names_for_df != final_electrode_names_ordered
                ):
                    raise SpectralEligibilityError(
                        "Inconsistent EEG channels across objects. A partial average is not permitted."
                    )

                if is_evoked:
                    crop_started = perf_counter()
                    try:
                        if evoked_plan is None:
                            evoked_plan, event_id_map, approved_starts = _evoked_source_plan(
                                app, frequency_protocol, recording_id,
                            )
                        condition_id = _resolve_condition_id(event_id_map, cond_label_from_keys)
                        if condition_id is None:
                            raise ValueError("No unique recording marker identifies this condition.")
                        (avg_data, crop_mode, n55, first55_samp, last55_samp, n_step,
                         fallback_reason, drift) = _attempt_legacy_55_onbin_crop(
                            avg_data=avg_data, sfreq=float(sfreq), data_idx=data_idx,
                            condition_id=condition_id, plan=evoked_plan, approved_starts=approved_starts,
                            epoch_first=data_object.first,
                            object_count=len(data_list), nave=data_object.nave,
                            oddball_rate_hz=frequency_protocol.oddball_rate_hz,
                            oddball_every_n=frequency_protocol.oddball_every_n,
                            oddball_marker_code=frequency_protocol.oddball_marker_code_for_condition(
                                condition_id, recording_id=recording_id,
                            ),
                        )
                        num_channels, num_times = avg_data.shape
                    except (ValueError, RuntimeError, OSError) as exc:
                        raise SpectralEligibilityError(
                            f"Cannot verify the Evoked FFT crop for {cond_label_from_keys}: {exc}"
                        ) from exc
                    _log_export_timing(
                        "legacy_event_crop",
                        crop_started,
                        pid=pid,
                        condition=cond_label_from_keys,
                        object_index=data_idx + 1,
                        extra=f"crop_mode={crop_mode}",
                    )

                source_integrity_receipts.append(
                    require_finite_retained_signal(
                        avg_data,
                        electrode_names=ordered_electrode_names_for_df,
                        recording_id=_run_identity_payload(
                            app,
                            fallback_recording_id=pid,
                        )["recording_id"],
                        condition_label=cond_label_from_keys,
                    ).to_payload()
                )

                # The built-in mean owns its result. An Evoked or a custom
                # implementation can instead expose a view of the source.
                if not is_evoked and not custom_repetition_average:
                    avg_data *= 1e6
                    avg_data_uv = avg_data
                else:
                    avg_data_uv = avg_data * 1e6
                del avg_data
                if data_idx == 0:
                    peak_uv = max(abs(avg_data_uv.min()), abs(avg_data_uv.max()))
                    app.log(
                        f"    Scaling to uV. Max: {peak_uv:.2f} uV"
                    )

                fft_started = perf_counter()
                spectrum_result = pipeline_plan.execute(
                    "spectrum", _amplitude_spectrum, avg_data_uv, sfreq,
                )
                del avg_data_uv
                if not isinstance(spectrum_result, tuple) or len(spectrum_result) != 2:
                    raise PipelineExecutionError("Amplitude spectrum must return its frequency and amplitude arrays.")
                fft_frequencies, fft_amplitudes = spectrum_result
                fft_frequencies = _pipeline_array(
                    fft_frequencies, shape=(num_times // 2 + 1,), stage="spectrum",
                )
                fft_amplitudes = _pipeline_array(
                    fft_amplitudes, shape=(num_channels, num_times // 2 + 1), stage="spectrum",
                )
                if not np.array_equal(fft_frequencies, np.fft.rfftfreq(num_times, d=1.0 / sfreq)):
                    raise PipelineExecutionError("Amplitude spectrum changed the required on-bin frequency grid.")
                _require_nonnegative_spectrum(fft_amplitudes, "Amplitude spectrum")
                _log_export_timing(
                    "fft_amplitudes",
                    fft_started,
                    pid=pid,
                    condition=cond_label_from_keys,
                    object_index=data_idx + 1,
                    extra=f"channels={num_channels} samples={num_times}",
                )

                run_settings = getattr(app, "settings", None)
                if not isinstance(run_settings, dict):
                    raise SpectralEligibilityError(
                        "Post-processing requires a dictionary run-settings snapshot."
                    )
                source_info = data_object.info if data_eeg is None else data_eeg.info
                object_eligibility = resolve_spectral_eligibility(
                    method_version=eligibility_version,
                    protocol=frequency_protocol,
                    sampling_rate_hz=sfreq,
                    analyzed_samples=num_times,
                    requested_high_pass_hz=run_settings.get("high_pass"),
                    requested_low_pass_hz=run_settings.get("low_pass"),
                    applied_high_pass_hz=source_info.get("highpass"),
                    applied_low_pass_hz=source_info.get("lowpass"),
                    filter_method_version=filter_edge_version(run_settings),
                    applied_notch_centers_hz=_applied_notch_centers(run_settings),
                    notch_half_width_hz=FFT_MULTINOTCH_HALF_WIDTH_HZ,
                    notch_method_version=FFT_MULTINOTCH_METHOD_VERSION,
                )
                if not object_eligibility.targets:
                    raise SpectralEligibilityError(
                        "The applied filter/Nyquist range contains no project oddball "
                        "harmonic targets."
                    )
                if condition_eligibility is None:
                    condition_eligibility = object_eligibility
                    target_frequencies = np.asarray(
                        [
                            float(item.target.frequency_hz)
                            for item in object_eligibility.targets
                        ],
                        dtype=float,
                    )
                    full_snr_max_frequency = float(
                        object_eligibility.applied_filter.applied_low_pass_hz
                    )
                    app.log(
                        "    Canonical spectral eligibility: "
                        f"{len(object_eligibility.eligible_targets)} eligible of "
                        f"{len(object_eligibility.targets)} filter-reachable project "
                        f"harmonics; df={float(object_eligibility.bin_width_hz):.9g} Hz."
                    )
                elif object_eligibility.fingerprint != condition_eligibility.fingerprint:
                    raise SpectralEligibilityError(
                        "Multiple FFT inputs for one condition have different filter, "
                        "notch, grid, or harmonic eligibility. A partial average is not "
                        "permitted."
                    )

                source_file_name = os.path.basename(app.data_paths[0]) if app.data_paths else pid
                neighbors_started = perf_counter()
                marker_warning = ""
                if drift is not None and drift.first_order is not None:
                    first, repetition = drift.first_order, drift.repetition
                    for item in object_eligibility.eligible_non_presentation_targets:
                        order = item.target.oddball_harmonic_order
                        if order >= first:
                            marker_warning = (
                                f"Repetition {repetition + 1} marker spacing predicts more than half a bin "
                                f"of drift at oddball H{order} and higher orders. Check stimulus timing."
                            )
                            break
                if drift is not None and drift.phase_warning:
                    marker_warning = f"{marker_warning} {drift.phase_warning}".strip()
                if marker_warning:
                    app.log(f"Warning: {cond_label_from_keys} | {marker_warning}")
                fft_neighbors_rows.extend(
                    build_fft_neighbors_rows(
                        file_name=source_file_name,
                        condition_label=cond_label_from_keys,
                        condition_id=cond_label_from_keys,
                        repetition_index=str(data_idx + 1),
                        electrode_names=ordered_electrode_names_for_df,
                        fft_amplitudes=fft_amplitudes,
                        freqs=fft_frequencies,
                        fs=sfreq,
                        n_samples=num_times,
                        target_freq=frequency_protocol.oddball_rate_hz,
                        crop_mode=crop_mode,
                        n55=n55,
                        first55_samp=first55_samp,
                        last55_samp=last55_samp,
                        n_step=n_step,
                        fallback_reason=fallback_reason,
                        marker_warning=marker_warning,
                    )
                )
                _log_export_timing(
                    "fft_neighbors_rows",
                    neighbors_started,
                    pid=pid,
                    condition=cond_label_from_keys,
                    object_index=data_idx + 1,
                    extra=f"rows={len(fft_neighbors_rows)}",
                )

                # Full-spectrum SNR uses the already-computed FFT amplitudes.
                full_snr_started = perf_counter()
                if len(data_list) == 1:
                    full_snr_max_freq = min(
                        full_snr_max_frequency,
                        float(fft_frequencies[-1]),
                    )
                    full_snr_grid = _full_snr_grid(full_snr_max_freq)
                    highest_full_snr_frequency = (
                        float(full_snr_grid[-1])
                        if len(full_snr_grid)
                        else 0.0
                    )
                    full_snr_bin_count = min(
                        len(fft_frequencies),
                        int(
                            np.searchsorted(
                                fft_frequencies,
                                highest_full_snr_frequency,
                                side="left",
                            )
                        )
                        + 1,
                    )
                    full_snr_matrix = pipeline_plan.execute(
                        "full_snr", _full_snr,
                        fft_amplitudes,
                        output_bin_count=full_snr_bin_count,
                    )
                    full_snr_frequencies = fft_frequencies[:full_snr_bin_count]
                else:
                    # Multiple objects can carry distinct sampling grids while
                    # retaining the same FFT matrix shape. Keep the established
                    # full-spectrum accumulation for that uncommon case.
                    full_snr_matrix = pipeline_plan.execute(
                        "full_snr", _full_snr, fft_amplitudes,
                        output_bin_count=None,
                    )
                    full_snr_frequencies = fft_frequencies
                _log_export_timing(
                    "full_snr_compute",
                    full_snr_started,
                    pid=pid,
                    condition=cond_label_from_keys,
                    object_index=data_idx + 1,
                    extra=f"channels={num_channels} bins={fft_amplitudes.shape[1]}",
                )
                full_snr_matrix = _pipeline_array(
                    full_snr_matrix, shape=(num_channels, len(full_snr_frequencies)),
                    stage="full_snr",
                )
                _require_nonnegative_spectrum(full_snr_matrix, "full_snr")

                num_target_freqs = len(target_frequencies)
                metrics_fft = np.full(
                    (final_num_channels, num_target_freqs),
                    np.nan,
                    dtype=float,
                )
                metrics_snr = np.full_like(metrics_fft, np.nan)
                metrics_z = np.full_like(metrics_fft, np.nan)
                metrics_bca = np.full_like(metrics_fft, np.nan)

                target_metrics_started = perf_counter()
                if condition_eligibility is None:
                    raise SpectralEligibilityError(
                        "Spectral eligibility was not resolved for this FFT input."
                    )
                eligibility_fingerprint = condition_eligibility.fingerprint
                target_labels = [
                    (
                        f"{item.target.frequency_hz.numerator}/{item.target.frequency_hz.denominator}",
                        ",".join(map(str, item.noise_candidate_bin_indices)),
                    )
                    for item in condition_eligibility.targets
                ]
                channel_metrics = ()
                if (
                    not custom_target_metrics
                    and compute_qc14_standard_metrics is _STANDARD_TARGET_METRIC
                    and final_num_channels >= 4
                    and final_num_channels * num_target_freqs <= _MAX_STAGED_TARGET_METRICS
                ):
                    try:
                        channel_metrics = tuple(
                            compute_qc14_standard_metrics_for_channels(
                                fft_amplitudes,
                                target_idx=availability.target_bin_index,
                                candidate_bin_indices=availability.noise_candidate_bin_indices,
                                static_metrics_available=availability.standard_metrics_available,
                                static_reason_codes=availability.reason_codes,
                                target_amplitude_status=availability.target_amplitude_status,
                            )
                            for availability in condition_eligibility.targets
                        )
                    except MemoryError:
                        channel_metrics = ()
                for chan_idx in range(final_num_channels):
                    channel_amplitudes = fft_amplitudes[chan_idx, :]
                    for freq_idx, availability in enumerate(
                        condition_eligibility.targets
                    ):
                        batch = channel_metrics[freq_idx] if channel_metrics else None
                        if batch is not None:
                            metric_result = batch[chan_idx]
                        else:
                            metric_result = pipeline_plan.execute(
                                "target_metrics", compute_qc14_standard_metrics,
                                channel_amplitudes,
                                target_idx=availability.target_bin_index,
                                candidate_bin_indices=(
                                    availability.noise_candidate_bin_indices
                                ),
                                static_metrics_available=(
                                    availability.standard_metrics_available
                                ),
                                static_reason_codes=availability.reason_codes,
                                target_amplitude_status=(
                                    availability.target_amplitude_status
                                ),
                            )
                        if not isinstance(metric_result, QC14NoiseMetricResult):
                            raise PipelineExecutionError(
                                "Target-frequency metrics must return the typed metric and availability result."
                            )
                        if metric_result.target_bin_index != availability.target_bin_index or metric_result.candidate_bin_indices != tuple(availability.noise_candidate_bin_indices):
                            raise PipelineExecutionError("Target-frequency metrics changed the validated frequency/noise domain.")
                        if not availability.standard_metrics_available and any(
                            value is not None for value in (metric_result.bca, metric_result.snr, metric_result.local_z)
                        ):
                            raise PipelineExecutionError("A metric method cannot enable a spectrally ineligible target.")
                        if availability.target_amplitude_status != "available" and metric_result.target_amplitude_status not in {availability.target_amplitude_status, "unavailable"}:
                            raise PipelineExecutionError("A metric method cannot upgrade unavailable target-amplitude evidence.")
                        if custom_target_metrics:
                            _validate_target_metrics(metric_result)
                        if (
                            metric_result.target_amplitude is not None
                            and metric_result.target_amplitude_status != "unavailable"
                        ):
                            metrics_fft[chan_idx, freq_idx] = (
                                metric_result.target_amplitude
                            )
                        if metric_result.snr is not None:
                            metrics_snr[chan_idx, freq_idx] = metric_result.snr
                        if metric_result.local_z is not None:
                            metrics_z[chan_idx, freq_idx] = metric_result.local_z
                        if metric_result.bca is not None:
                            metrics_bca[chan_idx, freq_idx] = metric_result.bca
                        elif baker_baseline and "no_retained_noise_bins" in metric_result.reason_codes:
                            tied_noise_cells.add((chan_idx, freq_idx))
                        frequency_label, candidate_bins_label = target_labels[freq_idx]
                        if custom_target_metrics:
                            # Equal bin indices from a registered method can have distinct text.
                            candidate_bins_label = ",".join(map(str, metric_result.candidate_bin_indices))
                        spectral_metric_qc_rows.append(
                            {
                                "Source File": source_file_name,
                                "Condition": cond_label_from_keys,
                                "FFT Input Index": data_idx + 1,
                                "Electrode": ordered_electrode_names_for_df[chan_idx],
                                "Eligibility Fingerprint": (
                                    eligibility_fingerprint
                                ),
                                "Oddball Harmonic Order": (
                                    availability.target.oddball_harmonic_order
                                ),
                                "Presentation Harmonic Order": (
                                    availability.target.presentation_harmonic_order
                                    if availability.target.presentation_harmonic_order
                                    is not None
                                    else ""
                                ),
                                "Target Frequency Exact (Hz)": frequency_label,
                                "Target FFT Bin": availability.target_bin_index,
                                "Noise Candidate FFT Bins": candidate_bins_label,
                                "Noise Retained FFT Bins": ",".join(
                                    str(value)
                                    for value in metric_result.retained_bin_indices
                                ),
                                "Target Amplitude Status": (
                                    metric_result.target_amplitude_status
                                ),
                                "BCA Status": metric_result.bca_status,
                                "SNR Status": metric_result.snr_status,
                                "Local Z Status": metric_result.local_z_status,
                                "Noise Mean (uV)": metric_result.noise_mean,
                                "Noise Population SD (uV)": (
                                    metric_result.noise_population_sd
                                ),
                                "Reason Codes": ";".join(
                                    metric_result.reason_codes
                                ),
                            }
                        )
                del channel_metrics
                _log_export_timing(
                    "target_metrics_loop",
                    target_metrics_started,
                    pid=pid,
                    condition=cond_label_from_keys,
                    object_index=data_idx + 1,
                    extra=f"channels={final_num_channels} targets={num_target_freqs}",
                )

                if occurrence_values is not None:
                    _capture_occurrence_values(
                        occurrence_values, fft=metrics_fft, snr=metrics_snr,
                        z=metrics_z, bca=metrics_bca,
                        full_snr=full_snr_matrix, full_fft=fft_amplitudes,
                    )
                if accum["fft"] is None:
                    accum = {
                        "fft": metrics_fft,
                        "snr": metrics_snr,
                        "z": metrics_z,
                        "bca": metrics_bca,
                    }
                    full_snr_accum = full_snr_matrix
                    full_fft_accum = fft_amplitudes
                else:
                    accum["fft"] += metrics_fft
                    accum["snr"] += metrics_snr
                    accum["z"] += metrics_z
                    accum["bca"] += metrics_bca
                    full_snr_accum += full_snr_matrix
                    full_fft_accum += fft_amplitudes
                try:
                    retained_occurrences.extend(_retained_occurrence_receipts(data_object, data_idx + 1))
                except (KeyError, TypeError, ValueError, OverflowError) as exc:
                    raise SpectralEligibilityError(f"Invalid retained occurrence metadata: {exc}") from exc
                valid_data_count += 1
            except Exception as e:
                app.log(
                    f"!!! Error post-processing data object {data_idx + 1}: {e}\n{traceback.format_exc()}"
                )
                if isinstance(e, (SpectralEligibilityError, OutputIntegrityError, PipelineExecutionError)):
                    export_receipts.append(
                        _blocked_export_receipt(
                            app,
                            pid=pid,
                            condition_label=cond_label_from_keys,
                            path=full_excel_path,
                            stage=(
                                e.stage
                                if isinstance(e, OutputIntegrityError)
                                else "pipeline_method" if isinstance(e, PipelineExecutionError)
                                else "spectral_eligibility"
                            ),
                            reason=str(e),
                            integrity_failure=(
                                e.to_payload()
                                if isinstance(e, OutputIntegrityError)
                                else None
                            ),
                        )
                    )
                    raise
            finally:
                _log_export_timing(
                    "data_object_total",
                    object_started,
                    pid=pid,
                    condition=cond_label_from_keys,
                    object_index=data_idx + 1,
                )
                del data_eeg
                # Only the accumulators need to retain spectra. A tuple and
                # the last channel view can otherwise pin a whole FFT.
                spectrum_result = fft_amplitudes = channel_amplitudes = full_snr_matrix = None
                # Trial files export a single, still-referenced combined array.
                # The final collection below already covers that group.
                if not onset_epoching:
                    gc.collect()

        if 0 < valid_data_count < len(data_list):
            reason = (
                f"Only {valid_data_count} of {len(data_list)} objects for "
                f"{cond_label_from_keys} were valid. A partial average is not permitted."
            )
            export_receipts.append(
                _blocked_export_receipt(
                    app, pid=pid, condition_label=cond_label_from_keys,
                    path=full_excel_path, stage="spectral_eligibility", reason=reason,
                )
            )
            raise SpectralEligibilityError(reason)
        if valid_data_count > 0 and final_electrode_names_ordered:
            if condition_eligibility is None:
                raise SpectralEligibilityError(
                    "No canonical spectral eligibility result was retained for export."
                )
            dataframe_started = perf_counter()
            avg_metrics = {
                key: _aggregate_occurrences(
                    pipeline_plan, value, valid_data_count, metric_name=key,
                    occurrence_values=occurrence_values,
                )
                for key, value in accum.items()
            }
            try:
                bca_integrity_receipt = require_finite_computable_bca(
                    avg_metrics["bca"],
                    electrode_names=final_electrode_names_ordered,
                    target_availability=condition_eligibility.targets,
                    unavailable_cells=tied_noise_cells,
                    recording_id=_run_identity_payload(
                        app,
                        fallback_recording_id=pid,
                    )["recording_id"],
                    condition_label=cond_label_from_keys,
                ).to_payload()
            except OutputIntegrityError as integrity_error:
                export_receipts.append(
                    _blocked_export_receipt(
                        app,
                        pid=pid,
                        condition_label=cond_label_from_keys,
                        path=full_excel_path,
                        stage=integrity_error.stage,
                        reason=str(integrity_error),
                        integrity_failure=integrity_error.to_payload(),
                    )
                )
                app.log(
                    "!!! Technical output integrity failure: "
                    f"{integrity_error}"
                )
                raise
            freq_column_names = frequency_column_names(target_frequencies)
            full_snr_avg = (
                _aggregate_occurrences(
                    pipeline_plan, full_snr_accum, valid_data_count,
                    metric_name="full_snr", occurrence_values=occurrence_values,
                ) if full_snr_accum is not None else None
            )
            del full_snr_accum
            full_fft_avg = (
                _aggregate_occurrences(
                    pipeline_plan, full_fft_accum, valid_data_count,
                    metric_name="full_fft", occurrence_values=occurrence_values,
                ) if full_fft_accum is not None else None
            )
            del full_fft_accum, occurrence_values

            dataframes_to_save = {
                "FFT Amplitude (uV)": pd.DataFrame(
                    avg_metrics["fft"],
                    index=final_electrode_names_ordered,
                    columns=freq_column_names,
                ),
                "SNR": pd.DataFrame(
                    avg_metrics["snr"],
                    index=final_electrode_names_ordered,
                    columns=freq_column_names,
                ),
                "Z Score": pd.DataFrame(
                    avg_metrics["z"],
                    index=final_electrode_names_ordered,
                    columns=freq_column_names,
                ),
                "BCA (uV)": pd.DataFrame(
                    avg_metrics["bca"],
                    index=final_electrode_names_ordered,
                    columns=freq_column_names,
                ),
            }
            if full_snr_avg is not None and full_snr_frequencies is not None:
                full_snr_dataframe_started = perf_counter()
                max_freq = min(full_snr_max_frequency, float(fft_frequencies[-1]))
                freq_grid = _full_snr_grid(max_freq)

                interp_snr = np.zeros((full_snr_avg.shape[0], len(freq_grid)))
                for ch_idx in range(full_snr_avg.shape[0]):
                    interp_snr[ch_idx] = np.interp(
                        freq_grid,
                        full_snr_frequencies,
                        full_snr_avg[ch_idx],
                    )

                freq_cols_full = [f"{f:.4f}_Hz" for f in freq_grid]

                dataframes_to_save["FullSNR"] = pd.DataFrame(
                    interp_snr,
                    index=final_electrode_names_ordered,
                    columns=freq_cols_full,
                )
                _log_export_timing(
                    "full_snr_dataframe",
                    full_snr_dataframe_started,
                    pid=pid,
                    condition=cond_label_from_keys,
                    path=full_excel_path,
                    extra=f"channels={full_snr_avg.shape[0]} freqs={len(freq_grid)}",
                )
                del full_snr_avg, interp_snr
            if full_fft_avg is not None:
                dataframes_to_save["FullFFT Amplitude (uV)"] = pd.DataFrame(
                    full_fft_avg,
                    index=final_electrode_names_ordered,
                    columns=frequency_column_names(fft_frequencies),
                )
                del full_fft_avg
            for df_name_iter in dataframes_to_save:
                dataframes_to_save[df_name_iter].insert(
                    0, "Electrode", dataframes_to_save[df_name_iter].index
                )

            neighbor_columns = [
                "file_name",
                "condition_label",
                "condition_id",
                "repetition_index",
                "channel_or_roi",
                "target",
                "fs",
                "N",
                "T_sec",
                "df_hz",
                "k0",
                "f_bin_hz",
                "crop_mode",
                "n55",
                "first55_samp",
                "last55_samp",
                "N_step",
                "N_mod_step",
                "fallback_reason",
                *[f"amp_m{i}" for i in range(11, 0, -1)],
                *[f"amp_p{i}" for i in range(1, 12)],
                "warning",
            ]
            fft_neighbors_df = pd.DataFrame(fft_neighbors_rows)
            if fft_neighbors_df.empty:
                fft_neighbors_df = pd.DataFrame(columns=neighbor_columns)
            else:
                fft_neighbors_df = fft_neighbors_df.reindex(columns=neighbor_columns)
            spectral_eligibility_df = pd.DataFrame(
                condition_eligibility.to_rows()
            )
            spectral_metric_qc_df = pd.DataFrame(spectral_metric_qc_rows)
            del fft_neighbors_rows, spectral_metric_qc_rows
            if custom_target_metrics:
                spectral_metric_qc_df["Target Metric Method"] = target_method.method_id
            _log_export_timing(
                "dataframes_to_save",
                dataframe_started,
                pid=pid,
                condition=cond_label_from_keys,
                path=full_excel_path,
                extra=(
                    f"sheets={len(dataframes_to_save)} "
                    f"neighbor_rows={len(fft_neighbors_df)} "
                    f"eligibility_rows={len(spectral_eligibility_df)} "
                    f"metric_qc_rows={len(spectral_metric_qc_df)}"
                ),
            )

            try:
                workbook_started = perf_counter()
                condition_repair = condition_interpolation_export_provenance(
                    getattr(app, "settings", {}) or {}, cond_label_from_keys,
                )
                trigger_interpretation = _trigger_interpretation_payload(
                    frequency_protocol, app.settings, cond_label_from_keys,
                )
                workbook_write_receipt = write_results_workbook(
                    full_excel_path=full_excel_path,
                    dataframes_to_save=dataframes_to_save,
                    fft_neighbors_df=fft_neighbors_df,
                    spectral_eligibility_df=spectral_eligibility_df,
                    spectral_metric_qc_df=spectral_metric_qc_df,
                    timing_sink=export_timing_sink if isinstance(export_timing_sink, list) else None,
                    spectral_metadata={
                        **pipeline_identity,
                        **preset_metadata,
                        **trigger_interpretation,
                        "sampling_frequency_hz": float(sfreq),
                        "fft_sample_count": int(num_times),
                        "frequencies_hz": fft_frequencies,
                        "condition_label": cond_label_from_keys,
                        "frequency_protocol": frequency_protocol.to_manifest(),
                        "spectral_eligibility_fingerprint": condition_eligibility.fingerprint,
                        "retained_occurrences": retained_occurrences,
                        "full_fft_units": "uV",
                        "full_snr_units": "ratio",
                        **({"condition_electrode_interpolation": condition_repair} if condition_repair else {}),
                    },
                )
                export_receipts.append(
                    _fingerprinted_export_receipt({
                        "version": RECORDING_CONDITION_EXPORT_RECEIPT_VERSION,
                        "status": "written",
                        **pipeline_identity,
                        **preset_metadata,
                        **_run_identity_payload(
                            app,
                            fallback_recording_id=pid,
                        ),
                        "condition_label": cond_label_from_keys,
                        "path": str(Path(full_excel_path).resolve()),
                        **trigger_interpretation,
                        "protocol_fingerprint": frequency_protocol.fingerprint,
                        "spectral_eligibility_fingerprint": (
                            condition_eligibility.fingerprint
                        ),
                        "expected_data_object_count": len(data_list),
                        "contributing_data_object_count": valid_data_count,
                        "retained_occurrence_count": len(retained_occurrences),
                        "retained_occurrences": retained_occurrences,
                        "finite_integrity": [
                            *source_integrity_receipts,
                            bca_integrity_receipt,
                        ],
                        "workbook_write": workbook_write_receipt,
                        **({"condition_electrode_interpolation": condition_repair} if condition_repair else {}),
                    })
                )
                _log_export_timing(
                    "workbook_write",
                    workbook_started,
                    pid=pid,
                    condition=cond_label_from_keys,
                    path=full_excel_path,
                )
                app.log(f"Successfully saved results: {excel_filename}")
                any_results_saved = True
            except Exception as write_err:
                if not (
                    export_receipts
                    and export_receipts[-1].get("condition_label")
                    == cond_label_from_keys
                    and export_receipts[-1].get("status") == "written"
                ):
                    export_receipts.append(
                        _blocked_export_receipt(
                            app,
                            pid=pid,
                            condition_label=cond_label_from_keys,
                            path=full_excel_path,
                            stage=(
                                write_err.stage
                                if isinstance(write_err, OutputIntegrityError)
                                else "workbook_write"
                            ),
                            reason=str(write_err),
                            integrity_failure=(
                                write_err.to_payload()
                                if isinstance(write_err, OutputIntegrityError)
                                else None
                            ),
                        )
                    )
                app.log(
                    f"!!! Error writing results file {full_excel_path}: {write_err}\n{traceback.format_exc()}"
                )
                raise
            del dataframes_to_save, fft_neighbors_df, spectral_eligibility_df, spectral_metric_qc_df
        else:
            app.log(
                f"No valid data to save for '{cond_label_from_keys}' (PID: {pid}). No results file generated."
            )
            export_receipts.append(
                _blocked_export_receipt(
                    app,
                    pid=pid,
                    condition_label=cond_label_from_keys,
                    path=full_excel_path,
                    stage="condition_input",
                    reason="No valid retained data object reached workbook export.",
                )
            )
        _log_export_timing(
            "condition_total",
            condition_started,
            pid=pid,
            condition=cond_label_from_keys,
            path=full_excel_path,
        )

    if not any_results_saved:
        app.log("Warning: Post-processing completed, but no result files were saved.")
    del current_epochs_data_source
    gc.collect()
    _log_export_timing("post_process_total", post_started, pid=pid, path=parent_folder)
    app.log("--- Post-processing finished. ---")
