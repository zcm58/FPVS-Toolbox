"""Mapped trial runs remain live when the desktop window is minimized."""
from concurrent.futures import CancelledError
from threading import Event

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from Main_App.gui import main_window, run_outcome, update_manager
from Main_App.processing import trial_processing
from Main_App.projects.pipeline_setup import PipelineSetupDraft
from Main_App.projects.project import Project
from Main_App.projects.trial_recordings import TrialRecording, save_trial_recordings


@pytest.fixture
def trial_window(tmp_path, monkeypatch, qtbot):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(update_manager, "cleanup_old_executable", lambda: None)
    monkeypatch.setattr(update_manager, "check_for_updates_on_launch", lambda *args, **kwargs: None)
    monkeypatch.setattr(main_window, "select_projects_root", lambda host: setattr(host, "projectsRoot", tmp_path))

    project = Project.load(tmp_path / "study")
    project.input_folder = tmp_path / "recordings"
    project.input_folder.mkdir()
    source = project.input_folder / "repeat.bdf"
    source.touch()
    project.save()
    save_trial_recordings(project, [TrialRecording("P01", "Faces", 1, source, 255)])
    draft = PipelineSetupDraft.from_project(project)
    draft.confirm_hardware("biosemi", confirmed_change=True)
    draft.apply_barnes_preset()
    draft.confirm_removed_electrode_choice("off")
    draft.save(project)

    window = main_window.MainWindow()
    qtbot.addWidget(window)
    window.openProjectPath(str(project.project_root))
    window.show()
    qtbot.waitExposed(window)
    assert window.btn_start.isVisible() and window.btn_start.isEnabled()
    return window


class TrialRun:
    """Hold the processing worker at real progress boundaries until the test acts."""

    def __init__(self):
        self.process = Event()
        self.export = Event()
        self.publish = Event()
        self.error = None

    def run(self, project, settings, *, progress, cancelled, log, stage_changed):
        assert str(project.project_root) == settings["_fpvs_project_root"]
        stage_changed(trial_processing.TrialStage.CHECK)
        progress(0, 3, "Checking repeat.bdf")

        def proceed(gate):
            assert gate.wait(7), "Main window stopped dispatching events"
            if cancelled():
                raise CancelledError
            if self.error:
                raise ValueError(self.error)

        proceed(self.process)
        stage_changed(trial_processing.TrialStage.PROCESS)
        progress(1, 3, "Processing P01 / Faces / repetition 1")
        proceed(self.export)
        stage_changed(trial_processing.TrialStage.PUBLISH)
        progress(2, 3, "Publishing results")
        proceed(self.publish)
        progress(3, 3, "Exported 1 participant-condition results.")
        return {"outputs": [{"participant": "P01", "condition": "Faces"}]}


@pytest.fixture
def run(qtbot, trial_window, monkeypatch):
    run = TrialRun()
    monkeypatch.setattr(trial_processing, "run_trial_recordings", run.run)
    yield run
    # Release a held worker even if an assertion fails while its host is open.
    run.process.set()
    run.export.set()
    run.publish.set()
    qtbot.waitUntil(lambda: not trial_window._run_active)


def _start(qtbot, window):
    qtbot.mouseClick(window.btn_start, Qt.LeftButton)
    qtbot.waitUntil(lambda: "repeat.bdf" in window.processing_current_file_label.text())
    assert window.workspace_stack.currentWidget() is window.processing_page
    assert QApplication.activeModalWidget() is None
    assert window.isEnabled() and window.windowFlags() & Qt.WindowMinimizeButtonHint
    assert window.btn_start.text() == "Stop Processing"


def _stage_states(window):
    return [
        window.processing_page.findChild(QLabel, f"trial_stage_{index}").property("state")
        for index in range(3)
    ]


def test_minimize_restore_and_complete_trial_run(qtbot, trial_window, run, monkeypatch):
    win = trial_window
    win.resize(1200, 800)
    _start(qtbot, win)
    assert _stage_states(win) == ["current", "pending", "pending"]
    assert win.btn_start.isVisibleTo(win)
    assert win.rect().contains(win.btn_start.mapTo(win, win.btn_start.rect().bottomRight()))

    win.showMinimized()
    qtbot.waitUntil(win.isMinimized)
    run.process.set()
    qtbot.waitUntil(lambda: "repetition 1" in win.processing_current_file_label.text())
    assert win.isMinimized() and _stage_states(win) == ["complete", "current", "pending"]
    assert win.progress_bar.value() > 0

    win.showNormal()
    qtbot.waitExposed(win)
    win.resize(1280, 900)
    assert win.workspace_stack.currentWidget() is win.processing_page
    run.export.set()
    qtbot.waitUntil(lambda: _stage_states(win) == ["complete", "complete", "current"])
    assert win.rect().contains(win.btn_start.mapTo(win, win.btn_start.rect().bottomRight()))
    win.showMinimized()
    run.publish.set()
    qtbot.waitUntil(lambda: not win._run_active)
    assert win.isMinimized() and QApplication.activeModalWidget() is None
    win.showNormal()
    qtbot.waitExposed(win)
    assert win._last_job_success and win.last_run_label.isVisibleTo(win)
    assert win.workspace_stack.currentWidget() is win.homeWidget
    assert win.btn_start.text() == "Start Processing" and win.btn_start.isEnabled()
    opened = []
    monkeypatch.setattr(run_outcome, "open_path_in_file_manager", lambda path: opened.append(path) or True)
    qtbot.mouseClick(win.last_run_output_button, Qt.LeftButton)
    assert opened == [str(win.currentProject.subfolders["excel"])]


def test_cancel_failure_and_restart_in_the_same_project(qtbot, trial_window, run, monkeypatch):
    win = trial_window
    _start(qtbot, win)
    # Exercise the normal Stop button and the two answers to its confirmation.
    answers = iter((QMessageBox.No, QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: next(answers))
    qtbot.mouseClick(win.btn_start, Qt.LeftButton)
    assert not win._cancel_requested and win.btn_start.isEnabled()
    qtbot.mouseClick(win.btn_start, Qt.LeftButton)
    assert win._cancel_requested and not win.btn_start.isEnabled()
    run.process.set()
    qtbot.waitUntil(lambda: not win._run_active)
    assert not win._last_job_success and "cancel" in win.last_run_label.text().lower()

    run.process.clear()
    _start(qtbot, win)
    assert _stage_states(win) == ["current", "pending", "pending"]
    run.error = "Electrode file changed"
    win.showMinimized()
    run.process.set()
    qtbot.waitUntil(lambda: not win._run_active)
    assert win.isMinimized() and QApplication.activeModalWidget() is None
    win.showNormal()
    qtbot.waitExposed(win)
    assert not win._last_job_success and run.error in win.last_run_label.text()
    assert win.btn_start.isEnabled() and win.workspace_stack.currentWidget() is win.homeWidget
