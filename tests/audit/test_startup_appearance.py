"""Exercise the normal startup disclosure without loading the desktop."""

import os
import subprocess
import sys
from textwrap import dedent

import pytest

from tests import repo_root


def test_reporting_disclosure_starts_with_saved_appearance(tmp_path):
    path = tmp_path / "settings" / "settings.ini"
    path.parent.mkdir()
    path.write_text("[appearance]\nmode = Dark\n", encoding="utf-8")
    # Startup configures process-wide settings. Keep the launcher and its UI
    # substitutes in a fresh interpreter, independent of the test import order.
    script = dedent("""
        import sys
        from unittest.mock import ANY, Mock

        reporter = Mock()
        theme = Mock()
        disclosure = Mock()

        def check_disclosure(active_reporter):
            assert active_reporter is reporter
            theme.set_appearance_mode.assert_called_once_with(ANY, "Dark")

        disclosure.disclose_automatic_reporting.side_effect = check_disclosure
        sys.modules.update({
            "PySide6": Mock(), "PySide6.QtCore": Mock(), "PySide6.QtWidgets": Mock(),
            "Main_App.gui.theme": theme, "Main_App.gui.diagnostics_preferences": disclosure,
            "Main_App.gui.icons": Mock(), "Main_App.gui.main_window": Mock(),
        })
        sys.path.insert(0, "src")
        import main
        main.start_reporting = Mock(return_value=reporter)
        main.configure_logging = Mock()
        main.run_app()
        disclosure.disclose_automatic_reporting.assert_called_once_with(reporter)
    """)
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=repo_root(), capture_output=True, text=True,
        env={**os.environ, "FPVS_CONFIG_HOME": str(tmp_path), "FPVS_DEBUG": "0"}, timeout=30,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("recover", [False, True])
def test_launcher_offers_recovery_before_replacing_damaged_preferences(tmp_path, recover):
    source = tmp_path / "settings" / "settings.ini"
    source.parent.mkdir()
    contents = b"unfinished INI section ["
    source.write_bytes(contents)
    script = dedent("""
        import os
        import sys
        from unittest.mock import Mock

        sys.path.insert(0, "src")
        from Main_App.settings.settings_manager import SettingsManager

        accept = os.environ["ACCEPT_RECOVERY"] == "yes"
        prompt = Mock()
        prompt.confirm.return_value = accept
        widgets = Mock()
        window = Mock()
        def open_window():
            SettingsManager(os.path.join(os.environ["FPVS_CONFIG_HOME"], "settings", "settings.ini"))
            return window

        sys.modules.update({
            "PySide6.QtCore": Mock(), "PySide6.QtWidgets": widgets,
            "Main_App.gui.diagnostics_preferences": Mock(), "Main_App.gui.theme": Mock(),
            "Main_App.gui.icons": Mock(), "Main_App.gui.components.messages": prompt,
            "Main_App.gui.main_window": Mock(MainWindow=open_window),
        })
        import main
        main.start_reporting = Mock(return_value=None)
        main.configure_logging = Mock()
        outcome = main.run_app()
        if not accept:
            assert outcome == 1
        prompt.confirm.assert_called_once()
        assert window.show.call_count == int(accept)
    """)
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=repo_root(), capture_output=True, text=True,
        env={**os.environ, "FPVS_CONFIG_HOME": str(tmp_path), "FPVS_DEBUG": "0",
             "ACCEPT_RECOVERY": "yes" if recover else "no"}, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    if recover:
        backup, = source.parent.glob("settings-recovery-*.ini")
        assert backup.read_bytes() == contents
    else:
        assert list(source.parent.iterdir()) == [source]
        assert source.read_bytes() == contents
