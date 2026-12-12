"""Independent cadence and post-filter boundary fixtures."""

from types import SimpleNamespace

import numpy as np
from openpyxl import Workbook
import pytest


def _evidence(markers, values):
    from Main_App.processing.window_diagnostics import window_diagnostics

    return window_diagnostics(
        values, channel_names=["O1", "Status", "O2"], scalp_names=["O2", "O1"],
        condition="=A", evidence={"repetition_index": 0, "retained_marker_samples": markers},
        source_hz=1200, nominal_hz=1.2,
    )


def test_trigger_drift_and_endpoint_peak_are_descriptive_only():
    # 23 intervals across 20 s. The nominal rate would require 24.
    markers = [round(i * 24000 / 23) + 7000 for i in range(24)]
    data = np.zeros((3, 5120))
    data[0, 0] = 16e-6
    data[1] = 255
    data[2, -1] = -43551e-6
    before = data.copy()
    result = _evidence(markers, data)
    assert result["observed_hz"] == pytest.approx(1.15)
    assert result["drift_cycles"] == pytest.approx(1)
    assert result["max_abs_drift_cycles"] == pytest.approx(1)
    assert result["first_channel"] == "O1"
    assert result["first_abs_uv"] == pytest.approx(16)
    assert result["last_channel"] == "O2"
    assert result["last_abs_uv"] == pytest.approx(43551)
    np.testing.assert_array_equal(before, data)


def test_return_to_nominal_preserves_intermediate_phase_offset():
    data = np.zeros((3, 12))
    row = _evidence([10000, 11125, 12000], data)
    assert row["observed_hz"] == pytest.approx(1.2)
    assert row["drift_cycles"] == pytest.approx(0)
    assert row["max_abs_drift_cycles"] == pytest.approx(0.125)
    for markers in ([10000], []):
        assert _evidence(markers, data)["observed_hz"] is None


def test_window_sheet_uses_persisted_run_identity_and_literal_labels():
    from Main_App.processing.qc_summary_export import _append_window_diagnostics

    data = np.zeros((3, 12))
    entry = {"status": "completed", "analysis_window_diagnostics": [_evidence([0, 1000], data)]}
    state = SimpleNamespace(participant_id="P1", processing_id="P1_v2")
    book = Workbook()
    _append_window_diagnostics(book, [state], {"entries": {"P1_v2": entry}})
    sheet = book["Analysis Windows"]
    assert sheet.max_row == 2 and sheet.freeze_panes == "A2"
    assert [c.value for c in sheet[2]][:4] == ["P1", "P1_v2", "=A", 1]
    assert sheet["C2"].data_type == "s"
    assert sheet["N1"].value == "Preprocessing snapshot (UTC)"
    assert sheet["N2"].value == book.properties.created.isoformat(timespec="seconds")
    assert "later" in sheet["N1"].comment.text
    book.close()
