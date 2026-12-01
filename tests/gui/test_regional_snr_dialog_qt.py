import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from Main_App.exports.regional_snr import BARNES_ARTICLE_NOISE, Noise
from Main_App.gui import regional_snr_dialog
from Main_App.gui.regional_snr_dialog import RegionalSNRDialog


@pytest.mark.qt
def test_regional_snr_preset_preserves_editable_inputs(qtbot, tmp_path):
    window = RegionalSNRDialog(tmp_path)
    qtbot.addWidget(window)
    window.show()
    buttons = {button.text(): button for button in window.findChildren(QPushButton)}
    assert window.regions.item(0, 0).text() == ""
    qtbot.mouseClick(buttons["Use Barnes regions and noise"], Qt.LeftButton)
    assert window.regions.rowCount() == 3
    assert window.regions.item(2, 1).text() == "Oz"
    window.regions.item(2, 1).setText("Pz")
    window.first.setValue(1)
    qtbot.mouseClick(buttons["Add region"], Qt.LeftButton)
    assert window.regions.rowCount() == 4
    qtbot.mouseClick(buttons["Remove selected"], Qt.LeftButton)
    assert window.regions.item(2, 1).text() == "Pz" and window.first.value() == 1
    window.regions.takeItem(0, 2)
    qtbot.mouseClick(buttons["Export regional SNR"], Qt.LeftButton)
    assert "frequencies" in window.status.text() and window.result is None


@pytest.mark.qt
def test_article_preset_preserves_targets_and_exports_displayed_method(qtbot, tmp_path, monkeypatch):
    captured = []

    def capture(root, regions, noise):
        captured.append((regions, noise))
        return tmp_path

    monkeypatch.setattr(regional_snr_dialog, "export_regional_snr", capture)
    monkeypatch.setattr(regional_snr_dialog, "run_dialog_work", lambda dialog, work, *a, **kw: work())
    window = RegionalSNRDialog(tmp_path)
    qtbot.addWidget(window)
    window.show()
    buttons = {button.text(): button for button in window.findChildren(QPushButton)}
    qtbot.mouseClick(buttons["Use article noise and rank"], Qt.LeftButton)
    assert window.regions.rowCount() == 3
    assert window.regions.item(0, 2).text() == "2, 4, 6"
    assert window.regions.item(2, 1).text() == "Oz"
    window.regions.item(2, 2).setText("12")
    qtbot.mouseClick(buttons["Use article noise and rank"], Qt.LeftButton)
    assert window.rank_metric.currentText() == "Local Z (sample SD)"
    assert window.first.value() == 2 and window.last.value() == 11
    assert window.drop_high.isChecked() and not window.drop_low.isChecked()
    assert window.radius.value() == 11 and window.rank_skip.value() == 1
    assert window.rank_drop_high.isChecked()
    qtbot.mouseClick(buttons["Export regional SNR"], Qt.LeftButton)
    regions, noise = captured.pop()
    assert regions[2].targets == (12.,)
    assert noise == BARNES_ARTICLE_NOISE

    qtbot.mouseClick(buttons["Use Barnes regions and noise"], Qt.LeftButton)
    qtbot.mouseClick(buttons["Export regional SNR"], Qt.LeftButton)
    regions, noise = captured.pop()
    assert regions[2].targets == (10.,)
    assert noise == Noise()
