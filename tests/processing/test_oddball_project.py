"""Exercise the project index, reviewed native BDF, spawned worker and cache."""

from threading import Event

import numpy as np
import pytest

from Main_App.processing.condition_interpolation_snapshot import persist_condition_interpolation_run_snapshot
from Main_App.processing.condition_interpolation_state import SNAPSHOT_VERSION
from Main_App.processing.ledger_store import save_ledger
from Main_App.processing.oddball_waveforms import EpochOptions
from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events
from Main_App.processing.processing_ledger import raw_file_metadata
from Main_App.projects import FrequencyProtocol, EXPECTED_CYCLES_SOURCE_MANUAL
from Tools.Oddball_Waveforms.project import inventory, prepare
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
