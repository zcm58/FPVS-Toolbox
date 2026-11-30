"""On-demand generation-log dialog for SNR Plots."""

from __future__ import annotations

from PySide6.QtWidgets import QTextEdit, QWidget

from Main_App.gui.components import SurfaceSize
from Main_App.gui.components.log_dialog import LogDialog


class SNRGenerationLogDialog(LogDialog):
    """Show the complete SNR generation log without occupying page space."""

    def __init__(self, log_text: str, parent: QWidget | None = None) -> None:
        super().__init__(
            "SNR plot log", parent, name="snr_generation_log", details="SNR plot generation log details",
            viewer_type=QTextEdit, size=SurfaceSize(720, 480, 520, 340), clear_label="Clear SNR plot generation log",
        )
        self.viewer.setPlainText(log_text)


__all__ = ["SNRGenerationLogDialog"]
