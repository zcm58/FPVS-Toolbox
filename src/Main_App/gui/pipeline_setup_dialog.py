"""Optional project pipeline walkthrough; scientific policy stays in the draft model."""
from __future__ import annotations

from collections.abc import Callable
from copy import copy
from dataclasses import replace
import logging

from PySide6.QtCore import Qt, QSignalBlocker, QThread, Slot
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHeaderView,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from Main_App.gui.components import (
    ActionRow, AppDialog, StatusBanner, SurfaceSize,
    apply_font_role, make_action_button, make_form_layout,
)
from Main_App.gui.pipeline_setup_pages import PAGE_BUILDERS
from Main_App.gui.hardware_selection import confirm_hardware_change
from Main_App.processing.experimental_settings import ICA_KEY, MANUAL_REPAIR_KEY
from Main_App.processing.ica_settings import (
    ICA_DEFAULTS, ICLABEL_DEFAULT_THRESHOLDS, ICLABEL_METHOD, iclabel_review_current,
)
from Main_App.gui.iclabel_thresholds import CLASS_LABELS
from Main_App.processing.temporal_filters import BUTTERWORTH_ORDERS, FFT_HANN_METHOD, FIR_METHOD
from Main_App.processing.pipeline_plan import resolve_pipeline_plan
from Main_App.processing.onset_epochs import ACQUIRED_REFERENCE, ONSET_KEY, ONSET_METHOD
from Main_App.gui.project_protocol import (
    ANALYSIS_WINDOW_MODE_CYCLES, ANALYSIS_WINDOW_MODE_DURATION,
    build_manual_protocol, editor_values_for_protocol,
)
from Main_App.projects import ODDBALL_INPUT_MODE_RECURRENCE
from Main_App.projects.frequency_protocol import FrequencyProtocol
from Main_App.projects.hardware import resolve_hardware
from Main_App.projects.pipeline_setup import PIPELINE_SETUP_PAGES, PipelineSetupDraft

logger = logging.getLogger(__name__)


class _PipelineSaveWorker(QThread):
    """Manifest locking and atomic I/O never block the GUI event loop."""

    def __init__(self, draft, project, parent):
        super().__init__(parent)
        self.draft = draft
        self.project = project
        self.error = ""

    def run(self):
        try:
            self.draft.save(self.project)
        except Exception as exc:  # A transaction failure must return to the editable draft.
            logger.exception("Pipeline setup save failed")
            self.error = str(exc) or "Could not save the pipeline."


class PipelineSetupDialog(AppDialog):
    """Edit one detached draft and publish it only from the final review page."""

    def __init__(self, project, parent=None, *, can_save: Callable[[], str] | None = None):
        super().__init__("Processing setup", parent, size=SurfaceSize(1080, 760, 960, 680))
        self.setObjectName("pipeline_setup_dialog")
        self.project = project
        self.draft = PipelineSetupDraft.from_project(project)
        self._can_save = can_save
        self._save_worker: _PipelineSaveWorker | None = None
        self.requires_reprocessing_saved = False
        self._pending_reprocessing = False
        self._current_page = 0
        self._loading = False
        self._fields: dict[str, QWidget] = {}
        self._field_labels: dict[str, str] = {}
        self._page_fields: dict[str, list[str]] = {}
        self._forms: dict[str, QFormLayout] = {}
        self._method_tables: dict[str, QTableWidget] = {}
        self._collected_values = {}
        self._preset_receipt = None
        self._build_ui()
        self._load_values()
        if self._preset_receipt:
            selector = self.preset_picker.selector
            selector.setCurrentIndex(max(0, selector.findData(self._preset_receipt.get("id"))))
        for key in ("line_noise_filter_enabled", "raw_signal_screening_enabled",
                    "kurtosis_screening_enabled", "raw_spectral_screening_enabled",
                    "condition_specific_interpolation_enabled", "interpolation_burden_review_enabled"):
            self._fields[key].toggled.connect(self._update_method_preview)
        for key in ("removed_electrode_detection_mode", "temporal_filter", "interpolation", "spectrum", "target_metrics"):
            self._fields[key].currentIndexChanged.connect(self._update_method_preview)
        for control in self._fields.values():
            if isinstance(control, QLineEdit):
                control.textChanged.connect(self._display_preset_status)
            elif isinstance(control, QCheckBox):
                control.toggled.connect(self._display_preset_status)
            else:
                control.currentIndexChanged.connect(self._display_preset_status)
        for control in self.iclabel_thresholds.findChildren(QDoubleSpinBox):
            control.valueChanged.connect(self._display_preset_status, Qt.QueuedConnection)
        for control in self.iclabel_thresholds.findChildren(QCheckBox):
            control.toggled.connect(self._display_preset_status, Qt.QueuedConnection)
        self._show_page(0)

    def _build_ui(self) -> None:
        body = QHBoxLayout()
        body.setSpacing(18)
        self.root_layout.addLayout(body, 1)
        self.navigation = QListWidget(self)
        self.navigation.setObjectName("pipeline_setup_navigation")
        self.navigation.setAccessibleName("Setup steps")
        self.navigation.setFixedWidth(225)
        self.navigation.setSpacing(3)
        for number, page in enumerate(PIPELINE_SETUP_PAGES, 1):
            self.navigation.addItem(f"{number}. {page.label}")
        body.addWidget(self.navigation)
        self.pages = QStackedWidget(self)
        self.pages.setObjectName("pipeline_setup_pages")
        body.addWidget(self.pages, 1)
        for position, page in enumerate(PIPELINE_SETUP_PAGES, 1):
            widget = QWidget(self.pages)
            widget.setObjectName(f"pipeline_setup_{page.id}_page")
            layout = QVBoxLayout(widget)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(12)
            phase = QLabel(f"{page.phase}  ·  Step {position} of {len(PIPELINE_SETUP_PAGES)}", widget)
            apply_font_role(phase, "caption")
            phase.setObjectName("pipeline_setup_position")
            layout.addWidget(phase)
            title = QLabel(page.label, widget)
            title.setObjectName("pipeline_setup_page_title")
            apply_font_role(title, "project_title")
            layout.addWidget(title)
            guidance = QLabel(page.guidance, widget)
            guidance.setWordWrap(True)
            layout.addWidget(guidance)
            self._page_fields[page.id] = []
            PAGE_BUILDERS[page.id](self, widget, layout)
            if page.id in self._method_tables:
                layout.addStretch(1)
            self.pages.addWidget(widget)
        self.error_banner = StatusBanner(parent=self, variant="error")
        self.error_banner.setObjectName("pipeline_setup_error")
        self.error_banner.label.setTextFormat(Qt.PlainText)
        self.error_banner.hide()
        self.root_layout.addWidget(self.error_banner)
        actions = ActionRow(self)
        self.cancel_button = make_action_button("Cancel", variant="tertiary", parent=self)
        self.back_button = make_action_button("Back", parent=self)
        self.next_button = make_action_button("Next", variant="primary", parent=self)
        self.save_button = make_action_button("Save pipeline", variant="primary", parent=self)
        for name, button in (("cancel", self.cancel_button), ("back", self.back_button),
                             ("next", self.next_button), ("save", self.save_button)):
            button.setObjectName(f"pipeline_setup_{name}")
            button.setAutoDefault(False)
        actions.row_layout.insertWidget(0, self.cancel_button)
        self.preset_status = QLabel(self)
        self.preset_status.setObjectName("pipeline_setup_preset_status")
        self.preset_status.setTextFormat(Qt.PlainText)
        actions.row_layout.insertWidget(1, self.preset_status)
        for button in (self.back_button, self.next_button, self.save_button):
            actions.add_button(button)
        self.root_layout.addWidget(actions)
        self.cancel_button.clicked.connect(self.reject)
        self.back_button.clicked.connect(lambda: self._navigate(self._current_page - 1))
        self.next_button.clicked.connect(lambda: self._navigate(self._current_page + 1))
        self.save_button.clicked.connect(self._save)
        self.navigation.currentRowChanged.connect(self._navigate)

    def _form(self, page_id: str, layout: QVBoxLayout) -> QFormLayout:
        form = make_form_layout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        self._forms[page_id] = form
        layout.addLayout(form)
        return form

    def _field(self, page_id: str, key: str, label: str, control: QWidget) -> QWidget:
        control.setObjectName(f"pipeline_setup_{key}")
        control.setAccessibleName(label.rstrip(":"))
        self._fields[key] = control
        self._field_labels[key] = label.rstrip(":")
        self._page_fields[page_id].append(key)
        if isinstance(control, QCheckBox):
            control.setText(label)
            self._forms[page_id].addRow("", control)
            return control
        caption = QLabel(label)
        caption.setBuddy(control)
        self._forms[page_id].addRow(caption, control)
        return control

    def _edit(self, page_id: str, key: str, label: str, *, tooltip="") -> QLineEdit:
        control = QLineEdit(self)
        control.setMaximumWidth(410 if key in {"channel_types", "initial_reference_channels"} else 240)
        control.setToolTip(tooltip)
        return self._field(page_id, key, label, control)

    def _combo(self, page_id: str, key: str, label: str, choices) -> QComboBox:
        control = QComboBox(self)
        control.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        for value, text in choices:
            control.addItem(text, value)
        return self._field(page_id, key, label, control)

    def _check(self, page_id: str, key: str, label: str, *, tooltip="") -> QCheckBox:
        control = QCheckBox(self)
        control.setToolTip(tooltip)
        return self._field(page_id, key, label, control)

    @staticmethod
    def _table(headers, parent) -> QTableWidget:
        table = QTableWidget(0, len(headers), parent)
        table.setHorizontalHeaderLabels(headers)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setWordWrap(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.setAlternatingRowColors(True)
        return table

    def _methods(self, page_id: str, layout: QVBoxLayout) -> None:
        table = self._table(("Step", "Method"), self)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        table.setObjectName(f"pipeline_setup_{page_id}_methods")
        self._method_tables[page_id] = table
        layout.addWidget(table)

    def _edit_manual_repairs(self):
        from Main_App.gui.manual_interpolation_dialog import edit_manual_interpolation

        try:
            # Back keeps unfinished fields editable. The picker needs the same
            # montage, channel roles and retained channels that Save will use.
            self._collect_pages(("recording", "reference"))
            decisions = edit_manual_interpolation(self, self.project, self.draft.preprocessing)
            if decisions is not None:
                self.draft.set_optional_method(MANUAL_REPAIR_KEY, decisions)
                self._refresh_preset_status()
        except (ValueError, RuntimeError, OSError) as exc:
            self._error(str(exc))

    def _refresh_ica(self):
        enabled = self._value("ica_enabled")
        for key in self._page_fields["ica"]:
            if key != "ica_enabled":
                self._set_row_visible("ica", key, enabled)
        self.ica_note.setVisible(enabled)
        self.ica_review_button.setVisible(enabled)
        self.iclabel_thresholds.setVisible(enabled and self._value("ica_solver") == ICLABEL_METHOD)

    def _collect_ica(self, draft):
        if not self._value("ica_enabled"):
            draft.set_optional_method(ICA_KEY, None)
            return
        try:
            iterations = int(self._value("ica_max_iter"))
            rate = self._value("ica_learning_rate")
            settings = dict(method=self._value("ica_solver"), max_iter=iterations,
                            learning_rate=float(rate) if rate else None,
                            anneal_step=float(self._value("ica_anneal_step")))
        except ValueError as exc:
            raise ValueError("Enter a whole-number iteration limit and numeric learning rate settings.") from exc
        if settings["method"] == ICLABEL_METHOD:
            settings["thresholds"] = self.iclabel_thresholds.thresholds()
        draft.set_ica_fit_options(settings)

    def _edit_ica_reviews(self):
        from Main_App.gui.ica_review_dialog import edit_ica_reviews

        try:
            self._collect_ica(self.draft)
            settings = self.draft.preprocessing[ICA_KEY]
            reviews = edit_ica_reviews(self, self.project, settings)
            if reviews is not None:
                self.draft.set_optional_method(ICA_KEY, dict(settings, reviews=reviews))
                self._refresh_preset_status()
        except (ValueError, RuntimeError, OSError) as exc:
            self._error(str(exc))

    def _value(self, key):
        control = self._fields[key]
        if isinstance(control, QComboBox):
            return control.currentData()
        if isinstance(control, QCheckBox):
            return control.isChecked()
        return control.text().strip()

    def _set_value(self, key, value):
        control = self._fields[key]
        with QSignalBlocker(control):
            if isinstance(control, QComboBox):
                control.setCurrentIndex(max(0, control.findData(value)))
            elif isinstance(control, QCheckBox):
                control.setChecked(bool(value))
            else:
                control.setText("" if value is None else str(value))

    def _load_values(self):
        self._loading = True
        settings = self.draft.preprocessing
        for key in self._fields:
            if key in settings:
                self._set_value(key, settings[key])
        methods = resolve_pipeline_plan(settings).to_config()["methods"]
        for key in ("temporal_filter", "interpolation", "spectrum", "target_metrics", "epoching"):
            self._set_value(key, methods[key])
        self._set_value("initial_reference_method", methods["initial_reference"])
        epoch = settings.get(ONSET_KEY, {})
        for key, default in (("offset_seconds", 0), ("source_sample_offset", 0), ("sample_count", None)):
            self._set_value(key, epoch.get(key, default))
        ica = settings.get(ICA_KEY, ICA_DEFAULTS)
        self._set_value("ica_enabled", ICA_KEY in settings)
        self._set_value("ica_solver", ica["method"])
        self._set_value("ica_max_iter", ica["max_iter"])
        self._set_value("ica_learning_rate", ica["learning_rate"])
        self._set_value("ica_anneal_step", ica["anneal_step"])
        self.iclabel_thresholds.set_thresholds(ica.get("thresholds", ICLABEL_DEFAULT_THRESHOLDS))
        self._refresh_ica()
        self._set_value("hardware_platform", resolve_hardware(settings).platform)
        self._set_value("channel_types", ", ".join(f"{key}={value}" for key, value in settings.get("channel_types", {}).items()))
        self._set_value("initial_reference_channels", ", ".join(settings.get("initial_reference_channels", [])))
        self._set_value("initial_reference", settings.get("initial_reference", "recorded"))
        experimental = self.draft.experimental_qc_settings
        for key in ("raw_signal_screening_enabled", "kurtosis_screening_enabled",
                    "condition_specific_interpolation_enabled", "interpolation_burden_review_enabled"):
            self._set_value(key, getattr(experimental, key))
        self._set_value("raw_spectral_screening_enabled", experimental.raw_spectral_screening.enabled)
        values = editor_values_for_protocol(self.draft.frequency_protocol)
        for key in self._page_fields["epochs"]:
            if hasattr(values, key):
                self._set_value(key, getattr(values, key))
        schema_count = len(values.condition_oddball_marker_codes) + len(values.recording_oddball_marker_codes)
        mapped = self.draft.frequency_protocol.condition_trigger_maps is not None
        if mapped:
            from Main_App.gui.trigger_maps_model import trigger_maps_summary
            self.marker_note.setText(trigger_maps_summary(self.draft.frequency_protocol) + ". Save or cancel guided setup before editing maps in Settings → Protocol.")
        else:
            self.marker_note.setText("Saved condition/recording trigger schemas are retained. Edit them in Settings → Protocol." if schema_count else "")
        self.marker_note.setVisible(mapped or bool(schema_count))
        self._forms["epochs"].setRowVisible(self._fields["oddball_marker_code"], not mapped)
        self._refresh_methods()
        self._loading = False
        self._refresh_capabilities()
        self._refresh_protocol_controls()
        pages = (page.id for page in PIPELINE_SETUP_PAGES[:-1])
        self._collected_values = {page_id: self._page_values(page_id) for page_id in pages}
        self._refresh_preset_status()

    def _set_row_visible(self, page_id, key, visible):
        self._forms[page_id].setRowVisible(self._fields[key], visible)

    def _page_values(self, page_id):
        values = {key: self._value(key) for key in self._page_fields[page_id]}
        if page_id == "ica":
            values["iclabel_thresholds"] = self.iclabel_thresholds.thresholds()
        return values

    def _uncollected_pages(self):
        return [page for page, values in self._collected_values.items() if self._page_values(page) != values]

    def _refresh_preset_status(self):
        self._preset_receipt = self.draft.preset_provenance()
        self._display_preset_status()

    def _display_preset_status(self):
        if self._loading:
            return
        receipt = self._preset_receipt
        self.preset_status.setVisible(bool(receipt))
        if receipt:
            if receipt.get("unavailable"):
                label = receipt["label"]
            else:
                changes = receipt["changes"]
                pending = self._uncollected_pages()
                if pending:
                    # Draft setters replace their values. Preview the editors with
                    # the same normalization used on Next, without committing text.
                    preview = copy(self.draft)
                    try:
                        for page_id in pending:
                            self._update_page_draft(page_id, preview)
                        changes = preview.preset_provenance()["changes"]
                    except (ValueError, RuntimeError):
                        self.preset_status.setText(f"Editing {receipt['name']}")
                        return
                label = f"Customized from {receipt['name']}" if changes else f"Using {receipt['name']}"
            self.preset_status.setText(label)

    def _apply_preset(self, preset_id):
        try:
            # Back navigation deliberately keeps uncommitted editor text. Merge
            # those values first so a stage-specific preset preserves other edits.
            self._collect_pages(self._uncollected_pages())
            self.draft.apply_preset(preset_id)
            self._load_values()
            self.preset_picker.refresh()
            self.error_banner.hide()
        except (ValueError, RuntimeError) as exc:
            self._error(str(exc))

    def _refresh_capabilities(self, *_):
        if self._loading or "raw_spectral_screening_enabled" not in self._fields:
            return
        capabilities = self.draft.capabilities
        policy = self.draft.control_policy
        recorded = policy.initial_reference_editor == "selected_channels"
        fixed_reference = policy.initial_reference_editor == "fixed"
        selected = self._value("initial_reference") == "channels"
        acquired = self._value("initial_reference_method") == ACQUIRED_REFERENCE
        method_picker = self._fields["initial_reference_method"]
        method_picker.model().item(method_picker.findData(ACQUIRED_REFERENCE)).setEnabled(
            capabilities.supports_template_spatial_tools)
        for key in ("ref_chan1", "ref_chan2"):
            self._set_row_visible("reference", key, not recorded and not fixed_reference and not acquired)
        self._set_row_visible("reference", "initial_reference", recorded and not fixed_reference and not acquired)
        self._set_row_visible("reference", "initial_reference_channels", recorded and not fixed_reference and selected and not acquired)
        self._set_row_visible("reference", "drop_reference_channels", recorded and not fixed_reference and selected and not acquired)
        self.reference_note.setText("This montage uses a fixed reference and channel set." if fixed_reference else "")
        self.reference_note.setVisible(fixed_reference)
        self._fields["max_chan_idx_keep"].setEnabled(policy.channel_limit_editable)
        self._fields["downsample"].setEnabled(capabilities.resampling_allowed)
        self.resampling_note.setText("" if capabilities.resampling_allowed else f"This recording retains its native {capabilities.required_sfreq:g} Hz sampling grid.")
        self.resampling_note.setVisible(not capabilities.resampling_allowed)
        self._fields["electrode_montage"].setEnabled(policy.montage_editable)
        self._fields["electrode_mapping_profile"].setEnabled(policy.mapping_editable)
        self._set_row_visible("recording", "channel_types", policy.channel_roles_editable)
        self._fields["line_noise_frequency_hz"].setEnabled(bool(self._value("line_noise_filter_enabled")))
        self._fields["raw_signal_screening_enabled"].setEnabled(capabilities.raw_screening_supported)
        self._fields["interpolation"].setEnabled(capabilities.interpolation_allowed)
        self.manual_repair_button.setEnabled(capabilities.interpolation_allowed)
        self._fields["removed_electrode_detection_mode"].setEnabled(capabilities.removed_electrode_screening_supported)
        self._fields["kurtosis_screening_enabled"].setEnabled(capabilities.kurtosis_screening_supported)
        self._fields["rejection_z"].setEnabled(capabilities.kurtosis_screening_supported and self._value("kurtosis_screening_enabled"))
        self._fields["kurtosis_auto_interpolate_all"].setEnabled(capabilities.kurtosis_screening_supported and self._value("kurtosis_screening_enabled"))
        self._fields["manual_removed_electrodes_enabled"].setEnabled(capabilities.interpolation_allowed)
        for key in ("condition_specific_interpolation_enabled", "interpolation_burden_review_enabled"):
            self._fields[key].setEnabled(capabilities.condition_repair_supported)
        self.qc_note.setText("Calibrated kurtosis screening is unavailable for this recording setup.")
        self.qc_note.setVisible(not capabilities.kurtosis_screening_supported)
        mapping = self._fields["electrode_mapping_profile"]
        allowed = {key for key, _label in policy.allowed_mappings}
        for index in range(mapping.count()):
            mapping.model().item(index).setEnabled(mapping.itemData(index) in allowed)
        montage = self._fields["electrode_montage"]
        allowed_montages = {key for key, _label in policy.allowed_montages}
        for index in range(montage.count()):
            montage.model().item(index).setEnabled(montage.itemData(index) in allowed_montages)

    def _refresh_protocol_controls(self, *_):
        if self._loading or "oddball_marker_code" not in self._fields:
            return
        onset = self._value("epoching") == ONSET_METHOD
        self.spectra_note.setText(
            "After processing, use File → Export regional SNR to choose electrodes, target frequencies and noise bins."
            if onset else self.cohort_harmonic_guidance)
        for key in ("source_sample_offset", "offset_seconds", "sample_count"):
            self._set_row_visible("epochs", key, onset)
        for key in ("oddball_input_mode", "analysis_window_mode"):
            self._set_row_visible("epochs", key, not onset)
        self._set_row_visible("epochs", "oddball_marker_code", not onset and self.draft.frequency_protocol.condition_trigger_maps is None)
        recurrence = self._value("oddball_input_mode") == ODDBALL_INPUT_MODE_RECURRENCE
        self._set_row_visible("epochs", "oddball_every_n", onset or recurrence)
        self._set_row_visible("epochs", "entered_oddball_rate_hz", not onset and not recurrence)
        mode = self._value("analysis_window_mode")
        self._set_row_visible("epochs", "requested_duration_seconds", not onset and mode == ANALYSIS_WINDOW_MODE_DURATION)
        self._set_row_visible("epochs", "expected_analyzed_oddball_cycles", not onset and mode == ANALYSIS_WINDOW_MODE_CYCLES)

    def _refresh_methods(self):
        method = self._value("temporal_filter")
        order = BUTTERWORTH_ORDERS.get(method)
        if order is not None:
            self.filter_note.setText(f"Order {order} per pass gives a nominal roll-off of about "
                                     f"{order * 12} dB per octave per edge. At an entered cutoff, "
                                     "the two-pass filter retains half the amplitude.")
        elif method == FIR_METHOD:
            self.filter_note.setText("The entered values mark the passband edges. Each transition spans 0.1 Hz.")
        elif method == FFT_HANN_METHOD:
            self.filter_note.setText("Filters each continuous segment on its FFT grid. Transition widths are 0.01 Hz at the lower edge and 1 Hz at the upper edge.")
        else:
            self.filter_note.clear()
        self.filter_note.setVisible(bool(self.filter_note.text()))
        methods = self.draft.method_rows_by_page()
        for page_id, table in self._method_tables.items():
            rows = methods[page_id]
            table.setRowCount(len(rows))
            for row, values in enumerate(rows):
                for column, value in enumerate(values):
                    table.setItem(row, column, QTableWidgetItem(str(value)))
            table.resizeRowsToContents()
            table.setFixedHeight(table.horizontalHeader().sizeHint().height()
                                 + table.verticalHeader().length() + 2 * table.frameWidth() + 2)

    def _update_method_preview(self, *_):
        if self._loading:
            return
        detector_mode = self._value("removed_electrode_detection_mode")
        if detector_mode != self.draft.preprocessing["removed_electrode_detection_mode"]:
            self.draft.confirm_removed_electrode_choice(detector_mode)
        self.draft.update_preprocessing({
            "line_noise_filter_enabled": self._value("line_noise_filter_enabled"),
        })
        for stage in ("temporal_filter", "interpolation", "spectrum", "target_metrics"):
            self.draft.select_method(stage, self._value(stage))
        experimental = self.draft.experimental_qc_settings
        self.draft.update_experimental_qc_settings(replace(experimental,
            raw_signal_screening_enabled=self._value("raw_signal_screening_enabled"),
            kurtosis_screening_enabled=self._value("kurtosis_screening_enabled"),
            condition_specific_interpolation_enabled=self._value("condition_specific_interpolation_enabled"),
            interpolation_burden_review_enabled=self._value("interpolation_burden_review_enabled"),
            raw_spectral_screening=replace(experimental.raw_spectral_screening, enabled=self._value("raw_spectral_screening_enabled"))))
        self._refresh_methods()

    def _choose_hardware(self, *_):
        previous = resolve_hardware(self.draft.preprocessing)
        selected = self._value("hardware_platform")
        if previous.confirmed and not confirm_hardware_change(self, previous.platform, selected):
            self._set_value("hardware_platform", previous.platform)
            return
        # Back navigation preserves unfinished text. Hardware confirmation only
        # resets its dependent controls, never an unrelated filter/protocol edit.
        retained = {key: self._value(key) for key in (
            *self._page_fields["filtering"], *self._page_fields["epochs"], *self._page_fields["ica"], "rejection_z",
        )}
        target_rate = self._value("downsample")
        thresholds = self.iclabel_thresholds.thresholds()
        try:
            self.draft.confirm_hardware(selected, confirmed_change=True)
            self._load_values()
            for key, value in retained.items():
                self._set_value(key, value)
            self.iclabel_thresholds.set_thresholds(thresholds)
            if self.draft.capabilities.resampling_allowed:
                self._set_value("downsample", target_rate)
            self._refresh_ica()
            self._refresh_capabilities()
            self._refresh_protocol_controls()
            self.preset_picker.refresh()
            self._refresh_preset_status()
            self.error_banner.hide()
        except ValueError as exc:
            self._set_value("hardware_platform", previous.platform)
            self._error(str(exc))

    def _collect_page(self, page_id):
        self._update_page_draft(page_id, self.draft)
        self._collected_values[page_id] = self._page_values(page_id)

    def _update_page_draft(self, page_id, draft):
        if page_id == "recording":
            hardware = resolve_hardware(draft.preprocessing)
            if not hardware.confirmed:
                draft.confirm_hardware(hardware.platform)
            values = {key: self._value(key) for key in ("electrode_montage", "electrode_mapping_profile")}
            if draft.control_policy.channel_roles_editable:
                values["channel_types"] = self._value("channel_types")
            draft.update_preprocessing(values)
        elif page_id == "reference":
            draft.select_method("initial_reference", self._value("initial_reference_method"))
            values = {"max_chan_idx_keep": self._value("max_chan_idx_keep") or None}
            if draft.control_policy.initial_reference_editor == "selected_channels":
                selected = self._value("initial_reference") == "channels"
                values.update(initial_reference=self._value("initial_reference"),
                              initial_reference_channels=self._value("initial_reference_channels") if selected else [],
                              drop_reference_channels=selected and self._value("drop_reference_channels"))
            elif draft.control_policy.initial_reference_editor == "legacy_pair":
                values.update(ref_chan1=self._value("ref_chan1"), ref_chan2=self._value("ref_chan2"))
            draft.update_preprocessing(values)
        elif page_id == "ica":
            self._collect_ica(draft)
        elif page_id in ("filtering", "resampling"):
            if page_id == "filtering":
                draft.select_method("temporal_filter", self._value("temporal_filter"))
            draft.update_preprocessing({key: self._value(key) for key in self._page_fields[page_id]
                                             if key != "temporal_filter"})
        elif page_id == "screening":
            mode = self._value("removed_electrode_detection_mode")
            if (mode != draft.preprocessing["removed_electrode_detection_mode"]
                    or draft.preprocessing["removed_electrode_detection_choice_status"] != "ready"):
                draft.confirm_removed_electrode_choice(mode)
            experimental = draft.experimental_qc_settings
            draft.update_experimental_qc_settings(replace(experimental,
                raw_signal_screening_enabled=self._value("raw_signal_screening_enabled"),
                raw_spectral_screening=replace(experimental.raw_spectral_screening, enabled=self._value("raw_spectral_screening_enabled"))))
        elif page_id == "qc":
            enabled = self._value("kurtosis_screening_enabled")
            if enabled:
                draft.update_preprocessing({key: self._value(key) for key in ("rejection_z", "kurtosis_auto_interpolate_all")})
            draft.update_experimental_qc_settings({"kurtosis_screening_enabled": enabled})
        elif page_id == "repair":
            draft.select_method("interpolation", self._value("interpolation"))
            draft.update_preprocessing({"manual_removed_electrodes_enabled": self._value("manual_removed_electrodes_enabled")})
            draft.update_experimental_qc_settings({key: self._value(key) for key in (
                "condition_specific_interpolation_enabled", "interpolation_burden_review_enabled")})
        elif page_id == "spectra":
            draft.select_method("spectrum", self._value("spectrum"))
            draft.select_method("target_metrics", self._value("target_metrics"))
        elif page_id == "epochs":
            current = editor_values_for_protocol(draft.frequency_protocol)
            epoch_method = self._value("epoching")
            if epoch_method == ONSET_METHOD:
                existing = draft.frequency_protocol
                if existing.condition_trigger_maps or existing.condition_oddball_marker_codes or existing.recording_oddball_marker_codes:
                    raise ValueError("A trial-file onset window cannot replace project-specific trigger maps.")
                try:
                    epoch = dict(offset_seconds=float(self._value("offset_seconds")),
                                 source_sample_offset=int(self._value("source_sample_offset")),
                                 sample_count=int(self._value("sample_count")))
                except ValueError as exc:
                    raise ValueError("Enter a time offset and whole numbers for the source offset and output sample count.") from exc
                protocol = FrequencyProtocol.onset_only(self._value("presentation_rate_hz"), self._value("oddball_every_n"))
                draft.update_preprocessing({ONSET_KEY: epoch})
                draft.select_method("epoching", epoch_method)
                draft.update_frequency_protocol(protocol)
                draft.validate_page(page_id)
                return
            draft.select_method("epoching", epoch_method)
            if ONSET_KEY in draft.preprocessing:
                draft.set_optional_method(ONSET_KEY, None)
            unchanged = all(self._value(key) == getattr(current, key) for key in self._page_fields["epochs"] if hasattr(current, key))
            target = draft.preprocessing["downsample"]
            window = draft.frequency_protocol.analysis_window
            if (unchanged and draft.frequency_protocol.is_ready
                    and (window is None or window.target_sampling_rate_hz == target)):
                draft.validate_page(page_id)
                return
            protocol = build_manual_protocol(
                presentation_rate_hz=self._value("presentation_rate_hz"),
                oddball_input_mode=self._value("oddball_input_mode"),
                oddball_every_n=self._value("oddball_every_n"),
                oddball_rate_hz=self._value("entered_oddball_rate_hz"),
                expected_analyzed_oddball_cycles=self._value("expected_analyzed_oddball_cycles"),
                oddball_marker_code=self._value("oddball_marker_code"),
                existing_protocol=draft.frequency_protocol, require_ready=True,
                analysis_window_mode=self._value("analysis_window_mode"),
                requested_duration_seconds=self._value("requested_duration_seconds"),
                target_sampling_rate_hz=draft.preprocessing["downsample"],
            )
            draft.update_frequency_protocol(protocol)
        draft.validate_page(page_id)

    def _navigate(self, index):
        if self._loading or index == self._current_page or not 0 <= index < len(PIPELINE_SETUP_PAGES):
            return
        if index < self._current_page:
            page_id = PIPELINE_SETUP_PAGES[self._current_page].id
            if page_id in self._collected_values and self._page_values(page_id) != self._collected_values[page_id]:
                try:
                    self._collect_page(page_id)
                except (ValueError, RuntimeError):
                    # The user can go back to correct a prerequisite. The
                    # unfinished text stays in the form until it is valid.
                    pass
            self._show_page(index)
            return
        try:
            self._collect_page(PIPELINE_SETUP_PAGES[self._current_page].id)
            if PIPELINE_SETUP_PAGES[index].id == "review":
                self._collect_all()
                self._refresh_review()
        except (ValueError, RuntimeError) as exc:
            self._error(str(exc))
            with QSignalBlocker(self.navigation):
                self.navigation.setCurrentRow(self._current_page)
            return
        self._show_page(index)

    def _show_page(self, index):
        self._current_page = index
        self.pages.setCurrentIndex(index)
        with QSignalBlocker(self.navigation):
            self.navigation.setCurrentRow(index)
        final = index == len(PIPELINE_SETUP_PAGES) - 1
        self.back_button.setEnabled(index > 0)
        self.next_button.setVisible(not final)
        self.save_button.setVisible(final)
        if not final:
            self._refresh_methods()
        if PIPELINE_SETUP_PAGES[index].id == "recording":
            self.preset_picker.refresh()
        self._refresh_preset_status()
        self.error_banner.hide()

    def _collect_pages(self, page_ids):
        for page_id in page_ids:
            try:
                self._collect_page(page_id)
            except (ValueError, RuntimeError):
                index = next(i for i, page in enumerate(PIPELINE_SETUP_PAGES) if page.id == page_id)
                self._show_page(index)
                raise

    def _collect_all(self):
        self._collect_pages(page.id for page in PIPELINE_SETUP_PAGES[:-1])
        self.draft.validate()

    @staticmethod
    def _display(value):
        if isinstance(value, bool):
            return "On" if value else "Off"
        if value is None or value == "":
            return "—"
        if isinstance(value, (list, tuple)):
            return ", ".join(map(str, value)) or "—"
        return str(value)

    def _refresh_review(self):
        rows = []
        receipt = self.draft.preset_provenance()
        preset_changes = receipt["changes"] if receipt else {}
        if receipt:
            label = receipt["label"] if receipt.get("unavailable") else f"{receipt['label']} (v{receipt['version']})"
            rows.append(("Recording setup", "Starting pipeline", label, 0))
        self.preset_changes_table.setRowCount(len(preset_changes))
        for row, (key, change) in enumerate(sorted(preset_changes.items())):
            field = key.rsplit(".", 1)[-1]
            control = self._fields.get(field)
            label = self._field_labels.get(field, key.replace("_", " ").replace(".", " · "))
            for column, value in enumerate((label, change["from"], change["to"])):
                text = self._display(value)
                if column and isinstance(control, QComboBox):
                    index = control.findData(value)
                    if index >= 0:
                        text = control.itemText(index)
                item = QTableWidgetItem(text)
                item.setToolTip(key if column == 0 else text)
                self.preset_changes_table.setItem(row, column, item)
        self.preset_changes_table.resizeRowsToContents()
        self.review_tabs.setTabVisible(self.review_tabs.indexOf(self.preset_changes_table), bool(preset_changes))
        methods = self.draft.method_rows_by_page()
        if self.draft.frequency_protocol.condition_trigger_maps is not None:
            from Main_App.gui.trigger_maps_model import trigger_maps_summary
            rows.append(("Recording", "Source trigger maps", trigger_maps_summary(self.draft.frequency_protocol), 0))
        for page_index, page in enumerate(PIPELINE_SETUP_PAGES[:-1]):
            for key in self._page_fields[page.id]:
                if not self._forms[page.id].isRowVisible(self._fields[key]):
                    continue
                control = self._fields[key]
                if isinstance(control, QComboBox):
                    value = control.currentText()
                elif key in ("high_pass", "low_pass", "downsample", "rejection_z", "max_chan_idx_keep"):
                    value = self._display(self.draft.preprocessing[key])
                    if key == "max_chan_idx_keep" and self.draft.preprocessing[key] is None:
                        value = "All scalp channels"
                elif key == "ica_learning_rate" and not self._value(key):
                    value = "Automatic"
                else:
                    value = self._display(self._value(key))
                rows.append((page.label, self._field_labels[key], value, page_index))
            if page.id == "repair":
                for recording, selection in self.draft.preprocessing.get(MANUAL_REPAIR_KEY, {}).items():
                    rows.append((page.label, f"Manual electrodes · {recording}", self._display(selection["channels"]), page_index))
            if page.id == "ica" and ICA_KEY in self.draft.preprocessing:
                config = self.draft.preprocessing[ICA_KEY]
                reviews = config["reviews"]
                if config["method"] == ICLABEL_METHOD:
                    for key, threshold in config["thresholds"].items():
                        value = "Off" if threshold is None else f"{100 * threshold:g}%"
                        rows.append((page.label, f"{CLASS_LABELS[key]} threshold", value, page_index))
                status = ("Processing checks each saved choice against the recording and fitted components."
                          if reviews else "Run Processing to prepare fits for review.")
                rows.append((page.label, "Component review", status, page_index))
                for recording, decision in reviews.items():
                    excluded = decision["exclude"]
                    value = (", ".join(f"Remove IC {index + 1}" for index in excluded)
                             if excluded else "Keep all components")
                    if config["method"] == ICLABEL_METHOD and not iclabel_review_current(
                        decision, decision["fit_id"], config["thresholds"]
                    ):
                        value = "Review with updated thresholds"
                    rows.append((page.label, f"Saved choice · {recording}",
                                 f"{value} · fit {decision['fit_id'][:8]}", page_index))
            rows.extend((page.label, step, method, page_index) for step, method in methods[page.id])
        self.review_table.setRowCount(len(rows))
        for row, (section, setting, value, index) in enumerate(rows):
            for column, text in enumerate((section, setting, value)):
                self.review_table.setItem(row, column, QTableWidgetItem(str(text)))
            edit = make_action_button("Edit", compact=True, variant="tertiary", parent=self.review_table)
            edit.setAccessibleName(f"Edit {setting}")
            edit.clicked.connect(lambda _checked=False, target=index: self._navigate(target))
            self.review_table.setCellWidget(row, 3, edit)
        self.review_table.resizeRowsToContents()
        changes = self.draft.review_changes()
        self.changes_table.setRowCount(len(changes))
        for row, change in enumerate(changes):
            for column, value in enumerate((change.label, self._display(change.before), self._display(change.after))):
                self.changes_table.setItem(row, column, QTableWidgetItem(value))
        self.changes_table.resizeRowsToContents()
        self.review_tabs.setTabEnabled(self.review_tabs.indexOf(self.changes_table), bool(changes))
        self.review_tabs.setCurrentWidget(self.changes_table if changes else self.review_table)
        self.review_notice.set_text("Changed processing settings require reprocessing before existing results can be reused.")
        self.review_notice.setVisible(self.draft.requires_reprocessing)

    def _error(self, message):
        self.error_banner.set_text(message)
        self.error_banner.show()

    def _save(self):
        if self._current_page != len(PIPELINE_SETUP_PAGES) - 1:
            return
        try:
            self._collect_all()
            unavailable = self._can_save() if self._can_save is not None else ""
            if unavailable:
                raise ValueError(unavailable)
        except (ValueError, RuntimeError) as exc:
            self._error(str(exc))
            return
        self.error_banner.hide()
        self._pending_reprocessing = self.draft.requires_reprocessing
        self._set_saving(True)
        try:
            self._save_worker = _PipelineSaveWorker(self.draft, self.project, self)
            self._save_worker.finished.connect(self._save_finished)
            self._save_worker.start()
            if not self._save_worker.isRunning() and not self._save_worker.isFinished():
                raise RuntimeError("Could not start the pipeline save thread.")
        except Exception as exc:
            logger.exception("Could not start pipeline setup save")
            worker = self._save_worker
            self._save_worker = None
            if worker is not None:
                worker.deleteLater()
            self._set_saving(False)
            self._error(str(exc) or "Could not start saving the pipeline.")

    def _set_saving(self, saving):
        for widget in (self.navigation, self.pages, self.cancel_button,
                       self.back_button, self.next_button, self.save_button):
            widget.setEnabled(not saving)
        self.save_button.setText("Saving…" if saving else "Save pipeline")

    @Slot()
    def _save_finished(self):
        worker = self._save_worker
        self._save_worker = None
        error = worker.error
        worker.deleteLater()
        self._set_saving(False)
        if error:
            self._error(error)
        else:
            self.requires_reprocessing_saved = self._pending_reprocessing
            self.accept()

    def reject(self):
        if self._save_worker is None:
            super().reject()

    def closeEvent(self, event):
        if self._save_worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)
