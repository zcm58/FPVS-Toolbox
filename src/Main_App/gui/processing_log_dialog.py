"""On-demand log viewer for the Main App processing workflow."""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from Main_App.gui.components.log_dialog import LogDialog


class ProcessingLogDialog(LogDialog):
    """Keep processing diagnostics available without occupying page space."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            "Processing Log", parent, name="processing_log", details="Processing log details",
            viewer_name="log_surface", clear_label="Clear processing log",
        )
        self.viewer.setProperty("logSurface", True)
        self.viewer.setFocus()


__all__ = ["ProcessingLogDialog"]
