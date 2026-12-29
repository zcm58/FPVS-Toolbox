"""Compare native ANT records with a single Studio run through the source CLI."""

import csv
import json
from pathlib import Path
from shutil import copyfile

import pytest

from Main_App.io.verify_ant_ttl import main
from tests.fixtures.ant_cnt import write_ant_fixture


def test_native_cnt_from_studio_playback_matches_original_run(capsys):
    """A libeep writer captured the mock parallel edges from Studio's frame-flip test."""
    run = Path(__file__).resolve().parents[1] / "fixtures" / "ant_cnt" / "studio_playback"
    assert main([str(run / "studio-native.cnt"), "--studio-run", str(run)]) == 0
    comparison = json.loads(capsys.readouterr().out)["comparison"]
    assert comparison["status"] == "ordered_marker_match"
    assert comparison["condition_id"] == "faces" and comparison["studio_configured_rate_hz"] == 512
    assert [(row["frame_index"], row["studio_code"], row["cnt_sample"]) for row in comparison["aligned_markers"]] == [
        (0, 1, 9), (40, 55, 350), (90, 55, 777),
    ]


def test_second_condition_csv_from_studio_export_keeps_its_session_indices(tmp_path, capsys):
    """Studio's shared ANT logger and run writer exported the same schedule twice."""
    fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "ant_cnt"
    source = fixtures / "studio_playback"
    spec = json.loads((source / "runspec.json").read_text(encoding="utf-8"))
    spec["run_id"] = "second"
    (tmp_path / "runspec.json").write_text(json.dumps(spec), encoding="utf-8")
    copyfile(source / "runtime_metadata.json", tmp_path / "runtime_metadata.json")
    copyfile(fixtures / "second-run-trigger_log.csv", tmp_path / "trigger_log.csv")
    assert main([str(source / "studio-native.cnt"), "--studio-run", str(tmp_path)]) == 0
    comparison = json.loads(capsys.readouterr().out)["comparison"]
    assert [(row["studio_trigger_index"], row["studio_code"], row["cnt_sample"])
            for row in comparison["aligned_markers"]] == [(3, 1, 9), (4, 55, 350), (5, 55, 777)]


@pytest.mark.parametrize("field", ["frames_per_stimulus", "total_frames"])
def test_native_cnt_requires_the_compiled_display_grid(tmp_path, field):
    source = Path(__file__).resolve().parents[1] / "fixtures" / "ant_cnt" / "studio_playback"
    spec = json.loads((source / "runspec.json").read_text(encoding="utf-8"))
    spec["display"][field] -= 1
    (tmp_path / "runspec.json").write_text(json.dumps(spec), encoding="utf-8")
    copyfile(source / "trigger_log.csv", tmp_path / "trigger_log.csv")
    assert main([str(source / "studio-native.cnt"), "--studio-run", str(tmp_path)]) == 2


def test_scene_without_target_markers_can_match_its_single_onset(tmp_path, capsys):
    path = write_ant_fixture(tmp_path / "scene.cnt", [("1", 20)])
    spec = {
        "run_id": "scene-1", "condition": {
            "condition_id": "color", "name": "Color", "total_oddball_cycles": 40, "stimulus_modality": "scene",
        },
        "scene_stream": {"target_id": "target"}, "stimulus_sequence": [],
        "trigger_events": [{"code": 1, "frame_index": 0, "label": "condition_start"}],
    }
    (tmp_path / "runspec.json").write_text(json.dumps(spec), encoding="utf-8")
    (tmp_path / "trigger_log.csv").write_text(
        "trigger_index,frame_index,time_s,code,label,backend_name,status\n"
        "0,0,0,1,condition_start,ant_mylab_ttl,sent\n", encoding="utf-8",
    )
    assert main([str(path), "--studio-run", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["comparison"]["status"] == "ordered_marker_match"


def _write_run(path, *, backend="ant_mylab_ttl", status="sent", times=(1.5, 1.7, 1.9), indices=(0, 1, 2)):
    plan = [
        {"code": 1, "label": "condition_start", "frame_index": 0},
        {"code": 55, "label": "oddball_onset", "frame_index": 12},
        {"code": 55, "label": "oddball_onset", "frame_index": 24},
    ]
    spec = {"run_id": "faces-1", "condition": {"condition_id": "faces", "name": "Faces"}, "trigger_events": plan}
    (path / "runspec.json").write_text(json.dumps(spec), encoding="utf-8")
    with (path / "trigger_log.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=("trigger_index", "code", "label", "frame_index",
                                                    "time_s", "backend_name", "status"))
        writer.writeheader()
        for index, entry in enumerate(plan):
            writer.writerow(dict(entry, trigger_index=indices[index], backend_name=backend, status=status,
                                 time_s=times[index]))


@pytest.mark.parametrize(("indices", "expected"), [
    ((147, 148, 149), 0), ((147, 149, 150), 1), ((147, 147, 148), 1),
    ((-1, 0, 1), 1),
])
def test_later_condition_keeps_session_indices_and_detects_breaks(tmp_path, capsys, indices, expected):
    path = write_ant_fixture(tmp_path / "condition-two.cnt", [("1", 20), ("55", 220), ("55", 420)])
    _write_run(tmp_path, indices=indices)
    assert main([str(path), "--studio-run", str(tmp_path)]) == expected
    comparison = json.loads(capsys.readouterr().out)["comparison"]
    if expected == 0:
        assert [row["studio_trigger_index"] for row in comparison["aligned_markers"]] == list(indices)
    else:
        assert any("trigger_index" in msg for msg in comparison["differences"])


def test_session_wide_log_cannot_substitute_for_per_condition_csv(tmp_path):
    path = write_ant_fixture(tmp_path / "condition-two.cnt", [("1", 20), ("55", 220), ("55", 420)])
    _write_run(tmp_path, indices=(147, 148, 149))
    log = tmp_path / "trigger_log.csv"
    header, *rows = log.read_text().splitlines()
    log.write_text("\n".join(["run_id," + header, *("faces-1," + row for row in rows)]))
    assert main([str(path), "--studio-run", str(tmp_path)]) == 2


def test_per_run_verification_retains_recorder_events_and_ties(tmp_path, capsys):
    events = [("1", 100), ("55", 300), ("Rs", 300), ("55", 300), ("__", 309)]
    path = write_ant_fixture(tmp_path / "faces.cnt", events)
    before = path.read_bytes()
    _write_run(tmp_path)
    assert main([str(path), "--studio-run", str(tmp_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [(e["source_code"], e["sample"]) for e in report["events"]] == events
    assert report["comparison"]["roles_by_code"] == {"1": "condition_start", "55": "oddball_onset"}
    assert report["comparison"]["condition_id"] == "faces"
    aligned = report["comparison"]["aligned_markers"]
    assert [e["source_order"] for e in aligned] == [0, 1, 3]
    assert [e["cnt_sample"] for e in aligned] == [100, 300, 300]
    assert [e["cnt_minus_studio_elapsed_ms"] for e in aligned] == pytest.approx([0, 0, -200])
    assert path.read_bytes() == before


@pytest.mark.parametrize(("codes", "backend", "status"), [
    (["1", "55"], "ant_mylab_ttl", "sent"),
    (["1", "55", "55", "99"], "ant_mylab_ttl", "sent"),
    (["55", "1", "55"], "ant_mylab_ttl", "sent"),
    (["1", "256", "55"], "ant_mylab_ttl", "sent"),
    (["1", "ODDB", "55"], "ant_mylab_ttl", "sent"),
    (["1", "55", "55"], "egi_din", "sent"),
    (["1", "55", "55"], "ant_mylab_ttl", "error"),
])
def test_comparison_identifies_incomplete_or_unmatched_evidence(tmp_path, capsys, codes, backend, status):
    path = write_ant_fixture(tmp_path / "faces.cnt", [(code, index * 16) for index, code in enumerate(codes)])
    _write_run(tmp_path, backend=backend, status=status)
    assert main([str(path), "--studio-run", str(tmp_path)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert [event["source_code"] for event in report["events"]] == codes
    assert report["comparison"]["status"] == "mismatch" and report["comparison"]["differences"]
    assert "aligned_markers" not in report["comparison"]


def test_non_ant_file_is_an_input_error(tmp_path):
    path = tmp_path / "other.cnt"
    path.write_bytes(b"Version 3.0\0" + bytes(900))
    assert main([str(path)]) == 2


def test_matching_codes_with_wrong_recorder_sample_rate_are_flagged(tmp_path, capsys):
    path = write_ant_fixture(tmp_path / "faces.cnt", [("1", 20), ("55", 220), ("55", 420)])
    _write_run(tmp_path)
    (tmp_path / "runtime_metadata.json").write_text(json.dumps({
        "recording": {"effective_backend": "ant_mylab_ttl", "ant_sampling_rate_hz": 512},
    }), encoding="utf-8")
    assert main([str(path), "--studio-run", str(tmp_path)]) == 1
    comparison = json.loads(capsys.readouterr().out)["comparison"]
    assert comparison["status"] == "mismatch"
    assert comparison["differences"] == ["Studio configured 512 Hz, but the CNT records 1000 Hz."]


@pytest.mark.parametrize("gap_source", ["seg", "embedded"])
def test_ordered_words_keep_samples_but_do_not_report_drift_across_a_gap(tmp_path, capsys, gap_source):
    events = [("1", 20), ("55", 220), ("55", 1420)]
    if gap_source == "embedded":
        events.insert(2, ("__", 1000))
    path = write_ant_fixture(tmp_path / "resumed.cnt", events)
    if gap_source == "seg":
        path.with_suffix(".seg").write_text("NumberSegments=2\n43831 60.0 1000\n")
    _write_run(tmp_path, times=(0.020, 0.220, 60.420))
    assert main([str(path), "--studio-run", str(tmp_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["timing_break_samples"] == [1000]
    comparison = report["comparison"]
    assert comparison["elapsed_time_discontinuous_from_sample"] == 1000
    assert [row["cnt_sample"] for row in comparison["aligned_markers"]] == [20, 220, 1420]
    offsets = [row["cnt_minus_studio_elapsed_ms"] for row in comparison["aligned_markers"]]
    assert offsets[:2] == pytest.approx([0, 0])
    assert offsets[2] is None


def test_timing_within_a_resumed_segment_remains_available(tmp_path, capsys):
    path = write_ant_fixture(tmp_path / "later.cnt", [("1", 1000), ("55", 1200), ("55", 1400)])
    path.with_suffix(".seg").write_text("NumberSegments=2\n43831 60.0 1000\n")
    _write_run(tmp_path)
    assert main([str(path), "--studio-run", str(tmp_path)]) == 0
    comparison = json.loads(capsys.readouterr().out)["comparison"]
    assert "elapsed_time_discontinuous_from_sample" not in comparison
    assert [row["cnt_minus_studio_elapsed_ms"] for row in comparison["aligned_markers"]] == pytest.approx([0, 0, 0])


@pytest.mark.parametrize("change", ["match", "wrong lead", "late start", "wrong base", "missing mode", "shared code"])
def test_fixation_and_every_image_compare_all_codes_but_align_on_the_stimulus(tmp_path, capsys, change):
    path = write_ant_fixture(tmp_path / "later.cnt", [("101", 20), ("1", 1000), ("21", 1200), ("55", 1405)])
    # The callback clock starts after the break. It cannot time the fixation.
    path.with_suffix(".seg").write_text("NumberSegments=2\n43831 60.0 1000\n")
    plan = [
        {"code": 101, "label": "fixation_lead_in", "frame_index": -60},
        {"code": 1, "label": "condition_start", "frame_index": 0},
        {"code": 21, "label": "base_onset", "frame_index": 12},
        {"code": 55, "label": "oddball_onset", "frame_index": 24},
    ]
    spec = {
        "run_id": "faces-1", "condition": {"condition_id": "faces", "name": "Faces", "trigger_code": 1},
        "trigger_events": plan, "marker_mode": "every_image", "pre_stream_fixation_frames": 60,
        "stimulus_sequence": [{"role": role, "on_start_frame": i * 12}
                              for i, role in enumerate(("base", "base", "oddball"))],
    }
    if change == "wrong lead":
        spec["pre_stream_fixation_frames"] = 59
    elif change == "late start":
        plan[1]["frame_index"] = 1
    elif change == "wrong base":
        spec["stimulus_sequence"][1]["role"] = "oddball"
    elif change == "missing mode":
        del spec["marker_mode"]
    elif change == "shared code":
        plan[2]["code"] = 55
    (tmp_path / "runspec.json").write_text(json.dumps(spec), encoding="utf-8")
    with (tmp_path / "trigger_log.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=(*plan[0], "trigger_index", "backend_name", "status", "time_s"))
        writer.writeheader()
        for index, entry in enumerate(plan):
            writer.writerow(dict(entry, trigger_index=index + 40, backend_name="ant_mylab_ttl", status="sent",
                                 time_s=(None, 0.1, 0.3, 0.5)[index]))
    status = main([str(path), "--studio-run", str(tmp_path)])
    if change != "match":
        assert status == 2
        return
    assert status == 0
    result = json.loads(capsys.readouterr().out)["comparison"]
    assert "elapsed_time_discontinuous_from_sample" not in result
    rows = result["aligned_markers"]
    assert [row["studio_trigger_index"] for row in rows] == [40, 41, 42, 43]
    assert rows[0]["studio_time_s"] is rows[0]["cnt_minus_studio_elapsed_ms"] is None
    assert [row["cnt_minus_studio_elapsed_ms"] for row in rows[1:]] == pytest.approx([0, 0, 5])


def test_snapshot_from_another_transport_reports_mismatch_without_ant_fields(tmp_path, capsys):
    path = write_ant_fixture(tmp_path / "faces.cnt", [("1", 20), ("55", 220), ("55", 420)])
    _write_run(tmp_path)
    (tmp_path / "runtime_metadata.json").write_text(json.dumps({
        "recording": {"effective_backend": "egi_din"},
    }), encoding="utf-8")
    assert main([str(path), "--studio-run", str(tmp_path)]) == 1
    comparison = json.loads(capsys.readouterr().out)["comparison"]
    assert comparison["differences"] == ["Studio runtime metadata identifies a different output."]


@pytest.mark.parametrize(("samples", "times", "problem"), [
    ((20, 420, 220), (1.5, 1.7, 1.9), "Recorded stimulus sample positions"),
    ((20, 220, 420), (1.5, 1.9, 1.7), "Studio trigger timestamps"),
])
def test_correct_words_with_reversed_time_cannot_match(tmp_path, capsys, samples, times, problem):
    path = write_ant_fixture(tmp_path / "faces.cnt", list(zip(("1", "55", "55"), samples, strict=True)))
    _write_run(tmp_path, times=times)
    assert main([str(path), "--studio-run", str(tmp_path)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert [event["sample"] for event in report["events"]] == list(samples)
    assert report["comparison"]["differences"][0].startswith(problem)
    assert "aligned_markers" not in report["comparison"]


@pytest.mark.parametrize("change", [
    "match", "visit", "log_clock", "short_log", "recording", "bool_time", "aborted", "partial",
])
def test_companion_summary_binds_log_and_plan_to_same_studio_run(tmp_path, capsys, change):
    path = write_ant_fixture(tmp_path / "faces.cnt", [("1", 20), ("55", 220), ("55", 420)])
    _write_run(tmp_path, times=(0, 0.2, 0.4))
    spec_path = tmp_path / "runspec.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    spec["display"] = {"total_frames": 30}
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    with (tmp_path / "trigger_log.csv").open(encoding="utf-8", newline="") as stream:
        attempts = list(csv.DictReader(stream))
    for attempt in attempts:
        for field in ("trigger_index", "frame_index", "code"):
            attempt[field] = int(attempt[field])
        attempt["time_s"] = float(attempt["time_s"])
    metadata = {"recording": {"effective_backend": "ant_mylab_ttl", "ant_sampling_rate_hz": 1000}}
    if change == "log_clock":
        attempts[-1]["time_s"] += 0.01
    if change == "bool_time":
        attempts[0]["time_s"] = False
    if change == "short_log":
        attempts.pop()
    if change == "recording":
        (tmp_path / "runtime_metadata.json").write_text(json.dumps({
            "recording": dict(metadata["recording"], parallel_port_address=0xDC00),
        }))
    (tmp_path / "run_summary.json").write_text(json.dumps({
        "run_id": "faces-2" if change == "visit" else "faces-1", "condition_id": "faces",
        "condition_name": "Faces", "trigger_log": attempts, "runtime_metadata": metadata,
        "aborted": change == "aborted", "completed_frames": 29 if change == "partial" else 30,
    }), encoding="utf-8")
    assert main([str(path), "--studio-run", str(tmp_path)]) == int(change != "match")
    result = json.loads(capsys.readouterr().out)["comparison"]
    assert result["run_summary_checked"] is True
    assert result["studio_configured_rate_hz"] == 1000
    assert ("aligned_markers" in result) == (change == "match")
    if change != "match":
        assert any("run_summary.json" in problem for problem in result["differences"])


@pytest.mark.parametrize("change", ["match", "missing", "shift", "count", "code", "cadence"])
def test_standard_markers_must_cover_the_compiled_oddballs(tmp_path, capsys, change):
    path = write_ant_fixture(tmp_path / "faces.cnt", [("1", 20), ("55", 220), ("55", 420)])
    _write_run(tmp_path)
    spec_path = tmp_path / "runspec.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    spec["condition"].update(total_oddball_cycles=2, oddball_every_n=3, total_stimuli=6)
    stimuli = [{"role": role, "on_start_frame": frame}
               for role, frame in zip(("base", "base", "oddball") * 2, (0, 6, 12, 16, 20, 24))]
    spec["stimulus_sequence"] = stimuli
    if change == "missing":
        spec["condition"].update(total_oddball_cycles=3, total_stimuli=9)
        stimuli.extend({**row, "on_start_frame": row["on_start_frame"] + 30} for row in stimuli[:3])
    if change == "shift":
        stimuli[2]["on_start_frame"] += 1
    if change == "count":
        spec["condition"]["total_oddball_cycles"] += 1
    if change == "code":
        spec["trigger_events"][-1]["code"] = 56
    if change == "cadence":
        spec["condition"]["oddball_every_n"] = 4
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    assert main([str(path), "--studio-run", str(tmp_path)]) == (0 if change == "match" else 2)
    if change != "match":
        assert not capsys.readouterr().out


@pytest.mark.parametrize("change", [
    "missing_start", "extra_start", "reverse_frames", "shared_frame", "wrong_start_code",
    "blank_identity", "extra_csv_field", "missing_csv_field", "unrepresentable_elapsed_time", "late_start",
    "duplicate_field",
])
def test_malformed_run_files_are_input_errors(tmp_path, capsys, change):
    path = write_ant_fixture(tmp_path / "faces.cnt", [("1", 20), ("55", 220), ("55", 420)])
    _write_run(tmp_path, times=(1.5, 1.7, 1e308) if change == "unrepresentable_elapsed_time" else (1.5, 1.7, 1.9))
    spec_path = tmp_path / "runspec.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    if change == "missing_start":
        spec["trigger_events"][0]["label"] = "oddball_onset"
    elif change == "late_start":
        spec["trigger_events"][0]["frame_index"] = 1
    elif change == "extra_start":
        spec["trigger_events"][1]["label"] = "condition_start"
    elif change in ("reverse_frames", "shared_frame"):
        spec["trigger_events"][2]["frame_index"] = 6 if change == "reverse_frames" else 12
    elif change == "wrong_start_code":
        spec["condition"]["trigger_code"] = 2
    elif change == "blank_identity":
        spec["condition"]["condition_id"] = ""
    elif change in ("extra_csv_field", "missing_csv_field"):
        log = tmp_path / "trigger_log.csv"
        lines = log.read_text(encoding="utf-8").splitlines()
        lines[1] = lines[1] + ",stale-field" if change == "extra_csv_field" else lines[1].rsplit(",", 1)[0]
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    if change == "duplicate_field":
        spec_path.write_text('{"trigger_events":[],' + json.dumps(spec)[1:], encoding="utf-8")
    assert main([str(path), "--studio-run", str(tmp_path)]) == 2
    assert not capsys.readouterr().out
