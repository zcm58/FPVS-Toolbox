"""Payload, frame and callback conventions shared by native Stats workers."""

from collections.abc import Callable, Mapping

import pandas as pd

from Tools.Stats.analysis.prepared_analysis import PreparedAnalysisPayload

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]


def require_payload(
    prepared_payload: PreparedAnalysisPayload,
) -> PreparedAnalysisPayload:
    if not isinstance(prepared_payload, PreparedAnalysisPayload):
        raise TypeError("prepared_payload must be a PreparedAnalysisPayload produced by run_prepare_analysis.")
    return prepared_payload


def copy_frames(
    frames: Mapping[str, pd.DataFrame],
) -> dict[str, pd.DataFrame]:
    return {str(name): frame.copy(deep=True) for name, frame in frames.items()}


def is_cancelled(
    cancel_check: CancelCheck | None = None,
    cancel_token: object | None = None,
) -> bool:
    if cancel_check is not None and bool(cancel_check()):
        return True
    if cancel_token is None:
        return False
    if callable(cancel_token):
        return bool(cancel_token())
    for attribute in ("is_cancelled", "is_set", "cancelled"):
        if not hasattr(cancel_token, attribute):
            continue
        value = getattr(cancel_token, attribute)
        return bool(value() if callable(value) else value)
    return False


def emit_progress(
    callback: ProgressCallback | None,
    completed: int,
    total: int,
) -> None:
    if callback is not None:
        callback(int(completed), int(total))


def worker_progress_adapter(
    progress_emit: Callable[[int], None] | None,
) -> ProgressCallback | None:
    if progress_emit is None:
        return None

    def adapted(completed: int, total: int) -> None:
        denominator = max(1, int(total))
        percent = int(round(100 * int(completed) / denominator))
        progress_emit(max(0, min(100, percent)))

    return adapted
