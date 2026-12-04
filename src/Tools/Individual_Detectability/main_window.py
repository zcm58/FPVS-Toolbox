from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSignalBlocker, QThread, QThreadPool, Qt, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPlainTextEdit,
    QSizePolicy,
    QSpinBox,
    QDoubleSpinBox,
    QStyle,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QFileDialog,
    QHeaderView,
)

from Main_App.gui.components import (
    AppDialog,
    PathPickerRow,
    SectionCard,
    SurfaceSize,
    StatusBanner,
    configure_window_surface,
    fixed_width_font,
    make_action_button,
    make_form_layout,
    make_section_grid_layout,
    make_info_button,
    show_error,
    show_tool_info,
)
from Main_App.projects import (
    EXCEL_SUBFOLDER_NAME,
    GroupInfo,
    load_project_manifest_for_dataset_path,
    repeated_session_tool_block_reason,
    resolve_active_project_root,
    resolve_output_directory,
    resolve_project_excel_root,
)

from Main_App.processing.canonical_harmonics import (
    CANONICAL_HARMONIC_SOURCE,
    CUSTOM_HARMONIC_SOURCE,
)
from .conditions import (
    ConditionInfo,
    DetectabilitySettings,
    discover_conditions,
    parse_participant_id,
    participant_sort_key,
    sanitize_filename_stem,
)
from .worker import IndividualDetectabilityWorker, ManagedConditionScan, RunRequest
from .tool_info import INDIVIDUAL_DETECTABILITY_TOOL_INFO


logger = logging.getLogger(__name__)


class IndividualDetectabilityWindow(QWidget):
    def __init__(
        self,
        parent: QWidget | None = None,
        project_root: str | None = None,
        *,
        embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        surface_size = SurfaceSize(width=1200, height=780)
        if not embedded:
            surface_size = SurfaceSize(width=1200, height=780, min_width=1050)
        configure_window_surface(
            self,
            title="Individual Detectability",
            size=surface_size,
        )
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._project_root = self._resolve_project_root(project_root)
        self._last_dir: Optional[Path] = None
        self._scanned_root: Path | None = None
        self._participant_exclusions: set[str] = set()
        self._conditions: list[ConditionInfo] = []
        self._settings_error = ""
        self._scan_error = ""
        self._scan_job: ManagedConditionScan | None = None
        self._retired = False
        self._thread: Optional[QThread] = None
        self._worker: Optional[IndividualDetectabilityWorker] = None
        self._custom_harmonic_list_text = ", ".join(
            [str(h) for h in DetectabilitySettings().oddball_harmonics_hz]
        )

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("individual_detectability_tabs")
        self.tabs.setDocumentMode(True)
        self.tabs.setStyleSheet(
            "QTabWidget#individual_detectability_tabs::pane {"
            " border: none; background: transparent; }"
            "QGroupBox#individual_detectability_input,"
            "QGroupBox#individual_detectability_output,"
            "QGroupBox#individual_detectability_run {"
            " border: none; background: transparent; }"
        )
        self.basic_tab = QWidget()
        self.advanced_tab = QWidget()
        self.tabs.addTab(self.basic_tab, "Basic")
        self.tabs.addTab(self.advanced_tab, "Advanced")
        layout.addWidget(self.tabs)

        self._build_basic_tab()
        self._build_advanced_tab()
        self._apply_button_icons()

        self._refresh_conditions()

    def _resolve_project_root(self, provided_root: str | None) -> Optional[Path]:
        return resolve_active_project_root(
            provided_root,
            current_project=getattr(self.parent(), "currentProject", None),
        )

    def _build_basic_tab(self) -> None:
        self.basic_grid = make_section_grid_layout(
            row_stretches=(0, 4, 1),
            column_stretches=(1, 1),
        )
        self.basic_tab.setLayout(self.basic_grid)

        input_group = self._build_input_group()
        self.basic_grid.addWidget(input_group, 0, 0, 1, 2)
        self.basic_grid.addWidget(self._build_conditions_group(), 1, 0)
        self.basic_grid.addWidget(self._build_participant_group(), 1, 1)
        output_group = self._build_output_group()
        self.basic_grid.addWidget(output_group, 2, 0)
        run_group = self._build_bottom_panel()
        self.basic_grid.addWidget(run_group, 2, 1)
        for group in (input_group, output_group, run_group):
            group.shell_layout.setContentsMargins(0, 0, 0, 0)

    def _build_input_group(self) -> SectionCard:
        group = SectionCard("Input data", object_name="individual_detectability_input")
        self.individual_detectability_info_btn = make_info_button(
            parent=group,
            tooltip="About Individual Detectability",
            object_name="individual_detectability_tool_info_btn",
        )
        self.individual_detectability_info_btn.clicked.connect(
            lambda: show_tool_info(self, INDIVIDUAL_DETECTABILITY_TOOL_INFO)
        )
        group.header.add_action_widget(self.individual_detectability_info_btn)
        group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        layout = make_form_layout()

        self.input_root_row = PathPickerRow(
            "Choose Excel Folder",
            group,
            placeholder="Select Excel root folder",
        )
        self.input_root_row.setObjectName("individual_detectability_input_root_row")
        self.input_root_edit = self.input_root_row.line_edit
        self.input_root_edit.setAccessibleName("Processed Excel folder")
        self.input_root_btn = self.input_root_row.button
        self.input_root_btn.clicked.connect(self._browse_input_root)
        self.refresh_btn = make_action_button("Refresh conditions", compact=True, parent=group)
        self.refresh_btn.clicked.connect(self._refresh_conditions)

        layout.addRow("Excel root folder:", self.input_root_row)
        layout.addRow("", self.refresh_btn)
        group.content_layout.addLayout(layout)
        return group

    def _build_conditions_group(self) -> SectionCard:
        group = SectionCard("Conditions", object_name="individual_detectability_conditions")
        group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = group.content_layout

        self.group_picker = QComboBox(group)
        self.group_picker.setAccessibleName("Participant group")
        self.group_picker.setToolTip("Select a group to include in the figures")
        self.group_picker.currentIndexChanged.connect(self._apply_group_selection)
        group.header.add_action_widget(self.group_picker)
        self.group_picker.hide()

        self.conditions_list = QListWidget()
        self.conditions_list.setAccessibleName("Conditions to include")
        self.conditions_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.conditions_list.itemChanged.connect(self._on_condition_check_changed)

        button_row = QWidget()
        button_layout = QHBoxLayout(button_row)
        button_layout.setContentsMargins(0, 0, 0, 0)
        button_layout.setSpacing(6)
        self.select_all_btn = make_action_button("Select all", compact=True, parent=group)
        self.select_all_btn.clicked.connect(lambda: self._set_all_conditions(True))
        self.select_none_btn = make_action_button("Select none", compact=True, parent=group)
        self.select_none_btn.clicked.connect(lambda: self._set_all_conditions(False))
        button_layout.addWidget(self.select_all_btn)
        button_layout.addWidget(self.select_none_btn)
        button_layout.addStretch(1)

        self.conditions_summary = QLabel("Selected conditions: 0 | Total files: 0")
        self.conditions_summary.setProperty("caption", True)

        layout.addWidget(self.conditions_list)
        layout.addWidget(button_row)
        layout.addWidget(self.conditions_summary)
        return group

    def _build_output_group(self) -> SectionCard:
        group = SectionCard("Output", object_name="individual_detectability_output")
        group.set_compact()
        layout = group.content_layout

        form = make_form_layout()

        self.output_root_row = PathPickerRow(
            "Choose Folder",
            group,
            placeholder="Select output folder",
            compact_button=True,
        )
        self.output_root_row.setObjectName("individual_detectability_output_root_row")
        self.output_root_edit = self.output_root_row.line_edit
        self.output_root_edit.setAccessibleName("Figure output folder")
        self.output_root_btn = self.output_root_row.button
        self.output_root_btn.setAccessibleName("Choose figure output folder")
        self.output_root_btn.clicked.connect(self._browse_output_root)
        self.output_root_open_btn = make_action_button("Open", compact=True, parent=group)
        self.output_root_open_btn.setAccessibleName("Open figure output folder")
        self.output_root_open_btn.clicked.connect(self._open_output_folder)
        self.output_root_open_btn.setEnabled(False)
        self.output_root_edit.textChanged.connect(self._update_open_output_button)
        self.output_root_row.row_layout.insertWidget(1, self.output_root_open_btn)
        form.addRow("Output folder:", self.output_root_row)

        layout.addLayout(form)

        formats = QLabel("PNG and PDF (600 DPI)", group)
        formats.setProperty("caption", True)
        self.open_on_complete_check = QCheckBox("Open output folder on completion")
        self.open_on_complete_check.setChecked(True)
        layout.addWidget(formats)
        layout.addWidget(self.open_on_complete_check)
        return group

    def _build_participant_group(self) -> SectionCard:
        group = SectionCard(
            "Participants",
            object_name="individual_detectability_participants",
        )
        group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = group.content_layout

        help_text = QLabel(
            "Exclusions apply to all selected conditions."
        )
        help_text.setWordWrap(True)
        help_text.setProperty("caption", True)

        filter_row = QWidget()
        filter_layout = QHBoxLayout(filter_row)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        filter_layout.setSpacing(6)
        self.participant_search = QLineEdit()
        self.participant_search.setAccessibleName("Search participants")
        self.participant_search.setPlaceholderText("Search participants")
        self.participant_search.textChanged.connect(self._apply_participant_filter)
        self.show_excluded_check = QCheckBox("Show only excluded")
        self.show_excluded_check.stateChanged.connect(self._apply_participant_filter)
        filter_layout.addWidget(self.participant_search, 1)
        filter_layout.addWidget(self.show_excluded_check)

        self.participant_table = QTableWidget(0, 2)
        self.participant_table.setAccessibleName("Participant exclusions")
        self.participant_table.setHorizontalHeaderLabels(["Exclude", "Participant ID"])
        self.participant_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeToContents
        )
        self.participant_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch
        )
        self.participant_table.verticalHeader().setVisible(False)
        self.participant_table.itemChanged.connect(self._on_exclusion_changed)
        self.participant_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.participant_summary = QLabel("Excluded: 0 | Included: 0 | Total detected: 0")
        self.participant_summary.setProperty("caption", True)

        layout.addWidget(help_text)
        layout.addWidget(filter_row)
        layout.addWidget(self.participant_table)
        layout.addWidget(self.participant_summary)
        return group

    def _build_advanced_tab(self) -> None:
        layout = QVBoxLayout(self.advanced_tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        settings = DetectabilitySettings()

        settings_grid = QGridLayout()
        settings_grid.setContentsMargins(0, 0, 0, 0)
        settings_grid.setHorizontalSpacing(8)
        settings_grid.setVerticalSpacing(8)

        harmonics_group = SectionCard(
            "Harmonics & thresholds",
            object_name="individual_detectability_harmonics",
        )
        harm_layout = make_form_layout()

        self.canonical_harmonics_note = QLabel(
            "Default: use the processed dataset's significant harmonics."
        )
        self.canonical_harmonics_note.setWordWrap(True)
        self.canonical_harmonics_note.setProperty("caption", True)
        self.use_custom_harmonics_check = QCheckBox(
            "Use custom fixed harmonic list (advanced/exploratory)"
        )
        self.use_custom_harmonics_check.setChecked(False)
        self.use_custom_harmonics_check.stateChanged.connect(self._toggle_harmonic_mode)
        self.custom_harmonics_warning = StatusBanner(
            "Custom harmonics may not match the statistically significant harmonic "
            "list selected by FPVS Toolbox. Outputs will be labeled custom/exploratory.",
            harmonics_group,
            variant="warning",
        )
        self.custom_harmonics_warning.setObjectName(
            "individual_detectability_custom_harmonics_warning"
        )
        self.custom_harmonics_warning.setVisible(False)
        self.harmonics_edit = QLineEdit(self._custom_harmonic_list_text)
        self.harmonics_edit.textChanged.connect(self._update_summary_text)
        self.harmonics_edit.textChanged.connect(self._remember_custom_harmonics)
        self.z_threshold_spin = QDoubleSpinBox()
        self.z_threshold_spin.setDecimals(3)
        self.z_threshold_spin.setRange(-99.0, 99.0)
        self.z_threshold_spin.setValue(settings.z_threshold)
        self.z_threshold_spin.valueChanged.connect(self._update_summary_text)
        self.use_bh_fdr_check = QCheckBox("Use BH-FDR correction")
        self.use_bh_fdr_check.setChecked(settings.use_bh_fdr)
        self.use_bh_fdr_check.stateChanged.connect(self._toggle_fdr_alpha)
        self.fdr_alpha_spin = QDoubleSpinBox()
        self.fdr_alpha_spin.setDecimals(4)
        self.fdr_alpha_spin.setRange(0.0001, 1.0)
        self.fdr_alpha_spin.setSingleStep(0.01)
        self.fdr_alpha_spin.setValue(settings.fdr_alpha)
        self.fdr_alpha_spin.valueChanged.connect(self._update_summary_text)

        harmonics_group.content_layout.addWidget(self.canonical_harmonics_note)
        harm_layout.addRow("", self.use_custom_harmonics_check)
        harm_layout.addRow("Custom harmonics (Hz):", self.harmonics_edit)
        harm_layout.addRow("Z threshold:", self.z_threshold_spin)
        harm_layout.addRow("", self.use_bh_fdr_check)
        harm_layout.addRow("FDR alpha:", self.fdr_alpha_spin)
        harmonics_group.content_layout.addLayout(harm_layout)
        harmonics_group.content_layout.addWidget(self.custom_harmonics_warning)

        snr_group = SectionCard(
            "SNR mini-spectrum",
            object_name="individual_detectability_snr",
        )
        snr_layout = make_form_layout()

        self.half_window_spin = QDoubleSpinBox()
        self.half_window_spin.setDecimals(3)
        self.half_window_spin.setRange(0.01, 20.0)
        self.half_window_spin.setValue(settings.half_window_hz)
        self.half_window_spin.valueChanged.connect(self._update_summary_text)
        self.snr_ymin_spin = QDoubleSpinBox()
        self.snr_ymin_spin.setDecimals(2)
        self.snr_ymin_spin.setRange(-10.0, 10.0)
        self.snr_ymin_spin.setValue(settings.snr_ymin_fixed)
        self.snr_ymin_spin.valueChanged.connect(self._update_summary_text)
        self.snr_ymax_spin = QDoubleSpinBox()
        self.snr_ymax_spin.setDecimals(2)
        self.snr_ymax_spin.setRange(0.1, 50.0)
        self.snr_ymax_spin.setValue(settings.snr_ymax_fixed)
        self.snr_ymax_spin.valueChanged.connect(self._update_summary_text)
        self.show_mid_xtick_check = QCheckBox("Add ticks halfway between 0 Hz and each endpoint")
        self.show_mid_xtick_check.setChecked(settings.snr_show_mid_xtick)
        self.show_mid_xtick_check.stateChanged.connect(self._update_summary_text)

        snr_layout.addRow("Half window (Hz):", self.half_window_spin)
        snr_layout.addRow("SNR y-min:", self.snr_ymin_spin)
        snr_layout.addRow("SNR y-max:", self.snr_ymax_spin)
        snr_layout.addRow("", self.show_mid_xtick_check)
        snr_group.content_layout.addLayout(snr_layout)

        layout_group = SectionCard("Layout", object_name="individual_detectability_layout")
        layout_form = make_form_layout()

        self.grid_cols_spin = QSpinBox()
        self.grid_cols_spin.setRange(1, 10)
        self.grid_cols_spin.setValue(settings.grid_ncols)
        self.grid_cols_spin.valueChanged.connect(self._update_summary_text)
        self.letter_portrait_check = QCheckBox("Use letter portrait")
        self.letter_portrait_check.setChecked(settings.use_letter_portrait)
        self.letter_portrait_check.stateChanged.connect(self._update_summary_text)

        layout_form.addRow("Grid columns:", self.grid_cols_spin)
        layout_form.addRow("", self.letter_portrait_check)
        layout_group.content_layout.addLayout(layout_form)

        summary_group = SectionCard(
            "Run settings",
            object_name="individual_detectability_summary",
        )
        summary_group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.summary_box = QTextEdit()
        self.summary_box.setReadOnly(True)
        self.summary_box.setMinimumHeight(150)
        self.summary_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        summary_group.content_layout.addWidget(self.summary_box)

        settings_grid.addWidget(harmonics_group, 0, 0, 2, 1)
        settings_grid.addWidget(snr_group, 0, 1)
        settings_grid.addWidget(layout_group, 1, 1)
        settings_grid.addWidget(summary_group, 2, 0, 1, 2)
        settings_grid.setColumnStretch(0, 1)
        settings_grid.setColumnStretch(1, 1)
        settings_grid.setRowStretch(0, 0)
        settings_grid.setRowStretch(1, 0)
        settings_grid.setRowStretch(2, 1)
        layout.addLayout(settings_grid, 1)
        self._toggle_fdr_alpha()
        self._toggle_harmonic_mode()
        self._update_summary_text()

    def _build_bottom_panel(self) -> SectionCard:
        panel = SectionCard("Run", object_name="individual_detectability_run")
        panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        layout = panel.content_layout

        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(6)
        self.run_btn = make_action_button("Generate Figures", variant="primary", parent=panel)
        self.run_btn.clicked.connect(self._start_run)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Figure generation progress")
        self.progress.setValue(0)
        self.status_label = StatusBanner("", panel)
        self.status_label.setObjectName("individual_detectability_status")
        row_layout.addWidget(self.run_btn)
        row_layout.addWidget(self.progress, 1)

        self.view_generation_log_btn = make_action_button(
            "View log",
            variant="tertiary",
            compact=True,
            parent=panel,
        )
        self.view_generation_log_btn.setAccessibleName("View Individual Detectability generation log")
        panel.header.add_action_widget(self.view_generation_log_btn)

        self.log_dialog = AppDialog(
            "Individual Detectability log",
            self,
            size=SurfaceSize(width=760, height=500, min_width=560, min_height=360),
        )
        self.log_dialog.setModal(True)
        self.view_generation_log_btn.clicked.connect(self.log_dialog.open)
        self.log_box = QPlainTextEdit(self.log_dialog)
        self.log_box.setAccessibleName("Individual Detectability generation log")
        self.log_box.setReadOnly(True)
        self.log_box.setFont(fixed_width_font())
        self.log_box.setPlaceholderText("No log entries yet.")
        self.log_box.setProperty("logSurface", True)
        self.log_dialog.root_layout.addWidget(self.log_box, 1)
        log_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self.log_dialog)
        log_buttons.rejected.connect(self.log_dialog.reject)
        self.copy_log_btn = log_buttons.addButton(
            "Copy Log", QDialogButtonBox.ButtonRole.ActionRole
        )
        self.copy_log_btn.clicked.connect(self._copy_log)
        self.log_dialog.root_layout.addWidget(log_buttons)

        layout.addWidget(row)
        layout.addWidget(self.status_label)
        return panel

    def _apply_button_icons(self) -> None:
        style = QApplication.instance().style()
        self.input_root_btn.setIcon(style.standardIcon(QStyle.SP_DirOpenIcon))
        self.refresh_btn.setIcon(style.standardIcon(QStyle.SP_BrowserReload))
        self.output_root_btn.setIcon(style.standardIcon(QStyle.SP_DirOpenIcon))
        self.output_root_open_btn.setIcon(style.standardIcon(QStyle.SP_DialogOpenButton))
        self.run_btn.setIcon(style.standardIcon(QStyle.SP_MediaPlay))
        self.view_generation_log_btn.setIcon(style.standardIcon(QStyle.SP_FileDialogInfoView))

    def _set_default_input_root(self) -> None:
        if self._project_root is None:
            return
        candidate = self._project_root / EXCEL_SUBFOLDER_NAME
        try:
            manifest = load_project_manifest_for_dataset_path(self._project_root)
            if manifest is not None:
                candidate = resolve_project_excel_root(self._project_root, manifest)
                if "\x00" in str(candidate):
                    raise ValueError("The folder name contains a null character.")
        except (OSError, RuntimeError, ValueError) as exc:
            self._scan_error = f"Could not read the processed results path. Check project.json and refresh. {exc}"
            return
        if manifest is not None:
            try:
                output = resolve_output_directory(self._project_root, "Individual Detectability")
            except ValueError:
                logger.warning("No usable default Individual Detectability output folder.", exc_info=True)
            else:
                if not output.exists() or output.is_dir():
                    self.output_root_edit.setText(str(output))
        if manifest is not None or candidate.is_dir():
            self.input_root_edit.setText(str(candidate))

    def _browse_input_root(self) -> None:
        start_dir = self._default_browse_dir()
        folder = QFileDialog.getExistingDirectory(self, "Select Excel root folder", str(start_dir))
        if folder:
            self.input_root_edit.setText(folder)
            self._last_dir = Path(folder)
            self._refresh_conditions()

    def _browse_output_root(self) -> None:
        start_dir = self._default_browse_dir()
        folder = QFileDialog.getExistingDirectory(self, "Select output folder", str(start_dir))
        if folder:
            self.output_root_edit.setText(folder)
            self._last_dir = Path(folder)
            self._update_run_state()

    def _default_browse_dir(self) -> Path:
        if self._last_dir and self._last_dir.exists():
            return self._last_dir
        if self._project_root:
            candidate = self._project_root / EXCEL_SUBFOLDER_NAME
            if candidate.exists():
                return candidate
        return Path.home()

    def _refresh_conditions(self) -> None:
        if self._scan_job is not None:
            return
        if not self.input_root_edit.text().strip():
            self._set_default_input_root()
        root_text = self.input_root_edit.text().strip()
        root = Path(root_text) if root_text else None
        logger.info(
            "individual_detectability_scan_start",
            extra={
                "project_root": str(self._project_root) if self._project_root else "",
                "excel_root": root_text,
            },
        )
        if root is not None and self._project_root is not None and (self._project_root / "project.json").is_file():
            self._scan_job = ManagedConditionScan(self._project_root, root)
            self._scan_job.signals.finished.connect(self._conditions_loaded, Qt.ConnectionType.QueuedConnection)
            self.refresh_btn.setEnabled(False)
            self.input_root_btn.setEnabled(False)
            self._update_run_state()
            QThreadPool.globalInstance().start(self._scan_job)
            return
        try:
            conditions = discover_conditions(root) if root is not None else []
        except (OSError, ValueError) as exc:
            logger.warning("Individual Detectability input discovery failed.", exc_info=True)
            self._conditions_loaded([], [], f"Could not read the processed results. {exc}")
        else:
            self._conditions_loaded(conditions, [], self._scan_error if root is None else "")

    @Slot(object, object, str)
    def _conditions_loaded(self, conditions: list[ConditionInfo], groups: list[GroupInfo], error: str) -> None:
        self._scan_job = None
        if self._retired:
            return
        root_text = self.input_root_edit.text().strip()
        root = Path(root_text) if root_text else None
        unchecked_conditions = set()
        previous_group = None
        if root == self._scanned_root:
            previous_group = self.group_picker.currentData()
            unchecked_conditions = {
                (cond.name, cond.group.group_id if cond.group else None)
                for idx, cond in enumerate(self._conditions)
                if self.conditions_list.item(idx).checkState() == Qt.Unchecked
            }
        else:
            self._participant_exclusions.clear()
        self._scanned_root = root
        self._scan_error = error
        self._conditions = conditions
        self.refresh_btn.setEnabled(True)
        self.input_root_btn.setEnabled(True)
        logger.info(
            "individual_detectability_conditions_discovered",
            extra={
                "count": len(self._conditions),
                "conditions": [
                    {
                        "name": cond.name,
                        "path": str(cond.path),
                        "file_count": len(cond.files),
                        "sample_files": [p.name for p in cond.files[:5]],
                    }
                    for cond in self._conditions
                ],
            },
        )
        with QSignalBlocker(self.group_picker):
            self.group_picker.clear()
            self.group_picker.addItem("All available groups", None)
            for group in groups:
                label = group.label
                if label.casefold() != group.group_id.casefold():
                    label = f"{label} ({group.group_id})"
                self.group_picker.addItem(label, group.group_id)
            if previous_group is not None:
                idx = self.group_picker.findData(previous_group)
                if idx < 0:
                    self.group_picker.addItem(f"Unavailable group ({previous_group})", previous_group)
                    idx = self.group_picker.count() - 1
                self.group_picker.setCurrentIndex(idx)
            self.group_picker.setVisible(bool(groups) or previous_group is not None)
        with QSignalBlocker(self.conditions_list):
            self.conditions_list.clear()
            for cond in self._conditions:
                item = QListWidgetItem(f"{cond.display_name} ({len(cond.files)})")
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                key = (cond.name, cond.group.group_id if cond.group else None)
                item.setCheckState(Qt.Unchecked if key in unchecked_conditions else Qt.Checked)
                self.conditions_list.addItem(item)
        self._apply_group_selection()

    @Slot()
    def _apply_group_selection(self) -> None:
        group_id = self.group_picker.currentData()
        for idx, condition in enumerate(self._conditions):
            matches = group_id is None or (condition.group is not None and condition.group.group_id == group_id)
            self.conditions_list.item(idx).setHidden(not matches)
        self._update_condition_summary()
        self._populate_participants()
        self._update_run_state()

    def _on_condition_check_changed(self, _item: QListWidgetItem) -> None:
        self._update_condition_summary()
        self._populate_participants()
        self._update_run_state()

    def _set_all_conditions(self, checked: bool) -> None:
        with QSignalBlocker(self.conditions_list):
            for i in range(self.conditions_list.count()):
                item = self.conditions_list.item(i)
                if not item.isHidden():
                    item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self._update_condition_summary()
        self._populate_participants()
        self._update_run_state()

    def _selected_conditions(self) -> list[ConditionInfo]:
        selected: list[ConditionInfo] = []
        for idx, cond in enumerate(self._conditions):
            item = self.conditions_list.item(idx)
            if item and not item.isHidden() and item.checkState() == Qt.Checked:
                selected.append(cond)
        return selected

    def _update_condition_summary(self) -> None:
        selected = self._selected_conditions()
        total_files = sum(len(cond.files) for cond in selected)
        self.conditions_summary.setText(
            f"Selected conditions: {len(selected)} | Total files: {total_files}"
        )

    def _populate_participants(self) -> None:
        selected = self._selected_conditions()
        files = [f for cond in selected for f in cond.files]
        participants_set: set[str] = set()
        per_condition_parsed: dict[str, list[str]] = {}
        for cond in selected:
            cond_participants = cond.participant_ids or tuple(
                {pid for path in cond.files if (pid := parse_participant_id(path.stem))}
            )
            participants_set.update(cond_participants)
            per_condition_parsed[cond.display_name] = sorted(cond_participants, key=participant_sort_key)

        participants = sorted(participants_set, key=participant_sort_key)
        logger.info(
            "individual_detectability_participants_discovered",
            extra={
                "selected_conditions": [cond.name for cond in selected],
                "per_condition": {
                    cond.display_name: {
                        "file_count": len(cond.files),
                        "participant_count": len(per_condition_parsed[cond.display_name]),
                        "participants_sample": per_condition_parsed[cond.display_name][:20],
                    }
                    for cond in selected
                },
                "final_count": len(participants),
                "final_participants_sample": participants[:20],
            },
        )
        if files and not participants:
            logger.warning(
                "individual_detectability_participants_empty",
                extra={
                    "reason": "excel_files_found_but_no_participant_ids_parsed",
                    "sample_files": [p.name for p in files[:5]],
                },
            )

        with QSignalBlocker(self.participant_table):
            self.participant_table.setRowCount(len(participants))
            for row, pid in enumerate(participants):
                exclude_item = QTableWidgetItem()
                exclude_item.setFlags(
                    Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable
                )
                exclude_item.setCheckState(Qt.Checked if pid in self._participant_exclusions else Qt.Unchecked)
                pid_item = QTableWidgetItem(pid)
                pid_item.setFlags(pid_item.flags() & ~Qt.ItemIsEditable)
                self.participant_table.setItem(row, 0, exclude_item)
                self.participant_table.setItem(row, 1, pid_item)
        self._apply_participant_filter()

    def _on_exclusion_changed(self, item: QTableWidgetItem) -> None:
        participant = self.participant_table.item(item.row(), 1)
        if item.column() == 0 and participant is not None:
            if item.checkState() == Qt.Checked:
                self._participant_exclusions.add(participant.text())
            else:
                self._participant_exclusions.discard(participant.text())
        self._apply_participant_filter()
        self._update_run_state()

    def _apply_participant_filter(self) -> None:
        search = self.participant_search.text().strip().lower()
        only_excluded = self.show_excluded_check.isChecked()
        excluded = 0
        total = self.participant_table.rowCount()
        for row in range(total):
            pid_item = self.participant_table.item(row, 1)
            exclude_item = self.participant_table.item(row, 0)
            if not pid_item or not exclude_item:
                continue
            pid_text = pid_item.text().lower()
            is_excluded = exclude_item.checkState() == Qt.Checked
            if is_excluded:
                excluded += 1
            visible = True
            if search and search not in pid_text:
                visible = False
            if only_excluded and not is_excluded:
                visible = False
            self.participant_table.setRowHidden(row, not visible)
        included = total - excluded
        self.participant_summary.setText(
            f"Excluded: {excluded} | Included: {included} | Total detected: {total}"
        )

    def _toggle_fdr_alpha(self) -> None:
        enabled = self.use_bh_fdr_check.isChecked()
        self.fdr_alpha_spin.setEnabled(enabled)
        self._update_summary_text()

    def _toggle_harmonic_mode(self) -> None:
        custom = self.use_custom_harmonics_check.isChecked()
        self.harmonics_edit.setEnabled(custom)
        self.custom_harmonics_warning.setVisible(custom)
        if custom:
            self.harmonics_edit.setText(self._custom_harmonic_list_text)
        self._update_summary_text()

    def _remember_custom_harmonics(self, text: str) -> None:
        if self.use_custom_harmonics_check.isChecked():
            self._custom_harmonic_list_text = text

    def _update_summary_text(self) -> None:
        try:
            settings = self._collect_settings()
        except ValueError as exc:
            self._settings_error = str(exc)
            self.summary_box.setPlainText(self._settings_error)
            self._update_run_state()
            return
        self._settings_error = ""
        if settings.harmonic_source == CUSTOM_HARMONIC_SOURCE:
            harmonic_text = ", ".join([str(h) for h in settings.oddball_harmonics_hz])
            source_text = "Custom/exploratory fixed harmonic list"
        else:
            harmonic_text = "Resolved from FPVS Toolbox significant harmonics at run time"
            source_text = "FPVS Toolbox significant harmonics"
        summary = [
            f"Harmonic source: {source_text}",
            f"Harmonics: {harmonic_text}",
            f"Z threshold: {settings.z_threshold}",
            f"BH-FDR enabled: {settings.use_bh_fdr}",
            f"FDR alpha: {settings.fdr_alpha}",
            f"SNR half window: {settings.half_window_hz}",
            f"SNR y-limits: {settings.snr_ymin_fixed} to {settings.snr_ymax_fixed}",
            f"Additional halfway ticks: {settings.snr_show_mid_xtick}",
            f"Grid columns: {settings.grid_ncols}",
            f"Letter portrait: {settings.use_letter_portrait}",
        ]
        self.summary_box.setText("\n".join(summary))
        self._update_run_state()

    def _collect_settings(self) -> DetectabilitySettings:
        use_custom = self.use_custom_harmonics_check.isChecked()
        harmonics = self._parse_harmonics(self.harmonics_edit.text()) if use_custom else []
        return DetectabilitySettings(
            oddball_harmonics_hz=harmonics,
            harmonic_source=(
                CUSTOM_HARMONIC_SOURCE if use_custom else CANONICAL_HARMONIC_SOURCE
            ),
            z_threshold=float(self.z_threshold_spin.value()),
            use_bh_fdr=self.use_bh_fdr_check.isChecked(),
            fdr_alpha=float(self.fdr_alpha_spin.value()),
            half_window_hz=float(self.half_window_spin.value()),
            snr_ymin_fixed=float(self.snr_ymin_spin.value()),
            snr_ymax_fixed=float(self.snr_ymax_spin.value()),
            snr_show_mid_xtick=self.show_mid_xtick_check.isChecked(),
            grid_ncols=int(self.grid_cols_spin.value()),
            use_letter_portrait=self.letter_portrait_check.isChecked(),
        )

    def _parse_harmonics(self, text: str) -> list[float]:
        values: list[float] = []
        seen: set[float] = set()
        for token in text.split(","):
            token = token.strip()
            if not token:
                continue
            try:
                value = float(token)
            except ValueError as exc:
                raise ValueError(f"Custom harmonics: enter a frequency in Hz in place of '{token}'.") from exc
            if not math.isfinite(value) or value <= 0:
                raise ValueError("Custom harmonic frequencies must be finite and greater than zero.")
            if value in seen:
                raise ValueError(f"The custom harmonic {value:g} Hz appears more than once.")
            seen.add(value)
            values.append(value)
        if not values:
            raise ValueError("Enter at least one custom harmonic frequency in Hz.")
        return values

    def _collect_output_stems(self) -> dict[str, str]:
        suffix = "_custom_harmonics" if self.use_custom_harmonics_check.isChecked() else ""
        return {
            cond.name: sanitize_filename_stem(
                f"{cond.name}_individual_detectability_grid{suffix}"
            )
            for cond in self._selected_conditions()
        }

    def _excluded_participants(self) -> set[str]:
        excluded: set[str] = set()
        for row in range(self.participant_table.rowCount()):
            pid_item = self.participant_table.item(row, 1)
            exclude_item = self.participant_table.item(row, 0)
            if pid_item and exclude_item and exclude_item.checkState() == Qt.Checked:
                excluded.add(pid_item.text())
        return excluded

    def _update_run_state(self, *, show_setup_status: bool = True) -> None:
        if self._thread is not None:
            self.run_btn.setEnabled(False)
            return

        blocker = ""
        if self._scan_job is not None:
            blocker = "Reading processed results…"
        elif self._scan_error:
            blocker = self._scan_error
        elif not self.input_root_edit.text().strip():
            blocker = "Choose the folder containing your processed Excel workbooks."
        elif self.group_picker.currentData() is not None and all(
            self.conditions_list.item(idx).isHidden() for idx in range(len(self._conditions))
        ):
            blocker = "No processed results for this group in the selected folder."
        elif not self._conditions:
            blocker = "No conditions found. Choose a folder with processed Excel workbooks."
        elif not self._selected_conditions():
            blocker = "Select at least one condition."
        elif self.participant_table.rowCount() and len(self._excluded_participants()) == self.participant_table.rowCount():
            blocker = "Include at least one participant to generate a figure."
        elif not self.output_root_edit.text().strip():
            blocker = "Choose an output folder."
        elif self._settings_error:
            blocker = f"Check Advanced settings. {self._settings_error}"

        self.run_btn.setEnabled(not blocker)
        if show_setup_status:
            self.status_label.set_text(blocker or "Ready to generate figures.")
            self.status_label.set_variant("info")

    def _append_log(self, message: str) -> None:
        self.log_box.appendPlainText(message)

    def _copy_log(self) -> None:
        QApplication.clipboard().setText(self.log_box.toPlainText())

    def _open_output_folder(self) -> None:
        path = self.output_root_edit.text().strip()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _update_open_output_button(self) -> None:
        path = self.output_root_edit.text().strip()
        self.output_root_open_btn.setEnabled(bool(path) and Path(path).is_dir())

    def _start_run(self) -> None:
        if self._thread is not None or self._scan_job is not None:
            return
        try:
            repeated_block = repeated_session_tool_block_reason(
                self._project_root,
                tool_name="Individual Detectability",
            )
        except Exception as exc:  # noqa: BLE001
            show_error(
                self,
                "Project Metadata Error",
                f"Cannot validate repeated-session compatibility: {exc}",
            )
            return
        if repeated_block:
            self.status_label.set_text(repeated_block)
            self.status_label.set_variant("warning")
            show_error(self, "Repeated Sessions Not Supported", repeated_block)
            return
        output_root = self.output_root_edit.text().strip()
        input_root = self.input_root_edit.text().strip()
        if not input_root:
            show_error(self, "Error", "Select an Excel root folder.")
            return
        if not output_root:
            show_error(self, "Error", "Select an output folder.")
            return
        selected_conditions = self._selected_conditions()
        if not selected_conditions:
            show_error(self, "Error", "Select at least one condition.")
            return
        try:
            settings = self._collect_settings()
        except ValueError as exc:
            show_error(self, "Check Advanced settings", str(exc))
            return

        request = RunRequest(
            input_root=Path(input_root),
            output_root=Path(output_root),
            project_root=self._project_root,
            conditions=selected_conditions,
            output_stems=self._collect_output_stems(),
            excluded_participants=self._excluded_participants(),
            settings=settings,
        )
        self.log_box.clear()
        self.progress.setValue(0)
        self.status_label.set_text("Starting...")
        self.status_label.set_variant("info")

        self._thread = QThread(self)
        self._worker = IndividualDetectabilityWorker(request)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self.progress.setValue)
        self._worker.status.connect(self.status_label.set_text)
        self._worker.log.connect(self._append_log)
        self._worker.error.connect(self._on_worker_error)
        self._worker.error.connect(self._thread.quit)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.finished.connect(self._thread.quit)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._cleanup_worker)
        self._thread.start()
        self.run_btn.setEnabled(False)

    def _on_worker_error(self, message: str) -> None:
        if self._retired:
            logger.error("Individual Detectability export failed after switching projects: %s", message)
            return
        self._append_log(message)
        self.status_label.set_text("Figure generation failed. See the generation log.")
        self.status_label.set_variant("error")
        show_error(self, "Individual Detectability error", message)

    def _on_worker_finished(self, output_root: str | None) -> None:
        if self._retired:
            return
        self._update_open_output_button()
        if output_root is None:
            # The final log entry already explains whether exclusions or skipped inputs left no figures.
            self.status_label.set_variant("warning")
            self.progress.setValue(0)
            return
        self.status_label.set_text("Complete.")
        self.status_label.set_variant("success")
        self.progress.setValue(100)
        if self.open_on_complete_check.isChecked() and Path(output_root).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(output_root))

    def _cleanup_worker(self) -> None:
        if self._thread:
            self._thread.deleteLater()
        self._worker = None
        self._thread = None
        if self._retired:
            self.deleteLater()
            return
        self._update_run_state(show_setup_status=False)

    def retire_from_workspace(self) -> None:
        """Release the old project's page once its outstanding export finishes."""
        self._retired = True
        self.log_dialog.close()
        self.hide()
        if self._thread is None:
            self.deleteLater()
