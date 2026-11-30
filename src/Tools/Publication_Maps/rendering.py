"""Publication scalp-map figure rendering."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import mne
import numpy as np
import pandas as pd
from scipy.spatial import QhullError

from Main_App.exports.figure_style import (
    apply_axis_text_style,
    apply_matplotlib_figure_style,
    figure_text_kwargs,
)
from Tools.Publication_Maps.colormaps import scalp_colormap
from Tools.Publication_Maps.excel_inputs import load_publication_dataset_index
from Tools.Publication_Maps.models import (
    ColorBounds,
    DEFAULT_Z_SCORE_THRESHOLD,
    Diagnostic,
    PublicationMapInputError,
    PublicationMapRequest,
    PublicationMapResult,
    PublicationMetric,
    ScalpMapGeometry,
)
from Tools.Publication_Maps.output_contract import PublicationArtifactTransaction
from Tools.Publication_Maps.scalp_io import align_render_values, require_compatible_geometry

apply_matplotlib_figure_style()

BCA_CMAP = scalp_colormap(name="FpvsDetailedScalpSequential")
JOURNAL_TEXT_WIDTH_IN = 6.5
SURFACE_PAIR_ASPECT = 0.76


@dataclass(frozen=True, slots=True)
class ScalpMapLayoutStyle:
    """Renderer-owned geometry for one ordinary Scalp Maps figure family."""

    single_map_figsize: tuple[float, float]
    paired_map_figsize: tuple[float, float]
    combined_paired_map_figsize: tuple[float, float]
    combined_paired_three_row_map_figsize: tuple[float, float]
    combined_map_left: float = 0.07
    combined_map_width: float = 0.31
    combined_second_col_left: float = 0.49
    combined_colorbar_left: float = 0.86
    combined_colorbar_width: float = 0.025
    combined_two_metric_top_row_bottom: float = 0.555
    combined_two_metric_bottom_row_bottom: float = 0.10
    paired_figure_title_y: float = 0.98
    paired_figure_title_top: float = 0.78
    combined_figure_title_y: float = 0.985
    combined_title_reserved_top: float = 0.87
    combined_title_reserved_bottom: float = 0.065
    combined_title_reserved_min_gap: float = 0.012
    combined_default_top: float = 0.94
    combined_default_bottom: float = 0.075
    combined_default_min_gap: float = 0.035
    combined_map_aspect: float = 1.0


SINGLE_GROUP_LAYOUT_STYLE = ScalpMapLayoutStyle(
    single_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 5.6),
    paired_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 3.4),
    combined_paired_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 5.8),
    combined_paired_three_row_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 8.0),
)
PAIRED_CONDITION_LAYOUT_STYLE = ScalpMapLayoutStyle(
    single_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 5.6),
    paired_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 3.4),
    combined_paired_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 5.8),
    combined_paired_three_row_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 8.0),
)
MULTI_GROUP_LAYOUT_STYLE = ScalpMapLayoutStyle(
    single_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 5.6),
    paired_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 3.4),
    combined_paired_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 5.8),
    combined_paired_three_row_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 8.0),
)


def _surface_layout(style: ScalpMapLayoutStyle) -> ScalpMapLayoutStyle:
    """Give the wide front/back pairs more horizontal space at journal width."""
    return replace(
        style,
        single_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 4.35),
        paired_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 2.9),
        combined_paired_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 4.8),
        combined_paired_three_row_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 6.9),
        combined_map_left=0.035,
        combined_second_col_left=0.445,
        combined_map_width=0.355,
        combined_map_aspect=SURFACE_PAIR_ASPECT,
    )

# Compatibility aliases for existing renderer and test imports. Caller-specific
# code should use the immutable style owners above.
SINGLE_MAP_FIGSIZE = SINGLE_GROUP_LAYOUT_STYLE.single_map_figsize
PAIRED_MAP_FIGSIZE = PAIRED_CONDITION_LAYOUT_STYLE.paired_map_figsize
COMBINED_PAIRED_MAP_FIGSIZE = (
    PAIRED_CONDITION_LAYOUT_STYLE.combined_paired_map_figsize
)
COMBINED_PAIRED_THREE_ROW_MAP_FIGSIZE = (
    PAIRED_CONDITION_LAYOUT_STYLE.combined_paired_three_row_map_figsize
)
COMBINED_PAIRED_MAP_LEFT = PAIRED_CONDITION_LAYOUT_STYLE.combined_map_left
COMBINED_PAIRED_MAP_WIDTH = PAIRED_CONDITION_LAYOUT_STYLE.combined_map_width
COMBINED_PAIRED_SECOND_COL_LEFT = (
    PAIRED_CONDITION_LAYOUT_STYLE.combined_second_col_left
)
COMBINED_PAIRED_COLORBAR_LEFT = (
    PAIRED_CONDITION_LAYOUT_STYLE.combined_colorbar_left
)
COMBINED_PAIRED_COLORBAR_WIDTH = (
    PAIRED_CONDITION_LAYOUT_STYLE.combined_colorbar_width
)
COMBINED_PAIRED_TOP_ROW_BOTTOM = (
    PAIRED_CONDITION_LAYOUT_STYLE.combined_two_metric_top_row_bottom
)
COMBINED_PAIRED_BOTTOM_ROW_BOTTOM = (
    PAIRED_CONDITION_LAYOUT_STYLE.combined_two_metric_bottom_row_bottom
)
SNR_COLORBAR_LABEL = "Signal to Noise Ratio"
ZSCORE_COLORBAR_LABEL = "Z Score"
ZSCORE_UNDER_COLOR = "#ffffff"
COMBINED_PAIRED_METRIC_ORDER = (
    PublicationMetric.BCA,
    PublicationMetric.SNR,
    PublicationMetric.Z_SCORE,
)
BCA_COLORBAR_LABEL = "Baseline-corrected amplitude (µV)"


def _request_metrics(request: PublicationMapRequest) -> tuple[PublicationMetric, ...]:
    metrics: list[PublicationMetric] = []
    for metric in request.metrics:
        normalized = PublicationMetric(metric)
        if normalized not in metrics:
            metrics.append(normalized)
    return tuple(metrics) or (PublicationMetric.BCA,)


def validate_group_comparison_requests(
    requests: Sequence[PublicationMapRequest],
) -> bool:
    """Validate the exact two-group, one-condition comparison contract."""

    normalized = tuple(requests)
    enabled = tuple(
        bool(request.export_group_comparison_figure) for request in normalized
    )
    comparison_ids_present = any(
        bool(request.group_comparison_ids) for request in normalized
    )
    if not any(enabled):
        if comparison_ids_present:
            raise ValueError(
                "Scalp Maps group comparison IDs require comparison export to be enabled."
            )
        return False
    if len(normalized) != 2 or not all(enabled):
        raise ValueError(
            "Scalp Maps group comparison requires exactly two enabled group requests."
        )
    baseline = replace(
        normalized[0],
        group_id=None,
        group_label=None,
        group_folder=None,
    )
    if any(
        replace(
            request,
            group_id=None,
            group_label=None,
            group_folder=None,
        )
        != baseline
        for request in normalized[1:]
    ):
        raise ValueError(
            "Scalp Maps group comparison requests may differ only by canonical group."
        )
    if any(
        request.export_paired_figures or request.paired_conditions
        for request in normalized
    ):
        raise ValueError(
            "Group comparison cannot be combined with paired-condition figures."
        )
    conditions = tuple(tuple(request.conditions) for request in normalized)
    if any(len(condition_set) != 1 for condition_set in conditions):
        raise ValueError(
            "Scalp Maps group comparison requires exactly one selected condition."
        )
    if conditions[0] != conditions[1]:
        raise ValueError(
            "Scalp Maps group comparison requests must use the same condition."
        )

    request_ids = tuple(str(request.group_id or "").strip() for request in normalized)
    if any(not group_id for group_id in request_ids):
        raise ValueError("Scalp Maps group comparison requires canonical group IDs.")
    if len({group_id.casefold() for group_id in request_ids}) != 2:
        raise ValueError(
            "Scalp Maps group comparison requires two distinct canonical group IDs."
        )
    comparison_ids = tuple(
        str(group_id).strip() for group_id in normalized[0].group_comparison_ids
    )
    if len(comparison_ids) != 2 or tuple(
        group_id.casefold() for group_id in comparison_ids
    ) != tuple(group_id.casefold() for group_id in request_ids):
        raise ValueError(
            "Scalp Maps group comparison IDs must match the ordered canonical group requests."
        )
    if any(
        tuple(
            str(group_id).strip().casefold()
            for group_id in request.group_comparison_ids
        )
        != tuple(group_id.casefold() for group_id in comparison_ids)
        for request in normalized[1:]
    ):
        raise ValueError(
            "Scalp Maps group comparison requests must use the same ordered group IDs."
        )
    if any(not str(request.group_label or "").strip() for request in normalized):
        raise ValueError("Scalp Maps group comparison requires canonical group labels.")
    if any(not str(request.group_folder or "").strip() for request in normalized):
        raise ValueError(
            "Scalp Maps group comparison requires canonical group output folders."
        )
    if not normalized[0].export_png and not normalized[0].export_pdf:
        raise ValueError("Scalp Maps group comparison requires PNG and/or PDF export.")
    return True


def validate_group_comparison_project_groups(
    requests: Sequence[PublicationMapRequest],
) -> None:
    """Require the request pair to equal the project's full canonical group set."""

    normalized = tuple(requests)
    validate_group_comparison_requests(normalized)
    try:
        index = load_publication_dataset_index(
            normalized[0].input_root,
            project_root=normalized[0].project_root,
        )
    except Exception as exc:
        raise PublicationMapInputError(
            f"Unable to validate Scalp Maps comparison groups: {exc}"
        ) from exc
    canonical_ids = tuple(group.group_id for group in index.ordered_groups)
    requested_ids = tuple(
        str(group_id).strip() for group_id in normalized[0].group_comparison_ids
    )
    if len(canonical_ids) != 2 or tuple(
        group_id.casefold() for group_id in canonical_ids
    ) != tuple(group_id.casefold() for group_id in requested_ids):
        raise PublicationMapInputError(
            "The side-by-side group figure is available only when the project "
            "has exactly two canonical groups, in canonical order. Project "
            f"groups: {', '.join(canonical_ids) or '(none)'}; requested: "
            f"{', '.join(requested_ids)}."
        )


def _group_comparison_identity(
    requests: Sequence[PublicationMapRequest],
) -> tuple[str, str, str]:
    normalized = tuple(requests)
    validate_group_comparison_requests(normalized)
    condition = str(normalized[0].conditions[0])
    first_id, second_id = (
        str(group_id).strip() for group_id in normalized[0].group_comparison_ids
    )
    return condition, first_id, second_id


def _validate_group_comparison_results(
    results: Sequence[PublicationMapResult],
    requests: Sequence[PublicationMapRequest],
) -> ScalpMapGeometry | None:
    normalized_results = tuple(results)
    normalized_requests = tuple(requests)
    validate_group_comparison_requests(normalized_requests)
    if len(normalized_results) != 2:
        raise ValueError(
            "Scalp Maps group comparison requires exactly two completed group results."
        )
    condition = normalized_requests[0].conditions[0]
    expected_metrics = {
        metric.value for metric in _request_metrics(normalized_requests[0])
    }
    harmonic_sets = {
        tuple(result.selected_harmonics_hz) for result in normalized_results
    }
    selection_fingerprints = {
        str(result.selection_metadata.get("selection_fingerprint", ""))
        for result in normalized_results
    }
    qc_fingerprints = {
        str(result.qc_provenance.get("applied_exclusions_sha256", ""))
        for result in normalized_results
    }
    if (
        len(harmonic_sets) != 1
        or not next(iter(harmonic_sets), ())
        or len(selection_fingerprints) != 1
        or not next(iter(selection_fingerprints), "")
    ):
        raise PublicationMapInputError(
            "Group comparison results used different saved harmonic selections. Rerun the complete comparison batch."
        )
    if len(qc_fingerprints) != 1 or not next(iter(qc_fingerprints), ""):
        raise PublicationMapInputError(
            "Group comparison results used different QC exclusion snapshots. Rerun the complete comparison batch."
        )
    for result, request in zip(
        normalized_results,
        normalized_requests,
        strict=True,
    ):
        _request_with_result_group(request, result)
        request_id = str(request.group_id or "")
        result_id = str(result.group_id or "")
        if result_id.casefold() != request_id.casefold():
            raise PublicationMapInputError(
                "Scalp Maps comparison result group identity does not match its "
                f"canonical request: {result_id!r} != {request_id!r}."
            )
        grand = result.grand_average_values
        if grand.empty:
            raise PublicationMapInputError(
                f"No renderable values are available for group {request_id}."
            )
        conditions = {str(value) for value in grand["condition"].dropna().unique()}
        if conditions != {condition}:
            raise PublicationMapInputError(
                "Group comparison results must contain exactly the selected "
                f"condition {condition!r}; found {sorted(conditions)!r}."
            )
        metrics = {str(value) for value in grand["metric"].dropna().unique()}
        if not expected_metrics.issubset(metrics):
            missing = sorted(expected_metrics - metrics)
            raise PublicationMapInputError(
                f"Group {request_id} is missing comparison metric(s): "
                + ", ".join(missing)
            )
        if "group_id" in grand.columns:
            frame_ids = {
                str(value)
                for value in grand["group_id"].dropna().unique()
                if str(value).strip()
            }
            if {value.casefold() for value in frame_ids} != {request_id.casefold()}:
                raise PublicationMapInputError(
                    "Scalp Maps comparison data contain a mismatched or pooled "
                    f"group identity for {request_id}: {sorted(frame_ids)!r}."
                )

    return require_compatible_geometry(result.geometry for result in normalized_results)


def _group_comparison_stem(
    *,
    condition: str,
    first_id: str,
    second_id: str,
    metric_stem: str,
    scalp_view: str = "2d",
) -> str:
    return figure_stem(
        f"{condition}_{first_id}_and_{second_id}_{metric_stem}_group_comparison", scalp_view
    )


def _group_comparison_titles(
    requests: Sequence[PublicationMapRequest],
) -> tuple[str, str]:
    first, second = tuple(requests)
    first_label = str(first.group_label or "").strip()
    second_label = str(second.group_label or "").strip()
    if first_label.casefold() == second_label.casefold():
        return (
            f"{first_label} ({first.group_id})",
            f"{second_label} ({second.group_id})",
        )
    return first_label, second_label


def _request_with_result_group(
    request: PublicationMapRequest,
    result: PublicationMapResult,
) -> PublicationMapRequest:
    """Fill blank request identity from a backend-resolved sole group."""

    updates: dict[str, object] = {}
    for name in ("group_id", "group_label", "group_folder"):
        if not hasattr(request, name):
            continue
        request_value = getattr(request, name, None)
        result_value = getattr(result, name, None)
        if (
            request_value not in (None, "")
            and result_value not in (None, "")
            and request_value != result_value
        ):
            raise PublicationMapInputError(
                "Scalp Maps group identity changed between analysis and output "
                f"for {name}: request={request_value!r}, result={result_value!r}."
            )
        if request_value in (None, "") and result_value not in (None, ""):
            updates[name] = result_value
    return replace(request, **updates) if updates else request


def render_publication_figures(
    result: PublicationMapResult,
    request: PublicationMapRequest,
    *,
    cancel_check: Callable[[], None] | None = None,
    transaction: PublicationArtifactTransaction | None = None,
) -> list[Path]:
    """Stage every requested figure and publish the batch atomically."""

    effective_request = _request_with_result_group(request, result)
    owns_transaction = transaction is None
    active_transaction = transaction or PublicationArtifactTransaction(effective_request)
    try:
        active_transaction.ensure_request_target(effective_request)
        staging_root = active_transaction.staging_output_root_for(effective_request)
        staging_updates: dict[str, object] = {"output_root": staging_root}
        if hasattr(effective_request, "group_folder"):
            staging_updates["group_folder"] = None
        staging_request = replace(effective_request, **staging_updates)
        staged_paths = _render_publication_figures_staged(
            result,
            staging_request,
            cancel_check=cancel_check,
        )
        _checkpoint(cancel_check)
        final_paths = [
            active_transaction.register_staged_path(path)
            for path in staged_paths
        ]
        result.figure_paths = final_paths
        if owns_transaction:
            active_transaction.commit(cancel_check=cancel_check)
        return final_paths
    except Exception:  # Transaction boundary: discard staging for any render/cancel failure.
        if owns_transaction:
            active_transaction.abort()
        raise


def render_group_comparison_figures(
    results: Sequence[PublicationMapResult],
    requests: Sequence[PublicationMapRequest],
    *,
    cancel_check: Callable[[], None] | None = None,
    transaction: PublicationArtifactTransaction | None = None,
    _project_groups_validated: bool = False,
) -> list[Path]:
    """Render one condition across two independent canonical group results."""

    normalized_results = tuple(results)
    normalized_requests = tuple(requests)
    geometry = _validate_group_comparison_results(
        normalized_results,
        normalized_requests,
    )
    if not _project_groups_validated:
        validate_group_comparison_project_groups(normalized_requests)
    owns_transaction = transaction is None
    active_transaction = transaction or PublicationArtifactTransaction(
        normalized_requests[0]
    )
    try:
        for request in normalized_requests:
            active_transaction.ensure_request_target(request)
        condition, first_id, second_id = _group_comparison_identity(normalized_requests)
        first_result, second_result = normalized_results
        first_request = normalized_requests[0]
        first_title, second_title = _group_comparison_titles(normalized_requests)
        metrics = _request_metrics(first_request)
        first_grand = first_result.grand_average_values
        second_grand = second_result.grand_average_values
        rendered: list[Path] = []

        if PublicationMetric.BCA in metrics and PublicationMetric.SNR in metrics:
            ordered_metrics = tuple(
                metric for metric in COMBINED_PAIRED_METRIC_ORDER if metric in metrics
            )
            values_by_metric = {
                metric: (
                    _comparison_metric_group(
                        first_grand,
                        condition=condition,
                        group_id=first_id,
                        metric=metric,
                    ),
                    _comparison_metric_group(
                        second_grand,
                        condition=condition,
                        group_id=second_id,
                        metric=metric,
                    ),
                )
                for metric in ordered_metrics
            }
            metric_stem = "_".join(metric.value for metric in ordered_metrics)
            stem = _group_comparison_stem(
                condition=condition,
                first_id=first_id,
                second_id=second_id,
                metric_stem=metric_stem,
                scalp_view=first_request.scalp_view,
            )
            paths = _requested_figure_paths(first_request, stem)
            _checkpoint(cancel_check)
            staged_paths = tuple(active_transaction.stage_path(path) for path in paths)
            _render_combined_paired_topomap(
                values_by_metric,
                geometry=geometry,
                metrics=ordered_metrics,
                first_title=first_title,
                second_title=second_title,
                output_path=staged_paths,
                bounds_by_metric=first_request.color_bounds,
                dpi=first_request.png_dpi,
                cancel_check=cancel_check,
                figure_title=condition,
                layout_style=MULTI_GROUP_LAYOUT_STYLE,
                scalp_view=first_request.scalp_view,
            )
            rendered.extend(paths)
        else:
            for metric in metrics:
                first_values = _comparison_metric_group(
                    first_grand,
                    condition=condition,
                    group_id=first_id,
                    metric=metric,
                )
                second_values = _comparison_metric_group(
                    second_grand,
                    condition=condition,
                    group_id=second_id,
                    metric=metric,
                )
                stem = _group_comparison_stem(
                    condition=condition,
                    first_id=first_id,
                    second_id=second_id,
                    metric_stem=metric.value,
                    scalp_view=first_request.scalp_view,
                )
                bounds = first_request.color_bounds.get(metric, ColorBounds())
                paths = _requested_figure_paths(first_request, stem)
                _checkpoint(cancel_check)
                staged_paths = tuple(active_transaction.stage_path(path) for path in paths)
                _render_paired_topomap(
                    first_values,
                    second_values,
                    geometry=geometry,
                    metric=metric,
                    first_title=first_title,
                    second_title=second_title,
                    output_path=staged_paths,
                    bounds=bounds,
                    dpi=first_request.png_dpi,
                    cancel_check=cancel_check,
                    figure_title=condition,
                    layout_style=MULTI_GROUP_LAYOUT_STYLE,
                    scalp_view=first_request.scalp_view,
                )
                rendered.extend(paths)
        _checkpoint(cancel_check)
        if not rendered:
            raise PublicationMapInputError(
                "No two-group comparison figures were rendered."
            )
        if owns_transaction:
            active_transaction.commit(cancel_check=cancel_check)
        return rendered
    except Exception:  # Transaction boundary: discard staging for any render/cancel failure.
        if owns_transaction:
            active_transaction.abort()
        raise


def _comparison_metric_group(
    grand: pd.DataFrame,
    *,
    condition: str,
    group_id: str,
    metric: PublicationMetric,
) -> pd.DataFrame:
    selected = grand[
        (grand["condition"] == condition)
        & (grand["metric"] == metric.value)
        & (grand["is_montage_electrode"] == True)  # noqa: E712
    ]
    if selected.empty:
        raise PublicationMapInputError(
            f"Group {group_id} has no renderable {metric.display_name} values for condition {condition}."
        )
    if "group_id" in selected.columns:
        selected_ids = {
            str(value).casefold()
            for value in selected["group_id"].dropna().unique()
            if str(value).strip()
        }
        if selected_ids != {group_id.casefold()}:
            raise PublicationMapInputError(
                f"Comparison values for group {group_id} contain mismatched or pooled canonical group IDs."
            )
    return selected


def _requested_figure_paths(request: PublicationMapRequest, stem: str) -> tuple[Path, ...]:
    directory = Path(request.output_root).expanduser().resolve(strict=False)
    formats = ((".png", request.export_png), (".pdf", request.export_pdf))
    return tuple(directory / f"{stem}{suffix}" for suffix, enabled in formats if enabled)


def _render_publication_figures_staged(
    result: PublicationMapResult,
    request: PublicationMapRequest,
    *,
    cancel_check: Callable[[], None] | None,
) -> list[Path]:
    """Render a complete figure batch below a transaction staging root."""

    request.output_root.mkdir(parents=True, exist_ok=True)
    rendered: list[Path] = []
    grand = result.grand_average_values
    if grand.empty:
        return rendered
    _assert_unique_figure_stems(result, request)

    if request.export_paired_figures:
        rendered.extend(
            _render_paired_condition_figures(
                result,
                request,
                cancel_check=cancel_check,
            )
        )
        return rendered

    group_cols = ["condition", "metric", "map_label"]
    for (condition, metric_value, map_label), group in grand.groupby(group_cols, dropna=False):
        metric = PublicationMetric(metric_value)
        montage_group = group[group["is_montage_electrode"] == True]  # noqa: E712
        if montage_group.empty:
            result.diagnostics.append(
                Diagnostic(
                    level="error",
                    condition=str(condition),
                    message="No montage electrodes available for rendering.",
                    detail=f"{metric.display_name} {map_label}",
                )
            )
            continue
        title = str(condition)
        stem = figure_stem(f"{condition}_{metric.value}_{map_label}", request.scalp_view)
        bounds = request.color_bounds.get(metric, ColorBounds())
        paths = _requested_figure_paths(request, stem)
        if paths:
            _checkpoint(cancel_check)
            render_topomap(
                montage_group,
                geometry=result.geometry,
                metric=metric,
                title=title,
                output_path=paths,
                bounds=bounds,
                scalp_view=request.scalp_view,
                dpi=request.png_dpi,
                cancel_check=cancel_check,
            )
            rendered.extend(paths)
    return rendered


def _assert_unique_figure_stems(
    result: PublicationMapResult,
    request: PublicationMapRequest,
) -> None:
    """Reject lossy filename collisions before any staged figure is written."""

    grand = result.grand_average_values
    raw_stems: list[str] = []
    if request.export_paired_figures:
        pairs = _paired_condition_pairs(request, set(grand["condition"]))
        metrics = _request_metrics(request)
        if request.scalp_view != "stacked_pair" and PublicationMetric.BCA in metrics and PublicationMetric.SNR in metrics:
            ordered = tuple(
                metric
                for metric in COMBINED_PAIRED_METRIC_ORDER
                if metric in metrics
            )
            metric_stem = "_".join(metric.value for metric in ordered)
            raw_stems.extend(
                f"{first}_and_{second}_{metric_stem}_paired"
                for first, second in pairs
            )
        else:
            raw_stems.extend(
                f"{first}_and_{second}_{metric.value}_paired"
                for metric in metrics
                for first, second in pairs
            )
    else:
        raw_stems.extend(
            f"{condition}_{metric_value}_{map_label}"
            for condition, metric_value, map_label in grand[
                ["condition", "metric", "map_label"]
            ].drop_duplicates().itertuples(index=False, name=None)
        )

    seen: dict[str, str] = {}
    for raw_stem in raw_stems:
        safe_stem = figure_stem(raw_stem, request.scalp_view)
        prior = seen.get(safe_stem.casefold())
        if prior is not None:
            raise PublicationMapInputError(
                "Scalp Maps output names collide after Windows-safe filename "
                f"normalization: {prior!r} and {raw_stem!r}. Rename the "
                "conditions so each requested figure has a distinct name."
            )
        seen[safe_stem.casefold()] = raw_stem


def _scalp_figure(*, figsize: tuple[float, float], dpi: int) -> Figure:
    """Create a worker-owned figure without switching the desktop backend."""
    figure = Figure(figsize=figsize, dpi=dpi)
    FigureCanvasAgg(figure)
    return figure


def render_topomap(
    values: pd.DataFrame,
    *,
    metric: PublicationMetric,
    title: str,
    output_path: Path | tuple[Path, ...],
    geometry: ScalpMapGeometry | None = None,
    bounds: ColorBounds = ColorBounds(),
    scalp_view: str = "2d",
    dpi: int = 300,
    cancel_check: Callable[[], None] | None = None,
) -> None:
    """Render a condition's scalp values with their requested projection."""

    figsize = SINGLE_GROUP_LAYOUT_STYLE.single_map_figsize
    if scalp_view == "3d":
        figsize = _surface_layout(SINGLE_GROUP_LAYOUT_STYLE).single_map_figsize
    elif scalp_view == "3d_2d":
        figsize = (JOURNAL_TEXT_WIDTH_IN, 3.8)
    fig = _scalp_figure(figsize=figsize, dpi=dpi)
    ax = fig.subplots()
    try:
        _checkpoint(cancel_check)
        cmap = colormap_for_metric(metric, bounds, scalp_view=scalp_view)
        im, missing_count = _draw_topomap(
            values,
            geometry=geometry,
            ax=ax,
            metric=metric,
            cmap=cmap,
            bounds=bounds,
            scalp_view=scalp_view,
            compact=scalp_view == "3d_2d",
        )
        cbar = fig.colorbar(
            im,
            ax=ax,
            fraction=0.046,
            pad=0.04,
            extend=_colorbar_extend(metric),
        )
        _style_colorbar(cbar, metric=metric)
        ax.set_title(title, pad=8, parse_math=False, **figure_text_kwargs("condition_label"))
        if missing_count:
            ax.text(
                0.5,
                -0.08,
                f"Missing montage values omitted: {missing_count}",
                transform=ax.transAxes,
                ha="center",
                va="top",
                **figure_text_kwargs("small"),
            )
        fig.tight_layout()
        _save_figure(fig, output_path, dpi=dpi, cancel_check=cancel_check)
    finally:
        plt.close(fig)


def colormap_for_metric(metric: PublicationMetric, bounds: ColorBounds | None = None, *, scalp_view: str = "2d"):
    """Return the publication colormap for a metric."""

    if bounds is None and scalp_view == "2d":
        cmap = BCA_CMAP
    else:
        colors = bounds or ColorBounds()
        cmap = scalp_colormap(
            name="FpvsDetailedScalpSequentialCustom" if scalp_view == "2d" else "FpvsPublicationScalp3D",
            low_color=colors.low_color,
            high_color=colors.high_color,
            scalp_view=scalp_view,
        )
    if metric is PublicationMetric.Z_SCORE:
        cmap = cmap.copy()
        cmap.set_under(ZSCORE_UNDER_COLOR)
        cmap.set_bad(ZSCORE_UNDER_COLOR)
    return cmap


def _render_paired_condition_figures(
    result: PublicationMapResult,
    request: PublicationMapRequest,
    *,
    cancel_check: Callable[[], None] | None,
) -> list[Path]:
    grand = result.grand_average_values
    if grand.empty:
        return []
    rendered: list[Path] = []
    available_conditions = set(grand["condition"])
    condition_pairs = _paired_condition_pairs(request, available_conditions)
    if not condition_pairs:
        return []

    metrics = _request_metrics(request)
    if request.scalp_view != "stacked_pair" and PublicationMetric.BCA in metrics and PublicationMetric.SNR in metrics:
        return _render_combined_paired_condition_figures(
            result,
            request,
            condition_pairs=condition_pairs,
            cancel_check=cancel_check,
        )

    for metric in metrics:
        bounds = request.color_bounds.get(metric, ColorBounds())
        for first, second in condition_pairs:
            first_group = _pair_group(grand, first, metric=metric)
            second_group = _pair_group(grand, second, metric=metric)
            if first_group.empty or second_group.empty:
                result.diagnostics.append(
                    Diagnostic(
                        level="warning",
                        message="Skipped paired scalp-map figure because one condition had no renderable values.",
                        detail=f"{metric.display_name}: {first}; {second}",
                    )
                )
                continue
            stem = figure_stem(f"{first}_and_{second}_{metric.value}_paired", request.scalp_view)
            paths = _requested_figure_paths(request, stem)
            if paths:
                _checkpoint(cancel_check)
                _render_paired_topomap(
                    first_group,
                    second_group,
                    geometry=result.geometry,
                    metric=metric,
                    first_title=str(first),
                    second_title=str(second),
                    output_path=paths,
                    bounds=bounds,
                    dpi=request.png_dpi,
                    cancel_check=cancel_check,
                    layout_style=PAIRED_CONDITION_LAYOUT_STYLE,
                    scalp_view=request.scalp_view,
                )
                rendered.extend(paths)
    return rendered


def _render_combined_paired_condition_figures(
    result: PublicationMapResult,
    request: PublicationMapRequest,
    *,
    condition_pairs: list[tuple[str, str]],
    cancel_check: Callable[[], None] | None,
) -> list[Path]:
    grand = result.grand_average_values
    rendered: list[Path] = []
    requested_metrics = _request_metrics(request)
    metrics = tuple(
        metric for metric in COMBINED_PAIRED_METRIC_ORDER if metric in requested_metrics
    )
    for first, second in condition_pairs:
        groups: dict[PublicationMetric, tuple[pd.DataFrame, pd.DataFrame]] = {}
        for metric in metrics:
            first_group = _pair_group(grand, first, metric=metric)
            second_group = _pair_group(grand, second, metric=metric)
            if first_group.empty or second_group.empty:
                result.diagnostics.append(
                    Diagnostic(
                        level="warning",
                        message="Skipped combined paired scalp-map figure because one condition had no renderable values.",
                        detail=f"{metric.display_name}: {first}; {second}",
                    )
                )
                groups = {}
                break
            groups[metric] = (first_group, second_group)
        if not groups:
            continue

        metric_stem = "_".join(metric.value for metric in metrics)
        stem = figure_stem(f"{first}_and_{second}_{metric_stem}_paired", request.scalp_view)
        paths = _requested_figure_paths(request, stem)
        if paths:
            _checkpoint(cancel_check)
            _render_combined_paired_topomap(
                groups,
                geometry=result.geometry,
                metrics=metrics,
                first_title=str(first),
                second_title=str(second),
                output_path=paths,
                bounds_by_metric=request.color_bounds,
                dpi=request.png_dpi,
                cancel_check=cancel_check,
                layout_style=PAIRED_CONDITION_LAYOUT_STYLE,
                scalp_view=request.scalp_view,
            )
            rendered.extend(paths)
    return rendered


def _paired_condition_pairs(
    request: PublicationMapRequest,
    available_conditions: set[str],
) -> list[tuple[str, str]]:
    if len(request.paired_conditions) >= 2:
        first, second = request.paired_conditions[:2]
        if first in available_conditions and second in available_conditions and first != second:
            return [(first, second)]
        return []

    conditions = [
        condition for condition in request.conditions if condition in available_conditions
    ]
    return list(zip(conditions[0::2], conditions[1::2]))


def _pair_group(
    grand: pd.DataFrame,
    condition: str,
    *,
    metric: PublicationMetric,
) -> pd.DataFrame:
    group = grand[
        (grand["condition"] == condition)
        & (grand["metric"] == metric.value)
        & (grand["is_montage_electrode"] == True)  # noqa: E712
    ]
    return group


def _wrap_text_to_width(
    fig,
    value: str,
    *,
    max_width_pixels: float,
    text_kwargs: dict[str, object],
) -> str:
    """Wrap complete labels using their rendered width without truncation."""

    renderer = fig.canvas.get_renderer()
    probe = fig.text(0.0, 0.0, "", ha="left", va="bottom", **text_kwargs)

    def fits(candidate: str) -> bool:
        probe.set_text(candidate)
        return probe.get_window_extent(renderer).width <= max_width_pixels

    def split_token(token: str) -> list[str]:
        chunks: list[str] = []
        current = ""
        for character in token:
            candidate = f"{current}{character}"
            if current and not fits(candidate):
                chunks.append(current)
                current = character
            else:
                current = candidate
        if current:
            chunks.append(current)
        return chunks or [token]

    try:
        lines: list[str] = []
        for paragraph in str(value).splitlines() or [""]:
            words = paragraph.split()
            if not words:
                lines.append("")
                continue
            current = ""
            for word in words:
                candidate = f"{current} {word}".strip()
                if current and fits(candidate):
                    current = candidate
                    continue
                if current:
                    lines.append(current)
                chunks = split_token(word)
                lines.extend(chunks[:-1])
                current = chunks[-1]
            if current:
                lines.append(current)
        return "\n".join(lines)
    finally:
        probe.remove()


def _stacked_pair_header(fig, titles, panels):
    """Reserve extra height only when the full column headers need it."""
    height = fig.get_figheight()
    renderer = fig.canvas.get_renderer()
    width = fig.bbox.width * .408
    labels = []
    for x, title, (_, _, missing, _) in zip((.27, .73), titles, panels, strict=True):
        style = figure_text_kwargs("condition_label")
        style.update(fontsize=15, fontweight="bold", parse_math=False)
        label = fig.text(x, .981, title, ha="center", va="top", **style)
        if missing or label.get_window_extent(renderer).width > width:
            style["fontsize"] = 10
            label.set_fontsize(10)
            value = _wrap_text_to_width(fig, title, max_width_pixels=width, text_kwargs=style)
            if missing:
                value += f"\n({missing} missing)"
            label.set_text(value)
        labels.append(label)
    label_height = max(label.get_window_extent(renderer).height for label in labels) / fig.dpi
    extra = max(0., label_height + 3 / 72 - (.981 - .939) * height)
    if extra:
        fig.set_figheight(height + extra)
        for label in labels:
            label.set_y(1 - .019 * height / (height + extra))
    return height / (height + extra)


def _render_stacked_pair(frames, titles, geometry, metric, bounds, output_path, dpi, cancel_check):
    """Two condition columns with cubic tops and natural-neighbor front/back views."""
    from Tools.Publication_Maps.scalp_surface import draw_scalp_surface, prepare_scalp_surface_pair

    panels = [align_render_values(frame, geometry=geometry) for frame in frames]
    vlim = _metric_limits(np.concatenate([panel[0] for panel in panels]), metric=metric, bounds=bounds)
    norm = matplotlib.colors.Normalize(*vlim)
    cmap = colormap_for_metric(metric, bounds, scalp_view="2d")
    fig = _scalp_figure(figsize=(6.1, 9.8), dpi=dpi)
    try:
        vertical_scale = _stacked_pair_header(fig, titles, panels)
        for x, (data, info, _, _) in zip((.27, .73), panels, strict=True):
            _checkpoint(cancel_check)
            top, front, back = [
                fig.add_axes([x - .204, y * vertical_scale, .408, height * vertical_scale])
                for y, height in ((.696, .243), (.389, .289), (.084, .289))
            ]
            _plot_topomap_compat(data=data, info=info, ax=top, cmap=cmap, vlim=vlim)
            prepare_scalp_surface_pair(info, front, back)
            for ax, view in ((front, "front"), (back, "back")):
                _checkpoint(cancel_check)
                draw_scalp_surface(ax, data, info, view=view, cmap=cmap, norm=norm)
        ticks = np.linspace(*vlim, 5)
        bar = fig.colorbar(matplotlib.cm.ScalarMappable(norm, cmap), cax=fig.add_axes([.235, .053 * vertical_scale, .53, .012 * vertical_scale]),
                           orientation="horizontal", ticks=ticks, extend=_colorbar_extend(metric))
        # Preserve the reference two-decimal labels only if they describe
        # the actual tick locations, including the requested limits.
        tolerance = 8 * np.finfo(float).eps * np.max(np.abs(ticks))
        if np.all(np.abs(ticks - np.round(ticks, 2)) <= tolerance):
            bar.set_ticks(ticks, labels=[f"{value:.2f}" for value in ticks])
        bar.outline.set_visible(False)
        bar.ax.tick_params(length=0, labelsize=10, pad=3)
        for tick in bar.ax.get_xticklabels():
            tick.set_fontweight("bold")
        bar.set_label("µV" if metric is PublicationMetric.BCA else colorbar_label_for_metric(metric),
                      fontsize=11, fontweight="bold", labelpad=1)
        _save_figure(fig, output_path, dpi=dpi, cancel_check=cancel_check)
    finally:
        plt.close(fig)


def _render_paired_topomap(
    first_values: pd.DataFrame,
    second_values: pd.DataFrame,
    *,
    metric: PublicationMetric,
    first_title: str,
    second_title: str,
    output_path: Path | tuple[Path, ...],
    geometry: ScalpMapGeometry | None = None,
    bounds: ColorBounds,
    dpi: int,
    cancel_check: Callable[[], None] | None,
    figure_title: str | None = None,
    layout_style: ScalpMapLayoutStyle = PAIRED_CONDITION_LAYOUT_STYLE,
    scalp_view: str = "2d",
) -> None:
    _checkpoint(cancel_check)
    if scalp_view == "stacked_pair":
        _render_stacked_pair((first_values, second_values), (first_title, second_title), geometry,
                             metric, bounds, output_path, dpi, cancel_check)
        return
    if scalp_view == "3d":
        layout_style = _surface_layout(layout_style)
    elif scalp_view == "3d_2d":
        layout_style = replace(layout_style, paired_map_figsize=(JOURNAL_TEXT_WIDTH_IN, 5.0))
    fig = _scalp_figure(figsize=layout_style.paired_map_figsize, dpi=dpi)
    axes = fig.subplots(1, 2)
    try:
        cmap = colormap_for_metric(metric, bounds, scalp_view=scalp_view)
        shared_vlim = _paired_vlim(
            first_values,
            second_values,
            geometry=geometry,
            metric=metric,
            bounds=bounds,
        )
        im, first_missing = _draw_topomap(
            first_values,
            geometry=geometry,
            ax=axes[0],
            metric=metric,
            cmap=cmap,
            bounds=bounds,
            vlim_override=shared_vlim,
            scalp_view=scalp_view,
        )
        _, second_missing = _draw_topomap(
            second_values,
            geometry=geometry,
            ax=axes[1],
            metric=metric,
            cmap=cmap,
            bounds=bounds,
            vlim_override=shared_vlim,
            scalp_view=scalp_view,
        )
        axes[0].set_title(first_title, pad=8, **_paired_condition_title_kwargs())
        axes[1].set_title(second_title, pad=8, **_paired_condition_title_kwargs())
        if figure_title:
            fig.suptitle(
                str(figure_title),
                parse_math=False,
                y=layout_style.paired_figure_title_y,
                **figure_text_kwargs("condition_label"),
            )
            fig.subplots_adjust(top=layout_style.paired_figure_title_top)
        if first_missing:
            _add_missing_note(axes[0], first_missing)
        if second_missing:
            _add_missing_note(axes[1], second_missing)
        cbar = fig.colorbar(
            im,
            ax=list(axes),
            fraction=0.035,
            pad=0.04,
            extend=_colorbar_extend(metric),
        )
        _style_colorbar(cbar, metric=metric)
        _save_figure(fig, output_path, dpi=dpi, cancel_check=cancel_check)
    finally:
        plt.close(fig)


def _render_combined_paired_topomap(
    values_by_metric: dict[PublicationMetric, tuple[pd.DataFrame, pd.DataFrame]],
    *,
    metrics: tuple[PublicationMetric, ...],
    first_title: str,
    second_title: str,
    output_path: Path | tuple[Path, ...],
    geometry: ScalpMapGeometry | None = None,
    bounds_by_metric: dict[PublicationMetric, ColorBounds],
    dpi: int,
    cancel_check: Callable[[], None] | None,
    figure_title: str | None = None,
    layout_style: ScalpMapLayoutStyle = PAIRED_CONDITION_LAYOUT_STYLE,
    scalp_view: str = "2d",
) -> None:
    _checkpoint(cancel_check)
    if scalp_view in ("3d", "3d_2d"):
        layout_style = _surface_layout(layout_style)
    fig = _scalp_figure(
        figsize=_combined_paired_figsize(
            metrics,
            layout_style=layout_style,
        ),
        dpi=dpi,
    )
    layout = _combined_paired_layout_rects(
        metrics=metrics,
        reserve_figure_title=bool(figure_title),
        layout_style=layout_style,
    )
    try:
        if figure_title:
            fig.suptitle(
                str(figure_title),
                parse_math=False,
                y=layout_style.combined_figure_title_y,
                **figure_text_kwargs("condition_label"),
            )
        for row_idx, metric in enumerate(metrics):
            _checkpoint(cancel_check)
            first_values, second_values = values_by_metric[metric]
            row_layout = layout[metric]
            row_axes = [
                fig.add_axes(row_layout["first"]),
                fig.add_axes(row_layout["second"]),
            ]
            cax = fig.add_axes(row_layout["colorbar"])
            bounds = bounds_by_metric.get(metric, ColorBounds())
            cmap = colormap_for_metric(metric, bounds, scalp_view=scalp_view)
            shared_vlim = _paired_vlim(
                first_values,
                second_values,
                geometry=geometry,
                metric=metric,
                bounds=bounds,
            )
            im, first_missing = _draw_topomap(
                first_values,
                geometry=geometry,
                ax=row_axes[0],
                metric=metric,
                cmap=cmap,
                bounds=bounds,
                vlim_override=shared_vlim,
                scalp_view=scalp_view,
                compact=True,
            )
            _, second_missing = _draw_topomap(
                second_values,
                geometry=geometry,
                ax=row_axes[1],
                metric=metric,
                cmap=cmap,
                bounds=bounds,
                vlim_override=shared_vlim,
                scalp_view=scalp_view,
                compact=True,
            )
            if row_idx == 0:
                row_axes[0].set_title(
                    first_title,
                    pad=8,
                    **_paired_condition_title_kwargs(),
                )
                row_axes[1].set_title(
                    second_title,
                    pad=8,
                    **_paired_condition_title_kwargs(),
                )
            if first_missing:
                _add_missing_note(row_axes[0], first_missing)
            if second_missing:
                _add_missing_note(row_axes[1], second_missing)
            cbar = fig.colorbar(im, cax=cax, extend=_colorbar_extend(metric))
            _style_colorbar(cbar, metric=metric)
        _save_figure(fig, output_path, dpi=dpi, cancel_check=cancel_check)
    finally:
        plt.close(fig)


def _combined_paired_layout_rects(
    *,
    metrics: tuple[PublicationMetric, ...] = (
        PublicationMetric.BCA,
        PublicationMetric.SNR,
    ),
    reserve_figure_title: bool = False,
    layout_style: ScalpMapLayoutStyle = PAIRED_CONDITION_LAYOUT_STYLE,
) -> dict[PublicationMetric, dict[str, tuple[float, float, float, float]]]:
    figure_size = _combined_paired_figsize(
        metrics,
        layout_style=layout_style,
    )
    map_height = layout_style.combined_map_width * layout_style.combined_map_aspect * (
        figure_size[0] / figure_size[1]
    )
    if reserve_figure_title:
        top = layout_style.combined_title_reserved_top
        bottom = layout_style.combined_title_reserved_bottom
        gap = (top - bottom - (len(metrics) * map_height)) / max(len(metrics) - 1, 1)
        gap = max(gap, layout_style.combined_title_reserved_min_gap)
        rows = {
            metric: top - map_height - index * (map_height + gap)
            for index, metric in enumerate(metrics)
        }
    elif metrics == (PublicationMetric.BCA, PublicationMetric.SNR):
        rows = {
            PublicationMetric.BCA: (
                layout_style.combined_two_metric_top_row_bottom
            ),
            PublicationMetric.SNR: (
                layout_style.combined_two_metric_bottom_row_bottom
            ),
        }
    else:
        top = layout_style.combined_default_top
        bottom = layout_style.combined_default_bottom
        if len(metrics) > 1:
            gap = (top - bottom - (len(metrics) * map_height)) / (len(metrics) - 1)
            gap = max(gap, layout_style.combined_default_min_gap)
        else:
            gap = 0.0
        rows = {
            metric: top - map_height - index * (map_height + gap)
            for index, metric in enumerate(metrics)
        }
    return {
        metric: {
            "first": (
                layout_style.combined_map_left,
                bottom,
                layout_style.combined_map_width,
                map_height,
            ),
            "second": (
                layout_style.combined_second_col_left,
                bottom,
                layout_style.combined_map_width,
                map_height,
            ),
            "colorbar": (
                layout_style.combined_colorbar_left,
                bottom,
                layout_style.combined_colorbar_width,
                map_height,
            ),
        }
        for metric, bottom in rows.items()
    }


def _combined_paired_figsize(
    metrics: tuple[PublicationMetric, ...],
    *,
    layout_style: ScalpMapLayoutStyle = PAIRED_CONDITION_LAYOUT_STYLE,
) -> tuple[float, float]:
    if len(metrics) >= 3:
        return layout_style.combined_paired_three_row_map_figsize
    return layout_style.combined_paired_map_figsize


def _draw_topomap(
    values: pd.DataFrame,
    *,
    ax: plt.Axes,
    metric: PublicationMetric,
    cmap,
    geometry: ScalpMapGeometry | None = None,
    bounds: ColorBounds,
    vlim_override: tuple[float, float] | None = None,
    scalp_view: str = "2d",
    compact: bool = False,
):
    data, info, missing_count, diagnostics = align_render_values(values, geometry=geometry)
    _ = diagnostics
    vlim = vlim_override or _metric_limits(data, metric=metric, bounds=bounds)
    if scalp_view in ("3d", "3d_2d"):
        from Tools.Publication_Maps.scalp_surface import draw_scalp_surface, prepare_scalp_surface_pair

        norm = matplotlib.colors.Normalize(*vlim)
        ax.set_axis_off()
        if scalp_view == "3d":
            views = (("front", "Front"), ("back", "Back"))
        else:
            views = (("back", "3D back · Sibson"), ("top", "2D top · Cubic"))
        if scalp_view == "3d_2d" and not compact:
            ax.set_box_aspect(1.75)
            boxes = ((0.00, 0.57, 1.00, 0.43), (0.00, 0.055, 1.00, 0.42))
        else:
            ax.set_box_aspect(0.64 if scalp_view == "3d_2d" else SURFACE_PAIR_ASPECT)
            boxes = ((0.00, 0.11, 0.49, 0.88), (0.51, 0.11, 0.49, 0.88))
        axes = [ax.inset_axes(box) for box in boxes]
        if scalp_view == "3d":
            prepare_scalp_surface_pair(info, *axes)
        for (view, label), box, view_ax in zip(views, boxes, axes, strict=True):
            if view == "top":
                _plot_topomap_compat(data=data, info=info, ax=view_ax, cmap=cmap, vlim=vlim)
            else:
                draw_scalp_surface(view_ax, data, info, view=view, cmap=cmap, norm=norm)
            transform = view_ax.transAxes
            position = (0.5, -0.01)
            if scalp_view == "3d_2d":
                # The two aspect ratios differ. Align captions to the layout
                # slots so the circle's outline cannot collide with its label.
                transform = ax.transAxes
                position = (box[0] + box[2] / 2, box[1] - 0.012)
            view_ax.text(
                *position, label, transform=transform,
                ha="center", va="top", **figure_text_kwargs("small"),
            )
        return matplotlib.cm.ScalarMappable(norm, cmap), missing_count
    if scalp_view != "2d":
        raise ValueError(f"Unknown scalp-map view: {scalp_view!r}.")
    im = _plot_topomap_compat(
        data=data,
        info=info,
        ax=ax,
        cmap=cmap,
        vlim=vlim,
    )
    return im, missing_count


def _paired_vlim(
    first_values: pd.DataFrame,
    second_values: pd.DataFrame,
    *,
    metric: PublicationMetric,
    geometry: ScalpMapGeometry | None = None,
    bounds: ColorBounds,
) -> tuple[float, float]:
    first_data, _first_info, _first_missing, _first_diag = align_render_values(first_values, geometry=geometry)
    second_data, _second_info, _second_missing, _second_diag = align_render_values(second_values, geometry=geometry)
    data = np.concatenate([first_data, second_data])
    return _metric_limits(data, metric=metric, bounds=bounds)


def _add_missing_note(ax: plt.Axes, missing_count: int) -> None:
    ax.text(
        0.5,
        -0.08,
        f"Missing montage values omitted: {missing_count}",
        transform=ax.transAxes,
        ha="center",
        va="top",
        **figure_text_kwargs("small"),
    )


def colorbar_label_for_metric(metric: PublicationMetric) -> str:
    """Return the publication colorbar label for a metric."""

    if metric is PublicationMetric.BCA:
        return BCA_COLORBAR_LABEL
    if metric is PublicationMetric.SNR:
        return SNR_COLORBAR_LABEL
    if metric is PublicationMetric.Z_SCORE:
        return ZSCORE_COLORBAR_LABEL
    return metric.display_name


def _colorbar_extend(metric: PublicationMetric) -> str:
    if metric is PublicationMetric.Z_SCORE:
        return "min"
    return "neither"


def _style_colorbar(
    cbar,
    *,
    metric: PublicationMetric,
    label_position: str = "right",
) -> None:
    label_kwargs = _colorbar_text_kwargs()
    cbar.ax.set_ylabel(colorbar_label_for_metric(metric), **label_kwargs)
    cbar.ax.yaxis.set_label_position(label_position)
    cbar.ax.yaxis.set_ticks_position("right")
    apply_axis_text_style(cbar.ax)


def _paired_condition_title_kwargs() -> dict[str, object]:
    """Return bold, larger title styling for paired scalp-map column headers."""

    return {**figure_text_kwargs("panel_label"), "parse_math": False}


def _colorbar_text_kwargs() -> dict[str, object]:
    """Return bold colorbar text styling for scalp-map legends."""

    kwargs = figure_text_kwargs("axis_label")
    kwargs["fontweight"] = "bold"
    return kwargs


def _save_figure(
    fig: plt.Figure,
    output_path: Path | tuple[Path, ...],
    *,
    dpi: int,
    cancel_check: Callable[[], None] | None = None,
) -> None:
    """Save figure with transparent backgrounds for PDF composition workflows."""

    paths = (output_path,) if isinstance(output_path, Path) else output_path
    for path in paths:
        _checkpoint(cancel_check)
        transparent = path.suffix.lower() == ".pdf"
        fig.savefig(path, dpi=dpi, transparent=transparent)
        _checkpoint(cancel_check)


def sanitize_filename_stem(value: str) -> str:
    """Return a Windows-safe filename stem."""

    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("._")
    return stem or "scalp_map"


def figure_stem(raw_stem: str, scalp_view: str) -> str:
    """Keep paired surface exports distinct from the established flat outputs."""
    stem = sanitize_filename_stem(raw_stem)
    if scalp_view in ("3d", "3d_2d", "stacked_pair"):
        return f"{stem}_{scalp_view}"
    if scalp_view == "2d":
        return stem
    raise ValueError(f"Unknown scalp-map view: {scalp_view!r}.")


def _metric_limits(
    data: np.ndarray,
    *,
    metric: PublicationMetric,
    bounds: ColorBounds,
) -> tuple[float, float]:
    finite = data[np.isfinite(data)]
    if not len(finite):
        if metric is PublicationMetric.Z_SCORE:
            finite = np.asarray([DEFAULT_Z_SCORE_THRESHOLD])
        else:
            finite = np.asarray([1.0, 1.5] if metric is PublicationMetric.SNR else [0.0])
    if metric is PublicationMetric.Z_SCORE:
        vmin = (
            float(bounds.vmin)
            if bounds.vmin is not None
            else DEFAULT_Z_SCORE_THRESHOLD
        )
        vmax = float(np.nanmax(finite))
        if vmax <= vmin:
            vmax = vmin + 1.0
        return (vmin, vmax)
    if not bounds.auto_scale and bounds.vmin is not None and bounds.vmax is not None:
        vmin = float(bounds.vmin)
        vmax = float(bounds.vmax)
    else:
        if metric is PublicationMetric.SNR:
            vmin = float(np.nanmin(finite))
            vmax = float(np.nanmax(finite))
        else:
            vmin = 0.0
            vmax = float(np.nanmax(finite))
            if vmax <= 0:
                vmax = 1.0
    if vmax <= vmin:
        vmax = vmin + 1.0
    return (vmin, vmax)


def _plot_topomap_compat(
    *,
    data: np.ndarray,
    info: mne.io.Info,
    ax: plt.Axes,
    cmap,
    vlim: tuple[float, float],
):
    try:
        im, _ = mne.viz.plot_topomap(
            data,
            info,
            axes=ax,
            cmap=cmap,
            vlim=vlim,
            contours=0,
            sensors=True,
            show=False,
            outlines="head",
        )
        return im
    except QhullError as exc:
        raise PublicationMapInputError(
            "The cubic 2D top view cannot triangulate these electrode locations. "
            "This can happen when the projected electrodes lie on a circle. "
            "Choose 3D front and back, or View in 3D, to use the recorded positions."
        ) from exc
    except TypeError:
        im, _ = mne.viz.plot_topomap(
            data,
            info,
            axes=ax,
            cmap=cmap,
            vmin=vlim[0],
            vmax=vlim[1],
            contours=0,
            sensors=True,
            show=False,
            outlines="head",
        )
        return im


def _checkpoint(cancel_check: Callable[[], None] | None) -> None:
    if cancel_check is not None:
        cancel_check()
