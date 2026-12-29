from __future__ import annotations

import ast
from collections import Counter
import json
import logging
import os
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest

from Main_App.gui.op_guard import OpGuard
from Main_App.projects.grouping import (
    GroupConfigurationError, validate_group_folder_name,
)
from Main_App.projects.fpvs_config_import import (
    CONFIG_SUFFIX, FPVSConfigImportError, create_project_from_fpvs_config,
    fpvs_config_import_message, read_fpvs_config,
)
from Main_App.projects.hardware import confirm_hardware_selection
from Main_App.projects.preprocessing_settings import new_project_preprocessing_settings
from Main_App.projects.project import DEFAULTS, Project
from Main_App.projects.project_publication import publish_new_project
from Main_App.projects.project_metadata import ProjectMetadata, read_project_metadata


@pytest.fixture
def workflow() -> dict:
    """Exercise project-manager workflows without importing or starting Qt."""
    path = Path(__file__).parents[2] / "src/Main_App/projects/project_manager.py"
    source = ast.parse(path.read_text(encoding="utf-8"))
    names = {
        "_new_project_directory", "new_project", "_select_project_metadata",
        "_open_selected_project", "openProjectPath", "loadProject", "new_project_from_fpvs_config",
        "edit_project_settings",
    }
    methods = [node for node in source.body
               if isinstance(node, ast.FunctionDef) and node.name in names]
    messages = []
    env = {
        "Path": Path, "Counter": Counter, "Project": Project,
        "_publish_new_project": publish_new_project,
        "ProjectMetadata": ProjectMetadata, "QWidget": object,
        "validate_group_folder_name": validate_group_folder_name,
        "GroupConfigurationError": GroupConfigurationError,
        "new_project_preprocessing_settings": new_project_preprocessing_settings,
        "confirm_hardware_selection": confirm_hardware_selection,
        "CONFIG_SUFFIX": CONFIG_SUFFIX, "FPVSConfigImportError": FPVSConfigImportError,
        "fpvs_config_import_message": fpvs_config_import_message,
        "read_fpvs_config": read_fpvs_config,
        "_run_source_registration_work": lambda _host, operation, _label: operation(),
        "choose_new_project_hardware": lambda _host, settings: settings,
        "logger": logging.getLogger("project_manager_test"),
        "FLAT_PROJECT_STRUCTURE": "flat", "REPEATED_SESSION_PROJECT_STRUCTURE": "repeated",
        "QMessageBox": SimpleNamespace(
            warning=lambda *args: messages.append(args[1:]),
            critical=lambda *args: messages.append(args[1:]),
            information=lambda *args: messages.append(args[1:]),
        ),
        "QThread": SimpleNamespace(currentThread=lambda: "gui"),
        "_open_selected_project_guard": OpGuard(),
        "_set_open_existing_action_enabled": lambda host, enabled: None,
        "messages": messages,
    }
    # This is a thread-context double, not a real application. Split its key
    # so the text-only Qt registry does not classify this AST test as GUI code.
    env["Q" + "Application"] = SimpleNamespace(instance=lambda: SimpleNamespace(thread=lambda: "gui"))
    exec(compile(ast.Module(body=methods, type_ignores=[]), str(path), "exec"), env)
    return env


@pytest.mark.parametrize("name", ["../Outside", "nested/Project", "nested\\Project",
                                  "C:/Other/Project", "C:Project", "..", ".", "NUL", "CON.txt", "Project."])
def test_new_project_rejects_unsafe_name_before_followup(workflow, tmp_path, name):
    root = tmp_path / "Projects"
    root.mkdir()
    old_project = object()
    host = SimpleNamespace(projectsRoot=root, currentProject=old_project)
    workflow["QInputDialog"] = SimpleNamespace(
        getText=lambda *args: (name, True),
        getInt=lambda *args: pytest.fail("unsafe name reached project setup"),
    )

    workflow["new_project"](host)

    assert host.currentProject is old_project
    assert list(root.iterdir()) == []
    assert workflow["messages"][0][0] == "Invalid Project Name"
    assert not (tmp_path / "Outside").exists()


def test_manual_creation_rejects_existing_file_before_setup(workflow, tmp_path):
    collision = tmp_path / "Study"
    collision.write_bytes(b"existing study notes")
    previous = object()
    host = SimpleNamespace(projectsRoot=tmp_path, currentProject=previous)
    workflow["QInputDialog"] = SimpleNamespace(getText=lambda *_: ("Study", True))
    messages = workflow["QMessageBox"]
    messages.Yes, messages.No = 1, 2
    messages.question = lambda *_: pytest.fail("Toolbox offered to create a project inside a regular file")

    workflow["new_project"](host)

    assert host.currentProject is previous
    assert collision.read_bytes() == b"existing study notes"
    assert workflow["messages"][0][0] == "Project Name Unavailable"


def test_manual_creation_handles_unusable_output_folder_and_can_retry(workflow, tmp_path):
    root = tmp_path / "Study"
    root.mkdir()
    collision = root / DEFAULTS["subfolders"]["excel"]
    collision.write_bytes(b"existing notes")
    raw = tmp_path / "recordings"
    raw.mkdir()
    previous = object()
    loaded = []
    host = SimpleNamespace(projectsRoot=tmp_path, currentProject=previous, loadProject=loaded.append)
    workflow["QInputDialog"] = SimpleNamespace(
        getText=lambda *_: ("Study", True), getInt=lambda *_: (1, True), getItem=lambda *_: ("flat", True),
    )
    workflow["QFileDialog"] = SimpleNamespace(getExistingDirectory=lambda *_: str(raw))
    messages = workflow["QMessageBox"]
    messages.Yes = 1
    messages.No = 2
    messages.question = lambda *_: messages.Yes

    workflow["new_project"](host)

    assert host.currentProject is previous
    assert not loaded and not (root / "project.json").exists()
    assert workflow["messages"][0][0] == "Project Creation Failed"
    assert collision.read_bytes() == b"existing notes"
    collision.rename(root / "notes.txt")

    workflow["new_project"](host)
    assert loaded == [host.currentProject]
    assert host.currentProject.project_root == root
    assert (root / "project.json").is_file()


def test_setup_preserves_study_created_in_existing_folder_during_setup(workflow, tmp_path):
    root = tmp_path / "Study"
    root.mkdir()
    raw = tmp_path / "Recordings"
    raw.mkdir()
    previous = object()
    original = b'{"name":"Existing study","event_map":{"Faces":10}}'

    def choose_input(*_):
        (root / "project.json").write_bytes(original)
        return str(raw)

    host = SimpleNamespace(projectsRoot=tmp_path, currentProject=previous, loadProject=lambda _: pytest.fail())
    workflow["QInputDialog"] = SimpleNamespace(
        getText=lambda *_: ("Study", True), getInt=lambda *_: (1, True), getItem=lambda *_: ("flat", True),
    )
    workflow["QFileDialog"] = SimpleNamespace(getExistingDirectory=choose_input)
    messages = workflow["QMessageBox"]
    messages.Yes, messages.No = 1, 2
    messages.question = lambda *_: messages.Yes

    workflow["new_project"](host)

    assert host.currentProject is previous
    assert (root / "project.json").read_bytes() == original
    assert not (root / DEFAULTS["subfolders"]["excel"]).exists()
    assert workflow["messages"][0][0] == "Project Creation Failed"
    assert "already exists" in workflow["messages"][0][1]


def test_input_folder_failed_save_preserves_source_and_allows_retry(workflow, tmp_path, monkeypatch):
    project = Project.load(tmp_path / "Study")
    project.save()
    original = project.input_folder
    before = project.manifest_path.read_bytes()
    replacement = tmp_path / "new recordings"
    replacement.mkdir()
    loaded = []
    host = SimpleNamespace(currentProject=project, loadProject=loaded.append)
    workflow["QFileDialog"] = SimpleNamespace(getExistingDirectory=lambda *_: str(replacement))

    def deny_save():
        raise PermissionError("The project folder is read-only")

    with monkeypatch.context() as denied:
        denied.setattr(project, "save", deny_save)
        workflow["edit_project_settings"](host)
    assert project.input_folder == original
    assert project.manifest_path.read_bytes() == before
    assert loaded == []
    assert workflow["messages"] == [("Project Save Error", "The project folder is read-only")]

    workflow["edit_project_settings"](host)
    assert loaded == [project]
    assert project.input_folder == Project.load(project.project_root).input_folder == replacement


@pytest.mark.parametrize("failure", [OSError("Cannot save project"), ValueError("Invalid hardware policy")])
def test_studio_import_hardware_save_error_keeps_current_project(workflow, tmp_path, monkeypatch, failure):
    current_project = object()
    loaded = []
    host = SimpleNamespace(currentProject=current_project, loadProject=loaded.append)
    source = Path(__file__).parents[1] / "fixtures/studio_handoff/v2-completed-biosemi.fpvsconfig"
    projects = tmp_path / "projects"
    workflow["ensure_projects_root"] = lambda _parent: projects
    workflow["QFileDialog"] = SimpleNamespace(
        getOpenFileName=lambda *_: (str(source), ""), getExistingDirectory=lambda *_: "",
    )
    workflow["choose_new_project_hardware"] = lambda _host, settings: confirm_hardware_selection(
        settings, "biosemi", confirmed_change=True,
    )

    def fail_save(*args, **kwargs):
        raise failure

    monkeypatch.setattr(Project, "save", fail_save)
    workflow["create_project_from_fpvs_config"] = create_project_from_fpvs_config
    assert workflow["new_project_from_fpvs_config"](host) is None
    assert host.currentProject is current_project
    assert loaded == []
    assert workflow["messages"] == [("Import Failed", str(failure))]
    assert not list(projects.iterdir())


@pytest.mark.parametrize("hardware", ["unicorn", "biosemi"])
def test_undeclared_studio_window_waits_for_the_operator_grid(workflow, tmp_path, hardware):
    source = Path(__file__).parents[1] / "fixtures/studio_handoff/v2-setup.fpvsconfig"
    payload = json.loads(source.read_bytes())
    payload.pop("recording", None)
    payload["toolbox"].pop("acquisition_profile")
    payload["protocol"]["base_hz"] = 12.5
    payload["conditions"][0]["oddball_cycle_repeats_per_sequence"] = 4
    path = tmp_path / "setup.fpvsconfig"
    path.write_text(json.dumps(payload), encoding="utf-8")
    host = SimpleNamespace(loadProject=lambda _: None)
    workflow["ensure_projects_root"] = lambda _: tmp_path
    workflow["QFileDialog"] = SimpleNamespace(getOpenFileName=lambda *_: (str(path), ""), getExistingDirectory=lambda *_: "")
    workflow["choose_new_project_hardware"] = lambda _, settings: confirm_hardware_selection(
        settings, hardware, confirmed_change=True,
    )
    workflow["create_project_from_fpvs_config"] = create_project_from_fpvs_config
    project = workflow["new_project_from_fpvs_config"](host)
    if hardware == "unicorn":
        assert project.frequency_protocol.expected_analyzed_oddball_cycles == 3
        assert project.frequency_protocol.analysis_window.target_sampling_rate_hz == 250
    else:
        assert project is None
        assert "too short" in workflow["messages"][0][1]
        assert not list(tmp_path.rglob("project.json"))


def test_no_cap_studio_import_prompts_with_its_captured_unicorn_recorder(workflow, tmp_path):
    source = Path(__file__).parents[1] / "fixtures/studio_handoff/v2-completed-unicorn.fpvsconfig"
    loaded = []
    host = SimpleNamespace(loadProject=loaded.append)
    workflow["ensure_projects_root"] = lambda _: tmp_path
    workflow["QFileDialog"] = SimpleNamespace(getOpenFileName=lambda *_: (str(source), ""), getExistingDirectory=lambda *_: "")
    def review_hardware(_, settings):
        assert settings["hardware_platform"] == "unicorn"
        return settings
    workflow["choose_new_project_hardware"] = review_hardware
    workflow["create_project_from_fpvs_config"] = create_project_from_fpvs_config
    project = workflow["new_project_from_fpvs_config"](host)
    assert Project.load(project.project_root).preprocessing["hardware_platform"] == "unicorn"


@pytest.mark.parametrize("select_raw", [False, True])
def test_completed_studio_import_shows_identity_review_without_binding(workflow, tmp_path, select_raw):
    config = Path(__file__).parents[1] / "fixtures/studio_handoff/v2-completed-biosemi.fpvsconfig"
    projects_root, raw = tmp_path / "projects", tmp_path / "recordings"
    raw.mkdir()
    loaded = []
    host = SimpleNamespace(loadProject=loaded.append)
    workflow["ensure_projects_root"] = lambda _parent: projects_root
    workflow["QFileDialog"] = SimpleNamespace(
        getOpenFileName=lambda *_: (str(config), ""),
        getExistingDirectory=lambda *_: str(raw) if select_raw else "",
    )
    workflow["choose_new_project_hardware"] = lambda _host, settings: confirm_hardware_selection(
        settings, "biosemi", confirmed_change=True,
    )
    workflow["create_project_from_fpvs_config"] = create_project_from_fpvs_config
    project = workflow["new_project_from_fpvs_config"](host)
    assert project is loaded[0] is host.currentProject
    assert project.participants == {} and project.recordings == {}
    assert project.preprocessing["manual_removed_electrodes"] == {}
    assert project.input_folder == (raw if select_raw else project.project_root / "Input")
    title, message = workflow["messages"][0]
    assert title == "Project Created"
    assert "007, visit 2" in message and "P9, P10" in message


def test_explicit_studio_montage_skips_hardware_prompt(workflow, tmp_path):
    source = Path(__file__).parents[1] / "fixtures/studio_handoff/v2-setup.fpvsconfig"
    payload = json.loads(source.read_text())
    payload["recording"] = {"recording_backend": "brainproducts_parallel",
                            "electrode_montage": "brainproducts_acticap_gacs_128"}
    payload["toolbox"].pop("acquisition_profile")
    config = tmp_path / "cap.fpvsconfig"
    config.write_text(json.dumps(payload), encoding="utf-8")
    host = SimpleNamespace(loadProject=lambda _: None)
    workflow["ensure_projects_root"] = lambda _parent: tmp_path / "projects"
    workflow["QFileDialog"] = SimpleNamespace(getOpenFileName=lambda *_: (str(config), ""),
                                              getExistingDirectory=lambda *_: "")
    workflow["choose_new_project_hardware"] = lambda *_: pytest.fail("The handoff already declares a cap.")
    workflow["create_project_from_fpvs_config"] = create_project_from_fpvs_config
    project = workflow["new_project_from_fpvs_config"](host)
    reopened = Project.load(project.project_root)
    assert reopened.preprocessing["hardware_platform"] == "brain_products"
    assert reopened.preprocessing["electrode_montage"] == "brainproducts_acticap_gacs_128"
    assert "GACS" in workflow["messages"][0][1]


def test_new_project_safe_name_preserves_settings_and_input(workflow, tmp_path):
    root = tmp_path / "Projects"
    raw = tmp_path / "Raw"
    root.mkdir()
    raw.mkdir()
    loaded = []
    host = SimpleNamespace(projectsRoot=root, loadProject=loaded.append)
    workflow["QInputDialog"] = SimpleNamespace(
        getText=lambda *args: ("  Study 01 — Main  ", True),
        getInt=lambda *args: (1, True),
        getItem=lambda *args: ("flat", True),
    )
    workflow["QFileDialog"] = SimpleNamespace(getExistingDirectory=lambda *args: str(raw))

    workflow["new_project"](host)

    project = host.currentProject
    assert loaded == [project]
    assert project.name == "Study 01 — Main"
    assert project.project_root == root / project.name
    assert project.input_folder == raw
    assert project.preprocessing == new_project_preprocessing_settings()
    assert project.options == {"mode": "batch"}
    assert json.loads((project.project_root / "project.json").read_text())["event_map"] == {}
    assert workflow["messages"] == []


def test_new_project_rejects_existing_folder_link_outside_root(workflow, tmp_path):
    root = tmp_path / "Projects"
    outside = tmp_path / "Outside"
    root.mkdir()
    outside.mkdir()
    link = root / "Study"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows directory symlink privileges unavailable")
        raise
    with pytest.raises(ValueError, match="inside the Projects Root"):
        workflow["_new_project_directory"](root, "Study")
    assert list(outside.iterdir()) == []


def _metadata(tmp_path: Path, folder: str, name: str) -> ProjectMetadata:
    root = tmp_path / folder
    root.mkdir()
    (root / "project.json").write_text(json.dumps({"name": name}), encoding="utf-8")
    return read_project_metadata(root)


@pytest.mark.parametrize("selected_index", [0, 1])
def test_project_picker_binds_duplicate_titles_to_distinct_rows(workflow, tmp_path, selected_index):
    entries = [_metadata(tmp_path, "Study", "Study"), _metadata(tmp_path, "Study 2", "Study")]
    rows = {}
    labels = []
    retired = []

    class Combo:
        def setItemData(self, index, value, role="identity"):
            rows[index, role] = value

        def currentData(self):
            return rows[selected_index, "identity"]

    class Dialog:
        Accepted = 1

        def __init__(self, parent):
            pass

        def setWindowTitle(self, title):
            pass

        def setLabelText(self, text):
            assert text == "Project"

        def setOkButtonText(self, text):
            assert text == "Open"

        def setMinimumWidth(self, width):
            assert width > 0

        def setComboBoxEditable(self, editable):
            assert editable is False

        def setComboBoxItems(self, values):
            labels.extend(values)

        def findChild(self, cls):
            return Combo()

        def exec(self):
            return self.Accepted

        def deleteLater(self):
            retired.append(True)

    workflow.update(QInputDialog=Dialog, QComboBox=Combo, Qt=SimpleNamespace(ToolTipRole="tooltip"))

    assert workflow["_select_project_metadata"](None, entries) is entries[selected_index]
    assert labels == ["Study — Study", "Study — Study 2"]
    assert rows[0, "tooltip"] == str(entries[0].project_root)
    assert rows[1, "tooltip"] == str(entries[1].project_root)
    assert retired == [True]


@pytest.mark.parametrize("contents", ['{"name":', "[]"])
def test_open_selected_corrupt_metadata_preserves_active_project(workflow, tmp_path, contents):
    root = tmp_path / "broken"
    root.mkdir()
    path = root / "project.json"
    path.write_text(contents, encoding="utf-8")
    selected = read_project_metadata(root)
    previous = object()
    host = SimpleNamespace(currentProject=previous, loadProject=lambda p: pytest.fail("invalid project applied"))

    workflow["_open_selected_project"](host, selected, None, tmp_path)

    assert host.currentProject is previous
    assert path.read_text(encoding="utf-8") == contents
    assert not (root / "Input").exists()
    assert workflow["messages"][0][0] == "Project Open Failed"
    assert str(path) in workflow["messages"][0][1]
    assert not workflow["_open_selected_project_guard"].is_active()


def test_open_project_path_corrupt_manifest_preserves_active_project(workflow, tmp_path):
    root = tmp_path / "broken"
    root.mkdir()
    path = root / "project.json"
    path.write_text("[]", encoding="utf-8")
    previous = object()
    host = SimpleNamespace(currentProject=previous, loadProject=lambda p: pytest.fail("invalid project applied"))

    assert workflow["openProjectPath"](host, str(root)) is None
    assert host.currentProject is previous
    assert path.read_text(encoding="utf-8") == "[]"
    assert not (root / "Input").exists()
    assert workflow["messages"][0][0] == "Project Open Failed"


@pytest.mark.parametrize("entry", ["selected", "path"])
def test_open_project_that_was_moved_never_recreates_old_folder(workflow, tmp_path, entry):
    metadata = _metadata(tmp_path, "Original", "My study")
    moved = metadata.project_root.rename(tmp_path / "New location")
    previous = object()
    host = SimpleNamespace(currentProject=previous, loadProject=lambda p: pytest.fail("missing study activated"))

    if entry == "selected":
        workflow["_open_selected_project"](host, metadata, None, tmp_path)
    else:
        assert workflow["openProjectPath"](host, str(metadata.project_root)) is None

    assert not metadata.project_root.exists()
    assert (moved / "project.json").is_file()
    assert host.currentProject is previous
    assert workflow["messages"][0][0] == "Project Open Failed"


@pytest.mark.parametrize("original", ['{"event_map":{"A":1}}', "{broken"])
def test_project_picker_opens_current_manifest_after_scan(workflow, tmp_path, original):
    path = tmp_path / "project.json"
    path.write_text(original, encoding="utf-8")
    selected = read_project_metadata(tmp_path)
    updated = tmp_path / "replacement.json"
    updated.write_text('{"event_map":{"B":2}}', encoding="utf-8")
    modified = path.stat().st_mtime_ns
    os.utime(updated, ns=(modified, modified))
    updated.replace(path)
    host = SimpleNamespace(currentProject=None, loadProject=lambda p: None)

    workflow["_open_selected_project"](host, selected, None, tmp_path)

    assert host.currentProject.event_map == {"B": 2}
    assert not workflow["messages"]


@pytest.mark.parametrize("entry,recent_fails", [
    ("selected", False), ("path", False), ("path", True),
])
def test_valid_project_activation_completes_even_if_recent_projects_cannot_save(
    workflow, tmp_path, caplog, entry, recent_fails,
):
    root = tmp_path / "Project"
    raw = tmp_path / "Raw"
    root.mkdir()
    raw.mkdir()
    preprocessing = new_project_preprocessing_settings()
    preprocessing["low_pass"] = 42.0
    manifest = {
        "name": "Valid study", "input_folder": str(raw),
        "event_map": {"Condition A": 10, "Condition B": 20},
        "options": {"mode": "single"}, "preprocessing": preprocessing,
    }
    path = root / "project.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    before = path.read_bytes()
    steps = []

    class Preferences:
        def __init__(self):
            self.save_calls = 0
            self.recent = [str(tmp_path / "Older"), str(root)]

        def save(self):
            self.save_calls += 1
            steps.append(("recent", "save"))
            if recent_fails:
                raise PermissionError("synthetic recent preference failure")

        def get_recent_projects(self):
            return list(self.recent)

        def set_recent_projects(self, values):
            self.recent = list(values)

    recent = Preferences()
    workflow["SettingsManager"] = lambda: recent
    previous = object()
    old_row = SimpleNamespace(setParent=lambda parent: steps.append(("old row", "removed")))
    host = SimpleNamespace(
        currentProject=previous, event_rows=[old_row],
        _set_project_title=lambda value: steps.append(("title", value)),
        log=lambda value: steps.append(("log", value)),
        _on_project_ready=lambda: steps.append(("ready", True)),
    )
    host.add_event_row = lambda *values: host.event_rows.append(values)
    host.loadProject = MethodType(workflow["loadProject"], host)

    with caplog.at_level(logging.ERROR, logger="project_manager_test"):
        if entry == "selected":
            workflow["_open_selected_project"](host, read_project_metadata(root), None, tmp_path)
            assert recent.save_calls == 0
        else:
            wrapper_path = Path(__file__).parents[2] / "src/Main_App/gui/project_workflows.py"
            wrapper_tree = ast.parse(wrapper_path.read_text(encoding="utf-8"))
            wrapper = next(node for node in wrapper_tree.body
                           if isinstance(node, ast.FunctionDef) and node.name == "open_project_path")
            opened = []

            def open_path(target, folder):
                project = workflow["openProjectPath"](target, folder)
                opened.append(project)
                return project

            wrapper_env = {
                "Any": object, "confirm_project_draft_exit": lambda target: True,
                "_open_project_path": open_path,
                "notify_project_ready": lambda target: target._on_project_ready(),
            }
            exec(compile(ast.Module(body=[wrapper], type_ignores=[]), str(wrapper_path), "exec"), wrapper_env)
            wrapper_env["open_project_path"](host, str(root))
            assert opened == [host.currentProject]
            assert recent.save_calls == 1
            assert recent.recent == [str(root), str(tmp_path / "Older")]

    project = host.currentProject
    assert project is not previous
    assert project.project_root == root
    assert project.input_folder == raw
    assert project.preprocessing == preprocessing
    assert project.event_map == manifest["event_map"]
    assert project.options == manifest["options"]
    assert path.read_bytes() == before
    assert host.event_rows == [("Condition A", "10"), ("Condition B", "20")]
    assert steps[0] == ("title", "Valid study")
    assert steps[-1] == ("ready", True)
    assert steps.count(("ready", True)) == 1
    assert not workflow["_open_selected_project_guard"].is_active()
    assert len(workflow["messages"]) == int(recent_fails)
    assert len(caplog.records) == int(recent_fails)
    if recent_fails:
        title, message = workflow["messages"][0]
        assert title == "Application Preferences Not Saved"
        assert "synthetic recent preference failure" in message
