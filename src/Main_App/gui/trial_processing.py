"""Desktop lifetime and progress for a mapped-repetition Start Processing run."""
from concurrent.futures import CancelledError
import logging

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QMessageBox

from Main_App.processing.trial_processing import TrialStage
from . import shell_status
from .run_outcome import present_trial_outcome
from .trial_progress_stages import TrialProgressStages


class _TrialWorker(QThread):
    progress = Signal(int, int, str)
    stage_changed = Signal(int)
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
                stage_changed=self.stage_changed.emit,
                cancelled=self.isInterruptionRequested, log=self.message.emit,
            )
        except CancelledError:
            self.cancelled = True
        except Exception as exc:
            logging.getLogger(__name__).exception("Trial recording processing failed")
            self.failure = str(exc) or type(exc).__name__


class _TrialProgress(QObject):
    def __init__(self, host, project, settings, rows):
        super().__init__(host)
        self.host = host
        self.worker = _TrialWorker(self, project, settings)
        shell_status.prepare_processing_activity(host, [])
        self.stages = TrialProgressStages(host.processing_page)
        host.processing_page.layout().insertWidget(1, self.stages)
        host.processing_title_label.setText("Processing trial recordings")
        result_count = len({(r.participant, r.condition) for r in rows})
        host.processing_message_label.setText(
            f"{len(rows)} trial recording{'s' if len(rows) != 1 else ''}  ·  "
            f"{result_count} participant-condition result{'s' if result_count != 1 else ''}"
        )
        host.processing_files_card.hide()
        host.processing_status_title_label.setText("Overall progress")
        host.processing_current_file_label.setText("Reading the trial roster…")
        host.processing_current_file_label.show()
        host.progress_bar.setAccessibleName("Overall trial processing progress")
        host.last_run_panel.hide()
        self.worker.stage_changed.connect(self.update_stage)
        self.worker.progress.connect(self.update_progress)
        self.worker.message.connect(self.log)
        self.worker.finished.connect(self.finish)

    def start(self):
        self.host._busy_start()
        self.host.btn_start.setText("Stop Processing")
        self.host.btn_start.setEnabled(True)
        self.worker.start()

    def cancel(self):
        self.host._cancel_requested = True
        self.host.btn_start.setText("Stopping…")
        self.host.btn_start.setEnabled(False)
        self.worker.requestInterruption()

    @Slot(int)
    def update_stage(self, value):
        stage = TrialStage(value)
        self.stages.set_stage(stage)
        if stage == TrialStage.PUBLISH:
            self.host.processing_current_file_label.setText("Saving the results and run record…")

    @Slot(str)
    def log(self, message):
        self.host.log(message)

    @Slot(int, int, str)
    def update_progress(self, current, total, label):
        self.host.progress_bar.setRange(0, total)
        self.host.progress_bar.setValue(current)
        self.host.processing_current_file_label.setText(label)

    @Slot()
    def finish(self):
        from .processing_workflows import _reset_failed_start
        host = self.host
        host._last_job_success = self.worker.result is not None
        host._run_had_successful_export = host._last_job_success
        host._trial_processing = None
        self.stages.hide()
        host.processing_page.layout().removeWidget(self.stages)
        self.stages.deleteLater()
        host.progress_bar.setAccessibleName("")
        _reset_failed_start(host)
        if self.worker.failure:
            message = f"Trial processing failed. {self.worker.failure}"
            host.log(message, level=logging.ERROR)
        elif self.worker.cancelled:
            message = "Trial processing cancelled."
            host.log(message)
        else:
            count = len(self.worker.result["outputs"])
            message = f"Exported {count} participant-condition result{'s' if count != 1 else ''}."
            host.log(message)
        present_trial_outcome(host, message, self.worker.project, success=host._last_job_success)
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
        controller = _TrialProgress(host, project, settings, rows)
        host._trial_processing = controller
        host._run_active = True
        controller.start()
    except (OSError, ValueError) as exc:
        _reset_failed_start(host)
        QMessageBox.warning(host, "Trial processing unavailable", str(exc))
