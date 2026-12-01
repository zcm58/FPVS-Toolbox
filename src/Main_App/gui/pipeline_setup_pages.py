"""Page builders for the project processing walkthrough."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView, QLabel, QTabWidget

from Main_App.gui.components import StatusBanner, make_action_button
from Main_App.gui.iclabel_thresholds import ICLabelThresholds
from Main_App.gui.pipeline_setup_presets import PipelinePresetPicker
from Main_App.processing.ica_settings import ICLABEL_METHOD
from Main_App.gui.project_protocol import (
    ANALYSIS_WINDOW_MODE_CYCLES, ANALYSIS_WINDOW_MODE_DURATION, ANALYSIS_WINDOW_MODE_STUDIO,
    editor_values_for_protocol,
)
from Main_App.projects import ODDBALL_INPUT_MODE_DIRECT_HZ, ODDBALL_INPUT_MODE_RECURRENCE
from Main_App.projects.hardware import HARDWARE_LABELS
from Main_App.projects.preprocessing_settings import SUPPORTED_ELECTRODE_MAPPING_PROFILES, SUPPORTED_ELECTRODE_MONTAGES


def build_recording(self, widget, layout):
    self._form("recording", layout)
    self.preset_picker = PipelinePresetPicker(self.draft, widget)
    self.preset_picker.apply_requested.connect(self._apply_preset)
    self._forms["recording"].addRow("Starting pipeline:", self.preset_picker)
    self.hardware_combo = self._combo("recording", "hardware_platform", "EEG hardware:", HARDWARE_LABELS.items())
    self.hardware_combo.activated.connect(self._choose_hardware)
    self._combo("recording", "electrode_montage", "Electrode montage:", SUPPORTED_ELECTRODE_MONTAGES).setToolTip(
        "Use recorded positions or the matching cap template; channel count alone does not identify a montage.")
    self._combo("recording", "electrode_mapping_profile", "Channel mapping:", SUPPORTED_ELECTRODE_MAPPING_PROFILES).setToolTip(
        "Select the mapping matching recorded channel labels and verified electrode positions.")
    self._edit("recording", "channel_types", "Channel roles:", tooltip="Exact recorded names, for example VEOG=eog, ECG=ecg. Blank keeps recorded roles.").setPlaceholderText("VEOG=eog, ECG=ecg")
    if self.draft.frequency_protocol.condition_trigger_maps is not None:
        from Main_App.gui.trigger_maps_model import trigger_maps_summary
        source_note = QLabel(trigger_maps_summary(self.draft.frequency_protocol), widget)
        source_note.setObjectName("pipeline_setup_source_maps_summary")
        source_note.setWordWrap(True)
        layout.addWidget(source_note)
    layout.addStretch(1)


def build_reference(self, widget, layout):
    self._form("reference", layout)
    self._combo("reference", "initial_reference_method", "Reference method:", self.draft.method_choices("initial_reference")).currentIndexChanged.connect(self._refresh_capabilities)
    self._combo("reference", "initial_reference", "Initial reference:", (("recorded", "Keep recorded reference"), ("channels", "Selected channels"))).currentIndexChanged.connect(self._refresh_capabilities)
    self._edit("reference", "initial_reference_channels", "Reference channels:", tooltip="Comma-separated exact recorded names.")
    self._edit("reference", "ref_chan1", "Reference channel 1:")
    self._edit("reference", "ref_chan2", "Reference channel 2:")
    self._check("reference", "drop_reference_channels", "Drop selected reference channels")
    self._edit("reference", "max_chan_idx_keep", "Scalp channel limit:", tooltip="Leave blank to retain all available scalp channels where supported.")
    self.reference_note = QLabel(widget)
    self.reference_note.setWordWrap(True)
    layout.addWidget(self.reference_note)
    self._methods("reference", layout)


def build_filtering(self, widget, layout):
    self._form("filtering", layout)
    self._combo("filtering", "temporal_filter", "Filter design:", self.draft.method_choices("temporal_filter")).setToolTip(
        "Butterworth order is per edge and per pass. Forward-backward filtering leaves about half "
        "the amplitude at each entered cutoff. Check cutoffs against the harmonics of interest.")
    self._edit("filtering", "high_pass", "High-pass cutoff (Hz):")
    self._edit("filtering", "low_pass", "Low-pass cutoff (Hz):")
    self._check("filtering", "line_noise_filter_enabled", "Remove mains line noise").toggled.connect(self._refresh_capabilities)
    self._combo("filtering", "line_noise_frequency_hz", "Mains frequency:", ((60, "60 Hz"), (50, "50 Hz")))
    self.filter_note = QLabel(widget)
    self.filter_note.setWordWrap(True)
    layout.addWidget(self.filter_note)
    self._methods("filtering", layout)


def build_resampling(self, widget, layout):
    self._form("resampling", layout)
    self._edit("resampling", "downsample", "Target sampling rate (Hz):")
    self.resampling_note = QLabel(widget)
    self.resampling_note.setWordWrap(True)
    layout.addWidget(self.resampling_note)
    self._methods("resampling", layout)


def build_screening(self, widget, layout):
    self._form("screening", layout)
    self._check("screening", "raw_signal_screening_enabled", "Review raw signals")
    self._combo("screening", "removed_electrode_detection_mode", "Removed-electrode detection:", (("off", "Off"), ("auto", "Automatic")))
    self._check("screening", "raw_spectral_screening_enabled", "Review raw spectra",
                tooltip="Flags unexpected peaks and overlaps with the configured mains filter for review.")
    self._methods("screening", layout)


def build_qc(self, widget, layout):
    self._form("qc", layout)
    self._check("qc", "kurtosis_screening_enabled", "Screen electrodes with kurtosis").toggled.connect(self._refresh_capabilities)
    self._edit("qc", "rejection_z", "Kurtosis flag threshold:")
    self._check("qc", "kurtosis_auto_interpolate_all", "Automatically repair all kurtosis flags")
    self.qc_note = QLabel(widget)
    self.qc_note.setWordWrap(True)
    layout.addWidget(self.qc_note)
    self._methods("qc", layout)


def build_repair(self, widget, layout):
    self._form("repair", layout)
    self._combo("repair", "interpolation", "Electrode interpolation:", self.draft.method_choices("interpolation"))
    self.manual_repair_button = make_action_button("Select electrodes by recording…", parent=widget)
    self.manual_repair_button.clicked.connect(self._edit_manual_repairs)
    self._forms["repair"].addRow("", self.manual_repair_button)
    self._check("repair", "manual_removed_electrodes_enabled", "Apply existing removed-electrode lists",
                tooltip="Includes the manual lists saved in Settings → Experimental.")
    self._check("repair", "interpolation_burden_review_enabled", "Flag extensive electrode repair")
    self._check("repair", "condition_specific_interpolation_enabled", "Allow repairs in a reviewed condition",
                tooltip="After summed-BCA review, repair an approved interval and recalculate that condition.")
    self._methods("repair", layout)


def build_ica(self, widget, layout):
    self._form("ica", layout)
    self._check("ica", "ica_enabled", "Review independent components (ICA)").toggled.connect(self._refresh_ica)
    self._combo("ica", "ica_solver", "ICA algorithm:", (
        ("extended_infomax", "Extended Infomax"), ("infomax", "Infomax"),
        (ICLABEL_METHOD, "Extended Infomax with ICLabel"))).currentIndexChanged.connect(self._refresh_ica)
    self._edit("ica", "ica_max_iter", "Maximum iterations:")
    self._edit("ica", "ica_learning_rate", "Initial learning rate:").setPlaceholderText("Automatic")
    self._edit("ica", "ica_anneal_step", "Learning rate multiplier:",
               tooltip="Factor applied when the Infomax annealing criterion is met.")
    self.iclabel_thresholds = ICLabelThresholds(widget)
    layout.addWidget(self.iclabel_thresholds)
    self.ica_note = QLabel("Run Processing to fit each recording. Review the components, save your "
                           "decision (including keeping all components), then run Processing again.", widget)
    self.ica_note.setWordWrap(True)
    layout.addWidget(self.ica_note)
    self.ica_review_button = make_action_button("Review fitted components…", parent=widget)
    self.ica_review_button.setAutoDefault(False)
    self.ica_review_button.clicked.connect(self._edit_ica_reviews)
    layout.addWidget(self.ica_review_button, alignment=Qt.AlignLeft)
    layout.addStretch(1)


def build_epochs(self, widget, layout):
    self._form("epochs", layout)
    self._combo("epochs", "epoching", "Epoch method:", self.draft.method_choices("epoching")).currentIndexChanged.connect(self._refresh_protocol_controls)
    self._edit("epochs", "presentation_rate_hz", "Presentation rate (Hz):")
    self._combo("epochs", "oddball_input_mode", "Oddball specification:", ((ODDBALL_INPUT_MODE_RECURRENCE, "Every N stimuli"), (ODDBALL_INPUT_MODE_DIRECT_HZ, "Direct frequency"))).currentIndexChanged.connect(self._refresh_protocol_controls)
    self._edit("epochs", "oddball_every_n", "Oddball every N stimuli:")
    self._edit("epochs", "entered_oddball_rate_hz", "Oddball frequency (Hz):")
    choices = [(ANALYSIS_WINDOW_MODE_DURATION, "Duration (seconds)"), (ANALYSIS_WINDOW_MODE_CYCLES, "Cycle count (advanced)")]
    values = editor_values_for_protocol(self.draft.frequency_protocol)
    if values.analysis_window_mode == ANALYSIS_WINDOW_MODE_STUDIO:
        choices.insert(0, (ANALYSIS_WINDOW_MODE_STUDIO, "Automatic from Studio"))
    self._combo("epochs", "analysis_window_mode", "Analysis window:", choices).currentIndexChanged.connect(self._refresh_protocol_controls)
    self._edit("epochs", "requested_duration_seconds", "Analysis duration (seconds):")
    self._edit("epochs", "expected_analyzed_oddball_cycles", "Analyzed oddball cycles:")
    self._edit("epochs", "oddball_marker_code", "Shared oddball marker:")
    self._edit("epochs", "offset_seconds", "Start after onset (seconds):")
    self._edit("epochs", "source_sample_offset", "Additional source samples:", tooltip="Use zero for a crop relative to the recorded sample. The Barnes archive adds one native sample.")
    self._edit("epochs", "sample_count", "Output samples per trial:")
    self.marker_note = QLabel(widget)
    self.marker_note.setWordWrap(True)
    layout.addWidget(self.marker_note)
    self._methods("epochs", layout)


def build_review(self, widget, layout):
    self.review_notice = StatusBanner(parent=widget, variant="warning")
    layout.addWidget(self.review_notice)
    self.review_tabs = QTabWidget(widget)
    self.review_table = self._table(("Section", "Setting", "Value", ""), self.review_tabs)
    self.review_table.setObjectName("pipeline_setup_review_configuration")
    self.review_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
    self.changes_table = self._table(("Setting", "Saved", "Draft"), self.review_tabs)
    self.changes_table.setObjectName("pipeline_setup_review_changes")
    self.review_tabs.addTab(self.review_table, "Configuration")
    self.review_tabs.addTab(self.changes_table, "Changes")
    self.preset_changes_table = self._table(("Setting", "Starting value", "This project"), self.review_tabs)
    self.preset_changes_table.setObjectName("pipeline_setup_preset_changes")
    self.review_tabs.addTab(self.preset_changes_table, "Preset changes")
    layout.addWidget(self.review_tabs, 1)


def build_spectra(self, widget, layout):
    from Main_App.gui.settings_harmonic_page import HARMONIC_METHOD_INFO

    self._form("spectra", layout)
    self._combo("spectra", "spectrum", "Amplitude normalization:",
                self.draft.method_choices("spectrum")).setToolTip(
        "Toolbox doubles the positive-frequency magnitude. De Rosa used |FFT|/N. "
        "This choice scales amplitudes and baseline-corrected responses.")
    self._combo("spectra", "target_metrics", "Target-frequency baseline:",
                self.draft.method_choices("target_metrics")).setToolTip(
        "Baker uses offsets 2–12 and drops all maxima on each side. De Rosa pools offsets 2–11 "
        "and drops one minimum and one maximum. This setting applies to target metrics, including BCA and SNR.")
    self._methods("spectra", layout)
    profile = self.draft.preprocessing["harmonic_selection_profile"]
    profile_title = HARMONIC_METHOD_INFO[profile].title
    self.cohort_harmonic_guidance = (f"Cohort harmonic selection uses “{profile_title}”. "
                                     "To change which harmonics enter the sum across participants, open Settings → Harmonics.")
    self.spectra_note = QLabel(widget)
    self.spectra_note.setWordWrap(True)
    layout.addWidget(self.spectra_note)


PAGE_BUILDERS = {
    "recording": build_recording,
    "reference": build_reference,
    "filtering": build_filtering,
    "resampling": build_resampling,
    "screening": build_screening,
    "qc": build_qc,
    "repair": build_repair,
    "ica": build_ica,
    "epochs": build_epochs,
    "review": build_review,
    "spectra": build_spectra,
}
