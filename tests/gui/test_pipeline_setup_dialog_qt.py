"""CI-only guided processing workflow checks; do not execute Qt locally."""
from __future__ import annotations

from copy import deepcopy
from threading import Event

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QScrollArea

from Main_App.gui import pipeline_setup_dialog as setup_gui
from Main_App.projects import ExperimentalQcSettings, FrequencyProtocol
from Main_App.projects.hardware import confirm_hardware_selection
from Main_App.projects.pipeline_setup import PIPELINE_SETUP_PAGES
from Main_App.projects.project import Project


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    root = tmp_path / "project"
    root.mkdir()
    value = Project.load(root)
    value.update_frequency_protocol(FrequencyProtocol.from_recurrence(
        "6", 5, expected_analyzed_oddball_cycles=144,
        expected_analyzed_oddball_cycles_source="manual", oddball_marker_code=55,
        oddball_marker_code_source="manual",
    ))
    value.confirm_removed_electrode_detection_choice("off")
    value.update_experimental_qc_settings(ExperimentalQcSettings.for_new_project())
    value.save()
    return value


def _page(page_id):
    return next(index for index, page in enumerate(PIPELINE_SETUP_PAGES) if page.id == page_id)


def _dialog(qtbot, project, **kwargs):
    dialog = setup_gui.PipelineSetupDialog(project, **kwargs)
    qtbot.addWidget(dialog)
    return dialog


def test_cancel_discards_parameter_and_hardware_drafts(qtbot, project, monkeypatch):
    original = project.manifest_path.read_bytes()
    settings = deepcopy(project.preprocessing)
    dialog = _dialog(qtbot, project)
    monkeypatch.setattr(setup_gui, "confirm_hardware_change", lambda *_: True)
    dialog.hardware_combo.setCurrentIndex(dialog.hardware_combo.findData("brain_products"))
    dialog._choose_hardware()
    dialog._fields["high_pass"].setText("0.5")
    dialog.reject()
    assert dialog.result() == QDialog.Rejected
    assert project.preprocessing == settings
    assert project.manifest_path.read_bytes() == original


def test_next_rejects_invalid_filter_without_writing(qtbot, project):
    original = project.manifest_path.read_bytes()
    dialog = _dialog(qtbot, project)
    dialog._navigate(_page("filtering"))
    dialog._fields["high_pass"].setText("80")
    dialog._fields["low_pass"].setText("50")
    qtbot.mouseClick(dialog.next_button, Qt.LeftButton)
    assert dialog.pages.currentIndex() == _page("filtering")
    assert not dialog.error_banner.isHidden()
    assert project.manifest_path.read_bytes() == original


def test_review_save_persists_once_and_reopens(qtbot, project, monkeypatch):
    dialog = _dialog(qtbot, project)
    original = project.manifest_path.read_bytes()
    calls = []
    save = dialog.draft.save
    monkeypatch.setattr(dialog.draft, "save", lambda value: calls.append(value) or save(value))
    dialog._navigate(_page("filtering"))
    dialog._fields["low_pass"].setText("40")
    dialog._navigate(_page("review"))
    assert dialog.pages.currentIndex() == _page("review")
    assert dialog.review_table.rowCount() >= 19
    assert dialog.changes_table.rowCount() > 0
    assert dialog.review_tabs.currentWidget() is dialog.changes_table
    assert not dialog.review_notice.isHidden()
    assert project.manifest_path.read_bytes() == original
    dialog._save()
    qtbot.waitUntil(lambda: dialog._save_worker is None)
    assert dialog.result() == QDialog.Accepted
    assert len(calls) == 1
    assert dialog.requires_reprocessing_saved
    assert Project.load(project.project_root).preprocessing["low_pass"] == 40


def test_hardware_change_cancel_restores_previous_controls(qtbot, project, monkeypatch):
    dialog = _dialog(qtbot, project)
    monkeypatch.setattr(setup_gui, "confirm_hardware_change", lambda *_: False)
    dialog.hardware_combo.setCurrentIndex(dialog.hardware_combo.findData("unicorn"))
    dialog._choose_hardware()
    assert dialog.hardware_combo.currentData() == "biosemi"
    assert dialog._fields["downsample"].isEnabled()
    assert dialog._fields["max_chan_idx_keep"].isEnabled()


def test_unicorn_locks_native_grid_and_disables_repairs(qtbot, project):
    project.update_preprocessing(confirm_hardware_selection(project.preprocessing, "unicorn", confirmed_change=True))
    project.save()
    dialog = _dialog(qtbot, project)
    assert dialog._fields["downsample"].text() == "250"
    assert dialog._fields["max_chan_idx_keep"].text() == "8"
    for key in ("downsample", "max_chan_idx_keep", "electrode_montage",
                "kurtosis_screening_enabled", "raw_signal_screening_enabled",
                "manual_removed_electrodes_enabled", "removed_electrode_detection_mode"):
        assert not dialog._fields[key].isEnabled()
    assert dialog._fields["electrode_mapping_profile"].isEnabled()
    assert not dialog._forms["reference"].isRowVisible(dialog._fields["initial_reference"])


def test_save_error_preserves_draft_and_project(qtbot, project, monkeypatch):
    original = project.manifest_path.read_bytes()
    dialog = _dialog(qtbot, project)
    dialog._fields["low_pass"].setText("40")
    dialog._navigate(_page("review"))
    def fail(_):
        raise PermissionError("Project is read-only")
    monkeypatch.setattr(dialog.draft, "save", fail)
    dialog._save()
    qtbot.waitUntil(lambda: dialog._save_worker is None)
    assert "read-only" in dialog.error_banner.text()
    assert dialog._fields["low_pass"].text() == "40"
    assert dialog.save_button.isEnabled()
    assert dialog.result() != QDialog.Accepted
    assert project.manifest_path.read_bytes() == original


def test_active_run_guard_prevents_save_worker(qtbot, project):
    original = project.manifest_path.read_bytes()
    dialog = _dialog(qtbot, project, can_save=lambda: "Wait for processing to finish.")
    dialog._navigate(_page("review"))
    dialog._save()
    assert dialog._save_worker is None
    assert "processing" in dialog.error_banner.text()
    assert project.manifest_path.read_bytes() == original


def test_save_worker_keeps_event_loop_responsive_and_blocks_cancel(qtbot, project, monkeypatch):
    dialog = _dialog(qtbot, project)
    dialog._navigate(_page("review"))
    started, release = Event(), Event()
    def slow_save(_):
        started.set()
        assert release.wait(5)
    monkeypatch.setattr(dialog.draft, "save", slow_save)
    dialog._save()
    try:
        qtbot.waitUntil(started.is_set)
        assert not dialog.navigation.isEnabled()
        assert not dialog.cancel_button.isEnabled()
        dialog.reject()
        assert dialog._save_worker is not None
    finally:
        release.set()
        qtbot.waitUntil(lambda: dialog._save_worker is None)
    assert dialog.result() == QDialog.Accepted


def test_compact_pages_expose_current_methods_without_single_option_selectors(qtbot, project):
    dialog = _dialog(qtbot, project)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog.width() <= 1100 and dialog.height() <= 780
    assert not dialog.findChildren(QScrollArea)
    assert dialog.pages.count() == len(PIPELINE_SETUP_PAGES)
    assert sum(table.rowCount() for table in dialog._method_tables.values()) == 19
    assert all(control.count() > 1 for control in dialog.findChildren(QComboBox))
    for index in range(dialog.pages.count()):
        dialog._navigate(index)
        assert dialog.pages.currentWidget().height() <= dialog.pages.height()


def test_unchanged_protocol_and_detector_source_are_preserved(qtbot, project):
    original = project.manifest_path.read_bytes()
    dialog = _dialog(qtbot, project)
    protocol = project.frequency_protocol.to_manifest()
    source = project.preprocessing["removed_electrode_detection_choice_source"]
    dialog._navigate(_page("review"))
    assert dialog.draft.frequency_protocol.to_manifest() == protocol
    assert dialog.draft.preprocessing["removed_electrode_detection_choice_source"] == source
    assert dialog.draft.review_changes() == ()
    assert dialog.review_tabs.currentWidget() is dialog.review_table
    assert not dialog.review_tabs.isTabEnabled(dialog.review_tabs.indexOf(dialog.changes_table))
    assert not dialog.draft.requires_reprocessing
    assert dialog.review_notice.isHidden()
    dialog._save()
    qtbot.waitUntil(lambda: dialog._save_worker is None)
    assert dialog.result() == QDialog.Accepted
    assert not dialog.requires_reprocessing_saved
    assert project.manifest_path.read_bytes() == original


@pytest.mark.parametrize("platform", ("biosemi", "biosemi_active_three", "brain_products", "unicorn"))
def test_all_hardware_profiles_can_review_without_false_changes(qtbot, project, platform):
    project.update_preprocessing(confirm_hardware_selection(project.preprocessing, platform, confirmed_change=True))
    project.save()
    dialog = _dialog(qtbot, project)
    dialog._navigate(_page("review"))
    assert dialog.pages.currentIndex() == _page("review")
    assert dialog.error_banner.isHidden()
    assert dialog.draft.review_changes() == ()
    assert not dialog.draft.requires_reprocessing
    expected_limit = "" if platform in {"brain_products", "biosemi_active_three"} else "8" if platform == "unicorn" else "64"
    assert dialog._fields["max_chan_idx_keep"].text() == expected_limit
    policy = dialog.draft.control_policy
    assert dialog._fields["max_chan_idx_keep"].isEnabled() == policy.channel_limit_editable
    assert dialog._fields["electrode_montage"].isEnabled() == policy.montage_editable
    assert dialog._fields["electrode_mapping_profile"].isEnabled() == policy.mapping_editable


def test_condition_marker_overrides_survive_guided_protocol_edit(qtbot, project):
    project.event_map = {"Faces": 1, "Objects": 2}
    project.update_frequency_protocol(project.frequency_protocol.with_condition_oddball_marker_codes({1: 55, 2: 56}))
    project.save()
    dialog = _dialog(qtbot, project)
    dialog._fields["expected_analyzed_oddball_cycles"].setText("72")
    dialog._navigate(_page("review"))
    assert dialog.pages.currentIndex() == _page("review")
    assert dialog.draft.frequency_protocol.condition_oddball_marker_codes == project.frequency_protocol.condition_oddball_marker_codes
    assert dialog.draft.frequency_protocol.expected_analyzed_oddball_cycles == 72


def test_back_allows_correction_elsewhere_and_keeps_unfinished_text(qtbot, project, monkeypatch):
    dialog = _dialog(qtbot, project)
    dialog._navigate(_page("epochs"))
    dialog._fields["presentation_rate_hz"].setText("unfinished")
    dialog._navigate(0)
    assert dialog.pages.currentIndex() == 0
    monkeypatch.setattr(setup_gui, "confirm_hardware_change", lambda *_: True)
    dialog.hardware_combo.setCurrentIndex(dialog.hardware_combo.findData("brain_products"))
    dialog._choose_hardware()
    assert dialog._fields["presentation_rate_hz"].text() == "unfinished"
    dialog._navigate(_page("review"))
    assert dialog.pages.currentIndex() == _page("epochs")
    assert not dialog.error_banner.isHidden()


def test_unconfirmed_hardware_is_confirmed_by_recording_next(qtbot, project):
    settings = confirm_hardware_selection(project.preprocessing, "unicorn", confirmed_change=True)
    settings["hardware_confirmed"] = False
    project.update_preprocessing(settings)
    project.save()
    original = project.manifest_path.read_bytes()
    dialog = _dialog(qtbot, project)
    dialog._navigate(_page("screening"))
    assert dialog.pages.currentIndex() == _page("screening")
    assert dialog.draft.preprocessing["hardware_confirmed"]
    assert not project.preprocessing["hardware_confirmed"]
    assert project.manifest_path.read_bytes() == original


@pytest.mark.parametrize("channel_limit", ["5", "invalid"])
def test_picker_uses_reference_edits_after_back_and_sidebar_jump(qtbot, project, monkeypatch, channel_limit):
    from Main_App.gui import manual_interpolation_dialog as picker

    seen = []
    monkeypatch.setattr(picker, "edit_manual_interpolation",
                        lambda parent, target, settings: seen.append(settings["max_chan_idx_keep"]))
    original = project.manifest_path.read_bytes()
    dialog = _dialog(qtbot, project)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.navigation.setCurrentRow(_page("reference"))
    dialog._fields["max_chan_idx_keep"].setText(channel_limit)
    qtbot.mouseClick(dialog.back_button, Qt.LeftButton)
    dialog.navigation.setCurrentRow(_page("repair"))
    qtbot.mouseClick(dialog.manual_repair_button, Qt.LeftButton)
    if channel_limit == "5":
        assert seen == [5]
        assert dialog.pages.currentIndex() == _page("repair")
    else:
        assert seen == []
        assert dialog.pages.currentIndex() == _page("reference")
        assert not dialog.error_banner.isHidden()
    assert project.manifest_path.read_bytes() == original


def test_review_shows_applied_defaults_for_blank_numeric_inputs(qtbot, project):
    dialog = _dialog(qtbot, project)
    for field in ("low_pass", "high_pass", "downsample", "max_chan_idx_keep"):
        dialog._fields[field].clear()
    dialog.navigation.setCurrentRow(_page("review"))
    assert dialog.pages.currentIndex() == _page("review")
    rows = {dialog.review_table.item(row, 1).text(): dialog.review_table.item(row, 2).text()
            for row in range(dialog.review_table.rowCount())}
    for field in ("low_pass", "high_pass", "downsample", "max_chan_idx_keep"):
        assert rows[dialog._field_labels[field]] == str(dialog.draft.preprocessing[field])


def test_switching_off_kurtosis_after_invalid_edit_does_not_block_save(qtbot, project):
    dialog = _dialog(qtbot, project)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.navigation.setCurrentRow(_page("qc"))
    screening = dialog._fields["kurtosis_screening_enabled"]
    screening.setChecked(True)
    dialog._fields["rejection_z"].setText("nan")
    qtbot.mouseClick(dialog.next_button, Qt.LeftButton)
    assert dialog.pages.currentIndex() == _page("qc") and dialog.error_banner.isVisible()
    qtbot.mouseClick(screening, Qt.LeftButton)
    dialog.navigation.setCurrentRow(_page("review"))
    assert dialog.pages.currentIndex() == _page("review")
    assert dialog.draft.preprocessing["rejection_z"] == project.preprocessing["rejection_z"]


def test_walkthrough_method_previews_and_saved_choices(qtbot, project):
    from Main_App.processing.experimental_settings import ICA_KEY
    from Main_App.processing.ica_settings import ICA_DEFAULTS

    dialog = _dialog(qtbot, project)
    dialog.show()
    qtbot.waitExposed(dialog)
    before = project.manifest_path.read_bytes()
    dialog.navigation.setCurrentRow(_page("ica"))
    qtbot.mouseClick(dialog._fields["ica_enabled"], Qt.LeftButton)
    assert dialog.ica_review_button.isVisible()
    assert float(dialog._value("ica_anneal_step")) == ICA_DEFAULTS["anneal_step"]
    qtbot.mouseClick(dialog.next_button, Qt.LeftButton)
    assert dialog.pages.currentIndex() == _page("filtering")
    filter_id = "butterworth_order4_zero_phase_v1"
    option = dialog._fields["temporal_filter"]
    option.setCurrentIndex(option.findData(filter_id))
    assert "48 dB" in dialog.filter_note.text()
    assert "order 4" in dialog._method_tables["filtering"].item(0, 1).text()
    dialog.navigation.setCurrentRow(_page("repair"))
    option = dialog._fields["interpolation"]
    option.setCurrentIndex(option.findData("three_neighbor_mean_eeg_v1"))
    assert "three nearest" in dialog._method_tables["repair"].item(0, 1).text()
    dialog.navigation.setCurrentRow(_page("review"))
    assert dialog.pages.currentIndex() == _page("review")
    assert project.manifest_path.read_bytes() == before
    qtbot.mouseClick(dialog.save_button, Qt.LeftButton)
    qtbot.waitUntil(lambda: dialog._save_worker is None)
    assert dialog.result() == QDialog.Accepted
    settings = Project.load(project.project_root).preprocessing
    assert settings["processing_pipeline"]["methods"]["temporal_filter"] == filter_id
    assert settings["processing_pipeline"]["methods"]["interpolation"] == "three_neighbor_mean_eeg_v1"
    assert settings[ICA_KEY]["max_iter"] == ICA_DEFAULTS["max_iter"]


def test_reviewed_components_follow_the_fit_options_in_final_review(qtbot, project):
    from Main_App.processing.ica_settings import ICA_KEY

    reviews = {"P01": {"fit_id": "a" * 64, "exclude": [1]}}
    project.update_preprocessing({**project.preprocessing, ICA_KEY: {"reviews": reviews}})
    project.save()
    dialog = _dialog(qtbot, project)
    dialog.show()
    qtbot.waitExposed(dialog)

    def summary():
        dialog.navigation.setCurrentRow(_page("review"))
        assert dialog.pages.currentIndex() == _page("review")
        dialog.review_tabs.setCurrentWidget(dialog.review_table)
        return {dialog.review_table.item(row, 1).text(): dialog.review_table.item(row, 2).text()
                for row in range(dialog.review_table.rowCount())}

    dialog.navigation.setCurrentRow(_page("ica"))
    dialog._fields["ica_anneal_step"].setText("0.9000")
    rows = summary()
    assert rows["Saved choice · P01"] == "Remove IC 2 · fit aaaaaaaa"
    assert "checks each saved choice" in rows["Component review"]

    dialog.navigation.setCurrentRow(_page("ica"))
    solver = dialog._fields["ica_solver"]
    solver.setCurrentIndex(solver.findData("infomax"))
    rows = summary()
    assert "Saved choice · P01" not in rows
    assert "prepare fits for review" in rows["Component review"]
    assert project.preprocessing[ICA_KEY]["reviews"] == reviews

    dialog.navigation.setCurrentRow(_page("ica"))
    solver.setCurrentIndex(solver.findData("extended_infomax"))
    assert "Saved choice · P01" in summary()
    dialog.navigation.setCurrentRow(_page("ica"))
    dialog._fields["ica_max_iter"].setText("300")
    assert "Saved choice · P01" not in summary()
    qtbot.mouseClick(dialog.save_button, Qt.LeftButton)
    qtbot.waitUntil(lambda: dialog._save_worker is None)
    assert Project.load(project.project_root).preprocessing[ICA_KEY]["reviews"] == {}


def test_changing_to_fixed_montage_resets_repair_choice_and_keeps_filter(qtbot, project, monkeypatch):
    dialog = _dialog(qtbot, project)
    dialog.navigation.setCurrentRow(_page("filtering"))
    filter_id = "butterworth_order2_zero_phase_v1"
    option = dialog._fields["temporal_filter"]
    option.setCurrentIndex(option.findData(filter_id))
    dialog.navigation.setCurrentRow(_page("repair"))
    option = dialog._fields["interpolation"]
    option.setCurrentIndex(option.findData("three_neighbor_mean_eeg_v1"))
    dialog.navigation.setCurrentRow(_page("recording"))
    monkeypatch.setattr(setup_gui, "confirm_hardware_change", lambda *_: True)
    dialog.hardware_combo.setCurrentIndex(dialog.hardware_combo.findData("unicorn"))
    dialog._choose_hardware()
    assert dialog._value("temporal_filter") == filter_id
    assert not dialog._fields["interpolation"].isEnabled()
    assert dialog._value("interpolation") == "mne_spherical_spline_v1"
    dialog.navigation.setCurrentRow(_page("review"))
    assert dialog.pages.currentIndex() == _page("review"), dialog.error_banner.text()


def test_ica_review_buttons_bind_only_selected_fit(qtbot, monkeypatch, tmp_path):
    import numpy as np
    from PySide6.QtCore import QPoint, Qt
    from Main_App.gui import ica_review_dialog as review_gui

    fit_id = "a" * 64
    index = {"fit_id": fit_id, "channels": ["Fz", "Cz"], "n_components": 2, "fit_samples": 1000,
             "sfreq": 100., "n_iter": 2, "settings": {"max_iter": 5}, "label": "p01.bdf", "recording_id": "R"}
    arrays = {"weights": np.eye(2), "xy": np.array([[0., 1.], [0., 0.]]),
              "trace": np.ones((2, 5)), "times": np.arange(5), "freq": np.arange(4), "psd": np.ones((2, 4))}
    already_reviewed = {**index, "recording_id": "Other", "fit_id": "b" * 64}
    decisions = {"Other": {"fit_id": already_reviewed["fit_id"], "exclude": [0]}}
    monkeypatch.setattr(review_gui, "available_project_reviews", lambda *_: [(tmp_path, already_reviewed), (tmp_path, index)])
    monkeypatch.setattr(review_gui, "load_evidence", lambda *_: arrays)
    dialog = review_gui.IcaReviewDialog(None, tmp_path, {"reviews": decisions})
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.components.count() == 2)
    assert dialog.recording.currentIndex() == 1
    assert dialog.reviews == decisions
    assert dialog.save.text() == "Keep all components"
    item = dialog.components.item(1)
    rect = dialog.components.visualItemRect(item)
    qtbot.mouseClick(dialog.components.viewport(), Qt.LeftButton, pos=QPoint(rect.left() + 9, rect.center().y()))
    assert dialog.save.text() == "Remove 1 selected"
    qtbot.mouseClick(dialog.save, Qt.LeftButton)
    assert dialog.reviews == {**decisions, "R": {"fit_id": fit_id, "exclude": [1]}}


def test_preflight_table_displays_recording_specific_ica_recovery(qtbot, tmp_path):
    from PySide6.QtWidgets import QTableWidget, QVBoxLayout, QWidget
    from Main_App.gui.preprocessing_qc_workflow import _review_kurtosis_findings
    from Main_App.processing.kurtosis_review_scan import KurtosisReviewScan, _error_result
    from Main_App.processing.preprocess import prepare_kurtosis_review_evidence
    from tests.processing.test_preprocess_kurtosis_gate import _params, _raw

    source = tmp_path / "preview.bdf"
    source.write_bytes(b"synthetic")
    settings = {**_params(source), "project_root": str(tmp_path), "ica_artifact_review": {"max_iter": 5}}
    with pytest.raises(RuntimeError, match="Review ICA components") as exc:
        prepare_kurtosis_review_evidence(_raw(), settings, lambda *_: None, filename_for_log=source.name)
    identity = (source, "P01", "P01", None, None, None)
    scan = KurtosisReviewScan((_error_result(identity, exc.value),))
    host = QWidget()
    host.processing_files_table = QTableWidget(host)
    QVBoxLayout(host).addWidget(host.processing_files_table)
    qtbot.addWidget(host)
    host.resize(950, 280)
    host.show()
    assert _review_kurtosis_findings(host, settings, scan) is False
    qtbot.waitExposed(host)
    assert "preview.bdf in Guided Setup" in host.processing_files_table.item(0, 3).text()
