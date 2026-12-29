"""Qt signals for the shared post-processing operation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

from Main_App.processing.post_processing_pipeline import (
    POST_PROCESSING_PHASE_COUNT,
    PostProcessingPipeline,
    PostProcessingStepResult,
    run_postprocessing_from_selection,
)


class PostProcessingPipelineWorker(QObject):
    """Publish progress and completion on the owning desktop worker thread."""

    progress = Signal(str)
    phase_progress = Signal(str, int, int, str)
    log_message = Signal(str, int)
    finished = Signal(dict)

    def __init__(
        self,
        project: Any,
        *,
        resume_from_selection: bool = False,
        selection_metadata: Mapping[str, object] | None = None,
        previous_selection_fingerprint: str | None = None,
        provisional_cache: Any | None = None,
        retained_batch: Any | None = None,
    ) -> None:
        super().__init__()
        self._pipeline = PostProcessingPipeline(
            project,
            resume_from_selection=resume_from_selection,
            selection_metadata=selection_metadata,
            previous_selection_fingerprint=previous_selection_fingerprint,
            provisional_cache=provisional_cache,
            retained_batch=retained_batch,
            progress_callback=self.progress.emit,
            phase_progress_callback=self.phase_progress.emit,
            log_callback=self.log_message.emit,
        )

    @Slot()
    def run(self) -> None:
        self.finished.emit(self._pipeline.run())


__all__ = [
    "POST_PROCESSING_PHASE_COUNT",
    "PostProcessingPipelineWorker",
    "PostProcessingStepResult",
    "run_postprocessing_from_selection",
]
