from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from Main_App.projects.fpvs_config_import import read_fpvs_config
from Main_App.projects.studio_cohort import (
    commit_study_review, digest, find_study_project, review_study, selected_recording_ids,
)


def make_source():
    setup = json.loads((Path(__file__).parents[1] / "fixtures/studio_handoff/v2-setup.fpvsconfig").read_text())
    version = str(uuid4())
    setup_id = digest(setup)
    visits = [{"visit_id": f"exec-{n}", "execution_id": f"exec-{n}", "state": "completed",
               "participant_number": f"{n:03}", "participant_session_number": 1,
               "protocol_version_id": version, "setup_id": setup_id, "issues": [],
               "runs": [{"run_id": f"run-{n}", "state": "completed", "condition_id": setup["conditions"][0]["condition_id"],
                         "condition_name": setup["conditions"][0]["name"]}],
               "recording": {"selected_backend": "serial"}} for n in (1, 2, 3)]
    return {"format": "fpvs-study-handoff", "format_version": 1, "study_id": str(uuid4()),
            "project_id": setup["project"]["project_id"], "project_title": "Reviewed cohort",
            "collection_complete": True, "roster_sequence": 1, "visits": visits, "setups": {setup_id: setup}}


def write_source(tmp, source):
    source["roster_revision"] = digest(source["visits"])
    dest = tmp / "cohort.fpvsconfig"
    dest.write_text(json.dumps(source), encoding="utf-8")
    return read_fpvs_config(dest)


def test_import_fingerprints_exact_source_bytes_before_decoding(tmp_path):
    source = make_source()
    source["project_title"] = "Mémoire – 视觉"
    source["roster_revision"] = digest(source["visits"])
    path = tmp_path / "cohort.fpvsconfig"
    encoded = json.dumps(source, ensure_ascii=False, indent=2).encode("utf-8-sig")
    path.write_bytes(encoded)
    imported = read_fpvs_config(path)
    assert imported.source_sha256 == hashlib.sha256(encoded).hexdigest()
    assert imported.provenance == source


@pytest.mark.parametrize("change", [
    None, "block", "short", "duplicate", "gap", "index", "seed", "boolean", "missing seeds",
    "fixation", "snapshot only", "snapshot seed", "snapshot order", "snapshot mode",
    "snapshot invalid", "mixed saved", "saved new", "aggregate", "invalid stimulus", "missing mode",
    "seed only", "seed mismatch", "seed bool", "seed negative", "electrodes", "empty electrodes",
])
def test_visit_reconciles_block_order_and_retained_presentation_numbers(tmp_path, change):
    source = make_source()
    visit = source["visits"][0]
    visit["session_id"] = "continuation-2"
    run = visit["runs"][0]
    seeds = {"condition_order_seed": 4, "stimulus_seed": 7, "fixation_seed": 10}
    meta = visit["session_randomization"] = {
        "ordering_policy": "randomized_blocks", "block_orders": [[run["condition_id"]]] * 2,
        "session_seed": 4, "randomization_mode": "new", "randomization_algorithm_version": 1,
        "randomization_seeds": seeds,
    }
    runs = visit["runs"]
    runs.append(dict(run, run_id="next"))
    # Studio algorithm 1 for the third and fourth presentations of "words".
    schedules = [(1042970159, 699366658, 1009159860), (1344709433, 1535067890, 222455025)]
    for index, (entry, (stimulus, count, onset)) in enumerate(zip(runs, schedules, strict=True), 3):
        entry.update(presentation_number=index, random_seed=stimulus, randomization={
            "condition_presentation_index": index, "stimulus_order_seed": stimulus,
            "fixation_count_seed": count, "fixation_onset_seed": onset,
            "mode": "new", "algorithm_version": 1, "seeds": dict(seeds),
        })
    if change == "block":
        meta["block_orders"][0] = ["wrong"]
    elif change == "short":
        runs.pop()
    elif change == "duplicate":
        runs[1]["presentation_number"] = runs[1]["randomization"]["condition_presentation_index"] = 3
    elif change == "gap":
        runs[1]["presentation_number"] = runs[1]["randomization"]["condition_presentation_index"] = 5
    elif change == "index":
        runs[0]["presentation_number"] = 2
    elif change == "seed":
        runs[1]["randomization"]["seeds"]["fixation_seed"] += 1
    elif change == "boolean":
        runs[1]["randomization"]["algorithm_version"] = True
    elif change == "missing seeds":
        del meta["randomization_seeds"]
    elif change == "fixation":
        runs[1]["randomization"]["fixation_count_seed"] += 1
    elif change in ("seed only", "seed mismatch", "seed bool", "seed negative"):
        visit["session_randomization"] = {
            "session_seed": {"seed only": 4, "seed mismatch": 5, "seed bool": True, "seed negative": -1}[change],
        }
    elif change in ("electrodes", "empty electrodes"):
        visit["manual_removed_electrodes"] = []
        meta["manual_removed_electrodes"] = None if change == "electrodes" else []
    elif change in ("mixed saved", "saved new", "aggregate", "invalid stimulus", "missing mode"):
        meta["ordering_policy"] = "saved_randomized_blocks"
        modes = {"condition_order": "fixed", "stimulus": "sequential", "fixation": "new"}
        if change == "saved new":
            modes["condition_order"] = "new"
        elif change == "aggregate":
            modes["fixation"] = "fixed"
        elif change == "invalid stimulus":
            modes["stimulus"] = "unknown"
        elif change == "missing mode":
            del modes["stimulus"]
        meta["randomization_modes"] = modes
        for run in runs:
            run["randomization"]["modes"] = dict(modes)
    elif change and change.startswith("snapshot"):
        del visit["session_randomization"]
        if change == "snapshot seed":
            runs[0]["randomization"]["fixation_onset_seed"] += 1
        elif change == "snapshot order":
            # Changing the order root leaves the stimulus and fixation seeds valid.
            runs[1]["randomization"]["seeds"]["condition_order_seed"] += 1
        elif change == "snapshot mode":
            runs[1]["randomization"]["mode"] = "fixed"
        elif change == "snapshot invalid":
            for run in runs:
                run["randomization"]["mode"] = "sequential"
    (tmp_path / "P001.bdf").write_bytes(b"synthetic")
    row = review_study(write_source(tmp_path, source), tmp_path).rows[0]
    valid = change in (None, "snapshot only", "mixed saved", "seed only", "empty electrodes")
    assert row.status == ("clear" if valid else "exception")
    if row.status == "exception":
        assert "Studio" in row.problem


def _set_visit_grid(source, index, hz, step):
    visit = source["visits"][index]
    visit["compiled_refresh_hz"] = hz
    condition = source["setups"][visit["setup_id"]]["conditions"][0]
    count = condition["sequence_count"] * condition["oddball_cycle_repeats_per_sequence"]
    run = visit["runs"][0]
    run["planned_markers"] = [[0, 1, "condition_start"]] + [
        [(4 + i * 5) * step, 55, "oddball_onset"] for i in range(count)
    ]
    run["display"] = {"refresh_hz": hz, "frames_per_stimulus": step, "total_frames": count * step * 5}
    return run


@pytest.mark.parametrize("fault", [
    None, "revision", "failure", "early", "projection", "collision", "boolean count", "shifted", "boolean frames",
])
def test_cohort_checks_full_fixation_log_beside_compact_markers(tmp_path, fault):
    source = make_source()
    setup = next(iter(source["setups"].values()))
    setup["toolbox"]["image_markers"] = {"schema_version": 1, "mode": "standard",
                                          "fixation_lead_in_code": 101, "base_codes": {}}
    key = digest(setup)
    source["setups"] = {key: setup}
    for visit in source["visits"]:
        visit["setup_id"] = key
    run = _set_visit_grid(source, 0, 60, 10)
    plan = run["planned_markers"]
    mapping = [{"code": 1, "label": "condition_start"}, {"code": 55, "label": "oddball_onset"}]
    attempts = [[i + 1, *m, m[0] / 60, "sent"] for i, m in enumerate(plan)]
    run.update(code_map=mapping, attempted_markers=attempts, planned_event_count=len(plan),
               sent_events=len(plan), error_events=0)
    lead = [-120, 101, "fixation_lead_in"]
    run["pre_stream_fixation_frames"] = 120
    ext = run["image_marker_evidence"] = {
        "format_version": 2, "analysis_view": "condition_starts_and_oddballs",
        "code_map": [{"label": lead[2], "code": 101}, *mapping], "planned_markers": [lead, *deepcopy(plan)],
        "attempted_markers": [[0, *lead, None, "sent"], *deepcopy(attempts)],
        "planned_event_count": len(plan) + 1, "sent_events": len(plan) + 1, "error_events": 0,
    }
    if fault == "revision":
        ext["format_version"] = 1
    elif fault == "failure":
        ext["attempted_markers"][0][-1] = "error"
    elif fault == "early":
        ext["planned_markers"][0][0] = ext["attempted_markers"][0][1] = 0
    elif fault == "projection":
        ext["planned_markers"][2][0] = ext["attempted_markers"][2][1] = 41
    elif fault == "collision":
        ext["planned_markers"][0][1] = ext["attempted_markers"][0][2] = 55
    elif fault == "boolean count":
        ext["error_events"] = False
    elif fault == "shifted":
        run["pre_stream_fixation_frames"] = 121
    elif fault == "boolean frames":
        run["pre_stream_fixation_frames"] = True
    imported = write_source(tmp_path, source)
    (tmp_path / "P001.bdf").write_bytes(b"synthetic")
    row = review_study(imported, tmp_path).rows[0]
    if fault is None:
        assert row.status == "clear"
    else:
        assert "marker" in row.problem and row.status != "clear"


def test_strict_timing_issue_requires_review_of_the_changed_visit(tmp_path):
    source = make_source()
    raw = tmp_path / "eeg"
    raw.mkdir()
    for name in ("P001.bdf", "P002.bdf"):
        (raw / name).write_bytes(b"synthetic")
    original = write_source(tmp_path, source)
    options = dict(omissions={}, versions=[source["visits"][0]["protocol_version_id"]], hardware="biosemi")
    decisions = {"exec-1": ("matched", "P001.bdf"), "exec-2": ("matched", "P002.bdf"),
                 "exec-3": ("awaiting_eeg", None)}
    project = commit_study_review(
        tmp_path, original, review_study(original, raw), decisions=decisions, **options,
    )
    source["roster_sequence"] += 1
    source["visits"][1]["issues"] = ["timing_qc_strict_violation"]
    revised = write_source(tmp_path, source)
    review = review_study(revised, raw, project)
    first, second, _ = review.rows
    assert first.status == "matched" and second.status == "exception"
    assert "strict timing" in second.problem and "session_condition_history.csv" in second.problem
    with pytest.raises(ValueError, match="compatible evidence"):
        commit_study_review(tmp_path, revised, review, decisions=decisions, existing=project, **options)
    decisions["exec-2"] = ("awaiting_eeg", None)
    updated = commit_study_review(tmp_path, revised, review, decisions=decisions, existing=project, **options)
    assert selected_recording_ids(updated.manifest) == {first.previous["recording_id"]}


def test_manually_assigned_visit_stays_an_exception_and_retains_its_reason(tmp_path):
    from Main_App.projects.project import Project

    source = make_source()
    first, _, unrecorded = source["visits"]
    version = first["protocol_version_id"]
    assignment = {
        "version_id": version, "version_label": "Version 1 — Recognition pilot",
        "reason": "Confirmed against the session log.", "assigned_at": "2026-12-21T15:30:00+00:00",
    }
    unrecorded.update(protocol_version_id=None, issues=["missing_as_run_protocol"],
                      manual_version_assignment=assignment)
    raw = tmp_path / "eeg"
    raw.mkdir()
    for name in ("P001.bdf", "P003.bdf"):
        (raw / name).write_bytes(b"synthetic")
    imported = write_source(tmp_path, source)
    review = review_study(imported, raw)
    row = review.rows[2]
    assert row.status == "exception" and row.visit["manual_version_assignment"] == assignment
    assert "as-run evidence" in row.problem
    options = dict(omissions={}, versions=[version], hardware="biosemi")
    decisions = {"exec-1": ("matched", "P001.bdf"), "exec-2": ("awaiting_eeg", None),
                 "exec-3": ("matched", "P003.bdf")}
    with pytest.raises(ValueError, match="compatible evidence"):
        commit_study_review(tmp_path / "projects", imported, review, decisions=decisions, **options)
    decisions["exec-3"] = ("awaiting_eeg", None)
    root = tmp_path / "projects"
    project = commit_study_review(root, imported, review, decisions=decisions, **options)
    project = Project.load(project.project_root)
    saved = project.manifest["tools"]["studio_cohort"]["visits"]["exec-3"]
    assert saved["protocol_version_id"] is None
    assert saved["manual_version_assignment"] == assignment
    assert review_study(imported, raw, project).rows[2].visit["manual_version_assignment"] == assignment
    del unrecorded["manual_version_assignment"]
    source["roster_sequence"] += 1
    cleared = write_source(tmp_path, source)
    revised = review_study(cleared, raw, project)
    assert revised.rows[2].change == "changed" and revised.rows[2].status == "exception"
    project = commit_study_review(root, cleared, revised, existing=project, decisions=decisions, **options)
    assert "manual_version_assignment" not in project.manifest["tools"]["studio_cohort"]["visits"]["exec-3"]


@pytest.mark.parametrize("invalid", ["already_recorded", "no_review_issue", "blank_reason", "local_stamp", "non_uuid"])
def test_manual_version_assignment_requires_valid_provenance(tmp_path, invalid):
    from Main_App.projects.fpvs_config_import import FPVSConfigImportError

    source = make_source()
    visit = source["visits"][2]
    version = visit["protocol_version_id"]
    visit["protocol_version_id"] = version if invalid == "already_recorded" else None
    visit["issues"] = [] if invalid == "no_review_issue" else ["missing_as_run_protocol"]
    visit["manual_version_assignment"] = {
        "version_id": "fake" if invalid == "non_uuid" else version,
        "version_label": "Version 1",
        "reason": "  " if invalid == "blank_reason" else "Session log",
        "assigned_at": "2026-12-21T15:30:00" if invalid == "local_stamp" else "2026-12-21T15:30:00+00:00",
    }
    with pytest.raises(FPVSConfigImportError, match="Invalid manual version assignment"):
        write_source(tmp_path, source)


def test_roster_compares_each_visits_frame_schedule_with_its_requested_fft_grid(tmp_path):
    from fractions import Fraction

    source = make_source()
    for index, pair in enumerate([(60, 10), (60.02, 10), (100, 17)]):
        _set_visit_grid(source, index, *pair)
    imported = write_source(tmp_path, source)
    before = deepcopy(imported.provenance)
    first, second, third = review_study(imported, tmp_path).rows
    assert first.cadence_difference is None
    for row, base, oddball in [(second, 6.002, 1.2004), (third, 100 / 17, 100 / 85)]:
        assert not row.problem
        rates = row.cadence_difference
        assert (rates.planned_base, rates.planned_oddball) == (base, oddball)
        assert (rates.requested_base, rates.requested_oddball) == (6.0, 1.2)
        assert rates.verified_runs == 1
    assert imported.frequency_protocol.oddball_rate_hz == Fraction(6, 5)
    assert imported.provenance == before


def test_roster_timing_coverage_counts_only_runs_supported_by_the_capture(tmp_path):
    source = make_source()
    run = _set_visit_grid(source, 0, 100, 17)
    other = deepcopy(run)
    other["run_id"] = "second-run"
    other["display"]["frames_per_stimulus"] = 16
    source["visits"][0]["runs"].append(other)
    review = review_study(write_source(tmp_path, source), tmp_path)
    assert review.rows[0].cadence_difference.verified_runs == 1


@pytest.mark.parametrize("field, value", [
    ("total_frames", -1), ("completed_frames", -1), ("duty_cycle_mode", "blank_50"),
    ("on_frames", 9), ("off_frames", 1), ("duty_cycle", 0.5), ("duty_cycle", True),
])
def test_plan_only_rate_requires_consistent_display_evidence(tmp_path, field, value):
    source = make_source()
    run = _set_visit_grid(source, 0, 60.02, 10)
    if field == "completed_frames":
        run[field] = run.pop("display")["total_frames"] - 1
    elif field == "total_frames":
        run["display"][field] -= 1
    else:
        run["display"][field] = value
    row = review_study(write_source(tmp_path, source), tmp_path).rows[0]
    assert row.cadence_difference is None


def test_no_cohort_rate_inferred_from_a_target_or_irregular_or_incomplete_plan(tmp_path):
    source = make_source()
    run = _set_visit_grid(source, 0, 60.02, 10)
    run["planned_markers"][3][0] += 1
    run = _set_visit_grid(source, 1, 100, 17)
    run.pop("planned_markers")
    # An old visit has no compiled refresh or frame log.
    review = review_study(write_source(tmp_path, source), tmp_path)
    assert all(row.cadence_difference is None for row in review.rows)


def test_deferred_revision_cannot_erase_a_recorded_execution(tmp_path):
    source = make_source()
    visit = source["visits"][0]
    imported = write_source(tmp_path, source)
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "P001.bdf").write_bytes(b"synthetic")
    options = dict(decisions={"exec-1": ("matched", "P001.bdf"), "exec-2": ("awaiting_eeg", None),
                              "exec-3": ("awaiting_eeg", None)},
                   versions=[visit["protocol_version_id"]], hardware="biosemi", omissions={})
    root = tmp_path / "projects"
    project = commit_study_review(root, imported, review_study(imported, raw), **options)
    manifest = project.project_root / "project.json"
    before = manifest.read_bytes()
    source["roster_sequence"] += 1
    visit.update(issues=["missing_acquisition_evidence"])
    # A genuine deferral is still available when the execution stays identified.
    assert review_study(write_source(tmp_path, source), raw, project).rows[0].status == "exception"
    visit.pop("execution_id")
    with pytest.raises(ValueError, match="execution identity"):
        review_study(write_source(tmp_path, source), raw, project)
    assert manifest.read_bytes() == before


@pytest.mark.parametrize("fault", [
    "before_preview", "visit", "replaced_visit", "missing_id", "setup", "order", "roster",
    "missing_visits", "null_visits", "null_entry", "invalid_recording",
])
def test_changed_in_memory_roster_cannot_publish_after_preview(tmp_path, fault):
    source = make_source()
    imported = write_source(tmp_path, source)
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "P001.bdf").write_bytes(b"synthetic")
    if fault == "before_preview":
        imported.provenance["visits"][1]["manual_removed_electrodes"] = ["FZ"]
    preview = review_study(imported, raw)
    visit = preview.rows[0].visit
    if fault == "visit":
        visit["runs"][0]["completed_frames"] = 0
    elif fault == "replaced_visit":
        imported.provenance["visits"][0] = {**visit, "participant_session_number": True}
        assert imported.provenance["visits"][0] == visit  # Equal in Python, distinct in the receipt.
    elif fault == "missing_id":
        del visit["visit_id"]
    elif fault == "missing_visits":
        del imported.provenance["visits"]
    elif fault == "null_visits":
        imported.provenance["visits"] = None
    elif fault == "null_entry":
        imported.provenance["visits"][0] = None
    elif fault == "invalid_recording":
        visit["recording"] = "changed"
    elif fault == "setup":
        imported.provenance["setups"][visit["setup_id"]]["project"]["name"] = "Changed"
    elif fault == "order":
        imported.provenance["visits"].reverse()
    elif fault == "roster":
        imported.provenance["roster_sequence"] += 1
    decisions = {"exec-1": ("matched", "P001.bdf"), "exec-2": ("awaiting_eeg", None),
                 "exec-3": ("awaiting_eeg", None)}
    root = tmp_path / "projects"
    with pytest.raises(ValueError, match="changed after review"):
        commit_study_review(root, imported, preview, decisions=decisions, omissions={},
                            versions=[visit["protocol_version_id"]], hardware="biosemi")
    assert not list(root.rglob("project.json"))


@pytest.mark.parametrize("matched", [True, False])
def test_confirm_parses_a_shared_setup_once_per_review(tmp_path, monkeypatch, matched):
    from Main_App.projects import studio_cohort

    source = make_source()
    imported = write_source(tmp_path, source)
    raw = tmp_path / "raw"
    raw.mkdir()
    decisions = {}
    for visit in source["visits"]:
        name = f"P{visit['participant_number']}.bdf"
        (raw / name).write_bytes(name.encode())
        decisions[visit["visit_id"]] = ("matched", name) if matched else ("awaiting_eeg", None)
    calls = []
    original = studio_cohort._method

    def count_setup(value, platform):
        calls.append(digest(value))
        return original(value, platform)

    monkeypatch.setattr(studio_cohort, "_method", count_setup)
    for _ in range(2):
        review = review_study(imported, raw)
        calls.clear()
        state, _, _ = studio_cohort._reviewed_state(
            imported, review, decisions, {}, [source["visits"][0]["protocol_version_id"]], (), "biosemi",
        )
        assert calls == list(source["setups"])
        assert len(state["visits"]) == 3


def _order_project(tmp_path, *, restart=False):
    import numpy as np
    from Main_App.io.eeg_geometry import BIOSEMI64_CHANNELS
    from tests.bdf_factory import write_bdf

    source = make_source()
    source["visits"].pop()
    setup = next(iter(source["setups"].values()))
    setup["conditions"][0]["oddball_cycle_repeats_per_sequence"] = 12
    setup["conditions"].append(dict(setup["conditions"][0], name="Faces", condition_id="faces", trigger_code=2))
    setup["toolbox"]["event_map"]["Faces"] = 2
    key = digest(setup)
    source["setups"] = {key: setup}
    raw = tmp_path / "raw"
    raw.mkdir()
    decisions = {}
    for visit in source["visits"]:
        visit["setup_id"] = key
        runs = visit["runs"]
        runs.append(dict(runs[0], run_id="other", condition_name="Faces", condition_id="faces"))
        status = np.zeros(24 * 300, dtype=int)
        for onset, code in [(300, 1), (3900, 2)]:
            status[onset] = code
            status[onset + 200 + 250 * np.arange(12)] = 55
        if restart:
            status[200 if visit["participant_number"] == "001" else 3600] = 59
            status[[299, 3899]] = 101
        name = f"P{visit['participant_number']}.bdf"
        write_bdf(raw / name, variant="BDF", samples_per_record=300, record_onsets=tuple(map(str, range(24))),
                  eeg_names=[*BIOSEMI64_CHANNELS, "EXG1", "EXG2"], signal_values={"Status": status.reshape(24, 300)})
        decisions[visit["visit_id"]] = ("matched", name)
    options = dict(versions=[visit["protocol_version_id"]], omissions={}, decisions=decisions, hardware="biosemi")
    imported = write_source(tmp_path, source)
    project = commit_study_review(tmp_path, imported, review_study(imported, raw), **options)
    return project, source, raw, options


@pytest.mark.parametrize("mapped", [False, True])
@pytest.mark.parametrize("selected,stop", [("Words", 3900), ("Faces", 7200)])
def test_restart_precedes_every_start_and_omitted_runs_bound_markers(tmp_path, mapped, selected, stop):
    from dataclasses import replace

    import numpy as np
    from Main_App.processing.analysis_spans import validate_source_analysis_span_plan
    from Main_App.processing.preflight_qc import scan_preprocessing_qc
    from Main_App.processing.recording_discovery import prepare_batch_file_infos
    from Main_App.projects.condition_trigger_maps import migrate_legacy_trigger_maps

    project, *_ = _order_project(tmp_path, restart=True)
    infos = [replace(i, studio_order=replace(i.studio_order, linked_restart=True))
             for i in prepare_batch_file_infos(project)]
    protocol = project.frequency_protocol
    event_map = {selected: project.event_map[selected]}
    if mapped:
        mapping = migrate_legacy_trigger_maps(project).to_manifest()
        omitted = "words" if selected == "Faces" else "faces"
        del mapping["canonical_conditions"][omitted]
        for profile in mapping["profiles"].values():
            profile["boundary_only_onset_codes"] = [profile["conditions"].pop(omitted)["onset_code"]]
        protocol = protocol.with_condition_trigger_maps(mapping)
    settings = {**project.preprocessing, "frequency_protocol": protocol.to_manifest()}
    scan = scan_preprocessing_qc(infos, settings, project_root=project.project_root,
                                 event_map=event_map, max_workers=1)
    results = {row.participant_id: row for row in scan.results}
    assert not results["001"].load_error, results["001"].load_error
    assert "Studio restart (59)" in (results["002"].load_error or "")
    approved = results["001"].condition_qc["event_plan"]
    plan = approved["marker_integrity_plan"]
    assert plan["session_markers"][0]["sample"] == 200
    occurrence, = plan["occurrences"]
    assert occurrence["block_stop_sample"] == stop
    assert len(occurrence["raw_marker_samples"]) == 12
    assert not occurrence["review_reasons"]
    events = [[200, 0, 59]]
    for start, code in ((300, 1), (3900, 2)):
        events.extend([[start - 1, 0, 101], [start, 101, code]])
        events.extend([start + 200 + 250 * n, 0, 55] for n in range(12))
    validate_source_analysis_span_plan(
        event_plan_payload=approved, events=np.asarray(events), sampling_rate_hz=300,
        n_times=7200, first_samp=0, event_map=event_map, protocol=protocol,
        recording_id=next(i.recording_id for i in infos if i.subject_id == "001"),
    )


def test_recording_order_binds_preflight_and_reuse_to_each_approved_visit(tmp_path):
    from dataclasses import replace

    from Main_App.processing.analysis_spans import read_source_analysis_span_plan
    from Main_App.processing.preflight_qc import scan_preprocessing_qc
    from Main_App.processing.processing_ledger import entry_matches_studio_approval
    from Main_App.processing.recording_discovery import prepare_batch_file_infos

    project, source, raw, options = _order_project(tmp_path)

    def check(current, infos=None):
        if infos is None:
            infos = prepare_batch_file_infos(current)
        settings = {**current.preprocessing, "frequency_protocol": current.frequency_protocol.to_manifest()}
        scan = scan_preprocessing_qc(infos, settings, project_root=current.project_root,
                                     event_map=current.event_map, max_workers=1)
        return {r.participant_id: r for r in scan.results}, {i.subject_id: i for i in infos}

    before, infos = check(project)
    receipts = {}
    for pid, row in before.items():
        assert not row.load_error, row.load_error
        plan = row.condition_qc["event_plan"]
        read_source_analysis_span_plan(plan)
        receipts[pid] = {"studio_visit_sha256": plan["studio_visit_sha256"]}
        assert entry_matches_studio_approval({}, infos[pid], receipts[pid])
        assert not entry_matches_studio_approval({}, infos[pid], {})

    second = infos["002"]
    restart = replace(second.studio_order, linked_restart=True)
    missing, _ = check(project, [replace(second, studio_order=restart)])
    assert "Studio restart (59)" in missing["002"].load_error

    source["visits"][0]["runs"].reverse()
    source["roster_sequence"] += 1
    updated = write_source(tmp_path, source)
    revised = commit_study_review(tmp_path, updated, review_study(updated, raw, project), existing=project, **options)
    for historical in (False, True):
        if historical:
            for row in revised.manifest["tools"]["studio_cohort"]["visits"].values():
                del row["condition_start_codes"]
        results, infos = check(revised)
        assert "Studio condition order differs at start 1" in results["001"].load_error
        assert not entry_matches_studio_approval({}, infos["001"], receipts["001"])
        assert not results["002"].load_error and results["002"].condition_qc["cache_status"] == "hit"
        assert entry_matches_studio_approval({}, infos["002"], receipts["002"])

    # A changed Status byte can leave size, mtime and Windows creation time intact.
    from Main_App.projects import Project

    revised = Project.load(project.project_root)
    path = infos["002"].path
    stat = path.stat()
    with path.open("r+b") as stream:
        stream.seek(184)
        header_size = int(stream.read(8))
        first_start = header_size + (67 + 66) * 300 * 3  # Second record, Status channel.
        stream.seek(first_start)
        assert stream.read(1) == b"\x01"
        stream.seek(first_start)
        stream.write(b"\x02")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    stale, _ = check(revised, list(infos.values()))
    assert "differs from its Studio approval" in stale["002"].load_error
    renewed = commit_study_review(tmp_path, updated, review_study(updated, raw, revised), existing=revised, **options)
    results, _ = check(renewed)
    assert "Studio condition order differs at start 1" in results["002"].load_error


def _unicorn_study(hz, presentations):
    source = make_source()
    setup = next(iter(source["setups"].values()))
    setup.pop("recording", None)
    setup["toolbox"].pop("acquisition_profile", None)
    setup["protocol"]["base_hz"] = hz
    setup["conditions"][0]["oddball_cycle_repeats_per_sequence"] = presentations
    key = digest(setup)
    source["setups"] = {key: setup}
    for visit in source["visits"]:
        visit.update(setup_id=key, recording={"selected_backend": "unicorn_udp", "electrode_montage": "unicorn8"})
    return source


@pytest.mark.parametrize("mixed", [False, True])
def test_study_resolves_shared_setup_on_each_recorders_grid(tmp_path, mixed):
    source = _unicorn_study(12.5, 4)
    if mixed:
        source["visits"][0].update(recording={"selected_backend": "serial"}, protocol_version_id=str(uuid4()))
    imported = write_source(tmp_path, source)
    assert imported.provenance == source
    raw = tmp_path / "raw"
    raw.mkdir()
    review = review_study(imported, raw)
    assert [bool(row.problem) for row in review.rows] == [mixed, False, False]
    assert "3 analyzed oddball cycles" in review.rows[-1].window_notice
    if mixed:
        assert not review.rows[0].window_notice
    project = commit_study_review(
        tmp_path / "projects", imported, review, hardware="unicorn", omissions={},
        decisions={v["visit_id"]: ("awaiting_eeg", None) for v in source["visits"]},
        versions=[source["visits"][-1]["protocol_version_id"]],
    )
    assert project.preprocessing["downsample"] == 250
    assert project.frequency_protocol.analysis_window.target_sampling_rate_hz == 250
    assert project.frequency_protocol.expected_analyzed_oddball_cycles == 3


@pytest.mark.parametrize("manual", [False, True])
def test_earlier_unicorn_receipts_retain_matching_visits_and_reviewed_windows(tmp_path, monkeypatch, manual):
    from Main_App.projects import studio_cohort

    source = _unicorn_study(6.4, 30)
    imported = write_source(tmp_path, source)
    raw, root = tmp_path / "eeg", tmp_path / "projects"
    raw.mkdir()
    decisions = {}
    for visit in source["visits"]:
        name = f"P{visit['participant_number']}.bdf"
        (raw / name).write_bytes(name.encode())
        decisions[visit["visit_id"]] = ("matched", name)
    options = dict(versions=[source["visits"][0]["protocol_version_id"]], hardware="unicorn", decisions=decisions)
    original = studio_cohort._method
    with monkeypatch.context() as earlier:
        earlier.setattr(studio_cohort, "_method", lambda setup, platform: original(setup, None))
        project = commit_study_review(root, imported, review_study(imported, raw), omissions={}, **options)
    assert project.frequency_protocol.expected_analyzed_oddball_cycles == 29
    if manual:
        project.update_frequency_protocol(project.frequency_protocol.with_expected_cycles(8, source="manual"))
        project.save()
    source["visits"].pop()
    del decisions["exec-3"]
    source["roster_sequence"] += 1
    revised = write_source(tmp_path, source)
    project = commit_study_review(root, revised, review_study(revised, raw, project), existing=project,
                                  omissions={"exec-3": "retain"}, **options)
    assert project.frequency_protocol.expected_analyzed_oddball_cycles == (8 if manual else 16)
    assert len(selected_recording_ids(project.manifest)) == 3
    receipt = project.manifest["tools"]["studio_cohort"]
    assert receipt["history"][-1]["method_sha256"] != receipt["method_sha256"]
    assert len({v["method_sha256"] for v in receipt["visits"].values()}) == 1


def _set_brainvision_cap(source, visit_index, montage):
    visit = source["visits"][visit_index]
    setup = deepcopy(source["setups"][visit["setup_id"]])
    setup.pop("recording", None)
    setup["toolbox"].pop("acquisition_profile", None)
    key = digest(setup)
    source["setups"][key] = setup
    visit.update(setup_id=key, recording={"selected_backend": "brainproducts_triggerbox", "electrode_montage": montage})


def _write_brainvision_recording(header):
    data = header.with_suffix(".eeg")
    marker = header.with_suffix(".vmrk")
    header.write_text(f"[Common Infos]\nDataFile={data.name}\nMarkerFile={marker.name}\n")
    marker.write_text(f"[Common Infos]\nDataFile={data.name}\n")
    data.write_bytes(bytes(40))


@pytest.mark.parametrize("suffix", [".vhdr", ".bvrh"])
@pytest.mark.parametrize("configured", [500, 1000, None])
def test_brainvision_review_separates_studio_and_saved_sampling_rates(tmp_path, suffix, configured, monkeypatch):
    from tests.test_brain_products_reader import _write_bvcdf, _write_bvrf

    source = make_source()
    source["visits"] = source["visits"][:1]
    _set_brainvision_cap(source, 0, "recorded")
    visit, = source["visits"]
    visit["recording"]["brainproducts_sampling_rate_hz"] = configured
    raw = tmp_path / "eeg"
    raw.mkdir()
    if suffix == ".vhdr":
        header, _ = _write_bvcdf(raw)
        header.rename(raw / "P001.vhdr")
    else:
        _write_bvrf(raw)
        for member in raw.glob("recording.*"):
            member.rename(raw / f"P001{member.suffix}")
    imported = write_source(tmp_path, source)
    review = review_study(imported, raw)
    row, = review.rows
    name, = row.candidates
    assert row.status == ("check_rate" if configured == 500 else "clear")
    note = review.rate_warning(row.visit, name)
    if configured == 500:
        assert "500 Hz" in note and "1000 Hz" in note and name in note
    else:
        assert not note
    def commit():
        return commit_study_review(
            tmp_path / "projects", imported, review, decisions={"exec-1": ("matched", name)},
            omissions={}, versions=[visit["protocol_version_id"]], hardware="brain_products",
        )

    if configured:
        with monkeypatch.context() as patch:
            patch.setattr("Main_App.io.brain_products.read_sampling_rate", lambda path: 250.0)
            with pytest.raises(ValueError, match="EEG folder changed"):
                commit()
        assert not (tmp_path / "projects").exists()
    project = commit()
    assert project.preprocessing["downsample"] == 256
    retained = review_study(imported, raw, project)
    assert retained.rows[0].status == "matched"
    assert retained.rate_warning(row.visit, name) == note


@pytest.mark.parametrize("shared", ["bdf", "brainvision"])
def test_one_physical_signal_cannot_be_selected_twice_even_under_different_names(tmp_path, shared):
    source = make_source()
    source["visits"] = source["visits"][:2]
    raw = tmp_path / "recordings"
    raw.mkdir()
    if shared == "bdf":
        hardware = "biosemi"
        first, second = (raw / name for name in ("P001.bdf", "P002.bdf"))
        first.write_bytes(b"synthetic signal")
        os.link(first, second)
    else:
        hardware = "brain_products"
        first, second = (raw / name for name in ("P001.vhdr", "P002.vhdr"))
        _write_brainvision_recording(first)
        second.write_bytes(first.read_bytes())
        for index in range(2):
            _set_brainvision_cap(source, index, "brainproducts_acticap_gacs_64")
    imported = write_source(tmp_path, source)
    review = review_study(imported, raw)
    assert [r.status for r in review.rows] == ["ambiguous", "ambiguous"]
    projects = tmp_path / "projects"
    versions = [source["visits"][0]["protocol_version_id"]]
    both = {"exec-1": ("matched", first.name), "exec-2": ("matched", second.name)}
    with pytest.raises(ValueError, match="same EEG signal"):
        commit_study_review(projects, imported, review, decisions=both, omissions={}, versions=versions,
                            hardware=hardware)
    assert not projects.exists()
    project = commit_study_review(projects, imported, review, decisions={**both, "exec-2": ("awaiting_eeg", None)},
                                  omissions={}, versions=versions, hardware=hardware)
    manifest = project.project_root / "project.json"
    before = manifest.read_bytes()
    legacy = json.loads(before)
    second_entry = legacy["tools"]["studio_cohort"]["visits"]["exec-2"]
    second_entry.update(decision="matched", raw_file=second.name, **review.files[second.name])
    manifest.write_text(json.dumps(legacy), encoding="utf-8")
    assert [row.status for row in review_study(imported, raw, project).rows] == ["ambiguous", "ambiguous"]
    manifest.write_bytes(before)
    source["visits"].pop(0)
    source["roster_sequence"] += 1
    changed = write_source(tmp_path, source)
    with pytest.raises(ValueError, match="same EEG signal"):
        commit_study_review(projects, changed, review_study(changed, raw, project), existing=project,
                            decisions={"exec-2": both["exec-2"]}, omissions={"exec-1": "retain"}, versions=versions)
    assert manifest.read_bytes() == before


@pytest.mark.parametrize("fault", ["second condition code", "failed send", "missing attempt", "different frame",
                                   "out-of-order send", "missing index", "wrong code map", "truncated run",
                                   "reset indices", "gap between runs",
                                   "short frame count", "zero frames", "boolean frames", "invalid total", "late start",
                                   "marker after end", "wrong refresh", "invalid refresh", "invalid visit rate",
                                   "interrupted", "not_started", "bad attempt", "bad presentation", "clean",
                                   "shift both", "truncated last image", "wrong step", "boolean step",
                                   "wrong on frames", "wrong duty", "wrong off frames", "wrong mode"])
def test_each_cohort_run_must_agree_with_its_own_condition_and_recorded_sends(tmp_path, fault):
    source = make_source()
    setup = next(iter(source["setups"].values()))
    setup["conditions"][0]["oddball_cycle_repeats_per_sequence"] = 12
    setup["conditions"].append(dict(setup["conditions"][0], name="Faces", condition_id="faces", trigger_code=2))
    setup["toolbox"]["event_map"]["Faces"] = 2
    key = digest(setup)
    source["setups"] = {key: setup}
    for visit in source["visits"]:
        visit["setup_id"] = key
    runs = source["visits"][0]["runs"]
    runs.append(dict(runs[0], run_id="run-2", condition_name="Faces", condition_id="faces"))
    for code, run in enumerate(runs, start=1):
        markers = [[0, code, "condition_start"], *[[50 * n - 10, 55, "oddball_onset"] for n in range(1, 13)]]
        # Studio keeps session-wide trigger indices and permits missing callback times.
        offset = 0 if code == 1 else 13
        run.update(planned_markers=markers, attempted_markers=[[offset + n, *m, n * 0.2 if n else None, "sent"]
                                                               for n, m in enumerate(markers)],
                   code_map=[{"code": code, "label": "condition_start"}, {"code": 55, "label": "oddball"}],
                   planned_event_count=len(markers), sent_events=len(markers), error_events=0)
    # A saved target may differ from the compiled rate. Only compare as-run evidence.
    source["visits"][0].update(compiled_refresh_hz=60.02, display={"refresh_hz": 60})
    runs[1].update(completed_frames=600, display={"total_frames": 600, "refresh_hz": 60.02,
                   "frames_per_stimulus": 10, "duty_cycle_mode": "continuous", "on_frames": 10,
                   "off_frames": 0, "duty_cycle": 1.0},
                   completion_status="completed", presentation_number=1, attempt_number=2)
    if fault == "short frame count":
        runs[1]["completed_frames"] -= 1
    elif fault == "zero frames":
        runs[1]["completed_frames"] = 0
    elif fault == "boolean frames":
        runs[1]["completed_frames"] = True
    elif fault == "invalid total":
        runs[1]["display"]["total_frames"] = -1
    elif fault == "marker after end":
        runs[1]["planned_markers"][-1][0] = runs[1]["attempted_markers"][-1][1] = 600
    elif fault == "shift both":
        runs[1]["planned_markers"][1][0] = runs[1]["attempted_markers"][1][1] = 41
    elif fault == "truncated last image":
        runs[1]["completed_frames"] = runs[1]["display"]["total_frames"] = 599
    elif fault == "wrong step":
        runs[1]["display"]["frames_per_stimulus"] = 9
    elif fault == "boolean step":
        runs[1]["display"]["frames_per_stimulus"] = True
    elif fault == "wrong on frames":
        runs[1]["display"]["on_frames"] = 9
    elif fault == "wrong off frames":
        runs[1]["display"]["off_frames"] = False
    elif fault == "wrong duty":
        runs[1]["display"]["duty_cycle"] = True
    elif fault == "wrong mode":
        runs[1]["display"]["duty_cycle_mode"] = "sinusoidal"
    elif fault == "wrong refresh":
        runs[1]["display"]["refresh_hz"] = 60
    elif fault == "invalid refresh":
        runs[1]["display"]["refresh_hz"] = True
    elif fault == "invalid visit rate":
        source["visits"][0]["compiled_refresh_hz"] = True
    elif fault in {"interrupted", "not_started"}:
        runs[1]["completion_status"] = fault
    elif fault == "bad attempt":
        runs[1]["attempt_number"] = True
    elif fault == "bad presentation":
        runs[1]["presentation_number"] = 0
    elif fault == "second condition code":
        runs[1]["planned_markers"][0][1] = 1
        runs[1]["attempted_markers"][0][2] = 1
    elif fault == "failed send":
        runs[1]["attempted_markers"][1][-1] = "error"
    elif fault == "missing attempt":
        runs[1]["attempted_markers"].pop()
    elif fault == "different frame":
        runs[1]["attempted_markers"][1][1] += 1
    elif fault == "late start":
        runs[1]["planned_markers"][0][0] = runs[1]["attempted_markers"][0][1] = 1
    elif fault == "out-of-order send":
        runs[1]["attempted_markers"][2][4] = 0
    elif fault == "missing index":
        runs[1]["attempted_markers"][1][0] += 1
    elif fault in {"reset indices", "gap between runs"}:
        for attempt in runs[1]["attempted_markers"]:
            attempt[0] += -13 if fault == "reset indices" else 1
    elif fault == "wrong code map":
        runs[1]["code_map"][0]["code"] = 1
    elif fault == "truncated run":
        for field in ("planned_markers", "attempted_markers"):
            runs[1][field].pop()
        runs[1].update(planned_event_count=12, sent_events=12)
    imported = write_source(tmp_path, source)
    (tmp_path / "P001.bdf").write_bytes(b"synthetic")
    review = review_study(imported, tmp_path)
    decisions = {r.visit["visit_id"]: ("awaiting_eeg", None) for r in review.rows}
    decisions["exec-1"] = ("matched", "P001.bdf")
    options = dict(decisions=decisions, omissions={}, versions=[source["visits"][0]["protocol_version_id"]], hardware="biosemi")
    if fault == "clean":
        assert review.rows[0].status == "clear"
        assert len(commit_study_review(tmp_path / "projects", imported, review, **options).recordings) == 1
    else:
        # Invalid visit-wide metadata affects the very first run.
        affected = "Words (run-1)" if fault == "invalid visit rate" else "Faces (run-2)"
        assert review.rows[0].status == "exception" and affected in review.rows[0].problem
        with pytest.raises(ValueError, match="compatible evidence"):
            commit_study_review(tmp_path / "projects", imported, review, **options)
        assert not (tmp_path / "projects").exists()


@pytest.mark.parametrize("historical", [True, False])
def test_same_roster_reexport_preserves_release_and_revisions_cannot_reassign_identity(tmp_path, historical):
    source = make_source()
    source["visits"] = source["visits"][:1]
    imported = write_source(tmp_path, source)
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "P001.bdf").write_bytes(b"synthetic")
    options = dict(decisions={"exec-1": ("matched", "P001.bdf")}, omissions={},
                   versions=[source["visits"][0]["protocol_version_id"]], hardware="biosemi")
    root = tmp_path / "projects"
    project = commit_study_review(root, imported, review_study(imported, raw), **options)
    path = project.project_root / "project.json"
    manifest = json.loads(path.read_bytes())
    receipt = manifest["tools"]["studio_cohort"]
    if historical:
        del receipt["project_id"]
        del receipt["visits"]["exec-1"]["condition_start_codes"]
    receipt["current_result"] = {"processing_run_id": "keep-this-result"}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    before = path.read_bytes()
    source["producer"] = {"application": "FPVS Studio", "version": "2.8.3"}
    reexported = write_source(tmp_path, source)
    assert reexported.source_sha256 != imported.source_sha256
    commit_study_review(root, reexported, review_study(reexported, raw, project), existing=project, **options)
    assert path.read_bytes() == before
    source["roster_sequence"] += 1
    visit = source["visits"][0]
    for field, other in (("participant_number", "009"), ("participant_session_number", 2)):
        prior = visit[field]
        visit[field] = other
        with pytest.raises(ValueError, match="execution exec-1 changed participant or visit number"):
            review_study(write_source(tmp_path, source), raw, project)
        visit[field] = prior
    source["project_id"] = "other-study"
    setup = source["setups"].pop(visit["setup_id"])
    setup["project"]["project_id"] = source["project_id"]
    visit["setup_id"] = digest(setup)
    source["setups"][visit["setup_id"]] = setup
    with pytest.raises(ValueError, match="different Studio project"):
        review_study(write_source(tmp_path, source), raw, project)
    assert path.read_bytes() == before


def test_study_cap_uses_selected_visits_and_keeps_later_project_edits(tmp_path):
    source = make_source()
    cap64, cap128 = "brainproducts_acticap_gacs_64", "brainproducts_acticap_gacs_128"
    for index, cap in enumerate((cap128, cap64, cap128)):
        _set_brainvision_cap(source, index, cap)
    data = write_source(tmp_path, source)
    assert data.recording_selection is None
    assert data.study_recording_platform == "brain_products"
    raw = tmp_path / "raw"
    raw.mkdir()
    for visit in source["visits"]:
        _write_brainvision_recording(raw / f"P{visit['participant_number']}.vhdr")
    review = review_study(data, raw, hardware="brain_products")
    decisions = {r.visit["visit_id"]: ("matched", r.candidates[0]) for r in review.rows}
    options = dict(decisions=decisions, omissions={},
                   versions=[source["visits"][0]["protocol_version_id"]])
    with pytest.raises(ValueError, match="incompatible"):
        commit_study_review(tmp_path / "projects", data, review, **options)
    decisions["exec-2"] = ("awaiting_eeg", None)
    project = commit_study_review(tmp_path / "projects", data, review, **options)
    assert project.preprocessing["electrode_montage"] == cap128
    project.update_preprocessing({**project.preprocessing, "electrode_montage": cap64})
    project.save()
    revised = review_study(data, raw, project)
    assert "conflicts" in revised.rows[0].problem
    with pytest.raises(ValueError, match="compatible evidence"):
        commit_study_review(tmp_path / "projects", data, revised, existing=project, **options)
    assert project.preprocessing["electrode_montage"] == cap64


def test_review_compares_complete_brainvision_sources_and_legacy_matches(tmp_path, monkeypatch):
    from Main_App.projects import studio_cohort
    source = make_source()
    source["visits"] = source["visits"][:1]
    _set_brainvision_cap(source, 0, "brainproducts_acticap_gacs_64")
    imported = write_source(tmp_path, source)
    raw = tmp_path / "raw"
    raw.mkdir()
    header = raw / "P001.vhdr"
    _write_brainvision_recording(header)
    _write_brainvision_recording(raw / "extra.vhdr")
    (raw / "P002.vhdr").touch()  # Incomplete extra recording can be deferred.
    content_reads = []
    original_identity = studio_cohort.recording_content_identity
    def checked_identity(path):
        content_reads.append(path.name)
        return original_identity(path)
    monkeypatch.setattr(studio_cohort, "recording_content_identity", checked_identity)
    review = review_study(imported, raw)
    assert set(review.unreadable) == {"P002.vhdr"}
    assert "extra.vhdr" in content_reads
    options = dict(decisions={"exec-1": ("matched", header.name)}, omissions={},
                   versions=[source["visits"][0]["protocol_version_id"]])
    root = tmp_path / "projects"
    content_reads.clear()
    project = commit_study_review(root, imported, review, **options)
    assert content_reads == [header.name]
    reviewed = review_study(imported, raw, project)
    assert reviewed.rows[0].status == "matched"
    original = (project.project_root / "project.json").read_bytes()
    signal = header.with_suffix(".eeg")
    original_stat = signal.stat()
    actual_stat = Path.stat
    # Model the same size, modification time and Windows creation time on every CI host.
    monkeypatch.setattr(Path, "stat", lambda self, *a, **kw: original_stat if self == signal else actual_stat(self, *a, **kw))
    signal.write_bytes(b"\x01" * original_stat.st_size)
    changed = review_study(imported, raw, project)
    assert changed.files[header.name]["recording_sources"] == reviewed.files[header.name]["recording_sources"]
    assert changed.files[header.name]["source_sha256_by_file"] != reviewed.files[header.name]["source_sha256_by_file"]
    assert changed.rows[0].status == "reconfirm_recording"
    with pytest.raises(ValueError, match="changed after review"):
        commit_study_review(root, imported, reviewed, existing=project, **options)
    assert (project.project_root / "project.json").read_bytes() == original
    signal.write_bytes(bytes(original_stat.st_size))
    legacy = json.loads(original)
    del legacy["tools"]["studio_cohort"]["visits"]["exec-1"]["source_sha256_by_file"]
    (project.project_root / "project.json").write_text(json.dumps(legacy))
    assert review_study(imported, raw, project).rows[0].status == "reconfirm_recording"


def test_mixed_recorders_still_require_manual_cohort_review(tmp_path):
    source = make_source()
    for index in range(3):
        _set_brainvision_cap(source, index, "brainproducts_acticap_gacs_64")
    source["visits"][1]["recording"] = {"selected_backend": "biosemi_active_three", "electrode_montage": "biosemi128"}
    data = write_source(tmp_path, source)
    assert data.recording_selection is None and data.study_recording_platform is None
    review = review_study(data, tmp_path, hardware="brain_products")
    assert "differs from project hardware" in review.rows[1].problem
    with pytest.raises(ValueError, match="Select the project recording system"):
        commit_study_review(tmp_path / "projects", data, review, decisions={}, omissions={}, versions=[])


@pytest.mark.parametrize("value", [{}, {"condition_id": "missing"}, {"condition_name": "Faces"}])
def test_study_does_not_accept_incomplete_condition_identity(tmp_path, value):
    source = make_source()
    source["visits"][0]["runs"] = [dict(value, state="completed", run_id="run-1")]
    with pytest.raises(ValueError, match="consistent recorded condition"):
        write_source(tmp_path, source)


@pytest.mark.parametrize(("selected", "effective", "problem"), [
    ("serial", "null", "effective"),
    ("biosemi_active_three", "unicorn_udp", "effective"),
    ("brainproducts_triggerbox", "brainproducts_parallel", "effective"),
    ("unicorn_udp", "unicorn_udp", "conflicts between"),  # captured setup declares BioSemi
    ("egi_din", "egi_din", "verify_egi_din"),
    ("ant_mylab_ttl", "ant_mylab_ttl", "verify_ant_ttl"),
])
def test_bad_study_snapshot_is_a_review_exception_before_registration(tmp_path, selected, effective, problem):
    source = make_source()
    source["visits"][0]["recording"].update(selected_backend=selected, effective_backend=effective)
    data = write_source(tmp_path, source)
    (tmp_path / "P001.bdf").write_bytes(b"review only")
    review = review_study(data, tmp_path, hardware="biosemi")
    assert review.rows[0].status == "exception" and problem in review.rows[0].problem
    decisions = {row.visit["visit_id"]: ("awaiting_eeg", None) for row in review.rows}
    decisions["exec-1"] = ("matched", "P001.bdf")
    with pytest.raises(ValueError, match="compatible evidence"):
        commit_study_review(tmp_path / "projects", data, review, decisions=decisions,
                            omissions={}, versions=[source["visits"][0]["protocol_version_id"]], hardware="biosemi")
    assert not (tmp_path / "projects").exists()


@pytest.mark.parametrize("field,value", [
    ("montage_id", "unicorn8"), ("reference_policy", "average_scalp"),
    ("event_decoder_id", "unicorn_sample"), ("version", "2.0"),
])
def test_study_profile_must_match_the_recorder_even_without_a_cap(tmp_path, field, value):
    source = make_source()
    setup = next(iter(source["setups"].values()))
    profile = deepcopy(setup["recording"]["acquisition_profile"])
    del setup["recording"]
    del setup["toolbox"]["acquisition_profile"]
    key = digest(setup)
    source["setups"] = {key: setup}
    for visit in source["visits"]:
        visit["setup_id"] = key
    source["visits"][0]["recording"]["acquisition_profile"] = {**profile, field: value}
    source["visits"][1]["recording"]["acquisition_profile"] = profile
    data = write_source(tmp_path, source)
    rows = review_study(data, tmp_path).rows
    assert [row.status for row in rows] == ["exception", "missing", "missing"]
    assert "profile" in rows[0].problem and data.recording_selection is None


def test_repeated_recorder_profiles_recheck_changed_wiring_and_version(tmp_path):
    from Main_App.projects.studio_handoff import _registered_contract

    source = make_source()
    profile = next(iter(source["setups"].values()))["recording"]["acquisition_profile"]
    for visit in source["visits"]:
        visit["recording"]["acquisition_profile"] = deepcopy(profile)
    _registered_contract.cache_clear()
    try:
        initial = review_study(write_source(tmp_path, source), tmp_path)
        assert all(not row.problem for row in initial.rows)
        assert _registered_contract.cache_info().misses == 1
        source["visits"][1]["recording"]["acquisition_profile"]["source_to_canonical"] = {"Oz": "Fp1"}
        source["visits"][2]["recording"]["acquisition_profile"]["version"] = "9.0"
        rows = review_study(write_source(tmp_path, source), tmp_path).rows
        assert not rows[0].problem
        assert "channel mapping" in rows[1].problem
        assert "profile" in rows[2].problem
        assert _registered_contract.cache_info().misses == 2
    finally:
        _registered_contract.cache_clear()


def test_versioned_study_snapshot_requires_its_effective_output(tmp_path):
    source = make_source()
    source["visits"][0]["recording"]["schema_version"] = 1
    imported = write_source(tmp_path, source)
    review = review_study(imported, tmp_path)
    assert review.rows[0].status == "exception" and "effective" in review.rows[0].problem
    assert review.rows[1].status == "missing"  # older unversioned, sparse recording declaration


@pytest.mark.parametrize("backends", [("egi_din",), ("ant_mylab_ttl",), ("egi_din", "ant_mylab_ttl")])
def test_exclusively_marker_only_study_directs_to_the_source_diagnostics(tmp_path, backends):
    source = make_source()
    source["visits"] = source["visits"][:len(backends)]
    for visit, backend in zip(source["visits"], backends, strict=True):
        visit["recording"].update(selected_backend=backend, effective_backend=backend)
    with pytest.raises(ValueError) as error:
        write_source(tmp_path, source)
    for backend in backends:
        diagnostic = "verify_egi_din" if backend == "egi_din" else "verify_ant_ttl"
        assert diagnostic in str(error.value)


def test_recording_proposals_and_out_of_version_matches_respect_hardware_format(tmp_path):
    source = make_source()
    _set_brainvision_cap(source, 0, "brainproducts_acticap_gacs_64")
    source["visits"][0]["protocol_version_id"] = str(uuid4())
    imported = write_source(tmp_path, source)
    for n in (1, 2):
        (tmp_path / f"P{n:03}.bdf").write_bytes(b"review only")
        _write_brainvision_recording(tmp_path / f"P{n:03}.vhdr")
    review = review_study(imported, tmp_path)
    assert [row.candidates for row in review.rows] == [("P001.vhdr",), ("P002.bdf",), ()]
    assert [row.status for row in review.rows] == ["clear", "clear", "missing"]
    with pytest.raises(ValueError, match="EEG file format"):
        commit_study_review(tmp_path / "projects", imported, review, versions=[source["visits"][1]["protocol_version_id"]],
                            hardware="biosemi", omissions={}, decisions={"exec-1": ("matched", "P001.bdf"),
                            "exec-2": ("matched", "P002.bdf"), "exec-3": ("awaiting_eeg", None)})


def test_study_with_all_eeg_deferred_cannot_seed_conflicting_scientific_methods(tmp_path):
    source = make_source()
    different = deepcopy(next(iter(source["setups"].values())))
    different["conditions"][0]["oddball_cycle_repeats_per_sequence"] += 10
    source["visits"][1]["setup_id"] = digest(different)
    source["setups"][digest(different)] = different
    imported = write_source(tmp_path, source)
    review = review_study(imported, tmp_path)
    with pytest.raises(ValueError, match="incompatible"):
        commit_study_review(tmp_path / "projects", imported, review, hardware="biosemi", omissions={},
                            decisions={r.visit["visit_id"]: ("awaiting_eeg", None) for r in review.rows},
                            versions=[source["visits"][0]["protocol_version_id"]])
    assert not (tmp_path / "projects").exists()


def test_cannot_apply_review_to_another_export_or_unreviewed_project(tmp_path):
    source = make_source()
    imported = write_source(tmp_path, source)
    review = review_study(imported, tmp_path)
    options = dict(versions=[source["visits"][0]["protocol_version_id"]], hardware="biosemi", omissions={},
                   decisions={r.visit["visit_id"]: ("awaiting_eeg", None) for r in review.rows})
    root = tmp_path / "projects"
    other = dict(source, study_id=str(uuid4()))
    with pytest.raises(ValueError, match="different Studio export"):
        commit_study_review(root, write_source(tmp_path, other), review, **options)
    assert not root.exists()
    project = commit_study_review(root, imported, review, **options)
    before = (project.project_root / "project.json").read_bytes()
    with pytest.raises(ValueError, match="different Studio export or Toolbox project"):
        commit_study_review(root, imported, review, existing=project, **options)
    assert (project.project_root / "project.json").read_bytes() == before


def test_changed_omitted_bdf_and_relocated_raw_folder_require_fresh_matches(tmp_path):
    from Main_App.processing.processing_controller import prepare_batch_files

    source = make_source()
    source["visits"] = source["visits"][:2]
    folder = tmp_path / "original"
    folder.mkdir()
    root = tmp_path / "projects"
    for n in (1, 2):
        (folder / f"P{n:03}.bdf").write_bytes(bytes([n]))
    imported = write_source(tmp_path, source)
    decisions = {"exec-1": ("matched", "P001.bdf"), "exec-2": ("matched", "P002.bdf")}
    options = dict(versions=[source["visits"][0]["protocol_version_id"]], hardware="biosemi")
    project = commit_study_review(root, imported, review_study(imported, folder), decisions=decisions,
                                  omissions={}, **options)
    moved = folder.rename(tmp_path / "relocated")
    review = review_study(imported, moved, project)
    assert [r.status for r in review.rows] == ["reconfirm_recording"] * 2
    project = commit_study_review(root, imported, review, existing=project, decisions=decisions, omissions={}, **options)
    assert set(prepare_batch_files(project)) == {moved / "P001.bdf", moved / "P002.bdf"}
    assert [r.status for r in review_study(imported, moved, project).rows] == ["matched"] * 2
    source["visits"].pop()
    source["roster_sequence"] += 1
    changed = write_source(tmp_path, source)
    (moved / "P002.bdf").write_bytes(b"replacement")
    revised = review_study(changed, moved, project)
    before = (project.project_root / "project.json").read_bytes()
    del decisions["exec-2"]
    with pytest.raises(ValueError, match="differs from its approval"):
        commit_study_review(root, changed, revised, existing=project, decisions=decisions,
                            omissions={"exec-2": "retain"}, **options)
    assert (project.project_root / "project.json").read_bytes() == before
    updated = commit_study_review(root, changed, revised, existing=project, decisions=decisions,
                                  omissions={"exec-2": "archive"}, **options)
    assert set(prepare_batch_files(updated)) == {moved / "P001.bdf"}


def test_bdf_copy_with_preserved_size_and_mtime_invalidates_approval_and_stale_preview(tmp_path):
    from Main_App.processing.processing_controller import prepare_batch_files, raw_file_info_for_path

    source = make_source()
    source["visits"] = source["visits"][:1]
    imported = write_source(tmp_path, source)
    raw = tmp_path / "raw"
    raw.mkdir()
    path = raw / "P001.bdf"
    path.write_bytes(b"old")
    stat = path.stat()
    root = tmp_path / "projects"
    options = dict(decisions={"exec-1": ("matched", path.name)}, hardware="biosemi", omissions={},
                   versions=[source["visits"][0]["protocol_version_id"]])
    project = commit_study_review(root, imported, review_study(imported, raw), **options)
    manifest_path = project.project_root / "project.json"
    approved_bytes = manifest_path.read_bytes()
    reviewed = review_study(imported, raw, project)
    assert reviewed.rows[0].status == "matched"
    replacement = tmp_path / "new.bdf"
    replacement.write_bytes(b"new")
    os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    # Windows exposes ChangeTime at millisecond precision through pywin32.
    time.sleep(0.02)
    shutil.copy2(replacement, path)
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (stat.st_size, stat.st_mtime_ns)
    assert review_study(imported, raw, project).rows[0].status == "reconfirm_recording"
    with pytest.raises(ValueError, match="Confirm the current BDF"):
        raw_file_info_for_path(project, path)
    with pytest.raises(ValueError, match="Confirm the current BDF"):
        prepare_batch_files(project)
    with pytest.raises(ValueError, match="changed after review"):
        commit_study_review(root, imported, reviewed, existing=project, **options)
    assert manifest_path.read_bytes() == approved_bytes
    historical = json.loads(approved_bytes)
    del historical["tools"]["studio_cohort"]["visits"]["exec-1"]["bdf_change_identity"]
    manifest_path.write_text(json.dumps(historical), encoding="utf-8")
    fresh = review_study(imported, raw, project)
    assert fresh.rows[0].status == "reconfirm_recording"
    project = commit_study_review(root, imported, fresh, existing=project, **options)
    assert review_study(imported, raw, project).rows[0].status == "matched"
    assert set(prepare_batch_files(project)) == {path}


def test_retained_brainvision_visit_with_changed_bytes_can_be_archived(tmp_path):
    source = make_source()
    source["visits"] = source["visits"][:2]
    raw = tmp_path / "raw"
    raw.mkdir()
    root = tmp_path / "projects"
    for index, visit in enumerate(source["visits"]):
        _set_brainvision_cap(source, index, "brainproducts_acticap_gacs_64")
        _write_brainvision_recording(raw / f"P{visit['participant_number']}.vhdr")
    imported = write_source(tmp_path, source)
    versions = [source["visits"][0]["protocol_version_id"]]
    decisions = {"exec-1": ("matched", "P001.vhdr"), "exec-2": ("matched", "P002.vhdr")}
    project = commit_study_review(root, imported, review_study(imported, raw), decisions=decisions,
                                  versions=versions, omissions={})
    source["visits"].pop(0)
    source["roster_sequence"] += 1
    del decisions["exec-1"]
    revised = write_source(tmp_path, source)
    project = commit_study_review(root, revised, review_study(revised, raw, project), existing=project,
                                  decisions=decisions, versions=versions, omissions={"exec-1": "retain"})
    assert review_study(revised, raw, project).omitted == {}
    (raw / "P001.eeg").write_bytes(b"updated signal")
    review = review_study(revised, raw, project)
    assert set(review.omitted) == {"exec-1"}
    with pytest.raises(ValueError, match="omitted visit exec-1 differs"):
        commit_study_review(root, revised, review, existing=project, decisions=decisions,
                            versions=versions, omissions={"exec-1": "retain"})
    saved = commit_study_review(root, revised, review, existing=project, decisions=decisions,
                                versions=versions, omissions={"exec-1": "archive"})
    assert saved.manifest["tools"]["studio_cohort"]["visits"]["exec-1"]["decision"] == "archived"


def test_cohort_review_and_revised_import_keep_history_and_filter_processing(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from Main_App.processing.condition_interpolation_state import project_processing_identity
    from Main_App.processing import recording_discovery as discovery
    from Main_App.processing.processing_controller import prepare_batch_files, raw_file_info_for_path
    from Main_App.projects.project import Project

    source = make_source()
    raw = tmp_path / "external"
    raw.mkdir()
    for name in ("P001.bdf", "P002_raw.bdf", "P002_eeg.bdf", "extra.bdf"):
        (raw / name).write_bytes(b"synthetic")
    data = write_source(tmp_path, source)
    review = review_study(data, raw)
    assert [row.status for row in review.rows] == ["clear", "ambiguous", "missing"]
    root = tmp_path / "projects"
    options = dict(decisions={"exec-1": ("matched", "P001.bdf"), "exec-2": ("matched", "P002_raw.bdf"),
                              "exec-3": ("awaiting_eeg", None)}, omissions={},
                   versions=[source["visits"][0]["protocol_version_id"]], hardware="biosemi")
    project = commit_study_review(root, data, review, **options)
    assert project.recordings
    before_save = project_processing_identity(project.project_root)
    project.save()
    assert project_processing_identity(project.project_root) == before_save
    pipeline = prepare_batch_files(project)
    assert set(pipeline) == {raw / "P001.bdf", raw / "P002_raw.bdf"}
    validate = discovery.validate_repeated_recording_sources_for_processing
    with monkeypatch.context() as scoped:
        contexts = Mock(wraps=discovery.project_recording_context)
        scoped.setattr(discovery, "project_recording_context", contexts)
        infos = discovery.prepare_batch_file_infos(project)
        validate(project, infos[::-1])
        assert contexts.call_count == 2
    assert infos == [raw_file_info_for_path(project, file) for file in pipeline]
    for invalid in ([], infos[:1], infos * 2, infos[:1] * 2):
        with pytest.raises(ValueError, match="reviewed Studio roster"):
            validate(project, invalid)
    visits = project.manifest["tools"]["studio_cohort"]["visits"]
    with monkeypatch.context() as scoped:
        scoped.setitem(visits["exec-1"], "recording_id", visits["exec-2"]["recording_id"])
        with pytest.raises(ValueError, match="share a recording"):
            discovery.prepare_batch_file_infos(project)
    assert find_study_project(root, source["study_id"]).project_root == project.project_root
    damaged = root / "Unrelated project" / "project.json"
    damaged.parent.mkdir()
    for malformed in ("[", "[]", '{"tools": []}'):
        damaged.write_text(malformed)
        warnings = []
        assert find_study_project(root, source["study_id"], warnings=warnings).project_root == project.project_root
        assert str(damaged) in warnings[0]
        assert find_study_project(root, str(uuid4())) is None
    with pytest.raises(ValueError):
        raw_file_info_for_path(project, raw / "extra.bdf")
    project.save()
    project = Project.load(project.project_root)
    assert set(prepare_batch_files(project)) == set(pipeline)
    path = project.project_root / "project.json"
    before = path.read_bytes()
    review = review_study(data, raw, project)
    assert [r.status for r in review.rows] == ["matched", "matched", "awaiting_eeg"]
    commit_study_review(root, data, review, existing=project, **options)
    assert path.read_bytes() == before
    updated = deepcopy(source)
    updated["roster_sequence"] += 1
    updated["visits"].pop(1)
    visit = deepcopy(updated["visits"][0])
    visit.update(visit_id="exec-repeat", execution_id="exec-repeat", participant_session_number=2)
    updated["visits"].append(visit)
    (raw / "repeat.bdf").write_bytes(b"synthetic repeat")
    revised = write_source(tmp_path, updated)
    offered = review_study(revised, raw, project)
    assert path.read_bytes() == before
    assert list(offered.omitted) == ["exec-2"]
    del options["decisions"]["exec-2"]
    options["decisions"]["exec-repeat"] = ("matched", "repeat.bdf")
    with pytest.raises(ValueError, match="omitted"):
        commit_study_review(root, revised, offered, existing=project, **options)
    assert path.read_bytes() == before
    options["omissions"] = {"exec-2": "archive"}
    project = commit_study_review(root, revised, offered, existing=project, **options)
    receipt = project.manifest["tools"]["studio_cohort"]
    assert receipt["history"][-1]["roster_revision"] == source["roster_revision"]
    assert receipt["visits"]["exec-2"]["decision"] == "archived"
    assert len(project.recordings) == 3 and len(selected_recording_ids(project.manifest)) == 2
    assert set(prepare_batch_files(project)) == {raw / "P001.bdf", raw / "repeat.bdf"}
    with pytest.raises(ValueError, match="reviewed Studio roster"):
        validate(project, infos)
    with pytest.raises(ValueError, match="predates"):
        review_study(data, raw, project)


def test_study_receipt_does_not_claim_the_first_setups_rate_for_another_version(tmp_path):
    from Main_App.projects.studio_archive import studio_evidence_path

    source = make_source()
    selected = deepcopy(next(iter(source["setups"].values())))
    selected["protocol"]["base_hz"] = 7.5
    selected_id = digest(selected)
    source["setups"][selected_id] = selected
    version = str(uuid4())
    source["visits"][1].update(setup_id=selected_id, protocol_version_id=version)
    imported = write_source(tmp_path, source)
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "P002.bdf").write_bytes(b"synthetic")
    review = review_study(imported, raw)
    project = commit_study_review(
        tmp_path / "projects", imported, review, versions=[version], omissions={}, hardware="biosemi",
        decisions={r.visit["visit_id"]: ("matched", "P002.bdf") if r.candidates else ("awaiting_eeg", None)
                   for r in review.rows},
    )
    assert project.frequency_protocol.presentation_rate_hz == 7.5
    tools = project.manifest["tools"]
    assert "studio_import" not in tools
    receipt = json.loads(studio_evidence_path(project.project_root, tools["studio_cohort"]["source_sha256"]).read_bytes())
    assert receipt["handoff"] == source
    assert "presentation_cadence" not in receipt


def test_method_gates_and_double_mixed_version_confirmation(tmp_path):
    source = make_source()
    a = source["visits"][0]["protocol_version_id"]
    b = str(uuid4())
    source["visits"][1]["protocol_version_id"] = b
    raw = tmp_path / "raw"
    raw.mkdir()
    for n in range(1, 4):
        (raw / f"P{n:03}.bdf").write_bytes(bytes([n]))
    imported = write_source(tmp_path, source)
    review = review_study(imported, raw)
    options = dict(decisions={r.visit["visit_id"]: ("matched", r.candidates[0]) for r in review.rows},
                   omissions={}, versions=[a, b], hardware="biosemi")
    for warnings in [(True,), (True, False), (True, 1), (1.0, True), (True, True, True)]:
        with pytest.raises(ValueError, match="both comparability"):
            commit_study_review(tmp_path / "projects", imported, review, warnings=warnings, **options)
    assert not (tmp_path / "projects").exists()
    project = commit_study_review(tmp_path / "projects", imported, review, warnings=iter((True, True)), **options)
    assert project.manifest["tools"]["studio_cohort"]["mixed_version_confirmations"] == [True, True]
    # The same explicit acknowledgement cannot waive an incompatible EEG/processing method.
    modified = deepcopy(next(iter(source["setups"].values())))
    modified["conditions"][0]["oddball_cycle_repeats_per_sequence"] += 120
    different = digest(modified)
    source["setups"][different] = modified
    source["visits"][1]["setup_id"] = different
    source["roster_sequence"] += 1
    incompatible = write_source(tmp_path, source)
    review = review_study(incompatible, raw, project)
    with pytest.raises(ValueError, match="incompatible"):
        commit_study_review(tmp_path / "projects", incompatible, review, existing=project, warnings=(True, True), **options)


@pytest.mark.parametrize("worker_maps", [False, True])
def test_studio_added_session_keeps_unchanged_recording_settings(tmp_path, worker_maps):
    from Main_App.processing.processing_ledger import classify_processing_inputs
    from Main_App.processing.recording_discovery import prepare_batch_file_infos

    source = make_source()
    source["visits"][-1].update(participant_number="001", participant_session_number=2)
    imported = write_source(tmp_path, source)
    raw = tmp_path / "raw"
    raw.mkdir()
    decisions = {}
    for n, visit in enumerate(source["visits"]):
        name = f"P{visit['participant_number']}_V{visit['participant_session_number']}.bdf"
        (raw / name).write_bytes(bytes([n]))
        decisions[visit["visit_id"]] = ("matched", name) if n < 2 else ("awaiting_eeg", None)
    options = dict(versions=[visit["protocol_version_id"]], hardware="biosemi", omissions={}, decisions=decisions)

    def settings(project, *, rename=None):
        infos = prepare_batch_file_infos(project)
        requested = {**project.preprocessing, "frequency_protocol": project.frequency_protocol.to_manifest()}
        if worker_maps:
            requested["_fpvs_recording_id_by_file"] = {
                str(i.path): "different" if i.processing_id == rename else i.recording_id for i in infos
            }
        return classify_processing_inputs(project, infos, requested, project.event_map)

    first = commit_study_review(tmp_path, imported, review_study(imported, raw), **options)
    original = settings(first)
    decisions[visit["visit_id"]] = ("matched", name)
    expanded = commit_study_review(tmp_path, imported, review_study(imported, raw, first), existing=first, **options)
    updated = settings(expanded)
    assert original.fingerprint != updated.fingerprint
    assert len(original.states) == 2 and len(updated.states) == 3
    for key, receipt in original.recording_settings.items():
        assert updated.recording_settings[key] == receipt
    if worker_maps:
        assert settings(expanded, rename=key).recording_settings[key] != receipt
    expanded.recordings[key]["days_from_baseline"] = 7
    assert settings(expanded).recording_settings[key] != receipt


def test_twenty_then_twenty_one_preserves_prior_workbook_and_requires_a_new_release(tmp_path, monkeypatch):
    from Main_App.processing import artifact_freshness, roi_coverage
    from Main_App.projects.manifest_store import project_manifest_transaction
    from Main_App.projects.project import Project
    from Main_App.projects.studio_cohort import record_current_result

    source = make_source()
    template = source["visits"][0]
    source["visits"] = [dict(template, participant_number=f"{n:03}", visit_id=f"exec-{n}", execution_id=f"exec-{n}")
                        for n in range(1, 21)]
    raw = tmp_path / "raw"
    raw.mkdir()
    for n in range(1, 22):
        (raw / f"P{n:03}.bdf").write_bytes(bytes([n]))
    options = {"versions": [template["protocol_version_id"]], "hardware": "biosemi", "omissions": {}}
    def match(review):
        return {r.visit["visit_id"]: ("matched", r.candidates[0]) for r in review.rows}
    data = write_source(tmp_path, source)
    reviewed = review_study(data, raw)
    project = commit_study_review(tmp_path / "projects", data, reviewed, decisions=match(reviewed), **options)
    root = project.project_root
    artifact = artifact_freshness.ANALYSIS_READY_FULL_AUDIT_ARTIFACT
    book = artifact_freshness.canonical_artifact_path(root, artifact)
    book.parent.mkdir(exist_ok=True, parents=True)
    from openpyxl import Workbook
    initial = Workbook()
    initial.active.append(["Synthetic released result for first 20"])
    initial.save(book)
    def ready():
        with project_manifest_transaction(root / "project.json") as tx:
            manifest = json.loads((root / "project.json").read_bytes())
            manifest["tools"].setdefault("post_processing", {})["artifact_freshness"] = {
                "schema_version": artifact_freshness.ARTIFACT_FRESHNESS_SCHEMA_VERSION,
                "selection_fingerprint": "selection", "artifacts": {artifact: {
                    "status": "current", "path": book.relative_to(root).as_posix(),
                    "built_from_selection_fingerprint": "selection", "required_selection_fingerprint": "selection",
                }},
            }
            tx.write(manifest)
    run = SimpleNamespace(expected_plan_run_id="batch-20")
    coverage = SimpleNamespace(cells=[])
    def release(project):
        coverage.cells = [SimpleNamespace(recording_id=k, source_evidence=True, downstream_cell_excluded=False)
                          for k in selected_recording_ids(project.manifest)]
    monkeypatch.setattr(roi_coverage, "require_project_final_release", lambda root: (
        run, coverage, SimpleNamespace(fingerprint="release")))
    ready()
    release(project)
    record_current_result(root, book)
    project = Project.load(root)
    assert len(project.manifest["tools"]["studio_cohort"]["current_result"]["included"]) == 20
    source["visits"].append(dict(template, participant_number="021", execution_id="exec-21", visit_id="exec-21"))
    source["roster_sequence"] += 1
    data = write_source(tmp_path, source)
    offered = review_study(data, raw, project)
    assert len(project.recordings) == 20
    project = commit_study_review(root.parent, data, offered, existing=project, decisions=match(offered), **options)
    state = project.manifest["tools"]["studio_cohort"]
    prior = state["history"][-1]
    assert len(project.recordings) == 21 and "current_result" not in state
    assert (root / prior["previous_result"]).read_bytes() == book.read_bytes()
    from Main_App.projects.studio_archive import verified_archived_workbook
    assert verified_archived_workbook(root, prior) == root / prior["previous_result"]
    legacy = dict(prior)
    del legacy["previous_result_sha256"]
    assert verified_archived_workbook(root, legacy) == root / prior["previous_result"]
    assert len(prior["current_result"]["included"]) == 20
    ready()
    release(project)
    with pytest.raises(ValueError, match="Run Processing"):
        record_current_result(root, book)
    run.expected_plan_run_id = "batch-21"
    book.write_bytes(b"synthetic revised result")
    record_current_result(root, book)
    before = (root / "project.json").read_bytes()
    record_current_result(root, book)
    assert (root / "project.json").read_bytes() == before
    assert len(Project.load(root).manifest["tools"]["studio_cohort"]["current_result"]["included"]) == 21
    from Main_App.projects.studio_cohort import require_current_study_result
    manifest = Project.load(root).manifest
    require_current_study_result(root, book, manifest)
    book.write_bytes(b"replaced after release")
    with pytest.raises(ValueError, match="Run Processing"):
        require_current_study_result(root, book, manifest)


def test_revised_study_preserves_canonical_groups_sources_and_recording_metadata(tmp_path):
    from Main_App.processing.processing_controller import prepare_batch_files
    from Main_App.projects.project import Project

    study = make_source()
    raw = tmp_path / "external"
    raw.mkdir()
    (raw / "P001.bdf").write_bytes(b"one")
    imported = write_source(tmp_path, study)
    review = review_study(imported, raw)
    decisions = {row.visit["visit_id"]: ("awaiting_eeg", None) for row in review.rows}
    options = dict(versions=[study["visits"][0]["protocol_version_id"]], hardware="biosemi", omissions={})
    project = commit_study_review(tmp_path / "projects", imported, review, decisions=decisions, **options)
    assert prepare_batch_files(project) == []
    decisions["exec-1"] = ("matched", "P001.bdf")
    project = commit_study_review(project.project_root.parent, imported, review_study(imported, raw, project),
                                  existing=project, decisions=decisions, **options)
    manifest_path = project.project_root / "project.json"
    saved = json.loads(manifest_path.read_bytes())
    saved["groups"]["patients"] = dict(saved["groups"].pop("cohort"), label="Patients", folder_name="Patients")
    saved["groups"]["controls"] = {"label": "Controls", "folder_name": "Controls", "raw_input_folder": str(raw / "controls")}
    saved["sessions"]["baseline"] = dict(saved["sessions"].pop("visit1"), label="Baseline")
    saved["recording_sources"]["baseline_patients"] = dict(saved["recording_sources"].pop("visit1"),
                                                           group_id="patients", session_id="baseline")
    saved["source_studies"] = {"acquisition": {"label": "Original study"}}
    saved["participants"]["001"].update(group_id="patients", source_study_id="acquisition", source_participant_id="001")
    original = next(iter(saved["recordings"].values()))
    original.update(session_id="baseline", source_id="baseline_patients", days_from_baseline=3)
    saved["groups_locked"] = True
    manifest_path.write_text(json.dumps(saved), encoding="utf-8")
    project = Project.load(project.project_root)
    project.save()
    (raw / "P002.bdf").write_bytes(b"two")
    review = review_study(imported, raw, project)
    decisions["exec-2"] = ("matched", "P002.bdf")
    with pytest.raises(ValueError, match="group for participant 002"):
        commit_study_review(project.project_root.parent, imported, review, existing=project, decisions=decisions, **options)
    project = commit_study_review(project.project_root.parent, imported, review, existing=project, decisions=decisions,
                                  group_assignments={"002": "controls"}, **options)
    assert set(project.groups) == {"patients", "controls"}
    assert project.participants["001"]["source_study_id"] == "acquisition"
    assert project.participants["002"]["group_id"] == "controls"
    kept = next(item for item in project.recordings.values() if item["participant_id"] == "001")
    assert (kept["source_id"], kept["days_from_baseline"]) == ("baseline_patients", 3)
    project.save()
    assert Project.load(project.project_root).groups_locked


@pytest.mark.parametrize(("alias", "source_id", "expected"), [
    ("visit2", "baseline", "visit2_2"),
    ("Visit2", "Visit2_2", "visit2_2"),
    ("baseline", "Visit2", "visit2"),
])
def test_new_visit_preserves_custom_session_and_source_ids(tmp_path, alias, source_id, expected):
    from Main_App.projects import Project

    study = make_source()
    first = study["visits"][0]
    study["visits"] = [first]
    raw = tmp_path / "eeg"
    raw.mkdir()
    (raw / "P001.bdf").write_bytes(b"first")
    imported = write_source(tmp_path, study)
    options = dict(versions=[first["protocol_version_id"]], hardware="biosemi", omissions={})
    decisions = {"exec-1": ("matched", "P001.bdf")}
    project = commit_study_review(tmp_path / "projects", imported, review_study(imported, raw),
                                  decisions=decisions, **options)
    path = project.project_root / "project.json"
    saved = json.loads(path.read_bytes())
    saved["sessions"][alias] = dict(saved["sessions"].pop("visit1"), label="Baseline")
    saved["recording_sources"][source_id] = dict(saved["recording_sources"].pop("visit1"), session_id=alias)
    original, = saved["recordings"].values()
    original.update(session_id=alias, source_id=source_id)
    path.write_text(json.dumps(saved), encoding="utf-8")
    project = Project.load(project.project_root)

    study["visits"].append(dict(first, visit_id="next", execution_id="next", participant_session_number=2))
    study["roster_sequence"] += 1
    (raw / "P001_V2.bdf").write_bytes(b"second")
    revised = write_source(tmp_path, study)
    decisions["next"] = ("matched", "P001_V2.bdf")
    commit_study_review(project.project_root.parent, revised, review_study(revised, raw, project),
                        existing=project, decisions=decisions, **options)
    updated = Project.load(project.project_root)
    visits = {r["visit_index"]: r for r in updated.recordings.values()}
    assert (visits[1]["session_id"], visits[1]["source_id"]) == (alias, source_id)
    assert visits[2]["session_id"] == expected
    assert visits[2]["source_id"].casefold() != source_id.casefold()
    assert updated.sessions[expected]["visit_index"] == 2


def test_new_study_only_accepts_the_reviewed_unreadable_siblings(tmp_path):
    source = make_source()
    imported = write_source(tmp_path, source)
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "P001.bdf").write_bytes(b"synthetic")
    review = review_study(imported, raw)
    options = dict(decisions={"exec-1": ("matched", "P001.bdf"), "exec-2": ("awaiting_eeg", None),
                              "exec-3": ("awaiting_eeg", None)}, hardware="biosemi", omissions={},
                   versions=[source["visits"][0]["protocol_version_id"]])
    projects = tmp_path / "projects"
    first = projects / "Incomplete" / "project.json"
    first.parent.mkdir(parents=True)
    first.write_text("[")
    accepted = []
    assert find_study_project(projects, source["study_id"], warnings=accepted) is None
    assert len(accepted) == 1 and str(first) in accepted[0]
    with pytest.raises(ValueError, match="Reopen the Studio import"):
        commit_study_review(projects, imported, review, **options)
    second = projects / "Unreadable" / "project.json"
    second.parent.mkdir()
    second.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="Unreadable"):
        commit_study_review(projects, imported, review, accepted_unreadable=accepted, **options)
    accepted = []
    assert find_study_project(projects, source["study_id"], warnings=accepted) is None
    assert len(accepted) == 2
    project = commit_study_review(projects, imported, review, accepted_unreadable=accepted, **options)
    assert find_study_project(projects, source["study_id"]).project_root == project.project_root
    with pytest.raises(ValueError, match="already|was imported"):
        commit_study_review(projects, imported, review, accepted_unreadable=accepted, **options)


def test_archive_requires_a_regular_canonical_workbook_and_matching_digest(tmp_path):
    from Main_App.projects.studio_archive import verified_archived_workbook

    archives = tmp_path / ".fpvs_imports/studio/prior-results"
    archives.mkdir(parents=True)
    document = archives / ("a" * 64 + ".xlsx")
    document.write_bytes(b"not a workbook")
    receipt = {"previous_result": document.relative_to(tmp_path).as_posix(),
               "previous_result_sha256": hashlib.sha256(document.read_bytes()).hexdigest()}
    with pytest.raises(ValueError, match="readable XLSX"):
        verified_archived_workbook(tmp_path, receipt)
    with pytest.raises(ValueError, match="differs from its recorded checksum"):
        verified_archived_workbook(tmp_path, {**receipt, "previous_result_sha256": "0" * 64})
    with pytest.raises(ValueError, match="invalid workbook path"):
        verified_archived_workbook(tmp_path, {**receipt, "previous_result": ".fpvs_imports/studio/prior-results/note.txt"})
    with pytest.raises(ValueError, match="no verifiable release checksum"):
        verified_archived_workbook(tmp_path, {"previous_result": receipt["previous_result"]})


@pytest.mark.parametrize("parent", [".fpvs_imports", ".fpvs_imports/studio", ".fpvs_imports/studio/prior-results"])
def test_studio_managed_files_reject_linked_parents(tmp_path, parent):
    from Main_App.projects.studio_archive import archive_reviewed_result, studio_evidence_path

    root = tmp_path / "project"
    linked = root / parent
    linked.parent.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    try:
        linked.symlink_to(elsewhere, target_is_directory=True)
    except OSError as exc:
        if os.name != "nt" or exc.winerror != 1314:
            raise
        import _winapi
        _winapi.CreateJunction(str(elsewhere), str(linked))
    if linked.name != "prior-results":
        with pytest.raises(ValueError, match="must stay inside"):
            studio_evidence_path(root, "b" * 64)
    with pytest.raises(ValueError, match="must stay inside"):
        archive_reviewed_result(root, root / "not-needed.xlsx", "a" * 64, None)
    assert not list(elsewhere.iterdir())


@pytest.mark.parametrize("history", ["never_matched", "superseded", "superseded_then_deferred"])
def test_relocation_cannot_claim_a_different_registration_with_the_same_basename(tmp_path, history):
    from Main_App.projects.project import Project

    source = make_source()
    source["visits"] = source["visits"][:1]
    imported = write_source(tmp_path, source)
    folder = tmp_path / "raw"
    (folder / "other").mkdir(parents=True)
    (folder / "P001.bdf").write_bytes(b"approved")
    (folder / "other/P001.bdf").write_bytes(b"unrelated")
    options = dict(decisions={"exec-1": ("matched", "P001.bdf")}, omissions={},
                   versions=[source["visits"][0]["protocol_version_id"]], hardware="biosemi")
    root = tmp_path / "projects"

    def commit(folder, current=None):
        return commit_study_review(root, imported, review_study(imported, folder, current), existing=current, **options)

    project = None
    if history != "never_matched":
        options["decisions"]["exec-1"] = ("matched", "other/P001.bdf")
        project = commit(folder)
        options["decisions"]["exec-1"] = ("matched", "P001.bdf")
    project = commit(folder, project)
    if history == "superseded_then_deferred":
        options["decisions"]["exec-1"] = ("awaiting_eeg", None)
        project = commit(folder, project)
    path = project.project_root / "project.json"
    manifest = json.loads(path.read_bytes())
    recording = next(iter(manifest["recordings"].values()))
    assert Path(recording["raw_file"]) == folder / "P001.bdf"
    recording["raw_file"] = str(folder / "other/P001.bdf")
    path.write_text(json.dumps(manifest), encoding="utf-8")
    project = Project.load(project.project_root)
    before = path.read_bytes()
    moved = folder.rename(tmp_path / "moved")
    with pytest.raises(ValueError, match="outside this Studio cohort"):
        commit(moved, project)
    assert path.read_bytes() == before


@pytest.mark.parametrize("locked", [False, True])
@pytest.mark.parametrize("restore", [False, True])
@pytest.mark.parametrize("relative", ["P002.bdf", "session/P002.bdf"])
def test_reviewed_relocation_keeps_deferred_ownership_and_locks(tmp_path, locked, restore, relative):
    from Main_App.projects.project import Project
    from Main_App.processing.processing_controller import prepare_batch_files

    source = make_source()
    source["visits"] = source["visits"][:2]
    folder = tmp_path / "original"
    (folder / relative).parent.mkdir(parents=True)
    (folder / "P001.bdf").write_bytes(b"first")
    (folder / relative).write_bytes(b"second")
    imported = write_source(tmp_path, source)
    decisions = {"exec-1": ("matched", "P001.bdf"), "exec-2": ("matched", relative)}

    def commit(folder, current=None):
        return commit_study_review(
            tmp_path / "projects", imported, review_study(imported, folder, current),
            existing=current, decisions=decisions, omissions={},
            versions=[source["visits"][0]["protocol_version_id"]], hardware="biosemi",
        )

    project = commit(folder)
    if locked:
        project.groups_locked = True
        project.groups_locked_at = "2026-01-01T00:00:00Z"
        project.save()
    decisions["exec-2"] = ("awaiting_eeg", None)
    project = commit(folder, project)
    assert len(selected_recording_ids(project.manifest)) == 1
    if restore:
        decisions["exec-2"] = ("matched", relative)
    moved = folder.rename(tmp_path / "relocated")
    project = Project.load(commit(moved, project).project_root)
    assert project.groups_locked == locked
    assert {Path(row["raw_file"]) for row in project.recordings.values()} == {
        moved / "P001.bdf", moved / relative,
    }
    assert set(prepare_batch_files(project)) == {moved / "P001.bdf"} | (
        {moved / relative} if restore else set()
    )
    assert project.manifest["tools"]["studio_cohort"]["history"][-1]["raw_folder"] == str(folder)
    if locked:
        assert project.manifest["groups_lock_fingerprint"]
        assert project.manifest["recordings_lock_fingerprint"]
        broken = deepcopy(project.manifest)
        broken["groups"]["cohort"]["label"] = "Unauthorized change"
        with pytest.raises(ValueError, match="Locked project group"):
            Project(project.project_root, broken)


@pytest.mark.parametrize("change", [
    None, "participant", "visit", "protocol", "self", "ancestor", "run", "attempt", "completed", "missing",
    "random_seed", "randomization", "planned_markers", "display", "supplemental",
])
def test_continuation_checks_known_parent_visits_before_recording_assignment(tmp_path, change):
    source = make_source()
    parent, child, other = source["visits"]
    key = "a" * 32
    parent.update(visit_id=key, execution_id=key, state="aborted", issues=["incomplete"])
    child.update(visit_id="b" * 32, execution_id="b" * 32, participant_number=parent["participant_number"],
                 participant_session_number=2, session_id=f"continuation-{key}-{'c' * 32}")
    parent["runs"][0].update(state="aborted", completion_status="interrupted", attempt_number=1)
    child["runs"][0].update(run_id=parent["runs"][0]["run_id"], attempt_number=2)
    if change == "participant":
        child["participant_number"] = "009"
    elif change == "visit":
        child["participant_session_number"] = 1
    elif change == "protocol":
        child["protocol_version_id"] = str(uuid4())
    elif change == "self":
        child["session_id"] = child["session_id"].replace(key, child["visit_id"])
    elif change == "ancestor":
        other.update(visit_id="d" * 32, execution_id="d" * 32, state="aborted", issues=["incomplete"])
        parent["session_id"] = f"continuation-{other['visit_id']}-{'e' * 32}"
    elif change == "run":
        child["runs"][0]["run_id"] = "another"
    elif change == "supplemental":
        plan = [[0, 1, "condition_start"], [40, 55, "oddball_onset"]]
        parent["runs"][0].update(planned_markers=plan, image_marker_evidence={
            "planned_markers": [[-120, 101, "fixation_lead_in"], *plan],
        })
        child["runs"][0]["planned_markers"] = plan
    elif change in ("random_seed", "randomization", "planned_markers", "display"):
        before, after = {
            "random_seed": (41, 42),
            "randomization": ({"fixation_count_seed": 16}, {"fixation_count_seed": 22}),
            "planned_markers": ([[1, 1, "condition_start"]], [[0, 1, "condition_start"]]),
            "display": ({"total_frames": 600}, {"total_frames": 720}),
        }[change]
        parent["runs"][0][change] = before
        child["runs"][0][change] = after
    elif change == "attempt":
        child["runs"][0]["attempt_number"] = 7
    elif change == "completed":
        parent["runs"][0].update(state="completed", completion_status="completed")
    elif change == "missing":
        source["visits"].remove(parent)
    review = review_study(write_source(tmp_path, source), tmp_path)
    row, = [row for row in review.rows if row.visit == child]
    if change in (None, "missing"):
        assert not row.problem
    else:
        assert row.status == "exception" and "conflicts with parent" in row.problem


@pytest.mark.parametrize("keep_parent", [True, False])
def test_competing_restarts_block_both_branches_before_matching(tmp_path, keep_parent):
    source = make_source()
    parent, child, sibling = source["visits"]
    parent.update(visit_id="a" * 32, execution_id="a" * 32, state="aborted", issues=["incomplete"])
    parent["runs"][0]["state"] = "aborted"
    for i, visit in enumerate((child, sibling), 2):
        visit.update(participant_number="001", participant_session_number=i,
                     session_id=f"continuation-{parent['visit_id']}-{str(i) * 32}")
        visit["runs"][0]["run_id"] = parent["runs"][0]["run_id"]
    if not keep_parent:
        source["visits"].remove(parent)
    review = review_study(write_source(tmp_path, source), tmp_path)
    assert all(row.status == "exception" and "multiple continuations" in row.problem for row in review.rows[-2:])


@pytest.mark.parametrize("change", [None, "seed", "plan", "boolean", "protocol", "count", "code", "image count",
                                     "receipt only", "receipt count", "receipt code", "gap", "gap seed"])
def test_retries_compare_only_retained_plans_across_a_missing_snapshot(tmp_path, change):
    source = make_source()
    first, middle, last = source["visits"]
    mapping = [{"code": 1, "label": "condition_start"}, {"code": 55, "label": "oddball_onset"}]
    for i, visit in enumerate(source["visits"], 1):
        visit.update(visit_id=str(i) * 32, execution_id=str(i) * 32,
                     participant_number="001", participant_session_number=i)
        if i > 1:
            visit["session_id"] = f"continuation-{str(i - 1) * 32}-{'a' * 32}"
        if i < 3:
            visit.update(state="aborted", issues=["interrupted"])
        run = _set_visit_grid(source, i - 1, 60, 10)
        run.update(run_id="same", state=visit["state"], code_map=deepcopy(mapping),
                   planned_event_count=len(run["planned_markers"]))
        if i == 2:
            del run["planned_markers"]
        else:
            run["random_seed"] = 47
    middle["protocol_version_id"] = None
    prior = middle["runs"][0]
    prior["code_map"] = [{"code": 55, "label": "oddball"}, mapping[0]]
    if change == "seed":
        first["runs"][0]["random_seed"] += 1
    elif change == "plan":
        first["runs"][0]["planned_markers"][-1][0] += 1
    elif change == "boolean":
        first["runs"][0]["planned_markers"][0][1] = True
    elif change == "protocol":
        first["protocol_version_id"] = str(uuid4())
    elif change == "count":
        prior["planned_event_count"] += 1
    elif change == "code":
        prior["code_map"][0]["code"] += 1
    elif change == "image count":
        prior["image_marker_evidence"] = {"planned_event_count": 61}
    elif change in ("receipt only", "receipt count", "receipt code"):
        source["visits"].remove(first)
        del last["runs"][0]["planned_event_count"], last["runs"][0]["code_map"]
        if change == "receipt count":
            prior["planned_event_count"] += 1
        elif change == "receipt code":
            prior["code_map"][0]["code"] += 1
    elif change in ("gap", "gap seed"):
        middle["runs"] = []
        first["runs"][0].update(attempt_number=1, completion_status="interrupted")
        last["runs"][0]["attempt_number"] = 3
        if change == "gap seed":
            first["runs"][0]["random_seed"] += 1
    review = review_study(write_source(tmp_path, source), tmp_path)
    row = review.rows[-1]
    if change == "receipt only":
        assert not row.problem and "code_map" not in row.visit["runs"][0]
    elif change == "gap":
        assert not row.problem and not review.rows[1].visit["runs"]
    elif change is None:
        assert not row.problem
        assert "planned_markers" not in review.rows[1].visit["runs"][0]
    else:
        assert row.status == "exception" and "conflicts with parent" in row.problem


@pytest.mark.parametrize(("first_attempt", "last_attempt", "missing", "conflict"), [
    (None, 1, False, False), (None, 3, False, True), (1, 2, False, False),
    (1, 1, False, True), (0, 1, False, True), (None, 3, True, False),
])
def test_unstarted_retry_preserves_known_attempt_history(tmp_path, first_attempt, last_attempt, missing, conflict):
    source = make_source()
    first, _, last = source["visits"]
    for i, visit in enumerate(source["visits"], 1):
        visit.update(visit_id=str(i) * 32, execution_id=str(i) * 32, participant_number="001",
                     participant_session_number=i, session_id="session-original" if i == 1
                     else f"continuation-{str(i - 1) * 32}-{'b' * 32}")
        visit["runs"][0]["run_id"] = "words"
        if i < 3:
            visit.update(state="aborted", issues=["interrupted"])
            visit["runs"][0].update(state="not_started", completion_status="not_started")
    if first_attempt is not None:
        first["runs"][0].update(state="aborted", completion_status="interrupted", attempt_number=first_attempt)
    last["runs"][0]["attempt_number"] = last_attempt
    if missing:
        source["visits"].remove(first)
    row = review_study(write_source(tmp_path, source), tmp_path).rows[-1]
    assert ("conflicts with parent" in row.problem) is conflict
    if not conflict:
        assert not row.problem


def test_cohort_stop_and_linked_restart_are_separate_from_run_markers(tmp_path):
    from Main_App.projects.studio_cohort import reviewed_visit_order

    source = make_source()
    first, second = source["visits"][:2]
    first.update(state="aborted", issues=["incomplete"])
    second.update(session_id="continuation-" + "a" * 32 + "-" + "b" * 32)
    for visit, code, label in ((first, 58, "early_stop"), (second, 59, "linked_restart")):
        visit["recording"]["effective_backend"] = "serial"
        visit["session_markers"] = [dict(code=code, label=label, status="sent", backend_name="serial",
                                         attempted_at_utc="2026-12-16T10:00:00Z")]
    raw = tmp_path / "raw"
    raw.mkdir()
    imported = write_source(tmp_path, source)
    review = review_study(imported, raw)
    assert review.rows[0].status == "exception" and not review.rows[1].problem
    assert review.rows[1].visit["session_markers"][0]["code"] == 59
    row = {"condition_start_codes": [1], "evidence_sha256": digest(second),
           "session_markers": second["session_markers"]}
    order = reviewed_visit_order({"visits": {"second": row}}, "second")
    plan = {"occurrences": [{"onset_sample": 10}]}
    restart = {"code": 59, "sample": 1}
    order.check_session_markers({**plan, "session_markers": [restart]})
    for markers in ([], [restart, restart], [dict(restart, sample=10)], [dict(restart, sample=11)],
                    [dict(restart, code=58)], [restart, {"code": 58, "sample": 12}]):
        with pytest.raises(ValueError, match="Studio restart"):
            order.check_session_markers({**plan, "session_markers": markers})
    del row["session_markers"]
    ordinary = reviewed_visit_order({"visits": {"second": row}}, "second")
    ordinary.check_session_markers(plan)
    with pytest.raises(ValueError, match="Unexpected Studio stop"):
        ordinary.check_session_markers({**plan, "session_markers": [restart]})
    second["session_markers"][0]["status"] = "error"
    with pytest.raises(ValueError, match="session marker"):
        write_source(tmp_path, source)
