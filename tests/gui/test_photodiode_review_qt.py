from threading import Event, get_ident
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

from Main_App.gui import photodiode_review as gui
from Main_App.io import photodiode_recording
from tests.bdf_factory import write_bdf


def test_biosemi_file_to_single_workbook_from_dialog(qtbot, tmp_path, monkeypatch):
    from openpyxl import load_workbook

    signal, status = [0] * 1000, [0] * 1000
    for marker in (100, 300, 500, 700):
        status[marker] = 7
        signal[marker + 12:marker + 47] = [100] * 35
    source = write_bdf(
        tmp_path / "diode.bdf", variant="BDF", record_onsets=("0",),
        samples_per_record=1000, eeg_names=("Erg1",), signal_values={"Erg1": [signal], "Status": [status]},
    )
    original = source.read_bytes()
    destination = tmp_path / "timing.xlsx"
    opened = []
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **kw: (str(destination), ""))
    monkeypatch.setattr(gui, "open_path_in_file_manager", lambda path: opened.append(path) or True)
    dialog = gui.PhotodiodeReview()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.picker.button.click()
    qtbot.waitUntil(lambda: dialog.fields.isEnabled(), timeout=15000)
    dialog.channel.setCurrentText("Erg1")
    dialog.code.setCurrentIndex(dialog.code.findText("7"))
    dialog.polarity.setCurrentIndex(0)
    dialog.analyze.click()
    qtbot.waitUntil(dialog.open_report.isEnabled, timeout=15000)
    dialog.open_report.click()
    assert opened == [destination] and source.read_bytes() == original
    assert set(tmp_path.iterdir()) == {source, destination}
    book = load_workbook(destination, read_only=True, data_only=True)
    try:
        assert book.sheetnames == ["Overview", "Marker details"]
        summary = dict(book["Overview"].values)
        assert summary["Threshold selection"] == "Automatic"
        assert summary["Matched"] == 4 and summary["Median delay (ms)"] == 12
        assert [row[2] for row in list(book["Marker details"].values)[1:]] == [12] * 4
    finally:
        book.close()


@pytest.fixture
def review_dialog(qtbot, tmp_path, monkeypatch):
    selected = tmp_path / "recording.bdf"
    source = SimpleNamespace(path=selected, channels=("EXG1", "Photo"), marker_codes=(5, 23))
    destination = tmp_path / "timing.xlsx"
    captured = {}
    threads = []
    report = SimpleNamespace(matches=[SimpleNamespace(status="matched"), SimpleNamespace(status="missing")])

    def inspect(path, *, include_marker_codes):
        assert path == selected and include_marker_codes
        threads.append(get_ident())
        return source

    def review(path, **settings):
        assert path == selected
        captured.update(settings)
        threads.append(get_ident())
        return report

    def save(path, result, *, should_cancel):
        assert result is report and should_cancel is captured["should_cancel"]
        assert not should_cancel()
        threads.append(get_ident())
        with path.open("xb") as stream:
            stream.write(b"synthetic workbook")

    monkeypatch.setattr(gui.QFileDialog, "getOpenFileName", lambda *a: (str(selected), ""))
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **kw: (str(destination), ""))
    monkeypatch.setattr(photodiode_recording, "inspect_photodiode_source", inspect)
    monkeypatch.setattr(photodiode_recording, "review_photodiode", review)
    monkeypatch.setattr(gui, "write_photodiode_workbook", save)
    dialog = gui.PhotodiodeReview()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert not dialog.open_report.isEnabled()
    assert dialog.setup_help.isEnabled()
    dialog.picker.button.click()
    qtbot.waitUntil(lambda: dialog.fields.isEnabled())
    assert dialog.channel.currentIndex() == dialog.polarity.currentIndex() == -1
    assert dialog.code.currentText() == "" and not dialog.analyze.isEnabled()
    assert [dialog.code.itemText(i) for i in range(dialog.code.count())] == ["5", "23"]
    assert not dialog.advanced.isVisible()
    assert "Ergo" in dialog.guidance.text()
    dialog.channel.setCurrentText("Photo")
    dialog.polarity.setCurrentIndex(0)
    dialog.code.setCurrentIndex(1)
    return dialog, destination, source, captured, threads


def test_guided_report_creates_and_opens_one_file(review_dialog, qtbot, monkeypatch):
    dialog, destination, source, captured, threads = review_dialog
    opened = []
    monkeypatch.setattr(gui, "open_path_in_file_manager", lambda p: opened.append(p) or True)
    dialog.analyze.click()
    qtbot.waitUntil(dialog.open_report.isEnabled)
    assert captured["low_uv"] is None and captured["high_uv"] is None
    assert captured["expected_source"] is source and captured["marker_code"] == 23
    assert "1 of 2" in dialog.feedback.text()
    assert list(destination.parent.iterdir()) == [destination]
    assert all(thread != get_ident() for thread in threads)
    dialog.open_report.click()
    assert opened == [destination]
    # Dismissing a picker leaves the successfully created report available.
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **kw: ("", ""))
    dialog.analyze.click()
    assert dialog.open_report.isEnabled()
    destination.unlink()
    dialog.open_report.click()
    assert opened == [destination] and not dialog.open_report.isEnabled()
    assert "moved" in dialog.feedback.text()


def test_manual_thresholds_and_later_marker_code(review_dialog, qtbot):
    dialog, destination, _, captured, _ = review_dialog
    dialog.advanced_toggle.click()
    assert dialog.advanced.isVisible() and not dialog.low.isEnabled()
    dialog.manual.setChecked(True)
    dialog.low.setText("nan")
    dialog.high.setText("400")
    dialog.code.setEditText("32769")  # An actual later code absent from the BDF preview.
    dialog.polarity.setCurrentIndex(1)
    dialog.analyze.click()
    assert "Enter two voltages" in dialog.feedback.text() and not destination.exists()
    dialog.low.setText("-100")
    dialog.analyze.click()
    qtbot.waitUntil(dialog.open_report.isEnabled)
    assert (captured["channel"], captured["marker_code"], captured["polarity"]) == ("Photo", 32769, "falling")
    assert (captured["low_uv"], captured["high_uv"]) == (-100, 400)
    dialog.code.setCurrentIndex(0)
    assert not dialog.open_report.isEnabled()
    dialog.analyze.click()
    qtbot.waitUntil(lambda: "already exists" in dialog.feedback.text())
    assert destination.read_bytes() == b"synthetic workbook" and not dialog.open_report.isEnabled()


def test_open_failure_preserves_path_for_manual_access(review_dialog, qtbot, monkeypatch):
    dialog, destination, *_ = review_dialog
    monkeypatch.setattr(gui, "open_path_in_file_manager", lambda p: False)
    dialog.analyze.click()
    qtbot.waitUntil(dialog.open_report.isEnabled)
    dialog.open_report.click()
    assert str(destination) in dialog.feedback.text()
    assert dialog.open_report.isEnabled()


def test_disk_failure_never_offers_report(review_dialog, qtbot, monkeypatch):
    dialog, destination, *_ = review_dialog

    def failed_write(*args, **kwargs):
        raise OSError("Write failed")

    monkeypatch.setattr(gui, "write_photodiode_workbook", failed_write)
    dialog.analyze.click()
    qtbot.waitUntil(lambda: "Write failed" in dialog.feedback.text())
    assert not dialog.open_report.isEnabled() and not destination.exists()
    assert dialog.analyze.isEnabled()


def test_close_requests_cancellation_during_scan(review_dialog, qtbot, monkeypatch):
    dialog, destination, *_ = review_dialog
    started, cancelled = Event(), Event()

    def hold(*args, should_cancel, **kwargs):
        started.set()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            if should_cancel():
                cancelled.set()
                raise InterruptedError
            sleep(0.01)
        raise TimeoutError

    monkeypatch.setattr(photodiode_recording, "review_photodiode", hold)
    dialog.analyze.click()
    qtbot.waitUntil(started.is_set)
    dialog.close()
    qtbot.waitUntil(cancelled.is_set)
    assert not destination.exists()
