"""Condition visibility and color controls for the live viewer."""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QCheckBox, QColorDialog, QGridLayout, QScrollArea, QToolButton, QWidget


def swatch_icon(color):
    swatch = QPixmap(22, 12)
    swatch.fill(color)
    return QIcon(swatch)


class ConditionControls(QScrollArea):
    visibility_changed = Signal(str, bool)
    color_changed = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setAccessibleName("Visible conditions")

    def populate(self, names, styles, hidden):
        content = QWidget()
        rows = QGridLayout(content)
        rows.setAlignment(Qt.AlignmentFlag.AlignTop)
        rows.setColumnStretch(0, 1)
        self.checks = {}
        self.swatches = {}
        for row, name in enumerate(names):
            check = QCheckBox(name.replace("&", "&&"))
            check.setAccessibleName(name)
            check.setToolTip(name)
            check.setChecked(name not in hidden)
            check.toggled.connect(lambda shown, n=name: self.visibility_changed.emit(n, shown))
            button = QToolButton()
            button.setAccessibleName(f"Change color for {name}")
            button.setToolTip(button.accessibleName())
            button.setIconSize(QSize(22, 12))
            button.setIcon(swatch_icon(QColor(styles[name][0])))
            button.clicked.connect(lambda checked=False, n=name: self.choose_color(n, styles[n][0]))
            rows.addWidget(check, row, 0)
            rows.addWidget(button, row, 1)
            self.checks[name] = check
            self.swatches[name] = button
        self.setWidget(content)

    def choose_color(self, name, current):
        color = QColorDialog.getColor(QColor(current), self, f"Color for {name}")
        if color.isValid():
            self.swatches[name].setIcon(swatch_icon(color))
            self.color_changed.emit(name, color.name())
