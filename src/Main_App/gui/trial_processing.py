"""Desktop lifetime and progress for a mapped-repetition Start Processing run."""
from concurrent.futures import CancelledError
import logging

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtWidgets import QMessageBox, QProgressDialog


class _TrialWorker(QThread):
    progress = Signal(int, int, str)
    message = Signal(str)

    def __init__(self, host, project, settings):
        super().__init__(host)
        self.project = project
        self.settings = settings
        self.result = None
        self.failure = None
        self.cancelled = False

    def run(self):
        from Main_App.processing.trial_processing import run_trial_recordings
        try:
            self.result = run_trial_recordings(
                self.project, self.settings, progress=self.progress.emit,
                cancelled=self.isInterruptionRequested, log=self.message.emit,
            )
        except CancelledError:
            self.cancelled = True
        except Exception as exc:
            logging.getLogger(__name__).exception("Trial recording processing failed")
            self.failure = str(exc)


class _TrialProgress(QObject):
    def __init__(self, host, project, settings):
        super().__init__(host)
        self.host = host
        self.worker = _TrialWorker(self, project, settings)
        self.dialog = QProgressDialog("Checking trial recordings…", "Cancel", 0, 0, host)
        self.dialog.setWindowTitle("Processing trial recordings")
        self.dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self.dialog.setAutoClose(False)
        self.dialog.setAutoReset(False)
        self.dialog.canceled.connect(self.worker.requestInterruption)
        self.worker.progress.connect(self.update_progress)
        self.worker.message.connect(self.log)
        self.worker.finished.connect(self.finish)

    @Slot(str)
    def log(self, message):
        self.host.log(message)

    @Slot(int, int, str)
    def update_progress(self, current, total, label):
        self.dialog.setMaximum(total)
        self.dialog.setValue(current)
        self.dialog.setLabelText(label)

    @Slot()
    def finish(self):
        from .processing_workflows import _reset_failed_start
        self.dialog.close()
        self.dialog.deleteLater()
        host = self.host
        host._last_job_success = self.worker.result is not None
        host._run_had_successful_export = host._last_job_success
        host._trial_processing = None
        _reset_failed_start(host)
        if self.worker.failure:
            host.log(self.worker.failure, level=logging.ERROR)
            QMessageBox.warning(host, "Trial processing failed", self.worker.failure)
        elif self.worker.cancelled:
            host.log("Trial processing cancelled.")
        else:
            host.log(f"Exported {len(self.worker.result['outputs'])} participant-condition results.")
        self.deleteLater()


def start_trial_processing(host):
    from .hardware_selection import ensure_project_hardware_ready
    from .processing_workflows import _reset_failed_start
    from Main_App.projects.trial_recordings import trial_rows_for_project

    host._last_job_success = False
    host._run_had_successful_export = False
    host._last_run_outcome = None
    host._cancel_requested = False
    try:
        project = host.currentProject
        rows = trial_rows_for_project(project)
        if not ensure_project_hardware_ready(host, [row.path for row in rows]):
            _reset_failed_start(host)
            return
        settings = host._build_validated_params()
        if settings is None:
            _reset_failed_start(host)
            return
        settings["_fpvs_project_root"] = str(project.project_root)
        controller = _TrialProgress(host, project, settings)
        host._trial_processing = controller
        host._run_active = True
        controller.dialog.show()
        controller.worker.start()
    except (OSError, ValueError) as exc:
        _reset_failed_start(host)
        QMessageBox.warning(host, "Trial processing unavailable", str(exc))
