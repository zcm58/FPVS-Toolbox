"""Run source inspection and publication off the desktop thread while the review waits."""

import logging

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import QProgressDialog

logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())


class _SourceRegistrationSignals(QObject):
    finished = Signal(object)


class _SourceRegistrationJob(QRunnable):
    """Run filesystem inspection/publication without accessing widgets."""

    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.signals = _SourceRegistrationSignals()

    def run(self):
        try:
            result = self.operation()
        except Exception as exc:  # noqa: BLE001 - worker boundary must always release the progress dialog.
            logger.exception("source_participant_registration_worker_failed")
            self.signals.finished.emit((False, str(exc)))
        else:
            self.signals.finished.emit((True, result))


class _SourceRegistrationProgress(QProgressDialog):
    def reject(self):
        # Publication cannot be abandoned once the atomic append has started.
        return None

    def closeEvent(self, event):  # noqa: N802 - Qt override
        event.ignore()


def run_source_registration_work(host, operation, label):
    """Keep the caller's review sequence while Qt continues handling events."""
    progress = _SourceRegistrationProgress(label, "", 0, 0, host)
    progress.setWindowTitle("Source participants")
    progress.setWindowFlag(Qt.WindowCloseButtonHint, False)
    progress.setCancelButton(None)
    progress.setWindowModality(Qt.WindowModal)
    progress.setMinimumDuration(0)
    progress.setAutoClose(False)
    progress.setAutoReset(False)
    outcome = []
    job = _SourceRegistrationJob(operation)

    def finished(value):
        outcome.append(value)
        progress.accept()

    job.signals.finished.connect(finished, Qt.QueuedConnection)
    QTimer.singleShot(0, lambda: QThreadPool.globalInstance().start(job))
    progress.exec()
    progress.deleteLater()
    if not outcome:
        raise RuntimeError("Source registration did not finish. Reopen the project before trying again.")
    success, result = outcome[0]
    if not success:
        raise RuntimeError(result)
    return result
