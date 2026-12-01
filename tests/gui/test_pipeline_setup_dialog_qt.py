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


def _select_preset(dialog, preset_id):
    picker = dialog.preset_picker
    picker.selector.setCurrentIndex(picker.selector.findData(preset_id))
    return picker.apply_button


def test_barnes_trial_preset_exposes_offsets_and_hides_unrecorded_markers(qtbot, project):
    from Main_App.validation.barnes_release import BDF_SHA256
    name = "p02_trial01_wpwlarge.bdf"
    project.manifest.setdefault("tools", {})["trial_recordings"] = {
        "version": 1, "rows": [dict(source_file=name, expected_sha256=BDF_SHA256[name],
                                    participant="P02", condition="words_large", repetition=1, onset_code=255)]}
    project.save(updated_tool_namespaces=("trial_recordings",))
    dialog = _dialog(qtbot, project)
    dialog.show()
    qtbot.waitExposed(dialog)
    apply = _select_preset(dialog, "barnes_archive")
    assert apply.isEnabled()
    qtbot.mouseClick(apply, Qt.LeftButton)
    dialog._navigate(_page("epochs"))
    assert dialog._value("epoching") == "onset_relative_linear_v1"
    assert not dialog._forms["epochs"].isRowVisible(dialog._fields["oddball_marker_code"])
    assert dialog._value("source_sample_offset") == "1"
    assert dialog._value("sample_count") == "14999"
    dialog._fields["sample_count"].setText("14995")
    dialog._navigate(_page("review"))
    assert dialog.pages.currentIndex() == _page("review")
    qtbot.mouseClick(dialog.save_button, Qt.LeftButton)
    qtbot.waitUntil(lambda: dialog._save_worker is None)
    assert dialog.result() == QDialog.Accepted
    assert Project.load(project.project_root).preprocessing["onset_epoch"]["sample_count"] == 14995


def test_preset_preview_compatibility_and_cancel(qtbot, project):
    original = project.manifest_path.read_bytes()
    dialog = _dialog(qtbot, project)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert not dialog.preset_picker.apply_button.isEnabled()
    for unavailable in ["barnes_archive", "vandenheever"]:
        assert not _select_preset(dialog, unavailable).isEnabled()
        assert "doi.org" in dialog.preset_picker.details.text()
        assert dialog.draft.preset_provenance() is None
    apply = _select_preset(dialog, "barnes_methods")
    assert apply.isEnabled()
    qtbot.mouseClick(apply, Qt.LeftButton)
    assert dialog._value("presentation_rate_hz") == "6"
    assert dialog._value("epoching") != "onset_relative_linear_v1"
    assert dialog._value("low_pass") in ("100", "100.0")
    assert not dialog.preset_status.isHidden()
    dialog.reject()
    assert project.manifest_path.read_bytes() == original


def test_changes_survive_preset_selection_and_reopen(qtbot, project):
    dialog = _dialog(qtbot, project)
    dialog.show()
    dialog._navigate(_page("filtering"))
    dialog._fields["low_pass"].setText("42")
    dialog._navigate(_page("recording"))
    qtbot.mouseClick(_select_preset(dialog, "rifon_spectra"), Qt.LeftButton)
    # The spectral preset preserves an earlier edit to a different stage.
    assert float(dialog._value("low_pass")) == 42
    assert "Rifon" in dialog.preset_status.text() and "Customized" not in dialog.preset_status.text()
    dialog._navigate(_page("filtering"))
    dialog._fields["low_pass"].setText("38")
    assert "Customized from Rifon" in dialog.preset_status.text()
    dialog._navigate(_page("review"))
    assert "Customized from Rifon" in dialog.preset_status.text()
    status = dialog.preset_status
    qtbot.waitUntil(lambda: status.contentsRect().width() >= status.fontMetrics().horizontalAdvance(status.text()))
    assert dialog.preset_changes_table.rowCount() >= 1
    qtbot.mouseClick(dialog.save_button, Qt.LeftButton)
    qtbot.waitUntil(lambda: dialog._save_worker is None)
    assert dialog.result() == QDialog.Accepted
    reopened = _dialog(qtbot, Project.load(project.project_root))
    assert reopened.preset_picker.selector.currentData() == "rifon_spectra"
    assert "Customized from Rifon" in reopened.preset_status.text()
    assert float(reopened._value("low_pass")) == 38

    reopened.show()
    reopened._navigate(_page("filtering"))
    cutoff = reopened._fields["low_pass"]
    cutoff.setText("unfinished")
    assert reopened._value("low_pass") == "unfinished"
    assert reopened.draft.preprocessing["low_pass"] == 38
    cutoff.setText("42.000")
    assert reopened.preset_status.text() == "Using Rifon Experiment 2 · standard spectrum"
    assert reopened.draft.preprocessing["low_pass"] == 38
    cutoff.setText("41")
    assert "Customized from Rifon" in reopened.preset_status.text()


def test_preset_rechecks_rate_when_returning_to_recording_setup(qtbot, project):
    dialog = _dialog(qtbot, project)
    dialog.show()
    dialog._navigate(_page("resampling"))
    dialog._fields["downsample"].setText("128")
    dialog._navigate(_page("recording"))
    apply = _select_preset(dialog, "barnes_methods")
    assert not apply.isEnabled()
    assert "200 Hz" in dialog.preset_picker.details.text()
    dialog._navigate(_page("resampling"))
    dialog._fields["downsample"].setText("256")
    dialog._navigate(_page("recording"))
    assert apply.isEnabled()


def test_hardware_defaults_preserve_unicorn_timing_and_repair_guards(qtbot, project):
    project.update_preprocessing(confirm_hardware_selection(project.preprocessing, "unicorn", confirmed_change=True))
    project.save()
    dialog = _dialog(qtbot, project)
    dialog.show()
    qtbot.waitExposed(dialog)
    for preset_id in ("toolbox_defaults", "barnes_methods", "baker_baseline", "derosa_baseline", "rifon_spectra"):
        button = _select_preset(dialog, preset_id)
        qtbot.mouseClick(button, Qt.LeftButton)
        assert dialog._value("hardware_platform") == "unicorn"
        assert dialog._value("downsample") == "250" and not dialog._fields["downsample"].isEnabled()
        assert not dialog._fields["manual_removed_electrodes_enabled"].isEnabled()
        assert dialog._value("presentation_rate_hz") == "6"
        assert dialog._value("oddball_marker_code") == "55"
        assert dialog._value("source_sample_offset") == "0"
        assert dialog.draft.preset_provenance()["id"] == preset_id
        assert dialog.width() <= 1100 and dialog.height() <= 780


def test_stage_preset_keeps_unfinished_input_until_corrected(qtbot, project):
    dialog = _dialog(qtbot, project)
    dialog.show()
    dialog._navigate(_page("epochs"))
    dialog._fields["presentation_rate_hz"].setText("unfinished")
    dialog._navigate(_page("recording"))
    qtbot.mouseClick(_select_preset(dialog, "baker_baseline"), Qt.LeftButton)
    assert dialog.pages.currentIndex() == _page("epochs")
    assert dialog._value("presentation_rate_hz") == "unfinished"
    assert not dialog.error_banner.isHidden()
    assert dialog.draft.preset_provenance() is None
    dialog._fields["presentation_rate_hz"].setText("6")
    dialog._navigate(_page("recording"))
    qtbot.mouseClick(dialog.preset_picker.apply_button, Qt.LeftButton)
    assert dialog.draft.preset_provenance()["id"] == "baker_baseline"


def test_trial_import_previews_rows_and_keeps_failed_retry_from_registering_previous_source(qtbot, project, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from Main_App.gui.trial_recordings_dialog import TrialRecordingsDialog
    from Main_App.projects.trial_recordings import trial_rows_for_project

    data = project.project_root / "recording.bdf"
    data.write_bytes(b"test header")
    csv = data.with_suffix(".csv")
    header = "source_file,participant,condition,repetition,onset_code\n"
    csv.write_text(header + "recording.bdf,P01,faces,1,255\n")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(csv), ""))
    dialog = TrialRecordingsDialog(project)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    qtbot.mouseClick(dialog.browse, Qt.LeftButton)
    assert dialog.table.item(0, 3).text() == "255"
    csv.write_text(header + "missing.bdf,P01,faces,2,255\n")
    qtbot.mouseClick(dialog.browse, Qt.LeftButton)
    assert not dialog.register.isEnabled() and dialog.table.rowCount() == 0
    csv.write_text(header + "recording.bdf,P01,faces,1,255\n")
    qtbot.mouseClick(dialog.browse, Qt.LeftButton)
    qtbot.mouseClick(dialog.register, Qt.LeftButton)
    assert dialog.result() == QDialog.Accepted
    assert trial_rows_for_project(Project.load(project.project_root))[0].path == data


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


def test_spectra_page_saves_and_reopens_baker_baseline(qtbot, project):
    from Main_App.processing.baker_noise_domain import BAKER_TARGET_METRICS_METHOD

    dialog = _dialog(qtbot, project)
    dialog.show()
    dialog._navigate(_page("spectra"))
    selector = dialog._fields["target_metrics"]
    assert selector.currentData() == "fpvs_neighbor_noise_v1"
    selector.setCurrentIndex(selector.findData(BAKER_TARGET_METRICS_METHOD))
    dialog._navigate(_page("review"))
    assert dialog.pages.currentIndex() == _page("review")
    qtbot.mouseClick(dialog.save_button, Qt.LeftButton)
    qtbot.waitUntil(lambda: dialog._save_worker is None)
    assert dialog.result() == QDialog.Accepted
    reopened = _dialog(qtbot, Project.load(project.project_root))
    assert reopened._fields["target_metrics"].currentData() == BAKER_TARGET_METRICS_METHOD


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


def test_enter_commits_iclabel_threshold_without_starting_review(qtbot, project, monkeypatch):
    from Main_App.processing.ica_settings import ICLABEL_METHOD

    reviews = []
    monkeypatch.setattr(setup_gui.PipelineSetupDialog, "_edit_ica_reviews", lambda self: reviews.append(True))
    dialog = _dialog(qtbot, project)
    dialog.show()
    dialog.navigation.setCurrentRow(_page("ica"))
    qtbot.mouseClick(dialog._fields["ica_enabled"], Qt.LeftButton)
    solver = dialog._fields["ica_solver"]
    solver.setCurrentIndex(solver.findData(ICLABEL_METHOD))
    before = project.manifest_path.read_bytes()
    spin = dialog.iclabel_thresholds.spins["eye"]
    for key in (Qt.Key_Return, Qt.Key_Enter):
        spin.setFocus()
        spin.lineEdit().selectAll()
        qtbot.keyClicks(spin, "72.5")
        qtbot.keyClick(spin, key)
        assert spin.value() == 72.5
        assert reviews == []
        assert dialog.pages.currentIndex() == _page("ica")
        assert dialog.isVisible() and project.manifest_path.read_bytes() == before


def test_iclabel_thresholds_survive_guided_save_and_reopen(qtbot, project):
    from Main_App.processing.ica_settings import ICA_KEY, ICLABEL_METHOD

    dialog = _dialog(qtbot, project)
    dialog.show()
    dialog.navigation.setCurrentRow(_page("ica"))
    qtbot.mouseClick(dialog._fields["ica_enabled"], Qt.LeftButton)
    assert not dialog.iclabel_thresholds.isVisible()
    solver = dialog._fields["ica_solver"]
    solver.setCurrentIndex(solver.findData(ICLABEL_METHOD))
    assert dialog.iclabel_thresholds.isVisible()
    thresholds = dialog.iclabel_thresholds
    preset = {"muscle": 0.9, "eye": 0.9, "heart": 0.9, "line_noise": None, "channel_noise": None}
    assert thresholds.thresholds() == preset
    assert not thresholds.spins["line_noise"].isEnabled()
    qtbot.keyClick(thresholds.enabled_boxes["line_noise"], Qt.Key_Space)
    assert thresholds.spins["line_noise"].isEnabled()
    thresholds.spins["muscle"].setValue(73.4)
    thresholds.spins["eye"].setValue(0)
    thresholds.spins["line_noise"].setValue(100)
    qtbot.mouseClick(thresholds.enabled_boxes["heart"], Qt.LeftButton)
    assert not thresholds.spins["heart"].isEnabled()
    dialog.navigation.setCurrentRow(_page("review"))
    shown = {dialog.review_table.item(i, 1).text(): dialog.review_table.item(i, 2).text()
             for i in range(dialog.review_table.rowCount())}
    assert shown["Muscle threshold"] == "73.4%"
    assert shown["Heart threshold"] == "Off"
    qtbot.mouseClick(dialog.save_button, Qt.LeftButton)
    qtbot.waitUntil(lambda: dialog._save_worker is None)
    reloaded = Project.load(project.project_root)
    saved = reloaded.preprocessing[ICA_KEY]
    assert saved["method"] == ICLABEL_METHOD
    assert saved["thresholds"] == {
        "muscle": 0.734, "eye": 0., "heart": None, "line_noise": 1., "channel_noise": None,
    }
    reopened = _dialog(qtbot, reloaded)
    assert reopened.iclabel_thresholds.thresholds() == saved["thresholds"]
    before = reloaded.manifest_path.read_bytes()
    reopened.show()
    reopened.navigation.setCurrentRow(_page("ica"))
    qtbot.mouseClick(reopened.iclabel_thresholds.defaults_button, Qt.LeftButton)
    assert reopened.iclabel_thresholds.thresholds() == preset
    reopened.reject()
    assert reloaded.manifest_path.read_bytes() == before
    assert Project.load(project.project_root).preprocessing[ICA_KEY]["thresholds"] == saved["thresholds"]


def test_iclabel_evidence_button_opens_publications(qtbot, monkeypatch):
    from Main_App.gui import iclabel_thresholds
    from Main_App.gui.components import ToolInfoDialog

    thresholds = iclabel_thresholds.ICLabelThresholds()
    qtbot.addWidget(thresholds)
    opened = []
    def show_info(parent, content):
        dialog = ToolInfoDialog(content, parent)
        qtbot.addWidget(dialog)
        opened.append(dialog)

    monkeypatch.setattr(iclabel_thresholds, "show_tool_info", show_info)
    thresholds.show()
    qtbot.mouseClick(thresholds.info_button, Qt.LeftButton)
    dialog, = opened
    assert dialog.browser.openExternalLinks()
    html = dialog.browser.toHtml()
    for doi in ("10.1016/j.cortex.2025.04.007", "10.1162/imag_a_00223", "10.1016/j.neuroimage.2019.05.026"):
        assert f'href="https://doi.org/{doi}"' in html


def test_iclabel_review_checkboxes_and_pinned_overrides_follow_updated_thresholds(qtbot, monkeypatch, tmp_path):
    import numpy as np
    from Main_App.gui import ica_review_dialog as review_gui
    from Main_App.processing.ica_settings import ICLABEL_DEFAULT_THRESHOLDS, ICLABEL_METHOD

    fit = {"fit_id": "a" * 64, "channels": ["Fz", "Cz", "Pz"], "n_components": 3, "fit_samples": 1000,
           "sfreq": 250., "n_iter": 2, "settings": {"max_iter": 5}, "label": "sample.bdf", "recording_id": "R"}
    arrays = {"weights": np.eye(3), "xy": np.array([[0., 1.], [0., 0.], [0., -1.]]),
              "trace": np.ones((3, 5)), "times": np.arange(5), "freq": np.arange(4), "psd": np.ones((3, 4)),
              "iclabel_probabilities": np.array([[.1, 0, .9, 0, 0, 0, 0], [.85, .15, 0, 0, 0, 0, 0],
                                                 [.6, .4, 0, 0, 0, 0, 0]])}
    def recorded_fit(_project, fit_settings):
        assert fit_settings["method"] == ICLABEL_METHOD
        assert "thresholds" not in fit_settings and "reviews" not in fit_settings
        return [(tmp_path, fit)]

    monkeypatch.setattr(review_gui, "available_project_reviews", recorded_fit)
    monkeypatch.setattr(review_gui, "load_evidence", lambda *_: arrays)
    def open_review(config):
        dialog = review_gui.IcaReviewDialog(None, tmp_path, config)
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitUntil(lambda: dialog.components.count() == 3)
        return dialog

    config = {"method": ICLABEL_METHOD}
    review = open_review(config)
    assert review._excluded() == [0]
    assert "Eye 90.0%" in review.scores.text()
    qtbot.keyClick(review.components, Qt.Key_Space)
    assert review.override_choice.currentData() == "keep"
    review.components.setCurrentRow(1)
    review.override_choice.setCurrentIndex(review.override_choice.findData("remove"))
    assert review._excluded() == [1]
    qtbot.mouseClick(review.save, Qt.LeftButton)
    decision = review.reviews["R"]
    assert (decision["suggested"], decision["manual_keep"], decision["manual_remove"], decision["exclude"]) == (
        [0], [0], [1], [1])
    config.update(thresholds=dict(ICLABEL_DEFAULT_THRESHOLDS, muscle=.3), reviews=review.reviews)
    revised = open_review(config)
    assert "Thresholds changed" in revised.status.text()
    assert revised._excluded() == [1, 2]
    assert revised.override_choice.currentData() == "keep"
    revised.override_choice.setCurrentIndex(revised.override_choice.findData("auto"))
    assert not revised.save.isEnabled()
    revised.components.setCurrentRow(2)
    qtbot.keyClick(revised.components, Qt.Key_Space)
    qtbot.mouseClick(revised.save, Qt.LeftButton)
    decision = revised.reviews["R"]
    assert (decision["suggested"], decision["manual_keep"], decision["manual_remove"], decision["exclude"]) == (
        [0, 2], [2], [1], [0, 1])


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
