"""Interactive projection of validated recording coordinates for selecting EEG channels."""
from __future__ import annotations

from math import cos, sin, sqrt

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import QToolTip, QWidget


class ElectrodePicker3D(QWidget):
    toggled = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(260, 250)
        self.setMouseTracking(True)
        self.setAccessibleName("Rotatable electrode map")
        self.points = {}
        self.selected = set()
        self._press = None
        self._drag = False
        self.yaw = self.tilt = 0.0

    def set_positions(self, positions, selected):
        self.yaw = self.tilt = 0.0
        self.selected = set(selected)
        self.points = {}
        if positions:
            # Center the actual recorded montage for rotation without moving electrodes relative to one another.
            axes = tuple(zip(*positions.values(), strict=True))
            center = [(min(axis) + max(axis)) / 2 for axis in axes]
            centered = {name: tuple(v - c for v, c in zip(point, center, strict=True))
                        for name, point in positions.items()}
            radius = max(sqrt(sum(v * v for v in p)) for p in centered.values())
            if radius > 0:
                self.points = {name: tuple(v / radius for v in p) for name, p in centered.items()}
        self.update()

    def _project(self, xyz):
        x, y, z = xyz
        side = x * cos(self.yaw) - y * sin(self.yaw)
        front = x * sin(self.yaw) + y * cos(self.yaw)
        up = front * cos(self.tilt) - z * sin(self.tilt)
        depth = front * sin(self.tilt) + z * cos(self.tilt)
        scale = min(self.width(), self.height()) * 0.39
        return QPointF(self.width() / 2 + side * scale, self.height() / 2 - up * scale), depth

    def _pick(self, point):
        candidates = []
        for name, xyz in self.points.items():
            pos, depth = self._project(xyz)
            delta = pos - point
            distance = delta.x() ** 2 + delta.y() ** 2
            if depth >= -0.03 and distance <= 81:
                candidates.append((distance, -depth, name))
        return min(candidates)[2] if candidates else None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = self.palette()
        edge = palette.color(QPalette.Mid)
        painter.setPen(QPen(edge, 1))
        scale = min(self.width(), self.height()) * 0.39
        painter.drawEllipse(QPointF(self.width() / 2, self.height() / 2), scale, scale)
        projected = [(name, self._project(xyz)) for name, xyz in self.points.items()]
        for name, (pos, depth) in sorted(projected, key=lambda point: point[1][1]):
            color = palette.color(QPalette.Highlight if name in self.selected else QPalette.Text)
            color.setAlpha(255 if depth >= -0.03 else 52)
            painter.setBrush(color)
            painter.setPen(Qt.NoPen)
            size = 5.5 if name in self.selected else 3.6
            painter.drawEllipse(pos, size, size)
        painter.setPen(palette.color(QPalette.Text))
        for name, xyz in (("Nose", (0, 1.15, 0)), ("R", (1.13, 0, 0)), ("L", (-1.13, 0, 0))):
            pos, depth = self._project(xyz)
            if depth >= -0.03:
                painter.drawText(pos + QPointF(-painter.fontMetrics().horizontalAdvance(name) / 2, 3), name)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press = event.position()
            self._angles = self.yaw, self.tilt
            self._drag = False

    def mouseMoveEvent(self, event):
        if self._press is None:
            name = self._pick(event.position())
            if name:
                QToolTip.showText(event.globalPosition().toPoint(), name, self)
            else:
                QToolTip.hideText()
            return
        delta = event.position() - self._press
        if self._drag or delta.manhattanLength() >= 4:
            self._drag = True
            self.yaw = self._angles[0] + delta.x() * 0.012
            self.tilt = max(-1.56, min(3.14, self._angles[1] + delta.y() * 0.012))
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._press is not None:
            if not self._drag:
                name = self._pick(event.position())
                if name:
                    self.toggled.emit(name)
            self._press = None
