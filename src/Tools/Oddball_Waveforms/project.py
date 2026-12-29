"""Project selection and reviewed run preparation for the waveform page."""

from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path

from Main_App.io import BIOSEMI64_CHANNELS
from Main_App.io.recording_sources import recording_revision
from Main_App.processing.condition_interpolation_snapshot import (
    ConditionInterpolationProcessingRequired,
    load_condition_interpolation_run_snapshot,
)
from Main_App.processing.condition_interpolation_state import require_no_pending_condition_interpolation
from Main_App.processing.ledger_store import load_ledger
from Main_App.processing.oddball_recording import RecordingSelection
from Main_App.processing.processing_ledger import raw_file_metadata
from Main_App.processing.recording_condition_outcomes import require_indexed_condition_outputs
from Main_App.processing.recording_job_settings import recording_job_settings
from Main_App.projects import load_project_dataset_index, load_project_manifest_for_dataset_path


@dataclass
class Inventory:
    cells: dict
    snapshot: dict
    channels: tuple


def waveform_regions(rois, channels):
    """Keep electrode labels unambiguous in the selector, plots and tables."""
    electrodes = {ch.casefold() for ch in (*BIOSEMI64_CHANNELS, *channels)}
    reserved = electrodes | {roi.name.casefold() for roi in rois}
    regions = {}
    for roi in rois:
        name = roi.name
        if name.casefold() in electrodes and roi.electrodes != (name,):
            name += " (ROI)"
            if name.casefold() in reserved:
                raise ValueError(f"Rename ROI {roi.name!r}. The label {name!r} is already in use.")
        regions[name] = roi.electrodes
    regions.update((ch, (ch,)) for ch in channels)
    return regions


def inventory(root):
    manifest = load_project_manifest_for_dataset_path(root) or {}
    if (manifest.get("tools") or {}).get("trial_recordings"):
        raise ValueError("Individual oddball markers unavailable for the sequence-onset trial recording route.")
    require_no_pending_condition_interpolation(root)
    index = load_project_dataset_index(root)
    processing_ledger = load_ledger(root)
    require_indexed_condition_outputs(index, processing_ledger)
    try:
        snapshot = load_condition_interpolation_run_snapshot(root)
    except ConditionInterpolationProcessingRequired as exc:
        raise ValueError(
            "Current reviewed waveform inputs are unavailable. Open Processing, reprocess the affected recordings, then reload."
        ) from exc
    ledger = processing_ledger["entries"]
    if len({r["processing_id"] for r in snapshot["records"]}) != len(snapshot["records"]):
        raise ValueError("Duplicate recording identity in reviewed processing inputs.")
    records = {r["processing_id"]: r for r in snapshot["records"]}
    cells = {}
    channels = set()
    for w in index.workbooks:
        owner = w.recording_id or w.participant_id
        record = records.get(owner)
        entry = ledger.get(owner, {})
        if not record or entry.get("status") != "completed" or record.get("missing_retained_review_inputs"):
            raise ValueError(f"{owner}: run Processing to refresh the recording review.")
        if entry.get("processing_fingerprint") != snapshot["processing_fingerprint"]:
            raise ValueError(f"{owner}: processing fingerprint has changed. Refresh Processing.")
        info = record["info"]
        if (info["subject_id"], info.get("session_id"), info.get("group")) != (
            w.participant_id,
            w.session_id,
            w.group_id,
        ):
            raise ValueError(f"{owner}: project and review identities disagree.")
        if w.condition in entry.get("missing_condition_labels", ()):
            continue
        key = (w.group_id or "", w.participant_id, w.session_id or "", owner, w.condition)
        if key in cells:
            raise ValueError(f"Ambiguous processed condition for {owner}: {w.condition}")
        if any(entry.get(k) != v for k, v in record["raw_file_identity"].items()):
            raise ValueError(f"{owner}: raw recording identity differs from the completed processing ledger.")
        if ("source_revision" in entry and "source_revision" in record
                and entry["source_revision"] != record["source_revision"]):
            raise ValueError(f"{owner}: the review and processed recording differ. Refresh Processing.")
        cells[key] = {**record, "companions": entry.get("recording_sources")}
        if "source_revision" in entry:
            cells[key]["source_revision"] = entry["source_revision"]
        channels.update(entry.get("geometry", {}).get("retained_scalp_channels", ()))
    if not cells:
        raise ValueError("Run Processing to prepare reviewed waveform inputs for this project.")
    return Inventory(cells, snapshot, tuple(sorted(channels)))


def source_matches(record):
    source = Path(record["info"]["path"])
    identity = raw_file_metadata(source)
    if (any(identity.get(k) != v for k, v in record["raw_file_identity"].items())
            or record.get("companions") != identity.get("recording_sources")
            or ("source_revision" in record and record["source_revision"] != recording_revision(source))):
        raise ValueError(f"{source.name} has changed since marker review. Refresh Processing.")
    return source


def prepare(root, selected, regions, options, cancelled, progress):
    from Main_App.workers.eeg_worker_runtime import initialize_eeg_worker
    from Main_App.workers.process_runner import prepare_waveform_recording

    state = inventory(root)
    snapshot = state.snapshot
    batches = defaultdict(list)
    for cell in sorted(selected):
        if cell not in state.cells:
            raise ValueError("Cohort selection changed. Reload the project selection.")
        batches[cell[:4]].append(cell[4])
    runs, omitted = [], []
    with ProcessPoolExecutor(1, mp_context=get_context("spawn"), initializer=initialize_eeg_worker) as pool:
        for index, (key, conditions) in enumerate(batches.items()):
            if cancelled.is_set():
                raise InterruptedError("Waveform preparation cancelled.")
            group, participant, session, owner = key
            record = state.cells[(*key, conditions[0])]
            path = source_matches(record)
            progress(f"Preparing recording {index + 1} of {len(batches)}")
            request = RecordingSelection(participant, owner, group, session, tuple(conditions), regions, options)
            settings = recording_job_settings(path, snapshot["settings"])
            result = pool.submit(
                prepare_waveform_recording, root, path, settings, snapshot["event_map"], request
            ).result()
            source_matches(record)
            # Missing sensors and rejected occurrences are explicit outcomes.
            # A mislabeled or absent condition must never silently shrink a plot.
            expected = {(label, roi) for label in conditions for roi in regions}
            accounted = {(run.condition, run.roi) for run in result["traces"]}
            for omission in result["omitted"]:
                if omission.get("reason") == "excluded occurrence":
                    accounted.update((omission["condition"], roi) for roi in regions)
                else:
                    accounted.add((omission["condition"], omission["region"]))
            if expected != accounted:
                raise ValueError(
                    f"{owner}: waveform results disagree with the selected conditions "
                    f"and regions {sorted(expected ^ accounted)}. Refresh Processing."
                )
            runs.extend(result["traces"])
            omitted.extend(result["omitted"])
    if cancelled.is_set():
        raise InterruptedError("Waveform preparation cancelled.")
    return runs, omitted
