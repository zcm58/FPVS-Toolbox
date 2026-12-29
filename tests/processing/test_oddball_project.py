"""Exercise the project index, reviewed native BDF, spawned worker and cache."""

import json
import os
from threading import Event

import mne
import numpy as np
import pytest

from Main_App.processing import preprocess
from Main_App.processing.condition_interpolation_snapshot import persist_condition_interpolation_run_snapshot
from Main_App.processing.condition_interpolation_state import SNAPSHOT_VERSION
from Main_App.processing.ledger_store import save_ledger
from Main_App.processing.oddball_recording import RecordingSelection
from Main_App.processing.oddball_waveforms import EpochOptions
from Main_App.workers import process_runner
from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events
from Main_App.processing.processing_ledger import raw_file_metadata
from Main_App.processing.roi_settings import RoiDefinition
from Main_App.projects import FrequencyProtocol, EXPECTED_CYCLES_SOURCE_MANUAL
from Tools.Oddball_Waveforms.project import inventory, prepare, source_matches, waveform_regions
from tests.processing.test_kurtosis_review_process_parity import _small_bdf
from tests.project_io.test_project_dataset_index import _workbook, _write_project


def reviewed_project(root):
    excel = _write_project(root, groups={"control": ("Controls", "Control")}, participants={"P001": "control"})
    _workbook(excel, "Faces", "Control", "P001_Faces_Results.xlsx")
    path = root / "Raw" / "Control" / "P001.bdf"
    events = _small_bdf(path)
    protocol = FrequencyProtocol.from_recurrence(
        10,
        5,
        expected_analyzed_oddball_cycles=10,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    mapping = {"Faces": 1}
    plan = plan_preflight_qc_events(
        events=events, event_map=mapping, sfreq=100, n_times=1000, first_samp=0, frequency_protocol=protocol
    )
    settings = {
        "stim_channel": "Status",
        "ref_channel1": "EXG1",
        "ref_channel2": "EXG2",
        "high_pass": 1.0,
        "low_pass": 30.0,
        "downsample_rate": 80.0,
        "max_idx_keep": 64,
        "auto_detect_removed_electrodes": False,
        "raw_signal_screening_enabled": False,
        "kurtosis_screening_enabled": False,
        "line_noise_filter_enabled": False,
        "frequency_protocol": protocol.to_manifest(),
        "_fpvs_processing_fingerprint": "fixture",
        "_fpvs_preflight_event_plans_by_file": {str(path): plan.to_payload()},
        "_fpvs_participant_id_by_file": {str(path): "P001"},
    }
    record = {"processing_id": "P001", "info": {"subject_id": "P001", "path": str(path), "group": "control"}}
    snapshot = dict(
        version=SNAPSHOT_VERSION,
        settings=settings,
        event_map=mapping,
        records=[record],
        processing_fingerprint="fixture",
        save_folder=str(excel),
    )
    persist_condition_interpolation_run_snapshot(root, snapshot)
    save_ledger(
        root,
        {
            "entries": {
                "P001": {
                    "status": "completed",
                    "processing_fingerprint": "fixture",
                    "geometry": {"retained_scalp_channels": ["Pz"]},
                    **raw_file_metadata(path),
                }
            }
        },
    )
    return path


def test_waveform_roi_cannot_hide_an_electrode_or_take_its_label():
    rois = (
        RoiDefinition("Fz", ("Fz", "Cz", "Pz")),
        RoiDefinition("oz", ("O1", "O2")),
        RoiDefinition("Pz", ("Pz",)),
        RoiDefinition("Posterior", ("Pz", "O1")),
    )
    assert waveform_regions(rois, ("Fz", "Pz")) == {
        "Fz (ROI)": ("Fz", "Cz", "Pz"), "oz (ROI)": ("O1", "O2"), "Pz": ("Pz",),
        "Posterior": ("Pz", "O1"), "Fz": ("Fz",),
    }
    with pytest.raises(ValueError, match="Rename ROI"):
        waveform_regions((*rois, RoiDefinition("Fz (roi)", ("Cz",))), ("Fz",))


def test_real_bdf_project_cold_and_warm(tmp_path):
    path = reviewed_project(tmp_path)
    cells = tuple(inventory(tmp_path).cells)
    assert cells == (("control", "P001", "", "P001", "Faces"),)
    args = (tmp_path, cells, {"Posterior": ("Pz",)}, EpochOptions(-50, 200), Event(), lambda msg: None)
    cold, _ = prepare(*args)
    assert len(cold) == 1 and cold[0].count == 9 and cold[0].evidence["observed"] == 11
    warm, missing = prepare(tmp_path, cells, {"Posterior": ("Pz",), "Absent": ("Unknown",)}, *args[3:])
    assert missing[0]["channels"] == ["Unknown"]
    np.testing.assert_array_equal(warm[0].total, cold[0].total)
    assert cold[0].evidence["preprocessed_cache_status"] == "stored"
    assert warm[0].evidence["preprocessed_cache_status"] == "hit"
    assert np.isfinite(cold[0].total).all() and np.any(cold[0].total)
    with path.open("ab") as f:
        f.write(b"x")
    with pytest.raises(ValueError, match="changed"):
        prepare(*args)


def _replay(tmp_path):
    path = reviewed_project(tmp_path)
    state = inventory(tmp_path)
    snap = state.snapshot
    selection = RecordingSelection("P001", "P001", "control", "", ("Faces",),
                                   {"Posterior": ("Pz",)}, EpochOptions(-50, 200))

    def prepare(**overrides):
        return process_runner.prepare_waveform_recording(
            tmp_path, path, {**snap["settings"], **overrides}, snap["event_map"], selection,
        )["traces"][0]

    return prepare


def test_waveform_reference_follows_the_applied_policy_on_both_paths(tmp_path):
    from Main_App.processing.onset_epochs import ACQUIRED_REFERENCE
    from Main_App.processing.pipeline_plan import default_pipeline_config

    prepare = _replay(tmp_path)
    pipeline = default_pipeline_config()
    pipeline["methods"]["initial_reference"] = ACQUIRED_REFERENCE
    for status in ("stored", "hit"):
        trace = prepare(processing_pipeline=pipeline)
        assert trace.evidence["preprocessed_cache_status"] == status
        assert trace.evidence["reference"] == []


@pytest.mark.parametrize("warm", [False, True])
def test_replay_stops_when_recording_changes_during_processing(tmp_path, monkeypatch, warm):
    prepare = _replay(tmp_path)
    if warm:
        assert prepare().evidence["preprocessed_cache_status"] == "stored"
    path = tmp_path / "Raw" / "Control" / "P001.bdf"
    owner = process_runner if warm else process_runner.backend_preprocess
    method = "_load_preprocessed_cache" if warm else "perform_preprocessing"
    operation = getattr(owner, method)

    def changed(*args, **kwargs):
        result = operation(*args, **kwargs)
        with path.open("ab") as stream:
            stream.write(b"x")
        return result

    monkeypatch.setattr(owner, method, changed)
    with pytest.raises(ValueError, match="changed during"):
        prepare()
    if not warm:
        assert not list((tmp_path / ".fpvs_cache" / "preprocessed").glob("*.json"))


def test_waveform_reuses_geometry_already_verified_by_the_cache(tmp_path, monkeypatch):
    prepare = _replay(tmp_path)

    def unexpected(*args, **kwargs):
        pytest.fail("Cache already verified geometry for this Raw")

    monkeypatch.setattr(process_runner, "_attach_processed_geometry", unexpected)
    cold = prepare()
    warm = prepare()
    assert cold.evidence["preprocessed_cache_status"] == "stored"
    assert warm.evidence["preprocessed_cache_status"] == "hit"
    np.testing.assert_array_equal(warm.total, cold.total)


@pytest.mark.parametrize("mode", ["disabled", "cold", "warm", "write_error"])
def test_replay_checks_fir_independently_of_optional_cache(monkeypatch, tmp_path, mode):
    prepare = _replay(tmp_path)
    original = prepare()
    assert original.evidence["preprocessed_cache_status"] == "stored"
    cache = tmp_path / ".fpvs_cache" / "preprocessed"
    if mode in {"cold", "write_error"}:
        next(cache.glob("*_raw.fif")).unlink()
    if mode == "write_error":
        monkeypatch.setattr(process_runner, "_store_preprocessed_cache", lambda **kwargs: "write_error")
        retry = prepare()
        assert retry.evidence["preprocessed_cache_status"] == "write_error"
        np.testing.assert_array_equal(original.total, retry.total)

    def fail(*args, **kwargs):
        raise OSError("synthetic FIR failure")

    monkeypatch.setattr(preprocess, "filter_raw_with_prepared_fir", fail)
    if mode == "warm":
        hit = prepare()
        assert hit.evidence["preprocessed_cache_status"] == "hit"
        np.testing.assert_array_equal(original.total, hit.total)
    else:
        with pytest.raises(ValueError, match="synthetic FIR failure"):
            prepare(enable_preprocessed_cache=mode != "disabled")


@pytest.mark.parametrize("problem", ["missing_receipt", "wrong_edges"])
def test_uncached_waveforms_require_both_success_and_realized_edges(monkeypatch, tmp_path, problem):
    prepare = _replay(tmp_path)
    original = preprocess.perform_preprocessing

    def damaged_preprocessing(*args, **kwargs):
        raw, count = original(*args, **kwargs)
        if problem == "missing_receipt":
            kwargs["params"].pop("_fpvs_fir_applied")
        else:
            with raw.info._unlock():
                raw.info["lowpass"] = 20.0
        return raw, count

    monkeypatch.setattr(preprocess, "perform_preprocessing", damaged_preprocessing)
    with pytest.raises(ValueError, match="FIR filtering|Applied low-pass"):
        prepare(enable_preprocessed_cache=False)


def _fail(*args, **kwargs):
    raise OSError("injected signal stage failure")


@pytest.mark.parametrize("fault", ["resample", "apply", "damaged_signal", "missing_reference"])
@pytest.mark.parametrize("cache", [True, False])
def test_waveform_admission_rejects_failures_before_reuse(tmp_path, monkeypatch, cache, fault):
    prepare = _replay(tmp_path)
    with monkeypatch.context() as patch:
        if fault == "resample":
            patch.setattr(preprocess, "resample_raw", _fail)
        elif fault == "apply":
            patch.setattr(mne.io.BaseRaw, "apply_proj", _fail)
        else:
            original = preprocess.perform_preprocessing

            def damaged(*args, **kwargs):
                raw, count = original(*args, **kwargs)
                if fault == "damaged_signal":
                    raw._data[0, 33] += 1e-4
                else:
                    kwargs["params"].pop("_fpvs_average_reference_applied", None)
                return raw, count

            patch.setattr(preprocess, "perform_preprocessing", damaged)
        with pytest.raises(ValueError, match="reference|resampl"):
            prepare(enable_preprocessed_cache=cache)
    assert not list((tmp_path / ".fpvs_cache" / "preprocessed").glob("*.json"))
    assert prepare().evidence["preprocessed_cache_status"] == "stored"


@pytest.mark.parametrize("problem", ["missing", "altered"])
def test_cache_cannot_restore_missing_or_changed_signal_proof(tmp_path, problem):
    prepare = _replay(tmp_path)
    original = prepare()
    cache = tmp_path / ".fpvs_cache" / "preprocessed"
    meta, = cache.glob("*.json")
    manifest = json.loads(meta.read_text(encoding="utf8"))
    if problem == "missing":
        manifest.pop("signal_evidence", None)
    else:
        manifest["signal_evidence"]["n_times"] += 1
    meta.write_text(json.dumps(manifest), encoding="utf8")
    refreshed = prepare()
    assert refreshed.evidence["preprocessed_cache_status"] == "stored"
    np.testing.assert_array_equal(original.total, refreshed.total)
    assert prepare().evidence["preprocessed_cache_status"] == "hit"


@pytest.mark.parametrize("issue", ["acquisition_skip", "inactive", "common_mode", "nonfinite"])
def test_unchanged_metadata_cannot_override_damaged_warm_samples(monkeypatch, tmp_path, issue):
    prepare = _replay(tmp_path)
    original = prepare()
    reader = mne.io.read_raw_fif
    injected = []

    def damaged(path, *args, **kwargs):
        raw = reader(path, *args, **kwargs)
        if str(path).endswith("_raw.fif") and "preprocessed" in str(path):
            injected.append(True)
            if issue == "acquisition_skip":
                raw.set_annotations(mne.Annotations([3.0], [1.0], ["BAD_ACQ_SKIP"]))
            elif issue == "inactive":
                raw.info["projs"][0]["active"] = False
            elif issue == "common_mode":
                raw._data[0, -1] += 1e-5
            else:
                raw._data[0, 0] = np.nan
        return raw

    with monkeypatch.context() as patch:
        patch.setattr(mne.io, "read_raw_fif", damaged)
        regenerated = prepare()
    assert injected == [True]
    assert regenerated.evidence["preprocessed_cache_status"] == "stored"
    assert prepare().evidence["preprocessed_cache_status"] == "hit"
    np.testing.assert_array_equal(original.total, regenerated.total)


def test_same_size_bdf_rewrite_with_restored_mtime_blocks_waveform_replay(tmp_path):
    path = reviewed_project(tmp_path)
    record = next(iter(inventory(tmp_path).cells.values()))
    assert source_matches(record) == path
    before = path.stat()
    original = bytearray(path.read_bytes())
    original[-1] ^= 1
    path.write_bytes(original)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ValueError, match="changed"):
        source_matches(record)


@pytest.mark.parametrize("mismatch", ["missing", "elsewhere", "wrong_label", "listed_missing", "changed_trigger", "extra"])
def test_ready_cell_must_match_current_path_before_review_or_waveform(tmp_path, mismatch):
    from types import SimpleNamespace
    from Main_App.processing.harmonic_selection_qc import resolve_processing_harmonic_selection_inputs
    from Main_App.processing.processing_ledger import load_ledger
    from tests.processing.test_roi_final_release import _cell, _outcomes

    reviewed_project(tmp_path)
    excel = tmp_path / "1 - Excel Data Files"
    faces = excel / "Faces" / "Control" / "P001_Faces_Results.xlsx"
    other = _workbook(excel, "01", "Control", "P001_01_Results.xlsx")
    ledger = load_ledger(tmp_path)
    cells = [_cell(faces, recording="P001", participant="P001")]
    if mismatch != "extra":
        cells.append(_cell(other, recording="P001", participant="P001", condition="1" if mismatch == "wrong_label" else "01"))
    ledger["recording_condition_outcomes"] = _outcomes(*cells).to_payload()
    if mismatch == "listed_missing":
        ledger["entries"]["P001"]["missing_condition_labels"] = ["01"]
    elif mismatch == "changed_trigger":
        manifest = tmp_path / "project.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["event_map"] = {"Faces": 1, "01": 12}
        manifest.write_text(json.dumps(data), encoding="utf-8")
    save_ledger(tmp_path, ledger)
    if mismatch == "missing":
        other.unlink()
    elif mismatch == "elsewhere":
        other.rename(other.parent.parent / other.name)

    with pytest.raises(ValueError, match="P001/0?1"):
        inventory(tmp_path)
    with pytest.raises(ValueError, match="P001/0?1"):
        resolve_processing_harmonic_selection_inputs(SimpleNamespace(project_root=tmp_path))


def test_waveform_rejects_unaccounted_condition_even_if_another_is_present(tmp_path, monkeypatch):
    from unittest.mock import MagicMock
    from Tools.Oddball_Waveforms import project

    reviewed_project(tmp_path)
    _workbook(tmp_path / "1 - Excel Data Files", "01", "Control", "P001_01_Results.xlsx")
    selected = tuple(inventory(tmp_path).cells)
    pool = MagicMock()
    result = {"traces": [], "omitted": [
        {"condition": "01", "recording": "P001", "run": "2:1", "reason": "excluded occurrence"},
    ]}
    pool.return_value.__enter__.return_value.submit.return_value.result.return_value = result
    monkeypatch.setattr(project, "ProcessPoolExecutor", pool)
    args = (tmp_path, selected, {"Posterior": ("Pz",)}, EpochOptions(-50, 200), Event(), lambda msg: None)
    with pytest.raises(ValueError, match="Faces"):
        prepare(*args)
    result["omitted"].append({
        "condition": "Faces", "recording": "P001", "run": "1:1", "reason": "excluded occurrence",
    })
    assert prepare(*args) == ([], result["omitted"])
