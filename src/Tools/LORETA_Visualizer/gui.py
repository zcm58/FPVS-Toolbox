"""Embedded PySide6 page for the LORETA 3D brain visualizer."""

from __future__ import annotations

from uuid import uuid4

import logging
import os
import re
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

import numpy as np
from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from Main_App.gui.components import (
    AppDialog,
    SectionCard,
    StatusBanner,
    SurfaceSize,
    configure_window_surface,
    confirm,
    make_action_button,
    make_form_layout,
    make_info_button,
    show_tool_info,
)
from Tools.LORETA_Visualizer.cortical_paint import (
    DEFAULT_CORTICAL_PAINT_Z_THRESHOLD,
    payload_cluster_mask_is_empty,
    payload_cluster_mask_is_underpowered,
    payload_cluster_mask_minimum_p,
    payload_cluster_mask,
    payload_has_cluster_mask,
    source_payload_uses_zscores,
    uses_cortical_surface_paint,
)
from Tools.LORETA_Visualizer.fsaverage_mesh import FsaverageMeshError, FsaverageMeshResult, load_fsaverage_brain_mesh
from Tools.LORETA_Visualizer.method_info import LORETA_METHOD_INFO
from Tools.LORETA_Visualizer.group_comparison import (
    GroupComparisonUnavailable,
    build_group_comparison,
    comparison_candidates,
)
from Tools.LORETA_Visualizer.comparison_selection import (
    METRIC_AMPLITUDE,
    METRIC_LABELS,
    METRIC_Z_SCORE,
    comparison_request,
    comparison_bundle_signature,
    comparison_targets,
    entry_metric,
    metric_entries,
    operand_label,
)
from Tools.LORETA_Visualizer.slice_viewer import MriSliceImageLabel
from Tools.LORETA_Visualizer.prepared_payload_importer import (
    PreparedSourceManifestEntry,
    PreparedSourcePayloadImportError,
    load_prepared_source_manifest_json,
    load_prepared_source_payload_json,
    prepared_file_identity,
    prepared_source_payload_from_mapping,
)
from Tools.LORETA_Visualizer.renderer import (
    DISPLAY_MODE_CORTICAL_SURFACE,
    DISPLAY_MODE_MRI_SLICES,
    DISPLAY_MODE_SPLIT_HEMISPHERE,
    DISPLAY_MODE_TRANSPARENT_MESH,
    SPLIT_HEMISPHERE_ROTATION_STEP_DEGREES,
    BrainRendererWidget,
    RenderBackendError,
    DEFAULT_SPLIT_FIGURE_SINGLE_HEIGHT_IN,
    write_publication_split_hemisphere_stack_figures,
)
from Tools.LORETA_Visualizer.scalar_fields import (
    DEFAULT_SCALAR_MAX,
    DEFAULT_SCALAR_MIN,
    LORETA_SCALAR_COLORS,
    format_scalar_value,
    resolve_scalar_limits,
    scalar_colors,
)
from Tools.LORETA_Visualizer.scalar_range_control import ScientificDoubleSpinBox
from Tools.LORETA_Visualizer.source_build_progress import SourceBuildProgress
from Tools.LORETA_Visualizer.source_producers.hauk_source_psd import (
    SOURCE_ORIENTATION_MODE_CORTICAL_NORMAL,
    SOURCE_ORIENTATION_MODE_LEGACY_MNE_PSD_POWER_NORM,
)
from Tools.LORETA_Visualizer.source_producers.cancellation import (
    SourceBuildCancellation,
    SourceBuildCancelled,
)
from Tools.LORETA_Visualizer.source_payloads import (
    SOURCE_KIND_VOLUME_POINTS,
    SourcePayload,
    empty_source_payload,
    filter_source_payload_by_mask,
    filter_source_payload_values_above,
    make_source_payload,
    source_payload_is_signed,
)
from Tools.LORETA_Visualizer.stats_ready_workbook import (
    stats_ready_workbook_exists,
    write_loreta_stats_ready_workbook,
)
from Tools.LORETA_Visualizer.volume_slices import (
    MriAnatomyVolume,
    MriSlicePreviewCache,
    find_fsaverage_mri_path,
    load_fsaverage_mri_volume,
    mri_slice_indices_for_payload,
    render_mri_orthogonal_slice_image,
    write_mri_orthogonal_slice_figures,
)

logger = logging.getLogger(__name__)

DEFAULT_OPACITY_PERCENT = 48
DEFAULT_ACTIVATION_OPACITY_PERCENT = 72
MRI_SLICE_PREVIEW_DPI = 100
MRI_SLICE_PREVIEW_FALLBACK_PIXELS = (900, 600)
MRI_SLICE_PREVIEW_MAX_PIXELS = (2400, 1600)
MRI_SLICE_PREVIEW_MAX_DEVICE_SCALE = 2.0
MRI_SLICE_RESIZE_DEBOUNCE_MS = 180
DEFAULT_DISPLAY_MODE = DISPLAY_MODE_SPLIT_HEMISPHERE
PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD = "l2_mne_source_psd"
PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD = "eloreta_volume_source_psd"
PROJECT_SOURCE_EXPORT_HAUK_ZSCORE = "hauk_zscore"
PROJECT_SOURCE_EXPORT_ELORETA_VOLUME = "eloreta_volume_hauk_zscore"
PROJECT_SOURCE_EXPORT_ALL_ZSCORE = "all_zscore"
PROJECT_SOURCE_EXPORT_DEFAULT_MODES = (
    PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD,
    PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD,
)
_REPEATED_SESSION_SOURCE_LIMITATION = "Source maps currently support single-session projects."
PROJECT_SOURCE_EXPORT_PROGRESS_LABELS = {
    PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD: "L2-MNE cortical maps",
    PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD: "eLORETA volume maps",
    PROJECT_SOURCE_EXPORT_HAUK_ZSCORE: "legacy L2-MNE maps",
    PROJECT_SOURCE_EXPORT_ELORETA_VOLUME: "legacy eLORETA maps",
}
LORETA_SUMMARY_REPORT_STATUS = "FPVS Toolbox is preparing the LORETA summary report."
LORETA_SOURCE_MAP_BUILD_STATUS = "Generating source-space maps for 3D visualization of oddball responses."
CLUSTER_MASK_SIGNIFICANT_STATUS_TEMPLATE = (
    "Showing {source_points} in exploratory clusters; spectral-null calibration is unverified."
)
CLUSTER_MASK_EMPTY_WARNING_TEMPLATE = (
    "Warning: no {source_points} survived the group-level permutation mask. "
    "The current view is uncorrected."
)
CLUSTER_MASK_DISABLED_WARNING_TEMPLATE = (
    "Cluster mask disabled. Displayed {source_points} are exploratory."
)
PROJECT_ZSCORE_MODEL_PARTICIPANT_FIRST = "participant_first"
PROJECT_ZSCORE_MODEL_DEPRECATED_GROUP_FIRST = "deprecated_group_first"
SOURCE_OPTIONS_ACTION_LOAD_PAYLOAD = "load_payload"
SOURCE_OPTIONS_ACTION_LOAD_MANIFEST = "load_manifest"
SOURCE_OPTIONS_ACTION_REBUILD_ZSCORE = "rebuild_zscore"
SOURCE_OPTIONS_ACTION_CANCEL_BUILD = "cancel_build"
EXPORT_FIGURES_ACTION_SPLIT_FIGURES = "split_figures"
EXPORT_FIGURES_ACTION_STACKED_SPLIT_FIGURES = "stacked_split_figures"
EXPORT_FIGURES_ACTION_MRI_SLICES = "mri_slices"
EXPORT_FIGURES_ACTION_COMPARISON = "comparison"
ZSCORE_DISPLAY_THRESHOLD_CUSTOM_ID = "custom"
ZSCORE_DISPLAY_THRESHOLD_PRESETS: tuple[tuple[str, float], ...] = (
    ("z >= 1.64", 1.64),
    ("z >= 1.96", 1.96),
    ("z >= 2.58", 2.58),
    ("z >= 3.29", 3.29),
    ("z >= 3.89", 3.89),
)
SCALE_CURRENT = "current"
SCALE_SHARED = "shared"
SCALE_FIXED = "fixed"
DISPLAY_MODE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Cortical surface — split hemispheres", DISPLAY_MODE_SPLIT_HEMISPHERE),
    ("Cortical surface — combined", DISPLAY_MODE_CORTICAL_SURFACE),
    ("3D volume overlay", DISPLAY_MODE_TRANSPARENT_MESH),
    ("MRI slices (recommended for anatomy)", DISPLAY_MODE_MRI_SLICES),
)
SOURCE_METHOD_L2_MNE_SOURCE_PSD = "l2_mne_source_psd"
SOURCE_METHOD_L2_MNE_SURFACE = "l2_mne_surface"
SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD = "eloreta_volume_source_psd"
SOURCE_METHOD_ELORETA_VOLUME = "eloreta_volume"
SOURCE_METHOD_PREPARED = "prepared_source"
SOURCE_METHOD_OPTIONS: tuple[tuple[str, str], ...] = (
    ("L2-MNE cortical source PSD", SOURCE_METHOD_L2_MNE_SOURCE_PSD),
    (
        "eLORETA volumetric source PSD (Toolbox extension)",
        SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD,
    ),
    ("Legacy amplitude-derived L2-MNE", SOURCE_METHOD_L2_MNE_SURFACE),
    ("Legacy amplitude-derived eLORETA", SOURCE_METHOD_ELORETA_VOLUME),
)
SOURCE_METHOD_DEFAULT_DISPLAY_MODE = {
    SOURCE_METHOD_L2_MNE_SOURCE_PSD: DISPLAY_MODE_SPLIT_HEMISPHERE,
    SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD: DISPLAY_MODE_TRANSPARENT_MESH,
    SOURCE_METHOD_L2_MNE_SURFACE: DISPLAY_MODE_SPLIT_HEMISPHERE,
    SOURCE_METHOD_ELORETA_VOLUME: DISPLAY_MODE_TRANSPARENT_MESH,
    SOURCE_METHOD_PREPARED: DEFAULT_DISPLAY_MODE,
}
SOURCE_SUMMARY_RAW_MEAN = "mean"
SOURCE_SUMMARY_MEDIAN = "median"
SOURCE_SUMMARY_TRIMMED_MEAN = "trimmed_mean"
SOURCE_SUMMARY_DIRECT = "__source_map__"
SOURCE_SUMMARY_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Raw mean z-score", SOURCE_SUMMARY_RAW_MEAN),
    ("Median z-score", SOURCE_SUMMARY_MEDIAN),
    ("20% trimmed mean z-score", SOURCE_SUMMARY_TRIMMED_MEAN),
)
SOURCE_SUMMARY_ORDER = tuple(summary_id for _label, summary_id in SOURCE_SUMMARY_OPTIONS)


@dataclass
class _ManifestConditionGroup:
    condition_id: str
    label: str
    entries_by_summary: dict[str, PreparedSourceManifestEntry]


@dataclass
class _ManifestMethodGroup:
    method_id: str
    label: str
    condition_groups: dict[str, _ManifestConditionGroup]


@dataclass(frozen=True)
class ProjectSourceMapExportFailure:
    """One failed source-map export within a batch rebuild."""

    export_mode: str
    message: str


@dataclass(frozen=True)
class ProjectSourceMapExportBatchResult:
    """One user-facing source-map rebuild action, potentially spanning methods."""

    requested_modes: tuple[str, ...]
    results: tuple[object, ...]
    failures: tuple[ProjectSourceMapExportFailure, ...] = ()

    @property
    def output_dir(self) -> Path | None:
        for result in reversed(self.results):
            output_dir = getattr(result, "output_dir", None)
            if isinstance(output_dir, Path):
                return output_dir
        return None

    @property
    def manifest_path(self) -> Path | None:
        for result in reversed(self.results):
            manifest_path = getattr(result, "manifest_path", None)
            if isinstance(manifest_path, Path):
                return manifest_path
        return None


class FsaverageLoadWorker(QObject):
    """Load fsaverage mesh data without touching widgets."""

    loaded = Signal(object)
    failed = Signal(str)
    mri_template_failed = Signal(str)
    finished = Signal()

    def __init__(self, *, allow_fetch: bool) -> None:
        super().__init__()
        self._allow_fetch = allow_fetch

    @Slot()
    def run(self) -> None:
        try:
            result = load_fsaverage_brain_mesh(allow_fetch=self._allow_fetch)
        except FsaverageMeshError as exc:
            self.failed.emit(str(exc))
        except (OSError, RuntimeError, ValueError, ImportError, ModuleNotFoundError, TimeoutError) as exc:
            self.failed.emit(str(exc))
        else:
            mri_template_error = self._mri_anatomy_availability_error(result.fsaverage_dir)
            if mri_template_error:
                self.mri_template_failed.emit(mri_template_error)
            self.loaded.emit(result)
        finally:
            self.finished.emit()

    def _mri_anatomy_availability_error(self, fsaverage_dir: Path) -> str:
        try:
            mri_path = find_fsaverage_mri_path(fsaverage_dir)
        except OSError as exc:
            return f"Unable to access fsaverage MRI anatomy: {exc}"
        if mri_path is None:
            return f"Required fsaverage MRI anatomy is missing under {fsaverage_dir}."
        return ""


class MriSliceRenderWorker(QObject):
    """Load anatomy and render a single immutable preview request off the UI thread."""

    rendered = Signal(object)
    failed = Signal(int, str)
    finished = Signal()

    def __init__(self, request: dict[str, object]) -> None:
        super().__init__()
        self.request = request

    @Slot()
    def run(self) -> None:
        request = self.request
        try:
            kwargs = dict(request["render_kwargs"])
            anatomy = kwargs.get("anatomy")
            if anatomy is None:
                anatomy = load_fsaverage_mri_volume(kwargs["fsaverage_dir"])
                kwargs["anatomy"] = anatomy
            if kwargs.get("slice_indices") is None:
                points, values = [], []
                for path in request["reference_paths"]:
                    payload = load_prepared_source_payload_json(
                        path, display_transform=kwargs["display_transform"]
                    )
                    if payload.kind != SOURCE_KIND_VOLUME_POINTS:
                        continue
                    payload = _activation_display_payload(
                        payload, transparent_mesh_display=True, use_cluster_mask=request["use_cluster_mask"]
                    )
                    if len(payload.points):
                        points.append(payload.points)
                        values.append(payload.values)
                reference = kwargs["payload"]
                if points:
                    reference = make_source_payload(
                        points=np.vstack(points), values=np.concatenate(values),
                        kind=SOURCE_KIND_VOLUME_POINTS, label="MRI plane reference",
                        normalize_values=False,
                    )
                kwargs["slice_indices"] = mri_slice_indices_for_payload(
                    reference, display_transform=kwargs["display_transform"], anatomy=anatomy
                )
            result = render_mri_orthogonal_slice_image(**kwargs)
            self.rendered.emit((request, result, anatomy))
        except (OSError, RuntimeError, TypeError, ValueError, PreparedSourcePayloadImportError) as exc:
            self.failed.emit(int(request["id"]), str(exc))
        finally:
            self.finished.emit()


class ProjectSourceDiscoveryWorker(QObject):
    """Verify source bundle files in a worker, without touching widgets."""

    discovered = Signal(object)
    failed = Signal(object)
    finished = Signal()

    def __init__(self, request: tuple) -> None:
        super().__init__()
        self._request = request

    @Slot()
    def run(self) -> None:
        try:
            paths = default_project_source_manifest_paths(self._request[0])
            self.discovered.emit((self._request, paths))
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            self.failed.emit((self._request, str(exc)))
        finally:
            self.finished.emit()


class GroupComparisonLoadWorker(QObject):
    """Read prepared group maps and canonical identity without touching widgets."""

    loaded = Signal(object)
    failed = Signal(int, str)
    finished = Signal()

    def __init__(self, request: dict[str, object]) -> None:
        super().__init__()
        self.request = request

    @Slot()
    def run(self) -> None:
        request = self.request
        try:
            groups = request["canonical_group_ids"]
            if groups is None and request["project_root"] is not None:
                from Main_App.projects import load_project_group_context

                groups = tuple(
                    group.group_id
                    for group in load_project_group_context(request["project_root"]).groups
                )
            if groups is not None and len(groups) != 2:
                raise GroupComparisonUnavailable("Group comparison requires exactly two canonical project groups.")
            entries = request["entries"]
            before = _comparison_file_signature(entries)
            payloads = {
                entry.condition_id: load_prepared_source_payload_json(
                    entry.payload_path, display_transform=request["display_transform"]
                )
                for entry in entries
            }
            after = _comparison_file_signature(entries)
            if before != after:
                raise GroupComparisonUnavailable("Source maps changed while loading. Reload the source maps and retry.")
            candidates = comparison_candidates(entries, payloads)
            self.loaded.emit((request["id"], candidates, groups, after))
        except (OSError, RuntimeError, TypeError, ValueError, PreparedSourcePayloadImportError) as exc:
            self.failed.emit(int(request["id"]), str(exc))
        finally:
            self.finished.emit()


class DescriptiveComparisonWorker(QObject):
    """Prepare a participant-level descriptive comparison away from Qt widgets."""

    loaded = Signal(object)
    failed = Signal(int, str)
    finished = Signal()

    def __init__(self, request: dict[str, object]) -> None:
        super().__init__()
        self.request = request

    @Slot()
    def run(self) -> None:
        request = self.request
        try:
            from Tools.LORETA_Visualizer.source_producers.descriptive_comparison import (
                build_descriptive_source_comparison,
            )

            specification = request["specification"]
            result = build_descriptive_source_comparison(
                specification.manifest_path, specification.left_entry_id,
                specification.right_entry_id, comparison_kind=specification.comparison_kind,
            )
            payloads = tuple(
                prepared_source_payload_from_mapping(document, display_transform=request["display_transform"])
                for document in (result.left_payload, result.right_payload, result.difference_payload)
            )
            if comparison_bundle_signature(specification.manifest_path) != request["key"][1]:
                raise ValueError("Source bundle changed while preparing the comparison. Reload source maps.")
            self.loaded.emit((request, payloads, result.metadata))
        except (ImportError, OSError, RuntimeError, TypeError, ValueError, PreparedSourcePayloadImportError) as exc:
            self.failed.emit(int(request["id"]), str(exc))
        finally:
            self.finished.emit()


class ComparisonFigureExportWorker(QObject):
    """Write snapshots prepared by the GUI, without accessing live renderers."""

    exported = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, request: dict) -> None:
        super().__init__()
        self.request = request

    @Slot()
    def run(self) -> None:
        try:
            request = self.request
            if "panels" in request:
                kwargs = {"panels": request["panels"]}
                if len(request["panels"]) == 1:
                    kwargs["height_inches"] = DEFAULT_SPLIT_FIGURE_SINGLE_HEIGHT_IN
                paths = write_publication_split_hemisphere_stack_figures(request["path"], **kwargs)
            else:
                paths = []
                for path, kwargs in request["mri_jobs"]:
                    paths.extend(write_mri_orthogonal_slice_figures(path, **kwargs))
            self.exported.emit(tuple(paths))
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


def _comparison_file_signature(entries: tuple[PreparedSourceManifestEntry, ...]) -> tuple:
    rows = []
    for entry in entries:
        stat = entry.payload_path.stat()
        rows.append((entry.condition_id, str(entry.payload_path), stat.st_mtime_ns, stat.st_size))
    return tuple(rows)


class ProjectSourceMapExportWorker(QObject):
    """Write project beta source maps without touching widgets."""

    progress = Signal(str)
    build_stage = Signal(str, int, int)
    exported = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    finished = Signal()

    def __init__(
        self,
        *,
        project_root: Path,
        export_modes: tuple[str, ...],
        include_flagged_subjects: bool,
        zscore_model: str,
        l2_source_orientation_mode: str = SOURCE_ORIENTATION_MODE_CORTICAL_NORMAL,
        project: object | None = None,
    ) -> None:
        super().__init__()
        self._project_root = project_root
        self._export_modes = export_modes
        self._include_flagged_subjects = include_flagged_subjects
        self._zscore_model = zscore_model
        self._l2_source_orientation_mode = l2_source_orientation_mode
        self._project = project
        self.cancellation = SourceBuildCancellation()
        self._build_batch_id = uuid4().hex

    @Slot()
    def run(self) -> None:
        results: list[object] = []
        failures: list[ProjectSourceMapExportFailure] = []
        was_cancelled = False
        try:
            from Main_App.processing.source_harmonic_validation import source_harmonic_validation_scope
            from Main_App.projects import project_recording_context
            from Tools.LORETA_Visualizer.source_producers.source_psd_cache import source_psd_cache_scope

            if self._project is not None and project_recording_context(self._project).is_repeated_session:
                self.failed.emit(_REPEATED_SESSION_SOURCE_LIMITATION)
                return
            with source_psd_cache_scope(), source_harmonic_validation_scope(self._project):
                for index, export_mode in enumerate(self._export_modes, start=1):
                    if self.cancellation.requested:
                        was_cancelled = True
                        break
                    self.progress.emit(
                        f"Building {_source_export_mode_label(export_mode)} ({index}/{len(self._export_modes)})..."
                    )
                    method = PROJECT_SOURCE_EXPORT_PROGRESS_LABELS.get(export_mode, "source maps")
                    if len(self._export_modes) > 1:
                        method += f" · method {index} of {len(self._export_modes)}"
                    self.build_stage.emit(f"Preparing {method}", 0, 0)
                    try:
                        results.append(self._run_export_mode(export_mode, partial(self._report_cells, method)))
                    except SourceBuildCancelled:
                        was_cancelled = True
                        break
                    except (OSError, RuntimeError, ValueError, ImportError, ModuleNotFoundError) as exc:
                        failures.append(ProjectSourceMapExportFailure(export_mode=export_mode, message=str(exc)))
                        self.progress.emit(f"{_source_export_mode_label(export_mode)} failed: {exc}")
            if results:
                if not was_cancelled:
                    self.build_stage.emit("Loading prepared source maps…", 0, 0)
                self.exported.emit(
                    ProjectSourceMapExportBatchResult(
                        requested_modes=self._export_modes,
                        results=tuple(results),
                        failures=tuple(failures),
                    )
                )
            elif not was_cancelled:
                failure_text = "; ".join(
                    f"{_source_export_mode_label(item.export_mode)}: {item.message}" for item in failures
                )
                self.failed.emit(failure_text or "No project source-map exporters ran.")
            if was_cancelled:
                self.cancelled.emit()
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()

    def _report_cells(self, method: str, completed: int, total: int) -> None:
        stage = "Summarizing and saving" if completed == total else "Building"
        self.build_stage.emit(f"{stage} {method}", completed, total)

    def _run_export_mode(self, export_mode: str, completed_cell_callback: Callable[[int, int], None]) -> object:
        if export_mode == PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD:
            from Tools.LORETA_Visualizer.source_producers.project_l2_mne_hauk_source_psd_export import (
                write_project_l2_mne_hauk_source_psd_payloads,
            )

            if self._project is None:
                raise RuntimeError(
                    "Open the active FPVS project before rebuilding time-domain source maps."
                )
            self.progress.emit(
                "Starting Hauk-informed time-domain L2-MNE source-PSD rebuild..."
            )
            return write_project_l2_mne_hauk_source_psd_payloads(
                project=self._project,
                project_root=self._project_root,
                include_flagged_subjects=self._include_flagged_subjects,
                source_orientation_mode=self._l2_source_orientation_mode,
                allow_fetch_fsaverage=True,
                progress_callback=self.progress.emit,
                completed_cell_callback=completed_cell_callback,
                cancellation_callback=self.cancellation.check,
                build_batch_id=self._build_batch_id,
            )
        if export_mode == PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD:
            from Tools.LORETA_Visualizer.source_producers.project_eloreta_volume_hauk_source_psd_export import (
                write_project_eloreta_volume_hauk_source_psd_payloads,
            )

            if self._project is None:
                raise RuntimeError(
                    "Open the active FPVS project before rebuilding time-domain source maps."
                )
            self.progress.emit(
                "Starting Hauk-informed time-domain eLORETA volume source-PSD rebuild..."
            )
            return write_project_eloreta_volume_hauk_source_psd_payloads(
                project=self._project,
                project_root=self._project_root,
                include_flagged_subjects=self._include_flagged_subjects,
                allow_fetch_fsaverage=True,
                progress_callback=self.progress.emit,
                completed_cell_callback=completed_cell_callback,
                cancellation_callback=self.cancellation.check,
                build_batch_id=self._build_batch_id,
            )
        if export_mode == PROJECT_SOURCE_EXPORT_HAUK_ZSCORE:
            from Tools.LORETA_Visualizer.source_producers.project_l2_mne_hauk_zscore_export import (
                write_project_l2_mne_hauk_zscore_payloads,
            )

            if self._zscore_model == PROJECT_ZSCORE_MODEL_DEPRECATED_GROUP_FIRST:
                self.progress.emit("Starting deprecated group-first L2-MNE source-space z-score rebuild...")
            else:
                self.progress.emit("Starting participant-first L2-MNE source-space z-score rebuild...")
            return write_project_l2_mne_hauk_zscore_payloads(
                project_root=self._project_root,
                include_flagged_subjects=self._include_flagged_subjects,
                zscore_model=self._zscore_model,
                progress_callback=self.progress.emit,
            )
        if export_mode == PROJECT_SOURCE_EXPORT_ELORETA_VOLUME:
            from Tools.LORETA_Visualizer.source_producers.project_eloreta_volume_export import (
                write_project_eloreta_volume_hauk_zscore_payloads,
            )

            self.progress.emit("Starting beta eLORETA volume source-space z-score rebuild...")
            return write_project_eloreta_volume_hauk_zscore_payloads(
                project_root=self._project_root,
                include_flagged_subjects=self._include_flagged_subjects,
                progress_callback=self.progress.emit,
            )
        raise ValueError(f"Unsupported project source export mode: {export_mode}")


class ProjectStatsReadyExportWorker(QObject):
    """Write the LORETA prerequisite Stats-ready workbook without touching widgets."""

    progress = Signal(str)
    exported = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, *, project_root: Path) -> None:
        super().__init__()
        self._project_root = project_root

    @Slot()
    def run(self) -> None:
        try:
            result = write_loreta_stats_ready_workbook(
                self._project_root,
                log_callback=self.progress.emit,
            )
        except (OSError, RuntimeError, ValueError, ImportError, ModuleNotFoundError) as exc:
            self.failed.emit(str(exc))
        else:
            self.exported.emit(result)
        finally:
            self.finished.emit()


def resolve_loreta_import_start_dir(
    *,
    project_root: Path | None,
    last_import_dir: Path | None,
) -> str:
    """Return the preferred starting folder for LORETA JSON file dialogs."""
    if last_import_dir is not None and last_import_dir.is_dir():
        return str(last_import_dir)
    if project_root is not None and project_root.is_dir():
        from Tools.LORETA_Visualizer.source_producers.project_l2_mne_hauk_source_psd_export import (
            default_project_l2_mne_hauk_source_psd_output_dir,
        )
        from Tools.LORETA_Visualizer.source_producers.project_eloreta_volume_hauk_source_psd_export import (
            default_project_eloreta_volume_hauk_source_psd_output_dir,
        )
        from Tools.LORETA_Visualizer.source_producers.project_eloreta_volume_export import (
            default_project_eloreta_volume_output_dir,
        )
        from Tools.LORETA_Visualizer.source_producers.project_l2_mne_hauk_zscore_export import (
            default_project_l2_mne_hauk_zscore_output_dir,
        )
        from Tools.LORETA_Visualizer.source_producers.project_l2_mne_export import (
            default_project_l2_mne_output_dir,
        )

        for source_dir in (
            default_project_l2_mne_hauk_source_psd_output_dir(project_root),
            default_project_eloreta_volume_hauk_source_psd_output_dir(project_root),
            default_project_l2_mne_hauk_zscore_output_dir(project_root),
            default_project_eloreta_volume_output_dir(project_root),
            default_project_l2_mne_output_dir(project_root),
        ):
            if source_dir.is_dir():
                return str(source_dir)
        return str(project_root)
    return ""


def default_project_zscore_manifest_path(project_root: Path | None) -> Path | None:
    """Return the default project z-score manifest path when it already exists."""
    if project_root is None or not project_root.is_dir():
        return None
    from Tools.LORETA_Visualizer.source_producers.project_l2_mne_hauk_zscore_export import (
        DEFAULT_PROJECT_HAUK_ZSCORE_MANIFEST_NAME,
        default_project_l2_mne_hauk_zscore_output_dir,
    )

    manifest_path = (
        default_project_l2_mne_hauk_zscore_output_dir(project_root)
        / DEFAULT_PROJECT_HAUK_ZSCORE_MANIFEST_NAME
    )
    return manifest_path if manifest_path.is_file() else None


def default_project_source_psd_manifest_path(project_root: Path | None) -> Path | None:
    """Return a current, receipt-verified L2 source manifest (worker-only I/O)."""
    if project_root is None or not project_root.is_dir():
        return None
    from Tools.LORETA_Visualizer.source_producers.project_source_publication import current_source_manifest
    return current_source_manifest(project_root, PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD)


def default_project_eloreta_source_psd_manifest_path(project_root: Path | None) -> Path | None:
    """Return a current, receipt-verified volume manifest (worker-only I/O)."""
    if project_root is None or not project_root.is_dir():
        return None
    from Tools.LORETA_Visualizer.source_producers.project_source_publication import current_source_manifest
    return current_source_manifest(project_root, PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD)


def default_project_source_manifest_paths(project_root: Path | None) -> tuple[Path, ...]:
    """Return the coherent current batch; historical files require explicit import."""
    if project_root is None or not project_root.is_dir():
        return ()
    from Tools.LORETA_Visualizer.source_producers.project_source_publication import current_source_manifest_paths
    return current_source_manifest_paths(project_root)


def default_split_figure_export_path(
    *,
    project_root: Path | None,
    last_import_dir: Path | None,
    condition_label: str,
) -> str:
    """Return a helpful default path for publication split figure exports."""
    return _default_pdf_export_path(
        project_root=project_root,
        last_import_dir=last_import_dir,
        stem=f"loreta_split_hemispheres_{condition_label}",
    )


def default_stacked_split_figure_export_path(
    *,
    project_root: Path | None,
    last_import_dir: Path | None,
    top_condition_label: str,
    bottom_condition_label: str,
) -> str:
    """Return a helpful default path for stacked publication split figure exports."""
    top_code = split_figure_condition_code(top_condition_label)
    bottom_code = split_figure_condition_code(bottom_condition_label)
    return _default_pdf_export_path(
        project_root=project_root,
        last_import_dir=last_import_dir,
        stem=f"loreta_split_hemispheres_{top_code}_{bottom_code}",
    )


def default_mri_slice_figure_export_path(
    *,
    project_root: Path | None,
    last_import_dir: Path | None,
    condition_label: str,
) -> str:
    """Return a helpful default path for orthogonal MRI slice figure exports."""
    return _default_pdf_export_path(
        project_root=project_root,
        last_import_dir=last_import_dir,
        stem=f"loreta_mri_slices_{condition_label}",
    )


def _default_pdf_export_path(
    *,
    project_root: Path | None,
    last_import_dir: Path | None,
    stem: str,
) -> str:
    start_dir_text = resolve_loreta_import_start_dir(
        project_root=project_root,
        last_import_dir=last_import_dir,
    )
    stem = _safe_export_stem(stem)
    if start_dir_text:
        return str(Path(start_dir_text) / f"{stem}.pdf")
    return f"{stem}.pdf"


def split_figure_condition_code(condition_label: str) -> str:
    """Return the compact condition code used in stacked split-hemisphere figures."""
    label = str(condition_label).strip()
    lowered = label.lower()
    if "color response" in lowered:
        return "CR"
    if "semantic response" in lowered:
        return "SR"
    words = re.findall(r"[A-Za-z0-9]+", label)
    if not words:
        return "MAP"
    return "".join(word[0] for word in words[:3]).upper()


def split_figure_condition_display_label(condition_label: str) -> str:
    """Return the publication label shown above stacked split-hemisphere panels."""
    label = str(condition_label).strip()
    lowered = label.lower()
    if "color response" in lowered:
        return "Color Response"
    if "semantic response" in lowered:
        return "Semantic Response"
    return label


def _source_summary_label(summary_id: str, metric: str = METRIC_Z_SCORE) -> str:
    for label, candidate_id in SOURCE_SUMMARY_OPTIONS:
        if candidate_id == summary_id:
            return label if metric == METRIC_Z_SCORE else label.replace(" z-score", "")
    return "Source map"


def _source_method_label(method_id: str) -> str:
    for label, candidate_id in SOURCE_METHOD_OPTIONS:
        if candidate_id == method_id:
            return label
    return "Prepared source"


def _manifest_entry_source_method_id(entry: PreparedSourceManifestEntry) -> str:
    metadata = entry.metadata
    identifiers = (
        metadata.get("source_method"),
        metadata.get("producer_method"),
        metadata.get("base_producer_method"),
        metadata.get("source_model"),
        entry.label,
        entry.condition_id,
    )
    joined = " ".join(str(value).lower() for value in identifiers if value is not None)
    if "eloreta_volume_hauk_source_psd" in joined or (
        "eloreta" in joined and "source_psd" in joined
    ):
        return SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD
    if "eloreta" in joined or "eloreta_volume" in joined:
        return SOURCE_METHOD_ELORETA_VOLUME
    if "l2_mne_hauk_source_psd" in joined or "source_psd" in joined:
        return SOURCE_METHOD_L2_MNE_SOURCE_PSD
    if "l2_mne" in joined or "l2-mne" in joined or "hauk_zscore" in joined:
        return SOURCE_METHOD_L2_MNE_SURFACE
    return SOURCE_METHOD_PREPARED


def _manifest_entry_summary_id(entry: PreparedSourceManifestEntry) -> str:
    summary_id = str(entry.metadata.get("participant_zscore_aggregation", "")).strip().lower()
    if summary_id in SOURCE_SUMMARY_ORDER:
        return summary_id
    return SOURCE_SUMMARY_DIRECT


def _manifest_entry_raw_id(entry: PreparedSourceManifestEntry) -> str:
    condition_id = str(entry.condition_id).strip()
    manifest_match = re.match(r"^manifest:\d+:(?P<raw_id>.+)$", condition_id)
    if manifest_match is not None:
        return manifest_match.group("raw_id")
    return condition_id


def _manifest_entry_condition_id(entry: PreparedSourceManifestEntry) -> str:
    cell_id = entry.metadata.get("source_cell_id")
    if isinstance(cell_id, str) and cell_id.strip():
        return cell_id.strip()
    summary_id = _manifest_entry_summary_id(entry)
    condition_id = _manifest_entry_raw_id(entry)
    if summary_id != SOURCE_SUMMARY_DIRECT:
        suffixes = {
            SOURCE_SUMMARY_RAW_MEAN: ("_raw_mean", "_mean"),
            SOURCE_SUMMARY_MEDIAN: ("_median",),
            SOURCE_SUMMARY_TRIMMED_MEAN: ("_20_trimmed_mean", "_trimmed_mean"),
        }.get(summary_id, (f"_{summary_id}",))
        for suffix in suffixes:
            if condition_id.endswith(suffix):
                return condition_id[: -len(suffix)] or condition_id
    return condition_id


def _manifest_entry_condition_label(entry: PreparedSourceManifestEntry) -> str:
    canonical_label = entry.metadata.get("source_cell_label")
    if isinstance(canonical_label, str) and canonical_label.strip():
        return canonical_label.strip()
    label = str(entry.label).strip()
    if _manifest_entry_summary_id(entry) == SOURCE_SUMMARY_DIRECT:
        return label
    return re.sub(
        r"\s+(raw mean|median|\d+%\s+trimmed mean)\s+z-score$",
        "",
        label,
        flags=re.IGNORECASE,
    ).strip() or label


def _group_manifest_conditions(
    entries: tuple[PreparedSourceManifestEntry, ...],
) -> dict[str, _ManifestConditionGroup]:
    groups: dict[str, _ManifestConditionGroup] = {}
    for entry in entries:
        condition_id = _manifest_entry_condition_id(entry)
        summary_id = _manifest_entry_summary_id(entry)
        group = groups.get(condition_id)
        if group is None:
            group = _ManifestConditionGroup(
                condition_id=condition_id,
                label=_manifest_entry_condition_label(entry),
                entries_by_summary={},
            )
            groups[condition_id] = group
        if summary_id in group.entries_by_summary:
            summary_id = entry.condition_id
        group.entries_by_summary[summary_id] = entry
    return groups


def _group_manifest_methods(
    entries: tuple[PreparedSourceManifestEntry, ...],
) -> dict[str, _ManifestMethodGroup]:
    grouped_entries: dict[str, list[PreparedSourceManifestEntry]] = {}
    for entry in entries:
        grouped_entries.setdefault(_manifest_entry_source_method_id(entry), []).append(entry)
    methods: dict[str, _ManifestMethodGroup] = {}
    for method_id, method_entries in grouped_entries.items():
        method_tuple = tuple(method_entries)
        methods[method_id] = _ManifestMethodGroup(
            method_id=method_id,
            label=_source_method_label(method_id),
            condition_groups=_group_manifest_conditions(method_tuple),
        )
    return methods


def _ordered_source_summary_ids(group: _ManifestConditionGroup) -> tuple[str, ...]:
    known = [summary_id for summary_id in SOURCE_SUMMARY_ORDER if summary_id in group.entries_by_summary]
    unknown = [summary_id for summary_id in group.entries_by_summary if summary_id not in SOURCE_SUMMARY_ORDER]
    return tuple(known + unknown)


def _safe_export_stem(text: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(text).strip())
    stem = re.sub(r"_+", "_", stem).strip("._-")
    return stem or "loreta_split_hemispheres"


def _coerce_existing_project_root(value: object) -> Path | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        root = Path(value)
    except TypeError:
        return None
    if root.exists():
        return root.resolve()
    return None


def _project_root_from_object(candidate: object | None) -> Path | None:
    if candidate is None:
        return None
    project = getattr(candidate, "currentProject", None)
    root = _coerce_existing_project_root(getattr(project, "project_root", None))
    if root is not None:
        return root
    return _coerce_existing_project_root(getattr(candidate, "project_root", None))


def _project_from_object(candidate: object | None) -> object | None:
    """Return an active project model from a host or project-like object."""
    if candidate is None:
        return None
    project = getattr(candidate, "currentProject", None)
    if _coerce_existing_project_root(getattr(project, "project_root", None)) is not None:
        return project
    if _coerce_existing_project_root(getattr(candidate, "project_root", None)) is not None:
        return candidate
    return None


def _activation_color_ramp_stylesheet(colors: tuple[str, ...] = LORETA_SCALAR_COLORS) -> str:
    stops = []
    max_index = max(len(colors) - 1, 1)
    for index, color in enumerate(colors):
        stops.append(f"stop:{index / max_index:.3f} {color}")
    return (
        "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
        f"{', '.join(stops)});"
        "border: 1px solid palette(mid);"
        "border-radius: 2px;"
    )


def _activation_value_readout(
    payload: SourcePayload | None,
    *,
    zscore_display_threshold: float = DEFAULT_CORTICAL_PAINT_Z_THRESHOLD,
    cortical_threshold_display: bool = True,
    use_cluster_mask: bool = True,
) -> str:
    if payload is None:
        return "Value: source activation"
    label = payload.value_label.strip() or "source activation"
    source_unit = str(payload.metadata.get("source_value_unit", "")).strip()
    sensor_unit = str(payload.metadata.get("sensor_value_unit", "")).strip()
    filter_text = _activation_display_filter_readout(
        payload,
        zscore_display_threshold=zscore_display_threshold,
        cortical_threshold_display=cortical_threshold_display,
        use_cluster_mask=use_cluster_mask,
    )
    if source_unit and sensor_unit:
        return f"Value: {label}; unit: {source_unit}; input: {sensor_unit}{filter_text}"
    if source_unit:
        return f"Value: {label}; unit: {source_unit}{filter_text}"
    if sensor_unit:
        return f"Value: {label}; input: {sensor_unit}{filter_text}"
    return f"Value: {label}{filter_text}"


def _activation_display_filter_readout(
    payload: SourcePayload,
    *,
    zscore_display_threshold: float = DEFAULT_CORTICAL_PAINT_Z_THRESHOLD,
    cortical_threshold_display: bool = True,
    use_cluster_mask: bool = True,
) -> str:
    if cortical_threshold_display and uses_cortical_surface_paint(payload) and _source_payload_uses_zscores(payload):
        if not use_cluster_mask:
            if payload_has_cluster_mask(payload) or payload_cluster_mask_is_underpowered(payload):
                return f"; display: exploratory z >= {format_scalar_value(zscore_display_threshold)}"
            return f"; display: z >= {format_scalar_value(zscore_display_threshold)}"
        if payload_cluster_mask_is_underpowered(payload):
            return f"; display: exploratory z >= {format_scalar_value(zscore_display_threshold)}"
        if payload_cluster_mask_is_empty(payload):
            return f"; display: exploratory z >= {format_scalar_value(zscore_display_threshold)}"
        if payload_has_cluster_mask(payload):
            return "; display: exploratory cluster mask (calibration unverified)"
        return f"; display: z >= {format_scalar_value(zscore_display_threshold)}"
    filter_name = payload.metadata.get("display_value_filter")
    if filter_name == "cluster_mask":
        return "; display: exploratory cluster mask (calibration unverified)"
    if filter_name != "values_above_threshold":
        return ""
    threshold = payload.metadata.get("display_value_filter_threshold")
    try:
        threshold_text = format_scalar_value(float(threshold))
    except (TypeError, ValueError):
        threshold_text = "threshold"
    return f"; display: > {threshold_text}"


def _source_payload_uses_zscores(payload: SourcePayload) -> bool:
    return source_payload_uses_zscores(payload)


def _activation_display_payload(
    payload: SourcePayload,
    *,
    transparent_mesh_display: bool = False,
    use_cluster_mask: bool = True,
) -> SourcePayload:
    if source_payload_is_signed(payload):
        return payload
    if _source_payload_uses_zscores(payload) and (
        transparent_mesh_display or not uses_cortical_surface_paint(payload)
    ):
        if use_cluster_mask:
            cluster_mask = payload_cluster_mask(payload)
            if cluster_mask is not None and np.any(cluster_mask):
                return filter_source_payload_by_mask(payload, cluster_mask, filter_label="cluster_mask")
        return filter_source_payload_values_above(payload, threshold=0.0)
    return payload


def _activation_scale_values(
    payload: SourcePayload,
    *,
    zscore_display_threshold: float = DEFAULT_CORTICAL_PAINT_Z_THRESHOLD,
    cortical_threshold_display: bool = True,
    use_cluster_mask: bool = True,
) -> np.ndarray:
    values = np.asarray(payload.values, dtype=float)
    if source_payload_is_signed(payload):
        return values[np.isfinite(values)]
    if cortical_threshold_display and uses_cortical_surface_paint(payload) and _source_payload_uses_zscores(payload):
        cluster_mask = payload_cluster_mask(payload) if use_cluster_mask else None
        if cluster_mask is not None and np.any(cluster_mask):
            return values[cluster_mask & np.isfinite(values)]
        return values[values >= float(zscore_display_threshold)]
    return values


def _participant_cohort_status_text(payload: SourcePayload) -> str | None:
    """Return the per-map participant count shown in the status banner."""

    participant_count = payload.metadata.get("participant_count")
    if isinstance(participant_count, bool):
        return None
    try:
        count = int(participant_count)
    except (TypeError, ValueError):
        return None
    if count < 0:
        return None
    noun = "participant" if count == 1 else "participants"
    return f"Map cohort: {count} {noun}."


def _underpowered_cluster_mask_status_text(payload: SourcePayload) -> str | None:
    cluster_status = str(
        payload.metadata.get("cluster_mask_status", "")
    ).strip().lower()
    insufficient_participants = cluster_status == "insufficient_participants"
    if not (
        _source_payload_uses_zscores(payload)
        and (insufficient_participants or payload_cluster_mask_is_underpowered(payload))
    ):
        return None
    participant_count = payload.metadata.get("participant_count")
    render_text = "Opaque cortical renders" if uses_cortical_surface_paint(payload) else "Volume renders"
    if insufficient_participants:
        try:
            sample_text = f"Only {int(participant_count)} eligible participant map is available. "
        except (TypeError, ValueError):
            sample_text = "Fewer than two eligible participant maps are available. "
        return (
            f"{sample_text}At least two are required for the cluster-based permutation mask. "
            f"{render_text} are not group-masked and should be considered exploratory."
        )
    minimum_p = payload_cluster_mask_minimum_p(payload)
    sample_text = ""
    try:
        sample_text = f" ({int(participant_count)} participants)"
    except (TypeError, ValueError):
        pass
    p_text = f"; minimum possible cluster p = {format_scalar_value(minimum_p)}" if np.isfinite(minimum_p) else ""
    return (
        f"Due to the small sample size{sample_text}, the cluster-based permutation mask cannot be "
        f"applied at the selected alpha{p_text}. {render_text} are underpowered, "
        "not group-masked, and should be considered exploratory."
    )


def _cluster_mask_display_status_text(
    payload: SourcePayload,
    *,
    use_cluster_mask: bool,
) -> tuple[str, str] | None:
    """Return user-facing banner text and variant for the current cluster-mask display state."""
    if not _source_payload_uses_zscores(payload):
        return None
    source_points = "vertices" if uses_cortical_surface_paint(payload) else "source locations"
    if payload_cluster_mask_is_empty(payload):
        return (
            CLUSTER_MASK_EMPTY_WARNING_TEMPLATE.format(source_points=source_points),
            "warning",
        )
    if not use_cluster_mask and payload_has_cluster_mask(payload):
        return (
            CLUSTER_MASK_DISABLED_WARNING_TEMPLATE.format(source_points=source_points),
            "warning",
        )
    if payload_has_cluster_mask(payload):
        if payload.kind == SOURCE_KIND_VOLUME_POINTS:
            retained_count = payload.metadata.get("cluster_mask_source_index_count")
            try:
                retained_count = int(retained_count)
            except (TypeError, ValueError):
                retained_mask = payload_cluster_mask(payload)
                retained_count = int(np.count_nonzero(retained_mask)) if retained_mask is not None else 0
            noun = "location" if retained_count == 1 else "locations"
            return (
                f"The saved group-level mask retained {retained_count} volume-grid {noun} after "
                "cluster-based permutation correction. Displayed colors are interpolation around "
                "those tested locations.",
                "info",
            )
        return (
            CLUSTER_MASK_SIGNIFICANT_STATUS_TEMPLATE.format(source_points=source_points),
            "info",
        )
    return None


def _display_mode_allowed_for_payload(payload: SourcePayload, display_mode: str) -> bool:
    return any(mode == display_mode for _label, mode in _display_mode_options_for_payload(payload))


def _display_mode_options_for_payload(payload: SourcePayload | None) -> tuple[tuple[str, str], ...]:
    if payload is None:
        return DISPLAY_MODE_OPTIONS
    if uses_cortical_surface_paint(payload):
        allowed = {DISPLAY_MODE_SPLIT_HEMISPHERE, DISPLAY_MODE_CORTICAL_SURFACE}
    elif payload.kind == SOURCE_KIND_VOLUME_POINTS:
        allowed = {DISPLAY_MODE_TRANSPARENT_MESH, DISPLAY_MODE_MRI_SLICES}
    else:
        return (("3D source overlay", DISPLAY_MODE_TRANSPARENT_MESH),)
    return tuple(option for option in DISPLAY_MODE_OPTIONS if option[1] in allowed)


def _preferred_display_mode_for_payload(payload: SourcePayload) -> str:
    if uses_cortical_surface_paint(payload):
        return DISPLAY_MODE_SPLIT_HEMISPHERE
    return DISPLAY_MODE_TRANSPARENT_MESH


def _source_export_status_text(
    export_mode: str,
    *,
    automatic: bool,
    include_flagged_subjects: bool,
    zscore_model: str = PROJECT_ZSCORE_MODEL_PARTICIPANT_FIRST,
) -> str:
    return LORETA_SOURCE_MAP_BUILD_STATUS


def _source_export_mode_label(export_mode: str) -> str:
    if export_mode == PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD:
        return "Hauk-informed time-domain L2-MNE source maps"
    if export_mode == PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD:
        return "Hauk-informed time-domain eLORETA volume source maps"
    if export_mode == PROJECT_SOURCE_EXPORT_HAUK_ZSCORE:
        return "legacy amplitude-derived L2-MNE source maps"
    if export_mode == PROJECT_SOURCE_EXPORT_ELORETA_VOLUME:
        return "legacy amplitude-derived eLORETA volume source maps"
    return "source maps"


def _project_source_export_failure_text(message: str) -> str:
    detail = str(message).strip()
    lowered = detail.lower()
    if (
        "source-ready time domain" in lowered
        or "source-ready-time-domain" in lowered
        or "time-domain derivative" in lowered
        or "participant manifest" in lowered
    ):
        return (
            "Time-domain source inputs are incomplete or stale. Reprocess the listed "
            "participants to regenerate their source-ready derivatives, then rebuild "
            f"source maps. Details: {detail}"
        )
    if (
        "stats-ready workbook" in lowered
        or "harmonic_selection" in lowered
        or "selected harmonics" in lowered
        or "fullfft amplitude" in lowered
        or "fullfft workbooks" in lowered
        or "fullfft source z-score" in lowered
    ):
        return (
            "A legacy amplitude-derived source export is missing its Stats-ready or FullFFT inputs."
            f" Details: {detail}"
        )
    return f"Project source export failed: {detail}"


class SourceMapOptionsDialog(AppDialog):
    """Small modal for source-map rebuild and import options."""

    def __init__(
        self,
        parent: QWidget,
        *,
        include_flagged_subjects: bool,
        zscore_display_threshold: float,
        use_cluster_mask: bool,
        source_map_visible: bool,
        transparent_spin_enabled: bool,
        source_orientation_mode: str,
        project_available: bool,
        export_busy: bool,
        cancel_available: bool = False,
        volume_smooth_shell_enabled: bool = False,
        volume_smooth_shell_available: bool = True,
    ) -> None:
        super().__init__("Options", parent, size=SurfaceSize(width=480, height=440, min_width=430))
        self.selected_action: str | None = None
        self._syncing_threshold_controls = False

        tabs = QTabWidget(self)
        tabs.setObjectName("loreta_source_options_tabs")
        self.root_layout.addWidget(tabs)

        display_tab = QWidget(tabs)
        display_layout = QVBoxLayout(display_tab)
        display_layout.setContentsMargins(8, 8, 8, 8)
        display_layout.setSpacing(8)

        threshold_label = QLabel("Cortical z-score display threshold", display_tab)
        threshold_label.setObjectName("loreta_zscore_threshold_label")
        display_layout.addWidget(threshold_label)

        self.zscore_threshold_combo = QComboBox(display_tab)
        self.zscore_threshold_combo.setObjectName("loreta_zscore_threshold_combo")
        for label, threshold in ZSCORE_DISPLAY_THRESHOLD_PRESETS:
            self.zscore_threshold_combo.addItem(label, threshold)
        self.zscore_threshold_combo.addItem("Custom", ZSCORE_DISPLAY_THRESHOLD_CUSTOM_ID)
        self.zscore_threshold_combo.currentIndexChanged.connect(self._on_zscore_threshold_preset_changed)
        display_layout.addWidget(self.zscore_threshold_combo)

        threshold_row = QHBoxLayout()
        threshold_row.setContentsMargins(0, 0, 0, 0)
        threshold_row.setSpacing(8)
        threshold_spin_label = QLabel("Exploratory z cutoff", display_tab)
        threshold_spin_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.zscore_threshold_spin = QDoubleSpinBox(display_tab)
        self.zscore_threshold_spin.setObjectName("loreta_zscore_threshold_spin")
        self.zscore_threshold_spin.setRange(0.0, 10.0)
        self.zscore_threshold_spin.setDecimals(2)
        self.zscore_threshold_spin.setSingleStep(0.01)
        self.zscore_threshold_spin.valueChanged.connect(self._on_zscore_threshold_spin_changed)
        threshold_row.addWidget(threshold_spin_label, 0)
        threshold_row.addWidget(self.zscore_threshold_spin, 1)
        display_layout.addLayout(threshold_row)

        self.use_cluster_mask_check = QCheckBox("Use cluster mask when available", display_tab)
        self.use_cluster_mask_check.setObjectName("loreta_use_cluster_mask_check")
        self.use_cluster_mask_check.setChecked(bool(use_cluster_mask))
        self.use_cluster_mask_check.setToolTip(
            "Turn off for exploratory viewing with the selected z-score cutoff instead of the saved cluster mask."
        )
        display_layout.addWidget(self.use_cluster_mask_check)

        self.source_map_visible_check = QCheckBox("Show source map", display_tab)
        self.source_map_visible_check.setObjectName("loreta_source_map_visible_check")
        self.source_map_visible_check.setChecked(bool(source_map_visible))
        self.source_map_visible_check.setToolTip("Turn off to inspect the anatomical cortical surface without source colors.")
        display_layout.addWidget(self.source_map_visible_check)

        self.volume_smooth_shell_check = QCheckBox("Use smooth shell in 3D volume view", display_tab)
        self.volume_smooth_shell_check.setObjectName("loreta_volume_smooth_shell_check")
        self.volume_smooth_shell_check.setChecked(bool(volume_smooth_shell_enabled))
        self.volume_smooth_shell_check.setEnabled(bool(volume_smooth_shell_available))
        self.volume_smooth_shell_check.setToolTip(
            "Replace the detailed cortical backdrop with a smooth whole-brain shell. "
            "Source estimates, masks and colors are unchanged."
            if volume_smooth_shell_available else
            "Smooth whole-brain anatomy is unavailable; the detailed cortical backdrop is used."
        )
        display_layout.addWidget(self.volume_smooth_shell_check)

        self.transparent_spin_check = QCheckBox("Spin transparent mesh view", display_tab)
        self.transparent_spin_check.setObjectName("loreta_transparent_spin_check")
        self.transparent_spin_check.setChecked(bool(transparent_spin_enabled))
        self.transparent_spin_check.setToolTip(
            "Slowly rotate the transparent mesh view; user interaction pauses it for 10 seconds."
        )
        display_layout.addWidget(self.transparent_spin_check)

        threshold_note = QLabel(
            "For exploratory cluster-masked maps, this cutoff is used when "
            "the mask is unavailable, underpowered, empty, or disabled for exploratory viewing.",
            display_tab,
        )
        threshold_note.setObjectName("loreta_zscore_threshold_note")
        threshold_note.setWordWrap(True)
        display_layout.addWidget(threshold_note)
        display_layout.addStretch(1)
        tabs.addTab(display_tab, "Display")

        data_tab = QWidget(tabs)
        data_layout = QVBoxLayout(data_tab)
        data_layout.setContentsMargins(8, 8, 8, 8)
        data_layout.setSpacing(8)
        tabs.addTab(data_tab, "Data")

        data_note = QLabel(
            "Rebuilds average signed FPVS repetitions in the time domain and estimate EEG-only "
            "Hauk-informed L2-MNE surface spectra and independent eLORETA volume spectra on fsaverage. "
            "Both use the project's selected oddball harmonics and the exact-bin noise rule.",
            data_tab,
        )
        data_note.setObjectName("loreta_source_options_data_note")
        data_note.setWordWrap(True)
        data_layout.addWidget(data_note)

        orientation_label = QLabel("L2 source orientation", data_tab)
        orientation_label.setObjectName("loreta_l2_source_orientation_label")
        data_layout.addWidget(orientation_label)

        self.source_orientation_combo = QComboBox(data_tab)
        self.source_orientation_combo.setObjectName("loreta_l2_source_orientation_combo")
        self.source_orientation_combo.addItem(
            "Cortical normal (Toolbox default)",
            SOURCE_ORIENTATION_MODE_CORTICAL_NORMAL,
        )
        self.source_orientation_combo.addItem(
            "Legacy MNE pooled orientation (reproduce older maps)",
            SOURCE_ORIENTATION_MODE_LEGACY_MNE_PSD_POWER_NORM,
        )
        orientation_index = self.source_orientation_combo.findData(source_orientation_mode)
        self.source_orientation_combo.setCurrentIndex(max(0, orientation_index))
        self.source_orientation_combo.setToolTip(
            "Choose the orientation calculation for the next L2-MNE source-map rebuild."
        )
        self.source_orientation_combo.setEnabled(project_available and not export_busy)
        data_layout.addWidget(self.source_orientation_combo)

        orientation_note = QLabel(
            "This affects rebuilt L2-MNE cortical maps only. eLORETA volume maps always use "
            "the corrected vector norm.",
            data_tab,
        )
        orientation_note.setObjectName("loreta_l2_source_orientation_note")
        orientation_note.setWordWrap(True)
        data_layout.addWidget(orientation_note)

        self.include_flagged_check = QCheckBox("Include Stats QC flagged participants in source-map calculations", self)
        self.include_flagged_check.setObjectName("loreta_include_flagged_subjects_check")
        self.include_flagged_check.setChecked(bool(include_flagged_subjects))
        self.include_flagged_check.setToolTip(
            "Leave unchecked to exclude participants listed in Flagged Participants.xlsx."
        )
        data_layout.addWidget(self.include_flagged_check)

        if export_busy:
            availability_text = "A source-map rebuild is in progress."
        elif not project_available:
            availability_text = "Open a project to rebuild source maps."
        else:
            availability_text = ""
        availability_label = QLabel(availability_text, self)
        availability_label.setObjectName("loreta_source_options_availability_label")
        availability_label.setWordWrap(True)
        availability_label.setVisible(bool(availability_text))
        data_layout.addWidget(availability_label)

        self.rebuild_zscore_btn = make_action_button(
            "Cancel rebuild" if cancel_available else "Rebuild source maps", compact=True, parent=self
        )
        self.rebuild_zscore_btn.setObjectName("loreta_options_rebuild_zscore_btn")
        self.rebuild_zscore_btn.setToolTip(
            "Cancel at the next safe step; an output publication already in progress will finish."
            if cancel_available else
            "Build EEG-only fsaverage L2-MNE and eLORETA maps from signed time-domain derivatives."
        )
        self.rebuild_zscore_btn.clicked.connect(
            lambda: self._select_action(
                SOURCE_OPTIONS_ACTION_CANCEL_BUILD if cancel_available else SOURCE_OPTIONS_ACTION_REBUILD_ZSCORE
            )
        )
        data_layout.addWidget(self.rebuild_zscore_btn)

        self.load_source_payload_btn = make_action_button("Load source JSON", compact=True, parent=self)
        self.load_source_payload_btn.setObjectName("loreta_options_load_source_payload_btn")
        self.load_source_payload_btn.setToolTip("Load a prepared source payload JSON file.")
        self.load_source_payload_btn.clicked.connect(lambda: self._select_action(SOURCE_OPTIONS_ACTION_LOAD_PAYLOAD))
        data_layout.addWidget(self.load_source_payload_btn)

        self.load_source_manifest_btn = make_action_button("Load manifest", compact=True, parent=self)
        self.load_source_manifest_btn.setObjectName("loreta_options_load_source_manifest_btn")
        self.load_source_manifest_btn.setToolTip(
            "Load a prepared source condition manifest, including older amplitude-derived maps."
        )
        self.load_source_manifest_btn.clicked.connect(lambda: self._select_action(SOURCE_OPTIONS_ACTION_LOAD_MANIFEST))
        data_layout.addWidget(self.load_source_manifest_btn)
        data_layout.addStretch(1)

        rebuild_enabled = cancel_available or (project_available and not export_busy)
        self.rebuild_zscore_btn.setEnabled(rebuild_enabled)
        self._set_threshold_controls_value(zscore_display_threshold)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        self.root_layout.addWidget(buttons)

    def _select_action(self, action: str) -> None:
        self.selected_action = action
        self.accept()

    def _set_threshold_controls_value(self, threshold: float) -> None:
        self._syncing_threshold_controls = True
        try:
            value = max(0.0, float(threshold))
            self.zscore_threshold_spin.setValue(value)
            preset_index = self.zscore_threshold_combo.count() - 1
            for index in range(self.zscore_threshold_combo.count()):
                item_data = self.zscore_threshold_combo.itemData(index)
                if isinstance(item_data, float) and abs(item_data - value) < 0.005:
                    preset_index = index
                    break
            self.zscore_threshold_combo.setCurrentIndex(preset_index)
        finally:
            self._syncing_threshold_controls = False

    def _on_zscore_threshold_preset_changed(self, _index: int) -> None:
        if self._syncing_threshold_controls:
            return
        item_data = self.zscore_threshold_combo.currentData()
        if isinstance(item_data, float):
            self._syncing_threshold_controls = True
            try:
                self.zscore_threshold_spin.setValue(item_data)
            finally:
                self._syncing_threshold_controls = False

    def _on_zscore_threshold_spin_changed(self, value: float) -> None:
        if self._syncing_threshold_controls:
            return
        self._syncing_threshold_controls = True
        try:
            preset_index = self.zscore_threshold_combo.count() - 1
            for index in range(self.zscore_threshold_combo.count()):
                item_data = self.zscore_threshold_combo.itemData(index)
                if isinstance(item_data, float) and abs(item_data - float(value)) < 0.005:
                    preset_index = index
                    break
            self.zscore_threshold_combo.setCurrentIndex(preset_index)
        finally:
            self._syncing_threshold_controls = False


class ExportFiguresDialog(AppDialog):
    """Compact launcher for available LORETA figure exports."""

    def __init__(
        self,
        parent: QWidget,
        *,
        can_export_split_figures: bool,
        can_export_stacked_split_figures: bool,
        can_export_mri_slice_figures: bool,
    ) -> None:
        super().__init__("Export Figures", parent, size=SurfaceSize(width=420, height=260, min_width=380))
        self.selected_action: str | None = None

        self.split_figures_btn = make_action_button("Split hemispheres", compact=True, parent=self)
        self.split_figures_btn.setObjectName("loreta_export_figures_split_figures_btn")
        self.split_figures_btn.setEnabled(can_export_split_figures)
        self.split_figures_btn.setToolTip(
            "Export the current publication split-hemisphere view as 600 DPI PDF and PNG files."
            if can_export_split_figures
            else "Switch to Split Hemispheres with a loaded source map to export this figure."
        )
        self.split_figures_btn.clicked.connect(lambda: self._select_action(EXPORT_FIGURES_ACTION_SPLIT_FIGURES))
        self.root_layout.addWidget(self.split_figures_btn)

        self.stacked_split_figures_btn = make_action_button("Condition stack", compact=True, parent=self)
        self.stacked_split_figures_btn.setObjectName("loreta_export_figures_stacked_split_figures_btn")
        self.stacked_split_figures_btn.setEnabled(can_export_stacked_split_figures)
        self.stacked_split_figures_btn.setToolTip(
            "Choose two conditions and export them as 600 DPI PDF and PNG files."
            if can_export_stacked_split_figures
            else "Load at least two source-map conditions before exporting a condition stack."
        )
        self.stacked_split_figures_btn.clicked.connect(
            lambda: self._select_action(EXPORT_FIGURES_ACTION_STACKED_SPLIT_FIGURES)
        )
        self.root_layout.addWidget(self.stacked_split_figures_btn)

        self.mri_slice_figures_btn = make_action_button("MRI slices", compact=True, parent=self)
        self.mri_slice_figures_btn.setObjectName("loreta_export_figures_mri_slice_figures_btn")
        self.mri_slice_figures_btn.setEnabled(can_export_mri_slice_figures)
        self.mri_slice_figures_btn.setToolTip(
            "Export the current eLORETA volume map as orthogonal MRI slice PDF and PNG files."
            if can_export_mri_slice_figures
            else "Load an eLORETA volume source map before exporting an MRI slice figure."
        )
        self.mri_slice_figures_btn.clicked.connect(lambda: self._select_action(EXPORT_FIGURES_ACTION_MRI_SLICES))
        self.root_layout.addWidget(self.mri_slice_figures_btn)
        self.root_layout.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        self.root_layout.addWidget(buttons)

    def _select_action(self, action: str) -> None:
        self.selected_action = action
        self.accept()


class StackedSplitFigureExportDialog(AppDialog):
    """Modal for choosing the two conditions in a stacked split-hemisphere figure."""

    def __init__(
        self,
        parent: QWidget,
        *,
        condition_options: tuple[tuple[str, str], ...],
        current_condition_id: str,
    ) -> None:
        super().__init__("Export Stacked Split Figures", parent, size=SurfaceSize(width=420, height=220, min_width=380))
        self._condition_options = condition_options

        form = make_form_layout()
        self.top_condition_combo = QComboBox(self)
        self.top_condition_combo.setObjectName("loreta_stack_export_top_condition_combo")
        form.addRow("Top panel:", self.top_condition_combo)

        self.bottom_condition_combo = QComboBox(self)
        self.bottom_condition_combo.setObjectName("loreta_stack_export_bottom_condition_combo")
        form.addRow("Bottom panel:", self.bottom_condition_combo)
        self.root_layout.addLayout(form)

        for condition_id, label in condition_options:
            self.top_condition_combo.addItem(label, condition_id)
            self.bottom_condition_combo.addItem(label, condition_id)
        self._set_default_indices(current_condition_id)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.root_layout.addWidget(buttons)

    def selected_conditions(self) -> tuple[tuple[str, str], tuple[str, str]]:
        top_index = self.top_condition_combo.currentIndex()
        bottom_index = self.bottom_condition_combo.currentIndex()
        return self._condition_options[top_index], self._condition_options[bottom_index]

    def _set_default_indices(self, current_condition_id: str) -> None:
        top_index = self._find_condition_index("color response")
        bottom_index = self._find_condition_index("semantic response")
        current_index = self._find_condition_id_index(current_condition_id)
        if top_index < 0:
            top_index = current_index if current_index >= 0 else 0
        if bottom_index < 0 or bottom_index == top_index:
            bottom_index = 1 if len(self._condition_options) > 1 and top_index != 1 else 0
        self.top_condition_combo.setCurrentIndex(max(0, top_index))
        self.bottom_condition_combo.setCurrentIndex(max(0, bottom_index))

    def _find_condition_index(self, phrase: str) -> int:
        needle = phrase.lower()
        for index, (_condition_id, label) in enumerate(self._condition_options):
            if needle in label.lower():
                return index
        return -1

    def _find_condition_id_index(self, condition_id: str) -> int:
        for index, (candidate_id, _label) in enumerate(self._condition_options):
            if candidate_id == condition_id:
                return index
        return -1


class LoretaVisualizerWindow(QWidget):
    """Embedded workspace page for Phase 1 real-time brain rendering."""

    def __init__(
        self,
        parent: QWidget | None = None,
        project_root: str | None = None,
        *,
        embedded: bool = True,
    ) -> None:
        super().__init__(parent)
        surface_size = SurfaceSize(width=1120, height=780)
        if not embedded:
            surface_size = SurfaceSize(width=1120, height=780, min_width=980)
        configure_window_surface(self, title="LORETA Visualizer", size=surface_size)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._project = self._resolve_project()
        self._project_root = self._resolve_project_root(project_root)
        self.renderer: BrainRendererWidget | None = None
        self._comparison_renderer: BrainRendererWidget | None = None
        self._group_comparison_enabled = False
        self._group_comparison_candidates = None
        self._group_comparison_pair = None
        self._group_comparison_group_ids = None
        self._group_comparison_signature = None
        self._group_comparison_thread: QThread | None = None
        self._comparison_figure_thread: QThread | None = None
        self._comparison_figure_worker: ComparisonFigureExportWorker | None = None
        self._group_comparison_worker: GroupComparisonLoadWorker | None = None
        self._group_comparison_request_id = 0
        self._comparison_source_payloads: tuple[SourcePayload, ...] = ()
        self._comparison_display_payloads: tuple[SourcePayload, ...] = ()
        self._comparison_kind = "groups"
        self._comparison_view = "ab"
        self._descriptive_payloads: tuple[SourcePayload, ...] = ()
        self._descriptive_metadata: dict = {}
        self._descriptive_key = None
        self._descriptive_requested_key = None
        self._descriptive_failed_key = None
        self._comparison_has_framed = False
        self.mri_slice_view: MriSliceImageLabel | None = None
        self._fsaverage_dir: Path | None = None
        self._mri_anatomy_cache: MriAnatomyVolume | None = None
        self._mri_anatomy_cache_dir: Path | None = None
        self._mri_anatomy_error: str | None = None
        self._mri_slice_indices_cache: tuple[int, int, int] | None = None
        self._mri_slice_indices_cache_key: tuple[object, ...] | None = None
        self._mri_render_thread: QThread | None = None
        self._mri_render_worker: MriSliceRenderWorker | None = None
        self._mri_render_pending: dict[str, object] | None = None
        self._mri_render_request_id = 0
        self._mri_render_context_id = 0
        self._mri_render_context_payload: SourcePayload | None = None
        self._mri_render_reference_key: tuple[object, ...] | None = None
        self._mri_render_last_applied_id = 0
        self._mri_drag_active = False
        self._mri_drag_first_request_id = 0
        self._mri_preview_cache: MriSlicePreviewCache | None = None
        self._mri_preview_requested_settings: tuple[tuple[float, float], int] | None = None
        self._mri_preview_scalar_range: tuple[float, float] | None = None
        self._mri_preview_resize_timer = QTimer(self)
        self._mri_preview_resize_timer.setSingleShot(True)
        self._mri_preview_resize_timer.setInterval(MRI_SLICE_RESIZE_DEBOUNCE_MS)
        self._mri_preview_resize_timer.timeout.connect(self._render_mri_preview_after_resize)
        self._closing_requested = False
        self.status_banner: StatusBanner | None = None
        self._mesh_thread: QThread | None = None
        self._mesh_worker: FsaverageLoadWorker | None = None
        self._source_discovery_thread: QThread | None = None
        self._source_discovery_worker: ProjectSourceDiscoveryWorker | None = None
        self._source_discovery_request_id = 0
        self._source_discovery_pending: tuple | None = None
        self._source_build_warning: str | None = None
        self._source_export_thread: QThread | None = None
        self._source_export_worker: ProjectSourceMapExportWorker | None = None
        self._stats_ready_export_thread: QThread | None = None
        self._stats_ready_export_worker: ProjectStatsReadyExportWorker | None = None
        self._pending_source_map_rebuild: tuple[tuple[str, ...], bool] | None = None
        self._selected_condition_id = ""
        self._selected_summary_id = SOURCE_SUMMARY_RAW_MEAN
        self._selected_metric = METRIC_Z_SCORE
        self._all_manifest_entries: tuple[PreparedSourceManifestEntry, ...] = ()
        self._source_activation_payload: SourcePayload | None = None
        self._current_activation_payload: SourcePayload | None = None
        self._last_import_dir: Path | None = None
        self._manifest_method_groups: dict[str, _ManifestMethodGroup] = {}
        self._manifest_condition_groups: dict[str, _ManifestConditionGroup] = {}
        self._project_source_maps_loaded = False
        self._selected_source_method_id = SOURCE_METHOD_L2_MNE_SOURCE_PSD
        self._auto_project_zscore_attempted = False
        self._source_build_is_obsolete = False
        self._include_flagged_subjects = False
        self._l2_source_orientation_mode = SOURCE_ORIENTATION_MODE_CORTICAL_NORMAL
        self._zscore_display_threshold = DEFAULT_CORTICAL_PAINT_Z_THRESHOLD
        self._use_cluster_mask = True
        self._activation_visible = True
        self._transparent_spin_enabled = False
        self._volume_smooth_shell_enabled = False
        self._display_mode = DEFAULT_DISPLAY_MODE

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 2, 8, 8)
        root.setSpacing(8)

        self.mesh_status = StatusBanner(
            "Preparing fsaverage brain mesh...",
            self,
            variant="info",
        )
        root.addWidget(self.mesh_status, 0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        root.addLayout(body, 1)

        self.viewport = QWidget(self)
        self.viewport.setObjectName("loreta_visualizer_viewport")
        self.viewport.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.viewport_layout = QVBoxLayout(self.viewport)
        self.viewport_layout.setContentsMargins(0, 0, 0, 0)
        self.viewport_layout.setSpacing(0)
        self._source_build_progress = SourceBuildProgress(self.viewport)
        self._source_build_progress.cancel_requested.connect(self._cancel_source_map_build)
        self.viewport_layout.addWidget(self._source_build_progress, 0)
        body.addWidget(self.viewport, 1)

        body.addWidget(self._build_controls(), 0)
        self._initialize_renderer()
        if self.renderer is not None:
            self._start_fsaverage_load(allow_fetch=True)

    def _resolve_project(self) -> object | None:
        parent: QObject | None = self.parent()
        while parent is not None:
            project = _project_from_object(parent)
            if project is not None:
                return project
            parent = parent.parent()
        window = self.window()
        if window is not self:
            return _project_from_object(window)
        return None

    def _resolve_project_root(
        self,
        provided_root: str | os.PathLike[str] | None,
    ) -> Path | None:
        root = _coerce_existing_project_root(provided_root)
        if root is not None:
            return root
        root = _project_root_from_object(self._project)
        if root is not None:
            return root
        widget_root = _project_root_from_object(self.window())
        if widget_root is not None:
            return widget_root
        parent_root = _project_root_from_object(self.parent())
        if parent_root is not None:
            return parent_root
        env_root = os.environ.get("FPVS_PROJECT_ROOT")
        root = _coerce_existing_project_root(env_root)
        if root is not None:
            return root
        parent: QObject | None = self.parent()
        while parent is not None:
            root = _project_root_from_object(parent)
            if root is not None:
                return root
            parent = parent.parent()
        return None

    def _refresh_project_root(self) -> Path | None:
        project = self._resolve_project()
        if project is not None:
            self._project = project
        root = self._resolve_project_root(None)
        if root is None:
            root = _coerce_existing_project_root(self._project_root)
        self._project_root = root
        return root

    def _build_controls(self) -> SectionCard:
        controls = SectionCard("Source Map", self, object_name="loreta_view_controls")
        controls.setFixedWidth(312)
        controls.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        controls.header.setVisible(False)
        controls.shell_layout.setSpacing(0)
        controls.content_layout.setSpacing(4)

        def add_control_section() -> tuple[QWidget, QVBoxLayout]:
            if controls.content_layout.count() > 0:
                controls.content_layout.addSpacing(8)
            return controls, controls.content_layout

        def make_field_label(text: str, parent: QWidget) -> QLabel:
            label = QLabel(text, parent)
            label.setProperty("caption", True)
            label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            return label

        def add_slider_row(target_layout: QVBoxLayout, label: QLabel, slider: QSlider, value_label: QLabel) -> None:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            row.addWidget(label, 0)
            row.addWidget(slider, 1)
            row.addWidget(value_label, 0)
            target_layout.addLayout(row)

        selection_section, selection_layout = add_control_section()
        selection_form = make_form_layout()
        selection_form.setHorizontalSpacing(8)
        selection_form.setVerticalSpacing(4)
        selection_layout.addLayout(selection_form)

        source_method_label = make_field_label("Method", selection_section)

        self.source_method_combo = QComboBox(selection_section)
        self.source_method_combo.setObjectName("loreta_source_method_combo")
        source_method_label.setBuddy(self.source_method_combo)
        self.source_method_combo.currentIndexChanged.connect(self._on_source_method_changed)
        selection_form.addRow(source_method_label, self.source_method_combo)

        self.metric_combo = QComboBox(selection_section)
        self.metric_combo.setObjectName("loreta_source_metric_combo")
        self.metric_combo.setAccessibleName("Source metric")
        self.metric_combo.setToolTip("Z-score or estimated amplitude above the neighboring-frequency background.")
        self.metric_combo.addItem(METRIC_LABELS[METRIC_Z_SCORE], METRIC_Z_SCORE)
        self.metric_combo.currentIndexChanged.connect(self._on_metric_changed)
        metric_label = make_field_label("Metric", selection_section)
        metric_label.setBuddy(self.metric_combo)
        selection_form.addRow(metric_label, self.metric_combo)

        condition_label = make_field_label("Condition", selection_section)

        self.condition_combo = QComboBox(selection_section)
        self.condition_combo.setObjectName("loreta_condition_combo")
        condition_label.setBuddy(self.condition_combo)
        self.condition_combo.setPlaceholderText("No maps loaded")
        self.condition_combo.currentIndexChanged.connect(self._on_condition_changed)
        selection_form.addRow(condition_label)
        selection_form.addRow(self.condition_combo)

        summary_label = make_field_label("Summary", selection_section)

        self.summary_combo = QComboBox(selection_section)
        self.summary_combo.setObjectName("loreta_source_summary_combo")
        summary_label.setBuddy(self.summary_combo)
        self.summary_combo.currentIndexChanged.connect(self._on_summary_changed)
        selection_form.addRow(summary_label, self.summary_combo)

        display_mode_label = make_field_label("Display", selection_section)

        self.display_mode_combo = QComboBox(selection_section)
        self.display_mode_combo.setObjectName("loreta_display_mode_combo")
        display_mode_label.setBuddy(self.display_mode_combo)
        for label, mode in DISPLAY_MODE_OPTIONS:
            self.display_mode_combo.addItem(label, mode)
        self.display_mode_combo.currentIndexChanged.connect(self._on_display_mode_changed)
        selection_form.addRow(display_mode_label)
        selection_form.addRow(self.display_mode_combo)
        self._set_display_mode_combo_data(self._display_mode)

        for combo in (self.source_method_combo, self.metric_combo, self.condition_combo, self.summary_combo,
                      self.display_mode_combo):
            combo.setMinimumContentsLength(8)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for combo in (self.source_method_combo, self.condition_combo, self.summary_combo):
            combo.currentTextChanged.connect(combo.setToolTip)

        self.compare_groups_check = QCheckBox("Compare", selection_section)
        self.compare_groups_check.setObjectName("loreta_compare_groups_check")
        self.compare_groups_check.setToolTip(
            "Compare the same condition and summary across two canonical groups, with linked cameras and one color scale."
        )
        self.compare_groups_check.toggled.connect(self._set_group_comparison_enabled)
        compare_row = QHBoxLayout()
        compare_row.addWidget(self.compare_groups_check)
        self.comparison_kind_combo = QComboBox(selection_section)
        self.comparison_kind_combo.setObjectName("loreta_comparison_kind_combo")
        self.comparison_kind_combo.setAccessibleName("Comparison type")
        self.comparison_kind_combo.addItem("Groups", "groups")
        self.comparison_kind_combo.addItem("Conditions", "conditions")
        self.comparison_kind_combo.currentIndexChanged.connect(self._on_comparison_kind_changed)
        compare_row.addWidget(self.comparison_kind_combo, 1)
        selection_layout.addLayout(compare_row)
        self.comparison_target_combo = QComboBox(selection_section)
        self.comparison_target_combo.setObjectName("loreta_comparison_target_combo")
        self.comparison_target_combo.setAccessibleName("Comparison B")
        self.comparison_target_combo.setToolTip("B operand. The selected source map above is A.")
        self.comparison_target_combo.currentIndexChanged.connect(self._on_comparison_target_changed)
        selection_layout.addWidget(self.comparison_target_combo)
        self.comparison_view_combo = QComboBox(selection_section)
        self.comparison_view_combo.setObjectName("loreta_comparison_view_combo")
        self.comparison_view_combo.setAccessibleName("Comparison view")
        self.comparison_view_combo.addItem("A and B — shared scale", "ab")
        self.comparison_view_combo.addItem("Difference — A − B", "difference")
        self.comparison_view_combo.currentIndexChanged.connect(self._on_comparison_view_changed)
        selection_layout.addWidget(self.comparison_view_combo)
        self.comparison_target_combo.setVisible(False)
        self.comparison_view_combo.setVisible(False)

        self.cluster_mask_check = QCheckBox("Use group-level mask", selection_section)
        self.cluster_mask_check.setObjectName("loreta_toolbar_use_cluster_mask_check")
        self.cluster_mask_check.setChecked(self._use_cluster_mask)
        self.cluster_mask_check.setToolTip(
            "Show only source points retained by the group-level cluster permutation mask when one is available."
        )
        self.cluster_mask_check.toggled.connect(self._set_cluster_mask_enabled)
        selection_layout.addWidget(self.cluster_mask_check)

        color_section, color_layout = add_control_section()

        self.activation_scale_combo = QComboBox(color_section)
        self.activation_scale_combo.setObjectName("loreta_activation_scale_combo")
        self.activation_scale_combo.setAccessibleName("Source color scale")
        self.activation_scale_combo.addItem("Scale: current map", SCALE_CURRENT)
        self.activation_scale_combo.addItem("Scale: all conditions", SCALE_SHARED)
        self.activation_scale_combo.addItem("Scale: fixed limits", SCALE_FIXED)
        self.activation_scale_combo.setToolTip("Color limits for this method and summary; exports use the same scale.")
        self.activation_scale_combo.currentIndexChanged.connect(self._on_activation_scale_changed)
        color_layout.addWidget(self.activation_scale_combo)

        scale_row = QHBoxLayout()
        scale_row.setContentsMargins(0, 0, 0, 0)
        scale_row.setSpacing(6)
        self.activation_scale_min_label = QLabel("", color_section)
        self.activation_scale_min_label.setObjectName("loreta_activation_scale_min_label")
        self.activation_scale_min_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.activation_color_ramp = QLabel("", color_section)
        self.activation_color_ramp.setObjectName("loreta_activation_color_ramp")
        self.activation_color_ramp.setFixedHeight(12)
        self.activation_color_ramp.setMinimumWidth(72)
        self.activation_color_ramp.setStyleSheet(_activation_color_ramp_stylesheet())
        self.activation_scale_max_label = QLabel("", color_section)
        self.activation_scale_max_label.setObjectName("loreta_activation_scale_max_label")
        self.activation_scale_max_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        scale_row.addWidget(self.activation_scale_min_label, 0)
        scale_row.addWidget(self.activation_color_ramp, 1)
        scale_row.addWidget(self.activation_scale_max_label, 0)
        color_layout.addLayout(scale_row)

        self.activation_range_controls = QWidget(color_section)
        self.activation_range_controls.setObjectName("loreta_fixed_color_limits")
        range_layout = QVBoxLayout(self.activation_range_controls)
        range_layout.setContentsMargins(0, 0, 0, 0)
        range_layout.setSpacing(4)
        range_label = make_field_label("Color range", self.activation_range_controls)
        range_layout.addWidget(range_label)

        range_row = QHBoxLayout()
        range_row.setContentsMargins(0, 0, 0, 0)
        range_row.setSpacing(6)
        self.activation_min_spin = ScientificDoubleSpinBox(color_section)
        self.activation_min_spin.setObjectName("loreta_activation_min_spin")
        self.activation_min_spin.setAccessibleName("Minimum source color value")
        self.activation_min_spin.setRange(-1_000_000.0, 1_000_000.0)
        self.activation_min_spin.setValue(DEFAULT_SCALAR_MIN)
        self.activation_min_spin.valueChanged.connect(self._on_activation_range_changed)
        self.activation_max_spin = ScientificDoubleSpinBox(color_section)
        self.activation_max_spin.setObjectName("loreta_activation_max_spin")
        self.activation_max_spin.setAccessibleName("Maximum source color value")
        self.activation_max_spin.setRange(-1_000_000.0, 1_000_000.0)
        self.activation_max_spin.setValue(DEFAULT_SCALAR_MAX)
        self.activation_max_spin.valueChanged.connect(self._on_activation_range_changed)
        range_label.setBuddy(self.activation_min_spin)
        range_row.addWidget(self.activation_min_spin)
        range_row.addWidget(make_field_label("to", color_section), 0)
        range_row.addWidget(self.activation_max_spin)
        range_layout.addLayout(range_row)
        color_layout.addWidget(self.activation_range_controls)

        view_section, view_layout = add_control_section()

        self.opacity_label = make_field_label("Brain opacity", view_section)

        self.transparency_value_label = make_field_label("", view_section)
        self.transparency_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.transparency_slider = QSlider(Qt.Horizontal, view_section)
        self.transparency_slider.setObjectName("loreta_transparency_slider")
        self.opacity_label.setBuddy(self.transparency_slider)
        self.transparency_slider.setRange(5, 100)
        self.transparency_slider.setValue(DEFAULT_OPACITY_PERCENT)
        self.transparency_slider.valueChanged.connect(self._on_transparency_changed)
        add_slider_row(view_layout, self.opacity_label, self.transparency_slider, self.transparency_value_label)

        self.activation_opacity_label = make_field_label("Source opacity", view_section)

        self.activation_opacity_value_label = make_field_label("", view_section)
        self.activation_opacity_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.activation_opacity_slider = QSlider(Qt.Horizontal, view_section)
        self.activation_opacity_slider.setObjectName("loreta_activation_opacity_slider")
        self.activation_opacity_label.setBuddy(self.activation_opacity_slider)
        self.activation_opacity_slider.setRange(0, 100)
        self.activation_opacity_slider.setValue(DEFAULT_ACTIVATION_OPACITY_PERCENT)
        self.activation_opacity_slider.valueChanged.connect(self._on_activation_opacity_changed)
        add_slider_row(view_layout, self.activation_opacity_label, self.activation_opacity_slider, self.activation_opacity_value_label)

        self.split_rotation_label = make_field_label("Hemisphere rotation", view_section)
        view_layout.addWidget(self.split_rotation_label)
        split_rotation_layout = QHBoxLayout()
        split_rotation_layout.setSpacing(12)

        self.left_split_rotation_row = QWidget(view_section)
        left_split_rotation_layout = QHBoxLayout(self.left_split_rotation_row)
        left_split_rotation_layout.setContentsMargins(0, 0, 0, 0)
        left_split_rotation_layout.setSpacing(6)
        left_split_rotation_layout.addWidget(QLabel("Left", self.left_split_rotation_row), 1)
        self.left_split_rotate_minus_btn = make_action_button("-", compact=True, parent=self.left_split_rotation_row)
        self.left_split_rotate_minus_btn.setObjectName("loreta_left_split_rotate_minus_btn")
        self.left_split_rotate_minus_btn.setAccessibleName("Rotate left hemisphere counterclockwise")
        self.left_split_rotate_minus_btn.setToolTip("Rotate left hemisphere counterclockwise")
        self.left_split_rotate_minus_btn.clicked.connect(
            lambda: self._rotate_split_hemisphere("left", -SPLIT_HEMISPHERE_ROTATION_STEP_DEGREES)
        )
        self.left_split_rotate_plus_btn = make_action_button("+", compact=True, parent=self.left_split_rotation_row)
        self.left_split_rotate_plus_btn.setObjectName("loreta_left_split_rotate_plus_btn")
        self.left_split_rotate_plus_btn.setAccessibleName("Rotate left hemisphere clockwise")
        self.left_split_rotate_plus_btn.setToolTip("Rotate left hemisphere clockwise")
        self.left_split_rotate_plus_btn.clicked.connect(
            lambda: self._rotate_split_hemisphere("left", SPLIT_HEMISPHERE_ROTATION_STEP_DEGREES)
        )
        left_split_rotation_layout.addWidget(self.left_split_rotate_minus_btn, 0)
        left_split_rotation_layout.addWidget(self.left_split_rotate_plus_btn, 0)
        split_rotation_layout.addWidget(self.left_split_rotation_row, 1)

        self.right_split_rotation_row = QWidget(view_section)
        right_split_rotation_layout = QHBoxLayout(self.right_split_rotation_row)
        right_split_rotation_layout.setContentsMargins(0, 0, 0, 0)
        right_split_rotation_layout.setSpacing(6)
        right_split_rotation_layout.addWidget(QLabel("Right", self.right_split_rotation_row), 1)
        self.right_split_rotate_minus_btn = make_action_button("-", compact=True, parent=self.right_split_rotation_row)
        self.right_split_rotate_minus_btn.setObjectName("loreta_right_split_rotate_minus_btn")
        self.right_split_rotate_minus_btn.setAccessibleName("Rotate right hemisphere counterclockwise")
        self.right_split_rotate_minus_btn.setToolTip("Rotate right hemisphere counterclockwise")
        self.right_split_rotate_minus_btn.clicked.connect(
            lambda: self._rotate_split_hemisphere("right", -SPLIT_HEMISPHERE_ROTATION_STEP_DEGREES)
        )
        self.right_split_rotate_plus_btn = make_action_button("+", compact=True, parent=self.right_split_rotation_row)
        self.right_split_rotate_plus_btn.setObjectName("loreta_right_split_rotate_plus_btn")
        self.right_split_rotate_plus_btn.setAccessibleName("Rotate right hemisphere clockwise")
        self.right_split_rotate_plus_btn.setToolTip("Rotate right hemisphere clockwise")
        self.right_split_rotate_plus_btn.clicked.connect(
            lambda: self._rotate_split_hemisphere("right", SPLIT_HEMISPHERE_ROTATION_STEP_DEGREES)
        )
        right_split_rotation_layout.addWidget(self.right_split_rotate_minus_btn, 0)
        right_split_rotation_layout.addWidget(self.right_split_rotate_plus_btn, 0)
        split_rotation_layout.addWidget(self.right_split_rotation_row, 1)
        view_layout.addLayout(split_rotation_layout)

        self.reset_camera_btn = make_action_button("Reset view", compact=True, parent=view_section)
        self.reset_camera_btn.setObjectName("loreta_reset_camera_btn")
        self.reset_camera_btn.setToolTip("Reset view")
        self.reset_camera_btn.clicked.connect(self._reset_camera)

        actions_section, actions_layout = add_control_section()

        self.export_figures_btn = make_action_button(
            "Export Figures...",
            variant="primary",
            compact=True,
            parent=actions_section,
        )
        self.export_figures_btn.setObjectName("loreta_export_figures_btn")
        self.export_figures_btn.setToolTip("Open figure export actions.")
        self.export_figures_btn.clicked.connect(self._open_export_figures)
        actions_layout.addWidget(self.export_figures_btn)

        self.source_options_btn = make_action_button("Options...", compact=True, parent=actions_section)
        self.source_options_btn.setObjectName("loreta_source_options_btn")
        self.source_options_btn.setToolTip("Open display, source-map rebuild, import, and participant QC options.")
        self.source_options_btn.clicked.connect(self._open_source_map_options)

        options_row = QHBoxLayout()
        options_row.setContentsMargins(0, 0, 0, 0)
        options_row.setSpacing(6)
        options_row.addWidget(self.reset_camera_btn)
        options_row.addWidget(self.source_options_btn, 1)

        self.loreta_method_info_btn = make_info_button(
            parent=actions_section,
            tooltip="About LORETA source maps",
            object_name="loreta_method_info_btn",
        )
        self.loreta_method_info_btn.clicked.connect(self._open_loreta_method_info)
        options_row.addWidget(self.loreta_method_info_btn, 0)
        actions_layout.addLayout(options_row)
        controls.content_layout.addStretch(1)

        self._update_transparency_label(DEFAULT_OPACITY_PERCENT)
        self._update_activation_opacity_label(DEFAULT_ACTIVATION_OPACITY_PERCENT)
        self._sync_activation_range_enabled()
        self._sync_activation_render_mode_controls()
        self._update_activation_scale_readout(DEFAULT_SCALAR_MIN, DEFAULT_SCALAR_MAX)
        return controls

    def _open_loreta_method_info(self) -> None:
        show_tool_info(self, LORETA_METHOD_INFO)

    def _initialize_renderer(self) -> None:
        try:
            self.renderer = BrainRendererWidget(
                self.viewport,
                initial_opacity=DEFAULT_OPACITY_PERCENT / 100.0,
            )
        except RenderBackendError as exc:
            self.renderer = None
            self.status_banner = StatusBanner(
                f"3D rendering is unavailable: {exc}",
                self.viewport,
                variant="error",
            )
            self.viewport_layout.addWidget(self.status_banner)
            self._set_controls_enabled(False)
            return

        self.brain_views = QWidget(self.viewport)
        self.brain_views_layout = QHBoxLayout(self.brain_views)
        self.brain_views_layout.setContentsMargins(0, 0, 0, 0)
        self.brain_views_layout.setSpacing(6)
        self.primary_brain_panel = QWidget(self.brain_views)
        primary_layout = QVBoxLayout(self.primary_brain_panel)
        primary_layout.setContentsMargins(0, 0, 0, 0)
        primary_layout.setSpacing(3)
        self.primary_group_label = QLabel(self.primary_brain_panel)
        self.primary_group_label.setObjectName("loreta_compare_left_label")
        self.primary_group_label.setAlignment(Qt.AlignCenter)
        self.primary_group_label.setWordWrap(True)
        self.primary_group_label.setVisible(False)
        primary_layout.addWidget(self.primary_group_label)
        primary_layout.addWidget(self.renderer, 1)
        self.brain_views_layout.addWidget(self.primary_brain_panel, 1)
        self.viewport_layout.addWidget(self.brain_views, 1)
        self.mri_slice_view = MriSliceImageLabel(self.viewport)
        self.mri_slice_view.slice_indices_requested.connect(self._on_mri_slice_indices_requested)
        self.mri_slice_view.drag_active_changed.connect(self._on_mri_drag_active_changed)
        self.mri_slice_view.reset_requested.connect(self._reset_mri_slice_navigation)
        self.mri_slice_view.viewport_resized.connect(self._schedule_mri_preview_resize)
        self.mri_slice_view.setVisible(False)
        self.viewport_layout.addWidget(self.mri_slice_view, 1)
        self.renderer.set_display_mode(self._display_mode)
        self.renderer.set_cortical_paint_cluster_mask_enabled(self._use_cluster_mask)
        self.renderer.set_transparent_spin_enabled(self._transparent_spin_enabled)
        self._sync_viewport_display_widget()
        self._set_controls_enabled(True)
        self._clear_activation_payload()

    def _sync_viewport_display_widget(self) -> None:
        renderer = self.renderer
        mri_view = self.mri_slice_view
        mri_mode = self._display_mode == DISPLAY_MODE_MRI_SLICES
        if not mri_mode:
            self._mri_preview_resize_timer.stop()
        if renderer is not None:
            renderer.setVisible(not mri_mode)
        if hasattr(self, "brain_views"):
            self.brain_views.setVisible(not mri_mode)
        if mri_view is not None:
            mri_view.setVisible(mri_mode)

    def _set_controls_enabled(self, enabled: bool) -> None:
        opacity_enabled = enabled and not self._activation_uses_opaque_cortical_mode()
        self.transparency_slider.setEnabled(opacity_enabled)
        self.activation_opacity_slider.setEnabled(opacity_enabled)
        self.activation_scale_combo.setEnabled(enabled)
        self._sync_activation_range_enabled()
        self._sync_source_map_selectors_enabled()
        self.display_mode_combo.setEnabled(enabled)
        self.reset_camera_btn.setEnabled(enabled)
        self.source_options_btn.setEnabled(enabled)
        self._sync_activation_render_mode_controls()
        self._sync_cluster_mask_control()
        self._sync_project_source_button()

    def _sync_project_source_button(self) -> None:
        if hasattr(self, "source_options_btn"):
            self.source_options_btn.setEnabled(self.renderer is not None)
            if self._stats_ready_export_thread is not None:
                self.source_options_btn.setToolTip(
                    "The LORETA summary report is being generated. Rebuild actions are paused."
                )
            elif self._source_export_thread is not None:
                self.source_options_btn.setToolTip(
                    "A source-map rebuild is running. Options remain available, but rebuild actions are paused."
                )
            else:
                self.source_options_btn.setToolTip("Open display, source-map rebuild, import, and participant QC options.")

    def _sync_source_map_selectors_enabled(self) -> None:
        if (
            not hasattr(self, "source_method_combo")
            or not hasattr(self, "condition_combo")
            or not hasattr(self, "summary_combo")
        ):
            return
        for combo in (self.source_method_combo, self.condition_combo, self.summary_combo):
            combo.setToolTip(combo.currentText())
        self._sync_figure_export_button()
        has_conditions = bool(self._manifest_condition_groups)
        renderer_available = self.renderer is not None
        self.source_method_combo.setEnabled(
            renderer_available and bool(self._manifest_method_groups) and self.source_method_combo.count() > 1
        )
        self.condition_combo.setEnabled(renderer_available and has_conditions)
        self.summary_combo.setEnabled(renderer_available and has_conditions and self.summary_combo.count() > 1)
        if hasattr(self, "metric_combo"):
            self.metric_combo.setEnabled(renderer_available and bool(self._all_manifest_entries))
        if hasattr(self, "comparison_kind_combo"):
            active = bool(self._group_comparison_enabled)
            self.comparison_kind_combo.setEnabled(renderer_available and has_conditions)
            self.comparison_target_combo.setVisible(active)
            self.comparison_view_combo.setVisible(active)
            self.comparison_target_combo.setEnabled(active and self.comparison_target_combo.count() > 0)
            self.comparison_view_combo.setEnabled(active)
        if hasattr(self, "compare_groups_check"):
            difference = getattr(self, "_comparison_view", "ab") == "difference"
            available = renderer_available and has_conditions and (self._display_mode != DISPLAY_MODE_MRI_SLICES or difference)
            self.compare_groups_check.setEnabled(available)
            if self._display_mode == DISPLAY_MODE_MRI_SLICES and not difference:
                self.compare_groups_check.setToolTip("Group comparison is available in the 3D views. Choose 3D volume overlay.")
            elif self._descriptive_comparison_required():
                self.compare_groups_check.setToolTip(
                    "Compare groups or paired conditions descriptively. A/B share a color scale; "
                    "A − B has its own symmetric scale. No significance mask is applied."
                )
            else:
                self.compare_groups_check.setToolTip(
                    "Compare two canonical groups with linked cameras and one color scale. "
                    "Each mask is within-group; this is not a between-group statistical test."
                )

    def _set_group_comparison_enabled(self, enabled: bool) -> None:
        if enabled and self._display_mode == DISPLAY_MODE_MRI_SLICES and getattr(self, "_comparison_view", "ab") != "difference":
            enabled = False
        self._group_comparison_enabled = bool(enabled)
        self._group_comparison_request_id += 1
        previous = self.compare_groups_check.blockSignals(True)
        self.compare_groups_check.setChecked(bool(enabled))
        self.compare_groups_check.blockSignals(previous)
        self.activation_scale_combo.setItemText(0, "Scale: both groups" if enabled else "Scale: current map")
        if self.renderer is not None:
            self.renderer.set_transparent_spin_enabled(False if enabled else self._transparent_spin_enabled)
        if not enabled:
            self.activation_scale_combo.setItemText(self.activation_scale_combo.findData(SCALE_SHARED), "Scale: all conditions")
            self._release_group_comparison_renderer()
            self._group_comparison_pair = None
            self._comparison_source_payloads = ()
            self._comparison_display_payloads = ()
            self._populate_condition_combo_for_selected_method(preferred_condition=self._selected_condition_id)
            self._sync_summary_combo_for_selected_condition(preferred_summary=self._selected_summary_id)
        else:
            self._sync_comparison_targets()
        self._sync_source_map_selectors_enabled()
        self._refresh_current_activation()

    def _release_group_comparison_renderer(self) -> None:
        comparison, self._comparison_renderer = self._comparison_renderer, None
        if comparison is not None:
            comparison.shutdown()
            self.brain_views_layout.removeWidget(self.comparison_brain_panel)
            self.comparison_brain_panel.deleteLater()
        if hasattr(self, "primary_group_label"):
            self.primary_group_label.setVisible(False)

    def _invalidate_group_comparison(self) -> None:
        self._group_comparison_request_id += 1
        self._group_comparison_candidates = None
        self._group_comparison_signature = None
        self._group_comparison_pair = None
        self._comparison_source_payloads = ()
        self._comparison_display_payloads = ()
        self._descriptive_payloads = ()
        self._descriptive_key = None
        self._descriptive_requested_key = None
        self._descriptive_failed_key = None
        self._comparison_has_framed = False
        self._release_group_comparison_renderer()

    def _descriptive_comparison_required(self) -> bool:
        entry = self._selected_manifest_entry()
        return bool(
            getattr(self, "_comparison_kind", "groups") == "conditions"
            or getattr(self, "_comparison_view", "ab") == "difference"
            or (entry is not None and entry.metadata.get("descriptive_comparison_available") is True)
        )

    def _comparison_left_entry(self) -> PreparedSourceManifestEntry | None:
        group = self._manifest_condition_groups.get(self._selected_condition_id)
        return group.entries_by_summary.get(self._selected_summary_id) if group is not None else None

    def _sync_comparison_targets(self) -> None:
        if not hasattr(self, "comparison_target_combo"):
            return
        combo = self.comparison_target_combo
        selected = combo.currentData()
        previous = combo.blockSignals(True)
        self._comparison_target_error = None
        try:
            combo.clear()
            left = self._comparison_left_entry()
            if left is None:
                return
            targets = comparison_targets(self._comparison_manifest_entries(), left, kind=self._comparison_kind)
            for entry in targets:
                combo.addItem(f"B: {operand_label(entry, kind=self._comparison_kind)}", entry.condition_id)
            index = combo.findData(selected)
            if index >= 0:
                combo.setCurrentIndex(index)
            if not targets:
                combo.setPlaceholderText("No compatible comparison B")
        except ValueError as exc:
            self._comparison_target_error = str(exc)
            combo.clear()
            combo.setPlaceholderText("Comparison metadata invalid")
        finally:
            combo.blockSignals(previous)

    def _on_comparison_kind_changed(self, _index: int) -> None:
        self._comparison_kind = self.comparison_kind_combo.currentData()
        self._invalidate_group_comparison()
        self._populate_condition_combo_for_selected_method(preferred_condition=self._selected_condition_id)
        self._sync_summary_combo_for_selected_condition(preferred_summary=self._selected_summary_id)
        self._sync_comparison_targets()
        self._refresh_current_activation()

    def _on_comparison_target_changed(self, _index: int) -> None:
        self._invalidate_group_comparison()
        self._refresh_current_activation()

    def _on_comparison_view_changed(self, _index: int) -> None:
        ranges = getattr(self, "_comparison_manual_ranges", {})
        ranges[self._comparison_view] = (self.activation_min_spin.value(), self.activation_max_spin.value())
        self._comparison_manual_ranges = ranges
        self._comparison_view = self.comparison_view_combo.currentData()
        initial_range = (-1., 1.)
        if len(self._descriptive_payloads) == 3:
            sources = self._descriptive_payloads[2:] if self._comparison_view == "difference" else self._descriptive_payloads[:2]
            initial_range = resolve_scalar_limits(np.concatenate([source.values for source in sources]), auto_scale=True, signed=True)
        for spin, value in zip((self.activation_min_spin, self.activation_max_spin), ranges.get(self._comparison_view, initial_range)):
            previous = spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(previous)
        if self._comparison_view == "ab" and self._display_mode == DISPLAY_MODE_MRI_SLICES:
            self._display_mode = DISPLAY_MODE_TRANSPARENT_MESH
        self._comparison_display_payloads = ()
        self._refresh_current_activation()

    def _refresh_descriptive_comparison(self) -> None:
        try:
            left = self._comparison_left_entry()
            if left is None:
                raise ValueError("Select a source map for A.")
            self._sync_comparison_targets()
            if self._comparison_target_error:
                raise ValueError(self._comparison_target_error)
            target_id = self.comparison_target_combo.currentData()
            right = next((entry for entry in self._comparison_manifest_entries() if entry.condition_id == target_id), None)
            if right is None:
                raise ValueError("No comparison B is available for this method, metric and summary.")
            specification = comparison_request(left, right, kind=self._comparison_kind)
            key = (specification, comparison_bundle_signature(specification.manifest_path), _comparison_file_signature((left, right)))
            changed_request = self._descriptive_requested_key != key
            if changed_request:
                self._group_comparison_request_id += 1
                self._descriptive_requested_key = key
            if self._descriptive_key == key and self._descriptive_payloads:
                self._render_descriptive_comparison()
                return
            if self._descriptive_failed_key == key:
                return
            if changed_request:
                self._release_group_comparison_renderer()
                self._comparison_source_payloads = ()
                self._comparison_display_payloads = ()
                self.export_figures_btn.setEnabled(False)
                self._clear_activation_payload()
            if self._group_comparison_thread is not None:
                return
            request = {
                "id": self._group_comparison_request_id, "key": key, "specification": specification,
                "display_transform": self.renderer.mesh_display_transform(),
                "labels": (operand_label(left, kind=self._comparison_kind), operand_label(right, kind=self._comparison_kind)),
            }
            thread = QThread(self)
            worker = DescriptiveComparisonWorker(request)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.loaded.connect(self._on_descriptive_comparison_loaded)
            worker.failed.connect(self._on_descriptive_comparison_failed)
            worker.finished.connect(thread.quit)
            worker.finished.connect(worker.deleteLater)
            thread.finished.connect(thread.deleteLater)
            thread.finished.connect(self._group_comparison_load_finished)
            self._group_comparison_thread = thread
            self._group_comparison_worker = worker
            self._set_source_export_status("Preparing descriptive comparison…", variant="info")
            thread.start()
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._group_comparison_request_id += 1
            self._descriptive_requested_key = None
            self._comparison_source_payloads = ()
            self._comparison_display_payloads = ()
            self.export_figures_btn.setEnabled(False)
            self._release_group_comparison_renderer()
            self._clear_activation_payload()
            self._set_source_export_status(f"Comparison unavailable: {exc}", variant="warning")

    @Slot(object)
    def _on_descriptive_comparison_loaded(self, result: object) -> None:
        request, payloads, metadata = result
        if (self._closing_requested or not self._group_comparison_enabled
                or request["id"] != self._group_comparison_request_id
                or request["key"] != self._descriptive_requested_key):
            return
        self._descriptive_key = request["key"]
        self._descriptive_payloads = payloads
        self._descriptive_metadata = dict(metadata)
        self._descriptive_labels = request["labels"]
        self._render_descriptive_comparison()

    @Slot(int, str)
    def _on_descriptive_comparison_failed(self, request_id: int, message: str) -> None:
        if (self._closing_requested or not self._group_comparison_enabled
                or request_id != self._group_comparison_request_id):
            return
        self._descriptive_failed_key = self._descriptive_requested_key
        self._descriptive_payloads = ()
        self._clear_activation_payload()
        self._set_source_export_status(f"Comparison unavailable: {message}", variant="warning")

    def _render_descriptive_comparison(self) -> None:
        if len(self._descriptive_payloads) != 3:
            return
        left, right, difference = self._descriptive_payloads
        labels = self._descriptive_labels
        paired = self._comparison_kind == "conditions"
        omitted_left = self._descriptive_metadata.get("left_omitted_participant_ids", [])
        omitted_right = self._descriptive_metadata.get("right_omitted_participant_ids", [])
        omission = f" · unmatched A/B: {len(omitted_left)} / {len(omitted_right)}" if paired and (omitted_left or omitted_right) else ""
        omission_details = (
            f"A participants omitted: {', '.join(omitted_left) or 'none'}\n"
            f"B participants omitted: {', '.join(omitted_right) or 'none'}"
        ) if paired else "Independent participant groups."
        self.activation_scale_combo.setItemText(0, "Scale: difference" if self._comparison_view == "difference" else "Scale: A and B")
        shared_index = self.activation_scale_combo.findData(SCALE_SHARED)
        self.activation_scale_combo.setItemText(shared_index, "Scale: comparison" if self._group_comparison_enabled else "Scale: all conditions")
        if self._comparison_view == "difference":
            self._release_group_comparison_renderer()
            self._comparison_source_payloads = (difference,)
            self._comparison_display_payloads = (difference,)
            self._set_activation_payload(difference, comparison_payload=True)
            n_left, n_right = (payload.metadata.get("participant_count", "?") for payload in (left, right))
            cohort = f"paired n = {n_left}" if paired else f"n = {n_left} / {n_right}"
            self.primary_group_label.setText(f"A − B: {labels[0]} − {labels[1]} · {cohort}{omission}")
            self.primary_group_label.setVisible(True)
            self._set_source_export_status("Descriptive difference · no significance mask", variant="info")
        else:
            panels = []
            for prefix, label, payload in zip(("A", "B"), labels, (left, right)):
                count = payload.metadata.get("participant_count")
                panels.append(SimpleNamespace(
                    payload=payload, participant_count=count,
                    panel_label=f"{prefix}: {label}" + (f" (n = {count})" if count is not None else ""),
                ))
            pair = SimpleNamespace(left=panels[0], right=panels[1], descriptive=True, paired=paired)
            self._group_comparison_pair = pair
            self._render_group_comparison_pair(pair)
            if omission:
                self._set_source_export_status(f"Complete participant pairs{omission}", variant="info")
        self.primary_group_label.setToolTip(omission_details)
        if self._comparison_renderer is not None:
            self.comparison_group_label.setToolTip(omission_details)
        self._sync_source_map_selectors_enabled()

    def _comparison_manifest_entries(self) -> tuple[PreparedSourceManifestEntry, ...]:
        return tuple(
            entry
            for group in self._manifest_condition_groups.values()
            for entry in group.entries_by_summary.values()
        )

    def _start_group_comparison_load(self) -> None:
        if self._group_comparison_thread is not None or self._closing_requested or self.renderer is None:
            return
        group_ids = None
        if self._project is not None:
            from Main_App.projects import project_group_context

            group_ids = tuple(group.group_id for group in project_group_context(self._project).groups)
        request = {
            "id": self._group_comparison_request_id,
            "entries": self._comparison_manifest_entries(),
            "display_transform": self.renderer.mesh_display_transform(),
            "canonical_group_ids": group_ids,
            "project_root": self._project_root,
        }
        thread = QThread(self)
        worker = GroupComparisonLoadWorker(request)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.loaded.connect(self._on_group_comparison_loaded)
        worker.failed.connect(self._on_group_comparison_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._group_comparison_load_finished)
        self._group_comparison_thread = thread
        self._group_comparison_worker = worker
        self._set_source_export_status("Loading group comparison...", variant="info")
        thread.start()

    @Slot(object)
    def _on_group_comparison_loaded(self, result: object) -> None:
        request_id, candidates, group_ids, signature = result
        if (self._closing_requested or not self._group_comparison_enabled
                or request_id != self._group_comparison_request_id):
            return
        self._group_comparison_candidates = candidates
        self._group_comparison_group_ids = group_ids
        self._group_comparison_signature = signature
        self._refresh_group_comparison()

    @Slot(int, str)
    def _on_group_comparison_failed(self, request_id: int, message: str) -> None:
        if (self._closing_requested or not self._group_comparison_enabled
                or request_id != self._group_comparison_request_id):
            return
        self._set_group_comparison_enabled(False)
        self._set_source_export_status(f"Group comparison unavailable: {message}", variant="warning")

    @Slot()
    def _group_comparison_load_finished(self) -> None:
        self._group_comparison_thread = None
        self._group_comparison_worker = None
        if self._group_comparison_enabled and not self._closing_requested:
            if self._descriptive_comparison_required():
                self._refresh_descriptive_comparison()
            elif self._group_comparison_candidates is None:
                self._start_group_comparison_load()
        self._finish_deferred_close()

    def _refresh_group_comparison(self) -> None:
        if self.renderer is None or self._closing_requested:
            return
        if self._descriptive_comparison_required():
            self._refresh_descriptive_comparison()
            return
        if self._group_comparison_candidates is None:
            self._start_group_comparison_load()
            return
        try:
            if _comparison_file_signature(self._comparison_manifest_entries()) != self._group_comparison_signature:
                self._invalidate_group_comparison()
                self._start_group_comparison_load()
                return
            # Comparison deliberately forbids the single-view summary fallback.
            group = self._manifest_condition_groups.get(self._selected_condition_id)
            entry = group.entries_by_summary.get(self._selected_summary_id) if group is not None else None
            if entry is None:
                raise GroupComparisonUnavailable("The selected condition has no map for this exact summary.")
            pair = build_group_comparison(
                self._group_comparison_candidates, entry.condition_id,
                canonical_group_ids=self._group_comparison_group_ids,
            )
            self._group_comparison_pair = pair
            self._populate_comparison_conditions(pair)
            self._render_group_comparison_pair(pair)
        except (OSError, RuntimeError, TypeError, ValueError, PreparedSourcePayloadImportError) as exc:
            logger.warning("loreta_group_comparison_failed", extra={"error": str(exc)})
            self._on_group_comparison_failed(self._group_comparison_request_id, str(exc))

    def _populate_comparison_conditions(self, selected_pair) -> None:
        options = {}
        candidates = sorted(
            self._group_comparison_candidates,
            key=lambda candidate: candidate.group_id != selected_pair.left.group_id,
        )
        for candidate in candidates:
            if (candidate.summary_id != selected_pair.summary_id
                    or candidate.method_signature != selected_pair.left.method_signature):
                continue
            options.setdefault(candidate.condition_id, (
                candidate.condition_label, _manifest_entry_condition_id(candidate.entry),
            ))
        selected_id = _manifest_entry_condition_id(selected_pair.left.entry)
        previous = self.condition_combo.blockSignals(True)
        try:
            self.condition_combo.clear()
            for condition_id, (label, representative) in options.items():
                self.condition_combo.addItem(label, representative)
                if condition_id == selected_pair.condition_id:
                    self.condition_combo.setCurrentIndex(self.condition_combo.count() - 1)
        finally:
            self.condition_combo.blockSignals(previous)
        self._selected_condition_id = selected_id

    def _ensure_group_comparison_renderer(self) -> BrainRendererWidget:
        if self._comparison_renderer is None:
            comparison = BrainRendererWidget(
                self.brain_views, initial_opacity=self.transparency_slider.value() / 100.0,
            )
            initialized = False
            try:
                mesh = self.renderer.current_brain_mesh()
                if mesh is not None:
                    comparison.replace_brain_mesh(mesh, reset_camera=False)
                comparison.set_volume_smooth_shell_enabled(self._volume_smooth_shell_enabled)
                initialized = True
            finally:
                if not initialized:
                    comparison.shutdown()
                    comparison.deleteLater()
            self.comparison_brain_panel = QWidget(self.brain_views)
            panel_layout = QVBoxLayout(self.comparison_brain_panel)
            panel_layout.setContentsMargins(0, 0, 0, 0)
            panel_layout.setSpacing(3)
            self.comparison_group_label = QLabel(self.comparison_brain_panel)
            self.comparison_group_label.setObjectName("loreta_compare_right_label")
            self.comparison_group_label.setAlignment(Qt.AlignCenter)
            self.comparison_group_label.setWordWrap(True)
            panel_layout.addWidget(self.comparison_group_label)
            panel_layout.addWidget(comparison, 1)
            self.brain_views_layout.addWidget(self.comparison_brain_panel, 1)
            self._comparison_renderer = comparison
        return self._comparison_renderer

    def _render_group_comparison_pair(self, pair) -> None:
        descriptive = getattr(pair, "descriptive", False)
        first_pair = self._comparison_renderer is None and not (descriptive and self._comparison_has_framed)
        comparison = self._ensure_group_comparison_renderer()
        self.renderer.unlink_camera()
        originals = (pair.left.payload, pair.right.payload)
        if self._display_mode == DISPLAY_MODE_MRI_SLICES:
            self._display_mode = DISPLAY_MODE_TRANSPARENT_MESH
        if not all(_display_mode_allowed_for_payload(payload, self._display_mode) for payload in originals):
            self._display_mode = _preferred_display_mode_for_payload(originals[0])
        self._source_activation_payload = originals[0]
        self._sync_display_mode_combo_options(originals[0])
        displays = tuple(
            _activation_display_payload(
                payload, transparent_mesh_display=self._display_mode == DISPLAY_MODE_TRANSPARENT_MESH,
                use_cluster_mask=self._use_cluster_mask,
            ) for payload in originals
        )
        self._comparison_source_payloads = originals
        self._comparison_display_payloads = displays
        self._current_activation_payload = displays[0]
        vmin, vmax = self._resolve_activation_scalar_range(displays[0])
        for renderer, original, payload in zip((self.renderer, comparison), originals, displays):
            renderer.set_display_mode(self._display_mode, refresh=False)
            renderer.set_cortical_paint_cluster_mask_enabled(self._use_cluster_mask, refresh=False)
            renderer.set_cortical_paint_z_threshold(self._zscore_display_threshold)
            renderer.set_activation_scalar_range(vmin, vmax, refresh=False)
            renderer.set_activation_payload(
                payload,
                volume_support_points=np.asarray(original.points) if original.kind == SOURCE_KIND_VOLUME_POINTS else None,
                volume_support_valid_mask=np.isfinite(original.values) if original.kind == SOURCE_KIND_VOLUME_POINTS else None,
            )
            renderer.set_activation_opacity(self.activation_opacity_slider.value() / 100.0)
            renderer.set_activation_visible(self._activation_visible)
            renderer.set_transparent_spin_enabled(False)
        comparison.copy_view_from(self.renderer)
        self.renderer.link_camera(comparison)
        if first_pair:
            QTimer.singleShot(0, self._fit_group_comparison_views)
        if descriptive:
            self._comparison_has_framed = True
        self.primary_group_label.setVisible(True)
        for label, candidate in zip((self.primary_group_label, self.comparison_group_label), (pair.left, pair.right)):
            payload = candidate.payload
            masked = self._use_cluster_mask and payload_has_cluster_mask(payload) and not payload_cluster_mask_is_empty(payload)
            state = (
                "Complete participant pairs · descriptive" if descriptive and pair.paired
                else "Unmasked · descriptive" if descriptive
                else "Within-group mask" if masked else "Unmasked / exploratory"
            )
            caption = candidate.panel_label
            if candidate.participant_count is None:
                caption += " (n unavailable)"
            label.setText(f"{caption}\n{state}")
            mask_status = _cluster_mask_display_status_text(payload, use_cluster_mask=self._use_cluster_mask)
            label.setToolTip(mask_status[0] if mask_status else "No within-group mask is available.")
        self._update_activation_scale_readout(vmin, vmax)
        self._sync_viewport_display_widget()
        self._sync_activation_render_mode_controls()
        self._sync_source_map_selectors_enabled()
        self._set_source_export_status(
            "Shared scale · descriptive comparison",
            variant="info",
        )
        if self._source_build_warning:
            self._set_source_export_status(self._source_build_warning, variant="warning")
        if self._scale_error:
            self._set_source_export_status(self._scale_error, variant="warning")

    def _fit_group_comparison_views(self) -> None:
        if (self._closing_requested or not self._group_comparison_enabled
                or self.renderer is None or self._comparison_renderer is None):
            return
        self.brain_views_layout.activate()
        self.renderer.unlink_camera()
        self.renderer.fit_camera_to_viewport()
        self._comparison_renderer.copy_view_from(self.renderer)
        self.renderer.link_camera(self._comparison_renderer)

    def _on_transparency_changed(self, value: int) -> None:
        self._update_transparency_label(value)
        renderer = self.renderer
        if renderer is not None:
            renderer.set_brain_opacity(value / 100.0)
        comparison = getattr(self, "_comparison_renderer", None)
        if comparison is not None:
            comparison.set_brain_opacity(value / 100.0)

    def _update_transparency_label(self, value: int) -> None:
        self.transparency_value_label.setText(f"{value}%")

    def _on_activation_opacity_changed(self, value: int) -> None:
        self._update_activation_opacity_label(value)
        renderer = self.renderer
        if renderer is not None:
            renderer.set_activation_opacity(value / 100.0)
        comparison = getattr(self, "_comparison_renderer", None)
        if comparison is not None:
            comparison.set_activation_opacity(value / 100.0)

    def _update_activation_opacity_label(self, value: int) -> None:
        self.activation_opacity_value_label.setText(f"{value}%")

    def _on_activation_scale_changed(self, _index: int) -> None:
        self._sync_activation_range_enabled()
        self._apply_activation_scalar_range()

    def _on_activation_range_changed(self, _value: float) -> None:
        self._apply_activation_scalar_range()

    def _sync_activation_range_enabled(self) -> None:
        renderer_available = self.renderer is not None
        manual_limits = self.activation_scale_combo.currentData() == SCALE_FIXED
        self.activation_range_controls.setVisible(manual_limits)
        manual_enabled = renderer_available and manual_limits
        self.activation_min_spin.setEnabled(manual_enabled)
        self.activation_max_spin.setEnabled(manual_enabled)

    def _activation_uses_cortical_paint(self) -> bool:
        payload = self._current_activation_payload
        return payload is not None and uses_cortical_surface_paint(payload)

    def _activation_uses_opaque_cortical_mode(self) -> bool:
        return self._activation_uses_cortical_paint() and self._display_mode != DISPLAY_MODE_TRANSPARENT_MESH

    def _sync_activation_render_mode_controls(self) -> None:
        if not hasattr(self, "activation_opacity_slider"):
            return
        opaque_cortical_mode = self._activation_uses_opaque_cortical_mode()
        split_mode_active = opaque_cortical_mode and self._display_mode == DISPLAY_MODE_SPLIT_HEMISPHERE
        mri_mode_active = self._display_mode == DISPLAY_MODE_MRI_SLICES
        opacity_enabled = self.renderer is not None and not opaque_cortical_mode and not mri_mode_active
        self.transparency_slider.setEnabled(opacity_enabled)
        self.activation_opacity_slider.setEnabled(opacity_enabled)
        for widget in (
            self.opacity_label,
            self.transparency_slider,
            self.transparency_value_label,
            self.activation_opacity_label,
            self.activation_opacity_slider,
            self.activation_opacity_value_label,
        ):
            widget.setVisible(not opaque_cortical_mode and not mri_mode_active)
        for widget in (
            self.split_rotation_label,
            self.left_split_rotation_row,
            self.right_split_rotation_row,
        ):
            widget.setVisible(split_mode_active)
            widget.setEnabled(self.renderer is not None and split_mode_active)
        self._sync_cluster_mask_control()

    def _sync_cluster_mask_control(self) -> None:
        if not hasattr(self, "cluster_mask_check"):
            return
        payload = self._source_activation_payload
        payloads = getattr(self, "_comparison_source_payloads", ()) or (payload,)
        can_toggle_mask = (
            self.renderer is not None
            and any(
                source is not None and _source_payload_uses_zscores(source)
                and (
                    payload_has_cluster_mask(source)
                    or payload_cluster_mask_is_empty(source)
                    or payload_cluster_mask_is_underpowered(source)
                )
                for source in payloads
            )
        )
        previous_block_state = self.cluster_mask_check.blockSignals(True)
        try:
            signed = any(source is not None and source_payload_is_signed(source) for source in payloads)
            self.cluster_mask_check.setChecked(bool(self._use_cluster_mask) and not signed)
            self.cluster_mask_check.setEnabled(can_toggle_mask)
        finally:
            self.cluster_mask_check.blockSignals(previous_block_state)

    def _set_display_mode_combo_data(self, display_mode: str) -> None:
        if not hasattr(self, "display_mode_combo"):
            return
        previous_block_state = self.display_mode_combo.blockSignals(True)
        try:
            for index in range(self.display_mode_combo.count()):
                if self.display_mode_combo.itemData(index) == display_mode:
                    self.display_mode_combo.setCurrentIndex(index)
                    return
        finally:
            self.display_mode_combo.blockSignals(previous_block_state)

    def _sync_display_mode_combo_options(self, payload: SourcePayload | None) -> None:
        if not hasattr(self, "display_mode_combo"):
            return
        options = _display_mode_options_for_payload(payload)
        previous_block_state = self.display_mode_combo.blockSignals(True)
        try:
            self.display_mode_combo.clear()
            for label, mode in options:
                self.display_mode_combo.addItem(label, mode)
            for index in range(self.display_mode_combo.count()):
                if self.display_mode_combo.itemData(index) == self._display_mode:
                    self.display_mode_combo.setCurrentIndex(index)
                    break
        finally:
            self.display_mode_combo.blockSignals(previous_block_state)
        if payload is not None and payload.kind == SOURCE_KIND_VOLUME_POINTS:
            description = (
                "3D uses display-only interpolation of retained volume-grid estimates. "
                "The anatomical shell is context, not the source boundary; use MRI slices "
                "for anatomical localization."
            )
        elif payload is not None and uses_cortical_surface_paint(payload):
            description = "L2-MNE values are displayed only on the cortical source surface."
        else:
            description = "Choose a display compatible with the loaded source payload."
        self.display_mode_combo.setToolTip(f"{self.display_mode_combo.currentText()}\n\n{description}")

    def _on_display_mode_changed(self, _index: int) -> None:
        self._mri_render_request_id += 1
        self._mri_render_pending = None
        self._mri_preview_cache = None
        mode = self.display_mode_combo.currentData()
        if not isinstance(mode, str):
            return
        if (mode == DISPLAY_MODE_MRI_SLICES and getattr(self, "_group_comparison_enabled", False)
                and getattr(self, "_comparison_view", "ab") != "difference"):
            self._set_group_comparison_enabled(False)
        payload = self._source_activation_payload
        if payload is not None and not _display_mode_allowed_for_payload(payload, mode):
            self._display_mode = _preferred_display_mode_for_payload(payload)
            self._set_display_mode_combo_data(self._display_mode)
            self._set_source_export_status(
                "This source map uses its compatible display modes.",
                variant="info",
            )
            return
        self._display_mode = mode
        self._sync_source_map_selectors_enabled()
        renderer = self.renderer
        if renderer is not None:
            if self._source_activation_payload is not None:
                self._set_activation_payload(
                    self._source_activation_payload,
                    comparison_payload=bool(self._group_comparison_enabled and self._descriptive_payloads and self._comparison_view == "difference"),
                )
            else:
                renderer.set_display_mode(mode)
                renderer.set_activation_opacity(self.activation_opacity_slider.value() / 100.0)
                renderer.set_activation_visible(self._activation_visible)
                self._sync_viewport_display_widget()
                self._sync_activation_render_mode_controls()
                self._apply_activation_scalar_range()

    def _on_source_method_changed(self, _index: int) -> None:
        method_id = self.source_method_combo.currentData()
        if not isinstance(method_id, str):
            return
        if method_id == self._selected_source_method_id and self._manifest_condition_groups:
            return
        if hasattr(self, "_group_comparison_request_id"):
            self._invalidate_group_comparison()
        self._selected_source_method_id = method_id
        self._display_mode = SOURCE_METHOD_DEFAULT_DISPLAY_MODE.get(method_id, DEFAULT_DISPLAY_MODE)
        self._set_display_mode_combo_data(self._display_mode)
        self._populate_condition_combo_for_selected_method(preferred_condition=self._selected_condition_id)
        self._sync_summary_combo_for_selected_condition(preferred_summary=self._selected_summary_id)
        self._sync_comparison_targets()
        self._refresh_current_activation()

    def _on_metric_changed(self, _index: int) -> None:
        metric = self.metric_combo.currentData()
        if not isinstance(metric, str) or metric == self._selected_metric:
            return
        self._selected_metric = metric
        self._replace_manifest_conditions(self._all_manifest_entries)
        self._select_first_condition_if_needed()
        self._sync_comparison_targets()
        self._refresh_current_activation()
        if not self._manifest_condition_groups:
            self._set_source_export_status("This metric is unavailable. Rebuild source maps in Options to add baseline-corrected amplitude.", variant="warning")

    def _rotate_split_hemisphere(self, side: str, degrees: float) -> None:
        renderer = self.renderer
        if renderer is not None:
            renderer.rotate_split_hemisphere(side, degrees)
        comparison = getattr(self, "_comparison_renderer", None)
        if comparison is not None:
            comparison.rotate_split_hemisphere(side, degrees)

    def _set_activation_visibility_enabled(self, checked: bool) -> None:
        self._activation_visible = bool(checked)
        renderer = self.renderer
        if renderer is not None:
            renderer.set_activation_visible(self._activation_visible)
        comparison = getattr(self, "_comparison_renderer", None)
        if comparison is not None:
            comparison.set_activation_visible(self._activation_visible)
        if self._display_mode == DISPLAY_MODE_MRI_SLICES and self._current_activation_payload is not None:
            vmin, vmax = self._resolve_activation_scalar_range(self._current_activation_payload)
            self._render_mri_slice_payload(self._current_activation_payload, scalar_range=(vmin, vmax))

    def _on_condition_changed(self, _index: int) -> None:
        condition_id = self.condition_combo.currentData()
        if isinstance(condition_id, str):
            self._selected_condition_id = condition_id
            self._sync_summary_combo_for_selected_condition(preferred_summary=self._selected_summary_id)
        if getattr(self, "_group_comparison_enabled", False):
            self._descriptive_failed_key = None
            self._sync_comparison_targets()
        self._refresh_current_activation()

    def _on_summary_changed(self, _index: int) -> None:
        summary_id = self.summary_combo.currentData()
        if isinstance(summary_id, str):
            self._selected_summary_id = summary_id
        if getattr(self, "_group_comparison_enabled", False):
            self._descriptive_failed_key = None
            self._sync_comparison_targets()
        self._refresh_current_activation()

    def _reset_camera(self) -> None:
        if self._display_mode == DISPLAY_MODE_MRI_SLICES:
            self._reset_mri_slice_navigation()
            return
        if self.renderer is not None:
            self.renderer.reset_camera()
        comparison = getattr(self, "_comparison_renderer", None)
        if comparison is not None:
            comparison.copy_view_from(self.renderer)

    def _available_figure_exports(self) -> set[str]:
        renderer = self.renderer
        if renderer is None or self._comparison_figure_thread is not None or self._mri_render_thread is not None:
            return set()
        if self._group_comparison_enabled:
            if not self._descriptive_payloads or self._descriptive_key != self._descriptive_requested_key:
                return set()
            if self._comparison_view == "ab":
                return {EXPORT_FIGURES_ACTION_COMPARISON}
        actions = set()
        if (
            self._source_activation_payload is not None
            and self._display_mode == DISPLAY_MODE_SPLIT_HEMISPHERE
            and renderer.can_export_split_hemisphere_figure()
        ):
            actions.add(EXPORT_FIGURES_ACTION_SPLIT_FIGURES)
        if (
            not self._group_comparison_enabled
            and self._selected_source_method_id in {SOURCE_METHOD_L2_MNE_SOURCE_PSD, SOURCE_METHOD_L2_MNE_SURFACE}
            and len(self._manifest_condition_groups) >= 2
        ):
            actions.add(EXPORT_FIGURES_ACTION_STACKED_SPLIT_FIGURES)
        if self._can_export_mri_slice_figure():
            actions.add(EXPORT_FIGURES_ACTION_MRI_SLICES)
        return actions

    def _sync_figure_export_button(self) -> None:
        actions = self._available_figure_exports()
        self.export_figures_btn.setEnabled(bool(actions))
        if self._mri_render_thread is not None or self._comparison_figure_thread is not None:
            tip = "Wait for the current figure to finish."
        elif actions:
            tip = "Export the displayed comparison." if self._group_comparison_enabled else "Export publication figures."
        elif self._group_comparison_enabled:
            tip = "Select an available descriptive comparison or return to a single map."
        elif self._source_activation_payload is not None:
            tip = "Use Split Hemispheres for a cortical figure or select an eLORETA volume map for MRI slices."
        else:
            tip = "Open Options to build or load a source map before exporting figures."
        self.export_figures_btn.setToolTip(tip)

    def _open_export_figures(self) -> None:
        actions = self._available_figure_exports()
        if not actions:
            return
        if EXPORT_FIGURES_ACTION_COMPARISON in actions:
            self._export_comparison_figures()
            return
        dialog = ExportFiguresDialog(
            self,
            can_export_split_figures=EXPORT_FIGURES_ACTION_SPLIT_FIGURES in actions,
            can_export_stacked_split_figures=EXPORT_FIGURES_ACTION_STACKED_SPLIT_FIGURES in actions,
            can_export_mri_slice_figures=EXPORT_FIGURES_ACTION_MRI_SLICES in actions,
        )
        if not dialog.exec():
            return
        if dialog.selected_action == EXPORT_FIGURES_ACTION_SPLIT_FIGURES:
            self._export_split_hemisphere_figures()
        elif dialog.selected_action == EXPORT_FIGURES_ACTION_STACKED_SPLIT_FIGURES:
            self._export_stacked_split_hemisphere_figures()
        elif dialog.selected_action == EXPORT_FIGURES_ACTION_MRI_SLICES:
            self._export_mri_slice_figure()

    def _export_comparison_figures(self) -> None:
        """Export the two prepared, cohort-matched A/B panels with one scale."""
        if self.renderer is None or len(self._descriptive_payloads) != 3:
            return
        left, right, _difference = self._descriptive_payloads
        metric = METRIC_LABELS.get(self._selected_metric, "Source values")
        paired = "paired " if self._comparison_kind == "conditions" else ""
        labels = tuple(
            f"{prefix}: {label} ({paired}n = {payload.metadata.get('participant_count', '?')}) · {metric}"
            for prefix, label, payload in zip(("A", "B"), self._descriptive_labels, (left, right))
        )
        default_path = default_stacked_split_figure_export_path(
            project_root=self._refresh_project_root(), last_import_dir=self._last_import_dir,
            top_condition_label=labels[0], bottom_condition_label=labels[1],
        )
        output_path = self._choose_pdf_export_path("Export descriptive comparison", default_path)
        if output_path is None:
            return
        try:
            limits = self._resolve_activation_scalar_range(left)
            if left.kind == SOURCE_KIND_VOLUME_POINTS:
                anatomy = self._load_cached_mri_anatomy()
                transform = self.renderer.mesh_display_transform()
                indices = self._mri_slice_indices_for_current_method(anatomy=anatomy)
                jobs = []
                for suffix, label, payload in zip(("A", "B"), labels, (left, right)):
                    jobs.append((output_path.with_name(f"{output_path.stem}_{suffix}.pdf"), {
                        "payload": payload, "support_payload": payload, "display_transform": transform,
                        "fsaverage_dir": self._fsaverage_dir, "scalar_range": limits, "label": label,
                        "activation_visible": self._activation_visible, "anatomy": anatomy, "slice_indices": indices,
                    }))
                request = {"mri_jobs": tuple(jobs)}
            else:
                panels = tuple(
                    self.renderer.split_hemisphere_figure_panel_for_payload(payload, label=label, scalar_range=limits)
                    for label, payload in zip(labels, (left, right))
                )
                request = {"path": output_path, "panels": panels}
            self._start_comparison_figure_export(request)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._set_source_export_status(f"Comparison figure export failed: {exc}", variant="warning")

    def _start_comparison_figure_export(self, request: dict) -> None:
        if self._comparison_figure_thread is not None:
            return
        thread = QThread(self)
        worker = ComparisonFigureExportWorker(request)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.exported.connect(self._on_comparison_figures_exported)
        worker.failed.connect(self._on_comparison_figure_export_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._comparison_figure_export_finished)
        self._comparison_figure_thread, self._comparison_figure_worker = thread, worker
        self.export_figures_btn.setEnabled(False)
        self._set_source_export_status("Exporting comparison figures…", variant="info")
        thread.start()

    @Slot(object)
    def _on_comparison_figures_exported(self, paths: tuple) -> None:
        if self._closing_requested:
            return
        self._last_import_dir = paths[0].parent
        self._set_source_export_status("Exported comparison figures: " + "; ".join(str(path) for path in paths), variant="success")

    @Slot(str)
    def _on_comparison_figure_export_failed(self, message: str) -> None:
        if not self._closing_requested:
            self._set_source_export_status(f"Comparison figure export failed: {message}", variant="warning")

    def _comparison_figure_export_finished(self) -> None:
        self._comparison_figure_thread = None
        self._comparison_figure_worker = None
        self._sync_figure_export_button()
        self._finish_deferred_close()

    def _export_split_hemisphere_figures(self) -> None:
        renderer = self.renderer
        if renderer is None:
            return
        if renderer.display_mode() != DISPLAY_MODE_SPLIT_HEMISPHERE or not renderer.can_export_split_hemisphere_figure():
            self._set_source_export_status(
                "Switch to Split Hemispheres with a loaded source map before exporting figures.",
                variant="warning",
            )
            return
        project_root = self._refresh_project_root()
        default_path = default_split_figure_export_path(
            project_root=project_root,
            last_import_dir=self._last_import_dir,
            condition_label=self._selected_condition_label(),
        )
        output_path = self._choose_pdf_export_path(
            "Export publication split hemisphere figures",
            default_path,
        )
        if output_path is None:
            return
        try:
            if self._group_comparison_enabled and self._descriptive_payloads:
                panel = renderer.split_hemisphere_figure_panel_for_payload(
                    self._source_activation_payload, label=self._selected_condition_label(),
                    scalar_range=self._resolve_activation_scalar_range(self._source_activation_payload),
                )
                self._start_comparison_figure_export({"path": output_path, "panels": (panel,)})
                return
            pdf_path, png_path = renderer.write_split_hemisphere_figures(output_path)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            logger.warning("loreta_split_figure_export_failed", extra={"path": str(output_path), "error": str(exc)})
            self._set_source_export_status(f"Split hemisphere figure export failed: {exc}", variant="warning")
            return
        self._last_import_dir = pdf_path.parent
        self._set_source_export_status(f"Exported split hemisphere figures: {pdf_path}; {png_path}", variant="success")

    def _export_stacked_split_hemisphere_figures(self) -> None:
        renderer = self.renderer
        if renderer is None:
            return
        condition_options = self._condition_options()
        if len(condition_options) < 2:
            self._set_source_export_status(
                "Load at least two source-map conditions before exporting stacked figures.",
                variant="warning",
            )
            return
        dialog = StackedSplitFigureExportDialog(
            self,
            condition_options=condition_options,
            current_condition_id=self._selected_condition_id,
        )
        if not dialog.exec():
            return
        (top_id, top_label), (bottom_id, bottom_label) = dialog.selected_conditions()
        if top_id == bottom_id:
            self._set_source_export_status("Choose two different conditions for the stacked figure.", variant="warning")
            return
        try:
            top_payload = self._condition_payload_for_export(top_id)
            bottom_payload = self._condition_payload_for_export(bottom_id)
            scalar_range = self._stacked_split_scalar_range((top_payload, bottom_payload))
            panels = (
                renderer.split_hemisphere_figure_panel_for_payload(
                    top_payload,
                    label=split_figure_condition_display_label(top_label),
                    scalar_range=scalar_range,
                ),
                renderer.split_hemisphere_figure_panel_for_payload(
                    bottom_payload,
                    label=split_figure_condition_display_label(bottom_label),
                    scalar_range=scalar_range,
                ),
            )
        except (OSError, RuntimeError, TypeError, ValueError, PreparedSourcePayloadImportError) as exc:
            logger.warning("loreta_stacked_split_figure_prepare_failed", extra={"error": str(exc)})
            self._set_source_export_status(f"Stacked split figure export failed: {exc}", variant="warning")
            return

        project_root = self._refresh_project_root()
        default_path = default_stacked_split_figure_export_path(
            project_root=project_root,
            last_import_dir=self._last_import_dir,
            top_condition_label=top_label,
            bottom_condition_label=bottom_label,
        )
        output_path = self._choose_pdf_export_path(
            "Export stacked split hemisphere figures",
            default_path,
        )
        if output_path is None:
            return
        try:
            pdf_path, png_path = renderer.write_split_hemisphere_stack_figures(output_path, panels=panels)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            logger.warning("loreta_stacked_split_figure_export_failed", extra={"path": str(output_path), "error": str(exc)})
            self._set_source_export_status(f"Stacked split figure export failed: {exc}", variant="warning")
            return
        self._last_import_dir = pdf_path.parent
        self._set_source_export_status(f"Exported stacked split figures: {pdf_path}; {png_path}", variant="success")

    def _can_export_mri_slice_figure(self) -> bool:
        renderer = self.renderer
        payload = self._source_activation_payload
        return (
            renderer is not None
            and self._fsaverage_dir is not None
            and payload is not None
            and payload.kind == SOURCE_KIND_VOLUME_POINTS
            and renderer.mesh_display_transform() is not None
        )

    def _mri_slice_payload_for_current_source(self) -> SourcePayload:
        payload = self._source_activation_payload
        if payload is None:
            raise RuntimeError("No source map is loaded.")
        if payload.kind != SOURCE_KIND_VOLUME_POINTS:
            raise RuntimeError("MRI slice figures require an eLORETA volume source map.")
        return _activation_display_payload(
            payload,
            transparent_mesh_display=True,
            use_cluster_mask=self._use_cluster_mask,
        )

    def _load_cached_mri_anatomy(self) -> MriAnatomyVolume:
        fsaverage_dir = self._fsaverage_dir
        if fsaverage_dir is None:
            raise RuntimeError("Cached fsaverage MRI anatomy is not available.")
        if self._mri_anatomy_error:
            raise RuntimeError(f"MRI slice anatomy unavailable: {self._mri_anatomy_error}")
        if self._mri_anatomy_cache is not None and self._mri_anatomy_cache_dir == fsaverage_dir:
            return self._mri_anatomy_cache
        anatomy = load_fsaverage_mri_volume(fsaverage_dir)
        self._mri_anatomy_cache = anatomy
        self._mri_anatomy_cache_dir = fsaverage_dir
        self._mri_anatomy_error = None
        self._mri_slice_indices_cache = None
        self._mri_slice_indices_cache_key = None
        return anatomy

    def _mri_slice_reference_cache_key(self) -> tuple[object, ...]:
        entries = []
        for condition_id, _label in self._condition_options():
            entry = self._manifest_entry_for(condition_id, self._selected_summary_id)
            if entry is None:
                continue
            try:
                identity = prepared_file_identity(entry.payload_path.stat())
            except OSError:
                identity = None
            entries.append((condition_id, str(entry.payload_path), identity))
        return (
            str(self._fsaverage_dir) if self._fsaverage_dir is not None else "",
            self._selected_source_method_id,
            self._selected_summary_id,
            bool(self._use_cluster_mask),
            getattr(self, "_selected_metric", METRIC_Z_SCORE),
            getattr(self, "_descriptive_key", None) if getattr(self, "_group_comparison_enabled", False) else None,
            tuple(entries),
        )

    def _mri_slice_indices_for_current_method(
        self,
        *,
        anatomy: MriAnatomyVolume,
    ) -> tuple[int, int, int]:
        renderer = self.renderer
        if renderer is None:
            raise RuntimeError("3D renderer is not available.")
        display_transform = renderer.mesh_display_transform()
        if display_transform is None:
            raise RuntimeError("No mesh transform is available.")

        cache_key = self._mri_slice_reference_cache_key()
        if self._mri_slice_indices_cache_key == cache_key and self._mri_slice_indices_cache is not None:
            return self._mri_slice_indices_cache

        reference_payload = self._mri_slice_reference_payload(display_transform)
        slice_indices = mri_slice_indices_for_payload(
            reference_payload,
            display_transform=display_transform,
            anatomy=anatomy,
        )

        self._mri_slice_indices_cache = slice_indices
        self._mri_slice_indices_cache_key = cache_key
        return slice_indices

    def _mri_slice_reference_payload(self, display_transform) -> SourcePayload:
        if getattr(self, "_group_comparison_enabled", False) and getattr(self, "_descriptive_payloads", ()):
            return self._source_activation_payload
        if not self._manifest_condition_groups and self._source_activation_payload is not None:
            return self._mri_slice_payload_for_current_source()
        point_chunks: list[np.ndarray] = []
        value_chunks: list[np.ndarray] = []
        source_model = "eloreta_volume"
        value_label = "source-space z-score"

        for condition_id, _label in self._condition_options():
            entry = self._manifest_entry_for(condition_id, self._selected_summary_id)
            if entry is None:
                continue
            payload = load_prepared_source_payload_json(entry.payload_path, display_transform=display_transform)
            if payload.kind != SOURCE_KIND_VOLUME_POINTS:
                continue
            display_payload = _activation_display_payload(
                payload,
                transparent_mesh_display=True,
                use_cluster_mask=self._use_cluster_mask,
            )
            if len(display_payload.points) == 0:
                continue
            point_chunks.append(np.asarray(display_payload.points, dtype=float))
            value_chunks.append(np.asarray(display_payload.values, dtype=float).reshape(-1))
            source_model = display_payload.source_model
            value_label = display_payload.value_label

        if point_chunks and value_chunks:
            return make_source_payload(
                points=np.vstack(point_chunks),
                values=np.concatenate(value_chunks),
                label="Standard eLORETA MRI slice reference",
                kind=SOURCE_KIND_VOLUME_POINTS,
                source_model=source_model,
                value_label=value_label,
                metadata={"slice_reference": "all_loaded_conditions"},
                normalize_values=False,
            )

        raise RuntimeError(
            "MRI slice rendering requires at least one loaded eLORETA volume condition "
            "to define standard slice planes."
        )

    def _export_mri_slice_figure(self) -> None:
        renderer = self.renderer
        if renderer is None:
            return
        display_transform = renderer.mesh_display_transform()
        if display_transform is None or self._fsaverage_dir is None:
            self._set_source_export_status(
                "MRI slice export requires cached fsaverage MRI anatomy.",
                variant="warning",
            )
            return
        try:
            payload = self._mri_slice_payload_for_current_source()
            scalar_range = self._resolve_activation_scalar_range(payload)
            anatomy = self._load_cached_mri_anatomy()
            slice_indices = self._mri_slice_indices_for_current_method(
                anatomy=anatomy,
            )
        except (OSError, RuntimeError, ValueError, PreparedSourcePayloadImportError) as exc:
            self._set_source_export_status(f"MRI slice figure export failed: {exc}", variant="warning")
            return

        project_root = self._refresh_project_root()
        default_path = default_mri_slice_figure_export_path(
            project_root=project_root,
            last_import_dir=self._last_import_dir,
            condition_label=self._selected_condition_label(),
        )
        output_path = self._choose_pdf_export_path(
            "Export MRI slice figure",
            default_path,
        )
        if output_path is None:
            return
        try:
            if self._group_comparison_enabled and self._descriptive_payloads:
                kwargs = {
                    "payload": payload, "support_payload": self._source_activation_payload,
                    "display_transform": display_transform, "fsaverage_dir": self._fsaverage_dir,
                    "scalar_range": scalar_range, "label": self._selected_condition_label(),
                    "activation_visible": self._activation_visible, "anatomy": anatomy,
                    "slice_indices": slice_indices,
                }
                self._start_comparison_figure_export({"mri_jobs": ((output_path, kwargs),)})
                return
            pdf_path, png_path = write_mri_orthogonal_slice_figures(
                output_path,
                payload=payload,
                support_payload=self._source_activation_payload,
                display_transform=display_transform,
                fsaverage_dir=self._fsaverage_dir,
                scalar_range=scalar_range,
                label=self._selected_condition_label(),
                activation_visible=self._activation_visible,
                anatomy=anatomy,
                slice_indices=slice_indices,
            )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            logger.warning("loreta_mri_slice_figure_export_failed", extra={"path": str(output_path), "error": str(exc)})
            self._set_source_export_status(f"MRI slice figure export failed: {exc}", variant="warning")
            return
        self._last_import_dir = pdf_path.parent
        self._set_source_export_status(f"Exported MRI slice figures: {pdf_path}; {png_path}", variant="success")

    def _selected_condition_label(self) -> str:
        if getattr(self, "_group_comparison_enabled", False) and getattr(self, "_descriptive_payloads", ()):
            left, right = self._descriptive_labels
            metric = METRIC_LABELS.get(self._selected_metric, "Source values")
            counts = [payload.metadata.get("participant_count", "?") for payload in self._descriptive_payloads[:2]]
            cohort = f"paired n = {counts[0]}" if self._comparison_kind == "conditions" else f"n = {counts[0]} / {counts[1]}"
            operands = f"{left} − {right}" if self._comparison_view == "difference" else f"{left} / {right}"
            return f"{operands} · {metric} · {cohort}"
        group = self._manifest_condition_groups.get(self._selected_condition_id)
        if group is not None:
            metric = getattr(self, "_selected_metric", METRIC_Z_SCORE)
            return f"{group.label} · {METRIC_LABELS[METRIC_AMPLITUDE]}" if metric == METRIC_AMPLITUDE else group.label
        payload = self._source_activation_payload
        return payload.label if payload is not None else "source map"

    def _choose_pdf_export_path(self, title: str, default_path: str) -> Path | None:
        file_name, _selected_filter = QFileDialog.getSaveFileName(
            self,
            title,
            default_path,
            "PDF files (*.pdf)",
        )
        if not file_name:
            return None
        output_path = Path(file_name)
        if output_path.suffix.lower() != ".pdf":
            output_path = output_path.with_suffix(".pdf")
        return output_path

    def _selected_manifest_entry(self) -> PreparedSourceManifestEntry | None:
        return self._manifest_entry_for(self._selected_condition_id, self._selected_summary_id)

    def _manifest_entry_for(
        self,
        condition_id: str,
        summary_id: str | None = None,
    ) -> PreparedSourceManifestEntry | None:
        group = self._manifest_condition_groups.get(condition_id)
        if group is None:
            return None
        requested_summary = summary_id or self._selected_summary_id
        entry = group.entries_by_summary.get(requested_summary)
        if entry is not None:
            return entry
        for fallback_summary in _ordered_source_summary_ids(group):
            return group.entries_by_summary[fallback_summary]
        return None

    def _condition_options(self) -> tuple[tuple[str, str], ...]:
        return tuple((group.condition_id, group.label) for group in self._manifest_condition_groups.values())

    def _condition_payload_for_export(self, condition_id: str) -> SourcePayload:
        renderer = self.renderer
        if renderer is None:
            raise RuntimeError("3D renderer is not available.")
        display_transform = renderer.mesh_display_transform()
        if display_transform is None:
            raise RuntimeError("No mesh transform is available.")
        group = self._manifest_condition_groups.get(condition_id)
        manifest_entry = group.entries_by_summary.get(self._selected_summary_id) if group is not None else None
        if manifest_entry is None:
            raise RuntimeError("The selected condition has no source map for the selected summary.")
        payload = load_prepared_source_payload_json(
            manifest_entry.payload_path,
            display_transform=display_transform,
        )
        payload.metadata.update(
            {
                "manifest_condition_id": manifest_entry.condition_id,
                "manifest_condition_label": manifest_entry.label,
                "manifest_metadata": manifest_entry.metadata,
            }
        )
        return _activation_display_payload(payload, use_cluster_mask=self._use_cluster_mask)

    def _stacked_split_scalar_range(self, payloads: tuple[SourcePayload, SourcePayload]) -> tuple[float, float]:
        return self._scalar_range_for_payloads(payloads)

    def _open_source_map_options(self) -> None:
        if self.renderer is None:
            return
        project_root = self._refresh_project_root()
        dialog = SourceMapOptionsDialog(
            self,
            include_flagged_subjects=self._include_flagged_subjects,
            zscore_display_threshold=self._zscore_display_threshold,
            use_cluster_mask=self._use_cluster_mask,
            source_map_visible=self._activation_visible,
            transparent_spin_enabled=self._transparent_spin_enabled,
            source_orientation_mode=self._l2_source_orientation_mode,
            project_available=project_root is not None and self._project is not None,
            export_busy=self._source_export_thread is not None or self._stats_ready_export_thread is not None,
            cancel_available=self._source_export_worker is not None,
            volume_smooth_shell_enabled=self._volume_smooth_shell_enabled,
            volume_smooth_shell_available=(
                getattr(self.renderer.current_brain_mesh(), "volume_context", None) is not None
            ),
        )
        if getattr(self, "_group_comparison_enabled", False):
            dialog.transparent_spin_check.setEnabled(False)
            dialog.transparent_spin_check.setToolTip("Automatic spin is paused while group cameras are linked.")
        dialog.exec()
        self._include_flagged_subjects = dialog.include_flagged_check.isChecked()
        self._l2_source_orientation_mode = str(dialog.source_orientation_combo.currentData())
        # A backdrop-only edit must not rebuild the activation overlay or reset
        # its camera by reapplying unchanged cutoff, mask or spin settings.
        if dialog.zscore_threshold_spin.value() != self._zscore_display_threshold:
            self._set_zscore_display_threshold(dialog.zscore_threshold_spin.value())
        if dialog.use_cluster_mask_check.isChecked() != self._use_cluster_mask:
            self._set_cluster_mask_enabled(dialog.use_cluster_mask_check.isChecked())
        if dialog.source_map_visible_check.isChecked() != self._activation_visible:
            self._set_activation_visibility_enabled(dialog.source_map_visible_check.isChecked())
        if dialog.transparent_spin_check.isChecked() != self._transparent_spin_enabled:
            self._set_transparent_spin_enabled(dialog.transparent_spin_check.isChecked())
        self._set_volume_smooth_shell_enabled(dialog.volume_smooth_shell_check.isChecked())
        if dialog.selected_action == SOURCE_OPTIONS_ACTION_REBUILD_ZSCORE:
            self._build_project_zscore_source_maps()
        elif dialog.selected_action == SOURCE_OPTIONS_ACTION_CANCEL_BUILD:
            self._cancel_source_map_build()
        elif dialog.selected_action == SOURCE_OPTIONS_ACTION_LOAD_PAYLOAD:
            self._load_prepared_source_payload()
        elif dialog.selected_action == SOURCE_OPTIONS_ACTION_LOAD_MANIFEST:
            self._load_prepared_source_manifest()

    def _load_prepared_source_payload(self) -> None:
        renderer = self.renderer
        if renderer is None:
            return
        project_root = self._refresh_project_root()
        initial_dir = resolve_loreta_import_start_dir(
            project_root=project_root,
            last_import_dir=self._last_import_dir,
        )
        file_name, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Load prepared source payload",
            initial_dir,
            "Prepared source payload (*.json);;JSON files (*.json)",
        )
        if not file_name:
            return
        self._import_prepared_source_payload(Path(file_name))

    def _set_zscore_display_threshold(self, threshold: float) -> None:
        self._zscore_display_threshold = max(0.0, float(threshold))
        renderer = self.renderer
        if renderer is not None:
            renderer.set_cortical_paint_z_threshold(self._zscore_display_threshold)
        comparison = getattr(self, "_comparison_renderer", None)
        if comparison is not None:
            comparison.set_cortical_paint_z_threshold(self._zscore_display_threshold)
        self._apply_activation_scalar_range()

    def _set_cluster_mask_enabled(self, enabled: bool) -> None:
        self._use_cluster_mask = bool(enabled)
        self._sync_cluster_mask_control()
        renderer = self.renderer
        if renderer is not None:
            renderer.set_cortical_paint_cluster_mask_enabled(self._use_cluster_mask)
            if self._source_activation_payload is not None:
                self._set_activation_payload(self._source_activation_payload)
        self._apply_activation_scalar_range()
        if self._source_activation_payload is not None:
            self._set_payload_display_status(self._source_activation_payload)

    def _set_transparent_spin_enabled(self, enabled: bool) -> None:
        self._transparent_spin_enabled = bool(enabled)
        renderer = self.renderer
        if renderer is not None:
            renderer.set_transparent_spin_enabled(
                self._transparent_spin_enabled and not getattr(self, "_group_comparison_enabled", False)
            )

    def _set_volume_smooth_shell_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._volume_smooth_shell_enabled:
            return
        self._volume_smooth_shell_enabled = enabled
        for renderer in (self.renderer, getattr(self, "_comparison_renderer", None)):
            if renderer is not None:
                renderer.set_volume_smooth_shell_enabled(enabled)

    def _load_prepared_source_manifest(self) -> None:
        renderer = self.renderer
        if renderer is None:
            return
        project_root = self._refresh_project_root()
        initial_dir = resolve_loreta_import_start_dir(
            project_root=project_root,
            last_import_dir=self._last_import_dir,
        )
        file_name, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Load prepared source manifest",
            initial_dir,
            "Prepared source manifest (*.json);;JSON files (*.json)",
        )
        if not file_name:
            return
        self._import_prepared_source_manifest(Path(file_name))

    def _build_project_zscore_source_maps(self) -> None:
        self._build_project_source_maps_for_modes(PROJECT_SOURCE_EXPORT_DEFAULT_MODES)

    def showEvent(self, event) -> None:  # noqa: N802, ANN001
        super().showEvent(event)
        self._ensure_default_project_zscore_maps()

    def mark_project_source_maps_stale(self) -> None:
        """Recheck managed maps when LORETA is next shown."""
        if self._closing_requested:
            return
        self._auto_project_zscore_attempted = False
        self._source_discovery_request_id += 1
        self._source_discovery_pending = None
        if self._source_export_worker is not None:
            self._source_build_is_obsolete = True
            self._cancel_source_map_build()

    def _ensure_default_project_zscore_maps(self) -> None:
        if (
            self._closing_requested
            or self._auto_project_zscore_attempted
            or not self.isVisible()
            or self.renderer is None
            or self._fsaverage_dir is None
            or self._source_export_thread is not None
        ):
            return
        project_root = self._refresh_project_root()
        if project_root is None:
            return
        self._auto_project_zscore_attempted = True
        selected_method = self._selected_source_method_id
        selected_condition = self._selected_condition_id
        selected_metric = self._selected_metric
        self._clear_loaded_project_source_maps()
        self._selected_source_method_id = selected_method
        self._selected_condition_id = selected_condition
        self._selected_metric = selected_metric
        self._start_project_source_discovery(project_root, automatic=True)

    def reload_project_source_maps_from_disk(self, *, invalidate_if_missing: bool = False) -> bool:
        """Schedule managed source discovery; report whether a request was accepted."""
        project_root = self._refresh_project_root()
        if project_root is None:
            return False
        self._auto_project_zscore_attempted = True
        self._start_project_source_discovery(project_root, invalidate_if_missing=invalidate_if_missing)
        return True

    def _start_project_source_discovery(
        self, project_root: Path, *, automatic: bool = False, invalidate_if_missing: bool = False
    ) -> None:
        self._source_discovery_request_id += 1
        request = (project_root, automatic, invalidate_if_missing, self._source_discovery_request_id)
        if self._source_discovery_thread is not None:
            self._source_discovery_pending = request
            return
        self._launch_project_source_discovery(request)

    def _launch_project_source_discovery(self, request: tuple) -> None:
        thread = QThread(self)
        worker = ProjectSourceDiscoveryWorker(request)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.discovered.connect(self._on_project_source_discovery_completed)
        worker.failed.connect(self._on_project_source_discovery_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._project_source_discovery_finished)
        self._source_discovery_thread = thread
        self._source_discovery_worker = worker
        self._set_source_export_status("Checking project source maps...", variant="info")
        thread.start()

    @Slot(object)
    def _on_project_source_discovery_failed(self, result: object) -> None:
        request, message = result
        if (not self._closing_requested and request[3] == self._source_discovery_request_id
                and request[0] == self._refresh_project_root()):
            self._set_source_export_status(f"Cannot verify project source maps: {message}", variant="warning")

    @Slot(object)
    def _on_project_source_discovery_completed(self, result: object) -> None:
        request, paths = result
        root, automatic, invalidate, request_id = request
        if (self._closing_requested or request_id != self._source_discovery_request_id
                or root != self._refresh_project_root()):
            return
        if automatic and not self.isVisible():
            self._auto_project_zscore_attempted = False
            return
        if paths:
            self._source_build_warning = None
            self._import_prepared_source_manifests(paths, preferred_source_method_id=self._selected_source_method_id)
        elif automatic:
            self._build_project_source_maps_for_modes(PROJECT_SOURCE_EXPORT_DEFAULT_MODES, automatic=True)
        elif invalidate:
            self._invalidate_project_source_maps_after_pipeline(root)
        else:
            self._set_source_export_status("No current source maps are available. Rebuild source maps.", variant="warning")

    @Slot()
    def _project_source_discovery_finished(self) -> None:
        self._source_discovery_thread = None
        self._source_discovery_worker = None
        pending, self._source_discovery_pending = self._source_discovery_pending, None
        if pending is not None and not self._closing_requested:
            self._launch_project_source_discovery(pending)
        self._finish_deferred_close()

    def _invalidate_project_source_maps_after_pipeline(
        self,
        project_root: Path | None,
    ) -> None:
        """Clear only managed maps when a disk reload finds no current bundle."""

        cleared_project_map = self._clear_loaded_project_source_maps()
        message = "No current source maps are available."
        if cleared_project_map:
            message += " The previously loaded project map was cleared."
        message += " Open Source Map Options to rebuild."
        self._set_source_export_status(message, variant="warning")
        logger.warning(
            "loreta_project_source_maps_invalidated_after_pipeline",
            extra={
                "project_root": str(project_root) if project_root is not None else None,
                "cleared_project_map": cleared_project_map,
            },
        )

    def _clear_loaded_project_source_maps(self) -> bool:
        if not self._project_source_maps_loaded:
            return False
        self._project_source_maps_loaded = False
        self._selected_condition_id = ""
        self._source_activation_payload = None
        self._current_activation_payload = None
        self._replace_manifest_conditions(())
        self._clear_activation_payload()
        return True

    def _build_project_source_maps_for_modes(
        self,
        export_modes: tuple[str, ...],
        *,
        automatic: bool = False,
        skip_stats_ready_check: bool = False,
    ) -> None:
        if getattr(self, "_closing_requested", False):
            return
        project_root = self._refresh_project_root()
        if project_root is None:
            self._set_source_export_status("Open a project before building beta source JSON.", variant="warning")
            return
        modes = tuple(dict.fromkeys(export_modes))
        if not modes:
            self._set_source_export_status("No source-map exporters are available.", variant="warning")
            return
        if self._source_export_thread is not None:
            self._set_source_export_status(
                "Source-map rebuild is already running. You can keep using the viewer while it finishes.",
                variant="info",
            )
            return
        requires_legacy_stats_ready = any(
            mode in {
                PROJECT_SOURCE_EXPORT_HAUK_ZSCORE,
                PROJECT_SOURCE_EXPORT_ELORETA_VOLUME,
            }
            for mode in modes
        )
        if (
            self._stats_ready_export_thread is not None
            and requires_legacy_stats_ready
            and not skip_stats_ready_check
        ):
            self._set_source_export_status(
                "The LORETA summary report is already being generated. Source maps will build when it finishes.",
                variant="info",
            )
            return
        if (
            requires_legacy_stats_ready
            and not skip_stats_ready_check
            and not stats_ready_workbook_exists(project_root)
        ):
            self._prompt_generate_stats_ready_workbook_then_rebuild(
                project_root,
                modes,
                automatic=automatic,
            )
            return
        if any(
            mode in {
                PROJECT_SOURCE_EXPORT_HAUK_SOURCE_PSD,
                PROJECT_SOURCE_EXPORT_ELORETA_SOURCE_PSD,
            }
            for mode in modes
        ) and self._project is None:
            self._set_source_export_status(
                "Open the active FPVS project before rebuilding time-domain source maps.",
                variant="warning",
            )
            return
        include_flagged_subjects = self._include_flagged_subjects
        zscore_model = PROJECT_ZSCORE_MODEL_PARTICIPANT_FIRST
        status_text = _source_export_status_text(
            PROJECT_SOURCE_EXPORT_ALL_ZSCORE if len(modes) > 1 else modes[0],
            automatic=automatic,
            include_flagged_subjects=include_flagged_subjects,
            zscore_model=zscore_model,
        )
        self._set_source_export_status(status_text, variant="info")
        self._sync_project_source_button()
        logger.info(
            "loreta_project_source_maps_export_started",
            extra={
                "project_root": str(project_root),
                "export_mode": ",".join(modes),
                "include_flagged_subjects": include_flagged_subjects,
                "l2_source_orientation_mode": self._l2_source_orientation_mode,
                "zscore_model": zscore_model,
            },
        )

        self._source_build_warning = None
        self._source_build_is_obsolete = False
        self._source_discovery_request_id += 1  # Ignore a preceding disk scan.
        self._source_discovery_pending = None
        thread = QThread(self)
        worker = ProjectSourceMapExportWorker(
            project_root=project_root,
            export_modes=modes,
            include_flagged_subjects=include_flagged_subjects,
            zscore_model=zscore_model,
            l2_source_orientation_mode=self._l2_source_orientation_mode,
            project=self._project,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.build_stage.connect(self._on_project_source_maps_progress)
        worker.exported.connect(self._on_project_source_maps_exported)
        worker.failed.connect(self._on_project_source_maps_failed)
        worker.cancelled.connect(self._on_project_source_maps_cancelled)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._project_source_export_finished)
        self._source_export_thread = thread
        self._source_export_worker = worker
        self.mesh_status.hide()
        self._source_build_progress.begin()
        self._sync_project_source_button()
        thread.start()

    def _prompt_generate_stats_ready_workbook_then_rebuild(
        self,
        project_root: Path,
        modes: tuple[str, ...],
        *,
        automatic: bool,
    ) -> None:
        wants_export = confirm(
            self,
            "Generate Summary Report?",
            "You have processed your data, but the LORETA tool requires a summary report to be generated "
            "before visualization is possible.\n\n"
            "Would you like to generate this now?",
        )
        if not wants_export:
            self._pending_source_map_rebuild = None
            self._set_source_export_status(
                "LORETA source maps require a Stats-ready summary report before visualization.",
                variant="warning",
            )
            return
        self._pending_source_map_rebuild = (modes, automatic)
        self._start_stats_ready_workbook_export(project_root)

    def _start_stats_ready_workbook_export(self, project_root: Path) -> None:
        if self._stats_ready_export_thread is not None:
            self._set_source_export_status(
                "The LORETA summary report is already being generated.",
                variant="info",
            )
            return
        self._set_source_export_status(LORETA_SUMMARY_REPORT_STATUS, variant="info")
        self._sync_project_source_button()
        logger.info(
            "loreta_stats_ready_workbook_export_started",
            extra={"project_root": str(project_root)},
        )

        thread = QThread(self)
        worker = ProjectStatsReadyExportWorker(project_root=project_root)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_stats_ready_workbook_progress)
        worker.exported.connect(self._on_stats_ready_workbook_exported)
        worker.failed.connect(self._on_stats_ready_workbook_export_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._stats_ready_workbook_export_finished)
        self._stats_ready_export_thread = thread
        self._stats_ready_export_worker = worker
        self._sync_project_source_button()
        thread.start()

    @Slot(str)
    def _on_stats_ready_workbook_progress(self, _message: str) -> None:
        self._set_source_export_status(LORETA_SUMMARY_REPORT_STATUS, variant="info")

    @Slot(object)
    def _on_stats_ready_workbook_exported(self, result: object) -> None:
        if self._closing_requested:
            self._pending_source_map_rebuild = None
            return
        workbook_path = getattr(result, "workbook_path", None)
        row_count = getattr(result, "row_count", None)
        logger.info(
            "loreta_stats_ready_workbook_export_complete",
            extra={
                "workbook_path": str(workbook_path) if workbook_path is not None else "",
                "row_count": row_count,
            },
        )
        pending = self._pending_source_map_rebuild
        self._pending_source_map_rebuild = None
        if pending is None:
            self._set_source_export_status(
                "Generated the LORETA summary report.",
                variant="success",
            )
            return
        modes, automatic = pending
        self._set_source_export_status(
            "Generated the LORETA summary report. Building source maps...",
            variant="success",
        )
        self._build_project_source_maps_for_modes(
            modes,
            automatic=automatic,
            skip_stats_ready_check=True,
        )

    @Slot(str)
    def _on_stats_ready_workbook_export_failed(self, message: str) -> None:
        self._pending_source_map_rebuild = None
        logger.warning("loreta_stats_ready_workbook_export_failed", extra={"error": message})
        self._set_source_export_status(
            f"Could not generate the LORETA summary report: {message}",
            variant="warning",
        )

    @Slot()
    def _stats_ready_workbook_export_finished(self) -> None:
        self._stats_ready_export_thread = None
        self._stats_ready_export_worker = None
        self._sync_project_source_button()
        self._finish_deferred_close()

    @Slot(str, int, int)
    def _on_project_source_maps_progress(self, stage: str, completed: int, total: int) -> None:
        worker = self._source_export_worker
        if (worker is not None and not self._closing_requested and not self._source_build_is_obsolete
                and not worker.cancellation.requested):
            self._source_build_progress.set_stage(stage, completed, total)

    def _cancel_source_map_build(self) -> None:
        if self._source_export_worker is not None:
            self._source_export_worker.cancellation.request()
            self._source_build_progress.cancelling()

    @Slot()
    def _on_project_source_maps_cancelled(self) -> None:
        if self._closing_requested or self._source_build_is_obsolete:
            return
        self._source_build_warning = (
            "Source-map build cancelled. Any completed methods are still available. "
            "Open Options to rebuild."
        )
        self._set_source_export_status(self._source_build_warning, variant="warning")
        self._sync_figure_export_button()

    @Slot(object)
    def _on_project_source_maps_exported(self, result: object) -> None:
        if self._closing_requested or self._source_build_is_obsolete:
            return
        export_results = result.results if isinstance(result, ProjectSourceMapExportBatchResult) else (result,)
        failures = result.failures if isinstance(result, ProjectSourceMapExportBatchResult) else ()
        valid_manifest_paths: list[Path] = []
        total_payload_count = 0
        last_output_dir: Path | None = None
        method_ids: list[str] = []
        included_participant_ids: set[str] = set()
        source_ineligible_by_id: dict[str, object] = {}
        source_condition_omissions_by_key: dict[tuple[str, str], object] = {}
        for export_result in export_results:
            output_dir = getattr(export_result, "output_dir", None)
            manifest_path = getattr(export_result, "manifest_path", None)
            producer_result = getattr(export_result, "producer_result", None)
            payloads = tuple(getattr(producer_result, "payloads", ()) or ())
            if not isinstance(output_dir, Path) or not isinstance(manifest_path, Path):
                continue
            valid_manifest_paths.append(manifest_path)
            total_payload_count += len(payloads)
            last_output_dir = output_dir
            method_id = str(getattr(producer_result, "method_id", ""))
            if method_id:
                method_ids.append(method_id)
            project_inputs = getattr(export_result, "project_inputs", None)
            export_model = str(getattr(export_result, "export_model", PROJECT_ZSCORE_MODEL_PARTICIPANT_FIRST))
            flagged_subjects = tuple(
                getattr(
                    export_result,
                    "flagged_subjects",
                    getattr(project_inputs, "flagged_subjects", ()),
                )
                or ()
            )
            excluded_subjects = tuple(
                getattr(
                    export_result,
                    "excluded_subjects",
                    getattr(project_inputs, "excluded_subjects", ()),
                )
                or ()
            )
            included_participants = tuple(
                getattr(export_result, "included_participants", ()) or ()
            )
            source_ineligible = tuple(
                getattr(export_result, "source_ineligible_participants", ()) or ()
            )
            source_condition_omissions = tuple(
                getattr(
                    export_result,
                    "source_condition_omissions",
                    getattr(project_inputs, "source_condition_omissions", ()),
                )
                or ()
            )
            included_participant_ids.update(
                str(participant_id).strip()
                for participant_id in included_participants
                if str(participant_id).strip()
            )
            for item in source_ineligible:
                participant_id = str(
                    getattr(item, "participant_id", "")
                ).strip()
                if participant_id:
                    source_ineligible_by_id[participant_id] = item
            for item in source_condition_omissions:
                participant_id = str(
                    getattr(item, "participant_id", "")
                ).strip()
                condition_id = str(
                    getattr(item, "condition_id", "")
                ).strip()
                if participant_id and condition_id:
                    source_condition_omissions_by_key[
                        (participant_id, condition_id)
                    ] = item
            logger.info(
                "loreta_project_source_maps_export_complete",
                extra={
                    "manifest_path": str(manifest_path),
                    "method_id": method_id,
                    "condition_count": len(payloads),
                    "include_flagged_subjects": self._include_flagged_subjects,
                    "zscore_model": export_model,
                    "flagged_subject_count": len(flagged_subjects),
                    "excluded_subject_count": len(excluded_subjects),
                    "source_ineligible_participant_count": len(source_ineligible),
                    "source_condition_omission_count": len(
                        source_condition_omissions
                    ),
                },
            )
        if not valid_manifest_paths or last_output_dir is None:
            self._set_source_export_status(
                "Project source export failed: unexpected export result.",
                variant="warning",
            )
            return
        self._last_import_dir = last_output_dir
        if failures:
            failure_labels = ", ".join(_source_export_mode_label(failure.export_mode) for failure in failures)
            status_variant = "warning"
            status_text = (
                f"Prepared {total_payload_count} source-map condition summaries, but {failure_labels} failed. "
                "Loaded available regenerated maps."
            )
        elif source_condition_omissions_by_key or source_ineligible_by_id:
            status_variant = "warning"
            eligible_text = (
                " using condition-specific cohorts from "
                f"{len(included_participant_ids)} participant(s)"
                if included_participant_ids
                else ""
            )
            omission_parts: list[str] = []
            if source_condition_omissions_by_key:
                omission_parts.append(
                    f"Omitted {len(source_condition_omissions_by_key)} unavailable "
                    "participant-condition input(s)"
                )
            if source_ineligible_by_id:
                omission_parts.append(
                    f"excluded {len(source_ineligible_by_id)} participant(s) "
                    "from every source condition"
                )
            status_text = (
                f"Prepared {total_payload_count} source-map condition summaries"
                f"{eligible_text}. "
                + "; ".join(omission_parts)
                + ". See the validation report. "
                "Loaded regenerated maps."
            )
        else:
            status_variant = "success"
            status_text = (
                f"Prepared Hauk-informed time-domain source-space z-score maps for "
                f"{total_payload_count} condition summaries. Loaded regenerated maps."
            )
        self._set_source_export_status(status_text, variant=status_variant)
        joined_methods = " ".join(method_ids).lower()
        joined_manifests = " ".join(str(path).lower() for path in valid_manifest_paths)
        preferred_method = self._selected_source_method_id
        if preferred_method not in {
            SOURCE_METHOD_L2_MNE_SOURCE_PSD,
            SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD,
            SOURCE_METHOD_L2_MNE_SURFACE,
            SOURCE_METHOD_ELORETA_VOLUME,
        }:
            preferred_method = SOURCE_METHOD_L2_MNE_SOURCE_PSD
        if len(valid_manifest_paths) == 1:
            if (
                "eloreta_volume_hauk_source_psd" in joined_methods
                or "eloreta_volume_hauk_source_psd" in joined_manifests
            ):
                preferred_method = SOURCE_METHOD_ELORETA_VOLUME_SOURCE_PSD
            elif "eloreta" in joined_methods or "eloreta" in joined_manifests:
                preferred_method = SOURCE_METHOD_ELORETA_VOLUME
            elif "source_psd" in joined_methods or "source psd" in joined_methods:
                preferred_method = SOURCE_METHOD_L2_MNE_SOURCE_PSD
            else:
                preferred_method = SOURCE_METHOD_L2_MNE_SURFACE
        self._selected_source_method_id = preferred_method
        self._source_build_warning = status_text if failures else None
        self._import_prepared_source_manifests(
            tuple(valid_manifest_paths), preferred_source_method_id=preferred_method
        )
        if self._source_build_warning:
            self._set_source_export_status(self._source_build_warning, variant="warning")

    @Slot(str)
    def _on_project_source_maps_failed(self, message: str) -> None:
        if self._closing_requested or self._source_build_is_obsolete:
            return
        if message == _REPEATED_SESSION_SOURCE_LIMITATION:
            self._set_source_export_status(message, variant="warning")
            return
        logger.warning(
            "loreta_project_source_maps_export_failed",
            extra={
                "error": message,
                "include_flagged_subjects": self._include_flagged_subjects,
                "zscore_model": PROJECT_ZSCORE_MODEL_PARTICIPANT_FIRST,
            },
        )
        self._set_source_export_status(
            f"{_project_source_export_failure_text(message)}\nOpen Options to rebuild.", variant="warning"
        )

    @Slot()
    def _project_source_export_finished(self) -> None:
        self._source_export_thread = None
        self._source_export_worker = None
        self._source_build_progress.hide()
        if not self._closing_requested:
            self.mesh_status.show()
        self._sync_project_source_button()
        self._ensure_default_project_zscore_maps()
        self._finish_deferred_close()

    def _set_source_export_status(self, message: str, *, variant: str) -> None:
        self.mesh_status.set_variant(variant)
        self.mesh_status.set_text(message)

    def _import_prepared_source_payload(self, path: Path) -> None:
        renderer = self.renderer
        if renderer is None:
            return
        display_transform = renderer.mesh_display_transform()
        if display_transform is None:
            self._set_source_export_status(
                "Prepared source import failed: no mesh transform is available.",
                variant="warning",
            )
            return
        try:
            payload = load_prepared_source_payload_json(path, display_transform=display_transform)
        except PreparedSourcePayloadImportError as exc:
            logger.warning("loreta_prepared_source_payload_import_failed", extra={"path": str(path), "error": str(exc)})
            self._set_source_export_status(f"Prepared source import failed: {exc}", variant="warning")
            return
        self._last_import_dir = path.parent
        self._project_source_maps_loaded = False
        self._source_build_warning = "Explicitly imported source output; current project provenance is unverified."
        self._selected_condition_id = ""
        self._replace_manifest_conditions(())
        if getattr(self, "_group_comparison_enabled", False):
            self._set_group_comparison_enabled(False)
        self._mri_slice_indices_cache = None
        self._mri_slice_indices_cache_key = None
        self._set_activation_payload(payload)
        self._set_payload_display_status(payload)

    def _import_prepared_source_manifest(self, path: Path) -> None:
        try:
            entries = load_prepared_source_manifest_json(path)
        except PreparedSourcePayloadImportError as exc:
            logger.warning("loreta_prepared_source_manifest_import_failed", extra={"path": str(path), "error": str(exc)})
            self._set_source_export_status(f"Prepared source manifest import failed: {exc}", variant="warning")
            return
        self._last_import_dir = path.parent
        self._project_source_maps_loaded = False
        self._source_build_warning = "Explicitly imported source output; current project provenance is unverified."
        entries = tuple(replace(entry, metadata={**entry.metadata, "_loaded_manifest_path": str(path.resolve())}) for entry in entries)
        self._replace_manifest_conditions(entries, select_available_metric=True)
        self._select_first_condition_if_needed()
        self._refresh_current_activation()

    def _import_prepared_source_manifests(
        self,
        paths: tuple[Path, ...],
        *,
        preferred_source_method_id: str | None = None,
    ) -> None:
        entries: list[PreparedSourceManifestEntry] = []
        loaded_paths: list[Path] = []
        for path in paths:
            try:
                manifest_entries = load_prepared_source_manifest_json(path)
            except PreparedSourcePayloadImportError as exc:
                logger.warning(
                    "loreta_prepared_source_manifest_import_failed",
                    extra={"path": str(path), "error": str(exc)},
                )
                self._set_source_export_status(f"Prepared source manifest import failed: {exc}", variant="warning")
                continue
            entries.extend(
                replace(entry, metadata={**entry.metadata, "_loaded_manifest_path": str(path.resolve())})
                for entry in manifest_entries
            )
            loaded_paths.append(path)
        if not entries:
            self._clear_activation_payload()
            return
        self._last_import_dir = loaded_paths[-1].parent
        self._project_source_maps_loaded = True
        if preferred_source_method_id:
            self._selected_source_method_id = preferred_source_method_id
        self._replace_manifest_conditions(tuple(entries), select_available_metric=True)
        self._select_first_condition_if_needed()
        self._refresh_current_activation()

    def _replace_manifest_conditions(
        self,
        entries: tuple[PreparedSourceManifestEntry, ...],
        *,
        select_available_metric: bool = False,
    ) -> None:
        if hasattr(self, "_group_comparison_request_id"):
            self._invalidate_group_comparison()
        self._all_manifest_entries = entries
        if hasattr(self, "metric_combo"):
            previous_metric = self.metric_combo.blockSignals(True)
            try:
                self.metric_combo.clear()
                available = {entry_metric(entry) for entry in entries}
                offered = available | {METRIC_AMPLITUDE} if available else set()
                metrics = [metric for metric in METRIC_LABELS if metric in offered]
                metrics.extend(sorted(available.difference(metrics)))
                for metric in metrics:
                    label = METRIC_LABELS.get(metric, metric)
                    if metric == METRIC_AMPLITUDE and metric not in available:
                        label += " (rebuild needed)"
                    self.metric_combo.addItem(label, metric)
                preferred_metrics = available if select_available_metric else offered
                if self._selected_metric not in preferred_metrics:
                    self._selected_metric = next((metric for metric in metrics if metric in available), METRIC_Z_SCORE)
                self.metric_combo.setCurrentIndex(self.metric_combo.findData(self._selected_metric))
            finally:
                self.metric_combo.blockSignals(previous_metric)
        entries = metric_entries(entries, getattr(self, "_selected_metric", METRIC_Z_SCORE))
        previous_method_block_state = self.source_method_combo.blockSignals(True)
        previous_block_state = self.condition_combo.blockSignals(True)
        previous_summary_block_state = self.summary_combo.blockSignals(True)
        try:
            self.source_method_combo.clear()
            self.condition_combo.clear()
            self.summary_combo.clear()
            self._manifest_method_groups = _group_manifest_methods(entries)
            self._populate_method_combo_blocked()
            self._set_selected_source_method_from_loaded_groups()
            self._manifest_condition_groups = dict(
                self._manifest_method_groups.get(
                    self._selected_source_method_id,
                    _ManifestMethodGroup(
                        method_id=self._selected_source_method_id,
                        label=_source_method_label(self._selected_source_method_id),
                        condition_groups={},
                    ),
                ).condition_groups
            )
            for group in self._manifest_condition_groups.values():
                self.condition_combo.addItem(group.label, group.condition_id)
        finally:
            self.source_method_combo.blockSignals(previous_method_block_state)
            self.condition_combo.blockSignals(previous_block_state)
            self.summary_combo.blockSignals(previous_summary_block_state)
        self._sync_source_map_selectors_enabled()

    def _populate_method_combo_blocked(self) -> None:
        ordered_methods = [
            method_id
            for _label, method_id in SOURCE_METHOD_OPTIONS
            if method_id in self._manifest_method_groups
        ]
        ordered_methods.extend(
            method_id
            for method_id in self._manifest_method_groups
            if method_id not in ordered_methods
        )
        for method_id in ordered_methods:
            group = self._manifest_method_groups[method_id]
            self.source_method_combo.addItem(group.label, method_id)

    def _set_selected_source_method_from_loaded_groups(self) -> None:
        if self._selected_source_method_id not in self._manifest_method_groups:
            self._selected_source_method_id = next(
                iter(self._manifest_method_groups),
                SOURCE_METHOD_L2_MNE_SOURCE_PSD,
            )
        for index in range(self.source_method_combo.count()):
            if self.source_method_combo.itemData(index) == self._selected_source_method_id:
                self.source_method_combo.setCurrentIndex(index)
                break

    def _populate_condition_combo_for_selected_method(self, *, preferred_condition: str | None = None) -> None:
        previous_block_state = self.condition_combo.blockSignals(True)
        previous_summary_block_state = self.summary_combo.blockSignals(True)
        try:
            self.condition_combo.clear()
            self.summary_combo.clear()
            method_group = self._manifest_method_groups.get(self._selected_source_method_id)
            self._manifest_condition_groups = dict(method_group.condition_groups) if method_group is not None else {}
            for group in self._manifest_condition_groups.values():
                self.condition_combo.addItem(group.label, group.condition_id)
        finally:
            self.condition_combo.blockSignals(previous_block_state)
            self.summary_combo.blockSignals(previous_summary_block_state)
        selected_condition = (
            preferred_condition if preferred_condition in self._manifest_condition_groups else None
        )
        if selected_condition is None:
            first_group = next(iter(self._manifest_condition_groups.values()), None)
            selected_condition = first_group.condition_id if first_group is not None else ""
        self._selected_condition_id = selected_condition or ""
        if selected_condition:
            self._set_condition_combo_data(selected_condition)
        self._sync_source_map_selectors_enabled()

    def _select_first_condition_if_needed(self) -> None:
        first_group = next(iter(self._manifest_condition_groups.values()), None)
        if first_group is None:
            self._clear_activation_payload()
            return
        if self._selected_condition_id not in self._manifest_condition_groups:
            self._selected_condition_id = first_group.condition_id
        self._set_condition_combo_data(self._selected_condition_id)
        self._sync_summary_combo_for_selected_condition(preferred_summary=self._selected_summary_id)

    def _set_condition_combo_data(self, condition_id: str) -> None:
        for index in range(self.condition_combo.count()):
            if self.condition_combo.itemData(index) == condition_id:
                self.condition_combo.setCurrentIndex(index)
                return

    def _sync_summary_combo_for_selected_condition(self, *, preferred_summary: str | None = None) -> None:
        previous_block_state = self.summary_combo.blockSignals(True)
        try:
            self.summary_combo.clear()
            group = self._manifest_condition_groups.get(self._selected_condition_id)
            if group is None:
                self.summary_combo.addItem("No summary available", SOURCE_SUMMARY_DIRECT)
                self._selected_summary_id = SOURCE_SUMMARY_RAW_MEAN
            else:
                summary_ids = _ordered_source_summary_ids(group)
                for summary_id in summary_ids:
                    self.summary_combo.addItem(_source_summary_label(summary_id, getattr(self, "_selected_metric", METRIC_Z_SCORE)), summary_id)
                selected_summary = preferred_summary if preferred_summary in summary_ids else None
                if (getattr(self, "_group_comparison_enabled", False)
                        and preferred_summary and selected_summary is None):
                    # An absent cell must never change the requested comparison statistic.
                    self.summary_combo.addItem(f"{_source_summary_label(preferred_summary, getattr(self, '_selected_metric', METRIC_Z_SCORE))} (unavailable)", preferred_summary)
                    selected_summary = preferred_summary
                if selected_summary is None and SOURCE_SUMMARY_RAW_MEAN in summary_ids:
                    selected_summary = SOURCE_SUMMARY_RAW_MEAN
                if selected_summary is None and summary_ids:
                    selected_summary = summary_ids[0]
                if selected_summary is not None:
                    self._selected_summary_id = selected_summary
                    for index in range(self.summary_combo.count()):
                        if self.summary_combo.itemData(index) == selected_summary:
                            self.summary_combo.setCurrentIndex(index)
                            break
        finally:
            self.summary_combo.blockSignals(previous_block_state)
        self._sync_source_map_selectors_enabled()

    def _start_fsaverage_load(self, *, allow_fetch: bool) -> None:
        if self._mesh_thread is not None:
            return
        self.mesh_status.set_variant("info")
        self.mesh_status.setToolTip("")
        self.mesh_status.set_text(
            "Fetching/loading fsaverage through the FPVS Toolbox cache..."
            if allow_fetch
            else "Checking configured/root-local fsaverage cache..."
        )
        self._mri_anatomy_error = None

        thread = QThread(self)
        worker = FsaverageLoadWorker(allow_fetch=allow_fetch)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.loaded.connect(self._on_fsaverage_loaded)
        worker.failed.connect(self._on_fsaverage_failed)
        worker.mri_template_failed.connect(self._on_mri_template_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._mesh_load_finished)
        self._mesh_thread = thread
        self._mesh_worker = worker
        thread.start()

    @Slot(object)
    def _on_fsaverage_loaded(self, result: object) -> None:
        if self._closing_requested:
            return
        renderer = self.renderer
        if renderer is None or not isinstance(result, FsaverageMeshResult):
            return
        self._fsaverage_dir = result.fsaverage_dir
        self._mri_anatomy_cache = None
        self._mri_anatomy_cache_dir = None
        self._mri_slice_indices_cache = None
        self._mri_slice_indices_cache_key = None
        renderer.replace_brain_mesh(result.mesh, reset_camera=True)
        if hasattr(self, "_group_comparison_request_id"):
            self._invalidate_group_comparison()
        self._refresh_current_activation()
        self.mesh_status.set_variant("success")
        split_note = (
            f" Split view uses fsaverage {result.split_surface} hemispheres."
            if result.split_surface != result.surface
            else ""
        )
        shading_note = (
            f" Publication shading uses {result.split_shading_source}."
            if result.split_shading_source
            else ""
        )
        volume_context_note = (
            " 3D volume defaults to detailed cortical anatomy; Options offers "
            f"{result.mesh.volume_context.source_label} as an optional smooth shell."
            if result.mesh.volume_context is not None
            else " 3D volume uses detailed cortical anatomy; the optional smooth shell is unavailable."
        )
        self.mesh_status.set_text("fsaverage template anatomy")
        self.mesh_status.setToolTip(
            f"Using {result.source_label} mesh from cache ({result.triangle_count:,} triangles)."
            f"{split_note}{shading_note}{volume_context_note}"
        )
        self._ensure_default_project_zscore_maps()

    @Slot(str)
    def _on_fsaverage_failed(self, message: str) -> None:
        self._mri_render_request_id += 1
        self._mri_render_pending = None
        self._fsaverage_dir = None
        self._mri_anatomy_cache = None
        self._mri_anatomy_cache_dir = None
        self._mri_anatomy_error = message
        self._mri_slice_indices_cache = None
        self._mri_slice_indices_cache_key = None
        self.mesh_status.set_variant("warning")
        self.mesh_status.setToolTip("")
        self.mesh_status.set_text(f"Using synthetic fallback mesh. {message}")

    @Slot(str)
    def _on_mri_template_failed(self, message: str) -> None:
        self._mri_render_request_id += 1
        self._mri_render_pending = None
        self._mri_anatomy_cache = None
        self._mri_anatomy_cache_dir = None
        self._mri_anatomy_error = message
        self._mri_slice_indices_cache = None
        self._mri_slice_indices_cache_key = None
        logger.warning("loreta_mri_slice_anatomy_unavailable", extra={"error": message})
        if self._display_mode == DISPLAY_MODE_MRI_SLICES and self.mri_slice_view is not None:
            self.mri_slice_view.clear_slice_image(f"MRI slice anatomy unavailable: {message}")
        self._set_source_export_status(f"MRI slice anatomy unavailable: {message}", variant="warning")

    @Slot()
    def _mesh_load_finished(self) -> None:
        self._mesh_thread = None
        self._mesh_worker = None
        self._finish_deferred_close()
        self._sync_project_source_button()

    def _refresh_current_activation(self) -> None:
        renderer = self.renderer
        if renderer is None:
            return
        display_transform = renderer.mesh_display_transform()
        if display_transform is None:
            return
        if getattr(self, "_group_comparison_enabled", False):
            self._refresh_group_comparison()
            return
        manifest_entry = self._selected_manifest_entry()
        if manifest_entry is not None:
            self._render_manifest_condition(manifest_entry)
            return
        self._clear_activation_payload()

    def _render_manifest_condition(self, entry: PreparedSourceManifestEntry) -> None:
        renderer = self.renderer
        if renderer is None:
            return
        display_transform = renderer.mesh_display_transform()
        if display_transform is None:
            self._clear_activation_payload()
            self._set_source_export_status(
                "Imported source condition failed: no mesh transform is available.",
                variant="warning",
            )
            return
        try:
            payload = load_prepared_source_payload_json(entry.payload_path, display_transform=display_transform)
        except PreparedSourcePayloadImportError as exc:
            logger.warning(
                "loreta_manifest_condition_payload_failed",
                extra={"path": str(entry.payload_path), "condition": entry.condition_id, "error": str(exc)},
            )
            self._clear_activation_payload()
            self._set_source_export_status(f"Imported source condition failed: {exc}", variant="warning")
            return
        payload.metadata.update(
            {
                "manifest_condition_id": entry.condition_id,
                "manifest_condition_label": entry.label,
                "manifest_metadata": entry.metadata,
            }
        )
        self._set_activation_payload(payload)
        self._set_payload_display_status(payload)

    def _set_payload_display_status(self, payload: SourcePayload) -> None:
        if getattr(self, "_group_comparison_enabled", False):
            return
        if getattr(self, "_scale_error", None):
            self._set_source_export_status(self._scale_error, variant="warning")
            return
        if getattr(self, "_source_build_warning", None):
            self._set_source_export_status(self._source_build_warning, variant="warning")
            return
        underpowered_text = _underpowered_cluster_mask_status_text(payload)
        if underpowered_text is not None:
            self._set_source_export_status(underpowered_text, variant="warning")
            return
        cohort_text = _participant_cohort_status_text(payload)
        if _source_payload_uses_zscores(payload):
            status = _cluster_mask_display_status_text(
                payload,
                use_cluster_mask=getattr(self, "_use_cluster_mask", True),
            )
            if status is not None:
                message, variant = status
                if cohort_text is not None:
                    message = f"{cohort_text} {message}"
                self._set_source_export_status(message, variant=variant)
                return
        if _source_payload_uses_zscores(payload) and not payload_has_cluster_mask(payload):
            message = "Loaded unmasked source map. Rebuild z-score maps to add cluster masks."
            if cohort_text is not None:
                message = f"{cohort_text} {message}"
            self._set_source_export_status(
                message,
                variant="warning",
            )
            return
        message = "Loaded source map."
        if cohort_text is not None:
            message = f"{message} {cohort_text}"
        else:
            message = f"{message} Participant count is unavailable."
        self._set_source_export_status(message, variant="success")

    def _clear_activation_payload(self) -> None:
        self._mri_render_request_id += 1
        self._mri_render_pending = None
        self._mri_preview_cache = None
        renderer = self.renderer
        if renderer is None:
            return
        self._source_activation_payload = None
        self._current_activation_payload = None
        self._sync_display_mode_combo_options(None)
        if self.mri_slice_view is not None:
            self.mri_slice_view.clear_slice_image("MRI slices will appear after an eLORETA volume source map is loaded.")
        self._sync_activation_render_mode_controls()
        self._sync_viewport_display_widget()
        renderer.set_activation_payload(empty_source_payload("No source map loaded"))
        self._sync_figure_export_button()
        self.activation_scale_min_label.setText("")
        self.activation_scale_max_label.setText("")

    def _set_activation_payload(self, payload: SourcePayload, *, comparison_payload: bool = False) -> None:
        if getattr(self, "_group_comparison_enabled", False) and not comparison_payload:
            self._refresh_group_comparison()
            return
        self._mri_render_request_id += 1
        self._mri_render_pending = None
        renderer = self.renderer
        if renderer is None:
            return
        self._source_activation_payload = payload
        if not _display_mode_allowed_for_payload(payload, self._display_mode):
            self._display_mode = _preferred_display_mode_for_payload(payload)
        self._sync_display_mode_combo_options(payload)
        display_payload = _activation_display_payload(
            payload,
            transparent_mesh_display=self._display_mode in {DISPLAY_MODE_TRANSPARENT_MESH, DISPLAY_MODE_MRI_SLICES},
            use_cluster_mask=self._use_cluster_mask,
        )
        self._current_activation_payload = display_payload
        self._sync_activation_render_mode_controls()
        renderer.set_display_mode(self._display_mode, refresh=False)
        self._sync_viewport_display_widget()
        renderer.set_cortical_paint_cluster_mask_enabled(self._use_cluster_mask, refresh=False)
        vmin, vmax = self._resolve_activation_scalar_range(display_payload)
        renderer.set_activation_scalar_range(vmin, vmax, refresh=False)
        self._update_activation_scale_readout(vmin, vmax)
        if self._display_mode == DISPLAY_MODE_MRI_SLICES:
            self._render_mri_slice_payload(display_payload, scalar_range=(vmin, vmax))
            self._sync_figure_export_button()
            return
        renderer.set_activation_payload(
            display_payload,
            volume_support_points=(
                np.asarray(payload.points, dtype=float)
                if payload.kind == SOURCE_KIND_VOLUME_POINTS
                else None
            ),
            volume_support_valid_mask=(
                np.isfinite(payload.values) if payload.kind == SOURCE_KIND_VOLUME_POINTS else None
            ),
        )
        renderer.set_activation_opacity(self.activation_opacity_slider.value() / 100.0)
        renderer.set_activation_visible(self._activation_visible)
        self._sync_figure_export_button()

    def _render_mri_slice_payload(
        self,
        payload: SourcePayload,
        *,
        scalar_range: tuple[float, float],
        navigation: bool = False,
    ) -> None:
        renderer = self.renderer
        mri_view = self.mri_slice_view
        if renderer is None or mri_view is None or self._closing_requested:
            return
        if payload.kind != SOURCE_KIND_VOLUME_POINTS:
            mri_view.clear_slice_image("MRI slices require a volume source map.")
            return
        display_transform = renderer.mesh_display_transform()
        if display_transform is None or self._fsaverage_dir is None:
            mri_view.clear_slice_image("MRI slices require cached fsaverage anatomy.")
            return
        if self._mri_anatomy_error:
            mri_view.clear_slice_image(f"MRI anatomy unavailable: {self._mri_anatomy_error}")
            return
        navigation = (
            navigation
            and getattr(self, "_mri_render_context_payload", None) is payload
            and getattr(self, "_mri_render_reference_key", None) is not None
        )
        # Pointer movement changes only the cursor: keep file discovery, scale
        # resolution and reference selection out of the per-move UI path.
        if navigation:
            reference_key = self._mri_render_reference_key
            preview_figsize, preview_dpi = self._mri_preview_requested_settings
        else:
            cancel_drag = getattr(mri_view, "cancel_drag", None)
            if cancel_drag is not None:
                cancel_drag()
            self._mri_render_context_id = getattr(self, "_mri_render_context_id", 0) + 1
            self._mri_render_context_payload = payload
            self._mri_preview_cache = MriSlicePreviewCache()
            reference_key = self._mri_slice_reference_cache_key()
            self._mri_render_reference_key = reference_key
            preview_figsize, preview_dpi = self._mri_slice_preview_figure_settings()
        indices = self._mri_slice_indices_cache if reference_key == self._mri_slice_indices_cache_key else None
        self._mri_preview_requested_settings = (preview_figsize, preview_dpi)
        self._mri_preview_scalar_range = scalar_range
        reference_paths = tuple(
            group.entries_by_summary[self._selected_summary_id].payload_path
            for group in self._manifest_condition_groups.values()
            if self._selected_summary_id in group.entries_by_summary
        )
        if getattr(self, "_group_comparison_enabled", False) and getattr(self, "_descriptive_payloads", ()):
            reference_paths = ()
        self._mri_render_request_id += 1
        self._mri_render_pending = {
            "id": self._mri_render_request_id,
            "context_id": self._mri_render_context_id,
            "navigation": navigation,
            "reference_key": reference_key,
            "reference_paths": reference_paths,
            "use_cluster_mask": self._use_cluster_mask,
            "render_kwargs": {
                "payload": payload,
                "inspection_payload": self._source_activation_payload,
                "display_transform": display_transform,
                "fsaverage_dir": self._fsaverage_dir,
                "scalar_range": scalar_range,
                "label": self._selected_condition_label(),
                "activation_visible": self._activation_visible,
                "anatomy": self._mri_anatomy_cache if self._mri_anatomy_cache_dir == self._fsaverage_dir else None,
                "slice_indices": indices,
                "figsize": preview_figsize,
                "dpi": preview_dpi,
                "preview_cache": self._mri_preview_cache,
            },
        }
        self._start_pending_mri_render()

    def _start_pending_mri_render(self) -> None:
        if self._mri_render_thread is not None or self._mri_render_pending is None or self._closing_requested:
            return
        request, self._mri_render_pending = self._mri_render_pending, None
        render_kwargs = dict(request["render_kwargs"])
        render_kwargs["anatomy"] = (
            self._mri_anatomy_cache
            if self._mri_anatomy_cache_dir == render_kwargs["fsaverage_dir"] == self._fsaverage_dir
            else None
        )
        request = {**request, "render_kwargs": render_kwargs}
        thread = QThread(self)
        worker = MriSliceRenderWorker(request)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.rendered.connect(self._on_mri_slice_rendered)
        worker.failed.connect(self._on_mri_slice_render_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._mri_slice_render_finished)
        self._mri_render_thread, self._mri_render_worker = thread, worker
        self.export_figures_btn.setEnabled(False)
        thread.start()

    @Slot(object)
    def _on_mri_slice_rendered(self, completed: object) -> None:
        request, result, anatomy = completed
        if self._closing_requested or request["render_kwargs"]["fsaverage_dir"] != self._fsaverage_dir:
            return
        # A newer cursor/image request does not invalidate reusable native anatomy.
        self._mri_anatomy_cache = anatomy
        self._mri_anatomy_cache_dir = request["render_kwargs"]["fsaverage_dir"]
        if getattr(self, "_mri_drag_active", False) and request["id"] < self._mri_drag_first_request_id:
            return
        latest = request["id"] == self._mri_render_request_id
        intermediate_drag_frame = (
            getattr(self, "_mri_drag_active", False)
            and request.get("navigation", False)
            and request.get("context_id") == getattr(self, "_mri_render_context_id", None)
            and request["render_kwargs"].get("payload") is getattr(self, "_current_activation_payload", None)
            and self._display_mode == DISPLAY_MODE_MRI_SLICES
            and request["id"] > getattr(self, "_mri_render_last_applied_id", 0)
        )
        if not latest and not intermediate_drag_frame:
            return
        if latest:
            self._mri_slice_indices_cache = result.peak_voxel
            self._mri_slice_indices_cache_key = request["reference_key"]
        if self._display_mode == DISPLAY_MODE_MRI_SLICES and self.mri_slice_view is not None:
            self._mri_render_last_applied_id = request["id"]
            if latest:
                self.mri_slice_view.set_render_result(result)
            else:
                self.mri_slice_view.set_render_result(result, preserve_cursor=True)

    @Slot(int, str)
    def _on_mri_slice_render_failed(self, request_id: int, message: str) -> None:
        if request_id != self._mri_render_request_id or self._closing_requested:
            return
        logger.warning("loreta_mri_slice_render_failed", extra={"error": message})
        if self.mri_slice_view is not None:
            self.mri_slice_view.clear_slice_image(f"MRI slice render failed: {message}")
        self._set_source_export_status(f"MRI slice render failed: {message}", variant="warning")

    @Slot()
    def _mri_slice_render_finished(self) -> None:
        self._mri_render_thread = None
        self._mri_render_worker = None
        self._sync_figure_export_button()
        self._start_pending_mri_render()
        self._finish_deferred_close()

    @Slot(object)
    def _on_mri_slice_indices_requested(self, indices: object) -> None:
        if self._closing_requested or self._display_mode != DISPLAY_MODE_MRI_SLICES:
            return
        self._mri_slice_indices_cache = tuple(int(value) for value in indices)
        self._mri_slice_indices_cache_key = (
            getattr(self, "_mri_render_reference_key", None) or self._mri_slice_reference_cache_key()
        )
        if self._current_activation_payload is not None:
            scalar_range = self._mri_preview_scalar_range
            if scalar_range is None:
                scalar_range = self._resolve_activation_scalar_range(self._current_activation_payload)
            self._render_mri_slice_payload(
                self._current_activation_payload,
                scalar_range=scalar_range,
                navigation=True,
            )

    @Slot(bool)
    def _on_mri_drag_active_changed(self, active: bool) -> None:
        # The widget emits the release position before ending the gesture.
        # Leave its latest pending render intact; hide/clear must not enqueue
        # another render for a view that is being replaced or closed.
        self._mri_drag_active = (
            bool(active) and not self._closing_requested and self._display_mode == DISPLAY_MODE_MRI_SLICES
        )
        if self._mri_drag_active:
            # Earlier wheel/key requests may refer to a different fixed slice
            # than the plane captured by this gesture.
            self._mri_drag_first_request_id = self._mri_render_request_id + 1

    @Slot()
    def _reset_mri_slice_navigation(self) -> None:
        self._mri_slice_indices_cache = None
        self._mri_slice_indices_cache_key = None
        if self._current_activation_payload is not None and self._display_mode == DISPLAY_MODE_MRI_SLICES:
            self._render_mri_slice_payload(
                self._current_activation_payload,
                scalar_range=self._resolve_activation_scalar_range(self._current_activation_payload),
            )

    def _mri_slice_preview_figure_settings(self) -> tuple[tuple[float, float], int]:
        mri_view = self.mri_slice_view
        if mri_view is None:
            logical_width, logical_height = MRI_SLICE_PREVIEW_FALLBACK_PIXELS
            device_scale = 1.0
        else:
            size = mri_view.contentsRect().size()
            logical_width, logical_height = max(size.width(), 1), max(size.height(), 1)
            device_scale = min(max(float(mri_view.devicePixelRatioF()), 1.0), MRI_SLICE_PREVIEW_MAX_DEVICE_SCALE)
        sampling_scale = min(
            device_scale,
            MRI_SLICE_PREVIEW_MAX_PIXELS[0] / logical_width,
            MRI_SLICE_PREVIEW_MAX_PIXELS[1] / logical_height,
        )
        width = max(1, int(round(logical_width * sampling_scale)))
        height = max(1, int(round(logical_height * sampling_scale)))
        dpi = max(1, int(round(MRI_SLICE_PREVIEW_DPI * sampling_scale)))
        return (width / dpi, height / dpi), dpi

    def _mri_preview_resize_is_active(self) -> bool:
        return (
            not self._closing_requested
            and self._display_mode == DISPLAY_MODE_MRI_SLICES
            and self.mri_slice_view is not None and self.mri_slice_view.isVisible()
            and self._current_activation_payload is not None
            and self._mri_preview_scalar_range is not None
        )

    @Slot()
    def _schedule_mri_preview_resize(self) -> None:
        if self._mri_preview_resize_is_active():
            self._mri_preview_resize_timer.start()

    @Slot()
    def _render_mri_preview_after_resize(self) -> None:
        if not self._mri_preview_resize_is_active():
            return
        if self._mri_slice_preview_figure_settings() == self._mri_preview_requested_settings:
            return
        self._render_mri_slice_payload(
            self._current_activation_payload, scalar_range=self._mri_preview_scalar_range,
        )

    def _resolve_activation_scalar_range(self, payload: SourcePayload) -> tuple[float, float]:
        self._scale_error = None
        payloads = getattr(self, "_comparison_display_payloads", ()) or (payload,)
        try:
            return self._scalar_range_for_payloads(payloads)
        except (OSError, RuntimeError, ValueError, PreparedSourcePayloadImportError) as exc:
            if self.activation_scale_combo.currentData() != SCALE_SHARED:
                raise
            fallback = "both-group limits" if len(payloads) == 2 else "current-map limits"
            self._scale_error = f"Shared scale unavailable: {exc}. Using {fallback}."
            logger.warning("loreta_shared_scale_failed", extra={"error": str(exc)})
            previous = self.activation_scale_combo.blockSignals(True)
            self.activation_scale_combo.setCurrentIndex(self.activation_scale_combo.findData(SCALE_CURRENT))
            self.activation_scale_combo.blockSignals(previous)
            return self._scalar_range_for_payloads(payloads)

    def _scalar_range_for_payloads(self, payloads: tuple[SourcePayload, ...]) -> tuple[float, float]:
        mode = self.activation_scale_combo.currentData()
        signed = any(source_payload_is_signed(payload) for payload in payloads)
        if mode == SCALE_FIXED:
            return resolve_scalar_limits(
                np.empty(0), auto_scale=False,
                manual_min=self.activation_min_spin.value(),
                manual_max=self.activation_max_spin.value(),
                signed=signed,
            )
        descriptive = bool(getattr(self, "_group_comparison_enabled", False) and getattr(self, "_descriptive_payloads", ()))
        if mode == SCALE_SHARED and self._manifest_condition_groups and not descriptive:
            # Never silently compare a median with a fallback mean.
            selected = []
            candidates = getattr(self, "_group_comparison_candidates", None)
            if getattr(self, "_group_comparison_enabled", False) and candidates is not None:
                pair = self._group_comparison_pair
                selected = [
                    _activation_display_payload(candidate.payload, use_cluster_mask=self._use_cluster_mask)
                    for candidate in candidates
                    if candidate.summary_id == pair.summary_id
                    and candidate.method_signature == pair.left.method_signature
                ]
            else:
                for condition_id, group in self._manifest_condition_groups.items():
                    if self._selected_summary_id in group.entries_by_summary:
                        selected.append(self._condition_payload_for_export(condition_id))
            if selected:
                payloads = tuple(selected)
        chunks = [
            _activation_scale_values(
                payload,
                zscore_display_threshold=self._zscore_display_threshold,
                cortical_threshold_display=uses_cortical_surface_paint(payload),
                use_cluster_mask=self._use_cluster_mask,
            ).reshape(-1)
            for payload in payloads
        ]
        values = np.concatenate(chunks) if chunks else np.empty(0)
        return resolve_scalar_limits(values, auto_scale=True, signed=signed)

    def _apply_activation_scalar_range(self) -> None:
        renderer = self.renderer
        payload = self._current_activation_payload
        if renderer is None or payload is None:
            return
        vmin, vmax = self._resolve_activation_scalar_range(payload)
        if self._scale_error:
            self._set_source_export_status(self._scale_error, variant="warning")
        if self._display_mode == DISPLAY_MODE_MRI_SLICES:
            self._update_activation_scale_readout(vmin, vmax)
            self._render_mri_slice_payload(payload, scalar_range=(vmin, vmax))
            return
        renderer.set_activation_scalar_range(vmin, vmax)
        comparison = getattr(self, "_comparison_renderer", None)
        if comparison is not None:
            comparison.set_activation_scalar_range(vmin, vmax)
        self._update_activation_scale_readout(vmin, vmax)

    def _update_activation_scale_readout(self, vmin: float, vmax: float) -> None:
        self.activation_scale_min_label.setText(format_scalar_value(vmin))
        self.activation_scale_max_label.setText(format_scalar_value(vmax))
        payload = getattr(self, "_current_activation_payload", None)
        if hasattr(self, "activation_color_ramp"):
            colors = scalar_colors(signed=payload is not None and source_payload_is_signed(payload), smooth=False)
            self.activation_color_ramp.setStyleSheet(_activation_color_ramp_stylesheet(colors))

    def _has_close_workers(self) -> bool:
        return any((
            self._mesh_thread, self._source_export_thread,
            self._stats_ready_export_thread, self._mri_render_thread, self._source_discovery_thread,
            getattr(self, "_group_comparison_thread", None),
            getattr(self, "_comparison_figure_thread", None),
        ))

    def _finish_deferred_close(self) -> None:
        if self._closing_requested and not self._has_close_workers():
            self.close()

    def retire_from_workspace(self) -> None:
        """Delete this detached page after its last worker drains."""
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if not self._defer_close_for_workers():
            self.close()

    def _defer_close_for_workers(self) -> bool:
        self._mri_preview_resize_timer.stop()
        self._mri_drag_active = False
        self._mri_preview_cache = None
        if not self._has_close_workers():
            return False
        self._closing_requested = True
        self._mri_render_pending = None
        self._pending_source_map_rebuild = None
        self._source_discovery_pending = None
        self._cancel_source_map_build()
        return True

    def closeEvent(self, event) -> None:  # noqa: N802, ANN001
        if self._defer_close_for_workers():
            event.ignore()
            return
        self._release_group_comparison_renderer()
        renderer, self.renderer = self.renderer, None
        if renderer is not None:
            renderer.shutdown()
        super().closeEvent(event)
