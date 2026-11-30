from pathlib import Path
from threading import Event, get_ident
from time import monotonic, sleep
from types import SimpleNamespace

from Main_App.gui import photodiode_review as gui
from Main_App.io import photodiode_recording


def test_review_uses_selected_channel_and_settings_and_clears_stale_result(qtbot, tmp_path, monkeypatch):
    selected = tmp_path / "recording.bdf"
    source = SimpleNamespace(path=selected, channels=("EXG1", "Photo"), sfreq=512, n_samples=2048)
    match = SimpleNamespace(marker_sample=40, edge_sample=43, latency_ms=5.859375, status="matched", candidate_count=1)
    report = SimpleNamespace(matches=(match,), minimum_uv=-210, maximum_uv=600, edge_count=1)
    worker_threads = []
    parameters = {}
    exports = []

    def inspect(path):
        assert path == selected
        worker_threads.append(get_ident())
        return source

    def review(path, **settings):
        assert path == selected
        worker_threads.append(get_ident())
        parameters.update(settings)
        return report

    def save(path, result):
        worker_threads.append(get_ident())
        exports.append((path, result))

    monkeypatch.setattr(gui.QFileDialog, "getOpenFileName", lambda *a: (str(selected), ""))
    monkeypatch.setattr(photodiode_recording, "inspect_photodiode_source", inspect)
    monkeypatch.setattr(photodiode_recording, "review_photodiode", review)
    monkeypatch.setattr(gui, "write_photodiode_csv", save)
    dialog = gui.PhotodiodeReview()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert not dialog.analyze.isEnabled()
    dialog.picker.button.click()
    qtbot.waitUntil(lambda: dialog.fields.isEnabled())
    assert dialog.channel.currentIndex() == -1
    assert dialog.code.maximum() == 131071
    dialog.channel.setCurrentText("Photo")
    dialog.code.setValue(99)
    dialog.polarity.setCurrentIndex(1)
    dialog.low.setText("-100")
    dialog.high.setText("400")
    dialog.analyze.click()
    qtbot.waitUntil(dialog.save.isEnabled)
    assert parameters["expected_source"] is source
    assert (parameters["channel"], parameters["marker_code"], parameters["polarity"]) == ("Photo", 99, "falling")
    assert (parameters["low_uv"], parameters["high_uv"]) == (-100, 400)
    assert dialog.model.data(dialog.model.index(0, 3)) == "5.859"
    assert "1 matched" in dialog.feedback.text()
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileName", lambda *a: ("", ""))
    dialog.picker.button.click()
    assert dialog.save.isEnabled()
    destination = tmp_path / "timing.csv"
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **kw: (str(destination), ""))
    dialog.save.click()
    qtbot.waitUntil(lambda: dialog.save.isEnabled())
    assert exports == [(destination, report)]
    assert all(thread != get_ident() for thread in worker_threads)
    dialog.code.setValue(100)
    assert not dialog.save.isEnabled() and dialog.model.rowCount() == 0
    def changed_source(*args, **kwargs):
        raise ValueError("Source changed")

    monkeypatch.setattr(photodiode_recording, "review_photodiode", changed_source)
    dialog.analyze.click()
    qtbot.waitUntil(lambda: "Source changed" in dialog.feedback.text())
    assert dialog.analyze.isEnabled() and not dialog.save.isEnabled()


def test_close_requests_cancellation_during_scan(qtbot, monkeypatch):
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
    dialog = gui.PhotodiodeReview()
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._path = Path("recording.vhdr")
    dialog._inspected(SimpleNamespace(path=dialog._path, channels=("PD",), sfreq=1000, n_samples=4096), "")
    dialog.channel.setCurrentIndex(0)
    dialog.low.setText("10")
    dialog.high.setText("20")
    dialog.analyze.click()
    qtbot.waitUntil(started.is_set)
    dialog.close()
    qtbot.waitUntil(cancelled.is_set)
