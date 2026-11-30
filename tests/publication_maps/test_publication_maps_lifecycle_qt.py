from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMainWindow,
    QScrollArea,
    QStackedWidget,
    QTabWidget,
)

from Main_App.gui import main_window as main_window_module
from Main_App.gui.components import SectionCard
from Main_App.projects import (
    GroupInfo,
    ProjectDatasetIndex,
    SessionInfo,
    WorkbookRecord,
)
from Tools.Publication_Maps import gui as publication_maps_gui
from Tools.Publication_Maps.generation_outcome import (
    PublicationMapsWorkerOutcome,
)


def _managed_multigroup_index(tmp_path) -> ProjectDatasetIndex:
    project_root = tmp_path / "Project"
    excel_root = project_root / "1 - Excel Data Files"
    excel_root.mkdir(parents=True)
    groups = {
        "control": GroupInfo(
            group_id="control",
            label="Control",
            folder_name="Control",
            raw_input_folder=project_root / "raw-control",
        ),
        "clinical": GroupInfo(
            group_id="clinical",
            label="Clinical",
            folder_name="Clinical",
            raw_input_folder=project_root / "raw-clinical",
        ),
    }
    workbooks = tuple(
        WorkbookRecord(
            participant_id=participant_id,
            condition=condition,
            path=excel_root / condition / group.folder_name / f"{participant_id}.xlsx",
            group_id=group.group_id,
            group_label=group.label,
            observed_layout="condition_group",
            observed_group_folder=group.folder_name,
        )
        for participant_id, group in (("P01", groups["control"]), ("P02", groups["clinical"]))
        for condition in ("Faces", "Objects")
    )
    return ProjectDatasetIndex(
        project_root=project_root,
        excel_root=excel_root,
        scan_root=excel_root,
        manifest={"name": "Lifecycle smoke"},
        groups=groups,
        participants={},
        workbooks=workbooks,
        excluded_workbooks=(),
        diagnostics=(),
    )


def _managed_repeated_index(tmp_path) -> ProjectDatasetIndex:
    base = _managed_multigroup_index(tmp_path)
    sessions = {
        "luteal": SessionInfo("luteal", "Luteal phase", 1),
        "follicular": SessionInfo("follicular", "Follicular phase", 2),
    }
    records = tuple(
        WorkbookRecord(
            participant_id=record.participant_id,
            condition=record.condition,
            path=(
                base.excel_root
                / record.condition
                / str(record.observed_group_folder)
                / session.session_id
                / f"{record.participant_id}.xlsx"
            ),
            group_id=record.group_id,
            group_label=record.group_label,
            observed_layout="condition_group_session",
            observed_group_folder=record.observed_group_folder,
            recording_id=f"{record.participant_id}_{session.session_id}",
            session_id=session.session_id,
            session_label=session.label,
            visit_index=session.visit_index,
        )
        for record in base.workbooks
        for session in sessions.values()
    )
    return ProjectDatasetIndex(
        project_root=base.project_root,
        excel_root=base.excel_root,
        scan_root=base.scan_root,
        manifest=base.manifest,
        groups=base.groups,
        participants=base.participants,
        workbooks=records,
        excluded_workbooks=(),
        diagnostics=(),
        sessions=sessions,
    )


def _managed_single_group_index(tmp_path) -> ProjectDatasetIndex:
    base = _managed_multigroup_index(tmp_path)
    group = base.groups["control"]
    return ProjectDatasetIndex(
        project_root=base.project_root,
        excel_root=base.excel_root,
        scan_root=base.scan_root,
        manifest=base.manifest,
        groups={group.group_id: group},
        participants=base.participants,
        workbooks=tuple(
            record
            for record in base.workbooks
            if record.group_id == group.group_id
        ),
        excluded_workbooks=base.excluded_workbooks,
        diagnostics=base.diagnostics,
    )


def _build_page(qtbot, monkeypatch, tmp_path, *, dataset_index=None):
    if dataset_index is None:
        dataset_index = _managed_multigroup_index(tmp_path)
    monkeypatch.setattr(
        publication_maps_gui,
        "load_project_dataset_index",
        lambda _path: dataset_index,
    )
    host = QMainWindow()
    host.workspace_stack = QStackedWidget(host)
    host.setCentralWidget(host.workspace_stack)
    host.currentProject = SimpleNamespace(
        project_root=dataset_index.project_root,
        subfolders={"excel": "1 - Excel Data Files"},
        results_folder=dataset_index.project_root,
    )
    page = publication_maps_gui.PublicationMapsWindow(
        parent=host,
        project_root=str(dataset_index.project_root),
        embedded=True,
    )
    host.workspace_stack.addWidget(page)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    return host, page


def _without_group_condition(
    index: ProjectDatasetIndex,
    *,
    group_id: str,
    condition: str,
) -> ProjectDatasetIndex:
    return ProjectDatasetIndex(
        project_root=index.project_root,
        excel_root=index.excel_root,
        scan_root=index.scan_root,
        manifest=index.manifest,
        groups=index.groups,
        participants=index.participants,
        workbooks=tuple(
            record
            for record in index.workbooks
            if not (
                record.group_id == group_id
                and record.condition == condition
            )
        ),
        excluded_workbooks=index.excluded_workbooks,
        diagnostics=index.diagnostics,
    )


@pytest.mark.qt
def test_all_groups_builds_separate_canonical_requests(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)

    assert page.group_combo.currentData() == publication_maps_gui.ALL_GROUPS_VALUE
    requests = page._collect_requests()
    assert all(request.scalp_view == "2d" for request in requests)

    assert [request.group_id for request in requests] == ["clinical", "control"]
    assert [request.group_label for request in requests] == ["Clinical", "Control"]
    assert [request.group_folder for request in requests] == ["Clinical", "Control"]
    assert len({request.output_root for request in requests}) == 1
    assert all(request.export_group_comparison_figure is False for request in requests)
    assert all(request.group_comparison_ids == () for request in requests)
    assert page.status_label.isVisible()


@pytest.mark.qt
def test_preview_uses_project_output_with_empty_or_relative_folder(qtbot, monkeypatch, tmp_path):
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    default = Path(page.output_root_edit.text())
    page.output_root_edit.clear()
    assert page.view_3d_btn.isEnabled()
    assert not page.run_btn.isEnabled()
    assert all(req.output_root == default for req in page._collect_requests(preview_only=True))
    page.output_root_edit.setText("Camera exports")
    expected = _host.currentProject.project_root / "Camera exports"
    assert all(req.output_root == expected for req in page._collect_requests(preview_only=True))
    assert all(req.output_root == expected for req in page._collect_requests())


@pytest.mark.qt
def test_stacked_export_follows_selected_pair(qtbot, monkeypatch, tmp_path):
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    page.paired_figures_check.setChecked(True)
    combo = page.scalp_view_combo
    index = combo.findData("stacked_pair")
    assert combo.model().item(index).isEnabled()
    combo.setCurrentIndex(index)
    for request in page._collect_requests():
        assert request.scalp_view == "stacked_pair"
        assert request.paired_conditions == page._selected_paired_conditions()
    preview_requests = page._collect_requests(preview_only=True)
    preview_worker = publication_maps_gui.PublicationMapsWorker(preview_requests, preview_only=True)
    assert all(request.scalp_view == "stacked_pair" for request in preview_worker.requests)
    page.paired_figures_check.setChecked(False)
    assert not combo.model().item(index).isEnabled()
    assert combo.currentData() == "2d"


@pytest.mark.qt
def test_generate_stacked_pair_publishes_real_png_and_pdf(qtbot, monkeypatch, tmp_path):
    from PIL import Image
    from tests.publication_maps.test_bca_publication_maps import (
        _configure_synthetic_release,
        _write_project_workbooks,
    )

    _configure_synthetic_release(monkeypatch)
    _, excel = _write_project_workbooks(tmp_path, subjects=("S1",), conditions=("Faces", "Objects"))
    index = publication_maps_gui.load_project_dataset_index(excel)
    _, page = _build_page(qtbot, monkeypatch, tmp_path, dataset_index=index)
    errors = []
    monkeypatch.setattr(publication_maps_gui, "show_error", lambda _p, _t, msg: errors.append(msg))
    monkeypatch.setattr(publication_maps_gui, "confirm", lambda *_: False)
    page.select_all_btn.click()
    page.metric_snr_check.setChecked(False)
    page.metric_z_check.setChecked(False)
    page.paired_figures_check.setChecked(True)
    page.paired_condition_a_combo.setCurrentText("Objects")
    page.paired_condition_b_combo.setCurrentText("Faces")
    page.scalp_view_combo.setCurrentIndex(page.scalp_view_combo.findData("stacked_pair"))
    assert page.run_btn.isEnabled()
    with qtbot.waitSignal(page.generation_idle, timeout=90000):
        qtbot.mouseClick(page.run_btn, Qt.LeftButton)
    assert not errors, page.log_box.toPlainText()
    folder = Path(page.output_root_edit.text())
    files = list(folder.rglob("*stacked_pair.png"))
    assert len(files) == 1, page.log_box.toPlainText()
    png, = files
    pdf = png.with_suffix(".pdf")
    assert png.name.startswith("Objects_and_Faces")
    assert pdf.read_bytes().startswith(b"%PDF")
    with Image.open(png) as image:
        assert image.height > image.width
        image.thumbnail((128, 256))
        assert len(image.convert("RGB").getcolors(128 * 256)) > 32


@pytest.mark.qt
def test_color_swatches_follow_export_view_and_keep_custom_endpoint(qtbot, monkeypatch, tmp_path):
    from PySide6.QtGui import QColor
    from Tools.Publication_Maps.colormaps import scalp_color_endpoints

    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    assert scalp_color_endpoints("2d")[0] in page.color_low_btn.styleSheet()
    low, high = scalp_color_endpoints("3d")
    for view in ("3d", "3d_2d"):
        page.scalp_view_combo.setCurrentIndex(page.scalp_view_combo.findData(view))
        assert low in page.color_low_btn.styleSheet()
        assert high in page.color_high_btn.styleSheet()
        assert all(request.scalp_view == view for request in page._collect_requests())
    chosen = "#123456"

    def choose_color(initial, parent):
        assert parent is page and initial.name() == low
        return QColor(chosen)

    monkeypatch.setattr(publication_maps_gui.QColorDialog, "getColor", choose_color)
    page.color_low_btn.click()
    page.scalp_view_combo.setCurrentIndex(page.scalp_view_combo.findData("2d"))
    assert chosen in page.color_low_btn.styleSheet()
    assert scalp_color_endpoints("2d")[1] in page.color_high_btn.styleSheet()
    preview, *_ = page._collect_requests(preview_only=True)
    assert preview.scalp_view == "3d"
    assert all(b.low_color == chosen and b.high_color is None for b in preview.color_bounds.values())


@pytest.mark.qt
def test_display_montage_selection_reaches_preview_and_export_and_resets_with_project(qtbot, monkeypatch, tmp_path):
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    assert page.montage_combo.currentData() is None
    page.montage_combo.setCurrentIndex(page.montage_combo.findData("GSN-HydroCel-128"))
    assert page._collect_requests()[0].display_montage == "GSN-HydroCel-128"
    file = tmp_path / "Custom cap.tsv"
    monkeypatch.setattr(publication_maps_gui.QFileDialog, "getOpenFileName", lambda *args: (str(file), ""))
    page.montage_file_btn.click()
    assert page._collect_requests(preview_only=True)[0].display_montage == file
    monkeypatch.setattr(publication_maps_gui.QFileDialog, "getOpenFileName", lambda *args: ("", ""))
    page.montage_file_btn.click()
    assert page._collect_requests()[0].display_montage == file
    page._on_input_root_changed("")
    assert page.montage_combo.currentData() is None
    assert page.montage_combo.findText(file.name) < 0


@pytest.mark.qt
def test_single_condition_two_group_comparison_builds_explicit_batch_requests(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    host, page = _build_page(qtbot, monkeypatch, tmp_path)

    assert page.group_combo.currentData() == publication_maps_gui.ALL_GROUPS_VALUE
    assert page.group_comparison_check.isEnabled() is False
    assert "statistical test" in page.group_comparison_check.toolTip()

    page._set_all_conditions(False)
    page.conditions_list.item(0).setCheckState(Qt.Checked)

    assert page.group_comparison_check.isEnabled() is True
    page.workflow_tabs.setCurrentIndex(1)
    page.group_comparison_check.setChecked(True)

    assert page.paired_figures_check.isChecked() is False
    assert page.group_comparison_widget.isVisible() is True
    assert page.group_combo.currentText() == "All groups (comparison)"
    assert "combined comparison output" in page.group_combo.toolTip()
    assert page.group_comparison_a_label.text() == "Clinical"
    assert page.group_comparison_b_label.text() == "Control"
    assert "Only the combined" in page.status_label.text()

    requests = page._collect_requests()

    assert [request.group_id for request in requests] == ["clinical", "control"]
    assert all(request.conditions == ("Faces",) for request in requests)
    assert all(request.export_group_comparison_figure for request in requests)
    assert all(
        request.group_comparison_ids == ("clinical", "control")
        for request in requests
    )
    assert all(request.export_paired_figures is False for request in requests)

    page._refresh_conditions()
    assert page.group_comparison_check.isChecked() is True
    assert page.group_combo.currentText() == "All groups (comparison)"
    assert "Only the combined" in page.status_label.text()

    page.output_root_edit.setText(str(tmp_path / "alternate-output"))
    assert "Only the combined" in page.status_label.text()

    page.group_comparison_check.setChecked(False)
    assert page.group_combo.currentText() == publication_maps_gui.ALL_GROUPS_LABEL
    page.group_comparison_check.setChecked(True)

    page._set_busy_state(True)
    assert page.group_comparison_check.isEnabled() is False
    assert host.menuBar().isEnabled() is False
    page._set_busy_state(False)
    assert page.group_comparison_check.isEnabled() is True
    assert host.menuBar().isEnabled() is True

    page.group_combo.setCurrentIndex(page.group_combo.findData("clinical"))
    assert page.group_comparison_check.isChecked() is False
    assert page.group_comparison_check.isEnabled() is False
    all_groups_index = page.group_combo.findData(
        publication_maps_gui.ALL_GROUPS_VALUE
    )
    assert page.group_combo.itemText(all_groups_index) == publication_maps_gui.ALL_GROUPS_LABEL


@pytest.mark.qt
def test_group_comparison_requires_condition_records_in_both_groups(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    dataset_index = _without_group_condition(
        _managed_multigroup_index(tmp_path),
        group_id="clinical",
        condition="Objects",
    )
    _host, page = _build_page(
        qtbot,
        monkeypatch,
        tmp_path,
        dataset_index=dataset_index,
    )
    page._set_all_conditions(False)
    items = {
        str(page.conditions_list.item(index).data(Qt.UserRole)): (
            page.conditions_list.item(index)
        )
        for index in range(page.conditions_list.count())
    }

    items["Objects"].setCheckState(Qt.Checked)

    assert page.group_comparison_check.isEnabled() is False
    assert page._group_comparison_available() is False
    assert "active workbooks in both groups" in page.group_comparison_check.toolTip()

    items["Objects"].setCheckState(Qt.Unchecked)
    items["Faces"].setCheckState(Qt.Checked)

    assert page.group_comparison_check.isEnabled() is True
    assert page._group_comparison_available() is True


@pytest.mark.qt
@pytest.mark.parametrize("size", [(1200, 800), (1280, 900)])
def test_scalp_maps_tabs_fit_supported_workspace_without_page_scroll(
    qtbot,
    monkeypatch,
    tmp_path,
    size,
) -> None:
    host, page = _build_page(qtbot, monkeypatch, tmp_path)
    host.setFixedSize(*size)
    page._set_all_conditions(False)
    page.conditions_list.item(0).setCheckState(Qt.Checked)
    page.group_comparison_check.setChecked(True)

    assert isinstance(page.workflow_tabs, QTabWidget)
    assert page.workflow_tabs.documentMode() is True
    assert "border: 0px" in page.workflow_tabs.styleSheet()
    assert page.findChildren(QScrollArea) == []
    assert page.workflow_tabs.currentIndex() == 0
    assert [
        page.workflow_tabs.tabText(index)
        for index in range(page.workflow_tabs.count())
    ] == ["Generate Maps", "Advanced Settings"]
    assert all(
        "&" not in page.workflow_tabs.tabText(index)
        and "_" not in page.workflow_tabs.tabText(index)
        for index in range(page.workflow_tabs.count())
    )
    generation_page = page.workflow_tabs.widget(0)
    advanced_page = page.workflow_tabs.widget(1)
    for widget in (
        page.conditions_list,
        page.scalp_view_combo,
        page.metric_bca_check,
        page.color_low_btn,
        page.fixed_bca_range_check,
        page.bca_vmax_spin,
        page.z_threshold_spin,
        page.status_label,
        page.progress,
        page.run_btn,
        page.view_3d_btn,
        page.scalp_maps_info_btn,
    ):
        assert generation_page.isAncestorOf(widget)
    for widget in (
        page.input_root_row,
        page.group_combo,
        page.refresh_btn,
        page.output_root_row,
        page.output_format_label,
        page.view_generation_log_btn,
        page.paired_figures_check,
        page.group_comparison_check,
    ):
        assert advanced_page.isAncestorOf(widget)
    assert not generation_page.isAncestorOf(page.log_box)
    assert not advanced_page.isAncestorOf(page.log_box)
    assert page.generation_log_dialog.isAncestorOf(page.log_box)
    assert page.run_btn.text() == "Generate Scalp Maps"
    assert page.output_format_label.text() == "PNG and PDF (600 DPI)"
    assert page.output_root_edit.text()
    assert page.run_btn.isEnabled()

    page.workflow_tabs.setCurrentIndex(0)
    qtbot.waitUntil(lambda: not page.conditions_list.visibleRegion().isEmpty())
    qtbot.waitUntil(lambda: not page.run_btn.visibleRegion().isEmpty())
    for widget in (
        page.conditions_list,
        page.scalp_view_combo,
        page.metric_bca_check,
        page.color_low_btn,
        page.fixed_bca_range_check,
        page.bca_vmax_spin,
        page.z_threshold_spin,
        page.status_label,
        page.run_btn,
        page.view_3d_btn,
        page.cancel_btn,
        page.progress,
        page.scalp_maps_info_btn,
    ):
        assert widget.visibleRegion().contains(widget.rect())
    assert page.run_btn.height() > 0
    assert len(
        {
            page.run_btn.height(),
            page.cancel_btn.height(),
            page.progress.height(),
        }
    ) == 1
    assert abs(
        page.bca_vmin_spin.geometry().top()
        - page.bca_vmax_spin.geometry().top()
    ) <= 1
    assert page.bca_vmin_spin.width() <= 132
    assert page.bca_vmax_spin.width() <= 132
    generation_text = " ".join(
        label.text() for label in generation_page.findChildren(QLabel)
    )
    assert "Advanced Settings" not in generation_text
    page.workflow_tabs.setCurrentIndex(1)
    advanced_controls = (
        page.input_root_edit,
        page.group_combo,
        page.refresh_btn,
        page.output_root_edit,
        page.open_output_btn,
        page.view_generation_log_btn,
        page.group_comparison_a_label,
        page.group_comparison_b_label,
        page.group_comparison_widget,
    )

    def assert_advanced_controls_fit() -> None:
        assert host.size().toTuple() == size
        for widget in advanced_controls:
            name = widget.objectName() or type(widget).__name__
            assert not widget.rect().isEmpty(), name
            assert widget.visibleRegion().contains(widget.rect()), name

    # Showing the tab can expose the containers before their nested layouts settle.
    qtbot.waitUntil(assert_advanced_controls_fit)

    assert {
        card.objectName() for card in generation_page.findChildren(SectionCard)
    } == {
        "publication_maps_conditions",
    }
    assert not isinstance(page.generation_group, SectionCard)
    assert {
        card.objectName() for card in advanced_page.findChildren(SectionCard)
    } == {
        "publication_maps_input",
        "publication_maps_output",
        "publication_maps_figure_layout",
    }
    for card in page.findChildren(SectionCard):
        parent = card.parentWidget()
        while parent is not None and parent is not page:
            assert not isinstance(parent, SectionCard)
            parent = parent.parentWidget()
    assert not isinstance(page.map_settings_section, SectionCard)
    assert page.generation_group.isAncestorOf(page.map_settings_section)
    assert not page.figure_layout_group.isHidden()
    assert not page.paired_figure_options_widget.isHidden()
    assert not page.group_comparison_options_widget.isHidden()
    assert page.advanced_layout.indexOf(page.input_group) == 0
    assert page.advanced_layout.indexOf(page.advanced_output_group) == 1
    assert page.advanced_layout.indexOf(page.figure_layout_group) == 2
    assert page.input_group.geometry().top() < (
        page.advanced_output_group.geometry().top()
    )
    assert page.advanced_output_group.geometry().top() < (
        page.figure_layout_group.geometry().top()
    )
    for card in (
        page.advanced_output_group,
        page.figure_layout_group,
    ):
        assert abs(page.input_group.geometry().left() - card.geometry().left()) <= 1
        assert abs(page.input_group.geometry().right() - card.geometry().right()) <= 1
    advanced_text = " ".join(
        label.text() for label in advanced_page.findChildren(QLabel)
    )
    assert "exactly two canonical groups" not in advanced_text.casefold()
    assert not hasattr(page, "group_comparison_hint")
    assert "exactly two canonical groups" not in (
        page.group_comparison_check.toolTip().casefold()
    )


@pytest.mark.qt
def test_fixed_bca_range_is_opt_in(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)

    assert page.fixed_bca_range_check.isChecked() is False
    assert page.bca_vmin_spin.isEnabled() is False
    assert page.bca_vmax_spin.isEnabled() is False
    assert page.fixed_snr_range_check.isChecked() is True
    automatic_requests = page._collect_requests()
    for request in automatic_requests:
        bounds = request.color_bounds[publication_maps_gui.PublicationMetric.BCA]
        assert bounds.auto_scale is True
        assert bounds.vmin is None
        assert bounds.vmax is None

    page.fixed_bca_range_check.setChecked(True)

    assert page.bca_vmin_spin.isEnabled() is True
    assert page.bca_vmax_spin.isEnabled() is True
    fixed_requests = page._collect_requests()
    for request in fixed_requests:
        bounds = request.color_bounds[publication_maps_gui.PublicationMetric.BCA]
        assert bounds.auto_scale is False
        assert bounds.vmin == pytest.approx(0.0)
        assert bounds.vmax == pytest.approx(0.4)


@pytest.mark.qt
@pytest.mark.parametrize("metric", ["bca", "snr"])
def test_fixed_range_controls_block_and_restore_preview_and_export(qtbot, monkeypatch, tmp_path, metric):
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    getattr(page, f"metric_{metric}_check").setChecked(True)
    fixed = getattr(page, f"fixed_{metric}_range_check")
    lower = getattr(page, f"{metric}_vmin_spin")
    upper = getattr(page, f"{metric}_vmax_spin")
    fixed.setChecked(True)
    previous_upper = upper.value()
    upper.setValue(lower.value())

    assert not page.view_3d_btn.isEnabled()
    assert not page.run_btn.isEnabled()
    assert f"upper {metric.upper()} range limit" in page.status_label.text()
    errors = []
    monkeypatch.setattr(page, "_show_validation_error", errors.append)
    page._start_run(preview_only=True)
    page._start_run()
    assert errors == [page.status_label.text()] * 2

    fixed.setChecked(False)
    assert page.view_3d_btn.isEnabled() and page.run_btn.isEnabled()
    fixed.setChecked(True)
    assert not page.view_3d_btn.isEnabled()
    upper.setValue(previous_upper)
    assert page.view_3d_btn.isEnabled() and page.run_btn.isEnabled()


@pytest.mark.qt
def test_single_group_profile_hides_only_two_group_layout_option(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(
        qtbot,
        monkeypatch,
        tmp_path,
        dataset_index=_managed_single_group_index(tmp_path),
    )

    assert page.figure_layout_group.isHidden() is False
    assert page.paired_figure_options_widget.isHidden() is False
    assert page.group_comparison_options_widget.isHidden() is True
    assert page.workflow_tabs.widget(0).isAncestorOf(page.map_settings_section)
    assert page.workflow_tabs.widget(1).isAncestorOf(page.input_group)
    assert page.workflow_tabs.widget(1).isAncestorOf(page.figure_layout_group)


@pytest.mark.qt
def test_repeated_session_profile_hides_and_restores_figure_layout(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    populate_calls = 0
    original_populate = (
        publication_maps_gui.PublicationMapsWindow._populate_conditions_from_index
    )

    def count_populate(page) -> None:
        nonlocal populate_calls
        populate_calls += 1
        original_populate(page)

    monkeypatch.setattr(
        publication_maps_gui.PublicationMapsWindow,
        "_populate_conditions_from_index",
        count_populate,
    )
    _host, page = _build_page(
        qtbot,
        monkeypatch,
        tmp_path,
        dataset_index=_managed_repeated_index(tmp_path),
    )

    assert page.session_dimension_combo.currentData() == "session_comparison"
    assert populate_calls == 1
    assert page._ui_profile == page._current_ui_profile()
    assert not hasattr(page, "map_settings_group")
    assert page.figure_layout_group.isHidden() is True
    assert page.paired_figure_options_widget.isHidden() is True
    assert page.group_comparison_options_widget.isHidden() is True
    assert page.generation_group.isAncestorOf(page.map_settings_section)
    assert page.workflow_tabs.widget(0).isAncestorOf(page.map_settings_section)
    assert page.advanced_layout.indexOf(page.figure_layout_group) == 2
    page.fixed_bca_range_check.setChecked(True)
    page.bca_vmax_spin.setValue(0.75)

    page.session_dimension_combo.setCurrentIndex(
        page.session_dimension_combo.findData("condition")
    )

    assert page.figure_layout_group.isHidden() is False
    assert page.paired_figure_options_widget.isHidden() is False
    assert page.group_comparison_options_widget.isHidden() is False
    assert page.workflow_tabs.widget(0).isAncestorOf(page.map_settings_section)
    assert page.advanced_layout.indexOf(page.figure_layout_group) == 2
    assert page.fixed_bca_range_check.isChecked() is True
    assert page.bca_vmax_spin.value() == pytest.approx(0.75)

    page.session_dimension_combo.setCurrentIndex(
        page.session_dimension_combo.findData("session_comparison")
    )

    assert page.figure_layout_group.isHidden() is True
    assert page.workflow_tabs.widget(0).isAncestorOf(page.map_settings_section)
    assert page.advanced_layout.indexOf(page.figure_layout_group) == 2
    assert page.fixed_bca_range_check.isChecked() is True
    assert page.bca_vmax_spin.value() == pytest.approx(0.75)


@pytest.mark.qt
def test_generation_log_dialog_preserves_live_full_history(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    page.workflow_tabs.setCurrentIndex(1)
    page.log_box.clear()
    page._append_log("Before opening", update_status=False)

    qtbot.mouseClick(page.view_generation_log_btn, Qt.LeftButton)
    qtbot.waitUntil(page.generation_log_dialog.isVisible)

    assert page.generation_log_dialog.isModal()
    assert page.log_box is page.generation_log_dialog.viewer
    buttons = page.generation_log_dialog.findChild(
        QDialogButtonBox,
        "publication_maps_generation_log_buttons",
    )
    assert buttons is not None
    assert buttons.standardButtons() == QDialogButtonBox.StandardButton.Close
    page._append_log("While open", update_status=False)
    assert page.log_box.toPlainText().splitlines() == [
        "Before opening",
        "While open",
    ]

    page.generation_log_dialog.reject()
    qtbot.waitUntil(lambda: not page.generation_log_dialog.isVisible())
    page._append_log("While closed", update_status=False)
    qtbot.mouseClick(page.view_generation_log_btn, Qt.LeftButton)
    qtbot.waitUntil(page.generation_log_dialog.isVisible)

    assert page.log_box.toPlainText().splitlines() == [
        "Before opening",
        "While open",
        "While closed",
    ]
    page.generation_log_dialog.reject()


@pytest.mark.qt
def test_repeated_project_select_all_builds_multicondition_session_grid_requests(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    index = _managed_repeated_index(tmp_path)
    host, page = _build_page(
        qtbot,
        monkeypatch,
        tmp_path,
        dataset_index=index,
    )
    host.resize(1280, 900)
    qtbot.waitUntil(
        lambda: not page.session_controls_widget.visibleRegion().isEmpty()
    )

    assert page.workflow_tabs.currentIndex() == 0
    assert page.workflow_tabs.widget(0).isAncestorOf(page.session_controls_widget)
    assert page.workflow_tabs.widget(0).isAncestorOf(page.run_btn)
    assert page.run_btn.text() == "Generate Scalp Maps"
    assert page.run_btn.isVisible()
    assert page.run_btn.isEnabled()
    assert page.status_label.isVisible() is False
    assert "Session grids ready" not in page.status_label.text()
    for widget in (
        page.session_controls_widget,
        page.run_btn,
    ):
        assert widget.visibleRegion().contains(widget.rect())
    assert not page.workflow_tabs.widget(0).isAncestorOf(page.log_box)
    assert page.session_controls_widget.isVisible()
    assert page.session_dimension_combo.currentData() == "session_comparison"
    assert page.reference_session_combo.currentText() == "Luteal phase — Visit 1"
    assert page.comparison_session_combo.currentText() == "Follicular phase — Visit 2"
    assert not hasattr(page, "session_caveat_label")
    assert page._selected_conditions() == ("Objects",)
    page._set_all_conditions(False)
    assert page._selected_conditions() == ()
    assert page.status_label.isVisible()
    assert page.status_label.text() == "Select at least one condition."
    qtbot.mouseClick(page.select_all_btn, Qt.LeftButton)

    assert page._selected_conditions() == ("Faces", "Objects")
    assert page.status_label.isVisible() is False
    assert "Session grids ready" not in page.status_label.text()
    assert page.group_combo.currentData() == publication_maps_gui.ALL_GROUPS_VALUE
    assert page.group_combo.isEnabled() is False
    assert page.paired_figures_check.isChecked() is False
    assert page.group_comparison_check.isChecked() is False
    assert page.session_difference_check.isChecked() is False

    requests = page._collect_requests()
    assert len(requests) == 2
    assert all(request.conditions == ("Faces", "Objects") for request in requests)
    assert all(request.session_ids == ("luteal", "follicular") for request in requests)
    assert all(request.export_session_grid_figure for request in requests)
    assert all(
        request.session_comparison_ids == ("luteal", "follicular")
        for request in requests
    )
    assert all(not request.export_paired_session_difference for request in requests)
    assert "Session grids ready" not in page.status_label.text()

    page.session_difference_check.setChecked(True)
    difference_requests = page._collect_requests()
    assert all(
        request.export_paired_session_difference
        for request in difference_requests
    )

    page.session_dimension_combo.setCurrentIndex(
        page.session_dimension_combo.findData("condition")
    )
    condition_requests = page._collect_requests()
    assert all(
        request.conditions == ("Faces", "Objects")
        for request in condition_requests
    )
    assert all(request.session_ids == ("luteal",) for request in condition_requests)
    assert all(not request.export_session_grid_figure for request in condition_requests)
    assert all(
        not request.export_paired_session_difference
        for request in condition_requests
    )


@pytest.mark.qt
def test_comparison_success_logs_and_counts_only_figure_artifacts(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    monkeypatch.setattr(
        publication_maps_gui,
        "confirm",
        lambda *_args, **_kwargs: False,
    )
    results = tuple(
        SimpleNamespace(
            group_label=label,
            diagnostics=(),
            figure_paths=(),
        )
        for label in ("Clinical", "Control")
    )
    figure_paths = (
        Path("comparison.png"),
        Path("comparison.pdf"),
    )

    page._handle_worker_outcome(
        PublicationMapsWorkerOutcome.success(
            results,
            batch_figure_paths=figure_paths,
        )
    )

    assert "Comparison figure: comparison.png" in page.log_box.toPlainText()
    assert "2 comparison figure file(s)" in page.status_label.text()


@pytest.mark.qt
def test_repeated_success_status_does_not_claim_sample_size_annotations(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(
        qtbot,
        monkeypatch,
        tmp_path,
        dataset_index=_managed_repeated_index(tmp_path),
    )
    monkeypatch.setattr(
        publication_maps_gui,
        "confirm",
        lambda *_args, **_kwargs: False,
    )
    page._last_run_was_session_grid = True
    results = tuple(
        SimpleNamespace(
            group_label=label,
            diagnostics=(),
            figure_paths=(),
        )
        for label in ("Clinical", "Control")
    )

    page._handle_worker_outcome(
        PublicationMapsWorkerOutcome.success(
            results,
            batch_figure_paths=(
                Path("session-grid.png"),
                Path("session-grid.pdf"),
            ),
        )
    )

    assert "2 repeated-session figure file(s)" in page.status_label.text()
    assert "participant N" not in page.status_label.text()
    assert "paired N" not in page.status_label.text()


@pytest.mark.qt
def test_active_project_rejects_unmanaged_input_before_run(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    dataset_index = _managed_multigroup_index(tmp_path)
    unmanaged_index = ProjectDatasetIndex(
        project_root=dataset_index.project_root,
        excel_root=dataset_index.excel_root,
        scan_root=dataset_index.scan_root,
        manifest=None,
        groups={},
        participants={},
        workbooks=dataset_index.workbooks,
        excluded_workbooks=(),
        diagnostics=(),
    )
    monkeypatch.setattr(
        publication_maps_gui,
        "load_project_dataset_index",
        lambda _path: unmanaged_index,
    )
    host = QMainWindow()
    host.currentProject = SimpleNamespace(
        project_root=dataset_index.project_root,
        subfolders={"excel": "1 - Excel Data Files"},
        results_folder=dataset_index.project_root,
    )
    page = publication_maps_gui.PublicationMapsWindow(
        parent=host,
        project_root=str(dataset_index.project_root),
        embedded=True,
    )
    host.setCentralWidget(page)
    qtbot.addWidget(host)

    assert page._dataset_index is None
    assert page.run_btn.isEnabled() is False
    assert "active project's configured Excel folder" in page.status_label.text()


@pytest.mark.qt
def test_active_project_requires_the_exact_configured_excel_root(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    assert page._dataset_index is not None
    assert page.input_root_edit.isReadOnly() is True
    assert page.input_root_btn.isEnabled() is False

    page.input_root_edit.setText(str(page._dataset_index.excel_root / "Faces"))
    page._refresh_conditions()

    assert page._dataset_index is None
    assert page.run_btn.isEnabled() is False
    assert "active project's configured Excel folder" in page.status_label.text()


@pytest.mark.qt
def test_output_inside_excel_root_is_rejected_before_worker_start(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    assert page._dataset_index is not None
    invalid_output = page._dataset_index.excel_root / "Generated Maps"

    page.output_root_edit.setText(str(invalid_output))

    assert page.run_btn.isEnabled() is False
    assert "output cannot be the processed Excel input folder" in page.status_label.text()

    page._start_run()

    assert page.has_active_generation() is False
    assert "output cannot be the processed Excel input folder" in page.status_label.text()


@pytest.mark.qt
def test_view_in_3d_opens_current_selection_without_a_valid_export_folder(qtbot, monkeypatch, tmp_path):
    prepared = []
    opened = []

    class PreviewWorker(QObject):
        progress = Signal(int)
        message = Signal(str)
        finished = Signal(object)

        def __init__(self, requests, *, preview_only):
            super().__init__()
            assert preview_only
            assert all(request.scalp_view == "3d" for request in requests)
            self.panels = tuple(request.conditions for request in requests)
            prepared.append(self.panels)

        def run(self):
            self.outcome = PublicationMapsWorkerOutcome.success((), viewer_panels=self.panels)
            self.finished.emit(self.outcome)

    class ViewerDialog(QDialog):
        def __init__(self, panels, *, parent):
            super().__init__(parent)
            opened.append(panels)

    monkeypatch.setattr(publication_maps_gui, "PublicationMapsWorker", PreviewWorker)
    monkeypatch.setitem(sys.modules, "Tools.Publication_Maps.scalp_viewer",
                        SimpleNamespace(ScalpSurfaceDialog=ViewerDialog))
    monkeypatch.setattr(publication_maps_gui, "confirm", lambda *_: pytest.fail("Preview offered to open the output folder"))
    host, page = _build_page(qtbot, monkeypatch, tmp_path)
    page.output_root_edit.setText(page.input_root_edit.text())
    assert not page.run_btn.isEnabled()
    assert page.view_3d_btn.isEnabled()
    assert page.scalp_view_combo.currentData() == "2d"
    for i in range(2):
        qtbot.mouseClick(page.view_3d_btn, Qt.LeftButton)
        qtbot.waitUntil(lambda: page._scalp_viewer is not None and page._scalp_viewer.isVisible())
        assert not page._scalp_viewer.isModal()
        assert not page.has_active_generation()
        if i == 0:
            page._set_all_conditions(False)
            page.conditions_list.item(0).setCheckState(Qt.Checked)
    assert prepared == opened
    assert prepared[0] != prepared[1]
    assert page.scalp_view_combo.currentData() == "2d"
    assert not (host.currentProject.project_root / "4 - Scalp Maps").exists()
    page.shutdown()
    assert page._scalp_viewer is None


@pytest.mark.qt
def test_viewer_graphics_failure_leaves_figure_generation_available(qtbot, monkeypatch, tmp_path):
    from Tools.Publication_Maps import scalp_viewer

    def unavailable(_parent):
        raise RuntimeError("Interactive 3D rendering requires desktop OpenGL 3.2 or later.")

    monkeypatch.setattr(scalp_viewer, "require_desktop_opengl", unavailable)
    host, page = _build_page(qtbot, monkeypatch, tmp_path)
    page._set_busy_state(True)
    page._preview_only = True
    page._pending_outcome = PublicationMapsWorkerOutcome.success(
        (), viewer_panels=(SimpleNamespace(label="Faces · BCA"),)
    )
    with qtbot.waitSignal(page.generation_idle):
        page._cleanup_worker()

    assert "desktop OpenGL 3.2" in page.status_label.text()
    assert page.status_label.property("statusVariant") == "error"
    assert page._scalp_viewer is None
    assert page.run_btn.isEnabled() and page.view_3d_btn.isEnabled()
    assert host.menuBar().isEnabled()


@pytest.mark.qt
def test_cancel_keeps_busy_and_navigation_locked_until_worker_exit(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    class ControlledWorker(QObject):
        progress = Signal(int)
        message = Signal(str)
        finished = Signal(object)
        instances: list[ControlledWorker] = []

        def __init__(self, requests, *, preview_only=False) -> None:
            super().__init__()
            self.requests = tuple(requests)
            assert not preview_only
            self.started = threading.Event()
            self.cancel_requested = threading.Event()
            self.allow_finish = threading.Event()
            self.outcome = None
            self.instances.append(self)

        def run(self) -> None:
            self.started.set()
            self.cancel_requested.wait(timeout=5.0)
            self.allow_finish.wait(timeout=5.0)
            self.outcome = PublicationMapsWorkerOutcome.cancelled()
            self.finished.emit(self.outcome)

        def cancel(self) -> None:
            self.cancel_requested.set()

    monkeypatch.setattr(
        publication_maps_gui,
        "PublicationMapsWorker",
        ControlledWorker,
    )
    confirmations: list[str] = []
    errors: list[str] = []
    monkeypatch.setattr(
        publication_maps_gui,
        "confirm",
        lambda _parent, title, _message: confirmations.append(title) or False,
    )
    monkeypatch.setattr(
        publication_maps_gui,
        "show_error",
        lambda _parent, _title, message: errors.append(message),
    )
    host, page = _build_page(
        qtbot,
        monkeypatch,
        tmp_path,
        dataset_index=_managed_repeated_index(tmp_path),
    )
    assert page.status_label.isVisible() is False

    page.scalp_view_combo.setCurrentIndex(page.scalp_view_combo.findData("3d"))
    page._start_run()
    qtbot.waitUntil(lambda: bool(ControlledWorker.instances), timeout=2000)
    worker = ControlledWorker.instances[0]
    qtbot.waitUntil(worker.started.is_set, timeout=2000)

    try:
        assert page.has_active_generation()
        assert [request.scalp_view for request in worker.requests] == ["3d", "3d"]
        assert not page.scalp_view_combo.isEnabled()
        assert page.run_btn.isEnabled() is False
        assert page.cancel_btn.isEnabled() is True
        assert page.view_generation_log_btn.isEnabled() is True
        assert host.menuBar().isEnabled() is False
        assert page.status_label.isVisible()
        assert "Starting repeated-session grid" in page.status_label.text()

        page._cancel_run()

        assert worker.cancel_requested.is_set()
        assert page.cancel_btn.isEnabled() is False
        assert page.has_active_generation()
        assert host.menuBar().isEnabled() is False
        assert page.status_label.isVisible()
        assert "waiting for the active worker" in page.status_label.text()

        page._start_run()
        assert len(ControlledWorker.instances) == 1

        worker.allow_finish.set()
        qtbot.waitUntil(lambda: not page.has_active_generation(), timeout=3000)

        assert page.run_btn.isEnabled() is True
        assert page.scalp_view_combo.isEnabled()
        assert page.scalp_view_combo.currentData() == "3d"
        assert page.cancel_btn.isEnabled() is False
        assert page.view_generation_log_btn.isEnabled() is True
        assert host.menuBar().isEnabled() is True
        assert page.status_label.isVisible()
        assert "No new output was published" in page.status_label.text()
        assert confirmations == []
        assert errors == []
    finally:
        worker.allow_finish.set()
        if page.has_active_generation():
            qtbot.waitUntil(lambda: not page.has_active_generation(), timeout=6000)


@pytest.mark.qt
def test_post_processing_outcome_emits_shared_recovery_request(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    requests: list[tuple[str, str, str]] = []
    confirmations: list[str] = []
    page.post_processing_required.connect(
        lambda tool, reason, root: requests.append((tool, reason, root))
    )
    monkeypatch.setattr(
        publication_maps_gui,
        "confirm",
        lambda _parent, title, _message: confirmations.append(title) or False,
    )

    page._handle_worker_outcome(
        PublicationMapsWorkerOutcome.post_processing_required(
            reason="Saved harmonic selection is missing.",
            project_root=page._project_root,
        )
    )

    assert requests == [
        (
            "Scalp Maps",
            "Saved harmonic selection is missing.",
            str(page._project_root.resolve(strict=False)),
        )
    ]
    assert confirmations == []
    assert page.status_label.property("statusVariant") == "warning"


@pytest.mark.qt
def test_error_outcome_never_opens_completion_prompt(
    qtbot,
    monkeypatch,
    tmp_path,
) -> None:
    _host, page = _build_page(qtbot, monkeypatch, tmp_path)
    confirmations: list[str] = []
    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(
        publication_maps_gui,
        "confirm",
        lambda _parent, title, _message: confirmations.append(title) or False,
    )
    monkeypatch.setattr(
        publication_maps_gui,
        "show_error",
        lambda _parent, title, message: errors.append((title, message)),
    )

    page._handle_worker_outcome(
        PublicationMapsWorkerOutcome.error("One active workbook is unreadable.")
    )

    assert confirmations == []
    assert errors == [
        ("Scalp Maps error", "One active workbook is unreadable.")
    ]
    assert page.status_label.property("statusVariant") == "error"


@pytest.mark.qt
def test_main_window_defers_close_while_scalp_maps_generation_stops(
    monkeypatch,
) -> None:
    class PublicationMapsPage:
        shutdown_calls = 0

        @staticmethod
        def has_active_generation() -> bool:
            return True

        def shutdown(self) -> bool:
            self.shutdown_calls += 1
            return True

    page = PublicationMapsPage()
    ignored: list[bool] = []
    notices: list[tuple[str, str]] = []
    host = SimpleNamespace(
        _plot_generator_page=None,
        _publication_maps_page=page,
    )
    event = SimpleNamespace(ignore=lambda: ignored.append(True))
    monkeypatch.setattr(
        main_window_module.QMessageBox,
        "information",
        lambda _parent, title, message: notices.append((title, message)),
    )

    main_window_module.MainWindow.closeEvent(host, event)

    assert ignored == [True]
    assert page.shutdown_calls == 1
    assert notices == [
        (
            "Scalp Map Generation Is Stopping",
            "Cancellation was requested. Wait for the active Scalp Maps worker "
            "to stop before closing FPVS Toolbox.",
        )
    ]
