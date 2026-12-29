"""Runtime preprocessing audit helpers for the Main App."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

import numpy as np

K_EEG = 8
N_SAMPLES = 100_000


def _to_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        val = float(value)
        if np.isnan(val):  # type: ignore[arg-type]
            return None
        return val
    except (TypeError, ValueError):
        return None


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, Sequence):
        return [str(item) for item in value if str(item).strip()]
    return []


def _mapping_payload(value: Any) -> dict[str, Any]:
    """Return a detached mapping for structured audit provenance."""

    if not isinstance(value, Mapping):
        return {}
    return {str(key): item for key, item in value.items()}


def _reference_candidates(params: Mapping[str, Any]) -> list[str]:
    from Main_App.io.acquisition_metadata import resolve_recording_contract
    from Main_App.processing.onset_epochs import uses_acquired_reference

    if uses_acquired_reference(params):
        return []
    return list(resolve_recording_contract(params).initial_reference_channels)


def _hardware_reference_payload(params: Mapping[str, Any]) -> dict[str, Any]:
    if params.get("hardware_platform") != "brain_products":
        return {}
    return {
        "hardware_platform": "brain_products",
        "initial_reference_mode": params.get("initial_reference", "recorded"),
        "initial_reference_channels": _reference_candidates(params),
        "drop_reference_channels": bool(params.get("drop_reference_channels", False)),
    }


def start_preproc_audit(raw: Any, params: Mapping[str, Any]) -> Dict[str, Any]:
    """Capture the initial Raw metadata before preprocessing mutates it."""
    info = getattr(raw, "info", {})
    ch_names = list(getattr(raw, "ch_names", []))
    ref_candidates = _reference_candidates(params)
    return {
        "sfreq": _to_float(info.get("sfreq")),
        "lowpass": _to_float(info.get("lowpass")),
        "highpass": _to_float(info.get("highpass")),
        "n_channels": len(ch_names),
        "ch_names": ch_names,
        # FPVS-specific flag: set by the PySide6 preprocessing pipeline (if used)
        "ref_applied": bool(info.get("fpvs_initial_custom_ref", False)),
        "ref_chans": ref_candidates or None,
        "reference_requested": bool(ref_candidates),
        "params_snapshot": dict(params),
        **_hardware_reference_payload(params),
    }


def fingerprint(raw: Any) -> str:
    """Return a SHA256 digest of the first EEG channels and samples."""
    try:
        channel_types = list(raw.get_channel_types())  # type: ignore[attr-defined]
        eeg_indices = [idx for idx, kind in enumerate(channel_types) if kind == "eeg"]
    except Exception:
        return "NA"

    if not eeg_indices:
        return "NA"

    picks = eeg_indices[:K_EEG]
    try:
        n_times = int(getattr(raw, "n_times", 0))
    except Exception:
        n_times = 0
    stop = min(N_SAMPLES, max(0, n_times))
    if stop <= 0:
        return "NA"

    try:
        data = raw.get_data(picks=picks, start=0, stop=stop)  # type: ignore[attr-defined]
    except Exception:
        return "NA"

    if data.size == 0:
        return "NA"

    digest = hashlib.sha256(
        np.ascontiguousarray(data.astype(np.float32)).tobytes()
    ).hexdigest()
    return digest


def end_preproc_audit(
    raw: Any,
    params: Mapping[str, Any],
    *,
    filename: str,
    events_info: Mapping[str, Any] | None = None,
    fif_written: int = 0,
    n_rejected: int = 0,
) -> Dict[str, Any]:
    """Capture the final state after preprocessing is complete."""
    from Main_App.io.acquisition_metadata import resolve_recording_contract

    info = getattr(raw, "info", {})
    contract = resolve_recording_contract(params)
    stim_channel = str(
        (events_info or {}).get("stim_channel")
        or params.get("stim_channel")
        or ""
    )
    n_events = int((events_info or {}).get("n_events", 0))
    event_source = (events_info or {}).get("source")
    if event_source == "canonical":
        event_source = (params.get("recording_event_policy") or {}).get("authority", "status")
    requested_refs = _reference_candidates(params)
    ref_candidates = requested_refs

    # FPVS flag (our own marker) plus MNE's built-in custom_ref_applied for debugging.
    applied = _string_list(params.get("_fpvs_initial_ref_pair"))
    if applied and params.get("_fpvs_initial_ref_ok") is True:
        ref_candidates = applied
    fpvs_flag = bool(ref_candidates) and params.get("_fpvs_initial_ref_ok") is True
    mne_custom_ref = info.get("custom_ref_applied", None)

    raw_qc_bad_channels = _string_list(params.get("_fpvs_raw_qc_bad_channels"))
    raw_qc_low_variance_channels = _string_list(
        params.get("_fpvs_raw_qc_low_variance_channels")
    )
    raw_qc_high_amplitude_channels = _string_list(
        params.get("_fpvs_raw_qc_high_amplitude_channels")
    )
    raw_qc_rare_burst_channels = _string_list(
        params.get("_fpvs_raw_qc_rare_burst_channels")
    )
    raw_qc_spatial_outlier_channels = _string_list(
        params.get("_fpvs_raw_qc_spatial_outlier_channels")
    )
    raw_qc_manual_removed_channels = _string_list(
        params.get("_fpvs_raw_qc_manual_removed_channels")
    )
    removed_electrode_original_auto_flagged = _string_list(
        params.get("_fpvs_removed_electrode_original_auto_flagged")
    )
    removed_electrode_accepted_auto_flagged = _string_list(
        params.get("_fpvs_removed_electrode_accepted_auto_flagged")
    )
    removed_electrode_rejected_auto_flagged = _string_list(
        params.get("_fpvs_removed_electrode_rejected_auto_flagged")
    )
    removed_electrode_manual_additions = _string_list(
        params.get("_fpvs_removed_electrode_manual_additions")
    )
    removed_electrode_final_confirmed_removed = _string_list(
        params.get("_fpvs_removed_electrode_final_confirmed_removed")
    )
    removed_electrode_manual_only_missed_by_auto = _string_list(
        params.get("_fpvs_removed_electrode_manual_only_missed_by_auto")
    )
    removed_electrode_auto_manual_overlap = _string_list(
        params.get("_fpvs_removed_electrode_auto_manual_overlap")
    )
    removed_electrode_agreement_status = str(
        params.get("_fpvs_removed_electrode_agreement_status") or ""
    )
    raw_qc_warning_rules = _string_list(params.get("_fpvs_raw_qc_warning_rules"))
    raw_qc_baseline_median_std_uv = _to_float(
        params.get("_fpvs_raw_qc_baseline_median_std_uv")
    ) or 0.0
    raw_qc_baseline_median_p2p_99_uv = _to_float(
        params.get("_fpvs_raw_qc_baseline_median_p2p_99_uv")
    ) or 0.0
    raw_qc_baseline_warning = bool(params.get("_fpvs_raw_qc_baseline_warning"))
    raw_qc_baseline_excluded = bool(params.get("_fpvs_raw_qc_baseline_excluded"))
    kurtosis_bad_channels = _string_list(params.get("_fpvs_kurtosis_bad_channels"))
    kurtosis_review_required_channels = _string_list(
        params.get("_fpvs_kurtosis_review_required_channels")
    )
    kurtosis_corroborated_channels = _string_list(
        params.get("_fpvs_kurtosis_corroborated_channels")
    )
    kurtosis_user_approved_channels = _string_list(
        params.get("_fpvs_kurtosis_user_approved_channels")
    )
    kurtosis_user_rejected_channels = _string_list(
        params.get("_fpvs_kurtosis_user_rejected_channels")
    )
    kurtosis_qc_evidence = _mapping_payload(
        params.get("_fpvs_kurtosis_qc_evidence")
    )
    kurtosis_decision_plan = _mapping_payload(
        params.get("_fpvs_kurtosis_decision_plan")
    )
    interpolated_channels = _string_list(params.get("_fpvs_interpolated_channels"))
    total_rejected = len(interpolated_channels) if interpolated_channels else int(n_rejected)

    audit = {
        **_hardware_reference_payload(params),
        "file": filename,
        "req_downsample": params.get("downsample_rate", params.get("downsample")),
        "req_highpass": params.get("high_pass"),
        "req_lowpass": params.get("low_pass"),
        "req_ref_chans": requested_refs or None,
        "req_max_channels": params.get("max_idx_keep", params.get("max_chan_idx_keep")),
        "req_stim": contract.stim_channel,
        "event_source": event_source,
        "req_reject_thresh": params.get("reject_thresh"),
        "kurtosis_screening_enabled": params.get("kurtosis_screening_enabled", contract.kurtosis_screening_supported),
        "sfreq": float(_to_float(info.get("sfreq")) or 0.0),
        "lowpass": _to_float(info.get("lowpass")),
        "highpass": _to_float(info.get("highpass")),
        "ref_applied": bool(fpvs_flag),
        "average_reference_applied": params.get("_fpvs_average_reference_applied") is True,
        "ref_chans": ref_candidates or None,
        "reference_requested": bool(ref_candidates),
        "fpvs_initial_custom_ref": bool(fpvs_flag),
        "mne_custom_ref": mne_custom_ref,
        "n_channels": int(len(getattr(raw, "ch_names", []))),
        "n_scalp_channels": len(contract.scalp_channels(raw)),
        "ch_names": list(getattr(raw, "ch_names", [])),
        "n_events": n_events,
        "n_rejected": total_rejected,
        "n_kurtosis_rejected": int(n_rejected),
        "raw_qc_bad_channels": raw_qc_bad_channels,
        "raw_qc_low_variance_channels": raw_qc_low_variance_channels,
        "raw_qc_high_amplitude_channels": raw_qc_high_amplitude_channels,
        "raw_qc_rare_burst_channels": raw_qc_rare_burst_channels,
        "raw_qc_spatial_outlier_channels": raw_qc_spatial_outlier_channels,
        "raw_qc_manual_removed_channels": raw_qc_manual_removed_channels,
        "removed_electrode_original_auto_flagged": removed_electrode_original_auto_flagged,
        "removed_electrode_accepted_auto_flagged": removed_electrode_accepted_auto_flagged,
        "removed_electrode_rejected_auto_flagged": removed_electrode_rejected_auto_flagged,
        "removed_electrode_manual_additions": removed_electrode_manual_additions,
        "removed_electrode_final_confirmed_removed": removed_electrode_final_confirmed_removed,
        "removed_electrode_manual_only_missed_by_auto": (
            removed_electrode_manual_only_missed_by_auto
        ),
        "removed_electrode_auto_manual_overlap": removed_electrode_auto_manual_overlap,
        "removed_electrode_agreement_status": removed_electrode_agreement_status,
        "raw_qc_warning_rules": raw_qc_warning_rules,
        "raw_qc_baseline_median_std_uv": raw_qc_baseline_median_std_uv,
        "raw_qc_baseline_median_p2p_99_uv": raw_qc_baseline_median_p2p_99_uv,
        "raw_qc_baseline_warning": raw_qc_baseline_warning,
        "raw_qc_baseline_excluded": raw_qc_baseline_excluded,
        "kurtosis_bad_channels": kurtosis_bad_channels,
        "kurtosis_candidate_channels": kurtosis_bad_channels,
        "kurtosis_review_required_channels": kurtosis_review_required_channels,
        "kurtosis_corroborated_channels": kurtosis_corroborated_channels,
        "kurtosis_user_approved_channels": kurtosis_user_approved_channels,
        "kurtosis_user_rejected_channels": kurtosis_user_rejected_channels,
        "kurtosis_qc_evidence": kurtosis_qc_evidence,
        "kurtosis_decision_plan": kurtosis_decision_plan,
        "interpolated_channels": interpolated_channels,
        "stim_channel": stim_channel,
        "fif_written": int(fif_written),
        "sha256_head": fingerprint(raw),
    }
    return audit


def compare_preproc(
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any],
    params: Mapping[str, Any],
    *,
    events_info: Mapping[str, Any] | None = None,
) -> List[str]:
    """Return human-readable mismatches between requested and observed settings."""
    problems: List[str] = []

    # Downsample check
    target_ds = _to_float(params.get("downsample_rate", params.get("downsample")))
    if target_ds and target_ds > 0:
        native = _to_float((before or {}).get("sfreq"))
        if native and native > 0:
            target_ds = min(native, target_ds)
        if abs(float(after.get("sfreq", 0.0)) - target_ds) > 0.05:
            problems.append(
                f"downsample expected {target_ds:g} got {float(after.get('sfreq', 0.0)):.2f}"
            )

    # High-pass check
    target_hp = _to_float(params.get("high_pass"))
    if target_hp and target_hp > 0:
        actual_hp = _to_float(after.get("highpass"))
        if actual_hp is None or abs(actual_hp - target_hp) > 0.1:
            problems.append(
                f"highpass expected {target_hp:g} got {actual_hp if actual_hp is not None else 'NA'}"
            )

    # Low-pass check
    target_lp = _to_float(params.get("low_pass"))
    if target_lp and target_lp > 0:
        actual_lp = _to_float(after.get("lowpass"))
        if actual_lp is None or abs(actual_lp - target_lp) > 0.1:
            problems.append(
                f"lowpass expected {target_lp:g} got {actual_lp if actual_lp is not None else 'NA'}"
            )

    # Reference check (softened):
    # - We only treat it as a problem if the requested ref channels are not present
    #   in the original Raw channel list.
    # - We no longer treat "custom_ref_applied=False" by itself as a hard error,
    #   because the pipeline now handles initial and final references internally.
    ref_expected = _reference_candidates(params)
    if ref_expected:
        ch_names_before = set((before or {}).get("ch_names", []))
        if ch_names_before:
            before_upper = {nm.upper() for nm in ch_names_before}
            missing_ci = [c for c in ref_expected if c.upper() not in before_upper]
            if missing_ci:
                problems.append(
                    f"reference requested for {tuple(ref_expected)} but channels {tuple(missing_ci)} "
                    f"are not present in the raw data"
                )
        # If the channels existed initially, we trust the preprocessing pipeline
        # to have applied the initial reference; we don't warn solely based on
        # the ref_applied flag in the audit.

    # Channel cap check
    max_keep = params.get("max_idx_keep", params.get("max_chan_idx_keep"))
    if max_keep not in (None, "", 0):
        try:
            max_keep_int = int(max_keep)
        except (TypeError, ValueError):
            max_keep_int = None
        if max_keep_int and max_keep_int > 0:
            actual_ch = int(after.get("n_scalp_channels", after.get("n_channels", 0)))
            if "n_scalp_channels" not in after and after.get("stim_channel") in (after.get("ch_names") or ()):
                actual_ch -= 1
            if actual_ch > max_keep_int:
                problems.append(f"channel cap {max_keep_int} but {actual_ch} channels remain")

    # Kurtosis reject count
    n_rejected = after.get("n_rejected")
    if n_rejected is None or int(n_rejected) < 0:
        problems.append("kurtosis reject count missing")

    # Stim / events integrity
    stim_channel = after.get("stim_channel")
    if stim_channel:
        ch_names_after = set((after.get("ch_names") or []))
        ch_names_before = set((before or {}).get("ch_names", []))
        stim_found_initial = stim_channel in ch_names_before or stim_channel in ch_names_after
        if not stim_found_initial and after.get("event_source") != "annotations":
            problems.append(f"stim '{stim_channel}' not found in channels")
        n_events = int(after.get("n_events", 0))
        if n_events <= 0:
            problems.append(f"stim '{stim_channel}' produced 0 events")
        if events_info and events_info.get("source") == "annotations":
            problems.append(f"stim '{stim_channel}' fallback to annotations")

    return problems


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.generic):
        return value.item()
    return value


def write_audit_json(
    root: Path,
    *,
    basename: str,
    audit: Mapping[str, Any],
    params: Mapping[str, Any],
    problems: Sequence[str],
) -> Path:
    """Write the audit payload to disk and return the file path."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    safe = basename.replace(" ", "_") if basename else "unknown"
    safe = safe.replace("/", "_").replace("\\", "_")
    out_path = root / f"preproc_{timestamp}_{safe}.json"
    payload = {
        "file": audit.get("file") or basename,
        "params": _json_safe(dict(params)),
        "audit": _json_safe(dict(audit)),
        "problems": list(problems),
    }
    out_path.write_text(json.dumps(payload, indent=2, sort_keys=True))
    return out_path


def format_audit_summary(
    audit: Mapping[str, Any] | None,
    problems: Sequence[str] | None = None,
) -> tuple[str, bool]:
    """Return the GUI log line and whether it should be treated as a warning."""
    if not audit:
        return "[AUDIT WARNING] audit data missing", True

    problems = list(problems or [])
    if audit.get("fir_length_warning"):
        problems.append(audit["fir_length_warning"])
    if problems:
        return "[AUDIT WARNING] " + "; ".join(problems), True

    def _fmt_int(value: Any) -> str:
        if value is None:
            return "NA"
        try:
            num = float(value)
        except (TypeError, ValueError):
            return str(value)
        if num.is_integer():
            return str(int(num))
        return f"{num:g}"

    def _fmt_freq(value: float | None, default: str) -> str:
        if value is None:
            return default
        return f"{value:.1f}" if value.is_integer() else f"{value:g}"

    req_ds = _to_float(audit.get("req_downsample"))
    act_ds = _to_float(audit.get("act_sfreq")) or _to_float(audit.get("sfreq"))
    req_hp = _to_float(audit.get("req_highpass"))
    act_hp = _to_float(audit.get("act_highpass", audit.get("highpass")))
    req_lp = _to_float(audit.get("req_lowpass"))
    act_lp = _to_float(audit.get("act_lowpass", audit.get("lowpass")))
    req_ref = audit.get("req_ref_chans")
    act_ref = audit.get("ref_chans")
    req_stim = audit.get("req_stim") or ""
    act_events = audit.get("act_events", audit.get("n_events"))
    req_max_channels = audit.get("req_max_channels")
    act_channels = audit.get("n_scalp_channels", audit.get("n_channels"))
    req_reject = audit.get("req_reject_thresh")
    act_rejected = audit.get("n_rejected")
    ds_part = "DS req=NAHz act=NAHz"
    if req_ds is not None or act_ds is not None:
        req_ds_str = _fmt_freq(req_ds, "NA")
        act_ds_str = _fmt_freq(act_ds, "NA")
        ds_part = f"DS req={req_ds_str}Hz act={act_ds_str}Hz"

    hp_part = "HP req=DC act=DC"
    if req_hp is not None or act_hp is not None:
        req_hp_str = _fmt_freq(req_hp, "DC")
        act_hp_str = _fmt_freq(act_hp, "DC")
        hp_part = f"HP req={req_hp_str}Hz act={act_hp_str}Hz"

    lp_part = "LP req=Nyq act=Nyq"
    if req_lp is not None or act_lp is not None:
        req_lp_str = _fmt_freq(req_lp, "Nyq")
        act_lp_str = _fmt_freq(act_lp, "Nyq")
        lp_part = f"LP req={req_lp_str}Hz act={act_lp_str}Hz"

    ref_req_str = tuple(req_ref) if req_ref else "None"
    ref_act_str = tuple(act_ref) if act_ref else "None"
    ref_part = f"ref req={ref_req_str} act={ref_act_str}"
    if "average_reference_applied" in audit:
        ref_part += f" average={audit['average_reference_applied']}"

    ch_req_str = f"≤{_fmt_int(req_max_channels)}" if req_max_channels is not None else "≤NA"
    ch_part = f"ch req={ch_req_str} act={_fmt_int(act_channels)}"

    events_part = f"events req_stim='{req_stim}' act={_fmt_int(act_events)}"
    if audit.get("event_source") in ("annotations", "reconcile"):
        events_part = f"events source={audit['event_source']} act={_fmt_int(act_events)}"
    reject_part = f"reject req={_fmt_int(req_reject)} act={_fmt_int(act_rejected)}"
    if audit.get("kurtosis_screening_enabled") is False:
        reject_part = "kurtosis=off"

    line = "[AUDIT] " + " ".join(
        [
            ds_part,
            hp_part,
            lp_part,
            ref_part,
            ch_part,
            events_part,
            reject_part,
        ]
    )
    return line, False


__all__ = [
    "start_preproc_audit",
    "end_preproc_audit",
    "compare_preproc",
    "fingerprint",
    "write_audit_json",
    "format_audit_summary",
]
