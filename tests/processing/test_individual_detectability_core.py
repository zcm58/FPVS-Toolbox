from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from Tools.Individual_Detectability import export_run, participants
from Tools.Individual_Detectability.core import (
    ConditionInfo,
    DetectabilitySettings,
    ELECTRODE_COL,
    build_fullfft_harmonic_plan,
    discover_conditions,
    electrode_summed_z_from_fullfft_frame,
    _plot_topomap_compat,
    parse_participant_id,
    roi_summed_z_from_fullfft_frame,
    sanitize_filename_stem,
    summed_harmonic_z_from_bin_amplitudes,
)
from Tools.Individual_Detectability.worker import (
    IndividualDetectabilityWorker,
    RunRequest,
)
from Tools.Stats.analysis.canonical_harmonics import (
    CANONICAL_HARMONIC_SOURCE,
    CUSTOM_HARMONIC_SOURCE,
    SharedHarmonicSelection,
)


def test_pool_interruption_retries_only_uncollected_participants(tmp_path, monkeypatch) -> None:
    import concurrent.futures

    import numpy as np
    from matplotlib.figure import Figure

    from Tools.Individual_Detectability import core

    class InterruptedPool:
        def __init__(self, max_workers):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def submit(self, fn, path, pid, *args):
            future = concurrent.futures.Future()
            if pid == "P1":
                future.set_result(core._ParticipantResult(pid, True, z_topo=np.ones(64)))
            else:
                future.set_exception(RuntimeError("worker interrupted"))
            return future

    retried = []

    def process_one(path, pid, *args):
        retried.append(pid)
        return core._ParticipantResult(pid, True, z_topo=np.ones(64))

    from openpyxl import Workbook

    files = [tmp_path / f"{pid}_Faces_Results.xlsx" for pid in ("P1", "P2")]
    for path in files:
        Workbook().save(path)
    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", InterruptedPool)
    monkeypatch.setattr(concurrent.futures, "as_completed", iter)
    monkeypatch.setattr(participants, "_process_one_participant", process_one)
    monkeypatch.setattr(core, "_get_montage_info", lambda: (None, []))
    monkeypatch.setattr(core, "_plot_topomap_compat", lambda *args, **kwargs: None)
    monkeypatch.setattr(Figure, "savefig", lambda *args, **kwargs: None)
    counts = core.generate_condition_figure(
        ConditionInfo("Faces", tmp_path, files), tmp_path / "out", "Faces", set(),
        DetectabilitySettings(grid_ncols=2), False, lambda _message: None,
    )
    assert counts == (2, 2)
    assert retried == ["P2"]


def test_damaged_projectless_workbook_is_reported_alongside_a_valid_figure(tmp_path, monkeypatch) -> None:
    import numpy as np
    from openpyxl import Workbook

    from Tools.Individual_Detectability import core

    broken = tmp_path / "P7_Condition_Results.xlsx"
    broken.write_bytes(b"incomplete workbook")
    healthy = tmp_path / "P8_Condition_Results.xlsx"
    Workbook().save(healthy)
    settings = DetectabilitySettings(grid_ncols=1)
    cache = core._cache_path_for(healthy, settings, tmp_path / core._CACHE_DIRNAME)
    core._save_cache_npz(
        cache, pid="P8", n_sig=0, z_topo=np.full(64, settings.z_threshold), snr_x=None, snr_y=None,
    )
    monkeypatch.setattr(core, "FIG_DPI", 75)
    messages = []
    count = core.generate_condition_figure(
        ConditionInfo("Condition", tmp_path, [broken, healthy]), tmp_path / "out", "grid", set(),
        settings, True, messages.append,
    )
    assert count == (1, 2)
    assert any(broken.name in message for message in messages)
    assert (tmp_path / "out" / "grid.pdf").read_bytes().startswith(b"%PDF")
    assert (tmp_path / "out" / "grid.png").read_bytes().startswith(b"\x89PNG")


def test_empty_detectability_export_preserves_other_tools_plot_backend(tmp_path) -> None:
    import matplotlib as mpl
    import matplotlib.pyplot as plt

    original_backend = mpl.get_backend()
    try:
        mpl.use("svg")
        figure = plt.figure()
        request = RunRequest(
            input_root=tmp_path, output_root=tmp_path / "out", project_root=None,
            conditions=[], output_stems={}, excluded_participants=set(), settings=DetectabilitySettings(),
        )
        def discard(_message):
            pass

        assert export_run.run_detectability_export(request, log=discard, status=discard, progress=discard) is None
        assert mpl.get_backend().lower() == "svg"
        assert plt.fignum_exists(figure.number)
    finally:
        plt.close(figure)
        mpl.use(original_backend)


def test_short_snr_half_window_labels_show_actual_frequencies(tmp_path, monkeypatch) -> None:
    import numpy as np
    from matplotlib.figure import Figure
    from openpyxl import Workbook

    from Tools.Individual_Detectability import core

    path = tmp_path / "P9_Reward_Results.xlsx"
    Workbook().save(path)
    settings = DetectabilitySettings(grid_ncols=1, half_window_hz=0.025)
    ticks = np.array([-0.025, 0.0, 0.025])
    cache = core._cache_path_for(path, settings, tmp_path / core._CACHE_DIRNAME)
    core._save_cache_npz(
        cache, pid="P9", n_sig=1, z_topo=np.linspace(1.64, 2, 64),
        snr_x=ticks, snr_y=np.array([0.9, 1.6, 1.1]),
    )
    rendered = []

    def read_tick_labels(figure, *args, **kwargs):
        rendered.extend(label.get_text() for label in figure.axes[1].get_xticklabels())

    monkeypatch.setattr(Figure, "savefig", read_tick_labels)
    assert core.generate_condition_figure(
        ConditionInfo("Reward", tmp_path, [path]), tmp_path / "out", "grid", set(),
        settings, False, lambda _message: None,
    ) == (1, 1)
    assert [float(value) for value in rendered] == list(ticks)


def test_parse_participant_id_scp_variants() -> None:
    assert parse_participant_id("SCP7_condition_Results.xlsx") == "P7"
    assert parse_participant_id("SCP07_condition_Results.xlsx") == "P7"


def test_parse_participant_id_p_variants() -> None:
    assert parse_participant_id("P1_Angry Neutral_Results.xlsx") == "P1"
    assert parse_participant_id("P11_Angry Neutral_Results.xlsx") == "P11"


def test_parse_participant_id_detects_with_underscores() -> None:
    assert parse_participant_id("P1_Angry_Neutral_Results") == "P1"
    assert parse_participant_id("p001_Happy_Neutral_Results") == "P1"


def test_discover_conditions_with_subfolders(tmp_path: Path) -> None:
    cond_a = tmp_path / "CondA"
    cond_b = tmp_path / "CondB"
    cond_a.mkdir()
    cond_b.mkdir()
    (cond_a / "a.xlsx").write_text("data")
    (cond_a / "._sidecar.xlsx").write_text("AppleDouble metadata")
    (cond_b / "b.xlsx").write_text("data")

    conditions = discover_conditions(tmp_path)
    names = [c.name for c in conditions]
    assert names == ["CondA", "CondB"]
    assert all(c.files for c in conditions)
    assert [file.name for file in conditions[0].files] == ["a.xlsx"]


def test_discover_conditions_single_root(tmp_path: Path) -> None:
    (tmp_path / "root.xlsx").write_text("data")
    conditions = discover_conditions(tmp_path)
    assert len(conditions) == 1
    assert conditions[0].path == tmp_path


def test_discover_conditions_includes_native_and_suppresses_only_legacy_sibling(tmp_path: Path) -> None:
    condition = tmp_path / "Faces"
    condition.mkdir()
    native = condition / "P1_Faces_Results.fpvs"
    native.write_text("native input")
    native.with_suffix(".xlsx").write_text("historical sibling")
    arbitrary = condition / "arbitrary.xlsx"
    arbitrary.write_text("existing unmanaged input")
    (condition / "._P1_Faces_Results.fpvs").write_text("sidecar")

    assert discover_conditions(tmp_path) == [
        ConditionInfo(name="Faces", path=condition, files=sorted([native, arbitrary])),
    ]


def test_missingness_across_conditions_keeps_union_of_participants(tmp_path: Path) -> None:
    excel_root = tmp_path / "1 - Excel Data Files"
    cond_a = excel_root / "AngryNeutral"
    cond_b = excel_root / "HappyNeutral"
    cond_a.mkdir(parents=True)
    cond_b.mkdir(parents=True)
    (cond_a / "P1_Angry Neutral_Results.xlsx").write_text("data")
    (cond_a / "P11_Angry Neutral_Results.xlsx").write_text("data")
    (cond_b / "P11_Happy Neutral_Results.xlsx").write_text("data")

    conditions = discover_conditions(excel_root)
    participants = {
        pid
        for condition in conditions
        for file in condition.files
        for pid in [parse_participant_id(file.stem)]
        if pid is not None
    }

    assert participants == {"P1", "P11"}


def test_topomap_wrapper_saves_pdf(tmp_path: Path) -> None:
    import pytest

    np = pytest.importorskip("numpy")
    mne = pytest.importorskip("mne")
    matplotlib = pytest.importorskip("matplotlib")

    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt

    montage = mne.channels.make_standard_montage("biosemi64")
    electrodes = montage.ch_names
    info = mne.create_info(electrodes, sfreq=1.0, ch_types="eeg")
    info.set_montage(montage)
    z_threshold = 1.64
    z_values = np.full(len(electrodes), z_threshold)
    z_values[0] = z_threshold + 0.9
    z_values[10] = z_threshold + 0.4

    fig, ax = plt.subplots(figsize=(2.4, 2.2))
    _plot_topomap_compat(
        z_values,
        info,
        ax,
        "RdBu_r",
        z_threshold,
        float(z_values.max()),
    )
    output = tmp_path / "compat_topomap.pdf"
    fig.savefig(output, format="pdf", dpi=600)
    plt.close(fig)

    assert output.exists()
    assert output.read_bytes().startswith(b"%PDF")
    assert output.stat().st_size > 100


def test_worker_forces_png_export_with_pdf(tmp_path: Path, monkeypatch) -> None:
    condition = ConditionInfo(
        name="CondA",
        path=tmp_path / "CondA",
        files=[tmp_path / "CondA" / "P1_CondA_Results.xlsx"],
    )
    request = RunRequest(
        input_root=tmp_path,
        output_root=tmp_path / "out",
        project_root=None,
        conditions=[condition],
        output_stems={"CondA": "cond_a_grid"},
        excluded_participants=set(),
        settings=DetectabilitySettings(
            harmonic_source=CUSTOM_HARMONIC_SOURCE,
            oddball_harmonics_hz=[1.2, 2.4],
        ),
    )
    seen: dict[str, object] = {}

    def fake_generate_condition_figure(**kwargs):
        seen["export_png"] = kwargs["export_png"]
        output_dir = kwargs["output_dir"]
        stem = sanitize_filename_stem(kwargs["output_stem"])
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / f"{stem}.pdf").write_bytes(b"%PDF-test")
        (output_dir / f"{stem}.png").write_bytes(b"png-test")
        return (1, 1)

    monkeypatch.setattr(
        export_run, "generate_condition_figure",
        fake_generate_condition_figure,
    )

    worker = IndividualDetectabilityWorker(request)
    log, status, progress, finished, errors = [], [], [], [], []
    worker.log.connect(log.append)
    worker.status.connect(status.append)
    worker.progress.connect(progress.append)
    worker.finished.connect(finished.append)
    worker.error.connect(errors.append)
    worker.run()

    assert errors == []
    assert finished == [str(request.output_root)]
    assert progress == [100, 100]
    assert status == [*log, "Individual detectability export complete."]
    assert (request.output_root / "individual_detectability_custom_harmonics_log.txt").read_text().splitlines() == log
    assert seen["export_png"] is True
    assert (tmp_path / "out" / "CondA" / "cond_a_grid_custom_harmonics.pdf").exists()
    assert (tmp_path / "out" / "CondA" / "cond_a_grid_custom_harmonics.png").exists()
    metadata = json.loads((request.output_root / "individual_detectability_custom_harmonics_metadata.json").read_text())
    assert metadata["selected_harmonics_hz"] == [1.2, 2.4]
    assert metadata["exploratory"] is True
    assert metadata["harmonic_selection_fingerprint"] in log


def test_projectless_run_with_only_exclusions_preserves_prior_export(tmp_path):
    previous = tmp_path / "individual_detectability_custom_harmonics_log.txt"
    previous.write_text("previous run", encoding="utf-8")
    request = RunRequest(
        input_root=tmp_path, output_root=tmp_path, project_root=None,
        conditions=[ConditionInfo("Faces", tmp_path, [tmp_path / "P1_Faces_Results.xlsx"])],
        output_stems={}, excluded_participants={"P1"},
        settings=DetectabilitySettings(harmonic_source=CUSTOM_HARMONIC_SOURCE, oddball_harmonics_hz=[1.2]),
    )
    log = []
    result = export_run.run_detectability_export(request, log=log.append, status=log.append, progress=log.append)
    assert result is None
    assert "No figures were generated" in log[-1]
    assert list(tmp_path.iterdir()) == [previous]
    assert previous.read_text(encoding="utf-8") == "previous run"


def test_projectless_skipped_files_report_no_figures(tmp_path, monkeypatch):
    request = RunRequest(
        input_root=tmp_path, output_root=tmp_path, project_root=None,
        conditions=[ConditionInfo("Faces", tmp_path, [tmp_path / "unreadable.xlsx"])],
        output_stems={}, excluded_participants=set(),
        settings=DetectabilitySettings(harmonic_source=CUSTOM_HARMONIC_SOURCE, oddball_harmonics_hz=[1.2]),
    )
    monkeypatch.setattr(export_run, "generate_condition_figure", lambda **_: (0, 1))
    log = []
    result = export_run.run_detectability_export(request, log=log.append, status=log.append, progress=lambda _: None)
    assert result is None
    assert "No figures were generated" in log[-1]


def test_export_loads_processing_harmonics_before_generating_figures(
    tmp_path: Path,
    monkeypatch,
) -> None:
    cond_dir = tmp_path / "CondA"
    cond_dir.mkdir()
    file_p1 = cond_dir / "P1_CondA_Results.xlsx"
    file_p2 = cond_dir / "P2_CondA_Results.xlsx"
    file_p1.write_text("placeholder")
    file_p2.write_text("placeholder")
    condition = ConditionInfo(name="CondA", path=cond_dir, files=[file_p2, file_p1])
    request = RunRequest(
        input_root=tmp_path,
        output_root=tmp_path / "out",
        project_root=tmp_path,
        conditions=[condition],
        output_stems={"CondA": "cond_a_grid"},
        excluded_participants={"P2"},
        settings=DetectabilitySettings(),
    )
    captured: dict[str, object] = {}

    def fake_load_project_processing_harmonics(**kwargs):
        captured.update(kwargs)
        return SharedHarmonicSelection(
            source=CANONICAL_HARMONIC_SOURCE,
            selected_harmonics_hz=(1.2, 2.4),
            metadata={},
            fingerprint={},
            fingerprint_text="FPVS Toolbox significant harmonics | selected: 1.2, 2.4 Hz",
            output_label="fpvs_toolbox_significant_harmonics",
        )

    def fake_generate_condition_figure(**kwargs):
        settings = kwargs["settings"]
        seen_settings["source"] = settings.harmonic_source
        seen_settings["harmonics"] = list(settings.oddball_harmonics_hz)
        seen_settings["managed_coverage"] = kwargs[
            "managed_coverage_by_workbook"
        ]
        output_dir = kwargs["output_dir"]
        stem = sanitize_filename_stem(kwargs["output_stem"])
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / f"{stem}.pdf").write_bytes(b"%PDF-test")
        (output_dir / f"{stem}.png").write_bytes(b"png-test")
        return (1, 1)

    seen_settings: dict[str, object] = {}
    prevalidation_calls: list[tuple[object, object, object]] = []
    from Tools.Individual_Detectability.project_coverage import (
        ManagedProjectCoverage,
        ManagedWorkbookCoverage,
    )

    dataset_index = SimpleNamespace(
        manifest={},
        workbooks=tuple(
            SimpleNamespace(path=path, participant_id=participant_id, condition="CondA", group_id=None)
            for path, participant_id in ((file_p1, "P1"), (file_p2, "P2"))
        ),
        excluded_workbooks=(),
    )
    coverage = ManagedWorkbookCoverage(
        workbook_path=file_p1,
        retained_scalp_channels=("O1",),
        allowed_auxiliary_rows=(),
        source_evidence_fingerprint="source",
        final_release_receipt_fingerprint="release",
        participant_id="P1",
    )
    coverage_by_workbook = {file_p1: coverage}
    provenance_calls: list[tuple[Path, object]] = []
    monkeypatch.setattr(
        "Main_App.projects.load_project_dataset_index",
        lambda root: dataset_index if Path(root) == tmp_path else None,
    )
    monkeypatch.setattr(
        "Main_App.processing.full_fft_provenance.require_current_project_full_fft_provenance",
        lambda root, *, dataset_index: (
            provenance_calls.append((Path(root), dataset_index)),
            SimpleNamespace(project_root=tmp_path, source_paths=(str(file_p1),)),
        )[1],
    )
    monkeypatch.setattr(
        export_run,
        "load_managed_project_coverage",
        lambda root: ManagedProjectCoverage(coverage_by_workbook, frozenset()),
    )
    monkeypatch.setattr(
        export_run,
        "prevalidate_managed_conditions",
        lambda conditions, settings, coverage: prevalidation_calls.append(
            (conditions, settings, coverage)
        ),
    )
    monkeypatch.setattr(
        export_run,
        "load_project_processing_harmonics",
        fake_load_project_processing_harmonics,
    )
    monkeypatch.setattr(
        export_run, "generate_condition_figure",
        fake_generate_condition_figure,
    )

    log = []
    output = export_run.run_detectability_export(
        request, log=log.append, status=log.append, progress=lambda _percent: None,
    )

    assert output == request.output_root
    assert captured["project_root"] == tmp_path
    assert provenance_calls == [(tmp_path, dataset_index)]
    assert seen_settings["source"] == CANONICAL_HARMONIC_SOURCE
    assert seen_settings["harmonics"] == [1.2, 2.4]
    assert seen_settings["managed_coverage"] == coverage_by_workbook
    assert len(prevalidation_calls) == 1
    assert prevalidation_calls[0][0] == [
        ConditionInfo(name="CondA", path=cond_dir, files=[file_p1])
    ]
    assert prevalidation_calls[0][1].oddball_harmonics_hz == [1.2, 2.4]
    assert prevalidation_calls[0][2] == coverage_by_workbook
    metadata = tmp_path / "out" / "individual_detectability_metadata.json"
    assert metadata.exists()
    payload = json.loads(metadata.read_text(encoding="utf-8"))
    assert payload["harmonic_selection_fingerprint"] == "FPVS Toolbox significant harmonics | selected: 1.2, 2.4 Hz"
    assert payload["harmonic_selection_fingerprint"] in log
    assert (output / "CondA" / "cond_a_grid.pdf").is_file()
    assert (output / "CondA" / "cond_a_grid.png").is_file()


def test_managed_custom_detectability_rejects_legacy_geometry(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from Main_App.processing.full_fft_provenance import FullFftProvenanceError

    condition = ConditionInfo(
        name="CondA",
        path=tmp_path / "CondA",
        files=[tmp_path / "CondA" / "P1_CondA_Results.xlsx"],
    )
    request = RunRequest(
        input_root=tmp_path / "1 - Excel Data Files",
        output_root=tmp_path / "out",
        project_root=tmp_path,
        conditions=[condition],
        output_stems={"CondA": "cond_a_grid"},
        excluded_participants=set(),
        settings=DetectabilitySettings(
            harmonic_source=CUSTOM_HARMONIC_SOURCE,
            oddball_harmonics_hz=[1.2],
        ),
    )
    dataset_index = object()
    monkeypatch.setattr(
        "Main_App.projects.load_project_dataset_index",
        lambda _root: dataset_index,
    )

    def reject_geometry(_root, *, dataset_index):
        assert dataset_index is not None
        raise FullFftProvenanceError(
            "Legacy or unknown geometry cannot be analyzed; reprocess the EEG."
        )

    monkeypatch.setattr(
        "Main_App.processing.full_fft_provenance.require_current_project_full_fft_provenance",
        reject_geometry,
    )
    def unexpected_harmonic_selection(_frequencies):
        raise AssertionError("Harmonics resolved before project admission")
    monkeypatch.setattr(export_run, "custom_harmonic_selection", unexpected_harmonic_selection)

    worker = IndividualDetectabilityWorker(request)
    errors: list[str] = []
    finished: list[str] = []
    worker.error.connect(errors.append)
    worker.finished.connect(finished.append)
    worker.run()

    assert errors == [
        "Legacy or unknown geometry cannot be analyzed; reprocess the EEG."
    ]
    assert finished == []
    assert not request.output_root.exists()


def _amplitude_by_bin(harmonic_bins: tuple[int, ...], target_value: float) -> dict[int, float]:
    values: dict[int, float] = {}
    for bin_index in harmonic_bins:
        values[bin_index] = target_value
        for offset in [*range(-10, -1), *range(2, 11)]:
            values[bin_index + offset] = 1.0 + (abs(offset) * 0.02)
    return values


def test_summed_harmonic_z_increases_with_target_amplitude() -> None:
    bins = (20, 40)
    low = summed_harmonic_z_from_bin_amplitudes(_amplitude_by_bin(bins, 1.2), bins)
    high = summed_harmonic_z_from_bin_amplitudes(_amplitude_by_bin(bins, 2.2), bins)

    assert high.z_sum > low.z_sum
    assert high.p_one_tailed < low.p_one_tailed


def test_null_summed_harmonic_z_is_centered_near_zero() -> None:
    bins = (20, 40)
    amplitudes = _amplitude_by_bin(bins, 1.0)
    noise_sums = []
    for offset in [*range(-10, -1), *range(2, 11)]:
        noise_sums.append(sum(amplitudes[b + offset] for b in bins))
    trimmed = sorted(noise_sums)[1:-1]
    target_each = sum(trimmed) / len(trimmed) / len(bins)
    for bin_index in bins:
        amplitudes[bin_index] = target_each

    result = summed_harmonic_z_from_bin_amplitudes(amplitudes, bins)

    assert abs(result.z_sum) < 1e-12


def test_summed_harmonic_z_differs_from_legacy_stouffer_on_same_data() -> None:
    bins = (20, 40)
    amplitudes = _amplitude_by_bin(bins, 1.7)
    amplitudes[20] = 2.4
    amplitudes[40] = 1.4

    summed = summed_harmonic_z_from_bin_amplitudes(amplitudes, bins)
    harmonic_z = []
    for bin_index in bins:
        one_bin = summed_harmonic_z_from_bin_amplitudes(amplitudes, (bin_index,))
        harmonic_z.append(one_bin.z_sum)
    legacy_stouffer = sum(harmonic_z) / (len(harmonic_z) ** 0.5)

    assert summed.z_sum != legacy_stouffer


def test_roi_detectability_uses_roi_averaged_spectrum_not_averaged_z() -> None:
    import pandas as pd

    columns = [ELECTRODE_COL, *[f"{idx / 10:.4f}_Hz" for idx in range(51)]]
    plan = build_fullfft_harmonic_plan(columns, [1.2, 2.4])
    base = {f"{idx / 10:.4f}_Hz": 1.0 + (idx % 5) * 0.03 for idx in range(51)}
    e1 = dict(base)
    e2 = dict(base)
    e1[ELECTRODE_COL] = "P7"
    e2[ELECTRODE_COL] = "PO7"
    e1["1.2000_Hz"] = 4.0
    e1["2.4000_Hz"] = 4.0
    e2["1.2000_Hz"] = 0.2
    e2["2.4000_Hz"] = 0.2
    frame = pd.DataFrame([e1, e2])

    roi_result = roi_summed_z_from_fullfft_frame(frame, plan, ["P7", "PO7"])
    electrode_z = electrode_summed_z_from_fullfft_frame(frame, plan)
    averaged_electrode_z = electrode_z["z_sum"].mean()

    assert roi_result["valid_electrode_count"] == 2
    assert roi_result["z_sum"] != averaged_electrode_z


def test_summed_z_plan_preserves_original_bins_after_minimal_fullfft_read() -> None:
    import pandas as pd

    columns = [ELECTRODE_COL, *[f"{idx / 10:.4f}_Hz" for idx in range(51)]]
    plan = build_fullfft_harmonic_plan(columns, [1.2, 2.4])
    full_row = {
        column: 1.0 + (idx % 7) * 0.02
        for idx, column in enumerate(columns)
        if column != ELECTRODE_COL
    }
    full_row[ELECTRODE_COL] = "P7"
    full_row["1.2000_Hz"] = 3.0
    full_row["2.4000_Hz"] = 3.0
    full_frame = pd.DataFrame([full_row], columns=columns)
    minimal_frame = full_frame.loc[:, list(plan.usecols)]

    full_result = electrode_summed_z_from_fullfft_frame(full_frame, plan)
    minimal_result = electrode_summed_z_from_fullfft_frame(minimal_frame, plan)

    assert minimal_result["z_sum"].iloc[0] == full_result["z_sum"].iloc[0]
