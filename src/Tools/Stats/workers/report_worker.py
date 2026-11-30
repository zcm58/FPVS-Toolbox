"""Assemble and export a Stats report while preserving committed workbook outcomes."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from Tools.Stats.analysis.prepared_analysis import PreparedAnalysisPayload
from Tools.Stats.workers.step_callbacks import (
    CancelCheck,
    ProgressCallback,
    copy_frames,
    emit_progress,
    is_cancelled,
    require_payload,
    worker_progress_adapter,
)


def run_report_bundle_step(
    progress_or_config: object | None = None,
    message_emit: Callable[[str], None] | None = None,
    *,
    config: Mapping[str, object] | None = None,
    prepared_payload: PreparedAnalysisPayload | None = None,
    cancel_token: object | None = None,
    cancel_check: CancelCheck | None = None,
    progress_callback: ProgressCallback | None = None,
    export_path: str | Path | None = None,
    prior_results: Mapping[object, object] | None = None,
    step_results: Mapping[object, object] | None = None,
    **_ignored: object,
) -> dict[str, object]:
    """Build the reporting bundle, using a lazy import to avoid Qt coupling."""

    if isinstance(progress_or_config, Mapping) and config is None:
        config = progress_or_config
        if message_emit is not None and cancel_token is None:
            cancel_token = message_emit
            message_emit = None
    elif callable(progress_or_config) and progress_callback is None:
        progress_callback = worker_progress_adapter(progress_or_config)
    message_callback = message_emit if callable(message_emit) else lambda _text: None
    resolved_config = dict(config or {})
    if export_path is not None:
        resolved_config["export_path"] = export_path
    if prepared_payload is not None:
        payload = require_payload(prepared_payload)
        resolved_config.setdefault("prepared_payload", payload)
        resolved_config.setdefault("mode", payload.mode.value)
        resolved_config.setdefault("alpha", payload.run_spec.alpha)
    if prior_results is not None and step_results is not None:
        raise ValueError("Supply prior_results or step_results, not both.")
    results = prior_results if prior_results is not None else step_results
    effective_results = results or resolved_config.get("prior_results") or resolved_config.get("step_payloads") or {}
    if not isinstance(effective_results, Mapping):
        raise TypeError("prior_results/step_results must be a mapping.")
    identity_payload = prepared_payload
    configured_payload = resolved_config.get("prepared_payload")
    if identity_payload is None and isinstance(
        configured_payload,
        PreparedAnalysisPayload,
    ):
        identity_payload = configured_payload
    requested_export_path = resolved_config.get("export_path")
    identity = None if identity_payload is None else identity_payload.preparation_id
    result = {
        "config": resolved_config,
        "prior_results": dict(effective_results),
        "prepared_payload": identity_payload,
        "preparation_id": identity,
        "export_frames": {},
        "frames": {},
        "exported": False,
        "numeric_exported": False,
        "export_path": "",
    }

    def cancelled() -> bool:
        return is_cancelled(cancel_check, cancel_token)

    def cancel_result(status_code: str, message: str) -> dict[str, object]:
        return {**result, "status": "cancelled", "status_code": status_code, "message": message}

    def failed_report(error: Exception, *, assembled: bool) -> dict[str, object]:
        detail = f"{type(error).__name__}: {error}"
        fallback_error = ""
        if requested_export_path and not cancelled():
            message_callback(
                "Full report workbook export failed; attempting numeric-only workbook export."
                if assembled
                else "Report assembly failed; attempting numeric-only workbook export."
            )
            try:
                from Tools.Stats.reporting.inference_report import write_native_numeric_workbook

                path = write_native_numeric_workbook(
                    identity_payload,
                    effective_results,
                    requested_export_path,
                    report_error=detail,
                )
                result.update(numeric_exported=True, export_path=str(path))
            except Exception as exc:
                fallback_error = f"{type(exc).__name__}: {exc}"
        if cancelled():
            return cancel_result("cancelled_during_report_bundle", "Report assembly was cancelled.")
        message = (
            f"Native report assembly succeeded, but workbook export failed: {detail}"
            if assembled
            else f"Native report assembly failed: {detail}"
        )
        if result["numeric_exported"]:
            message += "; a numeric-only workbook was exported successfully."
        elif fallback_error:
            message += f"; numeric-only workbook export also failed: {fallback_error}"
        return {
            **result,
            "status": "failed",
            "status_code": "reporting_failed",
            "message": message,
            "report_error": detail,
            "fallback_error": fallback_error,
        }

    if cancelled():
        return cancel_result("cancelled_before_report_bundle", "Report assembly was cancelled before it started.")
    total_progress = 2 if requested_export_path else 1
    emit_progress(progress_callback, 0, total_progress)
    message_callback("Assembling the native inference report bundle.")
    try:
        from Tools.Stats.reporting.inference_report import build_native_inference_report

        bundle = build_native_inference_report(
            mode=str(resolved_config.get("mode", "multi")),
            prepared_payload=resolved_config.get("prepared_payload"),
            prior_results=effective_results,
            alpha=float(resolved_config.get("alpha", 0.05)),
            export_path=requested_export_path,
        )
        if not callable(getattr(bundle, "to_frames", None)):
            raise TypeError("build_native_inference_report did not return an exportable report bundle.")
        frames = bundle.to_frames(export_path=requested_export_path)
    except Exception as exc:
        return failed_report(exc, assembled=False)

    if cancelled():
        return cancel_result("cancelled_after_report_assembly", "Report export was cancelled after report assembly.")
    failure = None
    if requested_export_path:
        message_callback("Writing the native inference workbook.")
        try:
            from Tools.Stats.reporting.inference_report import write_native_inference_workbook

            path = write_native_inference_workbook(bundle, requested_export_path)
            result.update(exported=True, numeric_exported=True, export_path=str(path))
        except Exception as exc:
            failure = failed_report(exc, assembled=True)
            if failure["status"] == "cancelled":
                return failure
    if failure is None:
        emit_progress(progress_callback, total_progress, total_progress)
        result.update(
            status="ok",
            status_code="report_bundle_ok",
            message="Report bundle assembled and workbook exported." if result["exported"] else "Report bundle assembled.",
            report_text=str(getattr(bundle, "at_a_glance", "")),
            detailed_methods=str(getattr(bundle, "detailed_methods", "")),
        )
    return {
        **(failure or result),
        "primary_object": bundle,
        "result": bundle,
        "report_bundle": bundle,
        "export_frames": copy_frames(frames),
        "frames": copy_frames(frames),
    }
