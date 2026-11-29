#!/usr/bin/env python3
# ruff: noqa: E402
"""Entry point for launching the FPVS Toolbox GUI application (PySide6 only)."""

import os
import sys
from collections.abc import MutableMapping


def _configure_linux_qpa_platform(
    *,
    platform_name: str | None = None,
    environ: MutableMapping[str, str] | None = None,
) -> None:
    """Use XCB on Wayland sessions before Qt or VTK is imported.

    PyVistaQt's VTK render window currently requires Qt's XCB platform on
    Linux/Wayland.  A native Wayland Qt window gives VTK an incompatible X11
    parent handle and can terminate during initial geometry setup with an
    X_ConfigureWindow ``BadWindow`` error.
    """
    platform_name = sys.platform if platform_name is None else platform_name
    environ = os.environ if environ is None else environ

    if not platform_name.startswith("linux") or environ.get("QT_QPA_PLATFORM"):
        return
    if (
        environ.get("XDG_SESSION_TYPE", "").strip().casefold() == "wayland"
        and environ.get("WAYLAND_DISPLAY", "").strip()
        and environ.get("DISPLAY", "").strip()
    ):
        environ["QT_QPA_PLATFORM"] = "xcb"


_configure_linux_qpa_platform()

# Frozen diagnostics must dispatch before GUI imports or user-settings startup.
if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] in {
    "--packaging-check", "--packaged-smoke-output", "--packaged-workflow-output",
}:
    import multiprocessing

    multiprocessing.freeze_support()
    from Main_App.diagnostics.packaged_smoke import main as packaged_smoke_main

    sys.exit(packaged_smoke_main(sys.argv[1:]))

from Main_App.workers.mp_env import set_blas_threads_single_process

set_blas_threads_single_process()

import multiprocessing as mp

from Main_App.diagnostics.crash_reporting import set_operation, start_reporting
from Main_App.updates.application import APP_VERSION


def _configure_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return

    try:
        from ctypes import windll

        windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass


from Main_App import (  # noqa: E402
    configure_logging,
    get_settings,
    install_messagebox_logger,
)


def run_app() -> int:
    reporter = start_reporting(APP_VERSION)
    operation = "startup"
    try:
        from PySide6.QtCore import QCoreApplication

        _configure_windows_dpi_awareness()
        QCoreApplication.setOrganizationName("MississippiStateUniversity")
        QCoreApplication.setOrganizationDomain("msstate.edu")
        QCoreApplication.setApplicationName("FPVS Toolbox")
        QCoreApplication.setApplicationVersion(APP_VERSION)

        debug = get_settings().debug_enabled()
        configure_logging(debug)
        install_messagebox_logger(debug)

        from PySide6.QtWidgets import QApplication
        from Main_App.gui.diagnostics_preferences import disclose_automatic_reporting
        from Main_App.gui.theme import set_appearance_mode
        from Main_App.settings.appearance import read_saved_appearance_mode

        app = QApplication([])
        if reporter is not None:
            set_appearance_mode(app, read_saved_appearance_mode())
            disclose_automatic_reporting(reporter)

        from Main_App.gui.icons import application_icon
        from Main_App.gui.main_window import MainWindow

        app.setWindowIcon(application_icon())
        from Main_App.settings.settings_manager import UnreadableSettingsError, recover_unreadable_settings
        from Main_App.settings.settings_paths import SettingsPathError

        try:
            window = MainWindow()
        except UnreadableSettingsError as error:
            from Main_App.gui.components.messages import confirm, show_error

            preservation = (
                "Toolbox will save the original as settings-recovery-*.ini in the same folder."
                if error.source == error.target else "The original preferences will stay in their current folder."
            )
            if not confirm(None, "Recover Toolbox preferences",
                           f"Toolbox could not read {error.source}.\n\n{preservation}\n\n"
                           "Start with default app preferences?"):
                return 1
            try:
                recover_unreadable_settings(error)
                window = MainWindow()
            except (UnreadableSettingsError, SettingsPathError, OSError) as exc:
                show_error(None, "Could not recover Toolbox preferences", str(exc))
                return 1
        except SettingsPathError as error:
            from Main_App.gui.components.messages import show_error

            show_error(None, "Toolbox settings folder unavailable", str(error))
            return 1
        window.show()
        operation = "application"
        set_operation(operation)
        return app.exec()
    except BaseException as error:
        if reporter is not None:
            reporter.capture(error, operation, fatal=True, unhandled=True)
        raise
    finally:
        if reporter is not None:
            reporter.shutdown(clean=True)


def main() -> None:
    sys.exit(run_app())


if __name__ == "__main__":
    mp.freeze_support()
    if hasattr(sys, "frozen"):
        mp.set_executable(sys.executable)
    main()
