"""Settings workflows for FFT exclusion review and harmonic recalculation."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, QThread, Slot
from PySide6.QtWidgets import QDialog, QMessageBox

from Main_App.processing.missing_condition_outputs import missing_output_exclusions_changed
from Main_App.projects.preprocessing_settings import (
    normalize_manual_excluded_participant_conditions,
    normalize_manual_excluded_recording_conditions,
)
from .participant_condition_exclusions_dialog import ParticipantConditionExclusionsDialog

logger = logging.getLogger(__name__)


class _SettingsWorkerUiBridge(QObject):
    """Marshal Settings worker callbacks onto the main GUI thread."""

    def __init__(
        self,
        *,
        result_callback: Callable[[object], None],
        failed_callback: Callable[[str], None] | None = None,
        progress_callback: Callable[[str], None] | None = None,
        phase_progress_callback: Callable[[str, int, int, str], None] | None = None,
        thread_finished_callback: Callable[[], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._result_callback = result_callback
        self._failed_callback = failed_callback
        self._progress_callback = progress_callback
        self._phase_progress_callback = phase_progress_callback
        self._thread_finished_callback = thread_finished_callback
        self._handling_result = False
        self._thread_finished_pending = False

    def start(self, thread, worker):
        """Install reliable cleanup for both terminal signals before starting."""
        thread.started.connect(worker.run)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(self.handle_result)
        if self._failed_callback is not None:
            worker.failed.connect(thread.quit)
            worker.failed.connect(worker.deleteLater)
            worker.failed.connect(self.handle_failed)
        if self._progress_callback is not None:
            worker.progress.connect(self.handle_progress)
        if self._phase_progress_callback is not None:
            worker.phase_progress.connect(self.handle_phase_progress)
        thread.finished.connect(self.handle_thread_finished)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _deliver(self, callback, payload):
        self._handling_result = True
        try:
            if callback is not None:
                callback(payload)
        finally:
            self._handling_result = False
            if self._thread_finished_pending:
                self.handle_thread_finished()

    @Slot(object)
    def handle_result(self, result: object) -> None:
        self._deliver(self._result_callback, result)

    @Slot(str)
    def handle_failed(self, message: str) -> None:
        self._deliver(self._failed_callback, message)

    @Slot(str)
    def handle_progress(self, message: str) -> None:
        if self._progress_callback is not None:
            self._progress_callback(message)

    @Slot(str, int, int, str)
    def handle_phase_progress(
        self,
        phase_id: str,
        completed_units: int,
        total_units: int,
        message: str,
    ) -> None:
        if self._phase_progress_callback is not None:
            self._phase_progress_callback(
                phase_id,
                completed_units,
                total_units,
                message,
            )

    @Slot()
    def handle_thread_finished(self) -> None:
        # Result handlers can open a modal review. Its nested event loop may
        # deliver thread.finished before that handler returns to its controls.
        if self._handling_result:
            self._thread_finished_pending = True
            return
        self._thread_finished_pending = False
        callback = self._thread_finished_callback
        self._thread_finished_callback = None
        try:
            if callback is not None:
                callback()
        finally:
            self.deleteLater()


def _delete_failed_start(worker, bridge, thread):
    for obj in (worker, bridge, thread):
        try:
            obj.deleteLater()
        except RuntimeError:
            pass


def _show_running_activity(panel, operation):
    try:
        panel._begin_settings_post_processing_activity()
    except Exception:  # noqa: BLE001 - presentation failure must leave the running worker owned
        logger.exception("settings_post_processing_activity_presentation_failed")
        panel._set_harmonic_recalculation_status(
            f"{operation} is still running in the background; "
            "progress could not be shown on the processing page.", "warning",
        )


def start_full_fft_grid_review(
    panel,
    *,
    recalculate_after: bool,
    accept_on_success: bool = False,
) -> bool:
    if panel.project is None:
        return False
    owner = getattr(panel, "host", None) or panel
    if getattr(owner, "_settings_full_fft_grid_qc_thread", None) is not None:
        QMessageBox.information(
            panel,
            "FFT Grid Check Already Running",
            "FPVS Toolbox is already checking processed FFT grids.",
        )
        return False
    if getattr(owner, "_settings_harmonic_recalc_thread", None) is not None:
        QMessageBox.information(
            panel,
            "Recalculation Already Running",
            "Wait for harmonic recalculation to finish before checking FFT grids.",
        )
        return False
    try:
        from Main_App.gui.project_workflows import (
            _processing_cache_reset_is_busy,
        )

        project_operation_busy = _processing_cache_reset_is_busy(owner)
    except (AttributeError, RuntimeError):
        project_operation_busy = False
    if project_operation_busy:
        QMessageBox.information(
            panel,
            "Project Operation In Progress",
            "Wait for the current data-quality, processing, post-processing, "
            "or cache-reset operation before checking FFT grids.",
        )
        return False
    try:
        from Main_App.workers.full_fft_grid_qc_worker import FullFftGridQcWorker
        thread = QThread(owner)
        worker = FullFftGridQcWorker(panel.project.project_root)
        worker.moveToThread(thread)
    except Exception as exc:  # noqa: BLE001
        QMessageBox.warning(
            panel,
            "FFT Grid Check Unavailable",
            f"The FFT grid check could not start: {exc}",
        )
        return False

    panel._set_harmonic_recalculation_status(
        "Checking processed FullFFT grids for incompatible crop lengths...",
        "info",
    )
    panel._set_full_fft_grid_review_controls_enabled(False)
    owner._settings_full_fft_grid_qc_thread = thread
    owner._settings_full_fft_grid_qc_worker = worker
    panel._lock_settings_navigation()
    resume_frequency_postprocessing_after_release = False
    frequency_postprocessing_resume_started = False
    activity_handed_off = False

    def _resume_frequency_postprocessing_once() -> None:
        nonlocal frequency_postprocessing_resume_started
        if frequency_postprocessing_resume_started:
            return
        frequency_postprocessing_resume_started = True
        panel._resume_frequency_domain_post_processing(all_settings_saved=accept_on_success)

    def _release_worker() -> None:
        owner._settings_full_fft_grid_qc_thread = None
        owner._settings_full_fft_grid_qc_worker = None
        owner._settings_full_fft_grid_qc_bridge = None
        if getattr(owner, "_settings_harmonic_recalc_thread", None) is None:
            panel._set_full_fft_grid_review_controls_enabled(True)
        panel._unlock_settings_navigation_if_idle()
        if resume_frequency_postprocessing_after_release:
            _resume_frequency_postprocessing_once()
        elif accept_on_success:
            panel._finish_settings_post_processing_activity_when_idle(
                return_home=False if not activity_handed_off else None,
            )

    def _handle_finished(audit: object) -> None:
        nonlocal activity_handed_off
        nonlocal resume_frequency_postprocessing_after_release
        candidates = tuple(getattr(audit, "review_candidates", ()) or ())
        missing_outputs = tuple(getattr(audit, "missing_condition_outputs", ()) or ())
        should_open = (
            bool(candidates)
            or bool(missing_outputs)
            or bool(
                getattr(audit, "has_unresolved_grid_conflict", False)
            )
            or not recalculate_after
        )
        recording_review = any(
            str(getattr(observation, "recording_id", "") or "").strip()
            for observation in (
                (*missing_outputs, *getattr(audit, "observations", ())) or candidates
            )
        )
        accepted = True
        current_exclusions = normalize_manual_excluded_participant_conditions(
            panel._manual_excluded_participant_conditions
        )
        current_recording_exclusions = (
            normalize_manual_excluded_recording_conditions(
                panel._manual_excluded_recording_conditions
            )
        )
        proposed_exclusions = current_exclusions
        proposed_recording_exclusions = current_recording_exclusions
        if should_open:
            if recording_review:
                dialog = ParticipantConditionExclusionsDialog(
                    audit,
                    panel._manual_excluded_participant_conditions,
                    panel,
                    excluded_recording_conditions=(
                        panel._manual_excluded_recording_conditions
                    ),
                )
            else:
                dialog = ParticipantConditionExclusionsDialog(
                    audit,
                    panel._manual_excluded_participant_conditions,
                    panel,
                )
            accepted = dialog.exec() == QDialog.Accepted
            if accepted:
                proposed_exclusions = (
                    dialog.excluded_participant_conditions()
                )
                if recording_review:
                    proposed_recording_exclusions = (
                        dialog.excluded_recording_conditions()
                    )
        if not accepted:
            panel._restore_harmonic_settings_after_cancel()
            panel._set_harmonic_recalculation_status(
                "FFT crop exclusion review was cancelled.",
                "warning",
            )
            return
        needs_processing = any(row.requires_processing for row in missing_outputs) or (
            missing_output_exclusions_changed(
                missing_outputs,
                current_exclusions, proposed_exclusions,
                current_recording_exclusions, proposed_recording_exclusions,
            )
        )
        if recalculate_after and not needs_processing:
            compatible = (
                audit.is_compatible_with_exclusions(
                    proposed_exclusions,
                    recording_exclusions=proposed_recording_exclusions,
                )
                if recording_review
                else audit.is_compatible_with_exclusions(
                    proposed_exclusions
                )
            )
            if not compatible:
                panel._restore_harmonic_settings_after_cancel()
                panel._set_harmonic_recalculation_status(
                    "Harmonic recalculation is waiting for one compatible "
                    "included FFT grid.",
                    "warning",
                )
                QMessageBox.warning(
                    panel,
                    "Incompatible FFT Grids Still Included",
                    "The included participant-condition workbooks still use "
                    "more than one FFT grid, contain an invalid FullFFT header, "
                    "or leave no usable workbook. Adjust the checked exclusions "
                    "before recalculating harmonics.",
                )
                return
        normalized_proposed = normalize_manual_excluded_participant_conditions(
            proposed_exclusions
        )
        normalized_recording_proposed = (
            normalize_manual_excluded_recording_conditions(
                proposed_recording_exclusions
            )
        )
        exclusions_changed = (
            normalized_proposed != current_exclusions
            or normalized_recording_proposed != current_recording_exclusions
        )
        if exclusions_changed and not panel._save_participant_condition_exclusions(
            normalized_proposed,
            recording_exclusions=normalized_recording_proposed,
            invalidate_outputs=True,
        ):
            panel._restore_harmonic_settings_after_cancel()
            return
        if needs_processing:
            panel._clear_harmonic_settings_rollback()
            panel._set_harmonic_recalculation_status(
                (
                    "Condition exclusions saved. Rerun Processing after restoring "
                    "missing condition data or confirming its exclusion."
                    if exclusions_changed else
                    "Missing condition inputs still need review. Restore complete source "
                    "data or explicitly exclude those conditions, then rerun Processing."
                ),
                "warning",
            )
            return
        if recalculate_after:
            if exclusions_changed:
                # The active FullFFT cohort changed, so neutral FullFFT
                # provenance and frequency-domain QC must be rebuilt too.
                panel._clear_harmonic_settings_rollback()
                resume_frequency_postprocessing_after_release = True
                activity_handed_off = True
                if (
                    getattr(owner, "_settings_full_fft_grid_qc_thread", None)
                    is None
                ):
                    _resume_frequency_postprocessing_once()
                return
            if panel._start_harmonic_recalculation(
                accept_on_success=accept_on_success
            ):
                activity_handed_off = True
            else:
                panel._restore_harmonic_settings_after_cancel()
        else:
            panel._set_harmonic_recalculation_status(
                "Participant-condition exclusions saved. Recalculate harmonics "
                "to rebuild the project-wide selection.",
                "success",
            )

    def _handle_failed(message: str) -> None:
        panel._restore_harmonic_settings_after_cancel()
        panel._set_harmonic_recalculation_status(
            f"FFT grid check failed: {message}",
            "warning",
        )
        QMessageBox.warning(panel, "FFT Grid Check Failed", message)

    bridge = _SettingsWorkerUiBridge(
        result_callback=_handle_finished,
        failed_callback=_handle_failed,
        thread_finished_callback=_release_worker,
        parent=owner,
    )
    owner._settings_full_fft_grid_qc_bridge = bridge
    try:
        bridge.start(thread, worker)
    except Exception as exc:  # noqa: BLE001
        owner._settings_full_fft_grid_qc_thread = None
        owner._settings_full_fft_grid_qc_worker = None
        owner._settings_full_fft_grid_qc_bridge = None
        panel._set_full_fft_grid_review_controls_enabled(True)
        panel._unlock_settings_navigation_if_idle()
        _delete_failed_start(worker, bridge, thread)
        QMessageBox.warning(
            panel,
            "FFT Grid Check Unavailable",
            f"The FFT grid check could not start: {exc}",
        )
        return False
    if accept_on_success:
        _show_running_activity(panel, "The FFT grid check")
    return True


def start_harmonic_recalculation(panel, *, accept_on_success: bool = False) -> bool:
    if panel.project is None:
        return False
    owner = getattr(panel, "host", None) or panel
    cache_reset_thread = getattr(owner, "_project_processing_cache_thread", None)
    cache_reset_is_running = getattr(cache_reset_thread, "isRunning", None)
    try:
        cache_reset_active = bool(
            callable(cache_reset_is_running) and cache_reset_is_running()
        )
    except RuntimeError:
        cache_reset_active = False
    if cache_reset_active:
        QMessageBox.information(
            panel,
            "Cache Reset In Progress",
            "Wait for the project processing-cache reset to finish before "
            "recalculating harmonics.",
        )
        return False
    if getattr(owner, "_settings_harmonic_recalc_thread", None) is not None:
        QMessageBox.information(
            panel,
            "Recalculation Already Running",
            "FPVS Toolbox is already recalculating harmonic selection for this project.",
        )
        return False
    try:
        from Main_App.workers.harmonic_selection_worker import (
            ProcessingHarmonicSelectionWorker,
        )
        thread = QThread(owner)
        worker = ProcessingHarmonicSelectionWorker(panel.project)
        worker.moveToThread(thread)
    except Exception as exc:  # noqa: BLE001
        QMessageBox.warning(
            panel,
            "Recalculation Unavailable",
            f"Harmonic recalculation could not start: {exc}",
        )
        return False

    panel._set_harmonic_recalculation_status(
        "Recalculating harmonics and rebuilding Summed-BCA outputs from existing processed workbooks...",
        "info",
    )
    panel._set_full_fft_grid_review_controls_enabled(False)
    owner._settings_harmonic_recalc_thread = thread
    owner._settings_harmonic_recalc_worker = worker
    panel._lock_settings_navigation()
    activity_return_home = False
    active_phase_id = "harmonic_selection"

    def _handle_progress(message: str) -> None:
        if not panel._settings_post_processing_activity_is_active():
            return
        from Main_App.gui.processing_workflows import (
            _post_processing_phase_display_state,
        )

        title, display_message, phase_index = (
            _post_processing_phase_display_state(active_phase_id)
        )
        panel._set_settings_post_processing_stage(
            title=title,
            message=display_message,
            step=f"Post-processing phase {phase_index}",
        )

    def _handle_phase_progress(
        phase_id: str,
        completed_units: int,
        total_units: int,
        message: str,
    ) -> None:
        nonlocal active_phase_id
        active_phase_id = str(phase_id)
        if not panel._settings_post_processing_activity_is_active():
            return
        from Main_App.gui import shell_status
        from Main_App.gui.processing_workflows import (
            _post_processing_phase_display_state,
        )

        title, display_message, phase_index = (
            _post_processing_phase_display_state(active_phase_id, message)
        )
        panel._set_settings_post_processing_stage(
            title=title,
            message=display_message,
            step=(
                f"Post-processing phase {phase_index} of "
                f"{max(1, int(total_units))}"
            ),
        )
        shell_status.update_post_processing_progress(
            owner,
            completed_units=completed_units,
            total_units=total_units,
            phase_index=phase_index,
        )

    def _handle_finished(result: object) -> None:
        nonlocal activity_return_home
        payload = result if isinstance(result, dict) else {}
        if payload.get("ok") or payload.get("selection_recalculated"):
            from Main_App.gui.processing_workflows import mark_cached_loreta_source_maps_stale

            mark_cached_loreta_source_maps_stale(owner)
        if payload.get("ok"):
            activity_return_home = bool(accept_on_success)
            panel._clear_harmonic_settings_rollback()
            workbook_path = payload.get("workbook_path", "")
            panel._initial_harmonic_settings_signature = (
                panel._harmonic_settings_signature_from_preprocessing(
                    panel._project_preprocessing()
                )
            )
            warning = payload.get("export_warning")
            if warning:
                title = "Harmonics Saved with an Export Warning"
                summary = "Harmonic selection was saved. An optional workbook could not be exported."
                detail = f"{summary}\n\n{warning}"
            elif (payload.get("downstream_postprocessing") or {}).get("rebuild_skipped"):
                title = "Harmonics Recalculated"
                summary = "Harmonic selection is unchanged. The existing workbooks are current."
                detail = summary
            elif payload.get("downstream_rebuilt") is False:
                title = "Harmonics Recalculated"
                summary = "Harmonic selection was saved."
                detail = summary
            else:
                title = "Harmonics and Outputs Rebuilt"
                summary = f"Harmonics and downstream Summed-BCA outputs rebuilt: {workbook_path}"
                detail = "Harmonic selection and downstream Summed-BCA outputs were rebuilt from the existing processed workbooks."
            panel._set_harmonic_recalculation_status(summary, "warning" if warning else "success")
            show_result = QMessageBox.warning if warning else QMessageBox.information
            show_result(panel, title, f"{detail}\n\nSelection audit:\n{workbook_path}")
        else:
            if payload.get("selection_recalculated"):
                # A new canonical selection was already accepted. Keep its
                # matching settings and the downstream failed/stale state.
                panel._clear_harmonic_settings_rollback()
            else:
                panel._restore_harmonic_settings_after_cancel()
            message = str(payload.get("error") or "Unknown error")
            panel._set_harmonic_recalculation_status(
                f"Harmonic recalculation failed: {message}",
                "warning",
            )
            QMessageBox.warning(
                panel,
                "Harmonic Recalculation Failed",
                message,
            )

    def _release_worker() -> None:
        owner._settings_harmonic_recalc_thread = None
        owner._settings_harmonic_recalc_worker = None
        owner._settings_harmonic_recalc_bridge = None
        panel._set_full_fft_grid_review_controls_enabled(True)
        panel._unlock_settings_navigation_if_idle()
        if accept_on_success:
            panel._finish_settings_post_processing_activity_when_idle(
                return_home=activity_return_home,
            )

    bridge = _SettingsWorkerUiBridge(
        result_callback=_handle_finished,
        progress_callback=_handle_progress,
        phase_progress_callback=_handle_phase_progress,
        thread_finished_callback=_release_worker,
        parent=owner,
    )
    owner._settings_harmonic_recalc_bridge = bridge
    try:
        bridge.start(thread, worker)
    except Exception as exc:  # noqa: BLE001
        owner._settings_harmonic_recalc_thread = None
        owner._settings_harmonic_recalc_worker = None
        owner._settings_harmonic_recalc_bridge = None
        panel._set_full_fft_grid_review_controls_enabled(True)
        panel._unlock_settings_navigation_if_idle()
        _delete_failed_start(worker, bridge, thread)
        QMessageBox.warning(
            panel,
            "Recalculation Unavailable",
            f"Harmonic recalculation could not start: {exc}",
        )
        return False
    if accept_on_success:
        _show_running_activity(panel, "Harmonic recalculation")
    return True
