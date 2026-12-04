"""Choose an editable starting point for the current project."""
from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from Main_App.gui.components import make_action_button
from Main_App.projects.pipeline_presets import PIPELINE_PRESETS


class PipelinePresetPicker(QWidget):
    apply_requested = Signal(str)

    def __init__(self, draft, parent=None):
        super().__init__(parent)
        self.draft = draft
        self.choices = {item.id: item for item in PIPELINE_PRESETS}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        controls = QHBoxLayout()
        self.selector = QComboBox(self)
        self.selector.setObjectName("pipeline_setup_preset_selector")
        self.selector.setAccessibleName("Processing preset")
        self.selector.addItem("Choose Toolbox defaults or a published pipeline…", None)
        for preset in PIPELINE_PRESETS:
            self.selector.addItem(preset.name, preset.id)
        controls.addWidget(self.selector, 1)
        self.apply_button = make_action_button("Apply to draft", parent=self)
        self.apply_button.setAutoDefault(False)
        self.apply_button.setObjectName("pipeline_setup_apply_preset")
        controls.addWidget(self.apply_button)
        layout.addLayout(controls)
        self.details = QLabel(self)
        self.details.setObjectName("pipeline_setup_preset_details")
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.RichText)
        self.details.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.details.setOpenExternalLinks(True)
        layout.addWidget(self.details)
        self.selector.currentIndexChanged.connect(self.refresh)
        self.apply_button.clicked.connect(lambda: self.apply_requested.emit(self.selector.currentData()))
        self.refresh()

    def refresh(self):
        preset = self.choices.get(self.selector.currentData())
        reason = self.draft.preset_unavailable_reason(preset.id) if preset else ""
        self.apply_button.setEnabled(bool(preset and not reason))
        self.details.setVisible(preset is not None)
        if preset:
            lines = [escape(value) for value in (preset.inputs, preset.evidence, reason) if value]
            links = " · ".join(f'<a href="{escape(url, quote=True)}">{escape(label)}</a>' for label, url in preset.links)
            if links:
                lines.append(links)
            self.details.setText("<br/>".join(lines))
