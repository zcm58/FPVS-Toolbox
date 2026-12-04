"""CI widget coverage for the published-study workflow. Use synthetic input only."""
from concurrent.futures import CancelledError
from threading import Event

import pytest

from Main_App.gui import published_study_dialog as ui

pytestmark = [pytest.mark.qt, pytest.mark.gui]


def test_study_selection_run_and_open_results(qtbot, monkeypatch, tmp_path):
    received = []
    opened = []
    source = tmp_path / "public archive"
    source.mkdir()

    def fake_service(study, folder, project, **kwargs):
        received.append((study, folder, project, kwargs["participant"], kwargs["condition"]))
        kwargs["progress"](1, 1, "Writing results")
        return tmp_path / "Study Replications" / "completed"

    monkeypatch.setattr(ui, "run_published_replay", fake_service)
    monkeypatch.setattr(ui, "open_path_in_file_manager", lambda folder: opened.append(folder) or True)
    dialog = ui.PublishedStudyDialog(tmp_path)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.study.setCurrentIndex(dialog.study.findData("baker_2025"))
    assert not dialog.condition.isVisible()
    dialog.study.setCurrentIndex(dialog.study.findData("rifon_2026"))
    assert dialog.condition.isVisible()
    assert not dialog.run_button.isEnabled()
    dialog.input_folder.line_edit.setText(str(source))
    dialog.condition.setCurrentText("51")
    dialog.run_button.click()
    qtbot.waitUntil(lambda: dialog.open_folder.isVisible())
    dialog.open_folder.click()
    assert received == [("rifon_2026", str(source), tmp_path, "301", "51")]
    assert opened == [tmp_path / "Study Replications" / "completed"]


def test_cancel_waits_for_worker_and_does_not_offer_partial_results(qtbot, monkeypatch, tmp_path):
    release = Event()

    def fake_service(*args, cancelled, **kwargs):
        assert release.wait(5)
        if cancelled():
            raise CancelledError()
        pytest.fail("Cancellation was lost.")

    monkeypatch.setattr(ui, "run_published_replay", fake_service)
    dialog = ui.PublishedStudyDialog(tmp_path)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.input_folder.line_edit.setText(str(tmp_path))
    dialog.run_button.click()
    try:
        dialog.close()
        assert dialog.isVisible() and not dialog.run_button.isEnabled()
    finally:
        release.set()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert dialog.run_button.isEnabled()
    assert not dialog.open_folder.isVisible()
    assert "cancelled" in dialog.status.text()


def test_open_requires_active_project(monkeypatch):
    messages = []
    monkeypatch.setattr(ui, "show_info", lambda *args: messages.append(args[-1]))
    ui.open_published_study(object())
    assert len(messages) == 1 and "project" in messages[0]
