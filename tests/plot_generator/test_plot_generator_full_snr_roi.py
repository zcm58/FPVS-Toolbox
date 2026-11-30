import importlib.util
import pytest
from tests import repo_root

if importlib.util.find_spec("matplotlib") is None:
    pytest.skip("matplotlib not available", allow_module_level=True)

import pandas as pd

from Main_App.processing.roi_settings import ALL_ROIS_OPTION
from Tools.Plot_Generator import full_snr_reader


def _import_module():
    path = repo_root() / "src" / "Tools" / "Plot_Generator" / "plot_generator.py"
    spec = importlib.util.spec_from_file_location("plot_generator", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("duplicate", ["electrode", "frequency"])
def test_duplicate_fullsnr_coordinates_block_roi_plot(tmp_path, duplicate):
    cond_dir = tmp_path / "Cond"
    cond_dir.mkdir()
    frame = pd.DataFrame({
        "Electrode": ["Cz", "Pz", " cz " if duplicate == "electrode" else "Fz"],
        "1_Hz": [1, 3, 1],
        "1.0_Hz" if duplicate == "frequency" else "2_Hz": [2, 4, 2],
    })
    frame.to_excel(cond_dir / "sub1.xlsx", sheet_name="FullSNR", index=False)
    worker = _import_module()._Worker(
        folder=str(tmp_path), condition="Cond", roi_map={"All": ["Cz", "Pz"]},
        selected_roi="All", title="t", xlabel="x", ylabel="y", x_min=0.0,
        x_max=3.0, y_min=0, y_max=5, out_dir=str(tmp_path), spectral_qc_enabled=False,
    )
    with pytest.raises(RuntimeError, match=rf"sub1.xlsx.*duplicate {duplicate}"):
        worker._run()
    assert not list(tmp_path.glob("*.png"))


def test_full_snr_roi_averaging(tmp_path, monkeypatch):
    module = _import_module()

    cond_dir = tmp_path / "Cond"
    cond_dir.mkdir()

    df1 = pd.DataFrame(
        {
            "Electrode": ["Cz", "Pz"],
            "1.0000_Hz": [1, 3],
            "1.0001_Hz": [2, 4],
            "2.0000_Hz": [4, 6],
            "2.0001_Hz": [5, 7],
        }
    )
    df2 = pd.DataFrame(
        {
            "Electrode": ["Cz", "Pz"],
            "1.0000_Hz": [5, 7],
            "1.0001_Hz": [6, 8],
            "2.0000_Hz": [7, 9],
            "2.0001_Hz": [8, 10],
        }
    )
    with pd.ExcelWriter(cond_dir / "sub1.xlsx") as writer:
        df1.to_excel(writer, sheet_name="FullSNR", index=False)
    with pd.ExcelWriter(cond_dir / "sub2.xlsx") as writer:
        df2.to_excel(writer, sheet_name="FullSNR", index=False)

    captured = {}

    def dummy_plot(self, freqs, roi_data):
        captured["freqs"] = freqs
        captured["roi_data"] = roi_data

    monkeypatch.setattr(module._Worker, "_plot", dummy_plot)
    monkeypatch.setattr(module._Worker, "_emit", lambda *a, **k: None)

    worker = module._Worker(
        folder=str(tmp_path),
        condition="Cond",
        roi_map={"All": ["Cz", "Pz"]},
        selected_roi="All",
        title="t",
        xlabel="x",
        ylabel="y",
        x_min=0.0,
        x_max=2.0,
        y_min=-1.0,
        y_max=1.0,
        out_dir=str(tmp_path),
    )

    worker._run()

    freqs = captured["freqs"]
    data = captured["roi_data"]["All"]

    assert freqs == [1.0, 1.0001, 2.0, 2.0001]
    assert data == [4.0, 5.0, 6.5, 7.5]


def test_full_snr_skips_workbook_with_mismatched_frequency_grid(
    tmp_path,
    monkeypatch,
):
    module = _import_module()
    cond_dir = tmp_path / "Cond"
    cond_dir.mkdir()
    for filename, columns in (
        (
            "P01_Cond_Results.xlsx",
            {"1.0000_Hz": [2.0], "2.0000_Hz": [4.0]},
        ),
        (
            "P02_Cond_Results.xlsx",
            {"1.0000_Hz": [20.0], "3.0000_Hz": [40.0]},
        ),
    ):
        with pd.ExcelWriter(cond_dir / filename) as writer:
            pd.DataFrame(
                {"Electrode": ["Cz"], **columns}
            ).to_excel(writer, sheet_name="FullSNR", index=False)

    captured = {}
    messages = []
    monkeypatch.setattr(
        module._Worker,
        "_plot",
        lambda self, freqs, roi_data: captured.update(
            {"freqs": freqs, "roi_data": roi_data}
        ),
    )
    monkeypatch.setattr(
        module._Worker,
        "_emit",
        lambda self, message, *_args: messages.append(message),
    )
    worker = module._Worker(
        folder=str(tmp_path),
        condition="Cond",
        roi_map={"Central": ["Cz"]},
        selected_roi="Central",
        title="t",
        xlabel="x",
        ylabel="y",
        x_min=1.0,
        x_max=3.0,
        y_min=0.0,
        y_max=50.0,
        out_dir=str(tmp_path),
        spectral_qc_enabled=False,
    )

    worker._run()

    assert captured == {
        "freqs": [1.0, 2.0],
        "roi_data": {"Central": [2.0, 4.0]},
    }
    assert worker.failed_items == [
        {
            "item": "P02_Cond_Results.xlsx",
            "error": "FullSNR frequency grid mismatch",
        }
    ]
    assert any(
        "FullSNR frequency grid does not match" in message
        for message in messages
    )


def test_condition_overlay_plots_matching_frequency_grids(tmp_path, monkeypatch):
    module = _import_module()
    captured = {}

    monkeypatch.setattr(
        module._Worker,
        "_list_excel_files",
        lambda self, condition: [tmp_path / f"{condition}.xlsx"],
    )
    monkeypatch.setattr(
        module._Worker,
        "_collect_data",
        lambda self, condition, **_kwargs: (
            [1.0, 2.0],
            {
                "P01" if condition == "Condition A" else "P02": {
                    "Central": [1.0, 2.0]
                }
            },
        ),
    )
    monkeypatch.setattr(
        module._Worker,
        "_aggregate_roi_data",
        lambda self, data: {
            "Central": [1.0, 2.0]
            if "P01" in data
            else [3.0, 4.0]
        },
    )
    monkeypatch.setattr(
        module._Worker,
        "_plot_overlay",
        lambda self, freqs, avg_a, avg_b: captured.update(
            {"freqs": freqs, "avg_a": avg_a, "avg_b": avg_b}
        ),
    )
    monkeypatch.setattr(module._Worker, "_emit", lambda *args, **kwargs: None)

    worker = module._Worker(
        folder=str(tmp_path),
        condition="Condition A",
        condition_b="Condition B",
        overlay=True,
        roi_map={"Central": ["Cz"]},
        selected_roi="Central",
        title="t",
        xlabel="x",
        ylabel="y",
        x_min=1.0,
        x_max=2.0,
        y_min=0.0,
        y_max=5.0,
        out_dir=str(tmp_path),
        spectral_qc_enabled=False,
    )

    worker._run()

    assert captured == {
        "freqs": [1.0, 2.0],
        "avg_a": {"Central": [1.0, 2.0]},
        "avg_b": {"Central": [3.0, 4.0]},
    }
    assert worker.failed_items == []


@pytest.mark.parametrize("grid_b", ([1.0, 2.0001], [1.0]))
def test_condition_overlay_rejects_mismatched_frequency_grids(
    tmp_path,
    monkeypatch,
    grid_b,
):
    module = _import_module()
    messages = []

    monkeypatch.setattr(
        module._Worker,
        "_list_excel_files",
        lambda self, condition: [tmp_path / f"{condition}.xlsx"],
    )

    def fake_collect(self, condition, **_kwargs):
        grid = [1.0, 2.0] if condition == "Condition A" else grid_b
        return grid, {"condition": condition}

    monkeypatch.setattr(module._Worker, "_collect_data", fake_collect)
    monkeypatch.setattr(
        module._Worker,
        "_aggregate_roi_data",
        lambda *args, **kwargs: pytest.fail(
            "mismatched condition grids must block before aggregation"
        ),
    )
    monkeypatch.setattr(
        module._Worker,
        "_plot_overlay",
        lambda *args, **kwargs: pytest.fail(
            "mismatched condition grids must not be plotted"
        ),
    )
    monkeypatch.setattr(
        module._Worker,
        "_emit",
        lambda self, message, *_args: messages.append(message),
    )
    worker = module._Worker(
        folder=str(tmp_path),
        condition="Condition A",
        condition_b="Condition B",
        overlay=True,
        roi_map={"Central": ["Cz"]},
        selected_roi="Central",
        title="t",
        xlabel="x",
        ylabel="y",
        x_min=1.0,
        x_max=2.0,
        y_min=0.0,
        y_max=5.0,
        out_dir=str(tmp_path),
        spectral_qc_enabled=False,
    )

    worker._run()

    assert worker.failed_items == [
        {
            "item": "Condition A vs Condition B",
            "error": "Condition overlay FullSNR frequency grid mismatch",
        }
    ]
    assert any(
        "the two conditions use different FullSNR frequency grids" in message
        for message in messages
    )


def test_excel_discovery_ignores_sidecar_and_temp_workbooks(tmp_path, monkeypatch):
    module = _import_module()

    cond_dir = tmp_path / "Cond"
    cond_dir.mkdir()

    df = pd.DataFrame(
        {
            "Electrode": ["Cz"],
            "1.0000_Hz": [2.0],
            "2.0000_Hz": [4.0],
        }
    )
    with pd.ExcelWriter(cond_dir / "SCP10_Cond_Results.xlsx") as writer:
        df.to_excel(writer, sheet_name="FullSNR", index=False)
    (cond_dir / "._SCP10_Cond_Results.xlsx").write_text("AppleDouble metadata")
    (cond_dir / "~$SCP10_Cond_Results.xlsx").write_text("Office temp lock")

    captured = {}
    messages = []

    def dummy_plot(self, freqs, roi_data):
        captured["freqs"] = freqs
        captured["roi_data"] = roi_data

    monkeypatch.setattr(module._Worker, "_plot", dummy_plot)
    monkeypatch.setattr(
        module._Worker,
        "_emit",
        lambda self, msg, *args: messages.append(msg),
    )

    worker = module._Worker(
        folder=str(tmp_path),
        condition="Cond",
        roi_map={"Central": ["Cz"]},
        selected_roi="Central",
        title="t",
        xlabel="x",
        ylabel="y",
        x_min=1.0,
        x_max=2.0,
        y_min=0.0,
        y_max=5.0,
        out_dir=str(tmp_path),
    )

    assert [path.name for path in worker._list_excel_files("Cond")] == [
        "SCP10_Cond_Results.xlsx"
    ]

    worker._run()

    assert "Found 1 Excel files in " + str(cond_dir) in messages
    assert captured["freqs"] == [1.0, 2.0]
    assert captured["roi_data"] == {"Central": [2.0, 4.0]}
    assert worker.failed_items == []


def test_unmanaged_index_preserves_legacy_full_stem_participant(tmp_path, monkeypatch):
    module = _import_module()
    cond_dir = tmp_path / "Cond"
    cond_dir.mkdir()
    frame = pd.DataFrame(
        {
            "Electrode": ["Cz"],
            "1.0000_Hz": [2.0],
            "2.0000_Hz": [4.0],
        }
    )
    with pd.ExcelWriter(cond_dir / "control group.xlsx") as writer:
        frame.to_excel(writer, sheet_name="FullSNR", index=False)

    captured = {}
    monkeypatch.setattr(module._Worker, "_emit", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        module._Worker,
        "_plot",
        lambda self, freqs, roi_data: captured.update(
            {"freqs": freqs, "roi_data": roi_data}
        ),
    )
    worker = module._Worker(
        folder=str(tmp_path),
        condition="Cond",
        roi_map={"Central": ["Cz"]},
        selected_roi="Central",
        title="t",
        xlabel="x",
        ylabel="y",
        x_min=1.0,
        x_max=2.0,
        y_min=0.0,
        y_max=5.0,
        out_dir=str(tmp_path / "plots"),
    )

    worker._run()

    assert captured == {
        "freqs": [1.0, 2.0],
        "roi_data": {"Central": [2.0, 4.0]},
    }


def test_full_snr_all_roi_and_group_aggregation(tmp_path, monkeypatch):
    module = _import_module()

    cond_dir = tmp_path / "Cond"
    cond_dir.mkdir()

    def write_subject(name, rows):
        df = pd.DataFrame(
            rows,
            columns=["Electrode", "0.5000_Hz", "1.0000_Hz", "2.0000_Hz", "3.0000_Hz"],
        )
        with pd.ExcelWriter(cond_dir / name) as writer:
            df.to_excel(writer, sheet_name="FullSNR", index=False)

    write_subject(
        "P01_Cond_Results.xlsx",
        [
            ("cz", 1, 10, 20, 2),
            ("Pz", 1, 30, 40, 2),
            ("Oz", 1, 50, 60, 2),
            ("O1", 1, 70, 80, 2),
            ("Fz", 1, 900, 900, 2),
        ],
    )
    write_subject(
        "P02_Cond_Results.xlsx",
        [
            ("Cz", 1, 20, 30, 2),
            ("Pz", 1, 40, 50, 2),
            ("OZ", 1, 60, 70, 2),
            ("O1", 1, 80, 90, 2),
        ],
    )
    write_subject(
        "P03_Cond_Results.xlsx",
        [
            ("Cz", 1, 100, 200, 2),
            ("Pz", 1, 300, 400, 2),
            ("Oz", 1, 500, 600, 2),
            ("O1", 1, 700, 800, 2),
        ],
    )

    captured = {}

    def dummy_plot(self, freqs, roi_data, group_curves=None):
        captured["freqs"] = freqs
        captured["roi_data"] = roi_data
        captured["group_curves"] = group_curves or {}

    monkeypatch.setattr(module._Worker, "_plot", dummy_plot)
    monkeypatch.setattr(module._Worker, "_emit", lambda *a, **k: None)

    worker = module._Worker(
        folder=str(tmp_path),
        condition="Cond",
        roi_map={
            "Central": ["Cz", "Pz"],
            "Posterior": ["Oz", "O1"],
        },
        selected_roi=ALL_ROIS_OPTION,
        title="t",
        xlabel="x",
        ylabel="y",
        x_min=1.0,
        x_max=2.0,
        y_min=0.0,
        y_max=900.0,
        out_dir=str(tmp_path),
        subject_groups={
            "P01": "Group A",
            "P02": "Group A",
            "P03": "Group B",
        },
        selected_groups=["Group A", "Group B"],
        enable_group_overlay=True,
        multi_group_mode=True,
    )

    worker._run()

    assert captured["freqs"] == [1.0, 2.0]
    assert captured["roi_data"] == {
        "Central": pytest.approx([250 / 3, 370 / 3]),
        "Posterior": pytest.approx([730 / 3, 850 / 3]),
    }
    assert captured["group_curves"] == {
        "Group A": {
            "Central": pytest.approx([25.0, 35.0]),
            "Posterior": pytest.approx([65.0, 75.0]),
        },
        "Group B": {
            "Central": pytest.approx([200.0, 300.0]),
            "Posterior": pytest.approx([600.0, 700.0]),
        },
    }


def test_full_snr_uses_direct_sheet_read(tmp_path, monkeypatch):
    module = _import_module()

    cond_dir = tmp_path / "Cond"
    cond_dir.mkdir()
    df = pd.DataFrame(
        {
            "Electrode": ["Cz", "Pz"],
            "0.5000_Hz": [100, 100],
            "1.0000_Hz": [1, 3],
            "2.0000_Hz": [5, 7],
            "3.0000_Hz": [100, 100],
        }
    )
    with pd.ExcelWriter(cond_dir / "P01_Cond_Results.xlsx") as writer:
        df.to_excel(writer, sheet_name="FullSNR", index=False)

    def fail_pandas_excel(*args, **kwargs):
        raise AssertionError("FullSNR fast path should not use Pandas Excel readers")

    monkeypatch.setattr(full_snr_reader.pd, "read_excel", fail_pandas_excel)
    monkeypatch.setattr(full_snr_reader.pd, "ExcelFile", fail_pandas_excel)
    monkeypatch.setattr(module._Worker, "_emit", lambda *a, **k: None)

    captured = {}

    def dummy_plot(self, freqs, roi_data):
        captured["freqs"] = freqs
        captured["roi_data"] = roi_data

    monkeypatch.setattr(module._Worker, "_plot", dummy_plot)

    worker = module._Worker(
        folder=str(tmp_path),
        condition="Cond",
        roi_map={"All": ["Cz", "Pz"]},
        selected_roi="All",
        title="t",
        xlabel="x",
        ylabel="y",
        x_min=1.0,
        x_max=2.0,
        y_min=0.0,
        y_max=10.0,
        out_dir=str(tmp_path),
    )

    worker._run()

    assert captured["freqs"] == [1.0, 2.0]
    assert captured["roi_data"] == {"All": [2.0, 6.0]}


def test_full_snr_direct_read_filters_to_selected_roi_electrodes(tmp_path):
    excel_path = tmp_path / "P01_Cond_Results.xlsx"
    df = pd.DataFrame(
        {
            "Electrode": ["Cz", "Fz", "Pz"],
            "0.5000_Hz": [100.0, 100.0, 100.0],
            "1.0000_Hz": [1.0, 900.0, 3.0],
            "2.0000_Hz": [5.0, 900.0, 7.0],
            "3.0000_Hz": [100.0, 100.0, 100.0],
        }
    )
    with pd.ExcelWriter(excel_path) as writer:
        df.to_excel(writer, sheet_name="FullSNR", index=False)

    timing_details = {}

    filtered, ordered_freqs, ordered_cols = full_snr_reader._read_full_snr_sheet_read_only(
        excel_path,
        x_min=1.0,
        x_max=2.0,
        timing_details=timing_details,
        included_electrodes_upper={"CZ", "PZ"},
    )

    assert ordered_freqs == [1.0, 2.0]
    assert ordered_cols == ["1.0000_Hz", "2.0000_Hz"]
    assert filtered.to_dict("list") == {
        "Electrode": ["Cz", "Pz"],
        "1.0000_Hz": [1.0, 3.0],
        "2.0000_Hz": [5.0, 7.0],
    }
    assert set(timing_details) == {
        "fullsnr_workbook_open",
        "fullsnr_shared_strings",
        "fullsnr_header_scan",
        "fullsnr_row_stream",
        "fullsnr_dataframe_build",
    }
