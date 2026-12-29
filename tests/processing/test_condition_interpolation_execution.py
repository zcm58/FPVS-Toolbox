"""Headless orchestration checks; real EEG interpolation has separate numeric tests."""

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
import json
import os
from threading import Event
from types import SimpleNamespace

import pytest

from Main_App.processing import condition_interpolation_executor as executor
from Main_App.processing import condition_interpolation_state as state_api
from Main_App.processing.condition_electrode_interpolation import CONDITION_INTERPOLATION_VERSION
from Main_App.processing.processing_ledger import load_ledger, save_ledger, raw_file_metadata


def _project(tmp_path, identity="P01", *, revision=False):
    (tmp_path / "project.json").write_text('{"tools": {"other_tool": {"keep": true}}}')
    raw = tmp_path / "recording.bdf"
    raw.write_bytes(b"original source")
    source = raw_file_metadata(raw)
    if revision:
        from Main_App.io.recording_sources import recording_revision
        source["source_revision"] = recording_revision(raw)
    save_ledger(tmp_path, {"entries": {identity: {**source, "processing_fingerprint": "processing-1"}}})
    manifest = json.loads((tmp_path / "project.json").read_text())
    decision = {"decision": state_api.REPAIR_DECISION, "recording_id": identity.upper(),
                "participant_id": "P01", "condition": "Faces", "electrode": "O2", "roi": ""}
    report = {"project_root": str(tmp_path), "analysis_fingerprint": "review-1"}
    state_api.queue_condition_interpolation_decisions(manifest, [decision], report)
    state_api.atomic_json(tmp_path / "project.json", manifest)
    return raw, source, decision, report


def test_queue_preserves_canonical_recording_identity_and_deduplicates(tmp_path):
    _raw, _source, decision, report = _project(tmp_path, "p01_visit2")
    manifest = json.loads((tmp_path / "project.json").read_text())
    state_api.queue_condition_interpolation_decisions(manifest, [decision], report)
    state = manifest["tools"][state_api.STATE_KEY]
    assert state["requests"] == {"p01_visit2": {"Faces": ["O2"]}}
    assert set(state["pending"]) == {"p01_visit2"}
    assert len(state["review_decisions"]) == 2
    assert manifest["tools"]["other_tool"] == {"keep": True}


def test_studio_repair_tracks_the_visit_and_suspends_deferred_requests(tmp_path):
    from Main_App.io.recording_sources import bdf_change_identity
    from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY, studio_source_approvals

    raw, _, decision, report = _project(tmp_path, revision=True)
    path = tmp_path / "project.json"
    manifest = json.loads(path.read_bytes())
    manifest["tools"].pop(state_api.STATE_KEY)
    visit = {
        "raw_file": raw.name, "decision": "matched", "recording_id": "P01",
        "protocol_version_id": "v1", "evidence_sha256": "a" * 64,
        "file_identity": [raw.stat().st_size, raw.stat().st_mtime_ns],
        "bdf_change_identity": bdf_change_identity(raw, raw.stat()),
    }
    manifest["tools"]["studio_cohort"] = {
        "raw_folder": str(tmp_path), "versions": ["v1"], "visits": {"one": visit},
    }
    ledger = load_ledger(tmp_path)
    entry = ledger["entries"]["P01"]
    entry["studio_visit_sha256"] = visit["evidence_sha256"]
    save_ledger(tmp_path, ledger)
    state_api.queue_condition_interpolation_decisions(manifest, [decision], report)
    source = manifest["tools"][state_api.STATE_KEY]["source_identities"]["P01"]
    snapshot = {"settings": {STUDIO_SOURCE_APPROVALS_KEY: studio_source_approvals(manifest)},
                "records": [{"info": {"path": str(raw), "studio_order": {"evidence_sha256": "a" * 64}}}]}
    assert executor._repair_source_matches(snapshot, source, entry)
    worker = {"source_revision": entry["source_revision"]}
    assert executor._repair_source_matches(snapshot, source, worker, worker=True)
    assert not executor._repair_source_matches(snapshot, source, worker)
    visit["decision"] = "awaiting_eeg"
    state_api.atomic_json(path, manifest)
    assert not state_api.active_condition_interpolation_requests(tmp_path)
    assert state_api.reconcile_condition_interpolation_sources(tmp_path) == ({}, [])
    state_api.require_no_pending_condition_interpolation(tmp_path)
    assert not executor.execute_pending_condition_interpolations(tmp_path)
    assert json.loads(path.read_bytes()) == manifest
    visit["decision"] = "matched"
    state_api.atomic_json(path, manifest)
    assert state_api.active_condition_interpolation_requests(tmp_path) == {"P01": {"Faces": ["O2"]}}
    # The original recording remains approved, but for a different visit.
    other = tmp_path / "second.bdf"
    other.write_bytes(b"second source")
    swapped = deepcopy(manifest)
    visits = swapped["tools"]["studio_cohort"]["visits"]
    visits["two"] = {**visit, "recording_id": "P02", "evidence_sha256": "c" * 64}
    visits["one"].update(raw_file=other.name, file_identity=[other.stat().st_size, other.stat().st_mtime_ns],
                         bdf_change_identity=bdf_change_identity(other, other.stat()))
    state_api.atomic_json(path, swapped)
    assert not state_api.active_condition_interpolation_requests(tmp_path)
    with pytest.raises(ValueError, match="reviewed source recording"):
        state_api.queue_condition_interpolation_decisions(swapped, [decision], report)
    visit["bdf_change_identity"]["inode"] += 1
    state_api.atomic_json(path, manifest)
    assert not state_api.active_condition_interpolation_requests(tmp_path)
    snapshot["settings"][STUDIO_SOURCE_APPROVALS_KEY] = studio_source_approvals(manifest)
    assert not executor._repair_source_matches(snapshot, source, entry)
    visit["bdf_change_identity"]["inode"] -= 1
    snapshot["settings"][STUDIO_SOURCE_APPROVALS_KEY] = studio_source_approvals(manifest)
    visit["evidence_sha256"] = "b" * 64
    snapshot["records"][0]["info"]["studio_order"]["evidence_sha256"] = "b" * 64
    assert not executor._repair_source_matches(snapshot, source, entry)
    state_api.atomic_json(path, manifest)
    assert not state_api.active_condition_interpolation_requests(tmp_path)
    with pytest.raises(ValueError, match="reviewed source recording"):
        state_api.queue_condition_interpolation_decisions(manifest, [decision], report)
    active, retired = state_api.reconcile_condition_interpolation_sources(tmp_path)
    assert not active and retired


def test_studio_repair_requires_same_approved_source_in_review_inputs_and_worker(tmp_path):
    from Main_App.io.recording_sources import recording_content_identity, source_hashes_by_file
    from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY, studio_source_approvals
    from tests.test_brain_products_reader import _write_bvcdf

    _, _, decision, report = _project(tmp_path)
    path, _ = _write_bvcdf(tmp_path)
    hashes = source_hashes_by_file(recording_content_identity(path))
    manifest = json.loads((tmp_path / "project.json").read_text())
    manifest["tools"].pop(state_api.STATE_KEY)
    manifest["tools"]["studio_cohort"] = {
        "raw_folder": str(tmp_path), "versions": {"v1": {}},
        "visits": {"one": {"raw_file": path.name, "decision": "matched", "protocol_version_id": "v1",
                           "recording_id": "P01", "evidence_sha256": "a" * 64, "source_sha256_by_file": hashes}},
    }
    ledger = {"entries": {"P01": raw_file_metadata(path)}}
    save_ledger(tmp_path, ledger)
    with pytest.raises(ValueError, match="reviewed source recording changed"):
        state_api.queue_condition_interpolation_decisions(manifest, [decision], report)
    ledger["entries"]["P01"]["source_sha256_by_file"] = hashes
    ledger["entries"]["P01"]["studio_visit_sha256"] = "a" * 64
    save_ledger(tmp_path, ledger)
    state_api.queue_condition_interpolation_decisions(manifest, [decision], report)
    source = manifest["tools"][state_api.STATE_KEY]["source_identities"]["P01"]
    snapshot = {"settings": {STUDIO_SOURCE_APPROVALS_KEY: studio_source_approvals(manifest)},
                "records": [{"info": {"path": str(path), "studio_order": {"evidence_sha256": "a" * 64}}}]}
    assert not executor._repair_source_matches({"settings": {}}, source, ledger["entries"]["P01"])
    assert not executor._repair_source_matches(snapshot, source, {})
    assert executor._repair_source_matches(snapshot, source, ledger["entries"]["P01"])
    state_api.atomic_json(tmp_path / "project.json", manifest)
    assert state_api.active_condition_interpolation_requests(tmp_path) == {"P01": {"Faces": ["O2"]}}
    reviewed_visit = manifest["tools"]["studio_cohort"]["visits"]["one"]
    reviewed_visit["source_sha256_by_file"] = {**hashes, str(path): "0" * 64}
    state_api.atomic_json(tmp_path / "project.json", manifest)
    assert state_api.active_condition_interpolation_requests(tmp_path) == {}
    active, retired = state_api.reconcile_condition_interpolation_sources(tmp_path)
    assert not active and retired


def test_queue_uses_upstream_qualified_channel_order(tmp_path, monkeypatch):
    from Main_App.io import geometry_metadata

    _raw, _source, decision, report = _project(tmp_path)
    manifest = json.loads((tmp_path / "project.json").read_text())
    manifest["tools"].pop(state_api.STATE_KEY)
    monkeypatch.setattr(geometry_metadata, "condition_repair_channel_order", lambda _: ("SensorB", "SensorA"))

    state_api.queue_condition_interpolation_decisions(
        manifest,
        [{**decision, "electrode": "sensora"}, {**decision, "electrode": "sensorb"}],
        report,
    )

    assert manifest["tools"][state_api.STATE_KEY]["requests"] == {
        "P01": {"Faces": ["SensorB", "SensorA"]}
    }


def test_nonrepair_decision_does_not_require_repair_qualification(tmp_path):
    _raw, _source, decision, report = _project(tmp_path)
    manifest = json.loads((tmp_path / "project.json").read_text())
    manifest["preprocessing"] = {"hardware_platform": "brain_products", "hardware_confirmed": True}
    before = deepcopy(manifest)

    state_api.queue_condition_interpolation_decisions(
        manifest, [{**decision, "decision": "retain"}], report,
    )

    assert manifest == before
    with pytest.raises(ValueError, match="not qualified"):
        state_api.queue_condition_interpolation_decisions(manifest, [decision], report)


def test_same_size_rewrite_with_restored_timestamp_retires_reviewed_repair(tmp_path):
    raw, _source, _decision, _report = _project(tmp_path, revision=True)
    assert state_api.active_condition_interpolation_requests(tmp_path) == {"P01": {"Faces": ["O2"]}}
    before = raw.stat()
    raw.write_bytes(b"modified source")
    assert raw.stat().st_size == before.st_size
    os.utime(raw, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert state_api.active_condition_interpolation_requests(tmp_path) == {}
    requests, warnings = state_api.reconcile_condition_interpolation_sources(tmp_path)
    assert requests == {} and warnings


def test_repair_worker_must_report_the_same_recording_revision(tmp_path):
    _raw, source, *_ = _project(tmp_path, revision=True)
    snapshot = {"settings": {}}
    assert executor._repair_source_matches(snapshot, source, source)
    assert not executor._repair_source_matches(snapshot, source, {})
    assert not executor._repair_source_matches(snapshot, source, {"source_revision": []})


def test_replaced_raw_retires_old_approval_without_losing_audit(tmp_path):
    raw, _source, _decision, _report = _project(tmp_path)
    raw.write_bytes(b"a different recording")
    assert state_api.active_condition_interpolation_requests(tmp_path) == {}
    requests, warnings = state_api.reconcile_condition_interpolation_sources(tmp_path)
    assert requests == {} and len(warnings) == 1
    state = state_api.load_condition_interpolation_state(tmp_path)
    assert state["pending"] == {} and len(state["review_decisions"]) == 1
    assert state["retired_requests"][0]["requests"] == {"Faces": ["O2"]}
    assert state_api.reconcile_condition_interpolation_sources(tmp_path) == ({}, [])
    state_api.require_no_pending_condition_interpolation(tmp_path)


def test_absent_manifest_default_path_does_not_load_processing_io(tmp_path, monkeypatch):
    monkeypatch.setattr(executor, "completion_is_current", lambda *_: pytest.fail("unexpected completion work"))
    assert executor.execute_pending_condition_interpolations(tmp_path) is False
    state_api.require_no_pending_condition_interpolation(tmp_path)


@pytest.mark.parametrize("root_exists", [False, True])
def test_absent_manifest_reconciliation_leaves_filesystem_untouched(tmp_path, root_exists):
    root = tmp_path / "unmanaged_project"
    if root_exists:
        root.mkdir()
    assert state_api.reconcile_condition_interpolation_sources(root) == ({}, [])
    assert root.exists() is root_exists
    if root_exists:
        assert list(root.iterdir()) == []


def test_reassigned_source_path_does_not_reuse_old_approval(tmp_path):
    raw, _source, _decision, _report = _project(tmp_path)
    replacement = tmp_path / "replacement.bdf"
    replacement.write_bytes(raw.read_bytes())
    assert state_api.active_condition_interpolation_requests(tmp_path, current_sources={"p01": replacement}) == {}
    requests, warnings = state_api.reconcile_condition_interpolation_sources(tmp_path, current_sources={"P01": replacement})
    assert requests == {} and warnings
    assert raw.exists()


def test_missing_snapshot_requires_normal_processing_and_keeps_request(tmp_path):
    _project(tmp_path)
    with pytest.raises(executor.ConditionInterpolationProcessingRequired, match="Run Processing"):
        executor.execute_pending_condition_interpolations(tmp_path)
    assert state_api.load_condition_interpolation_state(tmp_path)["pending"]


def test_incremental_snapshot_preserves_only_verified_original_reviews(tmp_path):
    from pathlib import Path

    from Main_App.processing.processing_controller import RawFileInfo
    from Main_App.processing.recording_settings_receipt import recording_settings_receipts

    _raw, source, _decision, _report = _project(tmp_path)
    old_path = Path(source["raw_file"])
    new_path = tmp_path / "P02.bdf"
    new_path.write_bytes(b"second recording")
    old_info = RawFileInfo(old_path, "P01")
    key = "_fpvs_preflight_event_plans_by_file"
    old_review = {"reviewed_spans": [7, 23]}
    new_review = {"reviewed_spans": [11, 27]}
    old_settings = {key: {str(old_path): old_review}}
    receipt = recording_settings_receipts({"settings": old_settings, "project_preprocessing": {}}, [old_info])["P01"]
    record = {"processing_id": "P01", "info": {"path": str(old_path), "subject_id": "P01"}}
    base = {"version": executor.SNAPSHOT_VERSION, "settings": old_settings, "event_map": {"Faces": 1},
            "save_folder": str(tmp_path / "outputs"), "processing_fingerprint": "first", "records": [record]}
    executor.persist_condition_interpolation_run_snapshot(tmp_path, base)
    next_snapshot = {**base, "settings": {key: {str(new_path): new_review}}, "processing_fingerprint": "second",
                     "records": [{**record, "retained_review": receipt["review"]},
                                 {"processing_id": "P02", "info": {"path": str(new_path), "subject_id": "P02"}}]}
    executor.persist_condition_interpolation_run_snapshot(tmp_path, next_snapshot)
    restored = executor._load_snapshot(tmp_path)
    assert restored["settings"][key] == {str(old_path): old_review, str(new_path): new_review}
    assert "missing_retained_review_inputs" not in restored["records"][0]

    base["settings"] = {key: {str(old_path): new_review}}
    executor.persist_condition_interpolation_run_snapshot(tmp_path, base)
    executor.persist_condition_interpolation_run_snapshot(tmp_path, next_snapshot)
    restored = executor._load_snapshot(tmp_path)
    assert str(old_path) not in restored["settings"][key]
    assert restored["records"][0]["missing_retained_review_inputs"] == [key]
    with pytest.raises(executor.ConditionInterpolationProcessingRequired, match="P01"):
        executor._run_recording(tmp_path, restored, restored["records"][0], {}, log_func=lambda _: None)


def test_snapshot_preserves_exact_review_inputs_and_rejects_changed_filter(tmp_path):
    _raw, source, _decision, _report = _project(tmp_path)
    settings = {"high_pass": 0.10000000000000003, "reviewed_marker_samples": [101, 1807]}
    executor.persist_condition_interpolation_run_snapshot(tmp_path, {
        "version": executor.SNAPSHOT_VERSION, "settings": settings,
        "event_map": {"Faces": 1}, "save_folder": str(tmp_path / "outputs"),
        "processing_fingerprint": "processing-1",
        "records": [{"processing_id": "P01", "info": {"path": source["raw_file"]}}],
    })
    restored = executor._load_snapshot(tmp_path)
    assert restored["settings"]["high_pass"].hex() == settings["high_pass"].hex()
    assert restored["settings"]["reviewed_marker_samples"] == [101, 1807]
    manifest = json.loads((tmp_path / "project.json").read_text())
    manifest["preprocessing"] = {"high_pass": 0.5}
    state_api.atomic_json(tmp_path / "project.json", manifest)
    with pytest.raises(executor.ConditionInterpolationProcessingRequired):
        executor._load_snapshot(tmp_path)


@pytest.mark.parametrize("code", [2, True, 1.5, None])
def test_saved_review_requires_the_same_whole_condition_codes(tmp_path, code):
    path = tmp_path / "project.json"
    state_api.atomic_json(path, {"event_map": {"Faces": "01"}})
    executor.persist_condition_interpolation_run_snapshot(tmp_path, {
        "version": executor.SNAPSHOT_VERSION, "settings": {},
        "event_map": {"Faces": 1}, "save_folder": str(tmp_path / "outputs"),
        "processing_fingerprint": "processing-1", "records": [],
    })
    assert executor._load_snapshot(tmp_path)["event_map"] == {"Faces": 1}
    state_api.atomic_json(path, {"event_map": {"Faces": code}})
    with pytest.raises(executor.ConditionInterpolationProcessingRequired):
        executor._load_snapshot(tmp_path)


@pytest.mark.parametrize("malformed", ["{", "[]", "null"])
def test_unreadable_repair_snapshot_requests_processing_and_preserves_file(tmp_path, malformed):
    from Main_App.processing.condition_interpolation_snapshot import load_condition_interpolation_run_snapshot

    path = state_api.condition_run_snapshot_path(tmp_path)
    path.parent.mkdir()
    path.write_text(malformed, encoding="utf-8")
    with pytest.raises(executor.ConditionInterpolationProcessingRequired, match="Run Processing again"):
        load_condition_interpolation_run_snapshot(tmp_path)
    assert path.read_text(encoding="utf-8") == malformed


@pytest.mark.parametrize("feature", ["raw_signal_screening_enabled", "kurtosis_screening_enabled"])
def test_snapshot_rejects_changed_processing_screen_but_preserves_accepted_repair_permissions(tmp_path, feature):
    from Main_App.projects.experimental_qc_settings import ExperimentalQcSettings

    _raw, source, _decision, _report = _project(tmp_path)
    manifest_path = tmp_path / "project.json"
    manifest = json.loads(manifest_path.read_text())
    legacy_identity = state_api.project_processing_identity(tmp_path)
    manifest["experimental_qc"] = ExperimentalQcSettings(
        condition_specific_interpolation_enabled=True,
    ).to_manifest()
    state_api.atomic_json(manifest_path, manifest)
    assert state_api.project_processing_identity(tmp_path) == legacy_identity
    executor.persist_condition_interpolation_run_snapshot(tmp_path, {
        "version": executor.SNAPSHOT_VERSION, "settings": {feature: True},
        "event_map": {"Faces": 1}, "save_folder": str(tmp_path / "outputs"),
        "processing_fingerprint": "processing-1",
        "records": [{"processing_id": "P01", "info": {"path": source["raw_file"]}}],
    })
    manifest["experimental_qc"]["condition_specific_interpolation_enabled"] = False
    manifest["experimental_qc"]["summed_bca_screening"]["enabled"] = False
    state_api.atomic_json(manifest_path, manifest)
    assert executor._load_snapshot(tmp_path)["settings"][feature] is True
    manifest["experimental_qc"][feature] = False
    state_api.atomic_json(manifest_path, manifest)
    with pytest.raises(executor.ConditionInterpolationProcessingRequired, match="Run Processing"):
        executor._load_snapshot(tmp_path)
    assert state_api.load_condition_interpolation_state(tmp_path)["requests"] == {"P01": {"Faces": ["O2"]}}


@dataclass(frozen=True)
class _Cell:
    condition_label: str
    expected_workbook: str
    planned_cell_action: str = "process_condition"


@dataclass(frozen=True)
class _Recording:
    processing_id: str
    cells: tuple


@dataclass(frozen=True)
class _Plan:
    recordings: tuple
    event_map: tuple = (("Faces", 1), ("Objects", 2))
    run_id: str = "run-1"
    processing_fingerprint: str = "processing-1"
    processing_fingerprint_version: str = "version-1"
    retained_export_fingerprints: dict = field(default_factory=dict)


@pytest.mark.parametrize("concurrent_review", [None, "new_recording", "same_recording", "changed_source"])
def test_failed_repair_retries_without_rewriting_other_condition_and_adopts_normal_receipts(
    tmp_path, monkeypatch, concurrent_review,
):
    from Main_App.processing import expected_processing_ledger as expected_api
    from Main_App.processing import recording_condition_outcomes as outcomes_api
    from Main_App.io import condition_data, spectral_data

    _raw, source, decision, report = _project(tmp_path, "p01_visit2", revision=concurrent_review == "changed_source")
    output = tmp_path / "1 - Excel Data Files"
    output.mkdir()
    faces, objects = output / "Faces.fpvs", output / "Objects.fpvs"
    faces.write_bytes(b"old Faces")
    objects.write_bytes(b"unchanged Objects exact bytes")
    untouched = (objects.read_bytes(), objects.stat().st_mtime_ns)
    plan = _Plan((_Recording("p01_visit2", (_Cell("Faces", str(faces)), _Cell("Objects", str(objects)))),))
    holder = [plan]
    monkeypatch.setattr(expected_api, "load_expected_recording_condition_plan", lambda *_: holder[0])
    monkeypatch.setattr(expected_api, "save_expected_recording_condition_plan", lambda _root, value: holder.__setitem__(0, value))
    monkeypatch.setattr(condition_data, "condition_companion_identity", lambda _path: None)
    monkeypatch.setattr(spectral_data, "spectral_companion_identity", lambda _path: None)

    def receipt(condition, path, repaired=False):
        row = {"recording_id": "P01_VISIT2", "condition_label": condition, "path": str(path),
               "status": "written", "run_id": plan.run_id, "processing_fingerprint": plan.processing_fingerprint}
        if repaired:
            row["condition_electrode_interpolation"] = {
                "version": CONDITION_INTERPOLATION_VERSION, "status": "completed",
                "requested_channels": ["O2"], "spans": [{"condition_label": condition}],
            }
        return row

    def reconcile(_plan, receipts, **_kwargs):
        assert {row["condition_label"] for row in receipts} == {"Faces", "Objects"}
        if _kwargs:
            assert _kwargs == {"validation_workers": 12}
        return SimpleNamespace(to_payload=lambda: {"cells": [
            {"processing_id": "p01_visit2", "condition_label": row["condition_label"], "export_receipt": row}
            for row in receipts]})

    monkeypatch.setattr(outcomes_api, "reconcile_recording_condition_outputs", reconcile)
    monkeypatch.setattr(outcomes_api, "require_pre_review_readiness", lambda *_: None)
    ledger = load_ledger(tmp_path)
    ledger[outcomes_api.RECORDING_CONDITION_OUTCOME_LEDGER_KEY] = {
        **reconcile(plan, [receipt("Faces", faces), receipt("Objects", objects)]).to_payload(),
        "reconciliation_status": "complete",
    }
    save_ledger(tmp_path, ledger)
    executor.persist_condition_interpolation_run_snapshot(tmp_path, {
        "version": executor.SNAPSHOT_VERSION, "settings": {"reviewed_marker_samples": [101, 1807]},
        "event_map": {"Faces": 1, "Objects": 2}, "save_folder": str(output),
        "processing_fingerprint": plan.processing_fingerprint,
        "records": [{"processing_id": "p01_visit2", "info": {"path": source["raw_file"]}}],
    })
    validation_scopes = []

    def validated_workers(_root, snapshot, expected):
        assert snapshot is not None and snapshot["settings"]["reviewed_marker_samples"] == [101, 1807]
        assert expected.processing_fingerprint == "processing-1"
        validation_scopes.append("validated")
        return 12

    monkeypatch.setattr(executor, "_validation_workers", validated_workers)
    calls = []

    def accept_new_review():
        from Main_App.projects import project_manifest_transaction

        newer = dict(decision)
        if concurrent_review == "new_recording":
            ledger = load_ledger(tmp_path)
            ledger["entries"]["P02"] = {**source, "processing_fingerprint": "processing-1"}
            save_ledger(tmp_path, ledger)
            newer.update(recording_id="P02", participant_id="P02")
        else:
            newer["electrode"] = "P9"
        path = tmp_path / "project.json"
        with project_manifest_transaction(path) as transaction:
            manifest = json.loads(path.read_bytes())
            state_api.queue_condition_interpolation_decisions(manifest, [newer], report)
            transaction.write(manifest)

    def run(_root, snapshot, _record, requests, **_kwargs):
        calls.append(deepcopy(requests))
        assert snapshot["settings"]["reviewed_marker_samples"] == [101, 1807]
        assert requests == {"p01_visit2": {"Faces": ["O2"]}}
        faces.write_bytes(b"repaired Faces")
        if len(calls) == 1:
            raise RuntimeError("simulated export interruption")
        if concurrent_review == "changed_source":
            before = _raw.stat()
            _raw.write_bytes(b"modified source")
            os.utime(_raw, ns=(before.st_atime_ns, before.st_mtime_ns))
            return {"export_receipts": [receipt("Faces", faces, True)], "source_revision": source["source_revision"]}
        if concurrent_review:
            # A separate writer must be free to accept QC while EEG work runs.
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(accept_new_review).result(timeout=10)
        return {"export_receipts": [receipt("Faces", faces, True)]}

    monkeypatch.setattr(executor, "_run_recording", run)
    with pytest.raises(RuntimeError, match="interruption"):
        executor.execute_pending_condition_interpolations(tmp_path)
    assert state_api.load_condition_interpolation_state(tmp_path)["pending"]
    assert (objects.read_bytes(), objects.stat().st_mtime_ns) == untouched
    if concurrent_review == "changed_source":
        before = load_ledger(tmp_path)
        with pytest.raises(ValueError, match="Raw recording no longer matches"):
            executor.execute_pending_condition_interpolations(tmp_path)
        assert load_ledger(tmp_path) == before
        assert state_api.load_condition_interpolation_state(tmp_path)["pending"]
        assert (objects.read_bytes(), objects.stat().st_mtime_ns) == untouched
        return
    if concurrent_review:
        with pytest.raises(state_api.ConditionInterpolationStateConflictError, match="preserved"):
            executor.execute_pending_condition_interpolations(tmp_path)
        latest = state_api.load_condition_interpolation_state(tmp_path)
        assert "p01_visit2" in latest["pending"]
        assert "p01_visit2" not in latest["completed"]
        assert len(latest["review_decisions"]) == 2
        if concurrent_review == "new_recording":
            assert latest["requests"]["P02"] == {"Faces": ["O2"]}
            assert "P02" in latest["pending"]
        else:
            assert set(latest["requests"]["p01_visit2"]["Faces"]) == {"O2", "P9"}
        assert (objects.read_bytes(), objects.stat().st_mtime_ns) == untouched
        return
    assert executor.execute_pending_condition_interpolations(tmp_path)
    state_api.require_no_pending_condition_interpolation(tmp_path)
    assert (objects.read_bytes(), objects.stat().st_mtime_ns) == untouched
    assert len(load_ledger(tmp_path)["entries"]["p01_visit2"]["export_receipts"]) == 2
    # Emulate a completed full normal run with no feature completion receipt yet.
    state = state_api.load_condition_interpolation_state(tmp_path)
    baseline = deepcopy(state)
    state["completed"] = {}
    state["pending"]["p01_visit2"] = {}
    state_api.save_condition_interpolation_state(tmp_path, state, expected_state=baseline)
    assert executor.execute_pending_condition_interpolations(tmp_path) is True
    assert executor.execute_pending_condition_interpolations(tmp_path) is False
    assert len(calls) == 2
    assert len(validation_scopes) >= 4  # Adoption and per-record/retry validation.
    state_api.require_no_pending_condition_interpolation(tmp_path)
    manifest = json.loads((tmp_path / "project.json").read_text())
    state_api.atomic_json(tmp_path / "project.json", {**manifest, "event_map": {"Faces": 2, "Objects": 1}})
    with pytest.raises(state_api.ConditionInterpolationPendingError):
        state_api.require_no_pending_condition_interpolation(tmp_path)
    state_api.atomic_json(tmp_path / "project.json", manifest)
    faces.write_bytes(b"tampered derivative")
    with pytest.raises(state_api.ConditionInterpolationPendingError):
        state_api.require_no_pending_condition_interpolation(tmp_path)


def test_retained_repair_needs_the_exact_original_export_and_current_electrodes():
    plan = _Plan((), retained_export_fingerprints={"P01": {"Faces": "a" * 64}})
    receipt = {
        "recording_id": "P01", "condition_label": "Faces", "status": "written",
        "run_id": "older-run", "processing_fingerprint": "older-cohort", "fingerprint": "a" * 64,
        "condition_electrode_interpolation": {
            "version": CONDITION_INTERPOLATION_VERSION, "status": "completed",
            "requested_channels": ["O2"], "spans": [{"condition_label": "Faces"}],
        },
    }
    requests = {"Faces": ["O2"]}
    assert executor._receipts_match_requests([receipt], requests, plan)
    assert not executor._receipts_match_requests([receipt], {"Faces": ["O1"]}, plan)
    for key, value in (("recording_id", "P02"), ("fingerprint", "b" * 64), ("run_id", "")):
        assert not executor._receipts_match_requests([{**receipt, key: value}], requests, plan)


def test_explicit_exclusions_suspend_repairs_but_missing_inputs_do_not():
    plan = _Plan((_Recording("P01", (_Cell("Faces", "", "exclude_condition"), _Cell("Objects", ""))),))
    requests = {"Faces": ["O2"], "Objects": ["P9"], "Absent": ["P10"]}
    assert state_api.active_condition_requests(plan, "p01", requests) == {"Objects": ["P9"], "Absent": ["P10"]}
    reinstated = replace(plan, recordings=(_Recording("P01", (_Cell("Faces", "path"),)),))
    assert state_api.active_condition_requests(reinstated, "P01", requests) == requests


def test_stale_retirement_cannot_remove_a_newly_accepted_request(tmp_path):
    from Main_App.projects import project_manifest_transaction

    _raw, source, decision, report = _project(tmp_path)
    baseline = state_api.load_condition_interpolation_state(tmp_path)
    retired = deepcopy(baseline)
    retired["requests"].pop("P01")
    retired["pending"].pop("P01")
    ledger = load_ledger(tmp_path)
    ledger["entries"]["P02"] = source
    save_ledger(tmp_path, ledger)
    path = tmp_path / "project.json"
    with project_manifest_transaction(path) as transaction:
        manifest = json.loads(path.read_bytes())
        newer = {**decision, "recording_id": "P02", "participant_id": "P02"}
        state_api.queue_condition_interpolation_decisions(manifest, [newer], report)
        transaction.write(manifest)
    before = path.read_bytes()
    with pytest.raises(state_api.ConditionInterpolationStateConflictError):
        state_api.save_condition_interpolation_state(tmp_path, retired, expected_state=baseline)
    assert path.read_bytes() == before
    assert set(state_api.load_condition_interpolation_state(tmp_path)["requests"]) == {"P01", "P02"}


def test_source_retirement_serializes_with_a_concurrent_qc_acceptance(tmp_path, monkeypatch):
    from Main_App.projects import project_manifest_transaction

    raw, _source, decision, report = _project(tmp_path)
    raw.write_bytes(b"replaced original source")
    other_raw = tmp_path / "P02.bdf"
    other_raw.write_bytes(b"new source")
    ledger = load_ledger(tmp_path)
    ledger["entries"]["P02"] = raw_file_metadata(other_raw)
    save_ledger(tmp_path, ledger)
    checking, release, attempted, published = (Event() for _ in range(4))
    original_source_check = state_api._source_matches_active_path

    def hold_source_check(source, identity, current_sources, approvals):
        checking.set()
        assert release.wait(10)
        return original_source_check(source, identity, current_sources, approvals)

    def accept_review():
        path = tmp_path / "project.json"
        attempted.set()
        with project_manifest_transaction(path) as transaction:
            manifest = json.loads(path.read_bytes())
            newer = {**decision, "recording_id": "P02", "participant_id": "P02"}
            state_api.queue_condition_interpolation_decisions(manifest, [newer], report)
            transaction.write(manifest)
        published.set()

    monkeypatch.setattr(state_api, "_source_matches_active_path", hold_source_check)
    with ThreadPoolExecutor(max_workers=2) as pool:
        retiring = pool.submit(state_api.reconcile_condition_interpolation_sources, tmp_path)
        try:
            assert checking.wait(10)
            accepting = pool.submit(accept_review)
            assert attempted.wait(10)
            assert not published.wait(0.1)
        finally:
            release.set()
        requests, warnings = retiring.result(timeout=10)
        accepting.result(timeout=10)
    assert requests == {} and warnings
    latest = state_api.load_condition_interpolation_state(tmp_path)
    assert latest["requests"] == {"P02": {"Faces": ["O2"]}}
    assert set(latest["pending"]) == {"P02"}
    assert latest["retired_requests"][0]["processing_id"] == "P01"


@pytest.mark.parametrize("cleanup_failed", [False, True])
def test_recording_repair_respects_terminal_cleanup_after_successful_file(
    tmp_path, monkeypatch, cleanup_failed,
):
    from Main_App.workers import process_runner

    result = {"status": "ok", "file": str(tmp_path / "P01.bdf"), "export_receipts": []}

    def run(_params, *, progress_queue):
        assert _params.max_workers == 1
        assert _params.settings["_fpvs_export_only_conditions"] == ["Faces"]
        progress_queue.put({"type": "progress", "result": result})
        return {
            "status": "error" if cleanup_failed else "success",
            "controller_error": "RuntimeError: pool cleanup failed" if cleanup_failed else "",
            "results": [result], "errors": [],
        }

    monkeypatch.setattr(process_runner, "run_project_parallel", run)
    snapshot = {"settings": {}, "event_map": {"Faces": 1}, "save_folder": str(tmp_path / "outputs")}
    record = {"processing_id": "P01", "info": {"path": result["file"], "subject_id": "P01"}}
    logs = []
    if cleanup_failed:
        with pytest.raises(state_api.ConditionInterpolationPendingError, match="P01:.*pool cleanup failed"):
            executor._run_recording(tmp_path, snapshot, record, {"P01": {"Faces": ["O2"]}}, log_func=logs.append)
        assert logs == []
    else:
        assert executor._run_recording(
            tmp_path, snapshot, record, {"P01": {"Faces": ["O2"]}}, log_func=logs.append,
        ) is result
        assert logs == ["Condition-electrode repair processed P01."]


@pytest.mark.parametrize("override,option,expected", [
    (12, 2, 12), (0, 2, 2), (1, 12, 1), (0, 20, 20), (0, None, 16),
])
def test_validation_ceiling_comes_only_from_still_bound_native_snapshot(
    tmp_path, monkeypatch, override, option, expected,
):
    from Main_App.workers import cell_validation_pool, mp_env, review_resource_budget
    from Main_App.workers.review_resource_budget import ReviewMemorySnapshot

    _raw, source, _decision, _report = _project(tmp_path)
    manifest_path = tmp_path / "project.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["preprocessing"] = {"max_parallel_workers_override": override}
    manifest["options"] = {"max_workers": option}
    manifest_path.write_text(json.dumps(manifest))
    executor.persist_condition_interpolation_run_snapshot(tmp_path, {
        "version": executor.SNAPSHOT_VERSION, "settings": {}, "event_map": {"Faces": 1},
        "save_folder": str(tmp_path / "outputs"), "processing_fingerprint": "processing-1",
        "records": [{"processing_id": "P01", "info": {"path": source["raw_file"]}}],
    })
    monkeypatch.setattr(cell_validation_pool, "_usable_cpus", lambda: 24)
    monkeypatch.setattr(mp_env, "cgroup_limits", lambda: (None, None, None))
    monkeypatch.setattr(mp_env.psutil, "virtual_memory", lambda: SimpleNamespace(total=128 * 1024**3))
    monkeypatch.setattr(review_resource_budget, "probe_memory_snapshot", lambda: ReviewMemorySnapshot(
        128 * 1024**3, 112 * 1024**3, 112 * 1024**3, True,
    ))
    plan = SimpleNamespace(processing_fingerprint="processing-1")
    snapshot = executor._load_snapshot(tmp_path)
    assert executor._validation_workers(tmp_path, snapshot, plan) == expected
    assert executor._validation_workers(tmp_path, None, plan) == 1
    assert executor._validation_workers(tmp_path, snapshot, SimpleNamespace(processing_fingerprint="different")) == 1
    manifest["preprocessing"]["high_pass"] = 0.2
    manifest_path.write_text(json.dumps(manifest))
    assert executor._validation_workers(tmp_path, snapshot, plan) == 1
    with pytest.raises(executor.ConditionInterpolationProcessingRequired, match="Run Processing"):
        executor._load_snapshot(tmp_path)


def test_cpu_probe_failure_keeps_validated_repair_validation_serial(tmp_path, monkeypatch):
    from Main_App.workers import cell_validation_pool

    _raw, source, _decision, _report = _project(tmp_path)
    executor.persist_condition_interpolation_run_snapshot(tmp_path, {
        "version": executor.SNAPSHOT_VERSION, "settings": {}, "event_map": {"Faces": 1},
        "save_folder": str(tmp_path / "outputs"), "processing_fingerprint": "processing-1",
        "records": [{"processing_id": "P01", "info": {"path": source["raw_file"]}}],
    })
    snapshot = executor._load_snapshot(tmp_path)
    monkeypatch.setattr(cell_validation_pool, "_usable_cpus", lambda: (_ for _ in ()).throw(OSError("Unavailable")))
    assert executor._validation_workers(tmp_path, snapshot, SimpleNamespace(processing_fingerprint="processing-1")) == 1
