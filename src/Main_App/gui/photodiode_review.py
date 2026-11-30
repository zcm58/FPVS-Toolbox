"""Read-only review of physical display transitions on the recording clock."""
from __future__ import annotations

from collections import Counter
from functools import partial
import logging
from pathlib import Path
from statistics import median
from threading import Event

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QSpinBox, QTableView, QWidget,
)

from Main_App.gui.components import (
    AppDialog, PathPickerRow, SurfaceSize, make_action_button, make_action_row, make_form_layout,
)
from Main_App.io.file_filters import EEG_RECORDING_FILTER
from Main_App.io.photodiode_export import write_photodiode_csv
from Main_App.projects import resolve_active_project_root


logger = logging.getLogger(__name__)


def _inspect(path):
    from Main_App.io.photodiode_recording import inspect_photodiode_source

    return inspect_photodiode_source(path)


def _analyze(path, **options):
    from Main_App.io.photodiode_recording import review_photodiode

    report = review_photodiode(path, **options)
    counts = Counter(row.status for row in report.matches)
    delays = [row.latency_ms for row in report.matches if row.status == "matched"]
    summary = f"{counts['matched']:,} matched · {counts['missing']:,} missing · {counts['ambiguous']:,} ambiguous."
    if delays:
        summary += f" Median matched latency {median(delays):.3f} ms."
    return report, f"{summary} {report.edge_count:,} edges. Channel range {report.minimum_uv:g} to {report.maximum_uv:g} µV."


class _Signals(QObject):
    completed = Signal(object, str)


class _Job(QRunnable):
    def __init__(self, operation, cancel):
        super().__init__()
        self.operation = operation
        self.cancel = cancel
        self.signals = _Signals()

    def run(self):
        try:
            result = self.operation()
        except InterruptedError:
            self.signals.completed.emit(None, "Review canceled.")
        except Exception as exc:  # Worker boundary: always release the dialog controls.
            logger.warning("photodiode_review_failed", exc_info=True)
            self.signals.completed.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.completed.emit(result, "")


class _Matches(QAbstractTableModel):
    headers = ("Marker sample", "Result", "Edge sample", "Latency (ms)", "Candidate edges")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = ()

    def replace(self, rows=()):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role != Qt.DisplayRole:
            return None
        row = self.rows[index.row()]
        values = (row.marker_sample, row.status.capitalize(), row.edge_sample,
                  None if row.latency_ms is None else f"{row.latency_ms:.3f}", row.candidate_count)
        value = values[index.column()]
        return "—" if value is None else str(value)


class PhotodiodeReview(AppDialog):
    def __init__(self, parent=None):
        super().__init__("Photodiode Timing", parent, size=SurfaceSize(760, 560, 620, 460))
        self._job = None
        self._source = None
        self._report = None
        self._path = None
        self._folder = resolve_active_project_root(None, current_project=getattr(parent, "currentProject", None))
        self.picker = PathPickerRow("Choose recording…", self, placeholder="BioSemi BDF or BrainVision header")
        self.picker.button.clicked.connect(self.choose_source)
        self.root_layout.addWidget(self.picker)

        self.fields = QWidget(self)
        form = make_form_layout()
        self.fields.setLayout(form)
        self.channel = QComboBox()
        self.channel.setPlaceholderText("Choose the channel wired to the photodiode")
        self.code = QSpinBox()
        self.code.setRange(1, 16777215)
        self.polarity = QComboBox()
        self.polarity.addItem("Rising (low to high)", "rising")
        self.polarity.addItem("Falling (high to low)", "falling")
        form.addRow("Photodiode channel", self.channel)
        form.addRow("Trigger code", self.code)
        form.addRow("Light onset", self.polarity)
        self.low, self.high = QLineEdit(), QLineEdit()
        self.low.setPlaceholderText("Lower threshold")
        self.high.setPlaceholderText("Upper threshold")
        self.low.setAccessibleName("Lower threshold in microvolts")
        self.high.setAccessibleName("Upper threshold in microvolts")
        self.low.setToolTip("Use the measured dark and bright levels to choose two thresholds inside the signal range.")
        self.high.setToolTip(self.low.toolTip())
        self._add_range(form, "Sensor thresholds (µV)", self.low, self.high)
        self.minimum, self.maximum = QDoubleSpinBox(), QDoubleSpinBox()
        for field, name, initial in ((self.minimum, "Earliest latency", 0), (self.maximum, "Latest latency", 100)):
            field.setAccessibleName(name + " in milliseconds")
            field.setToolTip("Positive latency places the light transition after the recorded trigger.")
            field.setRange(-60000, 60000)
            field.setDecimals(3)
            field.setValue(initial)
        self._add_range(form, "Latency window (ms)", self.minimum, self.maximum)
        self.root_layout.addWidget(self.fields)

        self.feedback = QLabel(self)
        self.feedback.setTextFormat(Qt.PlainText)
        self.feedback.setWordWrap(True)
        self.root_layout.addWidget(self.feedback)
        self.table = QTableView(self)
        self.table.setAccessibleName("Trigger-to-light timing by marker")
        self.model = _Matches(self.table)
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.root_layout.addWidget(self.table, 1)
        self.analyze = make_action_button("Review timing", variant="primary", parent=self)
        self.analyze.clicked.connect(self.review)
        self.save = make_action_button("Save CSV…", parent=self)
        self.save.clicked.connect(self.save_report)
        close = make_action_button("Close", parent=self)
        close.clicked.connect(self.reject)
        self.root_layout.addWidget(make_action_row((self.analyze, self.save, close), parent=self))
        for signal in (self.channel.currentIndexChanged, self.code.valueChanged, self.polarity.currentIndexChanged,
                       self.low.textChanged, self.high.textChanged, self.minimum.valueChanged, self.maximum.valueChanged):
            signal.connect(self.clear_result)
        self._controls()

    @staticmethod
    def _add_range(form, label, left, right):
        fields = QHBoxLayout()
        fields.addWidget(left)
        fields.addWidget(QLabel("to"))
        fields.addWidget(right)
        form.addRow(label, fields)

    def _controls(self):
        idle = self._job is None
        self.picker.setEnabled(idle)
        self.fields.setEnabled(idle and self._source is not None)
        self.analyze.setEnabled(idle and self._source is not None and self.channel.currentIndex() >= 0)
        self.save.setEnabled(idle and self._report is not None)

    @Slot()
    def clear_result(self):
        self._report = None
        self.model.replace()
        self.feedback.clear()
        self._controls()

    def _start(self, operation, cancel, slot):
        self._job = _Job(operation, cancel)
        self._job.signals.completed.connect(slot, Qt.QueuedConnection)
        self._controls()
        QThreadPool.globalInstance().start(self._job)

    @Slot()
    def choose_source(self):
        name, _ = QFileDialog.getOpenFileName(self, "Choose a recording", str(self._folder or ""), EEG_RECORDING_FILTER)
        if not name:
            return
        self._path = Path(name)
        self._folder = self._path.parent
        self._source = None
        self.channel.clear()
        self.low.clear()
        self.high.clear()
        self.clear_result()
        self.picker.line_edit.setText(str(self._path))
        self.feedback.setText("Reading recording channels…")
        self._start(partial(_inspect, self._path), Event(), self._inspected)

    @Slot(object, str)
    def _inspected(self, source, error):
        self._job = None
        self._source = source
        if source is not None:
            self.code.setMaximum(131071 if source.path.suffix.lower() == ".bdf" else 16777215)
            self.channel.addItems(source.channels)
            self.channel.setCurrentIndex(-1)
        self.feedback.setText(error or (f"{source.sfreq:g} Hz · {source.n_samples:,} samples" if source else ""))
        self._controls()

    @Slot()
    def review(self):
        self.clear_result()
        try:
            low, high = float(self.low.text()), float(self.high.text())
        except ValueError:
            self.feedback.setText("Enter both sensor thresholds in microvolts.")
            return
        cancel = Event()
        operation = partial(
            _analyze, self._path, channel=self.channel.currentText(), marker_code=self.code.value(),
            low_uv=low, high_uv=high, polarity=self.polarity.currentData(),
            min_delay_ms=self.minimum.value(), max_delay_ms=self.maximum.value(), should_cancel=cancel.is_set,
            expected_source=self._source,
        )
        self.feedback.setText("Checking the recording for light transitions…")
        self._start(operation, cancel, self._reviewed)

    @Slot(object, str)
    def _reviewed(self, result, error):
        self._job = None
        if result is None:
            self.feedback.setText(error)
        else:
            self._report, summary = result
            self.model.replace(self._report.matches)
            self.feedback.setText(summary)
        self._controls()

    @Slot()
    def save_report(self):
        destination, _ = QFileDialog.getSaveFileName(
            self, "Save a new timing report", str(self._path.with_name(self._path.stem + "-photodiode.csv")),
            "CSV report (*.csv)", options=QFileDialog.DontConfirmOverwrite,
        )
        if destination:
            self.feedback.setText("Saving the timing report…")
            self._start(partial(write_photodiode_csv, Path(destination), self._report), Event(), self._saved)

    @Slot(object, str)
    def _saved(self, _value, error):
        self._job = None
        self.feedback.setText(error or "Timing report saved.")
        self._controls()

    def done(self, result):
        if self._job is not None:
            self._job.cancel.set()
        super().done(result)
