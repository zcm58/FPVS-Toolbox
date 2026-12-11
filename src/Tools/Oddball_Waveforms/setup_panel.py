"""Selection and analysis settings for a waveform preview."""

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from Main_App.gui.components import SubsectionHeaderLabel
from Main_App.processing.oddball_waveforms import EpochOptions, WEIGHTS


class NumericField(QDoubleSpinBox):
    def textFromValue(self, value):
        locale = self.locale()
        return super().textFromValue(value).rstrip(locale.zeroDigit()).rstrip(locale.decimalPoint())


def number(value, minimum, maximum):
    box = NumericField()
    box.setDecimals(4)
    box.setRange(minimum, maximum)
    box.setValue(value)
    return box


def label_for(title, control):
    label = QLabel(title)
    label.setBuddy(control)
    return label


class SelectionList(QListWidget):
    """Fit small selections to their rows and scroll larger inventories in place."""

    def __init__(self, row_limit):
        super().__init__()
        self.row_limit = row_limit
        self.setUniformItemSizes(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)

    def sizeHint(self):
        size = super().sizeHint()
        row_height = max(self.fontMetrics().height(), self.sizeHintForRow(0))
        rows = max(1, min(self.count(), self.row_limit))
        size.setHeight(rows * row_height + 2 * self.frameWidth())
        return size

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setHeight(min(size.height(), self.sizeHint().height()))
        return size


class WaveformSetup(QWidget):
    changed = Signal()
    one_cycle = Signal()
    s11 = Signal()

    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        layout = QHBoxLayout()
        outer.addLayout(layout)
        outer.addStretch()
        layout.setSpacing(18)

        selection = QVBoxLayout()
        layout.addLayout(selection, 3)
        selection_header = SubsectionHeaderLabel("Data selection", self)
        selection.addWidget(selection_header)
        columns = [QVBoxLayout(), QVBoxLayout()]
        selectors = QHBoxLayout()
        selectors.setSpacing(12)
        selection.addLayout(selectors, 1)
        for column in columns:
            selectors.addLayout(column, 1)
            column.setSpacing(4)
        self.lists = []
        for idx, title in enumerate(("Groups", "Sessions", "Conditions", "Plot regions")):
            box = SelectionList(row_limit=5 if idx < 2 else 24)
            box.setAccessibleName(title)
            box.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
            if idx >= 2:
                box.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
                box.setToolTip("Drag items to set their order in the figure.")
                box.model().rowsMoved.connect(lambda: self.changed.emit())
            box.itemSelectionChanged.connect(self.changed)
            column = columns[idx % 2]
            if idx >= 2:
                column.addSpacing(8)
            column.addWidget(label_for(title, box))
            column.addWidget(box)
            if idx == 3:
                self.map_button = QPushButton("Scalp map…")
                self.map_button.setToolTip("Choose individual electrodes or create an ROI for these waveforms.")
                column.addWidget(self.map_button, 0, Qt.AlignmentFlag.AlignLeft)
            self.lists.append(box)
        for column in columns:
            column.addStretch()

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(divider)
        settings = QVBoxLayout()
        settings.setSpacing(6)
        layout.addLayout(settings, 2)
        heading = QHBoxLayout()
        settings.addLayout(heading)
        heading.addWidget(SubsectionHeaderLabel("Epoch settings", self), 1)
        self.presets = QPushButton("Presets")
        menu = QMenu(self.presets)
        for title, signal in (("One cycle (830 ms maximum)", self.one_cycle), ("S11 (100 ms baseline)", self.s11)):
            menu.addAction(title).triggered.connect(signal.emit)
        self.presets.setMenu(menu)
        heading.addWidget(self.presets)
        selection_header.setMinimumHeight(self.presets.sizeHint().height())

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        settings.addLayout(grid)
        defaults = EpochOptions()
        self.start = number(defaults.start_ms, -100, 0)
        self.stop = number(defaults.stop_ms, 0.001, 830)
        self.cutoff = number(0, 0, 1000)
        self.cutoff.setSpecialValueText("Off")
        for col, (title, control) in enumerate((("Start (ms)", self.start), ("Stop, exclusive (ms)", self.stop))):
            grid.addWidget(label_for(title, control), 0, col)
            grid.addWidget(control, 1, col)
        self.weight = QComboBox()
        self.weight.addItems(WEIGHTS)
        grid.setRowMinimumHeight(2, 6)
        grid.addWidget(label_for("Remove base multiples through (Hz)", self.cutoff), 3, 0)
        grid.addWidget(self.cutoff, 4, 0)
        grid.addWidget(label_for("Weighting", self.weight), 3, 1)
        grid.addWidget(self.weight, 4, 1)

        settings.addSpacing(10)
        settings.addWidget(SubsectionHeaderLabel("Analysis and figure options", self))
        options = QGridLayout()
        options.setHorizontalSpacing(10)
        options.setVerticalSpacing(6)
        options.setColumnStretch(0, 1)
        options.setColumnStretch(1, 1)
        settings.addLayout(options)
        self.baseline = QCheckBox("Subtract pre-marker mean")
        self.paired = QCheckBox("Paired conditions")
        self.band = QCheckBox("±1 SEM")
        self.pairs = QCheckBox("Two conditions per panel")
        for i, (box, tip) in enumerate((
            (self.baseline, "For each epoch, subtract the average voltage in the selected interval before the oddball. "
             "This sets that interval’s average to zero."),
            (self.paired, "Compare the same people across conditions. For each group and region, include only "
             "people with data in every selected condition."),
            (self.band, "Shade one standard error above and below the group average to show how precisely it is "
             "estimated. This needs at least two participants and participant-based weighting."),
            (self.pairs, "Show up to two condition curves together in each panel."),
        )):
            box.setToolTip(tip)
            box.setAccessibleDescription(tip)
            options.addWidget(box, i // 2, i % 2)

        self.baseline_fields = QWidget()
        fields = QGridLayout(self.baseline_fields)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setHorizontalSpacing(10)
        fields.setVerticalSpacing(4)
        settings.addWidget(self.baseline_fields)
        self.baseline_start = number(defaults.start_ms, defaults.start_ms, 0)
        self.baseline_stop = number(0, defaults.start_ms, 0)
        for col, (title, control) in enumerate(
            (("Baseline start (ms)", self.baseline_start), ("Baseline stop, exclusive (ms)", self.baseline_stop))
        ):
            label = label_for(title, control)
            fields.addWidget(label, 0, col)
            fields.addWidget(control, 1, col)
            fields.setColumnStretch(col, 1)
        self.baseline_fields.hide()
        opacity = QGraphicsOpacityEffect(self.baseline_fields)
        self.baseline_fields.setGraphicsEffect(opacity)
        self.baseline_reveal = QPropertyAnimation(opacity, b"opacity", self)
        self.baseline_reveal.setDuration(140)
        self.baseline_reveal.setStartValue(0.35)
        self.baseline_reveal.setEndValue(1.0)
        self.baseline_reveal.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.baseline.toggled.connect(self.show_baseline_fields)
        self.start.valueChanged.connect(self.update_baseline_range)
        settings.addSpacing(6)
        self.prepare_button = QPushButton("Prepare preview")
        self.prepare_button.setProperty("variant", "primary")
        settings.addWidget(self.prepare_button, 0, Qt.AlignmentFlag.AlignLeft)
        settings.addStretch()

        for box in (self.start, self.stop, self.cutoff, self.baseline_start, self.baseline_stop):
            box.valueChanged.connect(self.changed)
        for box in (self.baseline, self.paired, self.band, self.pairs):
            box.toggled.connect(self.changed)
        self.weight.currentIndexChanged.connect(self.changed)

    def show_baseline_fields(self, checked):
        self.baseline_reveal.stop()
        self.baseline_fields.setVisible(checked)
        if checked and self.isVisible() and QApplication.isEffectEnabled(Qt.UIEffect.UI_AnimateCombo):
            self.baseline_reveal.start()
        else:
            self.baseline_fields.graphicsEffect().setOpacity(1.0)

    def update_baseline_range(self, start):
        full_interval = self.baseline_start.value() == self.baseline_start.minimum()
        self.baseline_start.setMinimum(start)
        self.baseline_stop.setMinimum(start)
        if full_interval:
            self.baseline_start.setValue(start)
        if self.baseline_stop.value() <= self.baseline_start.value():
            self.baseline_stop.setValue(0)
        if start == 0:
            self.baseline.setChecked(False)
        self.baseline.setEnabled(start < 0)
