from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QPushButton, QTabWidget, QWidget

from Main_App.gui.main_window import MainWindow
from Main_App.processing.oddball_waveforms import RunTrace
from Tools.Oddball_Waveforms import page
from Tools.Oddball_Waveforms.project import Inventory


def test_preview_status_preserves_region_specific_epoch_counts():
    from dataclasses import replace

    run = RunTrace("G", "P", "V", "Rec", "Faces", "R1", "O1", np.arange(1), np.zeros(1), 2,
                   {"observed": 2, "duplicates": 0, "counts": {"accepted": 2}})
    partial = replace(run, roi="O2", count=1,
                      evidence={"observed": 2, "duplicates": 0, "counts": {"accepted": 1, "nonfinite": 1}})
    loss = {"recording": "Rec", "condition": "Faces", "run": "R1", "region": "O2", "observed": 2}
    for runs, omitted in (([run, partial], []), ([partial, run], []), ([run], [loss])):
        summary = page.preview_marker_summary(runs, omitted)
        assert "2 observed markers" in summary and "See Counts" in summary
        assert "accepted" not in summary
    assert "2 accepted" in page.preview_marker_summary([run], [])


def test_tools_menu_to_native_bdf_export(qtbot, tmp_path, monkeypatch):
    from Main_App.processing.roi_coverage import RoiCoverageLedger, persist_roi_coverage
    from Main_App.processing.roi_settings import build_roi_definition_snapshot
    from tests.gui.test_main_window_layout_smoke import _build_window
    from tests.processing.test_oddball_project import reviewed_project

    root = tmp_path / "study"
    reviewed_project(root)
    snapshot = build_roi_definition_snapshot({"Study midline": ["Pz"]})
    persist_roi_coverage(root, RoiCoverageLedger("pre_review", "fixture", snapshot, ()))
    win = _build_window(tmp_path, qtbot, monkeypatch)
    win.currentProject = SimpleNamespace(project_root=root)
    win.tool_actions["btn_oddball_waveforms"].trigger()
    w = win._oddball_waveforms_page
    qtbot.waitUntil(lambda: w.job is None, timeout=20000)
    assert w.state is not None, w.status.text()
    regions = w.setup.lists[3]
    assert [regions.item(i).text() for i in range(regions.count())] == ["Study midline"]
    regions.clearSelection()
    def pick_pz():
        dialog = QApplication.activeModalWidget()
        dialog.map.electrode_buttons["Pz"].click()
        dialog.tabs.setCurrentIndex(1)
        dialog.editor.name_edit.setText("Midline")
        dialog.editor.map_widget.electrode_buttons["Pz"].click()
        dialog.accept()

    QTimer.singleShot(0, pick_pz)
    w.setup.map_button.click()
    assert {item.text() for item in regions.selectedItems()} == {"Pz", "Midline"}
    w.setup.start.setValue(-50)
    w.setup.stop.setValue(200)
    w.preview()
    qtbot.waitUntil(lambda: w.job is None, timeout=60000)
    assert w.result and w.export_button.isEnabled(), w.status.text()
    assert w.result[0][0].count == 9
    np.testing.assert_array_equal(w.result[3]["control", "Pz", "Faces"][0], w.result[3]["control", "Midline", "Faces"][0])
    assert win.workspace_stack.currentWidget() is w
    for width, height in ((1200, 800), (1280, 900)):
        win.resize(width, height)
        qtbot.waitUntil(lambda: win.width() == width)
        assert w.export_button.isVisibleTo(win) and w.width() >= w.minimumSizeHint().width()
    w.viewer_button.click()
    assert w.viewer.isVisible()
    assert [box.isEnabled() for box in w.viewer.guide_boxes] == [True, False, False, False]
    w.viewer.close()
    w.export_button.click()
    qtbot.waitUntil(lambda: w.job is None, timeout=20000)
    with ZipFile(root / "Oddball-Locked Waveforms" / "waveforms.zip") as archive:
        assert "waveforms.pdf" in archive.namelist()
        assert archive.read("waveforms.png") == w.result[-1][0]
    w.reload()
    qtbot.waitUntil(lambda: w.job is None, timeout=20000)
    assert w.saved_regions == {"Study midline": ("Pz",)}
    assert w.plot_rois == {"Midline": ("Pz",)} and w.plot_electrodes == ("Pz",)


def test_waveform_map_preserves_members_and_rejects_name_collisions(qtbot):
    from Tools.Oddball_Waveforms.region_dialog import WaveformRegionDialog

    saved = {"Posterior": ("O1", "O2")}
    dialog = WaveformRegionDialog(("O1", "O2", "Extra"), saved, ("O2",), {})
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.map.electrode_buttons["O2"].isChecked()
    assert not dialog.map.electrode_buttons["Pz"].isEnabled()
    assert dialog.map.roi_memberships("O1") == ("Posterior",)
    dialog.map.electrode_buttons["O1"].click()
    dialog.tabs.setCurrentIndex(1)
    editor = dialog.editor
    qtbot.waitUntil(editor.isVisible)
    editor.name_edit.setText("posterior")
    editor.map_widget.electrode_buttons["O1"].click()
    editor.other_electrodes.list.item(0).setSelected(True)
    dialog.accept()
    assert dialog.isVisible() and editor.status.isVisible()
    editor.name_edit.setText("Plot average")
    dialog.accept()
    assert dialog.singles == ("O1", "O2") and dialog.custom == {"Plot average": ("O1", "Extra")}
    assert saved == {"Posterior": ("O1", "O2")}


def test_project_page_preview_and_export(qtbot, tmp_path, monkeypatch):
    source = tmp_path / "a.bdf"
    source.write_bytes(b"fixture")
    record = {"info": {"path": str(source)}, "raw_file_identity": {"raw_size": 7}}
    cells = {("Group", "Person", "Visit", "Record", c): record for c in ("A", "B")}
    cells["Other", "Other person", "Visit", "Other record", "C"] = record
    channels = ("Pz", *(f"EEG {i}" for i in range(1, 64)))
    state = Inventory(cells, {"settings": {"frequency_protocol": {"oddball_rate_hz": 1.2}}}, channels)
    monkeypatch.setattr(page, "inventory", lambda root: state)
    host = QWidget()
    qtbot.addWidget(host)
    host.settings = SimpleNamespace(get_roi_pairs=lambda: {"Posterior": ["Pz"]})
    host.show_home_page = lambda: None
    host.currentProject = SimpleNamespace(project_root=tmp_path)
    host.workspace_stack = SimpleNamespace(addWidget=lambda w: None)
    host._show_workspace_page = lambda w: w.show()
    calls = []

    def prepare(root, selected, regions, opts, cancel, progress):
        calls.append(selected)
        times = np.arange(opts.start_ms, opts.stop_ms, 5.0)
        return [
            RunTrace(
                *[group, person, visit, rec, c, "r", name],
                times,
                np.sin(times) * 1e-6,
                1,
                {"counts": {"accepted": 1}, "observed": 1, "duplicates": 0},
            )
            for group, person, visit, rec, c in selected
            for name in regions
        ], []

    monkeypatch.setattr(page, "prepare", prepare)
    MainWindow.open_oddball_waveforms(host)
    w = host._oddball_waveforms_page
    w.setWindowFlag(Qt.WindowType.Window, True)
    w.resize(1200, 800)
    w.show()
    qtbot.waitUntil(lambda: w.job is None, timeout=20000)
    assert w.state is state, w.status.text()

    def btn(name):
        return next(b for b in w.findChildren(QPushButton) if b.text() == name)

    groups, _, conditions, _ = w.setup.lists
    groups.findItems("Other", Qt.MatchFlag.MatchExactly)[0].setSelected(False)
    w.setup.paired.setChecked(True)
    w.prepare_button.click()
    assert w.job is None and "No recordings in this cohort for: C" in w.status.text()
    conditions.findItems("C", Qt.MatchFlag.MatchExactly)[0].setSelected(False)
    w.setup.paired.setChecked(False)

    def cancel_map():
        dialog = QApplication.activeModalWidget()
        dialog.map.electrode_buttons["Pz"].click()
        dialog.reject()

    QTimer.singleShot(0, cancel_map)
    w.setup.map_button.click()
    assert w.plot_electrodes == () and w.plot_rois == {}

    assert not w.tabs.isTabEnabled(1) and not w.setup.baseline_start.isVisible()
    presets = {action.text(): action for action in w.setup.presets.menu().actions()}
    assert (w.setup.start.value(), w.setup.stop.value()) == (-50, 600)
    assert (w.setup.start.minimum(), w.setup.stop.maximum()) == (-100, 830)
    for option in (w.setup.baseline, w.setup.paired, w.setup.band, w.setup.pairs):
        assert option.toolTip() == option.accessibleDescription() and option.toolTip()
    presets["S11 (100 ms baseline)"].trigger()
    assert w.s11_selected and w.setup.baseline_start.isVisible()
    assert w.setup.start.value() == w.setup.baseline_start.value() == -100
    groups, sessions, _, regions = w.setup.lists
    for width, height in ((1200, 800), (1280, 900)):
        w.resize(width, height)
        assert regions.count() == 1 and regions.item(0).text() == "Posterior"
        for box in (groups, sessions):
            assert box.height() < (box.count() + 1) * box.sizeHintForRow(0)
        last = regions.item(regions.count() - 1)
        regions.scrollToItem(last)
        assert regions.viewport().rect().contains(regions.visualItemRect(last).center())
        assert w.setup.rect().contains(w.prepare_button.geometry())
    presets["One cycle (830 ms maximum)"].trigger()
    assert w.setup.start.value() == 0 and not w.setup.baseline_stop.isVisible()
    assert w.setup.stop.value() == 830 and not w.setup.baseline.isEnabled()
    w.setup.weight.setCurrentIndex(0)
    w.setup.start.setValue(-100)
    w.setup.stop.setValue(700)
    w.setup.cutoff.setValue(0)
    regions.clearSelection()
    assert not w.prepare_button.isEnabled() and "Plot regions" in w.status.text()
    regions.item(0).setSelected(True)
    btn("Prepare preview").click()
    qtbot.waitUntil(lambda: w.job is None, timeout=20000)
    assert w.result and not w.image.pixmap().isNull(), w.status.text()
    assert "2 observed markers" in w.status.text()
    assert w.figure_context.text() == f"Group · {w.setup.weight.currentText()}"
    assert w.tabs.currentIndex() == 1 and w.export_button.isVisible()
    w.tabs.setCurrentIndex(0)
    btn("View preview").click()
    assert w.tabs.currentIndex() == 1 and w.job is None and len(calls) == 1
    btn("Open live viewer").click()
    v = w.viewer
    assert v.isVisible()
    assert all(not box.isChecked() for box in v.guide_boxes)
    assert not v.band.isEnabled()
    mean = w.result[3][("Group", "Posterior", "A")][0].copy()
    np.testing.assert_array_equal(v.plots[0].traces["A"][0].get_ydata(), mean * 1e6)
    v.conditions.checks["B"].click()
    assert not v.plots[0].traces["B"][0].get_visible()
    v.conditions.checks["A"].click()
    assert v.plots[0].empty.get_visible()
    v.conditions.checks["A"].click()
    v.findChild(QTabWidget).setCurrentIndex(1)
    for idx in (1, 2):
        v.guide_boxes[idx].click()
        assert v.plots[0].guide_artists[idx][0].get_visible()
    assert [label.get_text() for _, label in v.plots[0].guide_artists if label.get_visible()] == ["N300", "P300 (P3b)"]
    v.scale.setValue(3.5)
    next(b for b in v.findChildren(QPushButton) if b.text() == "Apply scale").click()
    assert v.plots[0].ax.get_ylim() == (-3.5, 3.5)
    v.canvas.draw()
    v.nav.zoom()

    def position(x, y):
        px, py = v.plots[0].ax.transData.transform((x, y)) / v.canvas.device_pixel_ratio
        return QPoint(round(px), v.canvas.height() - round(py))

    qtbot.mousePress(v.canvas, Qt.MouseButton.LeftButton, pos=position(100, 2))
    qtbot.mouseRelease(v.canvas, Qt.MouseButton.LeftButton, pos=position(450, -2))
    assert 90 < v.plots[0].ax.get_xlim()[0] < 110 and 440 < v.plots[0].ax.get_xlim()[1] < 460
    limits = v.plots[0].ax.get_xlim()
    v.guide_boxes[2].click()
    assert not v.plots[0].guide_artists[2][0].get_visible() and v.plots[0].ax.get_xlim() == limits
    v.nav.pan()
    anchor, destination = position(200, 0), position(250, 0)
    qtbot.mousePress(v.canvas, Qt.MouseButton.LeftButton, pos=anchor)
    qtbot.mouseMove(v.canvas, pos=destination)
    qtbot.mouseRelease(v.canvas, Qt.MouseButton.LeftButton, pos=destination)
    qtbot.waitUntil(lambda: v.plots[0].ax.get_xlim()[0] < limits[0] - 40)
    next(b for b in v.findChildren(QPushButton) if b.text() == "Fit view").click()
    assert v.plots[0].ax.get_xlim() == (v.times[0], v.times[-1])
    assert len(calls) == 1 and w.job is None
    np.testing.assert_array_equal(w.result[3][("Group", "Posterior", "A")][0], mean)
    assert w.export_button.isEnabled()
    v.close()
    btn("Open live viewer").click()
    assert w.viewer is v and not v.plots[0].traces["B"][0].get_visible()
    w.resize(1280, 900)
    w.setup.weight.setCurrentIndex(1)
    assert w.viewer is None and not w.viewer_button.isEnabled()
    assert not w.export_button.isEnabled()
    btn("Prepare preview").click()
    qtbot.waitUntil(lambda: w.job is None, timeout=20000)
    assert len(calls) == 1
    btn("Export bundle").click()
    qtbot.waitUntil(lambda: w.job is None, timeout=20000)
    with ZipFile(tmp_path / "Oddball-Locked Waveforms" / "waveforms.zip") as z:
        assert "groups.csv" in z.namelist()

    # C belongs only to another cohort. Keep its panel slot even when there
    # are no candidate runs for it, and disclose that the selection is sparse.
    w.tabs.setCurrentIndex(0)
    conditions.findItems("C", Qt.MatchFlag.MatchExactly)[0].setSelected(True)
    w.preview()
    qtbot.waitUntil(lambda: w.job is None, timeout=20000)
    assert w.result and "No curves for C" in w.status.text()
    assert w.result[3].condition_order == ("A", "B", "C")


def test_live_viewer_preserves_sem_and_switches_regions(qtbot):
    from Tools.Oddball_Waveforms.viewer import WaveformViewer

    times = np.arange(200, 401, dtype=float)
    mean = np.full(times.shape, 2e-6)
    sem = np.full(times.shape, 1e-6)
    curves = {("Group", region, "A"): (sign * mean, sem, 3, 45, 6) for region, sign in (("Pz", 1), ("Fz", -1))}
    v = WaveformViewer(None, times, curves, "Participant mean", True)
    qtbot.addWidget(v)
    v.show()
    assert v.plots[0].traces["A"][1].get_visible()
    v.guide_boxes[2].setChecked(True)
    span = v.plots[0].guide_artists[2][0]
    assert span.get_x() == 300 and span.get_width() == 100
    v.band.click()
    assert not v.plots[0].traces["A"][1].get_visible()
    v.panel.setCurrentIndex(1)
    assert v.plots[0].guide_artists[2][0].get_visible()
    assert not v.plots[0].traces["A"][1].get_visible()
    np.testing.assert_array_equal(v.plots[0].traces["A"][0].get_ydata(), -mean * 1e6)


def test_compare_rois_and_edit_condition_color(qtbot, monkeypatch):
    from matplotlib.colors import to_hex
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QColorDialog
    from Tools.Oddball_Waveforms.viewer import WaveformViewer

    times = np.arange(5.0)
    unit = np.ones_like(times) * 1e-6
    curves = {
        ("Study", "LOT", "A"): (unit, unit, 3, 50, 5),
        ("Study", "LOT", "B"): (unit, None, 1, 10, 1),
        ("Study", "ROT", "A"): (-2 * unit, unit, 4, 60, 6),
        ("Study", "Central", "C"): (unit, None, 1, 12, 1),
        ("Other", "Pz", "A"): (unit, unit, 2, 30, 3),
    }
    v = WaveformViewer(None, times, curves, "Participant mean", True)
    qtbot.addWidget(v)
    v.show()
    check = v.conditions.checks["A"]
    button = v.conditions.swatches["A"]
    assert check.text() == "A" and check.geometry().right() < button.geometry().left()
    monkeypatch.setattr(QColorDialog, "getColor", lambda *args: QColor("#8844cc"))
    button.click()
    assert check.isChecked()
    qtbot.mouseClick(v.mode, Qt.MouseButton.LeftButton, pos=v.mode.tabRect(1).center())
    assert v.other_roi.isVisible() and v.other_roi.currentText() == "ROT"
    assert list(v.conditions.checks) == ["A"]
    assert [plot.ax.get_title() for plot in v.plots] == ["LOT", "ROT"]
    for plot, expected in zip(v.plots, (unit, -2 * unit)):
        line, band = plot.traces["A"]
        np.testing.assert_array_equal(line.get_ydata(), expected * 1e6)
        assert line.get_color() == "#8844cc" and to_hex(band.get_facecolor()[0]) == "#8844cc"
    v.plots[1].ax.set_xlim(1, 3)
    v.scale.setValue(4.0)
    v.apply_scale()
    assert all(plot.ax.get_xlim() == (1, 3) and plot.ax.get_ylim() == (-4, 4) for plot in v.plots)
    v.mode.setCurrentIndex(0)
    v.mode.setCurrentIndex(1)
    assert all(plot.ax.get_xlim() == (1, 3) and plot.ax.get_ylim() == (-4, 4) for plot in v.plots)
    v.fit_view()
    assert all(plot.ax.get_xlim() == (times[0], times[-1]) for plot in v.plots)
    v.conditions.checks["A"].click()
    assert all(plot.empty.get_visible() for plot in v.plots)
    monkeypatch.setattr(QColorDialog, "getColor", lambda *args: QColor())
    v.conditions.swatches["A"].click()
    assert v.styles["A"][0] == "#8844cc" and not v.conditions.checks["A"].isChecked()
    v.other_roi.setCurrentText("Central")
    assert not v.conditions.checks and "in common" in v.plots[0].empty.get_text()
    v.panel.setCurrentIndex(3)
    assert not v.other_roi.count() and "at least two ROIs" in v.plots[0].empty.get_text()
    v.mode.setCurrentIndex(0)
    assert not v.other_roi.isVisible() and not v.conditions.checks["A"].isChecked()
    assert v.plots[0].traces["A"][0].get_color() == "#8844cc"


def test_waveform_jobs_keep_failures_and_committed_receipts_distinct(qtbot, tmp_path):
    def fail(cancel, progress):
        raise MemoryError()

    def committed(cancel, progress):
        cancel.set()
        return tmp_path / "waveforms.zip"

    for fn, expected in ((fail, (None, "MemoryError")), (committed, (tmp_path / "waveforms.zip", ""))):
        job = page.Job(fn)
        seen = []
        job.signals.done.connect(lambda value, error: seen.append((value, error)))
        job.run()
        assert seen == [expected]
