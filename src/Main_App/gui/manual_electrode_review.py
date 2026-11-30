"""Commit a manual electrode review to the project and the current processing run."""

import logging
from typing import Any

from PySide6.QtWidgets import QMessageBox

from Main_App.projects.preprocessing_review import save_reviewed_preprocessing
from Main_App.projects.preprocessing_settings import MANUAL_REMOVED_ELECTRODES_ENABLED_KEY


def save_reviewed_electrodes(
    host: Any, params: dict, preprocessing: dict, *, include_recordings: bool,
    log: logging.Logger, save_error: str,
) -> bool:
    try:
        normalized = save_reviewed_preprocessing(host.currentProject, preprocessing)
    except ValueError as exc:
        QMessageBox.warning(host, "Invalid Manual Removed Electrodes", str(exc))
        return False
    except OSError as exc:
        log.exception(save_error)
        QMessageBox.critical(host, "Project Save Error", str(exc))
        return False

    params["manual_removed_electrodes"] = dict(normalized.get("manual_removed_electrodes") or {})
    if include_recordings:
        params["manual_removed_electrodes_by_recording"] = dict(
            normalized.get("manual_removed_electrodes_by_recording") or {}
        )
    params["removed_electrode_detection_mode"] = normalized.get("removed_electrode_detection_mode")
    params["auto_detect_removed_electrodes"] = bool(normalized.get("auto_detect_removed_electrodes"))
    params[MANUAL_REMOVED_ELECTRODES_ENABLED_KEY] = bool(normalized.get(MANUAL_REMOVED_ELECTRODES_ENABLED_KEY))
    return True
