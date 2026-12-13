import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

if importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pytestqt") is None:
    pytest.skip("PySide6 or pytest-qt not available", allow_module_level=True)

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

import Main_App.gui.components as components
from Main_App.gui.components import (
    ActionRow,
    AppDialog,
    PathPickerRow,
    PostProcessingRequiredDialog,
    SectionCard,
    StatusBanner,
    SubsectionHeaderLabel,
    SurfaceSize,
    apply_font_role,
    configure_window_surface,
    fixed_width_font,
    font_for_role,
    make_action_button,
    make_action_row,
    make_form_layout,
    make_info_button,
    make_remove_button,
    show_warning,
    ToolInfoContent,
    ToolInfoDialog,
    ToolInfoTab,
)
from Main_App.gui.style_tokens import EVENT_REMOVE_BUTTON_SIZE
from Main_App.gui.theme import apply_fpvs_theme

EXPECTED_COMPONENT_EXPORTS = (
    "ActionRow",
    "AppDialog",
    "BrainPulseWidget",
    "BusySpinner",
    "CardHeader",
    "ColumnFilterMenu",
    "PathPickerRow",
    "PostProcessingRequiredDialog",
    "SectionCard",
    "StatusBanner",
    "SubsectionHeaderLabel",
    "SurfaceSize",
    "ToolInfoContent",
    "ToolInfoDialog",
    "ToolInfoTab",
    "apply_font_role",
    "confirm",
    "configure_window_surface",
    "fixed_width_font",
    "font_for_role",
    "make_action_button",
    "make_action_row",
    "make_form_layout",
    "make_info_button",
    "make_remove_button",
    "make_section_grid_layout",
    "matplotlib_font_kwargs",
    "show_error",
    "show_info",
    "show_post_processing_required",
    "show_tool_info",
    "show_warning",
)


def test_component_public_exports_are_explicit() -> None:
    assert components.__all__ == EXPECTED_COMPONENT_EXPORTS
    for name in EXPECTED_COMPONENT_EXPORTS:
        assert getattr(components, name) is not None


def test_component_consumer_import_style_remains_available() -> None:
    from Main_App.gui.components import ActionRow as ImportedActionRow
    from Main_App.gui.components import AppDialog as ImportedAppDialog
    from Main_App.gui.components import BrainPulseWidget as ImportedBrainPulseWidget
    from Main_App.gui.components import BusySpinner as ImportedBusySpinner
    from Main_App.gui.components import CardHeader as ImportedCardHeader
    from Main_App.gui.components import ColumnFilterMenu as ImportedColumnFilterMenu
    from Main_App.gui.components import PathPickerRow as ImportedPathPickerRow
    from Main_App.gui.components import (
        PostProcessingRequiredDialog as ImportedPostProcessingRequiredDialog,
    )
    from Main_App.gui.components import SectionCard as ImportedSectionCard
    from Main_App.gui.components import StatusBanner as ImportedStatusBanner
    from Main_App.gui.components import SubsectionHeaderLabel as ImportedSubsectionHeaderLabel
    from Main_App.gui.components import SurfaceSize as ImportedSurfaceSize
    from Main_App.gui.components import ToolInfoContent as ImportedToolInfoContent
    from Main_App.gui.components import ToolInfoDialog as ImportedToolInfoDialog
    from Main_App.gui.components import ToolInfoTab as ImportedToolInfoTab
    from Main_App.gui.components import apply_font_role as imported_apply_font_role
    from Main_App.gui.components import confirm as imported_confirm
    from Main_App.gui.components import configure_window_surface as imported_configure_window_surface
    from Main_App.gui.components import fixed_width_font as imported_fixed_width_font
    from Main_App.gui.components import font_for_role as imported_font_for_role
    from Main_App.gui.components import make_action_button as imported_make_action_button
    from Main_App.gui.components import make_action_row as imported_make_action_row
    from Main_App.gui.components import make_form_layout as imported_make_form_layout
    from Main_App.gui.components import make_info_button as imported_make_info_button
    from Main_App.gui.components import make_remove_button as imported_make_remove_button
    from Main_App.gui.components import make_section_grid_layout as imported_make_section_grid_layout
    from Main_App.gui.components import matplotlib_font_kwargs as imported_matplotlib_font_kwargs
    from Main_App.gui.components import show_error as imported_show_error
    from Main_App.gui.components import show_info as imported_show_info
    from Main_App.gui.components import (
        show_post_processing_required as imported_show_post_processing_required,
    )
    from Main_App.gui.components import show_tool_info as imported_show_tool_info
    from Main_App.gui.components import show_warning as imported_show_warning

    imported = {
        "ActionRow": ImportedActionRow,
        "AppDialog": ImportedAppDialog,
        "BrainPulseWidget": ImportedBrainPulseWidget,
        "BusySpinner": ImportedBusySpinner,
        "CardHeader": ImportedCardHeader,
        "ColumnFilterMenu": ImportedColumnFilterMenu,
        "PathPickerRow": ImportedPathPickerRow,
        "PostProcessingRequiredDialog": ImportedPostProcessingRequiredDialog,
        "SectionCard": ImportedSectionCard,
        "StatusBanner": ImportedStatusBanner,
        "SubsectionHeaderLabel": ImportedSubsectionHeaderLabel,
        "SurfaceSize": ImportedSurfaceSize,
        "ToolInfoContent": ImportedToolInfoContent,
        "ToolInfoDialog": ImportedToolInfoDialog,
        "ToolInfoTab": ImportedToolInfoTab,
        "apply_font_role": imported_apply_font_role,
        "confirm": imported_confirm,
        "configure_window_surface": imported_configure_window_surface,
        "fixed_width_font": imported_fixed_width_font,
        "font_for_role": imported_font_for_role,
        "make_action_button": imported_make_action_button,
        "make_action_row": imported_make_action_row,
        "make_form_layout": imported_make_form_layout,
        "make_info_button": imported_make_info_button,
        "make_remove_button": imported_make_remove_button,
        "make_section_grid_layout": imported_make_section_grid_layout,
        "matplotlib_font_kwargs": imported_matplotlib_font_kwargs,
        "show_error": imported_show_error,
        "show_info": imported_show_info,
        "show_post_processing_required": imported_show_post_processing_required,
        "show_tool_info": imported_show_tool_info,
        "show_warning": imported_show_warning,
    }

    for name in EXPECTED_COMPONENT_EXPORTS:
        assert imported[name] is getattr(components, name)


def test_component_import_does_not_create_qapplication() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH")
    src_path = str(repo_root / "src")
    env["PYTHONPATH"] = (
        src_path
        if not existing_pythonpath
        else src_path + os.pathsep + existing_pythonpath
    )
    code = (
        "from PySide6.QtWidgets import QApplication\n"
        "assert QApplication.instance() is None\n"
        "import Main_App.gui.components as components\n"
        "assert QApplication.instance() is None\n"
        "assert components.__all__[0] == 'ActionRow'\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr or result.stdout


def test_make_action_button_sets_properties(qtbot) -> None:
    button = make_action_button("Run", variant="primary", compact=True)
    qtbot.addWidget(button)

    assert button.text() == "Run"
    assert button.property("variant") == "primary"
    assert button.property("primary") is True
    assert button.property("compact") is True
    assert button.isEnabled()


def test_make_action_button_rejects_unknown_variant() -> None:
    with pytest.raises(ValueError, match="Unsupported action button variant"):
        make_action_button("Run", variant="ghost")


def test_action_button_preserves_contract_when_disabled(qtbot) -> None:
    button = make_action_button("Delete", variant="danger")
    qtbot.addWidget(button)

    button.setObjectName("delete_action")
    button.setEnabled(False)

    assert button.objectName() == "delete_action"
    assert not button.isEnabled()
    assert button.property("variant") == "danger"
    assert button.property("danger") is True


def test_make_remove_button_uses_outlined_icon_button_contract(qtbot) -> None:
    button = make_remove_button(tooltip="Remove ROI", object_name="remove_roi")
    qtbot.addWidget(button)

    assert button.objectName() == "remove_roi"
    assert button.text() == "x"
    assert button.toolTip() == "Remove ROI"
    assert button.property("variant") == "secondary"
    assert button.property("secondary") is True
    assert button.property("compact") is True
    assert button.property("iconButton") is True
    assert button.width() == EVENT_REMOVE_BUTTON_SIZE
    assert button.height() == EVENT_REMOVE_BUTTON_SIZE
    assert button.font().bold()


def test_make_info_button_uses_shared_icon_button_contract(qtbot) -> None:
    button = make_info_button(tooltip="About demo", object_name="demo_info")
    qtbot.addWidget(button)

    assert button.objectName() == "demo_info"
    assert button.toolTip() == "About demo"
    assert button.accessibleName() == "About demo"
    assert button.accessibleDescription() == "Open a short information dialog about this tool."
    assert button.property("compact") is True
    assert button.property("iconButton") is True
    assert button.iconSize().width() == 20
    assert not button.icon().isNull()


def test_section_card_exposes_header_and_content_layout(qtbot) -> None:
    card = SectionCard("Processing Options", object_name="processing_group")
    qtbot.addWidget(card)

    child = QLabel("Field", card)
    card.content_layout.addWidget(child)

    assert card.objectName() == "processing_group"
    assert card.header.title_label.text() == "Processing Options"
    assert isinstance(card.header.title_label, SubsectionHeaderLabel)
    assert card.header.title_label.font().bold()
    assert card.header.title_label.property("subsectionHeader") is True
    assert card.header.property("cardHeader") is True
    assert card.content_layout.indexOf(child) >= 0


def test_section_card_has_stable_layout_size_contract(qtbot) -> None:
    card = SectionCard("Output", object_name="output_group")
    qtbot.addWidget(card)

    card.content_layout.addWidget(QLabel("Folder", card))

    assert card.sizeHint().isValid()
    assert card.minimumSizeHint().isValid()
    assert card.layout().contentsMargins().left() == 15
    assert card.content_layout.contentsMargins().left() == 0


def test_subsection_header_label_uses_shared_header_contract(qtbot) -> None:
    label = SubsectionHeaderLabel("Condition")
    qtbot.addWidget(label)

    assert label.text() == "Condition"
    assert label.property("subsectionHeader") is True
    assert label.font().bold()
    assert label.font().pointSize() == font_for_role("subsection_header").pointSize()
    assert label.alignment() & Qt.AlignVCenter


def test_typography_roles_share_font_family_and_independent_sizes(qtbot) -> None:
    from Main_App.gui.typography import APP_FONT_FAMILY, css_font_size, css_font_weight

    label = QLabel("Sidebar")
    qtbot.addWidget(label)
    apply_font_role(label, "sidebar_section")

    assert APP_FONT_FAMILY in label.font().families()
    assert label.font().pointSize() == font_for_role("sidebar_section").pointSize()
    assert css_font_size("sidebar_section") == "13px"
    assert css_font_weight("subsection_header") == 700
    assert APP_FONT_FAMILY in fixed_width_font().families()


def test_path_picker_row_exposes_field_and_button(qtbot) -> None:
    row = PathPickerRow(
        "Browse",
        placeholder="Select a file",
        read_only=True,
        compact_button=True,
    )
    qtbot.addWidget(row)

    assert row.line_edit.isReadOnly()
    assert row.line_edit.placeholderText() == "Select a file"
    assert row.button.text() == "Browse"
    assert row.button.property("variant") == "secondary"
    assert row.button.property("secondary") is True
    assert row.button.property("compact") is True
    assert row.line_edit.text() == ""


def test_path_picker_row_keeps_object_names_and_empty_selection_state(qtbot) -> None:
    row = PathPickerRow("Choose", placeholder="Select a folder")
    qtbot.addWidget(row)

    row.setObjectName("input_path_row")
    row.line_edit.setObjectName("input_path_field")
    row.button.setObjectName("input_path_button")

    with qtbot.waitSignal(row.button.clicked, timeout=1000):
        qtbot.mouseClick(row.button, Qt.LeftButton)

    assert row.objectName() == "input_path_row"
    assert row.line_edit.objectName() == "input_path_field"
    assert row.button.objectName() == "input_path_button"
    assert row.line_edit.text() == ""


def test_path_picker_row_preserves_missing_or_invalid_path_text(qtbot) -> None:
    row = PathPickerRow("Choose", placeholder="Select a folder")
    qtbot.addWidget(row)
    missing_path = r"C:\missing\not-a-project-folder"

    row.line_edit.setText(missing_path)

    with qtbot.waitSignal(row.button.clicked, timeout=1000):
        qtbot.mouseClick(row.button, Qt.LeftButton)

    assert row.line_edit.text() == missing_path


def test_status_banner_switches_text_and_variant(qtbot) -> None:
    banner = StatusBanner("Ready", variant="info")
    qtbot.addWidget(banner)

    assert banner.text() == "Ready"
    assert banner.property("statusVariant") == "info"

    banner.set_text("Finished")
    banner.set_variant("success")

    assert banner.text() == "Finished"
    assert banner.property("statusVariant") == "success"

    banner.setText("Running")
    banner.setWordWrap(False)
    assert banner.text() == "Running"


def test_status_banner_rejects_unknown_variant(qtbot) -> None:
    banner = StatusBanner("Ready", variant="info")
    qtbot.addWidget(banner)

    with pytest.raises(ValueError, match="Unsupported status banner variant"):
        banner.set_variant("muted")

    assert banner.property("statusVariant") == "info"


def test_status_banner_has_stable_layout_size_contract(qtbot) -> None:
    banner = StatusBanner("Ready", variant="warning")
    qtbot.addWidget(banner)

    banner.setObjectName("operation_status")

    assert banner.objectName() == "operation_status"
    assert banner.label.wordWrap()
    assert banner.banner_layout.contentsMargins().left() == 10
    assert banner.sizeHint().isValid()


def test_make_form_layout_uses_expected_defaults() -> None:
    layout = make_form_layout()

    assert layout.horizontalSpacing() == 14
    assert layout.contentsMargins().left() == 0


def test_apply_fpvs_theme_sets_app_stylesheet_and_preserves_button_properties(qtbot) -> None:
    app = QApplication.instance()
    assert app is not None
    previous_stylesheet = app.styleSheet()

    try:
        apply_fpvs_theme(app)
        button = make_action_button("Apply", variant="danger", compact=True)
        qtbot.addWidget(button)

        assert app.styleSheet()
        assert 'QPushButton[primary="true"]' in app.styleSheet()
        assert 'QPushButton[secondary="true"]' in app.styleSheet()
        assert 'QPushButton[tertiary="true"]' in app.styleSheet()
        assert 'QPushButton[variant="danger"]' in app.styleSheet()
        assert 'QPushButton[iconButton="true"]' in app.styleSheet()
        assert 'QWidget[statusVariant="info"]' in app.styleSheet()
        assert 'QWidget[statusVariant="warning"]' in app.styleSheet()
        assert 'QWidget[statusVariant="error"]' in app.styleSheet()
        assert 'QWidget[statusVariant="success"]' in app.styleSheet()
        assert 'QLabel[toolTitle="true"]' in app.styleSheet()
        assert 'QLabel[resultValue="true"]' in app.styleSheet()
        assert 'QLabel[eyebrow="true"]' in app.styleSheet()
        assert button.property("variant") == "danger"
        assert button.property("danger") is True
        assert button.property("compact") is True
    finally:
        app.setStyleSheet(previous_stylesheet)


def test_component_surface_helpers_configure_top_level_widgets(qtbot) -> None:
    dialog = AppDialog(
        "Settings",
        size=SurfaceSize(width=480, height=320, min_width=400),
    )
    qtbot.addWidget(dialog)

    assert dialog.windowTitle() == "Settings"
    assert dialog.property("fpvsSurface") is True
    assert dialog.minimumWidth() == 400
    assert dialog.root_layout.contentsMargins().left() == 16

    configure_window_surface(
        dialog,
        title="Updated",
        size=SurfaceSize(width=500, height=340, min_height=300),
    )

    assert dialog.windowTitle() == "Updated"
    assert dialog.minimumHeight() == 300


def test_component_tool_info_dialog_uses_shared_shell(qtbot) -> None:
    content = ToolInfoContent(
        key="demo_tool",
        title="About Demo Tool",
        html="<h2>Demo Tool</h2><p>Short editable copy.</p>",
    )
    dialog = ToolInfoDialog(content)
    qtbot.addWidget(dialog)

    assert dialog.objectName() == "demo_tool_tool_info_dialog"
    assert dialog.windowTitle() == "About Demo Tool"
    assert dialog.property("fpvsSurface") is True
    assert dialog.browser.objectName() == "demo_tool_tool_info_browser"
    assert dialog.browser.openExternalLinks()
    assert "Short editable copy." in dialog.browser.toHtml()


def test_component_tool_info_dialog_supports_optional_tabs(qtbot) -> None:
    content = ToolInfoContent(
        key="tabbed_demo",
        title="About Tabbed Demo",
        html="",
        tabs=(
            ToolInfoTab("quick", "Quick Guide", "<p>Start here.</p>"),
            ToolInfoTab("methods", "Methods", "<p>Technical detail.</p>"),
        ),
    )
    dialog = ToolInfoDialog(content)
    qtbot.addWidget(dialog)

    assert dialog.tab_widget is not None
    assert dialog.tab_widget.count() == 2
    assert dialog.tab_widget.tabText(0) == "Quick Guide"
    assert dialog.tab_widget.tabText(1) == "Methods"
    assert dialog.browser is dialog.browsers[0]
    assert all(browser.openExternalLinks() for browser in dialog.browsers)
    assert "Technical detail." in dialog.browsers[1].toPlainText()


def test_component_action_row_adds_buttons(qtbot) -> None:
    run_button = make_action_button("Run", variant="primary")
    cancel_button = make_action_button("Cancel")
    row = make_action_row([run_button, cancel_button])
    qtbot.addWidget(row)

    assert row.row_layout.indexOf(run_button) >= 0
    assert row.row_layout.indexOf(cancel_button) >= 0


def test_component_action_row_emits_button_signals(qtbot) -> None:
    run_button = make_action_button("Run", variant="primary")
    row = ActionRow(alignment=Qt.AlignLeft, spacing=12)
    qtbot.addWidget(row)

    row.setObjectName("run_action_row")
    row.add_button(run_button)

    with qtbot.waitSignal(run_button.clicked, timeout=1000):
        qtbot.mouseClick(run_button, Qt.LeftButton)

    assert row.objectName() == "run_action_row"
    assert row.row_layout.spacing() == 12
    assert row.row_layout.indexOf(run_button) >= 0


def test_post_processing_required_dialog_explains_scope_and_actions(qtbot) -> None:
    dialog = PostProcessingRequiredDialog(
        tool_name="SNR Plots",
        reason="The active workbook cohort changed.",
    )
    qtbot.addWidget(dialog)

    assert "SNR Plots needs a complete, current set" in dialog.findChild(
        StatusBanner,
        "post_processing_required_banner",
    ).text()
    assert "For a missing condition" in dialog.findChild(
        QLabel,
        "post_processing_required_explanation",
    ).text()
    assert "reuses processed EEG" in dialog.findChild(
        QLabel,
        "post_processing_required_explanation",
    ).text()
    assert dialog.run_button.text() == "Run Post-processing"
    assert dialog.run_button.isDefault()
    assert dialog.cancel_button.text() == "Not Now"


def test_component_message_helpers_delegate_to_qmessagebox(monkeypatch) -> None:
    calls = []

    def fake_warning(parent, title, message):
        calls.append((parent, title, message))
        return 1

    monkeypatch.setattr("Main_App.gui.components.messages.QMessageBox.warning", fake_warning)

    assert show_warning(None, "Invalid", "Check the fields") == 1
    assert calls == [(None, "Invalid", "Check the fields")]


def test_diagnostics_preserve_details_and_choices(qtbot):
    from PySide6.QtWidgets import QMessageBox

    from Main_App.gui.message_dialogs import MessageGuidance

    diagnostic = "PermissionError: [Errno 13] Permission denied"
    for buttons in (QMessageBox.Ok, QMessageBox.Yes | QMessageBox.No):
        box = QMessageBox(QMessageBox.Warning, "Export Failed", diagnostic, buttons)
        qtbot.addWidget(box)
        observer = MessageGuidance(box)
        box.installEventFilter(observer)
        box.show()
        QApplication.processEvents()
        if buttons == QMessageBox.Ok:
            assert "export the results" in box.text()
            assert "permission" in box.informativeText()
            advice = box.findChild(QLabel, "qt_msgbox_informativelabel")
            assert advice is not None and advice.isVisible()
            assert advice.height() >= advice.fontMetrics().lineSpacing()
            for button in box.buttons():
                assert button.height() >= button.fontMetrics().height()
            assert box.detailedText() == diagnostic
            box.hide()
            box.show()
            assert box.detailedText() == diagnostic
        else:
            assert box.text() == diagnostic
            assert box.standardButtons() == buttons
        box.close()


def test_processing_summaries_preserve_reasons_and_distinguish_partial_results():
    from Main_App.gui import processing_workflows as workflow

    lead, visible, details = workflow._build_exclusion_popup_text([
        {"file": "A.bdf", "status": "error", "error": "FileNotFoundError: unavailable"},
        {"file": "B.bdf", "reason": workflow.RAW_CHANNEL_QC_EXCLUSION_REASON,
         "raw_channel_qc": {"n_bad_channels": 12, "n_channels": 64, "triggered_rules": ["limit_1"]}},
    ])
    assert "2 recordings" in lead and "unchanged" in lead
    assert "A.bdf" in visible and "drive" in visible
    assert "12 of 64" in visible and "limit_1" not in visible
    assert "limit_1" in details and "FileNotFoundError" in details
    lead, visible, _ = workflow._build_condition_warning_popup_text([
        {"file": "A.bdf", "message": "Missing results for faces."},
        {"file": "B.bdf", "message": "Missing results for objects."},
    ])
    assert "2 recordings" in lead and "kept" in lead
    assert "faces" in visible and "objects" in visible
