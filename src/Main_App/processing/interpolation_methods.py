"""Versioned EEG interpolation methods and reviewed per-recording electrode choices."""
from __future__ import annotations

from collections.abc import Mapping
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re


MANUAL_INTERPOLATION_KEY = "manual_interpolation_by_recording"
STALE_REPAIR_SOURCE = "The recording changed after electrode selection. Review manual interpolation in Guided setup."
MINIMUM_NORM_METHOD = "mne_minimum_norm_eeg_v1"
NEIGHBOR_METHOD = "three_neighbor_mean_eeg_v1"


def interpolation_methods():
    from Main_App.processing.pipeline_plan import PipelineMethod

    return tuple(
        PipelineMethod("interpolation", method, label, partial(_execute, method), ("interpolation_allowed",))
        for method, label in (
            (MINIMUM_NORM_METHOD, "Minimum-norm projection"),
            (NEIGHBOR_METHOD, "Mean of three nearest electrodes"),
        )
    )


def _execute(method, context):
    from Main_App.processing.preprocess import _stage_interpolation

    _stage_interpolation(context, method=method)


def require_scalp_donors(retained, targets):
    """Apply the same donor minimum to reviewed, automatic and combined repairs."""
    if not targets:
        return
    scalp = set(retained)
    if not set(targets).issubset(scalp) or len(scalp.difference(targets)) < 3:
        raise ValueError("EEG interpolation requires retained targets and at least three good scalp donors.")


def require_stored_scalp_donors(entry: Mapping) -> None:
    """Reject saved repairs that synthesized the scalp from too few usable channels."""
    geometry = entry.get("geometry")
    retained = geometry.get("retained_scalp_channels", ()) if isinstance(geometry, Mapping) else ()
    require_scalp_donors(retained, entry.get("interpolated_channels"))
    require_scalp_donors(retained, entry.get("interpolation_requested_channels"))
    proof = entry.get("condition_electrode_interpolation")
    if isinstance(proof, Mapping):
        for span in proof.get("spans", ()):
            require_scalp_donors(retained, span["interpolated_channels"])


def interpolate_eeg(raw, method=None):
    if method is None:
        eeg = [name for name, kind in zip(raw.ch_names, raw.get_channel_types(), strict=True) if kind == "eeg"]
        require_scalp_donors(eeg, raw.info["bads"])
        raw.interpolate_bads(reset_bads=True, mode="accurate", verbose=False)
    elif method == MINIMUM_NORM_METHOD:
        import numpy as np

        # MNE 1.9 builds mapping rows in recording order but writes in bad-list order.
        # Align the two even when independent reviews add electrodes in a different order.
        targets = set(raw.info["bads"])
        if not targets:
            return
        eeg = {name for name, kind in zip(raw.ch_names, raw.get_channel_types(), strict=True) if kind == "eeg"}
        if not targets.issubset(eeg) or len(eeg - targets) < 3:
            raise ValueError("Minimum-norm EEG interpolation requires three retained good scalp electrodes.")
        raw.info["bads"] = [name for name in raw.ch_names if name in targets]
        raw.interpolate_bads(reset_bads=True, mode="accurate", method={"eeg": "MNE"}, verbose=False)
        for start in range(0, raw.n_times, 65536):
            reconstructed = raw.get_data(picks=list(targets), start=start, stop=min(raw.n_times, start + 65536))
            if not np.isfinite(reconstructed).all():
                raise ValueError("Minimum-norm EEG interpolation produced nonfinite samples.")
    elif method == NEIGHBOR_METHOD:
        _interpolate_neighbors(raw)
    else:
        raise ValueError(f"Unknown EEG interpolation method {method!r}.")


def _interpolate_neighbors(raw):
    import numpy as np

    positions = {name: ch["loc"][:3] for name, kind, ch in
                 zip(raw.ch_names, raw.get_channel_types(), raw.info["chs"], strict=True) if kind == "eeg"}
    bads = set(raw.info["bads"])
    if not bads:
        return
    donors = [name for name in positions if name not in bads]
    if not bads.issubset(positions) or len(donors) < 3:
        raise ValueError("Neighbor interpolation requires three retained good scalp electrodes.")
    if any(not np.isfinite(xyz).all() or not np.any(xyz) for xyz in positions.values()):
        raise ValueError("Neighbor interpolation requires finite electrode coordinates.")
    for target in raw.info["bads"]:
        # Distances in head coordinates; use recording order to break exact ties.
        nearest = sorted(donors, key=lambda name: np.linalg.norm(positions[name] - positions[target]))[:3]
        for start in range(0, raw.n_times, 65536):
            stop = min(raw.n_times, start + 65536)
            data = raw.get_data(picks=nearest, start=start, stop=stop)
            if not np.isfinite(data).all():
                raise ValueError(f"Nonfinite donor samples while interpolating {target}.")
            raw[target, start:stop] = data.mean(axis=0)
    raw.info["bads"] = []


def normalize_manual_interpolation(value):
    """Validate the entire persisted review without silently losing invalid decisions."""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("Manual interpolation requires a recording-to-selection mapping.")
    normalized = {}
    seen = set()
    for identity, entry in value.items():
        if not isinstance(identity, str) or not identity.strip() or identity != identity.strip() or identity.casefold() in seen:
            raise ValueError("Manual interpolation requires unique recording identities.")
        seen.add(identity.casefold())
        if not isinstance(entry, Mapping) or set(entry) != {"channels", "source_fingerprint", "coordinates_fingerprint"}:
            raise ValueError("Manual interpolation requires a source- and geometry-bound channel selection.")
        channels = entry["channels"]
        if not isinstance(channels, (list, tuple)) or not channels or any(
            not isinstance(name, str) or not name.strip() or name != name.strip() for name in channels
        ) or len({name.casefold() for name in channels}) != len(channels):
            raise ValueError("Select distinct, named EEG electrodes for manual interpolation.")
        for field in ("source_fingerprint", "coordinates_fingerprint"):
            if not isinstance(entry[field], str) or re.fullmatch("[0-9a-f]{64}", entry[field]) is None:
                raise ValueError(f"Invalid manual interpolation {field}.")
        normalized[identity] = {**entry, "channels": sorted(channels)}
    return normalized


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def source_revision(path):
    """Bind a decision to the header and signal/marker companion revisions."""
    from Main_App.io.recording_sources import recording_file_change_identity, recording_source_files

    rows = []
    for source in recording_source_files(Path(path)):
        stat = source.stat()
        row = [source.name, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
        if os.name == "nt":
            row.append(recording_file_change_identity(source, stat))
        rows.append(row)
    return _fingerprint(rows)


def manual_review_matches_source(path, decision):
    return not decision or decision["source_fingerprint"] == source_revision(path)


def electrode_positions(raw, policy):
    """Expose precisely the positioned scalp electrodes eligible for interpolation."""
    from Main_App.io.recorded_eeg_geometry import validate_raw_eeg_geometry

    if not policy.interpolation_allowed:
        raise ValueError("This recording configuration does not support EEG interpolation.")
    present_refs = tuple(name for name in policy.initial_reference_channels if name in raw.ch_names)
    geometry = validate_raw_eeg_geometry(raw, require_runtime_identity=True, require_coordinates=True,
                                         reference_channels=present_refs)
    retained = set(geometry["retained_scalp_channels"])
    ordered = [name for name in policy.ordered_scalp_channels(raw) if name in retained]
    if policy.drop_reference_channels:
        ordered = [name for name in ordered if name not in policy.initial_reference_channels]
    if policy.max_idx_keep:
        ordered = ordered[:policy.max_idx_keep]
    return {name: tuple(map(float, raw.info["chs"][raw.ch_names.index(name)]["loc"][:3])) for name in ordered}


def selection_receipt(channels, positions, revision):
    channels = sorted(channels)
    if not set(channels).issubset(positions) or len(positions) - len(channels) < 3:
        raise ValueError("Manual interpolation needs at least three other retained scalp electrodes.")
    # FIF geometry is stored as floats; stabilize its sub-micrometre rounding on checkpoint reload.
    coordinates = {name: [round(float(value), 6) for value in point] for name, point in positions.items()}
    return {"channels": channels, "source_fingerprint": revision, "coordinates_fingerprint": _fingerprint(coordinates)}


def reviewed_manual_targets(raw, settings, policy):
    entries = normalize_manual_interpolation(settings.get(MANUAL_INTERPOLATION_KEY))
    if not entries:
        return ()
    identity = settings.get("_fpvs_recording_id") or settings.get("_fpvs_participant_id")
    if not identity:
        raise ValueError("Manual interpolation requires the current recording identity.")
    decision = next((entry for key, entry in entries.items() if key.casefold() == str(identity).casefold()), None)
    if decision is None:
        return ()
    path = settings.get("_fpvs_source_file_path")
    if not path:
        raise ValueError("Manual interpolation requires the registered recording source.")
    positions = electrode_positions(raw, policy)
    channels = decision["channels"]
    if selection_receipt(channels, positions, source_revision(path)) != decision:
        raise ValueError("The source or electrode layout changed. Review manual interpolation in Guided setup.")
    targets = set(raw.info["bads"]).union(channels)
    if len(set(positions).difference(targets)) < 3:
        raise ValueError("Manual interpolation and existing bad channels leave fewer than three scalp donors.")
    return tuple(channels)


def apply_manual_interpolation(context):
    channels = reviewed_manual_targets(context.raw, context.params, context.policy)
    if not channels:
        return
    identity = context.params.get("_fpvs_recording_id") or context.params["_fpvs_participant_id"]
    context.raw.info["bads"] = list(dict.fromkeys([*context.raw.info["bads"], *channels]))
    context.log_func(f"Manually selected for interpolation in {identity}: {', '.join(channels)}")
