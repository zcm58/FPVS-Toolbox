"""Review recorded light timing and open its single workbook."""
from __future__ import annotations

from collections import Counter
from functools import partial
import logging
from math import isfinite
from pathlib import Path
import stat
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QToolButton, QWidget,
)

from Main_App.gui.components import (
    AppDialog, PathPickerRow, SurfaceSize, ToolInfoContent, make_action_button, make_action_row,
    make_form_layout, show_tool_info,
)
from Main_App.gui.open_paths import open_path_in_file_manager
from Main_App.io.file_filters import EEG_RECORDING_FILTER
from Main_App.io.photodiode_export import write_photodiode_workbook
from Main_App.projects import resolve_active_project_root


logger = logging.getLogger(__name__)
_BIOSEMI = (
    "On an ActiveTwo or Active2.5, the BioSemi photo sensor connects to the A/D box’s Ergo input. "
    "On an ActiveThree, the A3 photo sensor connects to an AUX input. Select its recorded voltage channel."
)
_BRAIN_PRODUCTS = (
    "The Brain Products Photo Sensor connects to a compatible amplifier AUX input. "
    "Select the AUX voltage channel recorded in BrainVision Recorder. A StimTrak trigger alone contains no light waveform."
)
_GUIDE = ToolInfoContent(
    key="photodiode_setup", title="Light sensor setup",
    html=f"<p>Place the sensor over the flashing screen patch. Record its voltage and the experiment’s event "
         f"markers together. During a test flash, note the sensor channel, whether its voltage rises or falls, "
         f"and the event code sent by the experiment.</p>"
         f"<h3>BioSemi</h3><p>{_BIOSEMI}</p><h3>Brain Products</h3><p>{_BRAIN_PRODUCTS}</p>",
    size=SurfaceSize(580, 390, 420, 280),
)


def _inspect(path):
    from Main_App.io.photodiode_recording import inspect_photodiode_source

    return inspect_photodiode_source(path, include_marker_codes=True)


def _create_report(path, destination, **options):
    from Main_App.io.photodiode_recording import review_photodiode

    if destination.exists():
        raise FileExistsError(f"{destination.name} already exists. Choose a new name for this report.")
    report = review_photodiode(path, **options)
    counts = Counter(row.status for row in report.matches)
    if options["should_cancel"]():
        raise InterruptedError
    write_photodiode_workbook(destination, report, should_cancel=options["should_cancel"])
    summary = (f"{counts['matched']:,} of {len(report.matches):,} markers matched a light change. "
               f"{counts['missing']:,} missing, {counts['ambiguous']:,} ambiguous.")
    return destination, destination.lstat(), summary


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
        except Exception as exc:  # Release the dialog controls after every backend failure.
            logger.warning("photodiode_review_failed", exc_info=True)
            self.signals.completed.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.completed.emit(result, "")


class PhotodiodeReview(AppDialog):
    def __init__(self, parent=None):
        super().__init__("Photodiode Timing", parent, size=SurfaceSize(680, 460, 540, 380))
        self._job = None
        self._source = None
        self._published = None
        self._path = None
        self._folder = resolve_active_project_root(None, current_project=getattr(parent, "currentProject", None))
        self.picker = PathPickerRow("Choose recording…", self, placeholder="BioSemi BDF or BrainVision header")
        self.picker.button.clicked.connect(self.choose_source)
        self.root_layout.addWidget(self.picker)
        self.setup_help = make_action_button("Sensor setup…", compact=True, parent=self)
        self.setup_help.clicked.connect(lambda: show_tool_info(self, _GUIDE))
        self.root_layout.addWidget(self.setup_help, 0, Qt.AlignLeft)
        self.guidance = QLabel("Choose the recording that contains the light sensor signal and event markers.", self)
        self.guidance.setWordWrap(True)
        self.root_layout.addWidget(self.guidance)

        self.fields = QWidget(self)
        form = make_form_layout()
        self.fields.setLayout(form)
        self.channel = QComboBox()
        self.channel.setPlaceholderText("Choose the channel wired to the sensor")
        self.code = QComboBox()
        self.code.setEditable(True)
        self.code.setInsertPolicy(QComboBox.NoInsert)
        self.code_validator = QIntValidator(1, 16777215, self.code)
        self.code.setValidator(self.code_validator)
        self.code.lineEdit().setPlaceholderText("Choose or enter the trigger code for the flash")
        self.polarity = QComboBox()
        self.polarity.setPlaceholderText("Choose how the sensor voltage changes")
        self.polarity.addItem("Voltage rises", "rising")
        self.polarity.addItem("Voltage falls", "falling")
        self.polarity.setCurrentIndex(-1)
        form.addRow("Light sensor channel", self.channel)
        form.addRow("Experiment event marker", self.code)
        form.addRow("When the screen brightens", self.polarity)

        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("Detection settings")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.advanced_toggle.setArrowType(Qt.RightArrow)
        form.addRow(self.advanced_toggle)
        self.advanced = QWidget()
        advanced_form = make_form_layout()
        self.advanced.setLayout(advanced_form)
        self.manual = QCheckBox("Enter light thresholds manually")
        self.manual.setToolTip("Leave off to estimate thresholds from the recorded light levels.")
        advanced_form.addRow(self.manual)
        self.low, self.high = QLineEdit(), QLineEdit()
        self.low.setPlaceholderText("Lower threshold")
        self.high.setPlaceholderText("Upper threshold")
        self.low.setAccessibleName("Lower threshold in microvolts")
        self.high.setAccessibleName("Upper threshold in microvolts")
        threshold_row = self._range(self.low, self.high)
        threshold_row.setEnabled(False)
        self.manual.toggled.connect(threshold_row.setEnabled)
        advanced_form.addRow("Light thresholds (µV)", threshold_row)
        self.minimum, self.maximum = QDoubleSpinBox(), QDoubleSpinBox()
        for field, name, initial in ((self.minimum, "Earliest delay", 0), (self.maximum, "Latest delay", 100)):
            field.setAccessibleName(name + " in milliseconds")
            field.setToolTip("Positive values place the light change after the trigger.")
            field.setRange(-60000, 60000)
            field.setDecimals(3)
            field.setValue(initial)
        advanced_form.addRow("Delay from marker (ms)", self._range(self.minimum, self.maximum))
        form.addRow(self.advanced)
        self.advanced.hide()
        self.advanced_toggle.toggled.connect(self.advanced.setVisible)
        self.advanced_toggle.toggled.connect(
            lambda shown: self.advanced_toggle.setArrowType(Qt.DownArrow if shown else Qt.RightArrow))
        self.root_layout.addWidget(self.fields)

        self.feedback = QLabel(self)
        self.feedback.setTextFormat(Qt.PlainText)
        self.feedback.setWordWrap(True)
        self.root_layout.addWidget(self.feedback)
        self.root_layout.addStretch(1)
        self.analyze = make_action_button("Create report…", variant="primary", parent=self)
        self.analyze.clicked.connect(self.review)
        self.open_report = make_action_button("Open report", parent=self)
        self.open_report.clicked.connect(self.open_saved_report)
        close = make_action_button("Close", parent=self)
        close.clicked.connect(self.reject)
        self.root_layout.addWidget(make_action_row((self.analyze, self.open_report, close), parent=self))
        for signal in (self.channel.currentIndexChanged, self.code.currentTextChanged, self.polarity.currentIndexChanged,
                       self.manual.toggled, self.low.textChanged, self.high.textChanged,
                       self.minimum.valueChanged, self.maximum.valueChanged):
            signal.connect(self.clear_result)
        self._controls()

    @staticmethod
    def _range(left, right):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(left)
        layout.addWidget(QLabel("to"))
        layout.addWidget(right)
        return row

    def _controls(self):
        idle = self._job is None
        self.picker.setEnabled(idle)
        self.fields.setEnabled(idle and self._source is not None)
        self.analyze.setEnabled(idle and self._source is not None and self.channel.currentIndex() >= 0
                                and self.polarity.currentIndex() >= 0 and self.code.lineEdit().hasAcceptableInput())
        self.open_report.setEnabled(idle and self._published is not None)

    @Slot()
    def clear_result(self):
        self._published = None
        self.open_report.setToolTip("")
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
        self.code.clear()
        self.polarity.setCurrentIndex(-1)
        self.low.clear()
        self.high.clear()
        self.manual.setChecked(False)
        self.minimum.setValue(0)
        self.maximum.setValue(100)
        self.advanced_toggle.setChecked(False)
        self.clear_result()
        self.picker.line_edit.setText(str(self._path))
        self.guidance.setText(_BIOSEMI if self._path.suffix.lower() == ".bdf" else _BRAIN_PRODUCTS)
        self.feedback.setText("Reading channels and event markers…")
        self._start(partial(_inspect, self._path), Event(), self._inspected)

    @Slot(object, str)
    def _inspected(self, source, error):
        self._job = None
        self._source = source
        if source is not None:
            is_bdf = source.path.suffix.lower() == ".bdf"
            self.code_validator.setTop(131071 if is_bdf else 16777215)
            self.channel.addItems(source.channels)
            self.channel.setCurrentIndex(-1)
            self.code.addItems([str(code) for code in source.marker_codes])
            self.code.setCurrentIndex(-1)
            self.code.setToolTip("Suggestions are from the start of the recording. You can enter a later code."
                                 if is_bdf else "Choose the recorded Stimulus/S code for the flash.")
            self.code.lineEdit().setPlaceholderText("Code from recording start, or enter a code" if is_bdf else
                                                    "Choose or enter the trigger code for the flash")
        self.feedback.setText(error)
        self._controls()

    @Slot()
    def review(self):
        low = high = None
        if self.manual.isChecked():
            try:
                low, high = float(self.low.text()), float(self.high.text())
            except ValueError:
                low = high = None
            if low is None or not (isfinite(low) and isfinite(high) and low < high):
                self.feedback.setText("Enter two voltages in Detection settings. The lower threshold must come first.")
                self.advanced_toggle.setChecked(True)
                return
        if self.minimum.value() > self.maximum.value():
            self.feedback.setText("The earliest delay must be at or before the latest delay in Detection settings.")
            self.advanced_toggle.setChecked(True)
            return
        # Use the same locale as the validator (including permitted group separators).
        marker_code, valid = self.code_validator.locale().toInt(self.code.currentText())
        if not valid or not self.code.lineEdit().hasAcceptableInput():
            self.feedback.setText("Choose or enter the trigger code for the flash.")
            return
        destination, _ = QFileDialog.getSaveFileName(
            self, "Create a new timing report", str(self._path.with_name(self._path.stem + "-photodiode.xlsx")),
            "Excel workbook (*.xlsx)", options=QFileDialog.DontConfirmOverwrite,
        )
        if not destination:
            return
        target = Path(destination)
        if not target.suffix:
            target = target.with_suffix(".xlsx")
        self.clear_result()
        if target.suffix.lower() != ".xlsx":
            self.feedback.setText("Choose an Excel workbook name ending in .xlsx.")
            return
        cancel = Event()
        operation = partial(
            _create_report, self._path, target.absolute(), channel=self.channel.currentText(), marker_code=marker_code,
            low_uv=low, high_uv=high, polarity=self.polarity.currentData(),
            min_delay_ms=self.minimum.value(), max_delay_ms=self.maximum.value(), should_cancel=cancel.is_set,
            expected_source=self._source,
        )
        self.feedback.setText("Checking the light signal and writing the report…")
        self._start(operation, cancel, self._reviewed)

    @Slot(object, str)
    def _reviewed(self, result, error):
        self._job = None
        if result is None:
            self.feedback.setText(error)
        else:
            path, identity, summary = result
            self._published = (path, identity)
            self.open_report.setToolTip(str(path))
            self.feedback.setText(summary)
        self._controls()

    @Slot()
    def open_saved_report(self):
        if self._published is None:
            return
        path, saved = self._published
        try:
            current = path.lstat()
            if (not stat.S_ISREG(current.st_mode)
                    or (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)
                    != (saved.st_dev, saved.st_ino, saved.st_size, saved.st_mtime_ns)):
                raise FileNotFoundError
        except OSError:
            self.clear_result()
            self.feedback.setText("The saved report moved or changed. Create a new report to open it here.")
            return
        try:
            if not open_path_in_file_manager(path):
                raise OSError
        except (OSError, RuntimeError):
            self.feedback.setText(f"Open this workbook in your spreadsheet application.\n{path}")

    def done(self, result):
        if self._job is not None:
            self._job.cancel.set()
        super().done(result)
