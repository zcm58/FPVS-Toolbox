"""Selection and analysis settings for a waveform preview."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from Main_App.gui.components import SubsectionHeaderLabel
from Main_App.processing.oddball_waveforms import WEIGHTS


def number(value, minimum, maximum):
    box = QDoubleSpinBox()
    box.setDecimals(4)
    box.setRange(minimum, maximum)
    box.setValue(value)
    return box


def label_for(title, control):
    label = QLabel(title)
    label.setBuddy(control)
    return label


class WaveformSetup(QWidget):
    changed = Signal()
    one_cycle = Signal()
    s11 = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        grid = QGridLayout()
        layout.addLayout(grid, 1)
        self.lists = []
        for col, title in enumerate(("Groups", "Sessions", "Conditions", "Electrodes / ROIs")):
            box = QListWidget()
            box.setAccessibleName(title)
            box.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
            if col >= 2:
                box.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
                box.setToolTip("Drag items to set their order in the figure.")
                box.model().rowsMoved.connect(lambda: self.changed.emit())
            box.itemSelectionChanged.connect(self.changed)
            grid.addWidget(label_for(title, box), 0, col)
            grid.addWidget(box, 1, col)
            grid.setColumnStretch(col, 2 if col >= 2 else 1)
            self.lists.append(box)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        for col in range(4):
            grid.setColumnStretch(col, 1)
        layout.addSpacing(6)
        layout.addLayout(grid)
        grid.addWidget(SubsectionHeaderLabel("Epoch settings", self), 0, 0, 1, 2)
        grid.addWidget(SubsectionHeaderLabel("Group figure", self), 0, 2, 1, 2)
        self.start = number(-125, -10000, 0)
        self.stop = number(700, 0.001, 10000)
        self.cutoff = number(0, 0, 1000)
        self.cutoff.setSpecialValueText("Off")
        self.weight = QComboBox()
        self.weight.addItems(WEIGHTS)
        for col, title, control, span in (
            (0, "Start (ms)", self.start, 1),
            (1, "Stop, exclusive (ms)", self.stop, 1),
            (2, "Weighting", self.weight, 2),
        ):
            grid.addWidget(label_for(title, control), 1, col, 1, span)
            grid.addWidget(control, 2, col, 1, span)
        grid.addWidget(label_for("Remove base multiples through (Hz)", self.cutoff), 3, 0)
        grid.addWidget(self.cutoff, 3, 1)
        self.paired = QCheckBox("Paired conditions")
        self.band = QCheckBox("±1 SEM")
        self.pairs = QCheckBox("Two conditions per panel")
        grid.addWidget(self.paired, 3, 2)
        grid.addWidget(self.band, 3, 3)
        grid.addWidget(self.pairs, 4, 2, 1, 2)
        self.baseline = QCheckBox("Subtract pre-marker mean")
        grid.addWidget(self.baseline, 4, 0, 1, 2)
        self.baseline_start = number(-125, -10000, 0)
        self.baseline_stop = number(0, -10000, 0)
        for col, (title, control) in enumerate(
            (("Baseline start (ms)", self.baseline_start), ("Baseline stop, exclusive (ms)", self.baseline_stop))
        ):
            label = label_for(title, control)
            grid.addWidget(label, 5, col)
            grid.addWidget(control, 6, col)
            for widget in (label, control):
                widget.hide()
                self.baseline.toggled.connect(widget.setVisible)
        presets = QHBoxLayout()
        presets.setSpacing(6)
        grid.addLayout(presets, 7, 0, 1, 2)
        for title, signal in (("One cycle", self.one_cycle), ("S11 settings", self.s11)):
            button = QPushButton(title)
            button.clicked.connect(signal)
            presets.addWidget(button)
        presets.addStretch()
        for box in (self.start, self.stop, self.cutoff, self.baseline_start, self.baseline_stop):
            box.valueChanged.connect(self.changed)
        for box in (self.baseline, self.paired, self.band, self.pairs):
            box.toggled.connect(self.changed)
        self.weight.currentIndexChanged.connect(self.changed)
