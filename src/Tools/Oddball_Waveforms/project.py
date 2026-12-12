"""Project selection and reviewed run preparation for the waveform page."""

from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path

from Main_App.io.recording_sources import recording_revision
from Main_App.processing.condition_interpolation_executor import (
    ConditionInterpolationProcessingRequired,
    _load_snapshot as load_condition_interpolation_run_snapshot,
)
from Main_App.processing.condition_interpolation_state import require_no_pending_condition_interpolation
from Main_App.processing.oddball_recording import RecordingSelection
from Main_App.processing.processing_ledger import load_ledger, raw_file_metadata
from Main_App.processing.recording_condition_outcomes import require_indexed_condition_outputs
from Main_App.processing.roi_coverage import (
    ROI_COVERAGE_LEDGER_KEY, ROI_COVERAGE_STAGE_FINAL, ROI_COVERAGE_STAGE_PRE_REVIEW, RoiCoverageLedger,
)
from Main_App.projects import load_project_dataset_index, load_project_manifest_for_dataset_path


@dataclass
class Inventory:
    cells: dict
    snapshot: dict
    channels: tuple
    saved_regions: dict | None = None


def inventory(root, *, load_regions=True):
    manifest = load_project_manifest_for_dataset_path(root) or {}
    if (manifest.get("tools") or {}).get("trial_recordings"):
        raise ValueError("Individual oddball markers unavailable for the sequence-onset trial recording route.")
    require_no_pending_condition_interpolation(root)
    try:
        snapshot = load_condition_interpolation_run_snapshot(root)
    except ConditionInterpolationProcessingRequired as exc:
        raise ValueError(
            "Current reviewed waveform inputs are unavailable. Open Processing, reprocess the affected recordings, then reload."
        ) from exc
    index = load_project_dataset_index(root)
    processing_ledger = load_ledger(root)
    require_indexed_condition_outputs(index, processing_ledger)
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
        cells[key] = {
            **record, "companions": entry.get("recording_sources"),
            "processed_revision": entry.get("source_revision"),
        }
        channels.update(entry.get("geometry", {}).get("retained_scalp_channels", ()))
    if not cells:
        raise ValueError("Run Processing to prepare reviewed waveform inputs for this project.")
    saved_regions = None
    if load_regions:
        stages = processing_ledger.get(ROI_COVERAGE_LEDGER_KEY, {})
        for stage in (ROI_COVERAGE_STAGE_FINAL, ROI_COVERAGE_STAGE_PRE_REVIEW):
            if stage in stages:
                coverage = RoiCoverageLedger.from_payload(stages[stage])
                saved_regions = {roi.name: roi.electrodes for roi in coverage.roi_snapshot.rois}
                break
    return Inventory(cells, snapshot, tuple(sorted(channels)), saved_regions)


def source_matches(record):
    source = Path(record["info"]["path"])
    identity = raw_file_metadata(source)
    revision = recording_revision(source)
    if (any(identity.get(k) != v for k, v in record["raw_file_identity"].items())
            or record.get("companions") != identity.get("recording_sources")
            or any(record.get(key) is not None and record[key] != revision
                   for key in ("source_revision", "processed_revision"))):
        raise ValueError(f"{source.name} has changed since marker review. Refresh Processing.")
    return source


def prepare(root, selected, regions, options, cancelled, progress):
    from Main_App.workers.process_runner import _recording_job_settings, _worker_init, prepare_waveform_recording

    state = inventory(root, load_regions=False)
    snapshot = state.snapshot
    batches = defaultdict(list)
    for cell in sorted(selected):
        if cell not in state.cells:
            raise ValueError("Cohort selection changed. Reload the project selection.")
        batches[cell[:4]].append(cell[4])
    runs, omitted = [], []
    with ProcessPoolExecutor(1, mp_context=get_context("spawn"), initializer=_worker_init) as pool:
        for index, (key, conditions) in enumerate(batches.items()):
            if cancelled.is_set():
                raise InterruptedError("Waveform preparation cancelled.")
            group, participant, session, owner = key
            record = state.cells[(*key, conditions[0])]
            path = source_matches(record)
            progress(f"Preparing recording {index + 1} of {len(batches)}")
            request = RecordingSelection(participant, owner, group, session, tuple(conditions), regions, options)
            settings = _recording_job_settings(path, snapshot["settings"])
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
