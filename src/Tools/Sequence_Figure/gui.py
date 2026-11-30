"""Embedded PySide6 page for FPVS sequence figure export."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from Main_App.gui.components import (
    PathPickerRow,
    SectionCard,
    make_action_button,
    make_action_row,
    make_form_layout,
    make_info_button,
    show_error,
    show_info,
    show_tool_info,
)
from Main_App.gui.open_paths import open_path_in_file_manager
from Main_App.gui.theme import set_themed_stylesheet

from .renderer import (
    DEFAULT_CONDITION_COUNT,
    DEFAULT_IMAGE_COUNT,
    MAX_CONDITION_COUNT,
    MAX_CONDITION_LABEL_LENGTH,
    SequenceFigureResult,
    SequenceFigureSpec,
    validate_timing_rates,
)
from .tool_info import SEQUENCE_FIGURE_TOOL_INFO
from .worker import SequenceFigureWorker

_IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)"
_EXPORT_BUTTON_TEXT = "Export Figure"


class SequenceFigureWindow(QWidget):
    """Embedded tool page for publication-quality FPVS sequence figures."""

    def __init__(self, parent: QWidget | None = None, project_root: str | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("FPVS Sequence Figure")
        self._project_root = Path(project_root).resolve() if project_root else None
        self._condition_count = DEFAULT_CONDITION_COUNT
        self._image_paths: list[list[str]] = [
            [""] * DEFAULT_IMAGE_COUNT for _condition in range(MAX_CONDITION_COUNT)
        ]
        self._output_folder = ""
        self._thread: QThread | None = None
        self._worker: SequenceFigureWorker | None = None
        self._last_result: SequenceFigureResult | None = None
        self._project_context_version = 0
        self._export_context_version = 0
        self._build_ui()
        self._apply_project_defaults()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)
        set_themed_stylesheet(
            self,
            "QGroupBox#sequence_figure_images, QGroupBox#sequence_figure_labels, "
            "QGroupBox#sequence_figure_output, QTabWidget#sequence_figure_condition_tabs::pane "
            "{ border: none; background: transparent; }",
        )

        setup_layout = QHBoxLayout()
        setup_layout.setSpacing(24)
        self._build_image_card(setup_layout)
        self._build_labels_card(setup_layout)
        setup_layout.setStretch(0, 3)
        setup_layout.setStretch(1, 2)
        layout.addLayout(setup_layout)
        self._build_output_card(layout)
        for section in self.findChildren(SectionCard):
            section.shell_layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)

    def _build_image_card(self, layout: QHBoxLayout) -> None:
        card = SectionCard("Stimulus Images", self, object_name="sequence_figure_images")
        self.sequence_figure_info_btn = make_info_button(
            parent=card,
            tooltip="About Sequence Figure",
            object_name="sequence_figure_tool_info_btn",
        )
        self.sequence_figure_info_btn.clicked.connect(
            lambda: show_tool_info(self, SEQUENCE_FIGURE_TOOL_INFO)
        )
        card.header.add_action_widget(self.sequence_figure_info_btn)
        control_form = make_form_layout()
        self.condition_count_spin = QSpinBox(card)
        self.condition_count_spin.setObjectName("sequence_figure_condition_count")
        self.condition_count_spin.setRange(1, MAX_CONDITION_COUNT)
        self.condition_count_spin.setValue(DEFAULT_CONDITION_COUNT)
        self.condition_count_spin.valueChanged.connect(self._set_condition_count)
        control_form.addRow("FPVS conditions:", self.condition_count_spin)
        card.content_layout.addLayout(control_form)

        self.condition_tabs = QTabWidget(card)
        self.condition_tabs.setObjectName("sequence_figure_condition_tabs")
        self.condition_tabs.setAccessibleName("Stimulus images by condition")
        self.condition_tabs.setElideMode(Qt.ElideRight)
        self.condition_tabs.setDocumentMode(True)
        self.condition_tabs.tabBar().setDrawBase(False)
        self.condition_panels: list[QWidget] = []
        self.condition_label_edits: list[QLineEdit] = []
        self.image_rows: list[list[PathPickerRow]] = []
        for condition in range(MAX_CONDITION_COUNT):
            panel = QWidget(self.condition_tabs)
            panel_layout = QVBoxLayout(panel)
            panel_layout.setContentsMargins(0, 8, 0, 0)
            form = make_form_layout()
            label_edit = QLineEdit(f"Condition {condition + 1}", panel)
            label_edit.setMaxLength(MAX_CONDITION_LABEL_LENGTH)
            label_edit.setMaximumWidth(320)
            label_edit.setObjectName(f"sequence_figure_condition_{condition + 1}_label_edit")
            label_edit.textChanged.connect(
                lambda text, condition=condition: self._update_condition_tab_label(condition, text)
            )
            self.condition_label_edits.append(label_edit)
            form.addRow("Condition label:", label_edit)
            condition_rows: list[PathPickerRow] = []
            for slot in range(DEFAULT_IMAGE_COUNT):
                row = PathPickerRow("Browse…", panel, placeholder="No image selected")
                row.line_edit.setAccessibleName(f"{_slot_label(slot)} image path")
                row.button.setAccessibleName(_image_dialog_title(slot, condition=condition))
                row.setObjectName(
                    f"sequence_figure_image_{slot + 1}_row" if condition == 0
                    else f"sequence_figure_condition_{condition + 1}_image_{slot + 1}_row"
                )
                row.button.clicked.connect(
                    lambda _checked=False, condition=condition, slot=slot: self._select_image(
                        condition, slot,
                    )
                )
                condition_rows.append(row)
                form.addRow(f"{_slot_label(slot)}:", row)
            self.image_rows.append(condition_rows)
            self.condition_panels.append(panel)
            panel_layout.addLayout(form)
            panel_layout.addStretch(1)
            panel.hide()
        self._set_condition_count(DEFAULT_CONDITION_COUNT)
        card.content_layout.addWidget(self.condition_tabs)
        layout.addWidget(card, alignment=Qt.AlignTop)

    def _build_labels_card(self, layout: QHBoxLayout) -> None:
        card = SectionCard("Timing and appearance", self, object_name="sequence_figure_labels")
        form = make_form_layout()
        self.base_frequency_edit = QLineEdit("6", card)
        self.oddball_frequency_edit = QLineEdit("1.2", card)
        self.base_frequency_edit.setMaximumWidth(112)
        self.oddball_frequency_edit.setMaximumWidth(112)
        form.addRow("Presentation rate F (Hz):", self.base_frequency_edit)
        form.addRow("Oddball rate f (Hz):", self.oddball_frequency_edit)
        self.grayscale_safe_check = QCheckBox("Grayscale-safe lines and frames", card)
        self.transparent_pdf_check = QCheckBox("Transparent PDF background", card)
        self.grayscale_safe_check.setObjectName("sequence_figure_grayscale_safe")
        self.transparent_pdf_check.setObjectName("sequence_figure_transparent_pdf")
        self.transparent_pdf_check.setToolTip("PNG and SVG backgrounds remain white.")
        form.addRow(self.grayscale_safe_check)
        form.addRow(self.transparent_pdf_check)
        card.content_layout.addLayout(form)
        layout.addWidget(card, alignment=Qt.AlignTop)

    def _build_output_card(self, layout: QVBoxLayout) -> None:
        card = SectionCard("Output", self, object_name="sequence_figure_output")
        form = make_form_layout()
        self.output_row = PathPickerRow("Browse…", card, placeholder="No folder selected")
        self.output_row.setObjectName("sequence_figure_output_row")
        self.output_row.line_edit.setAccessibleName("Figure output folder")
        self.output_row.button.setAccessibleName("Choose figure output folder")
        self.output_row.button.clicked.connect(self._select_output_folder)
        form.addRow("Folder:", self.output_row)
        self.basename_edit = QLineEdit("fpvs_sequence_figure", card)
        self.basename_edit.setMaximumWidth(260)
        form.addRow("File name:", self.basename_edit)
        card.content_layout.addLayout(form)

        self.export_btn = make_action_button(_EXPORT_BUTTON_TEXT, variant="primary", parent=card)
        self.export_btn.clicked.connect(self._start_export)
        self.open_btn = make_action_button("Open Output Folder", parent=card)
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self._open_output_folder)
        self.action_row = make_action_row(
            [self.open_btn, self.export_btn],
            alignment=Qt.AlignRight,
            parent=card,
        )
        card.content_layout.addWidget(self.action_row)
        layout.addWidget(card)

    def _apply_project_defaults(self) -> None:
        if self._project_root is None:
            return
        figures_dir = self._project_root / "Figures"
        if figures_dir.exists() and figures_dir.is_dir():
            self._set_output_folder(figures_dir)

    def set_project_root(self, project_root: str | None) -> None:
        """Refresh project defaults without discarding manual inputs or a running export."""
        root = Path(project_root).resolve() if project_root else None
        if root == self._project_root:
            return
        self._project_root = root
        self._project_context_version += 1
        self._output_folder = ""
        self.output_row.line_edit.clear()
        self._last_result = None
        self.open_btn.setEnabled(False)
        self._apply_project_defaults()

    def has_active_generation(self) -> bool:
        """Retain the export guard until the owned thread finishes cleanup."""
        return self._thread is not None

    def _select_image(self, condition: int, slot: int) -> None:
        start_dir = self._suggest_dialog_dir()
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            _image_dialog_title(slot, condition=condition),
            start_dir,
            _IMAGE_FILTER,
        )
        if not file_path:
            return
        self._image_paths[condition][slot] = file_path
        self.image_rows[condition][slot].line_edit.setText(file_path)

    def _select_output_folder(self) -> None:
        start_dir = self._suggest_dialog_dir()
        folder = QFileDialog.getExistingDirectory(self, "Select Output Folder", start_dir)
        if not folder:
            return
        self._set_output_folder(Path(folder))

    def _set_output_folder(self, folder: Path) -> None:
        self._output_folder = str(folder)
        self.output_row.line_edit.setText(self._output_folder)

    def _suggest_dialog_dir(self) -> str:
        image_paths = [path for row in self._image_paths for path in row]
        project_folder = str(self._project_root) if self._project_root is not None else ""
        for path_text in [self._output_folder, project_folder, *image_paths]:
            if path_text:
                path = Path(path_text)
                folder = path if path.is_dir() else path.parent
                if folder.exists():
                    return str(folder)
        return str(self._project_root) if self._project_root is not None else ""

    def _start_export(self) -> None:
        if self.has_active_generation():
            return
        spec = self._build_spec()
        if spec is None:
            return
        self.export_btn.setEnabled(False)
        self.export_btn.setText("Rendering...")
        self.open_btn.setEnabled(False)
        self._export_context_version = self._project_context_version

        self._thread = QThread()
        self._worker = SequenceFigureWorker(spec)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._thread.quit)
        self._worker.finished.connect(self._thread.quit)
        self._worker.failed.connect(self._worker.deleteLater)
        self._worker.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.finished.connect(self._on_thread_finished)
        self._thread.start()

    def _build_spec(self) -> SequenceFigureSpec | None:
        for condition, image_paths in enumerate(self._image_paths[: self._condition_count]):
            missing = [slot for slot, path in enumerate(image_paths) if not path]
            if missing:
                self.condition_tabs.setCurrentIndex(condition)
                tab_label = self.condition_tabs.tabText(condition)
                labels = ", ".join(_slot_label(slot) for slot in missing)
                show_error(self, "Missing images", f"Choose the missing images for {tab_label} ({labels}).")
                self.image_rows[condition][missing[0]].button.setFocus()
                return None
        if not self._output_folder:
            show_error(self, "Missing Output Folder", "Select an output folder.")
            return None
        base_rate = self.base_frequency_edit.text().strip() or "6"
        oddball_rate = self.oddball_frequency_edit.text().strip() or "1.2"
        try:
            validate_timing_rates(base_rate, oddball_rate)
        except ValueError as exc:
            show_error(self, "Check timing rates", str(exc))
            return None
        return SequenceFigureSpec(
            image_paths=tuple(
                tuple(Path(path) for path in image_paths)
                for image_paths in self._image_paths[: self._condition_count]
            ),
            output_dir=Path(self._output_folder),
            basename=self.basename_edit.text(),
            base_frequency_hz=base_rate,
            oddball_frequency_hz=oddball_rate,
            condition_labels=tuple(
                edit.text().strip() or f"Condition {index + 1}"
                for index, edit in enumerate(self.condition_label_edits[: self._condition_count])
            ),
            grayscale_safe=self.grayscale_safe_check.isChecked(),
            transparent_pdf=self.transparent_pdf_check.isChecked(),
        )

    def _set_condition_count(self, count: int) -> None:
        self._condition_count = max(1, min(int(count), MAX_CONDITION_COUNT))
        while self.condition_tabs.count() > self._condition_count:
            condition = self.condition_tabs.count() - 1
            self.condition_tabs.removeTab(condition)
            self.condition_panels[condition].hide()
        while self.condition_tabs.count() < self._condition_count:
            condition = self.condition_tabs.count()
            self.condition_tabs.addTab(self.condition_panels[condition], "")
            self._update_condition_tab_label(condition, self.condition_label_edits[condition].text())

    def _update_condition_tab_label(self, condition: int, text: str) -> None:
        if condition < self.condition_tabs.count():
            label = text.strip() or f"Condition {condition + 1}"
            self.condition_tabs.setTabText(condition, label)
            self.condition_tabs.setTabToolTip(condition, label)

    def _on_failed(self, message: str) -> None:
        self.open_btn.setEnabled(self._last_result is not None)
        show_error(self, "Export Failed", message)
        self._worker = None

    def _on_finished(self, result: object) -> None:
        self._worker = None
        if not isinstance(result, SequenceFigureResult):
            self._on_failed("Unexpected export result.")
            return
        if self._export_context_version == self._project_context_version:
            self._last_result = result
        self.open_btn.setEnabled(self._last_result is not None)
        show_info(self, "Export Complete", _export_message(result))

    def _on_thread_finished(self) -> None:
        self._thread = None
        self.export_btn.setEnabled(True)
        self.export_btn.setText(_EXPORT_BUTTON_TEXT)

    def _open_output_folder(self) -> None:
        if self._last_result is not None:
            open_path_in_file_manager(self._last_result.png_path.parent)


def _slot_label(slot: int) -> str:
    return "Oddball" if slot == DEFAULT_IMAGE_COUNT - 1 else f"Base {slot + 1}"


def _image_dialog_title(slot: int, *, condition: int | None = None) -> str:
    if slot == DEFAULT_IMAGE_COUNT - 1:
        title = "Select Oddball Image"
    else:
        title = f"Select Base Image {slot + 1}"
    return title if condition is None else f"Condition {condition + 1}: {title}"


def _export_message(result: SequenceFigureResult) -> str:
    lines = ["Figure exported:", *[str(path) for path in result.output_paths]]
    if result.warnings:
        lines.extend(["", "Warnings:", *result.warnings])
    return "\n".join(lines)
