"""Desktop entry point for the package's archived-study processing workflows."""
from concurrent.futures import CancelledError
import logging
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QProgressBar

from Main_App.gui.components import (
    AppDialog, PathPickerRow, SurfaceSize, make_action_button, make_form_layout, show_info, show_warning,
)
from Main_App.gui.open_paths import open_path_in_file_manager
from Main_App.validation.published_replay import run_published_replay
from Main_App.validation.studies import STUDIES

logger = logging.getLogger(__name__)


class _ReplayWorker(QThread):
    progressed = Signal(int, int, str)

    def __init__(self, args, kwargs, parent):
        super().__init__(parent)
        self.args = args
        self.kwargs = kwargs
        self.output = None
        self.error = ""
        self.cancelled = False

    def run(self):
        try:
            self.output = run_published_replay(
                *self.args, **self.kwargs, cancelled=self.isInterruptionRequested, progress=self.progressed.emit,
            )
        except CancelledError:
            self.cancelled = True
        except Exception as exc:  # A failed scientific job must hand control back to the desktop.
            logger.exception("published_study_replay_failed study=%s", self.args[0])
            self.error = str(exc) or type(exc).__name__


class PublishedStudyDialog(AppDialog):
    def __init__(self, project_root, parent=None):
        super().__init__("Reproduce published study", parent, size=SurfaceSize(600, 350))
        self.project_root = Path(project_root)
        self.worker = None
        self.output = None
        form = make_form_layout()
        self.study = QComboBox(self)
        for key, study in STUDIES.items():
            self.study.addItem(study.title, key)
        form.addRow("Study", self.study)
        self.input_folder = PathPickerRow("Browse…", self, placeholder="Select the archive folder", read_only=False)
        form.addRow("Study files", self.input_folder)
        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        self.hint.setOpenExternalLinks(True)
        form.addRow("", self.hint)
        self.participant = QLineEdit(self)
        self.participant.setMaxLength(8)
        form.addRow("Participant", self.participant)
        self.condition = QComboBox(self)
        self.condition.addItems(["50", "51", "both"])
        form.addRow("Condition", self.condition)
        self.recipe = QComboBox(self)
        self.recipe.addItem("Released code · resample, then filter at 0.1–30 Hz", "released_code")
        self.recipe.addItem("Paper · repair, filter at 0.1–100 Hz, then resample", "paper_order_100hz")
        form.addRow("Preprocessing", self.recipe)
        self.form = form
        self.root_layout.addLayout(form)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.root_layout.addWidget(self.status)
        self.bar = QProgressBar(self)
        self.bar.hide()
        self.root_layout.addWidget(self.bar)
        self.root_layout.addStretch()
        actions = QHBoxLayout()
        self.open_folder = make_action_button("Open results folder", parent=self)
        self.open_folder.hide()
        actions.addWidget(self.open_folder)
        actions.addStretch()
        self.close_button = make_action_button("Close", parent=self)
        self.run_button = make_action_button("Run study", variant="primary", parent=self)
        actions.addWidget(self.close_button)
        actions.addWidget(self.run_button)
        self.root_layout.addLayout(actions)
        self.study.currentIndexChanged.connect(self._change_study)
        self.input_folder.button.clicked.connect(self._browse)
        self.input_folder.line_edit.textChanged.connect(self._update_run)
        self.open_folder.clicked.connect(self._open_output)
        self.run_button.clicked.connect(self._start)
        self.close_button.clicked.connect(self.reject)
        self._change_study()

    def _change_study(self):
        key = self.study.currentData()
        study = STUDIES[key]
        self.hint.setText(f'{study.input_hint} <a href="{study.archive}">Study archive</a>')
        self.input_folder.line_edit.clear()
        self.participant.clear()
        self.participant.setPlaceholderText("Leave empty for the complete available cohort")
        if key == "rifon_2026":
            self.participant.setText("301")
            self.participant.setPlaceholderText("301–320 or all")
        participant_hints = {
            "rifon_2026": "Enter 301–320 or all.",
            "derosa_2022": "Enter an analyzed participant index (1–29), or leave blank for all.",
        }
        self.participant.setToolTip(participant_hints.get(key, "Enter a published ID or leave blank for all."))
        self.form.setRowVisible(self.condition, key == "rifon_2026")
        self.recipe.setCurrentIndex(0)
        self.form.setRowVisible(self.recipe, key == "mazancieux_2026")
        self.open_folder.hide()
        self.output = None
        self.status.clear()
        self._update_run()

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose extracted study files", self.input_folder.line_edit.text())
        if folder:
            self.input_folder.line_edit.setText(folder)

    def _update_run(self):
        self.run_button.setEnabled(self.worker is None and bool(self.input_folder.line_edit.text().strip()))

    def _start(self):
        if self.worker is not None:
            return
        source = self.input_folder.line_edit.text().strip()
        if not source or not Path(source).is_dir():
            self.status.setText("Choose an existing folder containing the extracted study files.")
            return
        self.output = None
        self.open_folder.hide()
        key = self.study.currentData()
        participant = self.participant.text().strip()
        settings = {"participant": participant or None}
        if key == "rifon_2026":
            settings["participant"] = participant or "all"
            settings["condition"] = self.condition.currentText()
        if key == "mazancieux_2026":
            settings["recipe"] = self.recipe.currentData()
        self.worker = _ReplayWorker((key, source, self.project_root), settings, self)
        self.worker.progressed.connect(self._progress)
        self.worker.finished.connect(self._finished)
        for widget in (self.study, self.participant, self.condition, self.recipe, self.input_folder):
            widget.setEnabled(False)
        self._update_run()
        self.close_button.setText("Cancel")
        self.status.setText("Checking study inputs…")
        self.bar.setRange(0, 0)
        self.bar.show()
        self.worker.start()

    def _progress(self, done, total, message):
        if self.worker is not None and not self.worker.isInterruptionRequested():
            self.status.setText(message)
            self.bar.setRange(0, total)
            self.bar.setValue(done)

    def _finished(self):
        worker, self.worker = self.worker, None
        self.bar.hide()
        self.close_button.setText("Close")
        self.close_button.setEnabled(True)
        for widget in (self.study, self.participant, self.condition, self.recipe, self.input_folder):
            widget.setEnabled(True)
        if worker.output:
            self.output = worker.output
            self.open_folder.show()
            self.status.setText(f"Results saved in {self.output}")
        elif worker.cancelled:
            self.status.setText("Study run cancelled.")
        else:
            self.status.setText(worker.error)
        worker.deleteLater()
        self._update_run()

    def _open_output(self):
        try:
            if not self.output or not open_path_in_file_manager(self.output):
                raise OSError("The results folder could not be opened.")
        except OSError as exc:
            show_warning(self, "Open results folder", str(exc))

    def reject(self):
        if self.worker is None:
            super().reject()
        else:
            self.worker.requestInterruption()
            self.close_button.setEnabled(False)
            self.status.setText("Stopping after the current operation…")

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


def open_published_study(host):
    project = getattr(host, "currentProject", None)
    if project is None:
        show_info(host, "Reproduce published study", "Open or create a Toolbox project to save the study results.")
        return
    dialog = PublishedStudyDialog(project.project_root, host)
    dialog.exec()
    dialog.deleteLater()
