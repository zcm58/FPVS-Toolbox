"""Editable per-artifact ICLabel probabilities for the guided ICA stage."""
from __future__ import annotations

from decimal import Decimal

from PySide6.QtWidgets import QCheckBox, QDoubleSpinBox, QGridLayout, QLabel, QVBoxLayout, QWidget

from Main_App.gui.components import SubsectionHeaderLabel
from Main_App.processing.ica_settings import ICLABEL_ARTIFACTS, ICLABEL_DEFAULT_THRESHOLDS


CLASS_LABELS = {
    "brain": "Brain", "muscle": "Muscle", "eye": "Eye", "heart": "Heart",
    "line_noise": "Line noise", "channel_noise": "Channel noise", "other": "Other",
}


class ICLabelThresholds(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.enabled_boxes = {}
        self.spins = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(SubsectionHeaderLabel("ICLabel thresholds", self))
        guidance = QLabel("Suggest removal when a score meets any enabled threshold. "
                          "You can override each suggestion during review.", self)
        guidance.setWordWrap(True)
        layout.addWidget(guidance)
        grid = QGridLayout()
        layout.addLayout(grid)
        for index, key in enumerate(ICLABEL_ARTIFACTS):
            name = CLASS_LABELS[key]
            enabled = QCheckBox(name, self)
            enabled.setAccessibleName(f"Use {name.lower()} threshold")
            enabled.setObjectName(f"iclabel_enable_{key}")
            if key == "eye":
                enabled.setToolTip("ICLabel supplies one eye score for ocular activity, including blinks.")
            spin = QDoubleSpinBox(self)
            spin.setRange(0, 100)
            spin.setDecimals(2)
            spin.setSuffix("%")
            spin.setAccessibleName(f"{name} threshold (%)")
            spin.setObjectName(f"iclabel_threshold_{key}")
            enabled.toggled.connect(spin.setEnabled)
            self.enabled_boxes[key] = enabled
            self.spins[key] = spin
            row, pair = divmod(index, 2)
            grid.addWidget(enabled, row, 3 * pair)
            grid.addWidget(spin, row, 3 * pair + 1)
        grid.setColumnMinimumWidth(2, 18)
        grid.setColumnStretch(5, 1)
        self.set_thresholds(ICLABEL_DEFAULT_THRESHOLDS)

    def set_thresholds(self, values):
        self._loaded = dict(values)
        self._displayed = {}
        for key, spin in self.spins.items():
            value = values[key]
            spin.setValue(100 * (ICLABEL_DEFAULT_THRESHOLDS[key] if value is None else value))
            self._displayed[key] = spin.value()
            self.enabled_boxes[key].setChecked(value is not None)
            spin.setEnabled(value is not None)

    def thresholds(self):
        result = {}
        for key, spin in self.spins.items():
            value = None
            if self.enabled_boxes[key].isChecked():
                value = self._loaded[key] if spin.value() == self._displayed[key] else None
                if value is None:
                    value = float(Decimal(str(spin.value())).scaleb(-2))
            result[key] = value
        return result
