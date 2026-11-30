from __future__ import annotations

import importlib.util

import pytest

if importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pytestqt") is None:
    pytest.skip("PySide6 or pytest-qt not available", allow_module_level=True)

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QScrollArea, QSpinBox, QWidget

from Main_App.gui.components import SectionCard, ToolInfoDialog
from Tools.Sensitivity_Analysis.gui import SensitivityAnalysisWindow
from Tools.Sensitivity_Analysis.lmm_simulation import (
    LmmSensitivityConfig,
    LmmSensitivityResult,
)
from Tools.Sensitivity_Analysis.tool_info import SENSITIVITY_ANALYSIS_TOOL_INFO
from Tools.Sensitivity_Analysis.worker import LmmSensitivityWorker


def _build_page(qtbot) -> SensitivityAnalysisWindow:
    page = SensitivityAnalysisWindow()
    qtbot.addWidget(page)
    page.resize(900, 700)
    page.show()
    qtbot.wait(30)
    return page


@pytest.mark.parametrize("participants", [3, 100_000])
def test_small_and_large_repeated_designs_show_achievable_nonzero_effect(qtbot, participants):
    page = _build_page(qtbot)
    page.analysis_combo.setCurrentIndex(page.RM_ANOVA)
    page.sample_size_spin.setValue(participants)
    qtbot.mouseClick(page.calculate_button, Qt.LeftButton)
    assert page.result_details.isVisibleTo(page)
    text = page.result_banner.text().split(" = ")[1]
    effect = float(text)
    assert (effect > 1 if participants == 3 else 0 < effect < 0.005)
    assert text in page.plain_language_label.text()
    assert f"f = {text} " in page.reporting_label.text()
    assert float(page.equivalent_label.text().split(": ")[1]) > 0


def test_oversize_mixed_model_can_be_corrected_without_launching_a_worker(qtbot, monkeypatch):
    from types import SimpleNamespace
    from Tools.Sensitivity_Analysis import lmm_simulation

    monkeypatch.setattr(lmm_simulation.psutil, "virtual_memory", lambda: SimpleNamespace(available=16 * 2**30))
    page = _build_page(qtbot)
    page.analysis_combo.setCurrentIndex(page.LMM_SIMULATION)
    page.lmm_sample_size_spin.setValue(100_000)
    page.lmm_conditions_spin.setValue(20)
    page.lmm_rois_spin.setValue(20)
    qtbot.mouseClick(page.calculate_button, Qt.LeftButton)
    assert page._lmm_thread is None
    assert "design matrices" in page.validation_banner.text()
    page.lmm_sample_size_spin.setValue(12)
    page.lmm_conditions_spin.setValue(2)
    page.lmm_rois_spin.setValue(2)
    assert page.calculate_button.isEnabled()
    assert not page.validation_banner.isVisibleTo(page)


def test_cancel_during_last_fit_does_not_publish_a_completed_result(qtbot, monkeypatch):
    from threading import Event
    from Tools.Sensitivity_Analysis import gui

    started, release = Event(), Event()
    def runner(config, *, progress, should_cancel):
        started.set()
        release.wait(5)
        assert should_cancel()
        return object()  # A cancelled result must never reach the display.

    monkeypatch.setattr(gui, "LmmSensitivityWorker", lambda config: LmmSensitivityWorker(config, runner=runner))
    page = _build_page(qtbot)
    page.analysis_combo.setCurrentIndex(page.LMM_SIMULATION)
    page.lmm_sample_size_spin.setValue(12)
    page.lmm_conditions_spin.setValue(2)
    page.lmm_rois_spin.setValue(2)
    qtbot.mouseClick(page.calculate_button, Qt.LeftButton)
    try:
        qtbot.waitUntil(started.is_set)
        qtbot.mouseClick(page.cancel_button, Qt.LeftButton)
    finally:
        release.set()
        qtbot.waitUntil(lambda: page._lmm_thread is None)
    assert "cancelled" in page.simulation_status.text()
    assert page.calculate_button.isEnabled()
    assert not page.result_details.isVisibleTo(page)


def test_defaults_and_paired_result_are_visible(qtbot) -> None:
    page = _build_page(qtbot)

    assert page.sample_size_spin.value() == 24
    assert page.power_spin.value() == pytest.approx(0.80)
    assert page.alpha_spin.value() == pytest.approx(0.05)
    assert page.design_stack.currentIndex() == page.PAIRED_TEST
    assert page.result_banner.text() == "Set the assumptions and select Calculate."
    assert not page.result_details.isVisibleTo(page)

    qtbot.mouseClick(page.calculate_button, Qt.LeftButton)

    assert page.result_banner.text() == "Cohen's dz = 0.60"
    assert page.result_details.isVisibleTo(page)
    assert page.magnitude_label.text() == "Conventional magnitude: Medium"
    assert "this model reaches 80% power" in page.plain_language_label.text()
    assert "repeating the same study many times" in page.plain_language_label.text()
    assert "about 80% of the time" in page.plain_language_label.text()
    assert "would not prove that no effect exists" in page.plain_language_label.text()
    assert "24 analyzable participants" in page.assumption_summary_label.text()
    assert "two-sided paired/one-sample t-test" in page.assumption_summary_label.text()
    assert page.reporting_label.isVisibleTo(page)
    assert not page.equivalent_label.isVisibleTo(page)
    for label in (page.plain_language_label, page.reporting_label):
        qtbot.waitUntil(lambda label=label: label.height() >= label.heightForWidth(label.width()))

    page.sample_size_spin.setValue(30)

    assert page.result_banner.text() == "Set the assumptions and select Calculate."
    assert not page.result_details.isVisibleTo(page)
    assert page.reporting_label.text() == ""


def test_rm_anova_result_and_reset(qtbot) -> None:
    page = _build_page(qtbot)

    page.analysis_combo.setCurrentIndex(page.RM_ANOVA)
    assert page.conditions_spin.value() == 2
    assert page.rois_spin.value() == 1
    assert page.effect_target_combo.currentIndex() == page.CONDITION_EFFECT
    assert page.measurements_spin.value() == 2
    qtbot.mouseClick(page.calculate_button, Qt.LeftButton)

    assert page.design_stack.currentIndex() == page.RM_ANOVA
    assert page.result_banner.text() == "Cohen's f = 0.30"
    assert page.magnitude_label.text() == "Conventional magnitude: Medium"
    assert page.equivalent_label.text() == "Equivalent eta-squared: 0.082"
    assert page.equivalent_label.isVisibleTo(page)
    assert "2 repeated measurements" in page.assumption_summary_label.text()

    qtbot.mouseClick(page.reset_button, Qt.LeftButton)

    assert page.analysis_combo.currentIndex() == page.PAIRED_TEST
    assert page.sample_size_spin.value() == 24
    assert page.result_banner.text() == "Set the assumptions and select Calculate."
    assert not page.result_details.isVisibleTo(page)


def test_fpvs_design_inputs_derive_repeated_measurements(qtbot) -> None:
    page = _build_page(qtbot)
    page.analysis_combo.setCurrentIndex(page.RM_ANOVA)
    page.conditions_spin.setValue(4)
    page.rois_spin.setValue(3)

    page.effect_target_combo.setCurrentIndex(page.CONDITION_EFFECT)
    assert page.measurements_spin.value() == 4
    assert "ROIs are assumed averaged" in page.measurement_explanation.text()

    page.effect_target_combo.setCurrentIndex(page.ROI_EFFECT)
    assert page.measurements_spin.value() == 3
    assert "Conditions are assumed averaged" in page.measurement_explanation.text()

    page.effect_target_combo.setCurrentIndex(page.OMNIBUS_CELLS)
    assert page.measurements_spin.value() == 12
    assert "not interaction power" in page.measurement_explanation.text()
    assert page.assumption_guidance.property("statusVariant") == "warning"
    assert "does not isolate condition, ROI, or interaction power" in (
        page.assumption_guidance.text()
    )


def test_invalid_measurement_count_and_dynamic_bounds_are_explained(qtbot) -> None:
    page = _build_page(qtbot)
    page.analysis_combo.setCurrentIndex(page.RM_ANOVA)
    assert page.epsilon_spin.minimum() == pytest.approx(1.00)
    page.conditions_spin.setValue(1)

    assert page.measurements_spin.value() == 1
    assert not page.calculate_button.isEnabled()
    assert page.assumption_guidance.property("statusVariant") == "error"
    assert "at least two repeated measurements" in page.assumption_guidance.text()

    page.conditions_spin.setValue(4)

    assert page.calculate_button.isEnabled()
    assert page.epsilon_spin.minimum() == pytest.approx(0.34)
    assert page.correlation_spin.minimum() == pytest.approx(-0.33)

    page.conditions_spin.setValue(12)

    assert page.epsilon_spin.minimum() == pytest.approx(0.10)
    assert page.correlation_spin.minimum() == pytest.approx(-0.09)


def test_result_affecting_inputs_clear_stale_output(qtbot) -> None:
    page = _build_page(qtbot)
    paired_changes = (
        lambda: page.sample_size_spin.setValue(30),
        lambda: page.power_spin.setValue(0.85),
        lambda: page.alpha_spin.setValue(0.04),
        lambda: page.alternative_combo.setCurrentIndex(1),
    )
    for change in paired_changes:
        page.reset_defaults()
        page.calculate()
        change()
        assert page.result_banner.text() == "Set the assumptions and select Calculate."
        assert not page.result_details.isVisibleTo(page)

    rm_changes = (
        (lambda: None, lambda: page.correlation_spin.setValue(0.60)),
        (
            lambda: page.conditions_spin.setValue(3),
            lambda: page.epsilon_spin.setValue(0.75),
        ),
        (lambda: None, lambda: page.conditions_spin.setValue(3)),
        (
            lambda: None,
            lambda: page.effect_target_combo.setCurrentIndex(page.OMNIBUS_CELLS),
        ),
    )
    for setup, change in rm_changes:
        page.reset_defaults()
        page.analysis_combo.setCurrentIndex(page.RM_ANOVA)
        setup()
        page.calculate()
        change()
        assert page.result_banner.text() == "Set the assumptions and select Calculate."
        assert not page.result_details.isVisibleTo(page)


def test_one_sided_choice_shows_directional_warning(qtbot) -> None:
    page = _build_page(qtbot)
    page.alternative_combo.setCurrentIndex(1)

    assert page.calculate_button.isEnabled()
    assert page.assumption_guidance.property("statusVariant") == "warning"
    assert "before examining the data" in page.assumption_guidance.text()
    assert "opposite direction" in page.assumption_guidance.text()

    qtbot.mouseClick(page.calculate_button, Qt.LeftButton)

    assert page.assumption_guidance.isVisibleTo(page)
    assert page.result_details.isVisibleTo(page)


def test_calculation_error_clears_previous_result(qtbot) -> None:
    page = _build_page(qtbot)
    page.analysis_combo.setCurrentIndex(page.RM_ANOVA)
    qtbot.mouseClick(page.calculate_button, Qt.LeftButton)
    assert page.result_banner.text() == "Cohen's f = 0.30"

    page.measurements_spin.setValue(1)
    page.calculate()

    assert page.validation_banner.isVisibleTo(page)
    assert "at least 2" in page.validation_banner.text()
    assert page.result_banner.text() == "Set the assumptions and select Calculate."
    assert not page.result_details.isVisibleTo(page)
    assert page.reporting_label.text() == ""


def test_info_dialog_explains_repeated_measurement_derivation(qtbot) -> None:
    page = _build_page(qtbot)
    dialog = ToolInfoDialog(SENSITIVITY_ANALYSIS_TOOL_INFO, page)
    qtbot.addWidget(dialog)
    text = "\n".join(browser.toPlainText() for browser in dialog.browsers)

    assert page.tool_info_button.toolTip() == "About Sensitivity Analysis"
    assert dialog.tab_widget is not None
    assert dialog.tab_widget.count() == 6
    assert dialog.tab_widget.tabText(0) == "Quick Guide"
    assert dialog.tab_widget.tabText(1) == "FPVS Design"
    assert dialog.tab_widget.tabText(3) == "Mixed Models"
    assert dialog.tab_widget.tabText(5) == "Methods"
    assert dialog.minimumWidth() == 600
    assert "Sample size (N) is the number of participants" in text
    assert "measurements = conditions × ROIs" in text
    assert "does not isolate the condition effect" in text
    assert "Green and MacLeod (2016)" in text
    assert "10.1111/2041-210X.12504" in text
    assert "idealized design-sensitivity analysis" in text
    assert "does not validate" in text
    assert "10,000-study confirmation" in text
    assert "hidden random seed" in text
    assert "neutral default" in text
    assert "usually has little effect" in text
    assumptions_text = dialog.browsers[2].toPlainText()
    assert "Cohen's d: 0.20 small, 0.50 medium, and 0.80 large" in assumptions_text
    assert "Cohen's f: 0.10 small, 0.25 medium, and 0.40 large" in assumptions_text
    assert "conventional labels are reference points" in assumptions_text
    assert "descriptive reference points only" not in assumptions_text
    assert "do not apply to that simulation" in assumptions_text


def test_lmm_mode_exposes_supported_model_and_validation(qtbot) -> None:
    page = _build_page(qtbot)
    page.analysis_combo.setCurrentIndex(page.LMM_SIMULATION)

    assert page.design_stack.currentIndex() == page.LMM_SIMULATION
    assert page.calculate_button.text() == "Run Simulation"
    assert page.lmm_sample_size_spin.value() == 0
    assert page.lmm_conditions_spin.value() == 0
    assert page.lmm_rois_spin.value() == 0
    for required_input in (
        page.lmm_sample_size_spin,
        page.lmm_conditions_spin,
        page.lmm_rois_spin,
    ):
        assert required_input.text() == ""
        assert required_input.lineEdit().placeholderText() == "Enter value"
        assert required_input.buttonSymbols() == QSpinBox.NoButtons
    assert page.lmm_correlation_spin.value() == pytest.approx(0.50)
    assert page.lmm_simulations_spin.value() == 10_000
    assert page.lmm_tabs.count() == 2
    assert page.lmm_tabs.tabText(0) == "Design"
    assert page.lmm_tabs.tabText(1) == "Advanced"
    assert page.lmm_tabs.currentIndex() == 0
    assert page.result_banner.text() == "Set the assumptions and select Run Simulation."
    assert page.lmm_design_panel.minimumHeight() == page.lmm_advanced_panel.minimumHeight()
    assert page.lmm_design_panel.minimumHeight() > 0
    assert page.lmm_design_panel.isAncestorOf(page.lmm_sample_size_spin)
    assert page.lmm_design_panel.isAncestorOf(page.lmm_target_combo)
    assert page.lmm_advanced_panel.isAncestorOf(page.lmm_correlation_spin)
    assert page.lmm_advanced_panel.isAncestorOf(page.lmm_simulations_spin)
    assert "not an FPVS-derived estimate" in page.lmm_correlation_spin.toolTip()
    assert not hasattr(page, "lmm_seed_spin")
    assert 0 <= page._lmm_config().seed <= 2_147_483_647
    assert page.sample_size_label.isHidden()
    assert page.sample_size_spin.isHidden()
    assert not page.calculate_button.isEnabled()
    assert "at least 3 analyzable participants" in page.assumption_guidance.text()

    page.lmm_sample_size_spin.setValue(24)
    page.lmm_conditions_spin.setValue(4)
    page.lmm_rois_spin.setValue(3)

    assert page.calculate_button.isEnabled()
    assert "Idealized design sensitivity" in page.assumption_guidance.text()
    assert "Monte Carlo" in page.assumption_guidance.text()

    page.lmm_rois_spin.setValue(1)

    assert not page.calculate_button.isEnabled()
    assert page.assumption_guidance.property("statusVariant") == "error"
    assert "2 conditions, and 2 ROIs" in page.assumption_guidance.text()

    page.lmm_tabs.setCurrentIndex(1)
    page.reset_defaults()
    assert page.lmm_tabs.currentIndex() == 0
    assert page.lmm_sample_size_spin.value() == 0
    assert page.lmm_conditions_spin.value() == 0
    assert page.lmm_rois_spin.value() == 0


def test_lmm_seed_is_randomized_per_window_and_not_resettable(qtbot, monkeypatch) -> None:
    generated = iter((101, 202))
    monkeypatch.setattr(
        "Tools.Sensitivity_Analysis.gui._new_lmm_seed",
        lambda: next(generated),
    )

    first = _build_page(qtbot)
    second = _build_page(qtbot)

    assert first._lmm_config().seed == 101
    assert second._lmm_config().seed == 202
    first.reset_defaults()
    assert first._lmm_config().seed == 101


def test_lmm_result_reports_simulation_uncertainty_without_cohen_labels(qtbot) -> None:
    page = _build_page(qtbot)
    page.analysis_combo.setCurrentIndex(page.LMM_SIMULATION)
    page.lmm_sample_size_spin.setValue(24)
    page.lmm_conditions_spin.setValue(4)
    page.lmm_rois_spin.setValue(3)
    result = LmmSensitivityResult(
        effect_size=0.72,
        estimated_power=0.805,
        power_ci_low=0.765,
        power_ci_high=0.840,
        simulations=400,
        successful_fits=390,
        failed_fits=10,
        singular_fits=4,
        target="interaction",
        seed=2026,
    )

    page._show_lmm_result(result)

    assert page.result_banner.text() == "Standardized contrast = 0.72"
    assert page.result_details.isVisibleTo(page)
    assert "residual-SD units" in page.magnitude_label.text()
    assert "80.5%" in page.equivalent_label.text()
    assert "Monte Carlo interval" in page.equivalent_label.text()
    assert "does not validate the fit of a model to observed data" in (
        page.plain_language_label.text()
    )
    assert "seed = 2026" in page.assumption_summary_label.text()
    assert "390/400 final models converged" in page.reporting_label.text()
    assert "No universal small, medium, or large benchmarks" in (
        page.benchmark_label.text()
    )


def test_lmm_below_target_confirmation_is_shown_as_unresolved(qtbot) -> None:
    page = _build_page(qtbot)
    page.analysis_combo.setCurrentIndex(page.LMM_SIMULATION)
    page.lmm_sample_size_spin.setValue(24)
    page.lmm_conditions_spin.setValue(4)
    page.lmm_rois_spin.setValue(3)
    result = LmmSensitivityResult(
        effect_size=0.55,
        estimated_power=0.79,
        power_ci_low=0.78,
        power_ci_high=0.80,
        simulations=10_000,
        successful_fits=10_000,
        failed_fits=0,
        singular_fits=0,
        target="condition",
        seed=2026,
        target_power_met=False,
    )

    page._on_lmm_completed(result)

    assert page.simulation_status.property("statusVariant") == "warning"
    assert "remained below the requested power" in page.simulation_status.text()


def test_lmm_worker_emits_progress_and_completion(qtbot) -> None:
    config = LmmSensitivityConfig(
        sample_size=24,
        conditions=2,
        rois=2,
        target="condition",
        simulations=100,
    )
    expected = LmmSensitivityResult(
        effect_size=0.50,
        estimated_power=0.80,
        power_ci_low=0.71,
        power_ci_high=0.87,
        simulations=100,
        successful_fits=100,
        failed_fits=0,
        singular_fits=0,
        target="condition",
        seed=2026,
    )

    def fake_runner(config, *, progress, should_cancel):
        assert config.sample_size == 24
        assert not should_cancel()
        progress(50, "Testing")
        return expected

    worker = LmmSensitivityWorker(config, runner=fake_runner)
    progress_events = []
    completed = []
    worker.progress.connect(lambda percent, text: progress_events.append((percent, text)))
    worker.completed.connect(completed.append)

    with qtbot.waitSignal(worker.finished):
        worker.run()

    assert progress_events == [(50, "Testing")]
    assert completed == [expected]


@pytest.mark.parametrize("analysis_type", [0, 1, 2])
def test_embedded_surface_fits_workspace_without_page_scrolling(qtbot, analysis_type) -> None:
    page = _build_page(qtbot)
    page.resize(1220, 780)
    page.analysis_combo.setCurrentIndex(analysis_type)
    qtbot.wait(30)
    inputs = page.findChild(QWidget, "sensitivity_inputs")
    results = page.findChild(QWidget, "sensitivity_results")

    assert page.width() == 1220
    assert page.height() == 780
    assert page.findChildren(QScrollArea) == []
    assert page.findChildren(SectionCard) == []
    for section in (inputs, results):
        assert section is not None and section.width() >= 350
        assert page.rect().contains(section.geometry())
        assert section.minimumSizeHint().height() <= section.height()
    assert not page.result_details.isVisibleTo(page)
    for button in (page.calculate_button, page.reset_button):
        assert button.isVisibleTo(page)
        assert page.rect().contains(button.mapTo(page, button.rect().bottomRight()))
    assert page.findChild(QWidget, "sensitivity_disclaimer") is None
