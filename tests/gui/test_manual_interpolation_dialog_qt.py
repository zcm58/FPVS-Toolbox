"""Visible interaction coverage for recording-scoped manual interpolation."""
from pathlib import Path
from threading import Event
from types import SimpleNamespace

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QDialog

from Main_App.gui import manual_interpolation_dialog as gui
from Main_App.processing.interpolation_methods import MANUAL_INTERPOLATION_KEY


POSITIONS = {"Front": (0, .08, .03), "R": (.08, 0, .03), "L": (-.08, 0, .03),
             "Back": (0, -.08, .03), "Top": (0, 0, .10)}


def test_map_list_recording_switch_and_cancel(qtbot, tmp_path, monkeypatch):
    files = {"P1-V1": Path("visit1.bdf"), "P1-V2": Path("visit2.bdf")}
    monkeypatch.setattr(gui, "_recordings", lambda project: files)
    monkeypatch.setattr(gui, "_load_positions", lambda path, _: (POSITIONS, "1" * 64 if path == files["P1-V1"] else "2" * 64))
    project = SimpleNamespace(manifest={}, project_root=tmp_path)
    dialog = gui.ManualInterpolationDialog(None, project, {})
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.channels.count() == 5)
    pos = dialog.map._project(dialog.map.points["Top"])[0].toPoint()
    qtbot.mouseClick(dialog.map, Qt.LeftButton, pos=pos)
    assert dialog.channels.findItems("Top", Qt.MatchExactly)[0].checkState() == Qt.Checked
    qtbot.mousePress(dialog.map, Qt.LeftButton, pos=pos)
    qtbot.mouseMove(dialog.map, pos=pos + QPoint(32, 44))
    qtbot.mouseRelease(dialog.map, Qt.LeftButton, pos=pos + QPoint(32, 44))
    assert dialog.map.yaw != 0 and dialog.map.tilt != 0
    assert dialog.decisions["P1-V1"]["channels"] == ["Top"]
    dialog.recording.setCurrentIndex(1)
    qtbot.waitUntil(lambda: dialog.channels.count() == 5)
    assert not dialog.map.selected
    dialog.channels.findItems("Back", Qt.MatchExactly)[0].setCheckState(Qt.Checked)
    qtbot.mouseClick(dialog.apply, Qt.LeftButton)
    assert dialog.result() == QDialog.Accepted
    saved = dialog.decisions
    assert {key: value["channels"] for key, value in saved.items()} == {"P1-V1": ["Top"], "P1-V2": ["Back"]}

    second = gui.ManualInterpolationDialog(None, project, {MANUAL_INTERPOLATION_KEY: saved})
    qtbot.addWidget(second)
    second.show()
    qtbot.waitUntil(lambda: second.channels.count() == 5)
    qtbot.mouseClick(second.clear, Qt.LeftButton)
    assert "P1-V1" not in second.decisions
    qtbot.mouseClick(second.cancel, Qt.LeftButton)
    assert saved["P1-V1"]["channels"] == ["Top"]


def test_reader_finishes_before_dialog_closes(qtbot, tmp_path, monkeypatch):
    reading = Event()
    def discover(project):
        reading.wait(2)
        return {}
    monkeypatch.setattr(gui, "_recordings", discover)
    dialog = gui.ManualInterpolationDialog(None, SimpleNamespace(manifest={}, project_root=tmp_path), {})
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.mouseClick(dialog.cancel, Qt.LeftButton)
    assert dialog.worker is not None and dialog.isVisible()
    reading.set()
    qtbot.waitUntil(lambda: dialog.worker is None and not dialog.isVisible())

def test_picker_loads_real_synthetic_registered_bdf_without_changing_source(qtbot, tmp_path, monkeypatch):
    from tests.bdf_factory import write_bdf
    from Main_App.io.eeg_geometry import BIOSEMI64_CHANNELS
    from Main_App.projects.hardware import confirm_hardware_selection

    source = write_bdf(tmp_path / "visit.bdf", variant="BDF", eeg_names=(*BIOSEMI64_CHANNELS, "EXG1", "EXG2"))
    original = source.read_bytes()
    monkeypatch.setattr(gui, "_recordings", lambda project: {"visit": source})
    settings = confirm_hardware_selection({"electrode_mapping_profile": "anatomical_labels"}, "biosemi")
    dialog = gui.ManualInterpolationDialog(None, SimpleNamespace(manifest={}, project_root=tmp_path), settings)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert dialog.channels.count() == 64, dialog.status.text()
    dialog.channels.findItems("Oz", Qt.MatchExactly)[0].setCheckState(Qt.Checked)
    qtbot.mouseClick(dialog.apply, Qt.LeftButton)
    assert dialog.decisions["visit"]["channels"] == ["Oz"]
    assert source.read_bytes() == original
