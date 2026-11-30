"""Editable per-artifact ICLabel probabilities for the guided ICA stage."""
from __future__ import annotations

from decimal import Decimal

from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
)

from Main_App.gui.components import (
    SubsectionHeaderLabel, ToolInfoContent, make_action_button, make_info_button, show_tool_info,
)
from Main_App.processing.ica_settings import ICLABEL_ARTIFACTS, ICLABEL_DEFAULT_THRESHOLDS


CLASS_LABELS = {
    "brain": "Brain", "muscle": "Muscle", "eye": "Eye", "heart": "Heart",
    "line_noise": "Line noise", "channel_noise": "Channel noise", "other": "Other",
}

ICLABEL_EVIDENCE = ToolInfoContent(
    key="iclabel_threshold_evidence", title="Evidence for the FPVS ICLabel defaults",
    html="""
    <p><b>Why 90% for muscle, eye and heart?</b> Ossandón et al. presented images at
    6 Hz with a face every fifth image. They removed components whose ICLabel score
    exceeded 90% for any of those three classes. Their rule specified no cutoff for
    line or channel noise.
    <a href="https://doi.org/10.1016/j.cortex.2025.04.007">Ossandón et al. (2025)</a> ·
    <a href="https://15138e68bf.clvaw-cdnwnd.com/1caef9d353414e8be4f34c4530c14df0/200002036-1983e19840/Ossandon2025.pdf#page=5">Read §2.6.1 (PDF)</a></p>
    <p>Toolbox also flags scores of exactly 90%. The study fit Infomax to 0.1–45 Hz
    data. Toolbox fits extended Infomax to a 1–100 Hz copy. A flag is a suggestion.
    Inspect its scalp map, trace and spectrum, especially at the stimulus frequencies,
    before confirming exclusions for that recording.</p>
    <p><b>How broadly does this apply?</b> The FPVS study provides a starting point.
    In a different task with two simultaneous flickers, Ladouce and Dehais used a
    cutoff above 70% across six classes.
    <a href="https://doi.org/10.1162/imag_a_00223">Ladouce &amp; Dehais (2024), §2.5</a></p>
    <p>ICLabel estimates seven class probabilities per component. It groups blinks and
    eye movements into a single eye score.
    <a href="https://doi.org/10.1016/j.neuroimage.2019.05.026">Pion-Tonachini et al. (2019), classifier study</a></p>
    """,
)


class ICLabelThresholds(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.enabled_boxes = {}
        self.spins = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        header.addWidget(SubsectionHeaderLabel("ICLabel thresholds", self))
        self.info_button = make_info_button(parent=self, tooltip=ICLABEL_EVIDENCE.title,
                                            object_name="iclabel_threshold_evidence")
        self.info_button.clicked.connect(lambda: show_tool_info(self, ICLABEL_EVIDENCE))
        header.addWidget(self.info_button)
        header.addStretch(1)
        self.defaults_button = make_action_button("Use FPVS defaults", variant="tertiary",
                                                  compact=True, parent=self)
        self.defaults_button.setAutoDefault(False)
        self.defaults_button.clicked.connect(lambda: self.set_thresholds(ICLABEL_DEFAULT_THRESHOLDS))
        header.addWidget(self.defaults_button)
        layout.addLayout(header)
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
            # A disabled class needs an editable starting value if the user enables it.
            spin.setValue(90.0 if value is None else 100 * value)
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
