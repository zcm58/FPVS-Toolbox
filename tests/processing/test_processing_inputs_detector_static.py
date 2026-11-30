from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


_ROOT = Path(__file__).resolve().parents[2]
_SOURCE_PATH = _ROOT / "src" / "Main_App" / "gui" / "processing_inputs.py"
_SOURCE = _SOURCE_PATH.read_text(encoding="utf-8")
_TREE = ast.parse(_SOURCE)
_WORKFLOW_PATH = (
    _ROOT / "src" / "Main_App" / "gui" / "preprocessing_qc_workflow.py"
)
_WORKFLOW_SOURCE = _WORKFLOW_PATH.read_text(encoding="utf-8")


def _function_source(name: str) -> str:
    node = next(
        candidate
        for candidate in _TREE.body
        if isinstance(candidate, ast.FunctionDef) and candidate.name == name
    )
    return ast.get_source_segment(_SOURCE, node) or ""


@pytest.mark.parametrize("answer, expected_mode", [("Yes", "auto"), ("No", "off")])
def test_processing_detector_retries_failed_save_before_accepting_choice(tmp_path, monkeypatch, answer, expected_mode):
    from Main_App.gui import processing_inputs
    from Main_App.projects import Project
    from Main_App.projects.preprocessing_settings import removed_electrode_detection_choice_requires_confirmation

    path = tmp_path / "project.json"
    before = b'{"name":"Historical","preprocessing":{"low_pass":45}}'
    path.write_bytes(before)
    project = Project.load(tmp_path)
    host = SimpleNamespace(currentProject=project, log=Mock())
    buttons = processing_inputs.QMessageBox.StandardButton
    question = Mock(return_value=getattr(buttons, answer))
    critical = Mock()
    monkeypatch.setattr(processing_inputs.QMessageBox, "question", question)
    monkeypatch.setattr(processing_inputs.QMessageBox, "critical", critical)

    with monkeypatch.context() as blocked:
        blocked.setattr("Main_App.projects.manifest_store._replace_manifest", Mock(side_effect=OSError("denied")))
        for _ in range(2):
            assert not processing_inputs._ensure_removed_electrode_detection_choice_ready(host)
            assert removed_electrode_detection_choice_requires_confirmation(project.preprocessing)
            assert path.read_bytes() == before
    assert critical.call_count == question.call_count == 2

    project.name = "Unrelated change"
    project.save()
    assert removed_electrode_detection_choice_requires_confirmation(Project.load(tmp_path).preprocessing)
    assert processing_inputs._ensure_removed_electrode_detection_choice_ready(host)
    assert processing_inputs._ensure_removed_electrode_detection_choice_ready(host)
    assert question.call_count == 3
    assert question.call_args.args[-1] == buttons.No
    assert Project.load(tmp_path).preprocessing["removed_electrode_detection_mode"] == expected_mode
    assert "_ensure_removed_electrode_detection_choice_ready(host)" in _function_source("validate_inputs")


def test_processing_params_require_choice_and_carry_manual_authority_metadata() -> None:
    builder = _function_source("build_validated_params")

    assert "require_removed_electrode_detection_choice_ready(normalized)" in builder
    assert "MANUAL_REMOVED_ELECTRODES_ENABLED_KEY" in builder
    assert '"removed_electrode_detection_choice_schema_version"' in builder
    assert '"removed_electrode_detection_choice_status"' in builder
    assert '"removed_electrode_detection_choice_source"' in builder


def test_removed_electrode_review_preserves_auto_or_off_mode() -> None:
    assert "_settings_with_reviewed_manual_removed_electrodes" in _WORKFLOW_SOURCE
    assert (
        "updated[MANUAL_REMOVED_ELECTRODES_ENABLED_KEY] = True"
        in _WORKFLOW_SOURCE
    )
    assert "REMOVED_ELECTRODE_DETECTION_MODE_MANUAL" not in _WORKFLOW_SOURCE
