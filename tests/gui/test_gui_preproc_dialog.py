import copy
import importlib.util
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

if importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pytestqt") is None:
    pytest.skip("PySide6 or pytest-qt not available", allow_module_level=True)

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from config import DEFAULT_ELECTRODE_NAMES_64
from Main_App.processing.roi_presets import ROI_MONTAGE_BIOSEMI64, default_roi_presets
from Main_App.settings.settings_manager import SettingsManager
from Main_App.projects import (
    MANUAL_REMOVED_ELECTRODES_ENABLED_KEY,
    REMOVED_ELECTRODE_DETECTION_CHOICE_CANONICAL_KEYS,
    SUMMED_BCA_SCREENING_BRIEF_TEXT,
    FrequencyProtocol,
)
from Main_App.projects.project import Project
from Main_App.projects.preprocessing_settings import RECORDING_CACHE_SETTING_KEYS
from Main_App.gui.main_window import MainWindow
from Main_App.gui.manual_participant_exclusions_dialog import (
    ManualParticipantExclusionsDialog,
)
from Main_App.gui.manual_removed_electrodes_dialog import ManualRemovedElectrodesDialog
from Main_App.gui.recording_qc_identity import QcRecordingIdentity
from Main_App.gui import processing_inputs
from Main_App.gui.components import ActionRow, SectionCard, SubsectionHeaderLabel, ToolInfoDialog
from Main_App.gui.theme import apply_fpvs_theme
from Main_App.processing.processing_controller import RawFileInfo
import Main_App.gui.settings_panel as settings_panel
from Main_App.gui import settings_post_processing
from Main_App.gui.settings_panel import SettingsDialog
from tests.gui.ux_capture import capture as capture_ux


@pytest.mark.parametrize("accept", [False, True])
@pytest.mark.parametrize("extension", [".bdf", ".vhdr", ".bvrh"])
def test_recording_additions_dialog_shows_canonical_proposal_and_explicit_confirmation(qtbot, tmp_path, accept, extension):
    from Main_App.gui.participant_review import ParticipantReviewDialog
    from Main_App.processing.processing_controller import ParticipantReviewRow

    raw_file = Path(tmp_path) / "Control" / "Visit2" / f"P07_followup{extension}"
    row = ParticipantReviewRow(
        participant_id="P07", group_id="control", group_label="Control",
        raw_file=raw_file, status="New session recording", recording_id="P07_visit2",
        session_id="visit2", session_label="Follow-up", visit_index=2,
        source_study_id="source_a", source_participant_id="P07",
    )
    dialog = ParticipantReviewDialog([row], additions_only=True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)

    assert dialog.windowTitle() == "Add EEG Recordings"
    assert dialog.continue_button.text() == "Add Files and Continue"
    assert dialog.cancel_button.isDefault()
    assert [dialog.table.item(0, column).text() for column in range(9)] == [
        "P07", "source_a", "P07", "Control", "Follow-up", "2", "P07_visit2",
        raw_file.name, "New session recording",
    ]
    assert "group_id: control" in dialog.table.item(0, 3).toolTip()
    assert "session_id: visit2" in dialog.table.item(0, 4).toolTip()
    assert dialog.table.item(0, 7).toolTip() == str(raw_file)
    summary = dialog.findChild(QLabel, "participant_review_summary").text()
    assert "configured source folder" in summary
    assert "Cancel stops this run without adding recordings." in summary
    assert "before processing" in summary
    assert "completed processing before reuse" in summary
    assert dialog.width() <= 1280 and dialog.height() <= 900
    assert dialog.rect().contains(dialog.continue_button.mapTo(dialog, dialog.continue_button.rect().bottomRight()))
    qtbot.mouseClick(dialog.continue_button if accept else dialog.cancel_button, Qt.LeftButton)
    assert dialog.result() == (QDialog.Accepted if accept else QDialog.Rejected)
    assert dialog.rows == [row]
    assert not raw_file.exists()


_RETIRED_EPOCH_KEYS = {
    "epoch_start_s",
    "epoch_end_s",
    "epoch_start",
    "epoch_end",
}

_DEFAULT_ROI_PAIRS = [
    (preset.name, list(preset.electrodes))
    for preset in default_roi_presets(ROI_MONTAGE_BIOSEMI64)
]


class _FakeSignal:
    def __init__(self):
        self._callbacks = []

    def connect(self, callback):
        self._callbacks.append(callback)

    def emit(self, *args):
        for callback in tuple(self._callbacks):
            callback(*args)


class _FakeSettingsWorker:
    def __init__(self):
        self.finished = _FakeSignal()
        self.failed = _FakeSignal()
        self.progress = _FakeSignal()
        self.phase_progress = _FakeSignal()
        self.deleted = False

    def moveToThread(self, _thread):
        return None

    def run(self):
        return None

    def deleteLater(self, *_args):
        self.deleted = True


class _FakeSettingsThread:
    def __init__(self, *, start_error: Exception | None = None):
        self.started = _FakeSignal()
        self.finished = _FakeSignal()
        self._start_error = start_error
        self._running = False
        self.deleted = False

    def start(self):
        if self._start_error is not None:
            raise self._start_error
        self._running = True

    def quit(self, *_args):
        self._running = False

    def isRunning(self):
        return self._running

    def deleteLater(self):
        self.deleted = True


def _prep_project(root):
    proj_root = root / "project"
    proj_root.mkdir()
    (proj_root / "project.json").write_text(
        json.dumps(
            {
                "preprocessing": {
                    "epoch_start_s": -0.25,
                    "epoch_end_s": 95.0,
                }
            }
        ),
        encoding="utf-8",
    )
    project = Project.load(proj_root)
    project.update_preprocessing(
        {
            "low_pass": 45.0,
            "high_pass": 0.25,
            "downsample": 512,
            "line_noise_filter_enabled": True,
            "line_noise_frequency_hz": 60,
            "rejection_z": 4.0,
            "ref_chan1": "Cz",
            "ref_chan2": "Pz",
            "max_chan_idx_keep": 32,
            "max_bad_chans": 5,
            "auto_detect_removed_electrodes": True,
            "removed_electrode_detection_mode": "auto",
            "manual_removed_electrodes": {},
            "manual_excluded_participants": [],
            "max_parallel_workers_override": 0,
            "harmonic_selection_policy": "Group-level significant harmonics (Volfart/Retter/Rossion style)",
            "harmonic_selection_profile": "legacy_fpvs_toolbox",
            "harmonic_selection_profile_version": "1.0",
            "group_significant_electrode_scope": "union_roi_electrodes",
            "group_significant_summation_method": "through_highest_significant",
            "fixed_harmonic_frequencies_hz": "1.2, 2.4, 3.6, 4.8, 7.2",
            "fixed_harmonic_auto_exclude_base": True,
            "stim_channel": "Status",
        }
    )
    project.confirm_removed_electrode_detection_choice("auto")
    project.update_frequency_protocol(
        FrequencyProtocol.from_recurrence(
            "6",
            5,
            expected_analyzed_oddball_cycles=144,
            expected_analyzed_oddball_cycles_source="manual",
        )
    )
    project.save()
    return project


def test_dialog_loads_saves_project(tmp_path, qtbot):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)

    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])

    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)

    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)

    assert dlg.preproc_edits[2].text() == "512"
    preproc_labels = {
        label.text() for label in dlg.group_preproc.findChildren(QLabel)
    }
    assert "Epoch Start (s):" not in preproc_labels
    assert "Epoch End (s):" not in preproc_labels
    assert not hasattr(dlg, "stim_edit")
    assert not hasattr(dlg, "save_fif_check")
    assert dlg.line_noise_filter_enabled_check.isChecked() is True
    assert dlg.line_noise_frequency_combo.currentData() == 60
    assert dlg.line_noise_frequency_combo.isEnabled() is True
    assert dlg.hardware_platform_combo.currentData() == "biosemi"
    assert dlg.electrode_montage_combo.currentText() == "BioSemi ActiveTwo 64"
    assert dlg.electrode_montage_combo.currentData() == "biosemi64"
    assert dlg.electrode_montage_combo.isEnabled() is False
    assert (
        dlg.electrode_mapping_profile_combo.currentData() == "anatomical_labels"
    )
    assert dlg.electrode_mapping_profile_combo.isEnabled() is True
    assert "ABC" in dlg.electrode_mapping_profile_combo.toolTip()
    assert dlg.roi_editor.current_montage() == ROI_MONTAGE_BIOSEMI64
    assert not hasattr(dlg, "roi_montage_combo")

    dlg.preproc_edits[2].setText("256")
    dlg.preproc_edits[3].setText("3.5")
    significant_only_index = dlg.harmonic_summation_method_combo.findData(
        "significant_only_exploratory"
    )
    dlg.harmonic_summation_method_combo.setCurrentIndex(significant_only_index)
    all_electrodes_index = dlg.harmonic_electrode_scope_combo.findData("all_scalp_electrodes")
    dlg.harmonic_electrode_scope_combo.setCurrentIndex(all_electrodes_index)
    dlg.auto_detect_removed_electrodes_check.setChecked(False)
    assert dlg.removed_electrode_detection_mode_combo.currentData() == "off"
    dlg.summed_bca_screening_enabled_check.setChecked(False)
    for feature in (
        "raw_signal_screening_enabled", "kurtosis_screening_enabled",
        "interpolation_burden_review_enabled", "snr_spectral_screening_enabled",
        "stats_dv_screening_enabled",
    ):
        getattr(dlg, f"{feature}_check").setChecked(False)
    assert dlg.kurtosis_review_auto_interpolate_extreme_check.isChecked()
    dlg.kurtosis_review_auto_interpolate_extreme_check.setChecked(False)
    assert not dlg.condition_specific_interpolation_enabled_check.isChecked()
    dlg.condition_specific_interpolation_enabled_check.setChecked(True)
    dlg.summed_bca_threshold_edits["warning_summed_bca_uv"].setText("12.5")
    dlg.line_noise_frequency_combo.setCurrentIndex(
        dlg.line_noise_frequency_combo.findData(50)
    )
    dlg.line_noise_filter_enabled_check.setChecked(False)
    assert dlg.line_noise_frequency_combo.isEnabled() is False
    assert dlg.line_noise_frequency_combo.currentData() == 50
    ab_profile_index = dlg.electrode_mapping_profile_combo.findData(
        "biosemi64_1020_ab_v1"
    )
    assert ab_profile_index >= 0
    dlg.electrode_mapping_profile_combo.setCurrentIndex(ab_profile_index)

    dlg._save()

    reloaded = Project.load(project.project_root)
    assert reloaded.preprocessing["downsample"] == 256
    assert reloaded.preprocessing["rejection_z"] == 3.5
    assert _RETIRED_EPOCH_KEYS.isdisjoint(reloaded.preprocessing)
    assert reloaded.preprocessing["line_noise_filter_enabled"] is False
    assert reloaded.preprocessing["line_noise_frequency_hz"] == 50
    assert reloaded.preprocessing["electrode_montage"] == "biosemi64"
    assert (
        reloaded.preprocessing["electrode_mapping_profile"]
        == "biosemi64_1020_ab_v1"
    )
    assert reloaded.preprocessing["auto_detect_removed_electrodes"] is False
    assert reloaded.preprocessing["removed_electrode_detection_mode"] == "off"
    assert reloaded.experimental_qc_settings.kurtosis_review_auto_interpolate_extreme is False
    assert reloaded.experimental_qc_settings.summed_bca_screening.enabled is False
    assert all(not getattr(reloaded.experimental_qc_settings, feature) for feature in (
        "raw_signal_screening_enabled", "kurtosis_screening_enabled",
        "interpolation_burden_review_enabled", "snr_spectral_screening_enabled",
        "stats_dv_screening_enabled",
    ))
    assert reloaded.experimental_qc_settings.condition_specific_interpolation_enabled is True
    assert (
        reloaded.experimental_qc_settings.summed_bca_screening.warning_summed_bca_uv
        == 12.5
    )
    assert reloaded.preprocessing["manual_excluded_participants"] == []
    assert reloaded.preprocessing["harmonic_selection_policy"] == (
        "Group-level significant harmonics (Volfart/Retter/Rossion style)"
    )
    assert reloaded.preprocessing["group_significant_summation_method"] == "significant_only"
    assert reloaded.preprocessing["harmonic_selection_profile"] == (
        "significant_only_exploratory"
    )
    assert reloaded.preprocessing["group_significant_electrode_scope"] == "all_scalp_electrodes"
    assert reloaded.preprocessing["stim_channel"] == "Status"
    assert "save_preprocessed_fif" not in reloaded.preprocessing
    saved_manifest = json.loads(
        (project.project_root / "project.json").read_text(encoding="utf-8")
    )
    assert _RETIRED_EPOCH_KEYS.isdisjoint(saved_manifest["preprocessing"])
    assert saved_manifest["compatibility"]["processing_fingerprint_v9"] == {
        "epoch_start_s": -0.25,
        "epoch_end_s": 95.0,
    }

    dlg2 = SettingsDialog(win.settings, win, reloaded)
    qtbot.addWidget(dlg2)
    assert dlg2.preproc_edits[2].text() == "256"
    assert not dlg2.kurtosis_review_auto_interpolate_extreme_check.isChecked()
    assert not hasattr(dlg2, "stim_edit")
    assert not hasattr(dlg2, "save_fif_check")
    assert dlg2.line_noise_filter_enabled_check.isChecked() is False
    assert dlg2.line_noise_frequency_combo.currentData() == 50
    assert dlg2.line_noise_frequency_combo.isEnabled() is False
    assert dlg2.hardware_platform_combo.currentData() == "biosemi"
    assert dlg2.electrode_montage_combo.currentData() == "biosemi64"
    assert dlg2.electrode_montage_combo.isEnabled() is False
    assert (
        dlg2.electrode_mapping_profile_combo.currentData()
        == "biosemi64_1020_ab_v1"
    )

    win.loadProject(reloaded)
    first_row = win.event_rows[0].findChildren(QLineEdit)
    first_row[0].setText("CondA")
    first_row[1].setText("10")

    params = win._build_validated_params()
    assert params["downsample"] == 256
    assert params["reject_thresh"] == 3.5
    assert _RETIRED_EPOCH_KEYS.isdisjoint(params)
    assert params["line_noise_filter_enabled"] is False
    assert params["line_noise_frequency_hz"] == 50
    assert params["auto_detect_removed_electrodes"] is False
    assert params["removed_electrode_detection_mode"] == "off"
    assert params["manual_excluded_participants"] == []
    assert params["stim_channel"] == "Status"
    assert params["save_preprocessed_fif"] is False


def test_unrelated_settings_save_does_not_confirm_missing_detector_choice(
    tmp_path,
    qtbot,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)
    manifest_path = project.project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for key in REMOVED_ELECTRODE_DETECTION_CHOICE_CANONICAL_KEYS:
        manifest["preprocessing"].pop(key, None)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    project = Project.load(project.project_root)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)

    assert dlg.removed_electrode_detection_mode_combo.currentData() is None
    dlg.preproc_edits[0].setText("40")
    dlg._save()

    saved = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert saved["preprocessing"]["low_pass"] == 40.0
    assert set(REMOVED_ELECTRODE_DETECTION_CHOICE_CANONICAL_KEYS).isdisjoint(
        saved["preprocessing"]
    )


def test_protocol_tab_requires_explicit_legacy_confirmation(
    tmp_path,
    qtbot,
    monkeypatch,
):
    project_root = tmp_path / "legacy_project"
    project_root.mkdir()
    (project_root / "project.json").write_text(
        json.dumps({"event_map": {"Condition A": 11}}),
        encoding="utf-8",
    )
    project = Project.load(project_root)
    manager = SettingsManager(str(tmp_path / "settings.ini"))
    QApplication.instance() or QApplication([])
    dlg = SettingsDialog(manager, project=project)
    qtbot.addWidget(dlg)
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, title, message, *_args, **_kwargs: warnings.append(
            (title, message)
        ),
    )

    assert dlg.protocol_presentation_rate_edit.text() == "6"
    assert dlg.protocol_oddball_every_n_edit.text() == "5"
    assert dlg.protocol_expected_cycles_edit.text() == ""
    assert dlg.protocol_oddball_marker_code_edit.text() == "55"
    assert dlg.protocol_marker_code_help.isHidden()
    assert "Default: 55." in dlg.protocol_oddball_marker_code_edit.toolTip()

    dlg._save()
    assert not warnings
    dlg.tabs.setCurrentIndex(dlg._protocol_tab_index)
    dlg._save()
    assert not dlg.settings_validation_status.isHidden()
    assert dlg.tabs.currentIndex() == dlg._protocol_tab_index
    assert dlg.protocol_expected_cycles_edit.property("invalid")
    assert "frequency_protocol" not in json.loads(
        (project_root / "project.json").read_text(encoding="utf-8")
    )

    dlg.protocol_expected_cycles_edit.setText("144")
    dlg._save()
    reloaded = Project.load(project_root)
    assert reloaded.frequency_protocol.is_ready
    assert reloaded.frequency_protocol.expected_analyzed_oddball_cycles == 144


def test_protocol_tab_direct_rate_updates_implied_recurrence(
    tmp_path,
    qtbot,
):
    project = _prep_project(tmp_path)
    manager = SettingsManager(str(tmp_path / "settings.ini"))
    QApplication.instance() or QApplication([])
    dlg = SettingsDialog(manager, project=project)
    qtbot.addWidget(dlg)

    direct_index = dlg.protocol_oddball_mode_combo.findData(
        "oddball_rate_hz"
    )
    dlg.protocol_oddball_mode_combo.setCurrentIndex(direct_index)
    dlg.protocol_direct_oddball_rate_edit.setText("2")

    assert dlg.protocol_oddball_every_n_edit.text() == "3"
    assert dlg.protocol_resolved_oddball_rate_edit.text() == "2 Hz"
    assert dlg.protocol_derived_duration_edit.text() == "72 seconds"

    dlg._save()
    reloaded = Project.load(project.project_root)
    assert reloaded.frequency_protocol.oddball_input_mode == "oddball_rate_hz"
    assert reloaded.frequency_protocol.oddball_every_n == 3
    assert str(reloaded.frequency_protocol.entered_oddball_rate_hz) == "2"


def test_protocol_tab_duration_entry_and_processing_grid_are_saved(tmp_path, qtbot):
    project = _prep_project(tmp_path)
    project.update_frequency_protocol(FrequencyProtocol.from_recurrence("6", 5))
    project.save()
    manager = SettingsManager(str(tmp_path / "settings.ini"))
    dialog = SettingsDialog(manager, project=project)
    qtbot.addWidget(dialog)

    assert dialog.protocol_analysis_window_mode_combo.currentData() == "manual_duration"
    assert dialog.protocol_expected_cycles_edit.isHidden()
    assert not dialog.protocol_requested_duration_edit.isHidden()
    dialog.protocol_requested_duration_edit.setText("121")
    assert dialog.protocol_derived_duration_edit.text() == "120 seconds"
    dialog.preproc_edits[2].setText("300")
    assert dialog.protocol_expected_cycles_edit.text() == "145"
    dialog._save()

    reloaded = Project.load(project.project_root)
    assert reloaded.frequency_protocol.expected_analyzed_oddball_cycles == 145
    assert str(reloaded.frequency_protocol.analysis_window.requested_duration_seconds) == "121"
    assert str(reloaded.frequency_protocol.analysis_window.target_sampling_rate_hz) == "300"
    reopened = SettingsDialog(manager, project=reloaded)
    qtbot.addWidget(reopened)
    assert reopened.protocol_analysis_window_mode_combo.currentData() == "manual_duration"
    assert reopened.protocol_requested_duration_edit.text() == "121"
    assert not reopened._protocol_save_requested()


def test_protocol_tab_studio_auto_preserves_policy_until_advanced_override(tmp_path, qtbot):
    from fractions import Fraction
    from Main_App.projects.analysis_window import AnalysisWindow

    project = _prep_project(tmp_path)
    project.update_frequency_protocol(project.frequency_protocol.with_analysis_window(AnalysisWindow(
        mode="studio_planned", maximum_oddball_cycles=145,
        requested_duration_seconds=None, target_sampling_rate_hz=Fraction(256),
    )))
    project.save()
    manager = SettingsManager(str(tmp_path / "settings.ini"))
    dialog = SettingsDialog(manager, project=project)
    qtbot.addWidget(dialog)
    assert dialog.protocol_analysis_window_mode_combo.currentData() == "studio_planned"
    assert dialog.protocol_requested_duration_edit.isHidden()
    assert dialog.protocol_expected_cycles_edit.isHidden()
    assert dialog.protocol_derived_duration_edit.text() == "120 seconds"
    dialog.protocol_oddball_marker_code_edit.setText("77")
    dialog._save()
    assert Project.load(project.project_root).frequency_protocol.analysis_window.mode == "studio_planned"

    advanced = SettingsDialog(manager, project=project)
    qtbot.addWidget(advanced)
    advanced.protocol_analysis_window_mode_combo.setCurrentIndex(
        advanced.protocol_analysis_window_mode_combo.findData("cycles")
    )
    assert not advanced.protocol_expected_cycles_edit.isHidden()
    advanced._save()
    reloaded = Project.load(project.project_root)
    assert reloaded.frequency_protocol.expected_analyzed_oddball_cycles == 144
    assert reloaded.frequency_protocol.analysis_window is None


def test_dialog_loads_saves_app_line_noise_settings_without_project(tmp_path, qtbot):
    QApplication.instance() or QApplication([])
    manager = SettingsManager(str(tmp_path / "settings.ini"))

    dlg = SettingsDialog(manager)
    qtbot.addWidget(dlg)
    assert dlg.line_noise_filter_enabled_check.isChecked() is True
    assert dlg.line_noise_frequency_combo.currentData() == 60
    assert dlg.electrode_montage_combo.currentData() == "biosemi64"
    assert dlg.electrode_montage_combo.isEnabled() is False
    assert (
        dlg.electrode_mapping_profile_combo.currentData() == "anatomical_labels"
    )
    assert dlg.electrode_mapping_profile_combo.isEnabled() is False

    dlg.line_noise_frequency_combo.setCurrentIndex(
        dlg.line_noise_frequency_combo.findData(50)
    )
    dlg.line_noise_filter_enabled_check.setChecked(False)
    dlg._save()

    reloaded_manager = SettingsManager(str(tmp_path / "settings.ini"))
    assert (
        reloaded_manager.get("preprocessing", "line_noise_filter_enabled")
        == "False"
    )
    assert reloaded_manager.get("preprocessing", "line_noise_frequency_hz") == "50"

    dlg2 = SettingsDialog(reloaded_manager)
    qtbot.addWidget(dlg2)
    assert dlg2.line_noise_filter_enabled_check.isChecked() is False
    assert dlg2.line_noise_frequency_combo.currentData() == 50
    assert dlg2.line_noise_frequency_combo.isEnabled() is False


@pytest.mark.parametrize("with_project", [False, True])
def test_settings_dialog_beta_tools_save_prompts_for_restart(
    tmp_path, qtbot, monkeypatch, with_project,
):
    from Main_App.settings.settings_manager import SettingsManager

    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    manager = SettingsManager(str(tmp_path / "settings.ini"))
    monkeypatch.setattr("Main_App.gui.main_window.SettingsManager", lambda: manager)
    project = _prep_project(tmp_path) if with_project else None

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    if project is not None:
        win.loadProject(project)
    win.settings.set_beta_tools_enabled(False)
    win.settings.save()

    info_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, title, message, *_args, **_kwargs: info_calls.append((title, message)),
    )

    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    assert dlg.beta_tools_check.isChecked() is False

    dlg.beta_tools_check.setChecked(True)
    dlg.findChild(QPushButton, "settings_footer_save").click()

    expected_message = "Please close and reopen FPVS Toolbox for your changes to take effect."
    assert ("Tool Visibility Updated", expected_message) in info_calls, (
        dlg.settings_validation_status.label.text(), dlg.roi_editor.status.label.text()
    )
    assert win.settings.beta_tools_enabled() is True

    dlg2 = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg2)
    assert dlg2.beta_tools_check.isChecked() is True

    dlg2.beta_tools_check.setChecked(False)
    dlg2._save()

    assert info_calls.count(("Tool Visibility Updated", expected_message)) == 2
    assert win.settings.beta_tools_enabled() is False


@pytest.mark.parametrize("with_project", [False, True])
def test_experimental_cancel_discards_beta_and_review_drafts_before_reopen(
    tmp_path, qtbot, monkeypatch, with_project,
):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    project = _prep_project(tmp_path) if with_project else None
    if project is not None:
        win.loadProject(project)
    win.settings.set_beta_tools_enabled(False)
    win.settings.save()

    win.open_settings_window()
    page = win._settings_page
    assert (page.project is not None) is with_project
    page.tabs.setCurrentIndex(page._experimental_tab_index)
    beta_tab_index = next(
        index for index in range(page.experimental_tabs.count())
        if page.experimental_tabs.tabText(index) == "Beta Tools"
    )
    page.experimental_tabs.setCurrentIndex(beta_tab_index)
    assert page.experimental_tabs.currentWidget().isAncestorOf(page.beta_tools_check)
    assert page.beta_tools_check.isEnabled()
    assert page.raw_spectral_screening_enabled_check.isEnabled() is with_project
    review_preference = page.kurtosis_review_auto_interpolate_extreme_check
    assert review_preference.isEnabled() is with_project
    assert review_preference.isChecked()
    if with_project:
        review_preference.setChecked(False)
        page.raw_signal_screening_enabled_check.setChecked(False)
        page.stats_dv_screening_enabled_check.setChecked(False)
    page.beta_tools_check.setChecked(True)
    assert page.has_unsaved_changes()
    page.findChild(QPushButton, "settings_footer_cancel").click()

    assert win._settings_page is None
    assert not win.settings.beta_tools_enabled()
    win.open_settings_window()
    reopened = win._settings_page
    assert reopened is not page
    assert not reopened.beta_tools_check.isChecked()
    assert reopened.kurtosis_review_auto_interpolate_extreme_check.isChecked()
    assert reopened.raw_signal_screening_enabled_check.isChecked() is with_project
    assert reopened.stats_dv_screening_enabled_check.isChecked() is with_project
    assert not reopened.has_unsaved_changes()
    if project is not None:
        reloaded = Project.load(project.project_root)
        assert reloaded.experimental_qc_settings.kurtosis_review_auto_interpolate_extreme is True


def test_settings_dialog_uses_shared_component_layer(tmp_path, qtbot, monkeypatch):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)

    win.settings.set_roi_pairs(_DEFAULT_ROI_PAIRS)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)

    section_cards = dlg.findChildren(SectionCard)
    cards = {card.header.title_label.text(): card for card in section_cards}
    assert "Preprocessing Parameters" in cards
    assert "Rates and analysis window" in cards
    assert "Harmonic Selection and Summation" in cards
    assert "Processing QC" not in cards
    assert "Removed electrodes" in cards
    assert "Screening and repair" in cards
    assert "Tool Visibility" not in cards
    assert "Quick Add" not in cards
    assert "Regions of Interest" not in cards
    assert [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == [
        "Processing",
        "Protocol",
        "Harmonics",
        "ROIs",
        "Quality Control",
        "Experimental",
        "Application",
        "Diagnostics",
    ]
    assert "General" not in [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
    assert "Oddball" not in [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
    assert dlg.group_preproc is cards["Preprocessing Parameters"]
    assert cards["Preprocessing Parameters"].isAncestorOf(
        dlg.line_noise_filter_enabled_check
    )
    assert cards["Preprocessing Parameters"].isAncestorOf(
        dlg.line_noise_frequency_combo
    )
    processing_grid = dlg.group_preproc.content_layout
    hardware_row = processing_grid.getItemPosition(processing_grid.indexOf(dlg.hardware_platform_combo))[0]
    mapping_row = processing_grid.getItemPosition(processing_grid.indexOf(dlg.electrode_mapping_profile_combo))[0]
    reference_row = processing_grid.getItemPosition(processing_grid.indexOf(dlg._preproc_field_containers[4]))[0]
    filter_row = processing_grid.getItemPosition(processing_grid.indexOf(dlg._preproc_field_containers[0]))[0]
    assert hardware_row < mapping_row < reference_row < filter_row
    assert dlg.line_noise_filter_enabled_check.text() == "Remove mains line noise"
    assert dlg.line_noise_filter_enabled_check.isChecked() is True
    assert dlg.line_noise_frequency_combo.currentData() == 60
    assert dlg.line_noise_frequency_combo.itemData(0) == 60
    assert dlg.line_noise_frequency_combo.itemData(1) == 50
    assert "0.5 Hz" in dlg.line_noise_filter_enabled_check.toolTip()
    assert "first two harmonics" in dlg.line_noise_frequency_combo.toolTip()
    dlg.line_noise_frequency_combo.setCurrentIndex(
        dlg.line_noise_frequency_combo.findData(50)
    )
    dlg.line_noise_filter_enabled_check.setChecked(False)
    assert dlg.line_noise_frequency_combo.isEnabled() is False
    assert dlg.line_noise_frequency_combo.currentData() == 50
    dlg.line_noise_filter_enabled_check.setChecked(True)
    assert dlg.line_noise_frequency_combo.isEnabled() is True
    assert dlg.line_noise_frequency_combo.currentData() == 50
    harmonic_card = cards["Harmonic Selection and Summation"]
    assert harmonic_card.isAncestorOf(dlg.harmonic_summation_method_combo)
    assert harmonic_card.isAncestorOf(dlg.harmonic_electrode_scope_combo)
    assert harmonic_card.isAncestorOf(dlg.fixed_harmonic_freqs_edit)
    assert harmonic_card.isAncestorOf(dlg.recalculate_harmonics_button)
    assert harmonic_card.isAncestorOf(dlg.harmonic_recalculation_status)
    assert harmonic_card.isAncestorOf(dlg.fixed_harmonic_warning)
    assert dlg.fixed_harmonic_warning.isHidden() is False
    assert dlg.recalculate_harmonics_button.text() == "Recalculate Harmonics"
    assert dlg.recalculate_harmonics_button.isEnabled() is True
    assert dlg.findChild(ActionRow, "settings_harmonic_selection_actions") is not None
    assert dlg.harmonic_summation_method_combo.itemText(0) == (
        "Stop after two consecutive failures (recommended)"
    )
    assert dlg.harmonic_summation_method_combo.itemText(1) == (
        "Fixed / preregistered harmonic domain"
    )
    assert dlg.harmonic_summation_method_combo.itemText(2) == (
        "Significant harmonics only (exploratory)"
    )
    assert dlg.harmonic_summation_method_combo.itemText(3) == "Legacy Toolbox selection"
    assert dlg.harmonic_summation_method_combo.currentData() == "legacy_fpvs_toolbox"
    scope_combo = dlg.harmonic_electrode_scope_combo
    legacy_scope = scope_combo.model().item(scope_combo.findData("union_roi_electrodes"))
    assert legacy_scope.isEnabled()
    assert scope_combo.currentData() == "union_roi_electrodes"
    dlg.harmonic_summation_method_combo.setCurrentIndex(0)
    assert not legacy_scope.isEnabled()
    assert scope_combo.currentData() == "all_scalp_electrodes"
    assert dlg.fixed_harmonic_warning.isHidden()
    assert dlg.harmonic_selection_electrodes_edit.isHidden()
    dlg.harmonic_summation_method_combo.setCurrentIndex(3)
    assert legacy_scope.isEnabled()
    assert dlg.fixed_harmonic_freqs_edit.isEnabled() is False
    fixed_list_index = dlg.harmonic_summation_method_combo.findData(
        "fixed_preregistered_domain"
    )
    dlg.harmonic_summation_method_combo.setCurrentIndex(fixed_list_index)
    assert dlg.fixed_harmonic_freqs_edit.isEnabled() is True
    assert not dlg.fixed_harmonic_freqs_edit.isHidden()
    assert dlg.fixed_harmonic_upper_index_edit.isHidden()
    assert dlg.fixed_harmonic_input_mode_combo.isEnabled() is True
    assert dlg.harmonic_electrode_scope_combo.isEnabled() is False
    assert dlg.findChild(QWidget, "settings_fixed_harmonics_exclude_base") is None
    assert "Frequencies overlapping the base rate are excluded." in dlg.fixed_harmonic_warning.label.text()
    assert dlg.fixed_harmonic_warning.isHidden() is False
    upper_index_mode = dlg.fixed_harmonic_input_mode_combo.findData(
        "upper_harmonic_index"
    )
    dlg.fixed_harmonic_input_mode_combo.setCurrentIndex(upper_index_mode)
    assert dlg.fixed_harmonic_freqs_edit.isEnabled() is False
    assert dlg.fixed_harmonic_freqs_edit.isHidden()
    assert dlg.fixed_harmonic_upper_index_edit.isEnabled() is True
    assert dlg.fixed_harmonic_upper_frequency_edit.isEnabled() is False
    detector_card = cards["Removed electrodes"]
    summed_bca_card = cards["Screening and repair"]
    assert detector_card.isAncestorOf(dlg.auto_detect_removed_electrodes_check)
    assert detector_card.isAncestorOf(dlg.removed_electrode_detection_mode_combo)
    assert detector_card.isAncestorOf(dlg.removed_electrode_detection_info_button)
    assert detector_card.isAncestorOf(dlg.manual_removed_electrodes_enabled_check)
    assert detector_card.isAncestorOf(dlg.manual_removed_electrodes_button)
    assert dlg.auto_detect_removed_electrodes_check.isChecked() is True
    assert dlg.removed_electrode_detection_mode_combo.currentData() == "auto"
    assert dlg.removed_electrode_detection_mode_combo.itemText(0) == (
        "Off (recommended)"
    )
    assert dlg.removed_electrode_detection_mode_combo.itemText(1) == "On"
    assert dlg.removed_electrode_detection_mode_combo.count() == 2
    assert dlg.manual_removed_electrodes_enabled_check.isChecked() is False
    assert dlg.manual_removed_electrodes_button.isEnabled() is True
    assert dlg.summed_bca_explanation_label.text() == SUMMED_BCA_SCREENING_BRIEF_TEXT
    assert dlg.summed_bca_screening_enabled_check.isChecked() is True
    assert len(dlg.summed_bca_threshold_edits) == 5
    assert all(
        summed_bca_card.isAncestorOf(edit)
        for edit in dlg.summed_bca_threshold_edits.values()
    )
    info_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, title, message, *_args, **_kwargs: info_calls.append((title, message)),
    )
    dlg.removed_electrode_detection_info_button.click()
    assert info_calls == [
        (
            "Removed-electrode detection",
            "Suggests electrodes that may have been unplugged during recording. "
            "Developed with one lab's BioSemi ActiveTwo 64 data, it still needs "
            "independent validation. Review its suggestions before accepting repairs. "
            "Saved manual electrode lists work separately.",
        )
    ]
    assert dlg.beta_tools_check.text() == "Enable Beta Tools"
    assert dlg.beta_tools_check.isChecked() is False
    assert cards["Rates and analysis window"].isAncestorOf(dlg.oddball_freq_edit)
    assert dlg.oddball_freq_edit.text() == "1.2 Hz (exactly 6/5 Hz)"
    assert dlg.oddball_freq_edit.isReadOnly()
    assert dlg.protocol_derived_duration_edit.text() == "120 seconds"
    assert dlg.protocol_oddball_marker_code_edit.text() == "55"
    assert dlg.roi_editor.sizePolicy().verticalPolicy() == QSizePolicy.Expanding
    roi_splitter = dlg.roi_editor.findChild(QSplitter, "settings_rois_splitter")
    assert roi_splitter is dlg.roi_editor.splitter
    assert roi_splitter.orientation() == Qt.Orientation.Horizontal
    assert roi_splitter.childrenCollapsible() is False
    assert roi_splitter.indexOf(dlg.roi_editor.map_pane) == 0
    assert roi_splitter.indexOf(dlg.roi_editor.roi_pane) == 1
    assert dlg.roi_editor.map_pane.isAncestorOf(dlg.roi_editor.map_widget)
    assert dlg.roi_editor.roi_pane.isAncestorOf(dlg.roi_editor.roi_list)
    assert dlg.roi_editor.roi_list.objectName() == "settings_rois_list"
    map_buttons = dlg.roi_editor.map_widget.findChildren(QToolButton)
    assert len(map_buttons) == 64
    assert len(dlg.roi_editor.map_widget.electrode_buttons) == 64
    roi_line_edits = dlg.roi_editor.findChildren(QLineEdit)
    assert roi_line_edits == [dlg.roi_editor.name_edit]
    assert dlg.roi_editor.name_edit.objectName() == "settings_rois_name"
    assert dlg.btn_changeRoot.property("secondary") is True
    preproc_tab = dlg.tabs.widget(dlg._preproc_tab_index)
    harmonics_tab_index = next(
        i for i in range(dlg.tabs.count()) if dlg.tabs.tabText(i) == "Harmonics"
    )
    protocol_tab_index = next(
        i for i in range(dlg.tabs.count()) if dlg.tabs.tabText(i) == "Protocol"
    )
    rois_tab_index = next(
        i for i in range(dlg.tabs.count()) if dlg.tabs.tabText(i) == "ROIs"
    )
    application_tab_index = next(
        i for i in range(dlg.tabs.count()) if dlg.tabs.tabText(i) == "Application"
    )
    quality_control_tab_index = next(
        i for i in range(dlg.tabs.count()) if dlg.tabs.tabText(i) == "Quality Control"
    )
    experimental_tab_index = next(
        i for i in range(dlg.tabs.count()) if dlg.tabs.tabText(i) == "Experimental"
    )
    harmonics_tab = dlg.tabs.widget(harmonics_tab_index)
    protocol_tab = dlg.tabs.widget(protocol_tab_index)
    rois_tab = dlg.tabs.widget(rois_tab_index)
    application_tab = dlg.tabs.widget(application_tab_index)
    quality_control_tab = dlg.tabs.widget(quality_control_tab_index)
    experimental_tab = dlg.tabs.widget(experimental_tab_index)
    assert not preproc_tab.isAncestorOf(cards["Harmonic Selection and Summation"])
    assert not preproc_tab.isAncestorOf(dlg.experimental_ram_preload_check)
    assert protocol_tab.isAncestorOf(cards["Rates and analysis window"])
    assert protocol_tab.objectName() == "settings_protocol_tab"
    assert harmonics_tab.isAncestorOf(cards["Harmonic Selection and Summation"])
    assert harmonics_tab.objectName() == "settings_harmonics_tab"
    assert not application_tab.findChildren(SectionCard)
    assert [
        heading.text() for heading in application_tab.findChildren(SubsectionHeaderLabel)
    ] == ["Projects and cache"]
    maintenance_actions = application_tab.findChild(
        ActionRow, "settings_application_maintenance_actions"
    )
    assert maintenance_actions is not None
    assert maintenance_actions.isAncestorOf(dlg.btn_changeRoot)
    assert maintenance_actions.isAncestorOf(dlg.clear_toolbox_cache_button)
    assert all(application_tab.isAncestorOf(control) for control in (
        dlg.appearance_mode_combo, dlg.alpha_edit, dlg.debug_check,
    ))
    assert not application_tab.isAncestorOf(dlg.beta_tools_check)
    assert any(
        label.text() == "Screening alpha" and label.buddy() is dlg.alpha_edit
        for label in application_tab.findChildren(QLabel)
    )
    assert dlg.debug_check.text() == "Enable debug logging"
    assert dlg.debug_check.accessibleName() == dlg.debug_check.text()
    assert quality_control_tab.isAncestorOf(dlg.dataset_exclusions_button)
    assert not quality_control_tab.findChildren(SectionCard)
    assert quality_control_tab.findChild(QLabel, "settings_frequency_domain_qc_thresholds") is None
    assert experimental_tab.isAncestorOf(detector_card)
    assert experimental_tab.isAncestorOf(summed_bca_card)
    assert experimental_tab.isAncestorOf(dlg.experimental_ram_preload_check)
    assert experimental_tab.isAncestorOf(dlg.beta_tools_check)
    assert experimental_tab.objectName() == "settings_experimental_tab"
    assert rois_tab.isAncestorOf(dlg.roi_editor)
    assert rois_tab.findChild(SectionCard, "settings_rois_card") is None
    footer = dlg.findChild(QWidget, "settings_footer")
    assert footer is not None
    assert not dlg.tabs.isAncestorOf(footer)
    assert footer.findChild(ActionRow, "settings_footer_actions") is not None
    assert [button.text() for button in footer.findChildren(QPushButton)] == ["Save", "Cancel"]
    assert set(dlg._settings_footer_buttons) == {
        dlg.findChild(QPushButton, "settings_footer_save"),
        dlg.findChild(QPushButton, "settings_footer_cancel"),
        dlg.btn_changeRoot,
    }
    assert not dlg.tabs.tabBar().drawBase()
    assert not dlg.experimental_tabs.tabBar().drawBase()
    assert rois_tab.findChild(QWidget, "settings_rois_toolbar") is None
    assert dlg.roi_editor.current_montage() == ROI_MONTAGE_BIOSEMI64
    assert dlg.roi_editor.montage_label.text() == (
        "Montage: BioSemi 64 — ROI presets are shared across projects."
    )
    assert [entry.name for entry in dlg.roi_editor.entries[:3]] == [
        "LOT",
        "ROT",
        "Central",
    ]
    assert all(entry.is_default for entry in dlg.roi_editor.entries[:3])
    assert dlg.roi_editor.findChild(QWidget, "settings_rois_add_preset") is None
    assert dlg.roi_editor.findChild(QWidget, "settings_rois_save_custom_presets") is None
    roi_labels = {
        label.text()
        for label in dlg.roi_editor.findChildren(QLabel)
        if label.text()
    }
    assert "Regions of interest" in roi_labels
    assert "Interactive scalp map" not in roi_labels
    assert "Edit active ROI" not in roi_labels
    assert not any("visible map position" in text for text in roi_labels)

    panel = settings_panel.SettingsPanel(controller=SimpleNamespace(save_settings=lambda _values: None))
    qtbot.addWidget(panel)
    actions = panel.findChild(ActionRow, "settings_panel_actions")
    assert actions is not None
    assert actions.row_layout.indexOf(panel.ok_btn) >= 0
    assert actions.row_layout.indexOf(panel.cancel_btn) >= 0


_COMMON_SETTINGS_VIEWPORT = (1156, 725)


@pytest.fixture
def experimental_settings_page(tmp_path, qtbot, request):
    project = _prep_project(tmp_path)
    manifest_path = project.project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for key in REMOVED_ELECTRODE_DETECTION_CHOICE_CANONICAL_KEYS:
        manifest["preprocessing"].pop(key, None)
    host_size = getattr(request, "param", _COMMON_SETTINGS_VIEWPORT)
    if hasattr(request, "param"):
        manifest["event_map"] = {
            f"Condition {index:02d}": 100 + index for index in range(1, 61)
        }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    project = Project.load(project.project_root)

    app = QApplication.instance() or QApplication([])
    # pytest-qt queues widget deletion; flush it before restyling the application.
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    previous_stylesheet = app.styleSheet()
    previous_font = app.font()
    previous_palette = app.palette()
    previous_style = app.style().objectName()
    host = QWidget()
    qtbot.addWidget(host)
    try:
        apply_fpvs_theme(app)
        # The default represents the Settings area inside the 1200 x 800 shell.
        # A fixed host prevents a large minimum size from hiding overflow by
        # silently enlarging the test window.
        host.setFixedSize(*host_size)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        manager = SettingsManager(str(tmp_path / "settings.ini"))
        page = settings_panel.EmbeddedSettingsPage(manager, host, project)
        layout.addWidget(page)
        page.tabs.setCurrentIndex(page._experimental_tab_index)
        host.show()
        qtbot.waitExposed(host)
        yield page
    finally:
        host.close()
        host.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.setStyle(previous_style)
        app.setFont(previous_font)
        app.setPalette(previous_palette)
        app.setStyleSheet(previous_stylesheet)


def _assert_settings_widget_unclipped(widget, host):
    name = widget.objectName() or type(widget).__name__
    assert widget.isVisibleTo(host), name
    minimum_height = widget.minimumSizeHint().height()
    icon_only = isinstance(widget, QAbstractButton) and widget.property("iconButton") and not widget.text()
    if icon_only:
        minimum_height = widget.iconSize().height() + 4
    if isinstance(widget, QLabel) and widget.wordWrap():
        minimum_height = max(minimum_height, widget.heightForWidth(widget.width()))
    assert widget.height() >= minimum_height, name
    if isinstance(widget, (QLineEdit, QComboBox, QAbstractButton)):
        minimum_width = widget.iconSize().width() + 4 if icon_only else widget.minimumSizeHint().width()
        assert widget.width() >= minimum_width, name
    if isinstance(widget, QLabel) and not widget.wordWrap():
        assert widget.width() >= widget.minimumSizeHint().width(), name
    ancestor = widget.parentWidget()
    while ancestor is not None:
        bounds = QRect(widget.mapTo(ancestor, QPoint(0, 0)), widget.size())
        assert ancestor.rect().contains(bounds), (name, ancestor.objectName())
        if ancestor is host:
            break
        ancestor = ancestor.parentWidget()


def test_harmonic_method_help_opens_current_profile_without_changing_drafts(
    experimental_settings_page, qtbot, monkeypatch,
):
    page = experimental_settings_page
    page.tabs.setCurrentIndex(page._harmonic_tab_index)
    QApplication.processEvents()
    combo = page.harmonic_summation_method_combo
    button = page.harmonic_method_info_button
    assert button.objectName() == "settings_harmonic_method_info"
    assert button.accessibleName() and button.toolTip()
    _assert_settings_widget_unclipped(combo, page.parentWidget())
    _assert_settings_widget_unclipped(button, page.parentWidget())

    profiles = (
        settings_panel.HARMONIC_PROFILE_LEGACY_ID,
        settings_panel.HARMONIC_PROFILE_TWO_CONSECUTIVE_FAILURES_ID,
        settings_panel.HARMONIC_PROFILE_FIXED_ID,
        settings_panel.HARMONIC_PROFILE_SIGNIFICANT_ONLY_ID,
    )
    assert set(settings_panel.HARMONIC_METHOD_INFO) == set(profiles)
    assert len({content.key for content in settings_panel.HARMONIC_METHOD_INFO.values()}) == 4
    manifest_before = copy.deepcopy(page.project.manifest)
    disk_before = page.project.manifest_path.read_bytes()
    preferences_before = {section: dict(page.manager.config[section]) for section in page.manager.config}
    baseline_before = copy.deepcopy(page._draft_tracker.baseline)
    page.fixed_harmonic_freqs_edit.setText("1.2, 2.4, 4.8")
    opened = []
    modal_calls = []
    original_show_tool_info = settings_panel.show_tool_info

    def fail_save(*_args, **_kwargs):
        pytest.fail("Opening harmonic method help must not save settings")

    def show_info(parent, content):
        opened.append((parent, content))
        return original_show_tool_info(parent, content)

    def inspect_modal(dialog):
        # Exercise the real shared dialog without entering a blocking modal loop.
        qtbot.addWidget(dialog)
        modal_calls.append(dialog)
        content = opened[-1][1]
        assert dialog.parentWidget() is page
        assert dialog.windowTitle() == content.title
        assert dialog.objectName() == f"{content.key}_tool_info_dialog"
        assert dialog.browser.toPlainText().strip()
        assert dialog.browser.openExternalLinks()
        links = set(re.findall(r'href="([^"]+)"', dialog.browser.toHtml()))
        if combo.currentData() != settings_panel.HARMONIC_PROFILE_LEGACY_ID:
            assert links, content.key
        assert all(link.startswith("https://") for link in links)
        assert (dialog.minimumWidth(), dialog.minimumHeight()) == (460, 360)
        buttons = dialog.findChild(QDialogButtonBox)
        close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        dialog.show()
        qtbot.waitExposed(dialog)
        for width, height in ((620, 520), (460, 360), (620, 520)):
            dialog.resize(width, height)
            QApplication.processEvents()
            assert (dialog.width(), dialog.height()) == (width, height)
            _assert_settings_widget_unclipped(dialog.browser, dialog)
            _assert_settings_widget_unclipped(close_button, dialog)
            assert not dialog.browser.geometry().intersects(buttons.geometry())
            assert dialog.browser.horizontalScrollBar().maximum() == 0
        qtbot.mouseClick(close_button, Qt.LeftButton)
        assert not dialog.isVisible()
        return dialog.result()

    monkeypatch.setattr(page.project, "save", fail_save)
    monkeypatch.setattr(page.manager, "save", fail_save)
    monkeypatch.setattr(settings_panel, "show_tool_info", show_info)
    monkeypatch.setattr(ToolInfoDialog, "exec", inspect_modal)
    # Reopening an earlier profile catches help bound to a stale selection.
    for profile in (*profiles, profiles[1]):
        combo.setCurrentIndex(combo.findData(profile))
        draft_before = page._draft_tracker.snapshot()
        assert page.has_unsaved_changes()
        qtbot.mouseClick(button, Qt.LeftButton)
        assert opened[-1] == (page, settings_panel.HARMONIC_METHOD_INFO[profile])
        assert page._draft_tracker.snapshot() == draft_before
        assert page._draft_tracker.baseline == baseline_before
        assert page.has_unsaved_changes()
        assert page.project.manifest == manifest_before
        assert {section: dict(page.manager.config[section]) for section in page.manager.config} == preferences_before
    assert len(opened) == len(modal_calls) == 5
    assert page.project.manifest_path.read_bytes() == disk_before


def test_experimental_sections_fit_embedded_workspace(experimental_settings_page, qtbot):
    page = experimental_settings_page
    host = page.parentWidget()
    sections = page.experimental_tabs
    assert [sections.tabText(index) for index in range(sections.count())] == [
        "Preprocessing QC",
        "Post-processing QC",
        "Performance",
        "Beta Tools",
    ]
    pre_sections = page.preprocessing_qc_tabs
    assert [pre_sections.tabText(index) for index in range(pre_sections.count())] == [
        "Signals", "Electrodes", "Raw-Spectral Review",
    ]
    post_sections = page.postprocessing_qc_tabs
    assert [post_sections.tabText(index) for index in range(post_sections.count())] == [
        "Results", "Summed-BCA Screening",
    ]

    expected_controls = (
        (0, 0, (
            page.raw_signal_screening_enabled_check,
            page.kurtosis_screening_enabled_check,
            page.kurtosis_auto_interpolate_all_check,
            page.kurtosis_review_auto_interpolate_extreme_check,
        )),
        (0, 1, (
            page.removed_electrode_detection_mode_combo,
            page.removed_electrode_detection_info_button,
            page.manual_removed_electrodes_enabled_check,
            page.manual_removed_electrodes_button,
            page.removed_electrode_detection_status,
        )),
        (0, 2, (
            page.raw_spectral_screening_enabled_check,
            page.raw_spectral_advanced_toggle,
            *page.raw_spectral_advanced_value_labels.values(),
        )),
        (1, 0, (
            page.interpolation_burden_review_enabled_check,
            page.snr_spectral_screening_enabled_check,
            page.stats_dv_screening_enabled_check,
        )),
        (1, 1, (
            page.summed_bca_screening_enabled_check,
            page.condition_specific_interpolation_enabled_check,
            *page.summed_bca_threshold_edits.values(),
        )),
        (2, None, (page.experimental_ram_preload_check,)),
        (3, None, (page.beta_tools_check,)),
    )
    assert page.removed_electrode_detection_mode_combo.currentData() is None
    assert len(page.raw_spectral_advanced_value_labels) == 8
    assert len(page.summed_bca_threshold_edits) == 5

    for index, (stage, substage, controls) in enumerate(expected_controls):
        sections.setCurrentIndex(stage)
        substages = pre_sections if stage == 0 else post_sections
        if substage is not None:
            substages.setCurrentIndex(substage)
        section = substages.currentWidget() if substage is not None else sections.currentWidget()
        qtbot.waitUntil(lambda: section.isVisibleTo(host))
        if substage == 2:
            assert page.raw_spectral_advanced_values.isHidden()
            qtbot.mouseClick(page.raw_spectral_advanced_toggle, Qt.LeftButton)
            qtbot.waitUntil(page.raw_spectral_advanced_values.isVisible)
        QApplication.processEvents()
        for control in controls:
            assert section.isAncestorOf(control)
            _assert_settings_widget_unclipped(control, host)
        for widget in section.findChildren(QWidget):
            if widget.isVisibleTo(host) and isinstance(
                widget, (QLabel, QLineEdit, QComboBox, QAbstractButton)
            ):
                _assert_settings_widget_unclipped(widget, host)

        footer = page.findChild(QWidget, "settings_footer")
        assert footer is not None
        buttons = {button.text(): button for button in footer.findChildren(QPushButton)}
        assert set(buttons) == {"Save", "Cancel"}
        for button in buttons.values():
            _assert_settings_widget_unclipped(button, host)
        capture_ux(host, f"settings-experimental-section-{index}")


@pytest.mark.parametrize(
    "experimental_settings_page",
    [_COMMON_SETTINGS_VIEWPORT, (1640, 900), (1768, 972), (2280, 1260)],
    indirect=True,
    ids=["supported-workspace", "1080p-logical", "1440p-at-125-percent-logical", "4k-at-150-percent-logical"],
)
def test_protocol_sections_fit_scaled_workspaces_with_marker_tables(experimental_settings_page, qtbot):
    """Exercise available logical space; actual monitor DPI is a visible smoke check."""
    page = experimental_settings_page
    host = page.parentWidget()
    page.tabs.setCurrentIndex(page._protocol_tab_index)
    sections = page.protocol_tabs
    assert sections.objectName() == "settings_protocol_sections"
    assert [sections.tabText(index) for index in range(sections.count())] == [
        "Timing", "Trigger markers",
    ]
    protocol_page = page.tabs.currentWidget()
    assert [scroll.objectName() for scroll in protocol_page.findChildren(QScrollArea)] == [
        "settings_category_scroll",
    ]
    table = page.protocol_condition_markers_table
    assert table.rowCount() == 60
    assert sections.widget(0).isAncestorOf(page.protocol_resolved_oddball_rate_edit)
    assert sections.widget(0).isAncestorOf(page.protocol_derived_duration_edit)
    assert sections.widget(1).isAncestorOf(table)
    assert not sections.isAncestorOf(page.protocol_status)
    for field in (
        page.protocol_presentation_rate_edit,
        page.protocol_oddball_mode_combo,
        page.protocol_expected_cycles_edit,
        page.protocol_derived_duration_edit,
    ):
        assert page._protocol_form.labelForField(field).buddy() is field
    footer = page.findChild(QWidget, "settings_footer")

    def check_current_page():
        QApplication.processEvents()
        assert host.size() == host.minimumSize() == host.maximumSize()
        _assert_settings_widget_unclipped(page.protocol_status, host)
        assert page.protocol_status.geometry().bottom() < sections.geometry().top()
        for widget in protocol_page.findChildren(QWidget):
            if widget.isVisibleTo(host) and not table.isAncestorOf(widget) and isinstance(
                widget, (QLabel, QLineEdit, QComboBox, QAbstractButton)
            ):
                _assert_settings_widget_unclipped(widget, host)
        _assert_settings_widget_unclipped(footer, host)
        for button in footer.findChildren(QPushButton):
            _assert_settings_widget_unclipped(button, host)

    for mode in (settings_panel.ANALYSIS_WINDOW_MODE_DURATION, settings_panel.ANALYSIS_WINDOW_MODE_CYCLES):
        sections.setCurrentIndex(0)
        page.protocol_analysis_window_mode_combo.setCurrentIndex(
            page.protocol_analysis_window_mode_combo.findData(mode)
        )
        qtbot.waitUntil(lambda: sections.currentWidget().isVisibleTo(host))
        assert page.protocol_requested_duration_edit.isVisibleTo(host) is (mode == settings_panel.ANALYSIS_WINDOW_MODE_DURATION)
        assert page.protocol_expected_cycles_edit.isVisibleTo(host) is (mode == settings_panel.ANALYSIS_WINDOW_MODE_CYCLES)
        assert page.protocol_resolved_oddball_rate_edit.isVisibleTo(host)
        assert page.protocol_derived_duration_edit.isVisibleTo(host)
        check_current_page()
        assert page.protocol_presentation_rate_edit.width() < page.protocol_analysis_window_mode_combo.width()

    sections.setCurrentIndex(1)
    for condition_markers, recording_markers in ((False, False), (True, False), (True, True), (False, True)):
        page.protocol_condition_markers_check.setChecked(condition_markers)
        page.protocol_recording_markers_check.setChecked(recording_markers)
        check_current_page()
        assert table.isVisibleTo(host) is condition_markers
        assert page.protocol_recording_markers_row.isVisibleTo(host) is recording_markers
        if not condition_markers:
            card = page._protocol_markers_card
            assert card.height() <= card.sizeHint().height()
            continue
        _assert_settings_widget_unclipped(table, host)
        assert table.verticalScrollBar().maximum() > 0
        assert table.horizontalScrollBar().maximum() == 0
        for column in (1, 2):
            assert table.horizontalHeader().sectionSize(column) >= table.horizontalHeader().sectionSizeHint(column)
        table.scrollToBottom()
        QApplication.processEvents()
        assert table.visualItemRect(table.item(59, 2)).intersects(table.viewport().rect())
        table_bounds = QRect(table.mapTo(protocol_page, QPoint()), table.size())
        for control in (page.protocol_recording_markers_check, page.protocol_recording_markers_row):
            if control.isVisibleTo(host):
                control_bounds = QRect(control.mapTo(protocol_page, QPoint()), control.size())
                assert not table_bounds.intersects(control_bounds), control.objectName()
        capture_ux(host, f"settings-protocol-markers-{host.width()}x{host.height()}-{recording_markers}")


@pytest.mark.parametrize("screen_enabled", [False, True])
def test_invalid_experimental_threshold_reveals_its_section(
    experimental_settings_page, qtbot, monkeypatch, screen_enabled,
):
    page = experimental_settings_page
    page.experimental_tabs.setCurrentIndex(0)
    edit = page.summed_bca_threshold_edits["warning_summed_bca_uv"]
    edit.setText("not-a-number")
    page.summed_bca_screening_enabled_check.setChecked(screen_enabled)
    assert edit.isEnabled()
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, title, message: warnings.append((title, message)),
    )

    assert page._validated_experimental_qc_settings() is None

    assert not warnings
    assert not page.settings_validation_status.isHidden()
    assert "warning_summed_bca_uv" in page.settings_validation_status.text()
    assert page.experimental_tabs.currentWidget().isAncestorOf(edit)
    assert edit.isVisibleTo(page)
    qtbot.waitUntil(edit.hasFocus)
    assert edit.selectedText() == "not-a-number"
    edit.setText("12")
    corrected = page._validated_experimental_qc_settings()
    assert corrected.summed_bca_screening.enabled is screen_enabled
    assert corrected.summed_bca_screening.warning_summed_bca_uv == 12


def test_experimental_dependencies_preserve_saved_choices_and_help_is_modal(
    experimental_settings_page, monkeypatch,
):
    page = experimental_settings_page
    page.kurtosis_screening_enabled_check.setChecked(True)
    threshold = page.preproc_edits[3]
    assert threshold.isEnabled()
    threshold.setText("3.5")
    page.kurtosis_auto_interpolate_all_check.setChecked(True)
    page.condition_specific_interpolation_enabled_check.setChecked(True)
    page.kurtosis_screening_enabled_check.setChecked(False)
    page.summed_bca_screening_enabled_check.setChecked(False)

    assert not page.kurtosis_auto_interpolate_all_check.isEnabled()
    assert not page.kurtosis_review_auto_interpolate_extreme_check.isEnabled()
    assert not threshold.isEnabled()
    assert threshold.text() == "3.5"
    assert not page.condition_specific_interpolation_enabled_check.isEnabled()
    assert page.kurtosis_auto_interpolate_all_check.isChecked()
    assert page.condition_specific_interpolation_enabled_check.isChecked()
    assert page.raw_spectral_screening_enabled_check.isEnabled()
    assert page.raw_signal_screening_enabled_check.isEnabled()
    assert page.interpolation_burden_review_enabled_check.isEnabled()

    page.kurtosis_screening_enabled_check.setChecked(True)
    page.summed_bca_screening_enabled_check.setChecked(True)
    assert threshold.isEnabled()
    assert threshold.text() == "3.5"
    assert page.kurtosis_auto_interpolate_all_check.isEnabled()
    assert page.condition_specific_interpolation_enabled_check.isEnabled()
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda _parent, title, text: messages.append((title, text)))
    info_names = (
        "settings_experimental_qc_info", "settings_raw_signal_screening_info",
        "settings_kurtosis_screening_info", "settings_manual_removed_electrodes_info",
        "settings_raw_spectral_screening_info", "settings_summed_bca_screening_info",
        "settings_condition_specific_interpolation_info",
        "settings_interpolation_burden_review_enabled_info",
        "settings_snr_spectral_screening_enabled_info", "settings_stats_dv_screening_enabled_info",
    )
    for name in info_names:
        page.findChild(QAbstractButton, name).click()
    assert len(messages) == len(info_names)
    assert all(len(text.split()) < 70 for _title, text in messages)
    kurtosis_help = dict(messages)["Kurtosis screening and repairs"]
    assert '"Auto interpolate all" repairs every valid flag' in kurtosis_help
    assert "you must still apply decisions" in kurtosis_help


def test_harmonic_setting_change_after_processing_prompts_recalculation(
    tmp_path,
    qtbot,
    monkeypatch,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    # Keep this a harmonic-only edit, independent of migrated local ROI settings.
    win.settings.set_roi_pairs(_DEFAULT_ROI_PAIRS)
    win.settings.save()

    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    monkeypatch.setattr(dlg, "_project_has_processed_outputs", lambda: True)
    started: list[bool] = []
    monkeypatch.setattr(
        dlg,
        "_start_full_fft_grid_review",
        lambda **_kwargs: started.append(True) or True,
    )
    questions: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda _parent, title, message, *_args, **_kwargs: (
            questions.append((title, message)) or QMessageBox.Yes
        ),
    )

    significant_only_index = dlg.harmonic_summation_method_combo.findData(
        "significant_only_exploratory"
    )
    dlg.harmonic_summation_method_combo.setCurrentIndex(significant_only_index)
    dlg._save()

    assert questions and questions[0][0] == "Recalculate Harmonics?"
    assert "already has processed data" in questions[0][1]
    assert started == [True]


def test_selection_derivative_signature_tracks_analysis_and_roi_inputs(
    tmp_path,
    qtbot,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    win.settings.set_roi_pairs(_DEFAULT_ROI_PAIRS)
    win.settings.save()
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    validated = dlg._validated_preproc_payload()
    assert validated is not None
    assert dlg._harmonic_settings_changed(validated) is False

    original_base = dlg.base_freq_edit.text()
    dlg.base_freq_edit.setText("5.88")
    assert dlg._harmonic_settings_changed(validated) is False
    assert dlg._frequency_analysis_changes() == (True, True)
    dlg.base_freq_edit.setText(original_base)
    assert dlg._frequency_analysis_changes() == (False, False)

    assert not hasattr(dlg, "bca_limit_edit")

    roi_pairs = dlg.roi_editor.get_pairs()
    dlg.roi_editor.set_pairs([*roi_pairs, ("Audit ROI", ["OZ"])])
    assert dlg._harmonic_settings_changed(validated) is True
    assert dlg._frequency_analysis_changes() == (True, False)


@pytest.mark.parametrize("rebuild_now", [True, False])
def test_saving_roi_removal_invalidates_qc_and_preserves_deletion(
    tmp_path, qtbot, monkeypatch, rebuild_now,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    retained = [*_DEFAULT_ROI_PAIRS]
    win.settings.set_roi_pairs([*retained, ("Test ROI", ["F8", "T8"])])
    win.settings.save()
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    dlg.roi_editor.set_pairs(retained)
    monkeypatch.setattr(dlg, "_project_has_processed_outputs", lambda: True)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_kw: (
        QMessageBox.Yes if rebuild_now else QMessageBox.No
    ))
    monkeypatch.setattr(QMessageBox, "warning", lambda *_a, **_kw: None)
    resumed = []
    monkeypatch.setattr(
        dlg, "_resume_frequency_domain_post_processing", lambda **_kwargs: resumed.append(True),
    )
    monkeypatch.setattr(dlg, "_start_full_fft_grid_review", lambda **_kw: pytest.fail(
        "ROI edits must rebuild frequency QC before harmonic selection"
    ))

    dlg._save()
    # A later canceled review must not restore an already committed ROI edit.
    dlg._restore_harmonic_settings_after_cancel()

    assert win.settings.get_roi_pairs() == retained
    assert SettingsManager(win.settings.ini_path).get_roi_pairs() == retained
    state = json.loads((project.project_root / "project.json").read_text(encoding="utf-8"))
    assert state["tools"]["frequency_domain_qc"]["downstream_outputs_stale"] is True
    assert resumed == ([True] if rebuild_now else [])


def test_injected_default_rois_are_compared_with_the_raw_saved_signature(
    tmp_path,
    qtbot,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    win.settings.set_roi_pairs([("Custom only", ["O1"])])
    win.settings.save()

    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    validated = dlg._validated_preproc_payload()
    assert validated is not None

    assert win.settings.get_roi_pairs() == [("Custom only", ["O1"])]
    assert dlg.roi_editor.get_pairs() == [
        ("Custom only", ["O1"]),
        *_DEFAULT_ROI_PAIRS,
    ]
    assert dlg._harmonic_settings_changed(validated) is True


def test_settings_save_refreshes_cached_stats_and_plot_roi_consumers(
    tmp_path,
    qtbot,
    monkeypatch,
):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    settings_path = tmp_path / "settings.ini"
    manager = SettingsManager(str(settings_path))
    manager.set_roi_pairs([("Visual ROI", ["O1"])])
    manager.save()
    observed: list[tuple[str, list[tuple[str, list[str]]]]] = []

    win._stats_page = SimpleNamespace(
        refresh_rois=lambda: observed.append(("stats", manager.get_roi_pairs()))
    )
    win._plot_generator_page = SimpleNamespace(
        refresh_rois=lambda committed_manager: observed.append(
            ("plot", committed_manager.get_roi_pairs())
        )
    )
    dlg = SettingsDialog(manager, win)
    qtbot.addWidget(dlg)
    dlg.roi_editor.select_roi(0)
    dlg.roi_editor.name_edit.setText("Visual ROI Edited")
    dlg.roi_editor.map_widget.electrode_buttons["O2"].click()

    assert manager.get_roi_pairs() == [("Visual ROI", ["O1"])]

    save_button = dlg.findChild(QPushButton, "settings_footer_save")
    assert save_button is not None
    save_button.click()

    committed = [
        ("Visual ROI Edited", ["O1", "O2"]),
        *_DEFAULT_ROI_PAIRS,
    ]
    assert manager.get_roi_pairs() == committed
    assert ("stats", committed) in observed
    assert ("plot", committed) in observed

    reloaded_manager = SettingsManager(str(settings_path))
    reloaded = SettingsDialog(reloaded_manager, win)
    qtbot.addWidget(reloaded)
    assert reloaded.roi_editor.get_pairs() == committed


def test_settings_save_does_not_rewrite_dormant_custom_roi_presets(
    tmp_path,
    qtbot,
    monkeypatch,
):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    QApplication.instance() or QApplication([])
    manager = SettingsManager(str(tmp_path / "settings.ini"))
    raw_presets = (
        '[ { "name" : "Archived custom preset", '
        '"electrodes" : ["po8", "PO7"], "legacy" : true } ]'
    )
    manager.set("roi_presets", "custom_10_10", raw_presets)
    manager.save()
    dlg = SettingsDialog(manager)
    qtbot.addWidget(dlg)

    dlg.roi_editor.map_widget.electrode_buttons["O1"].click()
    dlg._save()

    assert manager.get("roi_presets", "custom_10_10", "") == raw_presets
    assert manager.get_custom_roi_presets(ROI_MONTAGE_BIOSEMI64) == [
        ("Archived custom preset", ["PO8", "PO7"]),
    ]


def test_embedded_settings_cancel_discards_roi_draft_before_reopen(
    tmp_path,
    qtbot,
    monkeypatch,
):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.settings.set_roi_pairs([("Committed", ["O1", "O2"])])
    win.settings.save()

    win.open_settings_window()
    canceled_page = win._settings_page
    assert canceled_page is not None
    canceled_page.roi_editor.select_roi(0)
    canceled_page.roi_editor.name_edit.setText("Canceled Draft")
    canceled_page.roi_editor.map_widget.electrode_buttons["Oz"].click()
    assert canceled_page.roi_editor.get_pairs() == [
        ("Canceled Draft", ["O1", "O2", "OZ"]),
        *_DEFAULT_ROI_PAIRS,
    ]
    cancel_button = canceled_page.findChild(
        QPushButton,
        "settings_footer_cancel",
    )
    assert cancel_button is not None
    cancel_button.click()

    assert win._settings_page is None
    assert win.settings.get_roi_pairs() == [("Committed", ["O1", "O2"])]

    win.open_settings_window()
    reloaded_page = win._settings_page
    assert reloaded_page is not None
    assert reloaded_page is not canceled_page
    assert reloaded_page.roi_editor.get_pairs() == [
        ("Committed", ["O1", "O2"]),
        *_DEFAULT_ROI_PAIRS,
    ]


def test_settings_save_blocks_a_partially_defined_visual_roi(
    tmp_path,
    qtbot,
    monkeypatch,
):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    QApplication.instance() or QApplication([])
    manager = SettingsManager(str(tmp_path / "settings.ini"))
    manager.set_roi_pairs([("Committed", ["O1"])])
    manager.save()
    dlg = SettingsDialog(manager)
    qtbot.addWidget(dlg)

    dlg.roi_editor.add_button.click()
    dlg.roi_editor.map_widget.electrode_buttons["Oz"].click()
    assert dlg.roi_editor.validate_draft() is False

    application_index = next(
        index
        for index in range(dlg.tabs.count())
        if dlg.tabs.tabText(index) == "Application"
    )
    dlg.tabs.setCurrentIndex(application_index)
    dlg._save()

    assert manager.get_roi_pairs() == [("Committed", ["O1"])]
    assert dlg.tabs.currentIndex() == dlg._roi_tab_index
    assert dlg.roi_editor.status.property("statusVariant") == "warning"
    incomplete_row = dlg.roi_editor.active_roi_index() + 1
    assert f"ROI {incomplete_row} is incomplete" in dlg.roi_editor.status.text()

    dlg.roi_editor.name_edit.setText("Completed Visually")
    dlg._save()

    assert manager.get_roi_pairs() == [
        ("Committed", ["O1"]),
        *_DEFAULT_ROI_PAIRS,
        ("Completed Visually", ["OZ"]),
    ]


def test_embedded_visual_roi_editor_fits_the_supported_workspace(tmp_path, qtbot, monkeypatch):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    win.open_settings_window()
    page = win._settings_page
    assert page is not None
    page.roi_editor.set_pairs(
        [("All Scalp", [*DEFAULT_ELECTRODE_NAMES_64, "LegacyAux"])]
    )
    page.roi_editor.show_status("Visible layout verification status.", "info")
    page.tabs.setCurrentIndex(page._roi_tab_index)
    qtbot.wait(1)

    roi_tab = page.tabs.widget(page._roi_tab_index)
    footer = page.findChild(QWidget, "settings_footer")
    assert win.size().width() == 1200
    assert win.size().height() == 800
    assert {scroll.objectName() for scroll in roi_tab.findChildren(QScrollArea)} == {
        "settings_category_scroll", "settings_rois_map_scroll",
    }
    assert roi_tab.findChild(SectionCard, "settings_rois_card") is None
    assert not roi_tab.isAncestorOf(page.btn_changeRoot)
    assert page.roi_editor.map_widget.minimumWidth() >= 600
    assert page.roi_editor.map_widget.minimumHeight() >= 550
    assert all(
        button.width() >= 36 and button.height() >= 36
        for button in page.roi_editor.map_widget.electrode_buttons.values()
    )
    assert page.roi_editor.unmapped_pane.isVisibleTo(roi_tab)
    assert page.roi_editor.status.isVisibleTo(roi_tab)
    for widget in (page.roi_editor.map_scroll, page.roi_editor.roi_pane):
        assert widget is not None
        assert roi_tab.rect().contains(widget.mapTo(roi_tab, widget.rect().topLeft()))
        assert roi_tab.rect().contains(widget.mapTo(roi_tab, widget.rect().bottomRight()))
    assert footer is not None
    assert page.rect().contains(QRect(footer.mapTo(page, QPoint(0, 0)), footer.size()))


def test_explicit_harmonic_recalculation_persists_project_selection_inputs(
    tmp_path,
    qtbot,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    dlg.roi_editor.set_pairs([("Selection Audit", ["O1", "O2"])])
    assert dlg._save_analysis_inputs_for_harmonic_recalculation()

    assert project.frequency_protocol.presentation_rate_hz == 6
    assert win.settings.get_roi_pairs() == [
        ("Selection Audit", ["O1", "O2"]),
        *_DEFAULT_ROI_PAIRS,
    ]


def test_cancelled_grid_review_can_restore_staged_harmonic_settings(
    tmp_path,
    qtbot,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    win.settings.set_roi_pairs([("Saved ROI", ["O1", "O2"])])
    win.settings.save()
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    original_protocol = project.frequency_protocol
    original_rois = win.settings.get_roi_pairs()
    original_editor_rois = dlg.roi_editor.get_pairs()
    assert original_editor_rois == [*original_rois, *_DEFAULT_ROI_PAIRS]
    observed_rois: list[tuple[str, list[tuple[str, list[str]]]]] = []
    win._stats_page = SimpleNamespace(
        refresh_rois=lambda: observed_rois.append(
            ("stats", win.settings.get_roi_pairs())
        )
    )
    win._plot_generator_page = SimpleNamespace(
        refresh_rois=lambda manager: observed_rois.append(
            ("plot", manager.get_roi_pairs())
        )
    )
    original_condition_exclusions = {
        "P01": ["Condition A"],
    }
    dlg._manual_excluded_participant_conditions = dict(
        original_condition_exclusions
    )
    dlg._capture_harmonic_settings_rollback()

    profile_index = dlg.harmonic_summation_method_combo.findData(
        "significant_only_exploratory"
    )
    dlg.harmonic_summation_method_combo.setCurrentIndex(profile_index)
    dlg.base_freq_edit.setText("5.88")
    dlg.roi_editor.set_pairs([("Temporary", ["OZ"])])
    dlg._manual_excluded_participant_conditions = {
        "P02": ["Condition B"],
    }
    validated = dlg._validated_preproc_payload()
    assert validated is not None
    assert dlg._save_project_preprocessing_for_harmonic_recalculation(validated)
    assert dlg._save_analysis_inputs_for_harmonic_recalculation()

    dlg._restore_harmonic_settings_after_cancel()

    reloaded = Project.load(project.project_root)
    assert reloaded.preprocessing["harmonic_selection_profile"] == "legacy_fpvs_toolbox"
    assert reloaded.frequency_protocol == original_protocol
    assert win.settings.get_roi_pairs() == original_rois
    assert dlg.roi_editor.get_pairs() == original_editor_rois
    assert (
        "plot",
        [("Temporary", ["OZ"]), *_DEFAULT_ROI_PAIRS],
    ) in observed_rois
    assert observed_rois[-1] == ("plot", original_rois)
    assert (
        dlg._manual_excluded_participant_conditions
        == original_condition_exclusions
    )


def test_harmonic_worker_failure_before_selection_restores_staged_settings(
    tmp_path,
    qtbot,
    monkeypatch,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    dlg._capture_harmonic_settings_rollback()

    profile_index = dlg.harmonic_summation_method_combo.findData(
        "significant_only_exploratory"
    )
    dlg.harmonic_summation_method_combo.setCurrentIndex(profile_index)
    validated = dlg._validated_preproc_payload()
    assert validated is not None
    assert dlg._save_project_preprocessing_for_harmonic_recalculation(validated)

    fake_thread = _FakeSettingsThread()
    fake_worker = _FakeSettingsWorker()
    monkeypatch.setattr(settings_post_processing, "QThread", lambda _owner: fake_thread)
    import Main_App.workers.harmonic_selection_worker as harmonic_worker_module

    monkeypatch.setattr(
        harmonic_worker_module,
        "ProcessingHarmonicSelectionWorker",
        lambda _project: fake_worker,
    )
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: None)

    before_tools = json.loads(
        (project.project_root / "project.json").read_text(encoding="utf-8")
    ).get("tools")
    assert dlg._start_harmonic_recalculation() is True
    after_start_tools = json.loads(
        (project.project_root / "project.json").read_text(encoding="utf-8")
    ).get("tools")
    assert after_start_tools == before_tools
    assert win._settings_worker_navigation_locked is True
    assert all(not button.isEnabled() for button in dlg._settings_footer_buttons)

    fake_worker.finished.emit({"ok": False, "error": "selection failed"})
    fake_thread.finished.emit()

    reloaded = Project.load(project.project_root)
    assert reloaded.preprocessing["harmonic_selection_profile"] == "legacy_fpvs_toolbox"
    assert win._settings_harmonic_recalc_thread is None
    assert win._settings_worker_navigation_locked is False
    assert all(button.isEnabled() for button in dlg._settings_footer_buttons)


def test_embedded_settings_harmonic_save_uses_post_processing_activity_page(
    tmp_path,
    qtbot,
    monkeypatch,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    win.settings.set_roi_pairs(_DEFAULT_ROI_PAIRS)
    win.settings.save()
    win.show()
    win.open_settings_window()
    page = win._settings_page
    assert page is not None
    monkeypatch.setattr(page, "_project_has_processed_outputs", lambda: True)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.Yes,
    )
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *_args, **_kwargs: None,
    )

    grid_thread = _FakeSettingsThread()
    harmonic_thread = _FakeSettingsThread()
    threads = iter((grid_thread, harmonic_thread))
    monkeypatch.setattr(settings_post_processing, "QThread", lambda _owner: next(threads))
    grid_worker = _FakeSettingsWorker()
    harmonic_worker = _FakeSettingsWorker()
    import Main_App.workers.full_fft_grid_qc_worker as grid_worker_module
    import Main_App.workers.harmonic_selection_worker as harmonic_worker_module

    monkeypatch.setattr(
        grid_worker_module,
        "FullFftGridQcWorker",
        lambda _project_root: grid_worker,
    )
    monkeypatch.setattr(
        harmonic_worker_module,
        "ProcessingHarmonicSelectionWorker",
        lambda _project: harmonic_worker,
    )

    profile_index = page.harmonic_summation_method_combo.findData(
        "significant_only_exploratory"
    )
    page.harmonic_summation_method_combo.setCurrentIndex(profile_index)
    page.debug_check.setChecked(True)
    page._save()

    assert win.workspace_stack.currentWidget() is win.processing_page
    assert not win.processing_spinner.isHidden()
    assert win.processing_files_card.isHidden()
    assert not win.processing_status_card.isHidden()
    assert win.processing_progress_heading_label.text() == "Post-Processing Progress"
    assert (win.progress_bar.minimum(), win.progress_bar.maximum()) == (0, 0)
    assert win.btn_start.text() == "Post-processing in progress"
    assert win.btn_start.isEnabled() is False
    assert win.busy is True

    audit = SimpleNamespace(
        review_candidates=(),
        has_unresolved_grid_conflict=False,
        is_compatible_with_exclusions=lambda _exclusions: True,
    )
    grid_worker.finished.emit(audit)
    harmonic_worker.phase_progress.emit(
        "stats_ready_export",
        2,
        3,
        "FPVS Toolbox is rebuilding analysis files.",
    )

    assert win.processing_title_label.text() == "Preparing Analysis Outputs"
    assert win.processing_message_label.text() == (
        "FPVS Toolbox is rebuilding analysis files."
    )
    assert win.processing_step_label.text() == "Post-processing phase 3 of 3"
    qtbot.waitUntil(lambda: win.progress_bar.value() == 67, timeout=1_000)

    harmonic_worker.finished.emit(
        {
            "ok": True,
            "workbook_path": "Quality Check/Harmonic_Selection_Summary.xlsx",
        }
    )
    harmonic_thread.finished.emit()

    # The harmonic worker can finish before the preceding grid thread releases.
    # Keep the shared activity and navigation lock until both workers are gone.
    assert win.workspace_stack.currentWidget() is win.processing_page

    grid_thread.finished.emit()

    assert win.workspace_stack.currentWidget() is win.homeWidget
    assert win.processing_spinner.isHidden()
    assert win.menuBar().isEnabled() is True
    assert win.btn_start.text() == "Start Processing"
    assert win.busy is False
    assert win.settings.debug_enabled()
    assert not win.lbl_debug.isHidden()


@pytest.mark.parametrize(("finish_inside_message", "outcome", "popup", "title"), [
    (False, {}, "information", "Harmonics and Outputs Rebuilt"),
    (True, {}, "information", "Harmonics and Outputs Rebuilt"),
    (True, {"export_warning": "Full-audit workbook is locked."}, "warning", "Harmonics Saved with an Export Warning"),
    (False, {"downstream_postprocessing": {"rebuild_skipped": True}}, "information", "Harmonics Recalculated"),
])
def test_embedded_settings_waits_for_harmonic_cleanup_without_progress_page(
    tmp_path, qtbot, monkeypatch, finish_inside_message, outcome, popup, title,
):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    project = _prep_project(tmp_path)
    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    win.open_settings_window()
    page = win._settings_page
    assert page is not None

    fake_thread = _FakeSettingsThread()
    fake_worker = _FakeSettingsWorker()
    monkeypatch.setattr(settings_post_processing, "QThread", lambda _owner: fake_thread)
    import Main_App.workers.harmonic_selection_worker as harmonic_worker_module

    monkeypatch.setattr(
        harmonic_worker_module,
        "ProcessingHarmonicSelectionWorker",
        lambda _project: fake_worker,
    )
    monkeypatch.setattr(page, "_begin_settings_post_processing_activity", lambda: False)
    enabled_states = []
    original_set_enabled = page._set_full_fft_grid_review_controls_enabled

    def _set_enabled_while_page_is_owned(enabled):
        assert win._settings_page is page
        original_set_enabled(enabled)
        enabled_states.append(page.recalculate_harmonics_button.isEnabled())

    monkeypatch.setattr(
        page, "_set_full_fft_grid_review_controls_enabled", _set_enabled_while_page_is_owned,
    )
    success_messages = []

    def _success_message(kind, _parent, title, message, *_args, **_kwargs):
        assert kind == popup
        success_messages.append(title)
        if "export_warning" in outcome:
            assert outcome["export_warning"] in message
        assert win._settings_page is page
        if finish_inside_message:
            # A modal success message can deliver thread.finished in its
            # nested event loop before the result callback returns.
            fake_thread.finished.emit()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            assert win._settings_page is page
            assert win._settings_harmonic_recalc_thread is fake_thread
            assert not page.recalculate_harmonics_button.isEnabled()

    monkeypatch.setattr(QMessageBox, "warning", lambda *args: _success_message("warning", *args))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: _success_message("information", *args))
    destroyed = []
    page.destroyed.connect(lambda *_args: destroyed.append(True))

    assert page._start_harmonic_recalculation(accept_on_success=True)
    assert not page._settings_post_processing_activity_is_active()
    assert enabled_states == [False]

    fake_worker.finished.emit({"ok": True, "workbook_path": "Harmonic_Selection_Summary.xlsx", **outcome})

    if not finish_inside_message:
        assert win._settings_page is page
        assert win._settings_harmonic_recalc_thread is fake_thread
        assert enabled_states == [False]
        fake_thread.finished.emit()

    assert success_messages == [title]
    assert enabled_states == [False, True]
    assert win._settings_harmonic_recalc_thread is None
    assert win._settings_harmonic_recalc_worker is None
    assert win._settings_harmonic_recalc_bridge is None
    assert win._settings_worker_navigation_locked is False
    assert win._settings_page is None
    assert win.workspace_stack.currentWidget() is win.homeWidget
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert destroyed == [True]


def test_harmonic_thread_start_failure_releases_settings_worker_state(
    tmp_path,
    qtbot,
    monkeypatch,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)

    fake_thread = _FakeSettingsThread(start_error=RuntimeError("start failed"))
    fake_worker = _FakeSettingsWorker()
    monkeypatch.setattr(settings_post_processing, "QThread", lambda _owner: fake_thread)
    import Main_App.workers.harmonic_selection_worker as harmonic_worker_module

    monkeypatch.setattr(
        harmonic_worker_module,
        "ProcessingHarmonicSelectionWorker",
        lambda _project: fake_worker,
    )
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, title, message, *_args, **_kwargs: warnings.append(
            (title, message)
        ),
    )

    assert dlg._start_harmonic_recalculation() is False
    assert win._settings_harmonic_recalc_thread is None
    assert win._settings_harmonic_recalc_worker is None
    assert win._settings_harmonic_recalc_bridge is None
    assert win._settings_worker_navigation_locked is False
    assert dlg.recalculate_harmonics_button.isEnabled() is True
    assert fake_worker.deleted is True
    assert fake_thread.deleted is True
    assert warnings and warnings[-1][0] == "Recalculation Unavailable"


def test_fft_grid_thread_start_failure_releases_settings_worker_state(
    tmp_path,
    qtbot,
    monkeypatch,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)

    fake_thread = _FakeSettingsThread(start_error=RuntimeError("start failed"))
    fake_worker = _FakeSettingsWorker()
    monkeypatch.setattr(settings_post_processing, "QThread", lambda _owner: fake_thread)
    import Main_App.workers.full_fft_grid_qc_worker as grid_worker_module

    monkeypatch.setattr(
        grid_worker_module,
        "FullFftGridQcWorker",
        lambda _project_root: fake_worker,
    )
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, title, message, *_args, **_kwargs: warnings.append(
            (title, message)
        ),
    )

    assert dlg._start_full_fft_grid_review(recalculate_after=True) is False
    assert win._settings_full_fft_grid_qc_thread is None
    assert win._settings_full_fft_grid_qc_worker is None
    assert win._settings_full_fft_grid_qc_bridge is None
    assert win._settings_worker_navigation_locked is False
    assert dlg.recalculate_harmonics_button.isEnabled() is True
    assert fake_worker.deleted is True
    assert fake_thread.deleted is True
    assert warnings and warnings[-1][0] == "FFT Grid Check Unavailable"


def test_fft_grid_activity_presentation_failure_keeps_running_worker_owned(
    tmp_path,
    qtbot,
    monkeypatch,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)

    fake_thread = _FakeSettingsThread()
    fake_worker = _FakeSettingsWorker()
    monkeypatch.setattr(settings_post_processing, "QThread", lambda _owner: fake_thread)
    import Main_App.workers.full_fft_grid_qc_worker as grid_worker_module

    monkeypatch.setattr(
        grid_worker_module,
        "FullFftGridQcWorker",
        lambda _project_root: fake_worker,
    )
    monkeypatch.setattr(
        dlg,
        "_begin_settings_post_processing_activity",
        lambda: (_ for _ in ()).throw(RuntimeError("activity failed")),
    )
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: None)

    assert dlg._start_full_fft_grid_review(
        recalculate_after=True,
        accept_on_success=True,
    )
    assert fake_thread.isRunning() is True
    assert win._settings_full_fft_grid_qc_thread is fake_thread
    assert win._settings_full_fft_grid_qc_worker is fake_worker
    assert win._settings_worker_navigation_locked is True

    fake_worker.failed.emit("grid failed")
    fake_thread.finished.emit()

    assert win._settings_full_fft_grid_qc_thread is None
    assert win._settings_full_fft_grid_qc_worker is None
    assert win._settings_worker_navigation_locked is False


def test_changed_fft_exclusions_resume_when_grid_thread_finishes_inside_review(
    tmp_path,
    qtbot,
    monkeypatch,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)

    fake_thread = _FakeSettingsThread()
    fake_worker = _FakeSettingsWorker()
    monkeypatch.setattr(settings_post_processing, "QThread", lambda _owner: fake_thread)
    import Main_App.workers.full_fft_grid_qc_worker as grid_worker_module

    monkeypatch.setattr(
        grid_worker_module,
        "FullFftGridQcWorker",
        lambda _project_root: fake_worker,
    )
    saved_exclusions = []
    monkeypatch.setattr(
        dlg,
        "_save_participant_condition_exclusions",
        lambda exclusions, **_kwargs: saved_exclusions.append(exclusions) or True,
    )
    resumed = []
    monkeypatch.setattr(
        dlg,
        "_resume_frequency_domain_post_processing",
        lambda **_kwargs: resumed.append(True),
    )

    class _NestedReviewDialog:
        def __init__(self, *_args, **_kwargs):
            pass

        def exec(self):
            fake_thread.finished.emit()
            return QDialog.Accepted

        @staticmethod
        def excluded_participant_conditions():
            return {"P01": ["Condition A"]}

    monkeypatch.setattr(
        settings_post_processing,
        "ParticipantConditionExclusionsDialog",
        _NestedReviewDialog,
    )

    assert dlg._start_full_fft_grid_review(recalculate_after=True)
    audit = SimpleNamespace(
        review_candidates=(object(),),
        has_unresolved_grid_conflict=False,
        is_compatible_with_exclusions=lambda _exclusions: True,
    )
    fake_worker.finished.emit(audit)

    assert saved_exclusions == [{"P01": ["Condition A"]}]
    assert resumed == [True]
    assert win._settings_full_fft_grid_qc_thread is None


def test_embedded_settings_reject_is_blocked_while_harmonic_worker_runs(
    tmp_path,
    qtbot,
    monkeypatch,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    page = settings_panel.EmbeddedSettingsPage(win.settings, win, project)
    qtbot.addWidget(page)
    returned_home = []
    monkeypatch.setattr(page, "_return_to_home", lambda: returned_home.append(True))
    messages = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, title, message, *_args, **_kwargs: messages.append(
            (title, message)
        ),
    )
    thread = _FakeSettingsThread()
    thread.start()
    win._settings_harmonic_recalc_thread = thread

    page.reject()

    assert returned_home == []
    assert messages and messages[-1][0] == "Harmonic Recalculation In Progress"


def test_declined_harmonic_recalculation_marks_only_summed_bca_outputs_stale(
    tmp_path,
    qtbot,
    monkeypatch,
):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)
    manifest_path = project.project_root / "project.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.setdefault("tools", {}).setdefault("processing", {})[
        "full_fft_provenance"
    ] = {"status": "current", "token": "unchanged"}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(Project.load(project.project_root))
    dlg = SettingsDialog(win.settings, win, win.currentProject)
    qtbot.addWidget(dlg)
    monkeypatch.setattr(dlg, "_project_has_processed_outputs", lambda: True)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.No,
    )
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, title, message, *_args, **_kwargs: warnings.append(
            (title, message)
        ),
    )

    profile_index = dlg.harmonic_summation_method_combo.findData(
        "significant_only_exploratory"
    )
    dlg.harmonic_summation_method_combo.setCurrentIndex(profile_index)
    dlg._save()

    saved = json.loads(manifest_path.read_text(encoding="utf-8"))
    artifacts = saved["tools"]["post_processing"]["artifact_freshness"][
        "artifacts"
    ]
    assert artifacts["harmonic_selection_summary"]["status"] == "stale"
    assert artifacts["stats_ready_summed_bca"]["status"] == "stale"
    assert artifacts["analysis_ready_full_audit"]["status"] == "stale"
    assert saved["tools"]["processing"]["full_fft_provenance"] == {
        "status": "current",
        "token": "unchanged",
    }
    assert warnings and warnings[-1][0] == "Summed-BCA Outputs Are Stale"


def test_manual_removed_electrodes_dialog_saves_project_map(tmp_path, qtbot, monkeypatch):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)
    project.participants = {
        "P01": {"raw_file": project.input_folder / "P01.bdf"},
        "P02": {"raw_file": project.input_folder / "P02.bdf"},
    }
    project.save()

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)

    def _fake_exec(self):
        self.table.item(0, 1).setText("ft7, P9")
        self.table.item(1, 1).setText("OZ")
        return QDialog.Accepted

    monkeypatch.setattr(ManualRemovedElectrodesDialog, "exec", _fake_exec)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    dlg.manual_removed_electrodes_enabled_check.setChecked(True)
    dlg._edit_manual_removed_electrodes()

    assert dlg.manual_removed_electrodes_button.isEnabled() is True
    assert dlg._manual_removed_electrodes_by_pid == {
        "P01": ["FT7", "P9"],
        "P02": ["Oz"],
    }

    dlg._save()
    reloaded = Project.load(project.project_root)
    assert reloaded.preprocessing["removed_electrode_detection_mode"] == "auto"
    assert reloaded.preprocessing["auto_detect_removed_electrodes"] is True
    assert reloaded.preprocessing[MANUAL_REMOVED_ELECTRODES_ENABLED_KEY] is True
    assert reloaded.preprocessing["manual_removed_electrodes"] == {
        "P01": ["FT7", "P9"],
        "P02": ["Oz"],
    }


def test_dataset_exclusions_manager_opens_from_settings(tmp_path, qtbot, monkeypatch):
    from Main_App.gui import dataset_exclusions_workflow

    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)
    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    opened = []
    monkeypatch.setattr(dataset_exclusions_workflow, "show_dataset_exclusions", opened.append)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    assert dlg.dataset_exclusions_button.isEnabled()
    assert dlg.dataset_exclusions_button.text() == "Manage Dataset Exclusions…"
    dlg.dataset_exclusions_button.click()
    assert opened == [dlg]


def test_recording_aware_manual_qc_dialogs_keep_missing_visit_as_coverage(qtbot):
    rows = (
        QcRecordingIdentity(
            participant_id="P01",
            group_id="control",
            group_label="No Birth Control",
            recording_id="P01__luteal",
            session_id="luteal",
            session_label="Luteal",
            visit_index=1,
        ),
        QcRecordingIdentity(
            participant_id="P01",
            group_id="control",
            group_label="No Birth Control",
            session_id="follicular",
            session_label="Follicular",
            visit_index=2,
            coverage_status="Missing / not registered",
        ),
    )
    removed_dialog = ManualRemovedElectrodesDialog(
        ["P01"],
        {"P01": ["Oz"]},
        recording_rows=rows,
    )
    qtbot.addWidget(removed_dialog)
    removed_dialog.table.item(1, 5).setCheckState(Qt.Checked)
    removed_dialog.table.item(1, 6).setText("P9")

    assert removed_dialog.table.item(2, 1).text() == "Missing / not registered"
    assert removed_dialog.manual_removed_electrodes() == {"P01": ["Oz"]}
    assert removed_dialog.manual_removed_electrodes_by_recording() == {
        "P01__luteal": ["P9"]
    }

    exclusion_dialog = ManualParticipantExclusionsDialog(
        ["P01"],
        [],
        recording_rows=rows,
    )
    qtbot.addWidget(exclusion_dialog)
    for table, action in (
        (removed_dialog.table, "Removed electrodes"),
        (exclusion_dialog.table, "Exclude from processing"),
    ):
        assert [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())] == [
            "Participant", "Recording", "Session / phase-at-visit", "Visit", "Group", "Scope", action,
        ]
    exclusion_dialog.table.item(1, 6).setCheckState(Qt.Checked)

    assert exclusion_dialog.excluded_participants() == []
    assert exclusion_dialog.excluded_recordings() == ["P01__luteal"]
    assert not (
        exclusion_dialog.table.item(2, 6).flags() & Qt.ItemIsEnabled
    )


def test_manual_removed_electrodes_prompt_updates_new_bdf_pool_pid(
    tmp_path,
    monkeypatch,
):
    project = _prep_project(tmp_path)
    project.update_preprocessing(
        {
            **project.preprocessing,
            "removed_electrode_detection_mode": "manual",
            "manual_removed_electrodes": {"P01": ["P9"]},
        }
    )
    project.save()
    raw_p01 = project.input_folder / "P01.bdf"
    raw_p02 = project.input_folder / "P02.bdf"
    host = SimpleNamespace(
        currentProject=project,
        validated_params={},
        log=lambda message, *args, **kwargs: None,
    )
    params = {
        "removed_electrode_detection_mode": "manual",
        "manual_removed_electrodes": {"P01": ["P9"]},
        "auto_detect_removed_electrodes": False,
    }

    captured: dict[str, object] = {}

    class FakeManualDialog:
        def __init__(self, participant_ids, manual_removed_electrodes, parent):
            captured["participant_ids"] = list(participant_ids)
            captured["manual_removed_electrodes"] = dict(manual_removed_electrodes)

        def exec(self):
            return QDialog.Accepted

        def manual_removed_electrodes(self):
            return {"P01": ["P9"], "P02": ["FT7"]}

    monkeypatch.setattr(
        processing_inputs,
        "ManualRemovedElectrodesDialog",
        FakeManualDialog,
    )

    accepted = processing_inputs._ensure_manual_removed_electrodes_reviewed(
        host,
        [
            RawFileInfo(raw_p01, "P01"),
            RawFileInfo(raw_p02, "P02"),
        ],
        params,
    )

    assert accepted is True
    assert captured["participant_ids"] == ["P01", "P02"]
    assert captured["manual_removed_electrodes"] == {"P01": ["P9"]}
    assert params["manual_removed_electrodes"] == {
        "P01": ["P9"],
        "P02": ["FT7"],
    }
    assert project.preprocessing["manual_removed_electrodes"] == {
        "P01": ["P9"],
        "P02": ["FT7"],
    }


def test_dialog_saves_bandpass_mapping(tmp_path, qtbot, monkeypatch):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)

    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)

    dlg.preproc_edits[0].setText("40")
    dlg.preproc_edits[1].setText("0.2")
    dlg._save()

    saved = json.loads((project.project_root / "project.json").read_text())
    assert saved["preprocessing"]["low_pass"] == 40.0
    assert saved["preprocessing"]["high_pass"] == 0.2


def test_preproc_validation_allows_navigation_but_blocks_invalid_save(tmp_path, qtbot, monkeypatch):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)

    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append(args[2] if len(args) >= 3 else kwargs.get("text", "")),
    )
    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    dlg.show()
    qtbot.waitExposed(dlg)

    application_tab_index = next(
        i for i in range(dlg.tabs.count()) if dlg.tabs.tabText(i) == "Application"
    )
    dlg.tabs.setCurrentIndex(dlg._preproc_tab_index)
    dlg.preproc_edits[0].setText("0.1")
    dlg.preproc_edits[1].setText("50")
    dlg.tabs.setCurrentIndex(application_tab_index)

    assert dlg.tabs.currentIndex() == application_tab_index
    assert not warnings
    dlg._save()
    assert dlg.tabs.currentIndex() == dlg._preproc_tab_index
    assert dlg.focusWidget() is dlg.preproc_edits[0]
    assert dlg.settings_validation_status.isVisible()
    assert "Low-pass" in dlg.settings_validation_status.text()
    assert not warnings

    dlg.preproc_edits[0].setText("60")
    dlg.preproc_edits[1].setText("0.5")
    dlg.tabs.setCurrentIndex(application_tab_index)

    assert dlg.tabs.currentIndex() == application_tab_index


def test_parallel_worker_ceiling_saves_without_ram_tier_confirmation(tmp_path, qtbot, monkeypatch):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)

    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    prompts: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: (
            prompts.append(args[2] if len(args) >= 3 else kwargs.get("text", "")),
            QMessageBox.No,
        )[1],
    )

    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    dlg.preproc_edits[8].setText("6")
    dlg._save()

    reloaded = Project.load(project.project_root)
    assert reloaded.preprocessing["max_parallel_workers_override"] == 6
    assert prompts == []
    tooltip = dlg.preproc_edits[8].toolTip()
    assert "project ceiling" in tooltip
    assert "available memory can reduce" in tooltip


def test_parallel_worker_zero_retains_automatic_setting(tmp_path, qtbot, monkeypatch):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)

    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)

    dlg = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(dlg)
    dlg.preproc_edits[8].setText("0")
    dlg._save()

    reloaded = Project.load(project.project_root)
    assert reloaded.preprocessing["max_parallel_workers_override"] == 0


def test_experimental_ram_preload_toggle_is_saved_per_project(tmp_path, qtbot, monkeypatch):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)

    QApplication.instance() or QApplication([])
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)

    draft = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(draft)
    performance_index = next(
        index for index in range(draft.experimental_tabs.count())
        if draft.experimental_tabs.tabText(index) == "Performance"
    )
    performance_page = draft.experimental_tabs.widget(performance_index)
    assert performance_page.objectName() == "settings_experimental_performance_page"
    ram_card = performance_page.findChild(SectionCard, "settings_experimental_ram_preload_card")
    assert ram_card is not None
    assert ram_card.isAncestorOf(draft.experimental_ram_preload_check)
    assert draft.experimental_ram_preload_check.isEnabled()
    assert draft.experimental_ram_preload_check.isChecked() is False
    draft.experimental_ram_preload_check.setChecked(True)
    draft.reject()
    assert Project.load(project.project_root).preprocessing["experimental_ram_preload"] is False

    saved = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(saved)
    saved.experimental_ram_preload_check.setChecked(True)
    saved._save()

    reloaded = Project.load(project.project_root)
    assert reloaded.preprocessing["experimental_ram_preload"] is True

    reopened = SettingsDialog(win.settings, win, reloaded)
    qtbot.addWidget(reopened)
    assert reopened.experimental_ram_preload_check.isChecked() is True

    projectless = SettingsDialog(win.settings, win)
    qtbot.addWidget(projectless)
    assert projectless.experimental_ram_preload_check.isEnabled() is False
    assert projectless.experimental_ram_preload_check.isChecked() is False


def test_recording_cache_controls_save_per_project_and_keep_files(tmp_path, qtbot, monkeypatch):
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path)
    project = _prep_project(tmp_path)
    retained = []
    for folder in ("bids-import", "prepared_kurtosis", "preprocessed"):
        path = project.project_root / ".fpvs_cache" / folder / "existing-cache"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"Retained cache fixture")
        retained.append(path)
    win = MainWindow()
    qtbot.addWidget(win)
    win.loadProject(project)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)

    draft = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(draft)
    for key in RECORDING_CACHE_SETTING_KEYS:
        control = getattr(draft, f"{key}_check")
        assert control.isEnabled() and control.isChecked()
        control.setChecked(False)
    draft.reject()
    assert all(Project.load(project.project_root).preprocessing.get(key, True)
               for key in RECORDING_CACHE_SETTING_KEYS)

    saved = SettingsDialog(win.settings, win, project)
    qtbot.addWidget(saved)
    for key in RECORDING_CACHE_SETTING_KEYS:
        getattr(saved, f"{key}_check").setChecked(False)
    saved._save()
    reloaded = Project.load(project.project_root)
    reopened = SettingsDialog(win.settings, win, reloaded)
    qtbot.addWidget(reopened)
    for key in RECORDING_CACHE_SETTING_KEYS:
        assert reloaded.preprocessing[key] is False
        assert not getattr(reopened, f"{key}_check").isChecked()
    assert [path.read_bytes() for path in retained] == [b"Retained cache fixture"] * 3


@pytest.mark.parametrize("failed_write", ["project", "application"])
@pytest.mark.parametrize("recalculate", [False, True])
def test_failed_project_save_keeps_settings_draft_and_processing_state(
    tmp_path, qtbot, monkeypatch, recalculate, failed_write,
):
    import copy
    from Main_App.projects import project as project_module

    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "config"))
    project = _prep_project(tmp_path)
    manager = SettingsManager(str(tmp_path / "settings.ini"))
    manager.save()
    dlg = SettingsDialog(manager, project=project)
    qtbot.addWidget(dlg)
    dlg.show()
    qtbot.waitExposed(dlg)
    previous_project = copy.deepcopy(vars(project))
    previous_config = copy.deepcopy(manager.config)
    previous_cache = copy.deepcopy(dlg._project_cache)
    manifest_bytes = (project.project_root / "project.json").read_bytes()
    dlg.preproc_edits[0].setText("40")
    monkeypatch.setattr(dlg, "_harmonic_settings_changed",
                        lambda _payload: recalculate)
    monkeypatch.setattr(dlg, "_project_has_processed_outputs", lambda: True)
    monkeypatch.setattr(dlg, "_frequency_analysis_changes", lambda: (False, False))
    monkeypatch.setattr(dlg, "_ask_recalculate_harmonics_after_settings_change", lambda: True)
    monkeypatch.setattr(dlg, "_mark_harmonic_derivatives_stale", lambda: None)
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[1]))
    writes = []

    def fail_write(*_args):
        writes.append(True)
        raise OSError("Synthetic write failure")

    if failed_write == "project":
        monkeypatch.setattr(project_module, "_write_manifest_if_changed", fail_write)
    else:
        monkeypatch.setattr(manager, "save", fail_write)
    dlg.findChild(QPushButton, "settings_footer_save").click()

    assert dlg.isVisible()
    assert dlg.preproc_edits[0].text() == "40"
    assert manager.config == previous_config
    if failed_write == "project":
        assert vars(project) == previous_project
        assert dlg._project_cache == previous_cache
        assert (project.project_root / "project.json").read_bytes() == manifest_bytes
    else:
        committed = Project.load(project.project_root)
        assert project.preprocessing == committed.preprocessing
        assert dlg._project_cache == committed.preprocessing
        assert project.preprocessing["low_pass"] == 40.0
    assert writes == [True]
    assert errors == ["Save Error"]
    assert not hasattr(dlg, "_harmonic_settings_rollback")
