"""Stage indicators for the main window's trial-processing activity page."""

from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from Main_App.gui.components import apply_font_role
from Main_App.gui.style_tokens import ACCENT_COLOR, BORDER_SOFT_COLOR, TEXT_PRIMARY, TEXT_SECONDARY
from Main_App.gui.theme import set_themed_stylesheet
from Main_App.processing.trial_processing import TrialStage


class TrialProgressStages(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        self.steps = []
        for stage, title in ((TrialStage.CHECK, "Check recordings"),
                             (TrialStage.PROCESS, "Process repetitions"),
                             (TrialStage.PUBLISH, "Publish results")):
            column = QVBoxLayout()
            column.setSpacing(3)
            name = QLabel(f"{stage + 1}. {title}", self)
            name.setObjectName(f"trial_stage_{stage.value}")
            apply_font_role(name, "subsection_header")
            status = QLabel(self)
            column.addWidget(name)
            column.addWidget(status)
            row.addLayout(column, 1)
            self.steps.append((name, status))
        set_themed_stylesheet(self, f"""
            QLabel {{ color: {TEXT_SECONDARY}; }}
            QLabel[state] {{ border-top: 2px solid {BORDER_SOFT_COLOR}; padding-top: 8px; }}
            QLabel[state="current"] {{ border-color: {ACCENT_COLOR}; color: {ACCENT_COLOR}; }}
            QLabel[state="complete"] {{ color: {TEXT_PRIMARY}; }}
        """)
        self.set_stage(TrialStage.CHECK)

    def set_stage(self, stage: TrialStage):
        for index, (name, status) in enumerate(self.steps):
            if index < stage:
                state, text = "complete", "Complete"
            elif index == stage:
                state, text = "current", "In progress"
            else:
                state, text = "pending", "Pending"
            if name.property("state") != state:
                name.setProperty("state", state)
                name.style().unpolish(name)
                name.style().polish(name)
                name.setAccessibleDescription(text)
                status.setText(text)
