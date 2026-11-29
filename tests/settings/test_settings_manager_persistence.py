from __future__ import annotations

import builtins
import configparser
import copy
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from Main_App.settings import settings_manager as module
from Main_App.settings.appearance import read_saved_appearance_mode
from Main_App.settings.settings_manager import DEFAULTS, SettingsManager


def _seed(path: Path) -> SettingsManager:
    manager = SettingsManager(str(path))
    manager.set_roi_pairs([("Central", ["CZ"]), ("Test ROI", ["OZ"])])
    manager.save()
    return manager


@pytest.mark.parametrize("failure", ["syntax", "interpolation", "roi_json"])
def test_damaged_preferences_can_be_recovered_with_original_bytes(tmp_path, failure):
    path = tmp_path / "settings.ini"
    contents = {
        "syntax": b"[paths]\r\nprojectsRoot=C:/Study\r\n[appearance\r\n",
        "interpolation": b"[rois]\nnames=%(unknown)s\n",
        "roi_json": b"[rois]\nnames_format=json\nnames=123\n",
    }[failure]
    path.write_bytes(contents)
    with pytest.raises(module.UnreadableSettingsError) as error:
        SettingsManager(str(path))
    assert path.read_bytes() == contents
    assert list(tmp_path.iterdir()) == [path]
    module.recover_unreadable_settings(error.value)
    backup, = tmp_path.glob("settings-recovery-*.ini")
    assert backup.read_bytes() == contents
    assert SettingsManager(str(path)).get("rois", "names") == DEFAULTS["rois"]["names"]
    module.recover_unreadable_settings(error.value)
    assert list(tmp_path.glob("settings-recovery-*.ini")) == [backup]


def test_settings_recovery_honors_a_manual_repair(tmp_path):
    path = tmp_path / "settings.ini"
    path.write_bytes(b"broken")
    with pytest.raises(module.UnreadableSettingsError) as error:
        SettingsManager(str(path))
    repaired = b"[appearance]\nmode=Light\n"
    path.write_bytes(repaired)
    module.recover_unreadable_settings(error.value)
    assert path.read_bytes() == repaired
    assert list(tmp_path.iterdir()) == [path]


def test_unreadable_legacy_preferences_stay_in_place_after_recovery(tmp_path, monkeypatch):
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path / "current"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setattr(SettingsManager, "_migrate_legacy_qt_settings", lambda self: False)
    legacy = module.legacy_settings_file()
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"[unfinished")
    with pytest.raises(module.UnreadableSettingsError) as error:
        SettingsManager()
    module.recover_unreadable_settings(error.value)
    assert legacy.read_bytes() == b"[unfinished"
    assert SettingsManager().get("rois", "names") == DEFAULTS["rois"]["names"]


def test_failed_settings_backup_preserves_source(tmp_path, monkeypatch):
    path = tmp_path / "settings.ini"
    path.write_bytes(b"damaged file")
    with pytest.raises(module.UnreadableSettingsError) as error:
        SettingsManager(str(path))

    def fail_copy(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(module.shutil, "copyfileobj", fail_copy)
    with pytest.raises(OSError, match="disk full"):
        module.recover_unreadable_settings(error.value)
    assert path.read_bytes() == b"damaged file"
    assert list(tmp_path.iterdir()) == [path]


def test_import_rejects_unresolvable_preference_before_installing_it(tmp_path):
    path = tmp_path / "settings.ini"
    manager = _seed(path)
    previous = path.read_bytes()
    incoming = tmp_path / "bad.ini"
    incoming.write_text("[rois]\nnames=%(missing)s\n", encoding="utf-8")
    with pytest.raises(configparser.InterpolationError):
        manager.load_from(str(incoming))
    assert path.read_bytes() == previous


def test_incomplete_imported_event_mapping_does_not_shift_later_codes(tmp_path):
    path = tmp_path / "settings.ini"
    path.write_text("[events]\nlabels=Faces,Objects,Places\nids=1,,3\n", encoding="utf-8")
    assert SettingsManager(str(path)).get_event_pairs() == [("Faces", "1"), ("Places", "3")]


@pytest.mark.parametrize("ext", ["ini", "json"])
def test_literal_project_path_survives_save_export_and_reopen(tmp_path: Path, ext: str) -> None:
    settings_path = tmp_path / "settings.ini"
    project = str(tmp_path / "視覚 50% (%(contrast)s)")
    manager = SettingsManager(str(settings_path))
    manager.set_project_root(project)
    manager.set_recent_projects([project])
    manager.save()
    restored = SettingsManager(str(settings_path))
    assert restored.get_project_root() == project
    assert restored.get_recent_projects() == [project]
    assert "視覚" in settings_path.read_text(encoding="utf-8")

    exported = tmp_path / f"preferences.{ext}"
    restored.export(str(exported))
    restored.reset()
    restored.load_from(str(exported))
    assert restored.get_project_root() == project
    assert restored.get_recent_projects() == [project]


def test_legacy_local_encoding_survives_save_and_standalone_appearance_read(tmp_path, monkeypatch):
    from Main_App.settings import settings_paths

    monkeypatch.setenv("FPVS_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(settings_paths.locale, "getencoding", lambda: "cp1252")
    path = settings_paths.app_settings_file()
    path.write_bytes("[appearance]\nmode=Dark\n[paths]\nprojectsRoot=C:/Étude\n".encode("cp1252"))
    assert read_saved_appearance_mode() == "Dark"
    manager = SettingsManager(str(path))
    assert manager.get_project_root() == "C:/Étude"
    manager.set("debug", "enabled", "True")
    manager.save()
    assert "Étude" in path.read_text(encoding="utf-8")
    assert read_saved_appearance_mode() == "Dark"


@pytest.mark.parametrize(("stored", "effective"), [
    (None, "Auto"), ("System", "Auto"), ("light", "Light"),
    ("Dark", "Dark"), ("Auto", "Auto"), ("unsupported", "Auto"),
])
def test_appearance_mode_reads_defaults_and_legacy_values(tmp_path, stored, effective):
    path = tmp_path / "settings.ini"
    if stored is not None:
        path.write_text(f"[appearance]\nmode = {stored}\n", encoding="utf-8")
    manager = SettingsManager(str(path))
    assert manager.get_appearance_mode() == effective
    if stored is None:
        assert not path.exists()
    else:
        assert path.read_text(encoding="utf-8") == f"[appearance]\nmode = {stored}\n"


@pytest.mark.parametrize(("selected", "stored"), [
    ("Light", "Light"), (" dark ", "Dark"), ("Auto", "Auto"), ("System", "Auto"),
])
def test_appearance_mode_persists_canonical_value(tmp_path, selected, stored):
    path = tmp_path / "settings.ini"
    manager = SettingsManager(str(path))
    manager.set_appearance_mode(selected)
    manager.save()
    reloaded = SettingsManager(str(path))
    assert reloaded.get("appearance", "mode") == stored
    assert reloaded.get_appearance_mode() == stored


def test_standalone_appearance_reader_does_not_create_or_migrate_config(tmp_path, monkeypatch):
    config_home = tmp_path / "toolbox"
    monkeypatch.setenv("FPVS_CONFIG_HOME", str(config_home))
    assert read_saved_appearance_mode() == "Auto"
    assert not config_home.exists()

    path = config_home / "settings" / "settings.ini"
    path.parent.mkdir(parents=True)
    for stored, effective in (("Dark", "Dark"), ("Light", "Light"), ("System", "Auto")):
        source = f"[appearance]\nmode = {stored}\n"
        path.write_text(source, encoding="utf-8")
        assert read_saved_appearance_mode() == effective
        assert path.read_text(encoding="utf-8") == source


@pytest.mark.parametrize("existing_ini", [False, True])
def test_global_geometry_defaults_match_new_projects_and_loader_fallbacks(
    tmp_path: Path, existing_ini: bool,
) -> None:
    from Main_App.io.load_utils import (
        _resolve_electrode_mapping_profile,
        _resolve_electrode_montage,
    )
    from Main_App.projects.preprocessing_settings import (
        PREPROCESSING_DEFAULTS,
        new_project_preprocessing_settings,
        normalize_preprocessing_settings,
    )
    from Main_App.projects.project import Project

    expected = {
        "electrode_montage": "biosemi64",
        "electrode_mapping_profile": "anatomical_labels",
    }
    path = tmp_path / "settings.ini"
    if existing_ini:
        path.write_text("[preprocessing]\nlow_pass = 45\n", encoding="utf-8")
    manager = SettingsManager(str(path))
    for settings in (
        DEFAULTS["preprocessing"], PREPROCESSING_DEFAULTS,
        normalize_preprocessing_settings({}), new_project_preprocessing_settings(),
    ):
        assert {key: settings[key] for key in expected} == expected
    assert {key: manager.get("preprocessing", key) for key in expected} == expected
    manager.save()
    reloaded = SettingsManager(str(path))
    assert {key: reloaded.get("preprocessing", key) for key in expected} == expected
    if existing_ini:
        assert reloaded.get("preprocessing", "low_pass") == "45"

    project = Project.load(tmp_path / "Project")
    assert {key: project.preprocessing[key] for key in expected} == expected
    project.save()
    saved_project = Project.load(project.project_root)
    assert {key: saved_project.preprocessing[key] for key in expected} == expected
    assert _resolve_electrode_montage(None) == expected["electrode_montage"]
    assert _resolve_electrode_mapping_profile(None) == expected["electrode_mapping_profile"]


def test_unrelated_stale_save_cannot_restore_deleted_roi(tmp_path: Path) -> None:
    path = tmp_path / "settings.ini"
    editor = _seed(path)
    stale = SettingsManager(str(path))
    editor.set_roi_pairs([("Central", ["CZ"])])
    editor.save()

    stale.set("updates", "last_checked_utc", "2026-09-07T13:40:36Z")
    stale.save()
    stale.set("paths", "output_folder", "new-output-folder")
    stale.save()

    saved = SettingsManager(str(path))
    assert saved.get_roi_pairs() == [("Central", ["CZ"])]
    assert stale.get_roi_pairs() == saved.get_roi_pairs()
    assert saved.get("updates", "last_checked_utc") == "2026-09-07T13:40:36Z"
    assert saved.get("paths", "output_folder") == "new-output-folder"


@pytest.mark.parametrize("existing_ini", [False, True])
def test_retired_defaults_are_preserved_only_when_present_in_ini(
    tmp_path: Path, existing_ini: bool,
) -> None:
    path = tmp_path / "settings.ini"
    retired = {
        "appearance": {"theme": "legacy"},
        "paths": {"data_folder": "old-recordings"},
        "gui": {
            "main_size": "750x920", "stats_size": "700x650",
            "resizer_size": "600x600", "advanced_size": "500x500",
        },
        "visualization": {
            "threshold": "0.0", "surface_opacity": "0.5",
            "time_index_ms": "100", "show_brain_mesh": "True",
        },
    }
    if existing_ini:
        path.write_text("\n".join(
            f"[{section}]\n" + "\n".join(f"{key} = {value}" for key, value in options.items())
            for section, options in retired.items()
        ), encoding="utf-8")

    manager = SettingsManager(str(path))
    manager.set("paths", "output_folder", "analysis-outputs")
    manager.save()
    saved = SettingsManager(str(path))
    assert saved.get("paths", "output_folder") == "analysis-outputs"
    for section, options in retired.items():
        for key, value in options.items():
            assert saved.get(section, key, "missing") == (value if existing_ini else "missing")


def test_rollback_config_assignment_preserves_unrelated_newer_settings(tmp_path: Path) -> None:
    path = tmp_path / "settings.ini"
    editor = _seed(path)
    rollback = copy.deepcopy(editor.config)
    editor.set_roi_pairs([("Central", ["CZ"])])
    editor.save()
    other = SettingsManager(str(path))
    other.set("updates", "last_checked_utc", "new check")
    other.save()

    editor.config = rollback
    editor.save()

    saved = SettingsManager(str(path))
    assert saved.get_roi_pairs() == [("Central", ["CZ"]), ("Test ROI", ["OZ"])]
    assert saved.get("updates", "last_checked_utc") == "new check"


def test_concurrent_managers_merge_distinct_local_keys(tmp_path: Path) -> None:
    path = tmp_path / "settings.ini"
    _seed(path)
    managers = [SettingsManager(str(path)) for _ in range(8)]

    def save_one(index: int) -> None:
        managers[index].set("concurrent", f"value_{index}", str(index))
        managers[index].save()

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(save_one, range(8)))

    saved = SettingsManager(str(path))
    assert dict(saved.config.items("concurrent")) == {f"value_{index}": str(index) for index in range(8)}


def test_local_option_and_section_removal_survive_save_and_reload(tmp_path: Path) -> None:
    path = tmp_path / "settings.ini"
    manager = _seed(path)
    manager.set("extra", "first", "delete")
    manager.set("extra", "second", "keep")
    manager.set("retired", "value", "delete section")
    manager.save()
    stale = SettingsManager(str(path))
    manager.config.remove_option("extra", "first")
    manager.config.remove_section("retired")
    manager.save()

    stale.load()

    assert stale.get("extra", "first", "missing") == "missing"
    assert stale.get("extra", "second") == "keep"
    assert not stale.config.has_section("retired")


@pytest.mark.parametrize("operation", ["reset", "ini", "json"])
def test_reset_and_import_replace_stale_configuration(tmp_path: Path, operation: str) -> None:
    path = tmp_path / "settings.ini"
    manager = _seed(path)
    manager.set("obsolete", "value", "remove")
    manager.save()
    other = SettingsManager(str(path))
    other.set("newer", "value", "also replaced by explicit reset/import")
    other.save()

    if operation == "reset":
        manager.reset()
    else:
        imported = tmp_path / f"import.{operation}"
        imported.write_text(
            "[analysis]\nalpha=0.01\n" if operation == "ini"
            else json.dumps({"analysis": {"alpha": "0.01"}}),
        )
        manager.load_from(str(imported))

    saved = SettingsManager(str(path))
    assert not saved.config.has_section("obsolete")
    assert not saved.config.has_section("newer")
    assert saved.get("rois", "names") == DEFAULTS["rois"]["names"]
    assert saved.get("analysis", "alpha") == ("0.05" if operation == "reset" else "0.01")


@pytest.mark.parametrize("failure", ["missing", "permission"])
def test_failed_ini_import_preserves_saved_and_unsaved_settings(
    tmp_path: Path, monkeypatch, failure: str,
) -> None:
    path = tmp_path / "settings.ini"
    manager = _seed(path)
    original = path.read_bytes()
    manager.set("analysis", "alpha", "0.01")
    pending = module._config_values(manager.config)
    imported = tmp_path / "import.ini"
    error = FileNotFoundError
    if failure == "permission":
        imported.write_text("[analysis]\nalpha=0.10\n")
        real_open = builtins.open

        def deny_import(source, *args, **kwargs):
            if Path(source) == imported:
                raise PermissionError("blocked import")
            return real_open(source, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", deny_import)
        error = PermissionError

    with pytest.raises(error):
        manager.load_from(str(imported))

    assert path.read_bytes() == original
    assert module._config_values(manager.config) == pending


@pytest.mark.parametrize("ext", ["ini", "json"])
def test_export_to_current_directory_roundtrips_settings(
    tmp_path: Path, monkeypatch, ext: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    manager = _seed(tmp_path / "settings.ini")
    manager.set("analysis", "alpha", "0.01")
    exported = f"preferences.{ext}"

    manager.export(exported)

    assert (tmp_path / exported).is_file()
    imported = SettingsManager(str(tmp_path / "imported.ini"))
    imported.load_from(exported)
    assert imported.get("analysis", "alpha") == "0.01"
    assert imported.get_roi_pairs() == manager.get_roi_pairs()


@pytest.mark.parametrize("ext", ["ini", "json"])
def test_export_preserves_raw_interpolation_and_inherited_defaults(
    tmp_path: Path, ext: str,
) -> None:
    path = tmp_path / "settings.ini"
    path.write_text(
        "[DEFAULT]\nbase=original\n"
        "[custom]\nvalue=%(base)s/path\nprogress=100%%\n",
    )
    manager = SettingsManager(str(path))
    exported = tmp_path / f"preferences.{ext}"

    manager.export(str(exported))

    imported = SettingsManager(str(tmp_path / "imported.ini"))
    imported.load_from(str(exported))
    assert imported.config.get("custom", "value", raw=True) == "%(base)s/path"
    assert imported.get("custom", "progress") == "100%"
    assert "base" not in imported.config._sections["custom"]
    imported.config["DEFAULT"]["base"] = "updated"
    imported.save()
    restored = SettingsManager(str(tmp_path / "imported.ini"))
    assert restored.get("custom", "value") == "updated/path"


def test_failed_atomic_save_keeps_original_and_retryable_local_changes(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "settings.ini"
    manager = _seed(path)
    original = path.read_bytes()
    manager.set_roi_pairs([("Central", ["CZ"])])
    replace = module.os.replace

    def deny_replace(*_args) -> None:
        raise PermissionError("blocked replacement")

    monkeypatch.setattr(module.os, "replace", deny_replace)
    monkeypatch.setattr(module.time, "sleep", lambda _delay: None)
    with pytest.raises(PermissionError, match="blocked replacement"):
        manager.save()
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))

    monkeypatch.setattr(module.os, "replace", replace)
    manager.save()
    assert SettingsManager(str(path)).get_roi_pairs() == [("Central", ["CZ"])]


@pytest.mark.parametrize("operation", ["reset", "ini", "json"])
@pytest.mark.parametrize("failure", ["baseline", "fsync", "replace"])
def test_failed_reset_or_import_restores_live_settings(
    tmp_path: Path, monkeypatch, operation: str, failure: str,
) -> None:
    path = tmp_path / "settings.ini"
    manager = _seed(path)
    original = path.read_bytes()
    manager.set("analysis", "alpha", "0.01")
    prior_config = manager.config
    prior_values = module._config_values(prior_config)
    prior_baseline = copy.deepcopy(manager._saved_values)
    imported = tmp_path / f"import.{operation}"
    if operation != "reset":
        imported.write_text(
            "[analysis]\nalpha=0.10\n" if operation == "ini"
            else json.dumps({"analysis": {"alpha": "0.10"}}),
        )

    error_type = MemoryError if failure == "baseline" else OSError

    def fail(*_args) -> None:
        raise error_type("injected publication failure")

    with monkeypatch.context() as publication:
        if failure == "baseline":
            publication.setattr(module, "_config_values", fail)
        else:
            publication.setattr(module.os, failure, fail)
        with pytest.raises(error_type, match="injected publication failure"):
            if operation == "reset":
                manager.reset()
            else:
                manager.load_from(str(imported))

    assert path.read_bytes() == original
    assert manager.config is prior_config
    assert module._config_values(manager.config) == prior_values
    assert manager._saved_values == prior_baseline
    assert not list(tmp_path.glob("*.tmp"))

    # A later ordinary save must publish the user's pending edits, not the
    # imported/reset settings from the failed operation.
    manager.save()
    restored = SettingsManager(str(path))
    assert restored.get("analysis", "alpha") == "0.01"
    assert restored.get_roi_pairs() == manager.get_roi_pairs()


def test_atomic_save_retries_transient_permission_error(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "settings.ini"
    manager = _seed(path)
    manager.set_roi_pairs([("Central", ["CZ"])])
    replace = module.os.replace
    attempts = []
    delays = []
    native_locks = []
    sleep = module.time.sleep

    def transient_lock(source, target) -> None:
        attempts.append((source, target))
        if len(attempts) < 3:
            raise PermissionError("scanner lock")
        try:
            replace(source, target)
        except PermissionError as exc:
            native_locks.append(exc)
            raise

    def record_delay(delay) -> None:
        delays.append(delay)
        sleep(delay)

    monkeypatch.setattr(module.os, "replace", transient_lock)
    monkeypatch.setattr(module.time, "sleep", record_delay)
    manager.save()

    # Windows can add a genuine scanner lock to the two injected failures.
    assert len(attempts) == 3 + len(native_locks)
    assert delays == [0.01, 0.02, 0.05, 0.1, 0.1][:2 + len(native_locks)]
    assert SettingsManager(str(path)).get_roi_pairs() == [("Central", ["CZ"])]


def test_legacy_roi_migration_persists_against_loaded_baseline(tmp_path: Path) -> None:
    path = tmp_path / "settings.ini"
    path.write_text(
        f"[rois]\nnames={module._LEGACY_DEFAULT_ROI_NAMES}\n"
        f"electrodes={module._LEGACY_DEFAULT_ROI_ELECTRODES}\n"
        "[unrelated]\nvalue=preserved\n",
    )

    manager = SettingsManager(str(path))

    assert manager.get("rois", "names") == DEFAULTS["rois"]["names"]
    assert SettingsManager(str(path)).get("rois", "names") == DEFAULTS["rois"]["names"]
    assert manager.get("unrelated", "value") == "preserved"


def test_default_values_and_explicit_overrides_are_not_interpolated_or_duplicated(tmp_path: Path) -> None:
    path = tmp_path / "settings.ini"
    path.write_text("[DEFAULT]\nbase=one\n[custom]\nbase=explicit\nvalue=%(base)s/path\n")
    first = SettingsManager(str(path))
    second = SettingsManager(str(path))
    first.config["DEFAULT"]["base"] = "two"
    first.save()
    second.set("debug", "enabled", "True")
    second.save()

    saved = SettingsManager(str(path))
    assert saved.config.defaults()["base"] == "two"
    assert saved.get("custom", "value") == "explicit/path"
    assert saved.config.get("custom", "value", raw=True) == "%(base)s/path"
    assert "base" not in saved.config._sections["debug"]
