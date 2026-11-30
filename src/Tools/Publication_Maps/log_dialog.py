"""On-demand generation log for the Scalp Maps tool."""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from Main_App.gui.components.log_dialog import LogDialog


class ScalpMapsGenerationLogDialog(LogDialog):
    """Keep the current Scalp Maps run history available outside the page layout."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            "Scalp Maps log", parent, name="publication_maps_generation_log",
            details="Scalp Maps generation log details",
        )
        self.viewer.setProperty("logSurface", True)


__all__ = ["ScalpMapsGenerationLogDialog"]
