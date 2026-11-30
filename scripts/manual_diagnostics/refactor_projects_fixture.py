"""Compare saved project manifests and legacy QC policy decisions across checkouts."""

import hashlib
from itertools import product
import json
from pathlib import Path


def project_parity_outputs(work: Path) -> dict[str, str]:
    from Main_App.projects import (
        DatasetIndexError, ExperimentalQcSettings, Project, RawSpectralScreeningSettings,
        SummedBcaScreeningSettings, load_project_dataset_index, normalize_preprocessing_settings,
        removed_electrode_detection_choice_was_saved,
    )
    from tests.project_io.test_project_recording_dataset_index import _workbook, _write_repeated_project

    outputs = {}
    mode_key = "removed_electrode_detection_mode"
    prefix = "removed_electrode_detection_choice_"
    for status in (None, "ready", "confirmation_required", "malformed"):
        digest = hashlib.sha256()
        for mode, legacy, version, source in product(
            (None, "off", "manual", "auto", "invalid"), (None, True, False, "invalid"),
            (None, "1.0.0", "unknown"), (None, "legacy_missing", "user_confirmed", "invalid_saved_value", "unknown"),
        ):
            raw = {key: value for key, value in (
                (mode_key, mode), ("detect_removed_electrodes", legacy), (prefix + "schema_version", version),
                (prefix + "status", status), (prefix + "source", source),
            ) if value is not None}
            result = normalize_preprocessing_settings(raw), removed_electrode_detection_choice_was_saved(raw)
            digest.update(json.dumps(result, ensure_ascii=False).encode())
        outputs[f"detector-choice/{status}"] = digest.hexdigest()

    for screen in (RawSpectralScreeningSettings, SummedBcaScreeningSettings):
        digest = hashlib.sha256()
        for key, default in screen().to_manifest().items():
            for value in (default, str(default), None, False, 0, -1, "invalid", float("nan")):
                try:
                    result = screen.from_manifest({key: value}).to_manifest()
                except ValueError as exc:
                    result = (type(exc).__name__, str(exc))
                digest.update(json.dumps(result).encode())
        outputs[screen.__name__] = digest.hexdigest()

    for label, preprocessing in (("missing", {}), ("manual", {mode_key: "manual"}),
                                 ("legacy", {"detect_removed_electrodes": True})):
        project_root = work / label
        project_root.mkdir(parents=True)
        manifest = project_root / "project.json"
        manifest.write_text(json.dumps({
            "name": label, "preprocessing": preprocessing,
            "experimental_qc": {"schema_version": "1.0.0"},
            "tools": {"snr_plot": {"plot_settings": {"spectral_qc_enabled": False}}},
        }), encoding="utf-8")
        project = Project.load(project_root)
        project.save()
        outputs[f"{label}/saved"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
        reopened = Project.load(project_root)
        reopened.update_experimental_qc_settings(ExperimentalQcSettings.for_new_project())
        reopened.save()
        outputs[f"{label}/updated"] = hashlib.sha256(manifest.read_bytes()).hexdigest()

    project_root = work / "index"
    excel_root = _write_repeated_project(project_root)
    _workbook(excel_root, condition="Faces", group_folder="Birth Control", recording_id="rec_p01_luteal")
    index = load_project_dataset_index(project_root)
    digest = hashlib.sha256()
    for group, recording, session, strict in product(
        (None, ["birth_CONTROL"], ["control"], ["unknown"]),
        (None, ["REC_p01_luteal"], ["rec_p02_luteal"], ["unknown"]),
        (None, ["Luteal"], ["follicular"], ["unknown"]), (False, True),
    ):
        try:
            records = index.select(group_ids=group, recording_ids=recording, session_ids=session,
                                   require_nonempty_groups=strict, require_nonempty_recordings=strict,
                                   require_nonempty_sessions=strict)
            result = [(row.recording_id, row.session_id, row.condition, row.path.name) for row in records]
        except DatasetIndexError as exc:
            result = (type(exc).__name__, str(exc))
        digest.update(json.dumps(result).encode())
    outputs["repeated-session-selection"] = digest.hexdigest()
    outputs.update(cohort_selection_outputs(project_root, excel_root))
    outputs.update(selection_resume_outputs(work / "current-exports"))
    outputs.update(recording_registration_outputs(work / "registration"))
    outputs.update(preprocessing_review_outputs(work / "review"))
    return outputs


def recording_registration_outputs(root: Path) -> dict:
    from dataclasses import asdict

    from Main_App.processing.processing_controller import (
        commit_raw_registration_review, discover_raw_files, prepare_raw_registration_review,
    )
    from Main_App.projects import Project

    root.mkdir()
    project = Project.load(root)
    project.save()
    folder = project.input_folder
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("P12.vhdr", "P12.eeg", "P12.vmrk", "P02.bdf"):
        (folder / name).touch()

    def portable(rows):
        return [{k: v.relative_to(root).as_posix() if isinstance(v, Path) else v
                 for k, v in asdict(row).items()} for row in rows]

    before = project.manifest_path.read_bytes()
    review = prepare_raw_registration_review(project)
    assert project.manifest_path.read_bytes() == before
    assert len(review.review_rows) == 2
    committed = commit_raw_registration_review(project, review)
    reopened = discover_raw_files(Project.load(root))
    assert reopened == committed
    return {
        "discovery": portable(review.files),
        "review-rows": portable(review.review_rows),
        "registered-files": portable(reopened),
        "saved-participants": json.loads(project.manifest_path.read_bytes())["participants"],
    }


def preprocessing_review_outputs(root: Path) -> dict:
    from types import SimpleNamespace
    from unittest.mock import patch
    from Main_App.gui import preprocessing_qc_workflow as workflow
    from Main_App.projects import Project
    from Main_App.projects.project_manager import _publish_new_project
    from tests.processing.test_kurtosis_qc import (
        KURTOSIS_DECISION_APPROVE, _evidence, _scope, build_kurtosis_review_decision,
    )

    root.mkdir()
    project = _publish_new_project(root, "Review fixture", {})
    results = {"new-project-manifest": hashlib.sha256(project.manifest_path.read_bytes()).hexdigest()}
    host = SimpleNamespace(currentProject=project)
    evidence = _evidence()
    channel = evidence.candidate_channels[0]
    receipt = build_kurtosis_review_decision(
        evidence.to_payload(), channel=channel, decision=KURTOSIS_DECISION_APPROVE,
        reason="Reviewed.", review_scope=_scope("P001_session-1.bdf"), reviewed_at_utc="2024-01-01T00:00:00Z",
    ).to_payload()
    key = workflow.KURTOSIS_REVIEW_DECISIONS_BY_RECORDING_KEY
    receipts = {receipt["recording_id"]: {channel: receipt}}
    for label, policy in (("changed", True), ("repeated", None)):
        params = {}
        with patch.object(workflow, "QMessageBox") as prompts:
            assert workflow._save_kurtosis_review_receipts(host, params, receipts, auto_interpolate_all=policy)
            assert not prompts.mock_calls
        saved = Project.load(root)
        assert saved.preprocessing[key] == host.validated_params[key] == receipts
        results[f"review/{label}/settings"] = params
        results[f"review/{label}/stale"] = saved.manifest["tools"]["frequency_domain_qc"]["downstream_outputs_stale"]
    return results


def cohort_selection_outputs(root: Path, excel_root: Path) -> dict:
    from Main_App.projects import load_project_dataset_index
    from tests.project_io.test_project_recording_dataset_index import _workbook

    # Include a stale flat duplicate, two overlapping QC reasons and an unmatched visit.
    rows = [("rec_p01_luteal", None), ("rec_p01_follicular", "Birth Control"), ("rec_p02_luteal", "Control")]
    for recording, group in rows:
        _workbook(excel_root, condition="Faces", group_folder=group, recording_id=recording)
    path = root / "project.json"
    manifest = json.loads(path.read_bytes())
    manifest["preprocessing"] = {
        "manual_excluded_participant_conditions": {"P01": ["Faces"]},
        "manual_excluded_recordings": ["rec_p01_luteal"],
    }
    manifest["tools"] = {"studio_cohort": {
        "versions": ["v1"],
        "visits": {recording: {"decision": "matched", "recording_id": recording,
                               "protocol_version_id": "v0" if "follicular" in recording else "v1"}
                   for recording, _ in rows},
    }}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    index = load_project_dataset_index(root)
    def portable(paths):
        return [p.relative_to(root).as_posix() for p in paths]
    assert [row.recording_id for row in index.workbooks] == ["rec_p02_luteal"]
    assert [row.recording_id for row in index.excluded_workbooks] == ["rec_p01_luteal"]
    return {
        "matched-recordings": list(index.recordings),
        "matched-sessions": list(index.sessions),
        "accepted-workbooks": portable(row.path for row in index.workbooks),
        "excluded-workbooks": portable(row.path for row in index.excluded_workbooks),
        "diagnostics": [(d.code, d.message, portable(d.paths)) for d in index.diagnostics],
    }


def selection_resume_outputs(root: Path) -> dict:
    from types import SimpleNamespace
    from Main_App.processing.artifact_freshness import (
        ANALYSIS_READY_FULL_AUDIT_ARTIFACT, STATS_READY_SUMMED_BCA_ARTIFACT,
        activate_selection_freshness, canonical_artifact_path, mark_artifact_current,
    )
    from Main_App.workers import run_postprocessing_from_selection

    root.mkdir()
    (root / "project.json").write_text('{"schema_version":"2.1.0"}', encoding="utf-8")
    metadata = {"selection_fingerprint": "current", "included_harmonics_hz": [1.2, 2.4]}
    summary = root / "Quality Check" / "Harmonic_Selection_Summary.xlsx"
    summary.parent.mkdir()
    summary.write_bytes(b"accepted selection")
    activate_selection_freshness(root, metadata, selection_summary_path=summary)
    for artifact in (STATS_READY_SUMMED_BCA_ARTIFACT, ANALYSIS_READY_FULL_AUDIT_ARTIFACT):
        target = canonical_artifact_path(root, artifact)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"current")
        mark_artifact_current(root, artifact, target, "current")
    messages, phases = [], []
    result = run_postprocessing_from_selection(
        SimpleNamespace(project_root=root), metadata,
        previous_selection_fingerprint="current", progress_callback=messages.append,
        phase_progress_callback=lambda *args: phases.append(args),
    )
    assert result["rebuild_skipped"] and phases[-1][:3] == ("post_processing_complete", 3, 3)
    return {"resume-result": result, "resume-messages": messages, "resume-phases": phases}
