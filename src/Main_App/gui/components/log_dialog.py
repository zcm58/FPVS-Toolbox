"""Shared read-only log window for processing and figure generation."""

from PySide6.QtWidgets import QDialogButtonBox, QPlainTextEdit, QTextEdit, QWidget

from Main_App.gui.typography import fixed_width_font

from .surfaces import AppDialog, SurfaceSize


class LogDialog(AppDialog):
    def __init__(
        self, title: str, parent: QWidget | None, *, name: str, details: str,
        size: SurfaceSize = SurfaceSize(760, 500, 560, 360),
        viewer_type: type[QPlainTextEdit] | type[QTextEdit] = QPlainTextEdit,
        viewer_name: str | None = None, clear_label: str | None = None,
    ) -> None:
        super().__init__(title, parent, size=size)
        self.setObjectName(f"{name}_dialog")
        self.setModal(True)
        self.viewer = viewer_type(self)
        self.viewer.setObjectName(viewer_name or f"{name}_viewer")
        self.viewer.setAccessibleName(details)
        self.viewer.setReadOnly(True)
        self.viewer.setFont(fixed_width_font())
        self.viewer.setPlaceholderText("No log entries yet.")
        self.root_layout.addWidget(self.viewer, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.setObjectName(f"{name}_buttons")
        if clear_label:
            clear = buttons.addButton("Clear Log", QDialogButtonBox.ButtonRole.ResetRole)
            clear.setObjectName(f"{name}_clear")
            clear.setAccessibleName(clear_label)
            clear.clicked.connect(self.viewer.clear)
        buttons.rejected.connect(self.reject)
        self.root_layout.addWidget(buttons)
