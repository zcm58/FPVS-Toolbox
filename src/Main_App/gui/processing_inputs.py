"""Processing input workflow helpers for the Main App GUI shell."""

from __future__ import annotations

import logging
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PySide6.QtWidgets import (
    QAbstractButton,
    QDialog,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
)

import config
from Main_App.io.file_filters import EEG_RECORDING_FILTER, is_eeg_recording_file
from Main_App.gui.manual_electrode_review import save_reviewed_electrodes
from Main_App.gui.hardware_selection import ensure_project_hardware_ready
from Main_App.io.load_utils import inspect_bdf_header, read_bdf_sampling_rate_hz
from Main_App.gui.manual_removed_electrodes_dialog import ManualRemovedElectrodesDialog
from Main_App.gui.project_protocol import (
    ProjectProtocolRequiredError,
    processing_protocol_snapshot,
)
from Main_App.gui.recording_qc_identity import project_recording_coverage_rows
from Main_App.gui.participant_review import (
    review_participants_for_processing,
    review_recording_additions_for_processing,
)
from Main_App.gui.event_map import validated_event_map
from Main_App.gui.project_drafts import refresh_dirty_indicator
from Main_App.processing.recording_discovery import (
    RawFileInfo,
    prepare_batch_file_infos,
    raw_file_info_for_path,
    raw_selection_start_folder,
    validate_repeated_recording_sources_for_processing,
)
from Main_App.processing.recording_registration import (
    participant_review_rows,
    commit_raw_registration_review,
    prepare_raw_registration_review,
    register_participants,
)
from Main_App.gui.processing_input_check import check_processing_inputs
from Main_App.processing.fft_multinotch import (
    FFT_MULTINOTCH_COMPONENT_COUNT,
    FFT_MULTINOTCH_HALF_WIDTH_HZ,
    FFT_MULTINOTCH_METHOD_VERSION,
)
from Main_App.projects.preprocessing_settings import (
    KURTOSIS_REVIEW_DECISIONS_BY_RECORDING_KEY,
    MANUAL_REMOVED_ELECTRODES_ENABLED_KEY,
    PREPROCESSING_CANONICAL_KEYS,
    OPTIONAL_PREPROCESSING_KEYS,
    RemovedElectrodeDetectionConfirmationRequired,
    normalize_preprocessing_settings,
    processing_metadata_snapshot,
    removed_electrode_detection_choice_requires_confirmation,
    require_removed_electrode_detection_choice_ready,
)
from Main_App.projects.hardware import HARDWARE_SETTINGS_KEYS
from Main_App.projects import FrequencyProtocolError, validate_protocol_condition_codes
from Main_App.projects.frequency_protocol import ONSET_ONLY_STATUS
from Main_App.projects.project_publication import staged_project_edit
from Main_App.projects.recordings import project_recording_context
from Main_App.processing.removed_electrode_detection import (
    REMOVED_ELECTRODE_DETECTION_MODE_AUTO,
    REMOVED_ELECTRODE_DETECTION_MODE_OFF,
    manual_removed_electrodes_are_enabled,
    normalize_manual_removed_electrodes_map,
)

logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())

# Test seam for callers that need to bypass the embedded QC workflow
# without importing the heavy raw-QC implementation at module import time.
run_preprocessing_qc_workflow = None


def _ensure_removed_electrode_detection_choice_ready(host: Any) -> bool:
    """Ask once for an unresolved legacy detector choice before processing."""

    project = getattr(host, "currentProject", None)
    if project is None:
        return False
    if not removed_electrode_detection_choice_requires_confirmation(
        getattr(project, "preprocessing", {})
    ):
        return True

    response = QMessageBox.question(
        host,
        "Experimental Removed-Electrode Detection",
        (
            "This project has no saved preference for the experimental "
            "automatic removed-electrode detector.\n\n"
            "Turn it on for this project? Choose No to keep it Off "
            "(recommended). Manual removed-electrode lists remain available "
            "under either choice."
        ),
        (
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel
        ),
        QMessageBox.StandardButton.No,
    )
    if response == QMessageBox.StandardButton.Cancel:
        try:
            host.log("Processing cancelled before the detector choice was saved.")
        except (AttributeError, TypeError, RuntimeError):
            pass
        return False

    mode = (
        REMOVED_ELECTRODE_DETECTION_MODE_AUTO
        if response == QMessageBox.StandardButton.Yes
        else REMOVED_ELECTRODE_DETECTION_MODE_OFF
    )
    try:
        if host.currentProject is not project:
            raise ValueError("The active project changed. Start processing again in the intended project.")
        with staged_project_edit(project) as staged:
            staged.confirm_removed_electrode_detection_choice(mode)
    except (OSError, ValueError) as exc:
        logger.exception("Failed to save the removed-electrode detector choice.")
        QMessageBox.critical(host, "Project Save Error", str(exc))
        return False
    try:
        host.log(
            "Experimental removed-electrode detection saved as "
            f"{'On' if mode == REMOVED_ELECTRODE_DETECTION_MODE_AUTO else 'Off'}."
        )
    except (AttributeError, TypeError, RuntimeError):
        pass
    return True


def _planning_settings_from_params(
    params: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, int]]:
    settings = dict(params)
    event_map = settings.pop("event_id_map", {}) or {}
    return settings, event_map


def validate_inputs(host: Any) -> bool:
    """Modern input validation + parameter collection."""
    if not getattr(host, "currentProject", None):
        QMessageBox.warning(host, "No Project", "Please open or create a project first.")
        return False

    # File selection rules differ in Single vs Batch
    mode_now = (host.file_mode.get() if hasattr(host, "file_mode") else "Batch")
    if mode_now not in {"Single", "Batch"}:
        QMessageBox.critical(
            host,
            "Invalid Processing Mode",
            f"Unsupported processing mode: {mode_now!r}. Select Single or Batch.",
        )
        return False
    raw_file_infos = []
    registration_review = None
    registration_project = host.currentProject
    if mode_now == "Single":
        # In single mode, require an explicit supported recording header.
        selected = selected_single_file(host)
        if not selected or not Path(selected).is_file() or not is_eeg_recording_file(selected):
            host._update_start_enabled()
            QMessageBox.warning(host, "No File Selected", "Please choose an available EEG recording first.")
            return False
        host.data_paths = [selected]
        if not host.currentProject.sessions and not host.currentProject.recordings:
            from Main_App.projects.project_manager import register_source_participants
            if not register_source_participants(host, selected_path=Path(selected), only_if_needed=True):
                return False
        try:
            if bool(getattr(host.currentProject, "groups_locked", False)) or host.currentProject.frequency_protocol.condition_trigger_maps is not None:
                registration_review = prepare_raw_registration_review(
                    host.currentProject, selected_path=Path(host.data_paths[0]),
                )
                raw_file_infos = list(registration_review.files)
            else:
                raw_file_infos = [
                    raw_file_info_for_path(host.currentProject, Path(host.data_paths[0]))
                ]
        except Exception as exc:
            logger.exception("Single-file source validation failed.")
            QMessageBox.warning(host, "Invalid File Selection", str(exc))
            return False

    # Batch: always build the file list from the project definition
    # (multi-group aware via prepare_batch_files). This ensures that
    # all .bdf files from all configured group input folders are used.
    if mode_now == "Batch":
        if not host.currentProject.sessions and not host.currentProject.recordings:
            from Main_App.projects.project_manager import register_source_participants
            if not register_source_participants(host, only_if_needed=True):
                return False
        try:
            if bool(getattr(host.currentProject, "groups_locked", False)) or host.currentProject.frequency_protocol.condition_trigger_maps is not None:
                registration_review = prepare_raw_registration_review(host.currentProject)
                raw_file_infos = list(registration_review.files)
            else:
                raw_file_infos = prepare_batch_file_infos(host.currentProject)
        except Exception as exc:
            logger.exception("Batch raw-file discovery failed.")
            QMessageBox.critical(host, "Project Data Error", str(exc))
            return False
        if not raw_file_infos:
            QMessageBox.warning(
                host,
                "No Data",
                "No EEG recordings found in the configured input folder(s).",
            )
            return False
        if registration_review is None:
            file_paths = [info.path for info in raw_file_infos]
            host.data_paths = [str(p) for p in file_paths]
            host.log(f"Processing: {len(host.data_paths)} file(s) selected.")

    preflight_file_infos = raw_file_infos
    try:
        recording_context = project_recording_context(host.currentProject)
        if registration_review is not None:
            preflight_file_infos = registration_review.source_files
        elif mode_now == "Single" and recording_context.is_repeated_session:
            preflight_file_infos = prepare_batch_file_infos(host.currentProject)
        repeated_source_report = validate_repeated_recording_sources_for_processing(
            host.currentProject,
            preflight_file_infos,
        )
    except Exception as exc:
        logger.exception("Repeated-session processing source preflight failed.")
        QMessageBox.critical(host, "Project Data Error", str(exc))
        return False
    if repeated_source_report is not None and repeated_source_report.warnings:
        try:
            host.log(
                repeated_source_report.summary_text(),
                level=logging.WARNING,
            )
        except (AttributeError, TypeError, RuntimeError):
            logger.warning(
                "Repeated-session source preflight found coverage warnings."
            )

    before_hardware_confirmation = dict(host.currentProject.preprocessing)
    if not ensure_project_hardware_ready(host, [info.path for info in preflight_file_infos]):
        return False
    if not _ensure_removed_electrode_detection_choice_ready(host):
        return False
    if (registration_review is not None
            and host.currentProject.preprocessing != before_hardware_confirmation):
        # Explicit hardware/detector confirmation saved project.json. Recreate
        # the pending registration against that exact manifest revision before
        # showing its participant review or committing any additions.
        try:
            registration_review = prepare_raw_registration_review(
                host.currentProject,
                **({"selected_path": Path(selected)} if mode_now == "Single" else {}),
            )
            raw_file_infos = list(registration_review.files)
            preflight_file_infos = registration_review.source_files
            validate_repeated_recording_sources_for_processing(host.currentProject, preflight_file_infos)
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.critical(host, "Project Data Error", str(exc))
            return False

    # Save/output folder from project
    excel_sub = host.currentProject.subfolders.get("excel")
    if not excel_sub:
        QMessageBox.critical(host, "Project Error", "Excel subfolder not configured in project.json.")
        return False
    excel_dir = Path(host.currentProject.project_root) / excel_sub
    excel_dir.mkdir(parents=True, exist_ok=True)
    host.save_folder_path = SimpleNamespace(get=lambda: str(excel_dir))

    # Build params from project + settings + event-map UI
    params = host._build_validated_params()
    if params is None:
        return False
    host.validated_params = params

    if registration_review is not None:
        host._reviewed_trigger_map_assignments = {}
        if registration_review.review_rows:
            reviewer = getattr(host, "review_recording_additions_for_processing", None)
            if not callable(reviewer):
                reviewer = review_recording_additions_for_processing
            if not reviewer(host, registration_review.review_rows):
                host.log("Recording additions cancelled; no files were registered and processing did not start.")
                return False
        try:
            if host.currentProject is not registration_project:
                raise ValueError("The active project changed during review. Start processing again in the intended project.")
            assignments = getattr(host, "_reviewed_trigger_map_assignments", {})
            raw_file_infos = commit_raw_registration_review(
                host.currentProject, registration_review,
                **({"trigger_map_assignments": assignments} if assignments else {}),
            )
            host._reviewed_trigger_map_assignments = {}
            if assignments:
                params = host._build_validated_params()
                if params is None:
                    return False
                host.validated_params = params
        except Exception as exc:
            logger.exception("Recording additions could not be confirmed and saved.")
            QMessageBox.critical(host, "Recording Files Not Added", str(exc))
            return False
        host.data_paths = [str(info.path) for info in raw_file_infos]
        host.log(f"Processing: {len(host.data_paths)} file(s) selected.")

    review_rows = (
        participant_review_rows(host.currentProject, raw_file_infos)
        if registration_review is None else []
    )
    if review_rows:
        if any("conflict" in row.status.casefold() for row in review_rows):
            QMessageBox.warning(
                host,
                "Participant Assignment Conflict",
                "One or more discovered files conflict with existing participant assignments. "
                "Use Source participants on Home to assign distinct project IDs to recordings from different studies, then try processing again.",
            )
            return False
        reviewer = getattr(host, "review_participants_for_processing", None)
        if not callable(reviewer):
            reviewer = review_participants_for_processing
        if not reviewer(host, review_rows):
            host.log("Participant review cancelled.")
            return False
        try:
            register_participants(host.currentProject, raw_file_infos)
        except Exception as exc:
            logger.exception("Failed to save participant review updates.")
            QMessageBox.critical(host, "Project Save Error", str(exc))
            return False
    window_sources = preflight_file_infos
    protocol = params.get("frequency_protocol")
    if (
        mode_now == "Single" and protocol is not None and protocol.analysis_window is not None
        and not recording_context.is_repeated_session
    ):
        try:
            window_sources = [*preflight_file_infos, *prepare_batch_file_infos(host.currentProject)]
        except (OSError, ValueError) as exc:
            logger.exception("Project-wide analysis-window source discovery failed.")
            QMessageBox.warning(host, "Analysis Window Unavailable", str(exc))
            return False
    if not _resolve_analysis_window_for_processing(host, window_sources, params):
        return False
    planning_settings, event_map = _planning_settings_from_params(params)
    pre_qc_plan = check_processing_inputs(
        host,
        raw_file_infos,
        planning_settings,
        event_map,
    )
    if pre_qc_plan is None:
        return False
    host._processing_pre_qc_plan = pre_qc_plan
    host._published_review_flag_paths = set()
    qc_raw_file_infos = [
        state.info for state in pre_qc_plan.states if state.should_run_incremental
    ]
    skipped_qc_count = len(raw_file_infos) - len(qc_raw_file_infos)
    if skipped_qc_count:
        try:
            host.log(
                "Data quality check will reuse previous QC decisions for "
                f"{skipped_qc_count} completed or excluded file(s).",
                level=logging.INFO,
            )
        except (AttributeError, TypeError, RuntimeError):
            logger.debug(
                "preprocessing_qc_reusing_previous_decisions",
                extra={"skipped_count": skipped_qc_count},
            )
    qc_workflow = getattr(host, "run_preprocessing_qc_workflow", None)
    if not callable(qc_workflow):
        qc_workflow = globals().get("run_preprocessing_qc_workflow")
    if not callable(qc_workflow):
        from Main_App.gui.preprocessing_qc_workflow import (
            run_preprocessing_qc_workflow as _run_preprocessing_qc_workflow,
        )

        qc_workflow = _run_preprocessing_qc_workflow
    if qc_raw_file_infos and not qc_workflow(host, qc_raw_file_infos, params):
        return False
    host._processing_raw_file_infos = list(raw_file_infos)
    if not qc_raw_file_infos:
        # No review ran after validation, so the same click already checked
        # every source, output and companion before asking for processing scope.
        host._validated_unchanged_plan = pre_qc_plan

    debug_enabled = bool(host.settings.debug_enabled()) if hasattr(host, "settings") else False
    project_preproc = getattr(host.currentProject, "preprocessing", {}) or {}
    project_snapshot = {key: project_preproc.get(key) for key in PREPROCESSING_CANONICAL_KEYS}
    project_snapshot.update({key: project_preproc[key] for key in HARDWARE_SETTINGS_KEYS if key in project_preproc})
    project_snapshot.update({key: project_preproc[key] for key in OPTIONAL_PREPROCESSING_KEYS if key in project_preproc})
    settings_snapshot = None
    if hasattr(host, "settings") and hasattr(host.settings, "config"):
        settings_snapshot = {}
        preproc_options = (
            "low_pass",
            "high_pass",
            "downsample",
            "reject_thresh",
            "ref_chan1",
            "ref_chan2",
            "max_idx_keep",
            "max_bad_chans",
            "line_noise_filter_enabled",
            "line_noise_frequency_hz",
            "auto_detect_removed_electrodes",
            "removed_electrode_detection_mode",
            "manual_removed_electrodes",
            "manual_excluded_participants",
            "manual_excluded_participant_conditions",
            "_fpvs_preflight_recording_not_started_files",
        )
        for opt in preproc_options:
            if host.settings.config.has_option("preprocessing", opt):
                settings_snapshot[opt] = host.settings.get("preprocessing", opt, "")
        if host.settings.config.has_option("stim", "channel"):
            settings_snapshot["stim_channel"] = host.settings.get("stim", "channel", "")
    dialog_snapshot = None
    if getattr(host, "_settings_dialog", None):
        try:
            dialog_preproc_keys = (
                "low_pass",
                "high_pass",
                "downsample",
                "reject_thresh",
                "ref_chan1",
                "ref_chan2",
                "max_idx_keep",
                "max_bad_chans",
                "max_parallel_workers",
            )
            dialog_snapshot = {
                key: edit.text()
                for key, edit in zip(dialog_preproc_keys, host._settings_dialog.preproc_edits)
            }
            dialog_snapshot["line_noise_filter_enabled"] = (
                host._settings_dialog.line_noise_filter_enabled_check.isChecked()
            )
            dialog_snapshot["line_noise_frequency_hz"] = (
                host._settings_dialog.line_noise_frequency_combo.currentData()
            )
        except Exception:
            dialog_snapshot = {"error": "unavailable"}
    if debug_enabled:
        logger.debug(
            "PREPROC_SOURCE_SNAPSHOT project=%s settings=%s dialog=%s",
            project_snapshot,
            settings_snapshot,
            dialog_snapshot,
        )
    else:
        logger.debug(
            "PREPROC_SOURCE_SNAPSHOT project_keys=%s settings_keys=%s dialog_present=%s",
            list(project_snapshot.keys()),
            list(settings_snapshot.keys()) if settings_snapshot else [],
            bool(dialog_snapshot),
        )
    fp_hp = params.get("high_pass")
    fp_lp = params.get("low_pass")
    fp_ds = params.get("downsample")
    fp_rz = params.get("reject_thresh")
    fp_r1 = params.get("ref_channel1")
    fp_r2 = params.get("ref_channel2")
    fp_stim = params.get("stim_channel")
    fp_line_noise_enabled = bool(params.get("line_noise_filter_enabled", True))
    fp_line_noise_frequency = int(params.get("line_noise_frequency_hz", 60))
    validated_fingerprint = (
        f"hp={fp_hp}|lp={fp_lp}|ds={fp_ds}|rz={fp_rz}|"
        f"ref={fp_r1},{fp_r2}|stim={fp_stim}|"
        f"fft_multinotch={fp_line_noise_enabled},{fp_line_noise_frequency},"
        f"{FFT_MULTINOTCH_METHOD_VERSION},{FFT_MULTINOTCH_HALF_WIDTH_HZ},"
        f"{FFT_MULTINOTCH_COMPONENT_COUNT}"
    )
    logger.debug("PREPROC_FINGERPRINT_VALIDATED %s", validated_fingerprint)
    host._preproc_fingerprint_validated = validated_fingerprint

    # We show a concise summary (not noisy) so users see what's about to run
    lp = params.get("low_pass")
    hp = params.get("high_pass")
    ds = params.get("downsample")
    rz = params.get("reject_thresh")
    r1, r2 = params.get("ref_channel1"), params.get("ref_channel2")
    stim = params.get("stim_channel")
    line_noise_summary = (
        f"{fp_line_noise_frequency}Hz smart FFT"
        if fp_line_noise_enabled
        else "off"
    )
    host.log(
        f"Preproc params → HPF={hp if hp is not None else 'DC'}Hz, "
        f"LPF={lp if lp is not None else 'Nyq'}Hz, DS={ds}Hz, "
        f"Zreject={rz}, ref=({r1},{r2}), "
        f"line-notch={line_noise_summary}, stim='{stim}', "
        f"events={len(params.get('event_id_map', {}))}"
    )
    return True


def _ensure_manual_removed_electrodes_reviewed(
    host: Any,
    raw_file_infos: list[Any],
    params: dict[str, Any],
) -> bool:
    if not manual_removed_electrodes_are_enabled(params):
        return True
    if not raw_file_infos:
        return True

    manual_map = normalize_manual_removed_electrodes_map(
        params.get("manual_removed_electrodes")
    )
    recording_map = normalize_manual_removed_electrodes_map(
        params.get("manual_removed_electrodes_by_recording")
    )
    reviewed = {pid.casefold() for pid in manual_map}
    reviewed_recordings = {
        recording_id.casefold() for recording_id in recording_map
    }
    recording_aware = any(
        str(getattr(info, "recording_id", "") or "").strip()
        for info in raw_file_infos
    )
    missing: list[str] = []
    for info in raw_file_infos:
        participant_id = str(info.subject_id).strip()
        recording_id = str(getattr(info, "recording_id", "") or "").strip()
        if not participant_id:
            continue
        if participant_id.casefold() in reviewed:
            continue
        if recording_id and recording_id.casefold() in reviewed_recordings:
            continue
        missing.append(recording_id if recording_aware and recording_id else participant_id)
    if not missing:
        return True

    logger.info(
        "manual_removed_electrodes_review_required",
        extra={
            "project_root": str(getattr(host.currentProject, "project_root", "")),
            "missing_participant_or_recording_ids": list(missing),
        },
    )
    recording_rows = (
        project_recording_coverage_rows(host.currentProject, raw_file_infos)
        if recording_aware
        else ()
    )
    if recording_aware:
        dialog = ManualRemovedElectrodesDialog(
            [str(info.subject_id) for info in raw_file_infos],
            manual_map,
            host,
            recording_rows=recording_rows,
            manual_removed_electrodes_by_recording=recording_map,
        )
    else:
        dialog = ManualRemovedElectrodesDialog(
            [str(info.subject_id) for info in raw_file_infos],
            manual_map,
            host,
        )
    if dialog.exec() != QDialog.Accepted:
        host.log("Manual removed-electrode review cancelled.")
        return False

    updated_map = normalize_manual_removed_electrodes_map(
        dialog.manual_removed_electrodes()
    )
    updated_recording_map = (
        normalize_manual_removed_electrodes_map(
            dialog.manual_removed_electrodes_by_recording()
        )
        if recording_aware
        else recording_map
    )
    updated_preproc = dict(getattr(host.currentProject, "preprocessing", {}) or {})
    updated_preproc[MANUAL_REMOVED_ELECTRODES_ENABLED_KEY] = True
    updated_preproc["manual_removed_electrodes"] = updated_map
    updated_preproc["manual_removed_electrodes_by_recording"] = (
        updated_recording_map
    )
    if not save_reviewed_electrodes(
        host, params, updated_preproc, include_recordings=True,
        log=logger, save_error="Failed to save manual removed-electrode settings.",
    ):
        return False
    host.validated_params = params
    host.log(
        "Manual removed-electrode list reviewed for each current recording."
        if recording_aware
        else "Manual removed-electrode list reviewed for current BDF pool."
    )
    return True


def _resolve_analysis_window_for_processing(host: Any, source_infos: Any, params: dict) -> bool:
    """Freeze one planned target on header grids before QC or artifact reuse."""

    protocol = params.get("frequency_protocol")
    if protocol is None or protocol.analysis_window is None:
        return True
    project = host.currentProject
    try:
        analysis = params.get("analysis")
        if not isinstance(analysis, dict):
            raise FrequencyProtocolError("The analysis run-settings snapshot is missing or invalid.")
        # Keep previously verified grids when processing a subset. A short
        # recording's sample count/marker span is deliberately never consulted.
        rates = set(protocol.analysis_window.source_sampling_rates_hz)
        for path in dict.fromkeys(info.path for info in source_infos):
            header = inspect_bdf_header(path)
            if header is not None and header.recording_not_started:
                continue  # Existing explicit no-recording exclusion policy.
            rates.add(read_bdf_sampling_rate_hz(path, stim_channel=params["stim_channel"]))
        for rate in rates:
            if Fraction(str(float(rate))) != rate:
                raise FrequencyProtocolError(
                    f"The source sampling rate ({rate} Hz) is not supported by the "
                    "current exact processing grid. Use an acquisition sampling rate "
                    "with an exact decimal representation."
                )
        resolved = protocol.resolve_analysis_window(
            target_sampling_rate_hz=params["downsample"], source_sampling_rates_hz=tuple(rates),
        )
        if resolved != protocol:
            project.update_frequency_protocol(resolved)
            try:
                project.save()
            except (OSError, ValueError):
                project.update_frequency_protocol(protocol)
                raise
        params["frequency_protocol"] = project.frequency_protocol
        params["frequency_protocol_fingerprint"] = project.frequency_protocol.fingerprint
        params["analysis"] = {
            **analysis,
            "frequency_protocol": project.frequency_protocol.to_manifest(),
            "frequency_protocol_fingerprint": project.frequency_protocol.fingerprint,
        }
    except (OSError, ValueError) as exc:
        logger.exception("Planned FFT window could not be resolved and saved.")
        QMessageBox.warning(host, "Analysis Window Unavailable", str(exc))
        return False
    return True


def build_validated_params(host: Any) -> dict | None:
    try:
        frequency_protocol = processing_protocol_snapshot(host.currentProject)
    except ProjectProtocolRequiredError as exc:
        QMessageBox.warning(host, "FPVS Protocol Required", str(exc))
        return None

    refresh_geometry = getattr(host.currentProject, "refresh_electrode_geometry_settings", None)
    if callable(refresh_geometry):
        try:
            refresh_geometry()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(host, "Project Settings Unavailable", str(exc))
            return None
    refresh_pipeline = getattr(host.currentProject, "refresh_processing_pipeline_settings", None)
    if callable(refresh_pipeline):
        try:
            refresh_pipeline()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(host, "Project Settings Unavailable", str(exc))
            return None
    normalized = normalize_preprocessing_settings(host.currentProject.preprocessing)
    raw_spectral_screening = (
        host.currentProject.experimental_qc_settings.raw_spectral_screening
    )
    try:
        require_removed_electrode_detection_choice_ready(normalized)
    except RemovedElectrodeDetectionConfirmationRequired as exc:
        QMessageBox.warning(
            host,
            "Experimental Detector Choice Required",
            str(exc),
        )
        return None
    logger.debug(
        "NORMALIZED_PREPROC_SNAPSHOT file_mode=%s normalized.high_pass=%r "
        "normalized.low_pass=%r normalized.downsample=%r "
        "normalized.line_noise_filter_enabled=%r normalized.line_noise_frequency_hz=%r",
        getattr(host, "file_mode", None).get() if hasattr(host, "file_mode") else "UNKNOWN",
        normalized.get("high_pass"),
        normalized.get("low_pass"),
        normalized.get("downsample"),
        normalized.get("line_noise_filter_enabled"),
        normalized.get("line_noise_frequency_hz"),
    )

    onset = frequency_protocol.uses_trial_onsets
    if onset and host.file_mode.get().lower() != "batch":
        QMessageBox.warning(host, "Batch processing required", "Choose Batch to average the registered trial recordings.")
        return None
    event_map = {} if onset else validated_event_map(host, focus_error=True)
    if event_map is None:
        return None
    mapped = frequency_protocol.condition_trigger_maps is not None
    if not event_map and not mapped and not onset:
        QMessageBox.warning(host, "No Events", "Please add at least one event map entry.")
        return None
    try:
        if not onset:
            validate_protocol_condition_codes(frequency_protocol, event_map.values())
        if mapped:
            from Main_App.projects.condition_trigger_maps import validate_project_trigger_maps
            validate_project_trigger_maps(host.currentProject)
    except ValueError as exc:
        QMessageBox.warning(host, "Invalid FPVS Protocol", str(exc))
        return None

    stim_channel = normalized.get("stim_channel") or config.DEFAULT_STIM_CHANNEL
    base_freq = float(frequency_protocol.presentation_rate_hz)
    oddball_freq = float(frequency_protocol.oddball_rate_hz)

    params = {
        "electrode_montage": normalized["electrode_montage"],
        "electrode_mapping_profile": normalized["electrode_mapping_profile"],
        "low_pass": float(normalized.get("low_pass")),
        "high_pass": float(normalized.get("high_pass")),
        "downsample": int(normalized.get("downsample")),
        "downsample_rate": int(normalized.get("downsample")),
        "line_noise_filter_enabled": bool(
            normalized.get("line_noise_filter_enabled")
        ),
        "line_noise_frequency_hz": int(
            normalized.get("line_noise_frequency_hz")
        ),
        "reject_thresh": float(normalized.get("rejection_z")),
        "ref_channel1": (normalized.get("ref_chan1") or None),
        "ref_channel2": (normalized.get("ref_chan2") or None),
        "max_idx_keep": (int(normalized["max_chan_idx_keep"])
                         if normalized.get("max_chan_idx_keep") is not None else None),
        "max_bad_channels_alert_thresh": int(normalized.get("max_bad_chans")),
        "auto_detect_removed_electrodes": bool(
            normalized.get("auto_detect_removed_electrodes")
        ),
        "removed_electrode_detection_mode": normalized.get(
            "removed_electrode_detection_mode"
        ),
        MANUAL_REMOVED_ELECTRODES_ENABLED_KEY: bool(
            normalized.get(MANUAL_REMOVED_ELECTRODES_ENABLED_KEY)
        ),
        "removed_electrode_detection_choice_schema_version": normalized.get(
            "removed_electrode_detection_choice_schema_version"
        ),
        "removed_electrode_detection_choice_status": normalized.get(
            "removed_electrode_detection_choice_status"
        ),
        "removed_electrode_detection_choice_source": normalized.get(
            "removed_electrode_detection_choice_source"
        ),
        "manual_removed_electrodes": dict(
            normalized.get("manual_removed_electrodes") or {}
        ),
        "manual_removed_electrodes_by_recording": dict(
            normalized.get("manual_removed_electrodes_by_recording") or {}
        ),
        "manual_excluded_participants": list(
            normalized.get("manual_excluded_participants") or []
        ),
        "manual_excluded_recordings": list(
            normalized.get("manual_excluded_recordings") or []
        ),
        "manual_excluded_participant_conditions": dict(
            normalized.get("manual_excluded_participant_conditions") or {}
        ),
        "manual_excluded_recording_conditions": dict(
            normalized.get("manual_excluded_recording_conditions") or {}
        ),
        KURTOSIS_REVIEW_DECISIONS_BY_RECORDING_KEY: dict(
            normalized.get(KURTOSIS_REVIEW_DECISIONS_BY_RECORDING_KEY) or {}
        ),
        "kurtosis_auto_interpolate_all": bool(normalized.get("kurtosis_auto_interpolate_all", False)),
        "raw_signal_screening_enabled": (
            host.currentProject.experimental_qc_settings.raw_signal_screening_enabled
        ),
        "kurtosis_screening_enabled": (
            host.currentProject.experimental_qc_settings.kurtosis_screening_enabled
        ),
        "stim_channel": stim_channel,
        "save_preprocessed_fif": False,
        "experimental_ram_preload": bool(normalized["experimental_ram_preload"]),
        "event_id_map": event_map,
        "frequency_protocol": frequency_protocol,
        "frequency_protocol_fingerprint": frequency_protocol.fingerprint,
        "base_freq": base_freq,
        "oddball_freq": oddball_freq,
        "analysis": {
            "base_freq": base_freq,
            "oddball_freq": oddball_freq,
            "frequency_protocol": frequency_protocol.to_manifest(),
            "frequency_protocol_fingerprint": frequency_protocol.fingerprint,
        },
        "raw_spectral_screening": raw_spectral_screening.to_manifest(),
    }
    params.update(processing_metadata_snapshot(normalized))
    from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY, studio_source_approvals

    reviewed_sources = studio_source_approvals(getattr(host.currentProject, "manifest", None))
    if reviewed_sources or normalized.get("hardware_platform") == "brain_products":
        params[STUDIO_SOURCE_APPROVALS_KEY] = reviewed_sources

    logger.debug(
        "VALIDATED_PARAMS_SNAPSHOT high_pass=%r low_pass=%r downsample_rate=%r "
        "line_noise_filter_enabled=%r line_noise_frequency_hz=%r "
        "reject_thresh=%r ref=(%r,%r) stim=%r",
        params.get("high_pass"),
        params.get("low_pass"),
        params.get("downsample_rate"),
        params.get("line_noise_filter_enabled"),
        params.get("line_noise_frequency_hz"),
        params.get("reject_thresh"),
        params.get("ref_channel1"),
        params.get("ref_channel2"),
        params.get("stim_channel"),
    )
    return params


def on_mode_changed(host: Any, mode: str) -> None:
    """
    Apply the current Home processing scope.
    Keeps legacy-compatible mode string and toggles any present selectors.
    """
    mode_norm = (mode or "").strip().lower()
    if mode_norm not in ("single", "batch"):
        host.log(f"Unknown mode '{mode}'; ignoring.", level=logging.WARNING)
        return

    # Maintain legacy-readable getter that some helpers expect
    pretty = "Single" if mode_norm == "single" else "Batch"
    host.file_mode = SimpleNamespace(get=lambda p=pretty: p)
    host.log(f"File mode changed to {pretty}")

    # Opportunistically toggle common widgets if they exist; no-ops otherwise
    def _safe_set_enabled(obj_name: str, enabled: bool) -> None:
        w = getattr(host, obj_name, None)
        if w and hasattr(w, "setEnabled"):
            try:
                w.setEnabled(enabled)
            except Exception:
                pass

    # Typical names used in our UI builder; harmless if missing
    is_single = (mode_norm == "single")

    host.parallel_mode = "single" if is_single else "process"

    _safe_set_enabled("btn_select_input_file", is_single)
    _safe_set_enabled("le_input_file", is_single)
    _safe_set_enabled("btn_select_input_folder", not is_single)
    _safe_set_enabled("le_input_folder", not is_single)

    # Toggle visibility of the single-file row, if present
    row = getattr(host, "row_single_file", None)
    if row and hasattr(row, "setVisible"):
        try:
            row.setVisible(is_single)
        except Exception:
            pass
    file_label = getattr(host, "lbl_single_file", None)
    if file_label and hasattr(file_label, "setVisible"):
        try:
            file_label.setVisible(is_single)
        except Exception:
            pass

    folder_row = getattr(host, "row_input_folder", None)
    if folder_row and hasattr(folder_row, "setVisible"):
        try:
            folder_row.setVisible(not is_single)
        except Exception:
            pass
    folder_label = getattr(host, "lbl_input_folder", None)
    if folder_label and hasattr(folder_label, "setVisible"):
        try:
            folder_label.setVisible(not is_single)
        except Exception:
            pass

    host.processing_scope_button.setText(
        "Use the input folder" if is_single else "Process a single file…"
    )

    host._sync_input_folder_display()
    host.update_select_button_text()

    # Optional label feedback
    lbl = getattr(host, "lbl_mode", None)
    if isinstance(lbl, QLabel):
        try:
            lbl.setText(f"Mode: {pretty}")
        except Exception:
            pass

    host._update_start_enabled()


def set_controls_enabled(host: Any, enabled: bool) -> None:
    """
    Disables common inputs while a run is active. No-ops if widgets missing.

    The main Start/Stop button is intentionally left enabled so the user can
    always request a stop.
    """
    host.busy = not enabled

    def _safe_enable(name: str) -> None:
        w = getattr(host, name, None)
        if w and hasattr(w, "setEnabled"):
            try:
                w.setEnabled(enabled)
            except Exception:
                host.log(f"_set_controls_enabled: could not toggle {name}", level=logging.DEBUG)

    # Common controls (exists-if-present).
    # NOTE: 'btn_start' is deliberately omitted.
    for n in (
            "btn_select_input_file", "le_input_file",
            "btn_select_input_folder", "le_input_folder",
            "processing_scope_button",
            "btn_add_event", "btn_add_row",
            "condition_editor_toggle",
            "btn_create_project", "btn_open_project",
    ):
        _safe_enable(n)

    # Event-map row edits/buttons (query per-type; Qt doesn't accept tuple here)
    for row in getattr(host, "event_rows", []):
        try:
            for child in row.findChildren(QLineEdit):
                child.setEnabled(enabled)
            for child in row.findChildren(QAbstractButton):
                child.setEnabled(enabled)
        except Exception:
            # Be quiet but safe
            host.log("_set_controls_enabled: child toggle failed", level=logging.DEBUG)


def update_start_enabled(host: Any) -> None:
    """Require one complete source of condition assignments for the selected run scope."""
    btn = getattr(host, "btn_start", None)
    if not btn:
        return
    if getattr(host, "_run_active", False) or getattr(host, "_post_processing_resume_root", None) is not None:
        return
    mapping = validated_event_map(host)
    event_map_ready = bool(mapping)
    map_error = ""
    project = getattr(host, "currentProject", None)
    trials = (getattr(project, "manifest", {}).get("tools") or {}).get("trial_recordings")
    onset = getattr(getattr(project, "frequency_protocol", None), "status", None) == ONSET_ONLY_STATUS
    if trials or onset:
        event_map_ready = bool(trials and onset)
        if not event_map_ready:
            map_error = ("Select onset-relative epochs in Guided Setup." if trials
                         else "Use File → Import trial recordings to register the source files.")
    elif getattr(getattr(project, "frequency_protocol", None), "condition_trigger_maps", None) is not None:
        from Main_App.projects.condition_trigger_maps import validate_project_trigger_maps
        try:
            validate_project_trigger_maps(project)
            event_map_ready = True
        except ValueError as exc:
            map_error = str(exc)
    refresh_dirty_indicator(host)
    try:
        mode = host.file_mode.get()
    except Exception:
        mode = "Batch"
    if mode == "Single":
        txt = selected_single_file(host)
        ok = (
            event_map_ready and not trials
            and bool(txt)
            and is_eeg_recording_file(txt)
            and Path(txt).is_file()
        )
        btn.setEnabled(ok)
        reason = "Select an available EEG recording." if event_map_ready and not ok else ""
        if trials:
            reason = "Choose Batch to average registered trial recordings."
    else:
        btn.setEnabled(event_map_ready)
        reason = ""
    if not event_map_ready:
        reason = map_error or (
            "Edit conditions to fix the highlighted fields."
            if mapping is None else "Add a condition name and recorded marker ID."
        )
    label = getattr(host, "processing_readiness_label", None)
    if label is not None:
        label.setText(reason)
        label.setVisible(bool(reason))


def selected_single_file(host: Any) -> str:
    """Use the displayed selection consistently for readiness and launch."""
    field = getattr(host, "le_input_file", None)
    if field is not None:
        return field.text().strip()
    paths = getattr(host, "data_paths", [])
    return str(paths[0]) if paths else ""


def select_single_file(host: Any) -> RawFileInfo | None:
    """Use the native picker and return the recording accepted for this project."""
    if not getattr(host, "currentProject", None):
        QMessageBox.warning(host, "No Project", "Please open or create a project first.")
        return
    try:
        start_dir = str(raw_selection_start_folder(host.currentProject))
    except Exception as exc:
        QMessageBox.critical(host, "Project Data Error", str(exc))
        return
    fname, _ = QFileDialog.getOpenFileName(
        host,
        "Select EEG recording",
        start_dir,
        EEG_RECORDING_FILTER,
    )
    if not fname:
        host.log("Single-file selection canceled.")
        host._update_start_enabled()
        return
    p = Path(fname)
    if not is_eeg_recording_file(p):
        QMessageBox.warning(host, "Invalid File", "Please select a .bdf, .vhdr, or .bvrh recording.")
        host._update_start_enabled()
        return
    try:
        if bool(getattr(host.currentProject, "groups_locked", False)):
            # Selecting an extra file is read-only. Its canonical assignment is
            # reviewed and saved only when Processing is explicitly started.
            proposal = prepare_raw_registration_review(host.currentProject, selected_path=p)
            info = proposal.files[0]
        else:
            info = raw_file_info_for_path(host.currentProject, p)
    except Exception as exc:
        QMessageBox.warning(
            host,
            "Invalid File Selection",
            str(exc),
        )
        host._update_start_enabled()
        return
    # Accept
    if hasattr(host, "le_input_file"):
        host.le_input_file.setText(str(info.path))
    host._selected_bdf = str(info.path)
    host.data_paths = [str(info.path)]
    host.log(f"Single-file selected: {info.path.name}")
    host._update_start_enabled()
    return info
