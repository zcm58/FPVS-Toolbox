from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]


def _source(relative_path: str) -> str:
    path = REPO_ROOT / relative_path
    source = path.read_text(encoding="utf-8")
    ast.parse(source, filename=str(path))
    return source


def test_settings_and_processing_inputs_carry_all_recording_qc_keys() -> None:
    settings_source = _source("src/Main_App/gui/settings_panel.py")
    inputs_source = _source("src/Main_App/gui/processing_inputs.py")
    canonical_keys = (
        "manual_removed_electrodes_by_recording",
        "manual_excluded_recordings",
        "manual_excluded_recording_conditions",
    )

    for key in canonical_keys:
        assert key in settings_source
        assert key in inputs_source
    assert "recording_rows=recording_rows" in settings_source
    assert "excluded_recording_conditions=" in _source("src/Main_App/gui/settings_post_processing.py")


def test_recording_qc_surfaces_disclose_visit_identity_and_fixed_order_risk() -> None:
    workflow_source = _source("src/Main_App/gui/preprocessing_qc_workflow.py")

    assert "Session / phase-at-visit" in workflow_source
    assert "Fixed visit order can confound phase and visit effects." in workflow_source
    assert "Participant (all visits)" in workflow_source
    assert "Missing / not registered" in _source(
        "src/Main_App/gui/recording_qc_identity.py"
    )


def test_embedded_repeated_qc_tables_use_compact_reachable_layout() -> None:
    workflow_source = _source("src/Main_App/gui/preprocessing_qc_workflow.py")

    assert workflow_source.count("compact_rows=True") >= 1
    assert "compact_rows=recording_mode" in workflow_source
    assert workflow_source.count("_install_preflight_cell_widget(") >= 4
    assert "widget.hide()" in workflow_source
    assert "horizontal_scroll.setValue(horizontal_scroll.minimum())" in workflow_source


def test_settings_exposes_project_owned_experimental_qc_without_legacy_mode() -> None:
    settings_source = _source("src/Main_App/gui/settings_panel.py")
    page_source = _source("src/Main_App/gui/settings_experimental_page.py")
    preprocessing_page_source = _source("src/Main_App/gui/settings_experimental_preprocessing_page.py")
    schema_source = _source("src/Main_App/projects/experimental_qc_settings.py")

    assert 'tabs.addTab(tab, "Experimental")' in page_source
    assert '"Off (recommended)"' in preprocessing_page_source
    assert '"On"' in preprocessing_page_source
    assert '"Manual list"' not in page_source + preprocessing_page_source
    assert "MANUAL_REMOVED_ELECTRODES_ENABLED_KEY" in settings_source
    assert "experimental_qc=validated_experimental_qc" in settings_source
    assert "project.update_experimental_qc_settings(experimental_qc)" in _source("src/Main_App/projects/settings_commit.py")
    assert "SUMMED_BCA_SCREENING_BRIEF_TEXT" in page_source
    assert "development experience and are not validated for every protocol" in (
        schema_source
    )
    assert "check does not remove data by itself" in schema_source


def test_expected_matrix_is_frozen_before_generated_outputs_are_changed() -> None:
    workflow_source = _source("src/Main_App/gui/processing_workflows.py")

    prepare_start = workflow_source.index("def _prepare_excel_outputs_for_plan(")
    callback_call = workflow_source.index("before_mutation()", prepare_start)
    first_cleanup = min(
        workflow_source.index("clean_managed_excel_root(", prepare_start),
        workflow_source.index("clean_participant_outputs(", prepare_start),
    )
    assert callback_call < first_cleanup
    start = workflow_source.index("def start_processing(")
    assert workflow_source.index("before_mutation=freeze_run", start) > start
    assert workflow_source.index("_freeze_expected_processing_matrix(", start) > start
    assert "save_expected_recording_condition_plan" in workflow_source


@pytest.mark.parametrize("concurrent_change", [False, True])
def test_start_rejects_unknown_or_concurrently_changed_preset_before_removing_outputs(
    tmp_path, monkeypatch, concurrent_change,
):
    from Main_App.gui import processing_workflows as workflow
    from Main_App.processing.processing_controller import RawFileInfo
    from Main_App.processing.processing_ledger import ProcessingInputState, ProcessingPlan
    from Main_App.projects.pipeline_presets import PRESET_KEY, preset_settings_snapshot
    from Main_App.projects.project import Project

    project = Project.load(tmp_path)
    project.save()
    prior_output = project.subfolders["excel"] / "Faces" / "P01_Faces_Results.fpvs"
    prior_output.parent.mkdir(parents=True, exist_ok=True)
    prior_output.write_bytes(b"previous complete result")
    other = Project.load(tmp_path) if concurrent_change else project
    other.manifest.setdefault("tools", {})[PRESET_KEY] = {
        "id": "toolbox_defaults", "version": 1 if concurrent_change else 99,
        "baseline": preset_settings_snapshot(other.manifest),
    }
    other.save(updated_tool_namespaces=(PRESET_KEY,))
    info = RawFileInfo(tmp_path / "P01.bdf", "P01")
    state = ProcessingInputState(info, "P01", "new", "", (prior_output,))
    plan = ProcessingPlan((state,), "fingerprint", ("Faces",), choice="reprocess_all")
    host = SimpleNamespace(_start_guard=Mock(), currentProject=project, parallel_mode="process",
                           save_folder_path=Mock(get=lambda: str(project.subfolders["excel"])),
                           _processing_timer=Mock(), _POLL_INTERVAL_MS=50, _validate_inputs=lambda: True,
                           validated_params={"event_id_map": {"Faces": 1}}, log=Mock())
    monkeypatch.setattr(workflow, "check_processing_inputs", lambda *_args, **_kwargs: plan)
    monkeypatch.setattr(workflow, "_choose_processing_plan", lambda *_args, **_kwargs: plan)
    monkeypatch.setattr(workflow, "additional_preflight_infos_for_chosen_scope", lambda *_args: [])
    monkeypatch.setattr(workflow.QMessageBox, "warning", lambda *_args: workflow.QMessageBox.Yes)
    error = Mock()
    monkeypatch.setattr(workflow.QMessageBox, "critical", error)
    freeze = Mock()
    monkeypatch.setattr(workflow, "_freeze_expected_processing_matrix", freeze)

    workflow.start_processing(host)

    assert ("another window" if concurrent_change else "Unsupported saved preset") in error.call_args.args[-1]
    freeze.assert_not_called()
    assert prior_output.read_bytes() == b"previous complete result"
    assert not host._run_active


def test_qc_workflow_can_extend_previously_approved_marker_plans() -> None:
    qc_source = _source("src/Main_App/gui/preprocessing_qc_workflow.py")
    assert "preserve_existing_plans: bool = False" in qc_source
    assert "_extended_review_inputs(" in qc_source
    assert 'params["_fpvs_preflight_event_plans_by_file"] = current_event_plans' in qc_source


@pytest.mark.parametrize("accepted", [False, True])
def test_additional_preflight_uses_current_settings_and_propagates_review_choice(tmp_path, accepted):
    from Main_App.gui.processing_workflows import _run_additional_preflight_for_chosen_scope
    from Main_App.processing.processing_controller import RawFileInfo
    from Main_App.processing.processing_ledger import ProcessingInputState, ProcessingPlan

    reviewed = RawFileInfo(tmp_path / "P1.bdf", "P1")
    new = RawFileInfo(tmp_path / "P2.bdf", "P2")
    states = tuple(ProcessingInputState(info, info.subject_id, "new", "", ()) for info in (reviewed, new))
    plan = ProcessingPlan(states, "fingerprint", ("Faces",))
    approvals = {reviewed.processing_id: {"reviewed": True}}
    settings = {"_fpvs_preflight_event_plans_by_file": approvals}
    event_map = {"Faces": 1}

    def review_with_current_events(_host, _infos, params, **_kwargs):
        assert params["event_id_map"] == event_map
        return accepted

    review = Mock(side_effect=review_with_current_events)
    host = SimpleNamespace(run_preprocessing_qc_workflow=review, log=Mock())

    assert _run_additional_preflight_for_chosen_scope(host, plan, settings, event_map) is accepted
    review.assert_called_once_with(host, (new,), settings, preserve_existing_plans=True)
    assert review.call_args.args[2] is settings
    assert "event_id_map" not in settings
    assert settings["_fpvs_preflight_event_plans_by_file"] == {reviewed.processing_id: {"reviewed": True}}

    approvals[new.processing_id] = {"reviewed": True}
    review.reset_mock()
    assert _run_additional_preflight_for_chosen_scope(host, plan, settings, event_map) is True
    review.assert_not_called()
