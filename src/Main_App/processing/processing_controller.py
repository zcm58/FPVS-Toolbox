"""Desktop compatibility entry point for the original processing workflow."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, List

from PySide6.QtWidgets import QFileDialog, QMessageBox

from Main_App.projects.preprocessing_settings import (
    RECORDING_CACHE_SETTING_KEYS,
    normalize_preprocessing_settings,
)
from Main_App.io.load_utils import (
    format_bdf_recording_not_started_message,
    inspect_bdf_header,
    load_eeg_file,
)
from Main_App.processing.preprocess import (
    perform_preprocessing,
    begin_preproc_audit,
    finalize_preproc_audit,
)
from Main_App.processing.processing import process_data
from Main_App.exports.post_process import post_process
from Main_App.projects.raw_identity import infer_raw_participant_id as _infer_subject_id  # noqa: F401 - historical alias
from Main_App.processing.recording_discovery import (
    RawFileInfo as RawFileInfo,
    discover_raw_files as discover_raw_files,
    prepare_batch_file_infos as prepare_batch_file_infos,
    prepare_batch_files as prepare_batch_files,
    raw_file_info_for_path as raw_file_info_for_path,
    raw_selection_start_folder as raw_selection_start_folder,
    validate_repeated_recording_sources_for_processing as validate_repeated_recording_sources_for_processing,
)
from Main_App.processing.recording_registration import (
    ParticipantReviewRow as ParticipantReviewRow,
    RawRegistrationReview as RawRegistrationReview,
    commit_raw_registration_review as commit_raw_registration_review,
    participant_review_rows as participant_review_rows,
    prepare_raw_registration_review as prepare_raw_registration_review,
    register_participants as register_participants,
)

if TYPE_CHECKING:
    from Main_App.projects.project import Project

logger = logging.getLogger(__name__)


def _animate_progress_to(self, value: int) -> None:
    """Non-blocking progress animation helper."""
    try:
        self._progress_anim.stop()
        self._progress_anim.setStartValue(self.progress_bar.value())
        self._progress_anim.setEndValue(value)
        self._progress_anim.start()
    except Exception:
        # Progress animation is best-effort; do not fail the run over UI niceties.
        pass


def _settings_get(self, section: str, key: str, default=None):
    try:
        return self.settings.get(section, key, default)
    except Exception:
        return default


def _promote_refs_to_eeg(self, raw, ref1: str, ref2: str, filename: str) -> None:
    """If legacy loader demoted EXG refs to misc, coerce them back to EEG before referencing."""
    promote = {}
    for ch in (ref1, ref2):
        if ch in raw.ch_names:
            try:
                ctype = raw.get_channel_types(picks=[ch])[0]
            except Exception:
                ctype = None
            if ctype != "eeg":
                promote[ch] = "eeg"
    if promote:
        raw.set_channel_types(promote)
        self.log(f"[PROMOTE] {list(promote)} → EEG before referencing for {filename}")
        try:
            logger.debug(
                "promote_refs_to_eeg",
                extra={"file": filename, "promoted": list(promote)},
            )
        except Exception:
            logger.debug("promote_refs_to_eeg_logging_failed", extra={"file": filename})


def start_processing(self) -> None:
    """
    Run the pipeline on one or more EEG recordings using the active preprocessing owner.
    Preserves the rest of the pipeline and adds structured audit logging.
    """
    try:
        project: Project = self.currentProject
        if project.frequency_protocol.condition_trigger_maps is not None:
            raise ValueError(
                "Source trigger maps require the main Processing workflow with reviewed "
                "marker spans. This compatibility entry point cannot process source maps."
            )
        input_dir = raw_selection_start_folder(project)

        mode = getattr(self, "file_mode", None)
        batch_mode = (
            mode.get() == "Batch" if mode is not None
            else bool(getattr(self, "rb_batch", None) and self.rb_batch.isChecked())
        )

        try:
            logger.info(
                "start_processing_begin",
                extra={
                    "project_root": str(getattr(project, "project_root", "")),
                    "input_folder": str(input_dir),
                    "batch_mode": batch_mode,
                },
            )
        except Exception:
            logger.debug(
                "start_processing_begin_logging_failed",
                extra={"input_folder": str(input_dir)},
            )

        raw_file_infos: List[RawFileInfo]
        if batch_mode:
            raw_file_infos = discover_raw_files(project)
            if not raw_file_infos:
                raise FileNotFoundError(
                    "No EEG recordings found in the configured input folders for this project."
                )
        else:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                "Select .BDF File",
                str(input_dir),
                "EEG recordings (*.bdf *.BDF *.vhdr *.VHDR *.bvrh *.BVRH)",
            )
            if not file_path:
                self.log("No file selected, aborting.")
                logger.info(
                    "start_processing_no_file_selected",
                    extra={"input_folder": str(input_dir)},
                )
                return
            selected_path = Path(file_path)
            raw_file_infos = [raw_file_info_for_path(project, selected_path)]

        bdf_files = [info.path for info in raw_file_infos]

        try:
            logger.info(
                "start_processing_file_list",
                extra={
                    "project_root": str(getattr(project, "project_root", "")),
                    "n_files": len(bdf_files),
                    "files": [str(p) for p in bdf_files],
                },
            )
        except Exception:
            logger.debug(
                "start_processing_file_list_logging_failed",
                extra={"n_files": len(bdf_files)},
            )

        register_participants(project, raw_file_infos)

        # Preprocessing parameters with precedence: project → settings → defaults
        p = project.preprocessing or {}
        line_noise_settings = normalize_preprocessing_settings(
            {
                "line_noise_filter_enabled": p.get("line_noise_filter_enabled"),
                "line_noise_frequency_hz": p.get("line_noise_frequency_hz"),
            }
        )

        ref1 = (
            p.get("ref_channel1")
            or p.get("ref_chan1")
            or _settings_get(self, "preprocessing", "ref_channel1")
            or "EXG1"
        )
        ref2 = (
            p.get("ref_channel2")
            or p.get("ref_chan2")
            or _settings_get(self, "preprocessing", "ref_channel2")
            or "EXG2"
        )
        stim = (
            p.get("stim_channel")
            or _settings_get(self, "stim", "channel", "Status")
            or "Status"
        )

        params = {
            "downsample_rate": p.get("downsample"),
            "low_pass": p.get("low_pass"),
            "high_pass": p.get("high_pass"),
            "line_noise_filter_enabled": bool(
                line_noise_settings["line_noise_filter_enabled"]
            ),
            "line_noise_frequency_hz": int(
                line_noise_settings["line_noise_frequency_hz"]
            ),
            "reject_thresh": p.get("rejection_z"),
            "kurtosis_auto_interpolate_all": bool(p.get("kurtosis_auto_interpolate_all", False)),
            "raw_signal_screening_enabled": project.experimental_qc_settings.raw_signal_screening_enabled,
            "kurtosis_screening_enabled": project.experimental_qc_settings.kurtosis_screening_enabled,
            "ref_channel1": ref1,
            "ref_channel2": ref2,
            "max_idx_keep": p.get("max_chan_idx_keep"),
            "stim_channel": stim,
            "experimental_ram_preload": p.get("experimental_ram_preload", False) is True,
        }
        params.update({key: p[key] for key in RECORDING_CACHE_SETTING_KEYS if key in p})

        self.log(
            "Using Main App preprocessing: "
            "Main_App.processing.preprocess.perform_preprocessing"
        )
        logger.info(
            "Preproc route: Main_App.processing.preprocess with params=%s",
            {k: v for k, v in params.items() if k not in {"reject_thresh"}},
        )

        excluded_recording_files: list[str] = []

        for fp in bdf_files:
            try:
                logger.info(
                    "start_processing_file_begin",
                    extra={
                        "file": str(fp),
                        "project_root": str(getattr(project, "project_root", "")),
                    },
                )
            except Exception:
                logger.debug(
                    "start_processing_file_begin_logging_failed",
                    extra={"file": str(fp)},
                )

            # Load
            self.log(f"Loading EEG file: {fp.name}")
            preflight = inspect_bdf_header(fp)
            if preflight and preflight.recording_not_started:
                excluded_recording_files.append(fp.name)
                logger.warning(
                    "start_processing_file_excluded file=%s reason=recording_not_started size=%s header_bytes=%s",
                    fp,
                    preflight.file_size,
                    preflight.header_bytes,
                )
                continue

            raw = load_eeg_file(
                self, str(fp),
                acquisition_settings={**params, "project_root": str(project.project_root)},
                **({"preload_in_memory": True} if params.get("experimental_ram_preload") is True else {}),
            )
            if raw is None:
                self.log(
                    f"Skipping file {fp.name} because it could not be loaded.",
                    level=logging.WARNING,
                )
                logger.warning("start_processing_file_load_skipped file=%s", fp)
                continue

            # Ensure reference channels are EEG before referencing
            _promote_refs_to_eeg(self, raw, ref1, ref2, fp.name)

            # Preprocess (single pass) with audit
            audit_before = begin_preproc_audit(raw, params, fp.name)
            processed_raw, n_bad = perform_preprocessing(raw, params, self.log, fp.name)
            raw = processed_raw or raw
            finalize_preproc_audit(
                audit_before,
                raw,
                params,
                fp.name,
                events_info=None,
                fif_written=0,
                n_rejected=int(n_bad or 0),
            )

            try:
                logger.info(
                    "start_processing_file_preproc_done",
                    extra={
                        "file": str(fp),
                        "n_bad_kurtosis": int(n_bad or 0),
                        "n_channels": len(getattr(raw.info, "ch_names", [])),
                        "sfreq": float(raw.info.get("sfreq", -1.0)),
                    },
                )
            except Exception:
                logger.debug(
                    "start_processing_file_preproc_done_logging_failed",
                    extra={"file": str(fp)},
                )

            # Main processing and post-processing
            out_dir = str(
                self.currentProject.project_root
                / self.currentProject.subfolders["excel"]
            )
            self.log("Running main processing")
            logger.debug(
                "start_processing_call_process_data",
                extra={"file": str(fp), "out_dir": out_dir},
            )
            process_data(raw, out_dir)

            from Main_App.projects.condition_trigger_maps import project_conditions
            condition_labels = [item.label for item in project_conditions(self.currentProject)]
            self.log(f"Post-process condition labels: {condition_labels}")
            logger.debug(
                "start_processing_call_post_process",
                extra={"file": str(fp), "condition_labels": condition_labels},
            )
            post_process(self, condition_labels)

            try:
                logger.info(
                    "start_processing_file_done",
                    extra={
                        "file": str(fp),
                        "n_condition_labels": len(condition_labels),
                    },
                )
            except Exception:
                logger.debug(
                    "start_processing_file_done_logging_failed",
                    extra={"file": str(fp)},
                )

        _animate_progress_to(self, 100)
        if excluded_recording_files:
            self.log(
                format_bdf_recording_not_started_message(excluded_recording_files),
                level=logging.WARNING,
            )
        self.log("Processing complete")
        try:
            logger.info(
                "start_processing_complete",
                extra={
                    "project_root": str(getattr(project, "project_root", "")),
                    "n_files": len(bdf_files),
                },
            )
        except Exception:
            logger.debug(
                "start_processing_complete_logging_failed",
                extra={"n_files": len(bdf_files)},
            )

    except Exception as e:
        self.log(f"Processing failed: {e}", level=logging.ERROR)
        try:
            logger.exception(
                "start_processing_failed",
                extra={
                    "project_root": str(
                        getattr(getattr(self, "currentProject", None), "project_root", "")
                    ),
                },
            )
        except Exception:
            logger.debug("start_processing_failed_logging_failed")
        try:
            QMessageBox.critical(self, "Processing Error", str(e))
        except Exception:
            # If the GUI is in a bad state, we still want the log message.
            pass
