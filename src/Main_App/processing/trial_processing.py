"""Run mapped trial files through ordinary preprocessing, repetition averaging and export."""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import CancelledError
from enum import IntEnum
from hashlib import file_digest
from shutil import copy2
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from Main_App.projects.trial_recordings import trial_rows_for_project


class TrialStage(IntEnum):
    CHECK = 0
    PROCESS = 1
    PUBLISH = 2


def _source_settings(settings, row):
    return {**settings, "_fpvs_source_ab_banks_only": row.scalp_banks == "A+B"}


def _stop(cancelled):
    if cancelled():
        raise CancelledError("Trial processing cancelled.")


def _publish(stage, root, paths):
    # Companions become visible before their native anchors and the completed-run receipt.
    # Preserve existing results if a later file cannot be installed (e.g. locked on Windows).
    rollback = stage / ".rollback"
    replaced = []
    try:
        for relative in paths:
            dest = root / relative
            if dest.resolve() != dest or not dest.is_relative_to(root):
                raise ValueError(f"Unsafe result destination: {relative}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            old = rollback / relative
            existed = dest.exists()
            if existed:
                old.parent.mkdir(parents=True, exist_ok=True)
                # Same-volume link preserves the preceding file while os.replace is atomic.
                try:
                    os.link(dest, old)
                except OSError:
                    copy2(dest, old)
            os.replace(stage / relative, dest)
            replaced.append((dest, old if existed else None))
    except BaseException:
        for dest, old in reversed(replaced):
            if old is None:
                dest.unlink()
            else:
                os.replace(old, dest)
        raise


def run_trial_recordings(project, settings, *, progress=lambda current, total, message: None,
                         cancelled=lambda: False, log=lambda message: None, stage_changed=lambda stage: None):
    import mne
    from Main_App.exports.post_export_adapter import LegacyCtx, run_post_export
    from Main_App.processing.onset_epochs import inspect_recording_epoch, prepare_recording_epoch
    from Main_App.processing.pipeline_settings_freshness import (
        RECEIPT_KEY, pipeline_settings_identity, saved_run_preset_manifest,
    )
    from Main_App.projects.manifest_store import project_manifest_transaction
    from Main_App.processing.processing_fingerprint import (
        PROCESSING_FINGERPRINT_VERSION, build_processing_fingerprint, fingerprint_digest,
    )
    from Main_App.projects.frequency_protocol import normalize_frequency_protocol
    from Main_App.projects.pipeline_presets import PRESET_KEY, run_preset_provenance, run_preset_provenance_by_recording

    stage_changed(TrialStage.CHECK)
    settings = {**settings, "project_root": str(project.project_root)}
    if normalize_frequency_protocol(settings.get("frequency_protocol")).status != "onset_only":
        raise ValueError("Trial-file processing requires the onset-only frequency protocol in Guided Setup.")
    if any(settings.get(key) for key in ("manual_excluded_participants", "manual_excluded_recordings",
                                          "manual_excluded_participant_conditions", "manual_excluded_recording_conditions")):
        raise ValueError("Trial-file processing requires an explicitly reviewed roster without separate manual exclusions.")
    numerical_settings = {key: value for key, value in settings.items() if key not in {"project_root", "_fpvs_project_root"}}
    processing_id = build_processing_fingerprint(project, numerical_settings, {})
    settings_identity = pipeline_settings_identity(project.manifest)
    manifest = saved_run_preset_manifest(project)
    preset = run_preset_provenance(manifest, settings)
    rows = trial_rows_for_project(project)
    owners = {row.participant: row.participant for row in rows}
    presets = run_preset_provenance_by_recording(manifest, settings, owners) if preset else {}
    source_stats = {}
    source_digests = {}
    inspected = {}
    groups = defaultdict(list)
    for row in rows:
        stat = row.path.stat()
        source_stats[row.path] = stat.st_size, stat.st_mtime_ns
        groups[row.participant, row.condition].append(row)
    total = 2 * len(rows) + len(groups)
    done = 0
    for row in rows:
        _stop(cancelled)
        progress(done, total, f"Checking {row.path.name}")
        with row.path.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        if row.expected_sha256 and digest != row.expected_sha256:
            raise ValueError(f"Recording does not match its registered checksum: {row.path.name}.")
        source_digests[row.path] = digest
        grid = inspect_recording_epoch(row.path, _source_settings(settings, row), row.onset_code)
        inspected[row.path] = {**grid, "onset_code": row.onset_code}
        done += 1

    root = Path(project.subfolders["excel"]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    outputs = []
    # Avoid making partial/stale results discoverable during compute or cancellation.
    # Keep temporary files outside the indexed results tree, on the same volume.
    with TemporaryDirectory(prefix=".trial-export-", dir=root.parent) as temp:
        stage = Path(temp)
        stage_changed(TrialStage.PROCESS)
        for (pid, condition), trials in groups.items():
            epochs, sources, reviewed = [], [], []
            for row in trials:
                _stop(cancelled)
                progress(done, total, f"Processing {pid} / {condition} / repetition {row.repetition}")
                epoch, evidence = prepare_recording_epoch(row.path, _source_settings(settings, row), row.onset_code, log=log)
                if len(epoch) != 1:
                    raise ValueError(f"Expected exactly one reviewed epoch in {row.path.name}.")
                grid = inspected[row.path]
                if any(type(evidence.get(k)) is not type(v) or evidence[k] != v for k, v in grid.items()):
                    raise ValueError(f"Onset grid changed after preflight for {row.path.name}.")
                stat = row.path.stat()
                if (stat.st_size, stat.st_mtime_ns) != source_stats[row.path]:
                    raise ValueError(f"Recording changed during processing: {row.path.name}.")
                identity = dict(trial_source=row.path.name, trial_scalp_banks=row.scalp_banks,
                                trial_sha256=source_digests[row.path], trial_repetition=row.repetition,
                                trial_onset_code=row.onset_code)
                reviewed.append({**grid, **identity})
                for key, value in identity.items():
                    epoch.metadata[key] = value
                # The analysis epoch has one category; original codes remain in metadata.
                epoch.events[:, 2] = 1
                epoch.event_id = {"onset": 1}
                if epochs and evidence.get("geometry") != sources[0]["evidence"].get("geometry"):
                    raise ValueError(f"Electrode geometry differs in {row.path.name}.")
                if epochs and epoch.ch_names != epochs[0].ch_names:
                    raise ValueError(f"Electrode identities or order differ in {row.path.name}.")
                if epochs and evidence["applied_notch_centers_hz"] != sources[0]["evidence"]["applied_notch_centers_hz"]:
                    raise ValueError(f"Applied line-noise notch centers differ in {row.path.name}.")
                epochs.append(epoch)
                sources.append(dict(source_file=row.path.name, repetition=row.repetition, scalp_banks=row.scalp_banks,
                                    expected_sha256=row.expected_sha256, sha256=source_digests[row.path], evidence=evidence))
                done += 1
            _stop(cancelled)
            progress(done, total, f"Preparing result for {pid} / {condition}")
            combined = mne.concatenate_epochs(epochs, on_mismatch="raise", verbose=False)
            # The combined array now owns the EEG used by the exporter.
            del epochs, epoch
            opts = dict(settings, output_recording_stem=pid, _fpvs_participant_id=pid,
                        _fpvs_recording_id=pid, _fpvs_trial_roster={condition: reviewed},
                        _fpvs_processing_fingerprint=processing_id,
                        _fpvs_processing_fingerprint_version=PROCESSING_FINGERPRINT_VERSION,
                        _fpvs_fft_multinotch_applied_centers_hz=sources[0]["evidence"]["applied_notch_centers_hz"],
                        _fpvs_geometry=sources[0]["evidence"].get("geometry"))
            if preset is not None:
                opts["_fpvs_run_pipeline_preset"] = presets[pid]
            if project.groups:
                group = project.groups[project.participants[pid]["group_id"]]
                opts.update(_fpvs_grouped_project=True, output_group_folder=group["folder_name"])
            receipts = []
            ctx = LegacyCtx({condition: [combined]}, stage, [str(r.path) for r in trials], opts,
                            log, export_receipts=receipts)
            run_post_export(ctx, [condition])
            del ctx, combined
            if len(receipts) != 1 or receipts[0]["status"] != "written":
                reason = receipts[0].get("reason") if receipts else "No export receipt."
                raise ValueError(f"Incomplete export for {pid}, {condition}: {reason}")
            path = Path(receipts[0]["path"]).relative_to(stage)
            with (stage / path).open("rb") as native:
                result_hash = file_digest(native, "sha256").hexdigest()
            outputs.append(dict(participant=pid, condition=condition, path=path.as_posix(),
                                processing_fingerprint=processing_id, sha256=result_hash,
                                pipeline_fingerprint=fingerprint_digest(opts["processing_pipeline"]),
                                protocol_fingerprint=receipts[0]["protocol_fingerprint"], sources=sources))
            if preset is not None:
                outputs[-1]["pipeline_preset"] = receipts[0]["pipeline_preset"]
            done += 1
        _stop(cancelled)
        stage_changed(TrialStage.PUBLISH)
        from Main_App.projects.trial_recordings import BARNES_BANK_NOTE
        notes = list(project.manifest["tools"]["trial_recordings"].get("coverage_notes", []))
        if any(r.expected_sha256 and r.scalp_banks == "A+B" for r in rows) and BARNES_BANK_NOTE not in notes:
            notes.append(BARNES_BANK_NOTE)
        receipt = {"version": 1, "status": "complete", RECEIPT_KEY: settings_identity,
                   "outputs": outputs, "coverage_notes": notes}
        if preset is not None:
            receipt["pipeline_preset"] = preset
        receipt_path = Path("trial_recording_run.json")
        (stage / receipt_path).write_text(json.dumps(receipt, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
        paths = sorted((p.relative_to(stage) for p in stage.rglob("*") if p.is_file()),
                       key=lambda p: (2 if p == receipt_path else int(p.suffix == ".fpvs"), p))
        with project_manifest_transaction(project.manifest_path):
            _stop(cancelled)
            from Main_App.projects.project import Project
            current = Project.load(project.project_root, require_existing=True)
            if (current.manifest.get("tools") or {}).get(PRESET_KEY) != (manifest.get("tools") or {}).get(PRESET_KEY):
                raise ValueError("The processing preset changed during processing. Run Processing again.")
            if trial_rows_for_project(current) != rows or current.groups != project.groups:
                raise ValueError("The trial map changed during processing.")
            if (pipeline_settings_identity(current.manifest) != settings_identity
                    or build_processing_fingerprint(current, numerical_settings, {}) != processing_id):
                raise ValueError("The project method settings changed during processing.")
            _publish(stage, root, paths)
    progress(total, total, f"Exported {len(outputs)} participant-condition results.")
    return receipt
