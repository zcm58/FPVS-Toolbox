"""Plot-local selection using the same BioSemi map and ROI editor as Settings."""

from collections import defaultdict

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFrame, QScrollArea, QTabWidget, QVBoxLayout, QWidget

from Main_App.gui.roi_electrode_selector import ElectrodeMapWidget, OtherElectrodes
from Main_App.gui.roi_electrode_selector_state import BIOSEMI64_LABELS
from Main_App.gui.roi_settings_editor import ROISettingsEditor
from Main_App.gui.roi_visual_editor_state import roi_color_for_id
from Main_App.gui.style_tokens import ACCENT_COLOR


class WaveformRegionDialog(QDialog):
    def __init__(self, channels, saved, singles, custom, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Waveform scalp map")
        self.resize(1040, 720)
        self.channels = {ch.casefold(): ch for ch in channels}
        self.saved = saved
        self.custom = custom.copy()
        self.singles = tuple(singles)
        self.tabs = QTabWidget()
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        electrodes = QWidget()
        pane = QVBoxLayout(electrodes)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.map = ElectrodeMapWidget(BIOSEMI64_LABELS, available=channels)
        scroll.setWidget(self.map)
        pane.addWidget(scroll, 1)
        self.other = OtherElectrodes(channels)
        pane.addWidget(self.other)
        self.other.set_selected(singles)
        self.tabs.addTab(electrodes, "Individual electrodes")
        self.custom_page = QWidget()
        self.custom_layout = QVBoxLayout(self.custom_page)
        self.tabs.addTab(self.custom_page, "Custom ROIs")
        self.editor = None
        self.refresh_map(singles)
        self.tabs.currentChanged.connect(self.switch_tab)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply to waveforms")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setProperty("variant", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_channels(self):
        return tuple(
            self.channels[ch.casefold()] for ch, button in self.map.electrode_buttons.items() if button.isChecked()
        ) + tuple(self.other.selected())

    def refresh_map(self, selected):
        memberships = defaultdict(list)
        for i, (name, members) in enumerate(self.saved.items(), 1):
            for ch in members:
                memberships[ch].append((name, roi_color_for_id(i)))
        self.map.set_roi_context(
            selected,
            memberships_by_label=memberships,
            active_color=ACCENT_COLOR,
            active_roi_label="individual waveform electrodes",
        )

    def switch_tab(self, index):
        if index == 1 and self.editor is None:
            self.editor = ROISettingsEditor(
                self.custom_page,
                list(self.custom.items()),
                default_rois=(),
                current_montage="biosemi64",
                available_electrodes=tuple(self.channels.values()),
            )
            self.custom_layout.addWidget(self.editor)
            self.editor.name_edit.setPlaceholderText("ROI name")
            self.editor.roi_list.setMaximumHeight(170)
            self.editor.roi_pane.layout().addStretch()
            self.editor.splitter.setSizes([665, 310])

    def accept(self):
        if self.editor is not None:
            if not self.editor.validate_draft():
                self.tabs.setCurrentIndex(1)
                return
            reserved = {name.casefold() for name in self.saved} | self.channels.keys()
            custom = {}
            for i, entry in enumerate(self.editor.entries):
                name = entry.name.strip()
                if not name:
                    continue
                if name.casefold() in reserved:
                    self.tabs.setCurrentIndex(1)
                    self.editor.select_roi(i)
                    self.editor.show_status(
                        "Choose a name that differs from the saved ROIs, electrodes and other plot ROIs.", "warning"
                    )
                    self.editor.name_edit.setFocus()
                    return
                reserved.add(name.casefold())
                custom[name] = tuple(self.channels[ch.casefold()] for ch in entry.selection.selected_electrodes())
            self.custom = custom
        self.singles = self.selected_channels()
        super().accept()
