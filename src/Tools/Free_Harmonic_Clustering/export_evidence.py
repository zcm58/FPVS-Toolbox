"""Shared FHC result validation, cluster tables, map artifacts and provenance."""

from __future__ import annotations

from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable

import numpy as np

from .export_bundle import check_export_cancelled, project_relative_path, write_manifest
from .models import ClusterPermutationResult, ClusterRecord, CohortWorkbook, FreeHarmonicInputError, PreparedContrast
from .visualization import ClusterMapData


def validate_source_workbook(record: CohortWorkbook, project_root: Path) -> str:
    source = Path(record.source_path).expanduser().resolve(strict=False)
    actual = project_relative_path(source, project_root, label="Source workbook").as_posix()
    provided_text = str(record.project_relative_path).strip().replace("\\", "/")
    provided_posix = PurePosixPath(provided_text)
    provided_windows = PureWindowsPath(provided_text)
    if (
        not provided_text
        or provided_posix.is_absolute()
        or provided_windows.is_absolute()
        or bool(provided_windows.drive)
        or ".." in provided_posix.parts
    ):
        raise FreeHarmonicInputError("Source workbook provenance must use a project-relative path.")
    normalized = provided_posix.as_posix()
    if normalized.casefold() != actual.casefold():
        raise FreeHarmonicInputError(
            "Source workbook path and project-relative provenance do not match: "
            f"{record.participant_id} / {record.condition}."
        )
    return actual


def validate_result(prepared: PreparedContrast, result: ClusterPermutationResult) -> None:
    if result.design is not prepared.request.design:
        raise ValueError("Prepared contrast and cluster result designs do not match.")
    if result.sensor_adjacency_version != prepared.method.sensor_adjacency_version:
        raise ValueError("Prepared method and cluster result spatial adjacency versions do not match.")
    expected_shape = (len(prepared.sensor_names), len(prepared.harmonics_hz))
    if result.observed_t.shape != expected_shape:
        raise ValueError(f"Cluster result shape must be {expected_shape}; got {result.observed_t.shape}.")
    labels = np.asarray(result.cluster_labels, dtype=np.int64)
    records = {cluster.cluster_id: cluster for cluster in result.clusters}
    if len(records) != len(result.clusters):
        raise ValueError("Cluster IDs must be unique.")
    observed_ids = {int(value) for value in np.unique(labels) if int(value) != 0}
    if observed_ids != set(records):
        raise ValueError("Cluster labels and cluster records contain different IDs.")
    flat_labels = labels.reshape(-1)
    occupied: set[int] = set()
    sensor_count, harmonic_count = expected_shape
    for cluster in result.clusters:
        _validate_cluster_record(
            cluster,
            flat_labels=flat_labels,
            sensor_count=sensor_count,
            harmonic_count=harmonic_count,
            occupied=occupied,
        )


def _validate_cluster_record(
    cluster: ClusterRecord,
    *,
    flat_labels: np.ndarray,
    sensor_count: int,
    harmonic_count: int,
    occupied: set[int],
) -> None:
    nodes = tuple(cluster.node_indices)
    sensors = tuple(cluster.sensor_indices)
    harmonics = tuple(cluster.harmonic_indices)
    if not (len(nodes) == len(sensors) == len(harmonics)):
        raise ValueError("Cluster node, sensor, and harmonic indices must align.")
    if len(set(nodes)) != len(nodes) or occupied.intersection(nodes):
        raise ValueError("Cluster node membership must be unique across clusters.")
    node_count = sensor_count * harmonic_count
    for node, sensor, harmonic in zip(nodes, sensors, harmonics, strict=True):
        if node >= node_count or sensor >= sensor_count or harmonic >= harmonic_count:
            raise ValueError("Cluster membership index exceeds the result tensor.")
        expected_node = sensor * harmonic_count + harmonic
        if node != expected_node or int(flat_labels[node]) != cluster.cluster_id:
            raise ValueError("Cluster membership does not match sensor-major labels.")
    occupied.update(nodes)


def cluster_summary_rows(
    prepared: PreparedContrast,
    result: ClusterPermutationResult,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for cluster in sorted(result.clusters, key=lambda item: item.cluster_id):
        effect_audit = _cluster_effect_audit(prepared, cluster)
        sensors = tuple(dict.fromkeys(prepared.sensor_names[index] for index in cluster.sensor_indices))
        orders = tuple(dict.fromkeys(int(prepared.harmonic_orders[index]) for index in cluster.harmonic_indices))
        frequencies = tuple(dict.fromkeys(float(prepared.harmonics_hz[index]) for index in cluster.harmonic_indices))
        rows.append(
            {
                "cluster_id": cluster.cluster_id,
                "sign": cluster.sign,
                "mass": cluster.mass,
                "p_value": cluster.p_value,
                "conservative_p_value": cluster.conservative_p_value,
                "adjusted_two_sided_p_value": cluster.adjusted_two_sided_p_value,
                "tie_count": cluster.tie_count,
                "p_ci_low": cluster.p_ci_low,
                "p_ci_high": cluster.p_ci_high,
                "confidence_interval_straddles_alpha": (cluster.confidence_interval_straddles_alpha),
                "significant_cluster_level": cluster.significant,
                "node_count": len(cluster.node_indices),
                "n_a": len(prepared.participant_ids_a),
                "n_b": len(prepared.participant_ids_b),
                "arm_a_normalized_cluster_node_mean": effect_audit["arm_a_mean"],
                "arm_b_normalized_cluster_node_mean": effect_audit["arm_b_mean"],
                "arm_a_minus_b_raw_difference": effect_audit["difference"],
                "arm_a_minus_b_normalized_difference": effect_audit["difference"],
                "effect_denominator_sd": effect_audit["denominator_sd"],
                "effect_denominator_kind": effect_audit["denominator_kind"],
                "effect_direction": effect_audit["direction"],
                "effect_size_direction": effect_audit["direction"],
                "descriptive_effect_label": ("post-selection/shape-dependent normalized cluster-node mean"),
                "effect_value_scale": ("participant-arm L2-normalized sensor x retained-harmonic tensor"),
                "sensor_count": len(sensors),
                "harmonic_count": len(orders),
                "sensors": "|".join(sensors),
                "harmonic_orders": "|".join(str(value) for value in orders),
                "harmonics_hz": "|".join(f"{value:g}" for value in frequencies),
                "effect_size": "" if cluster.effect_size is None else cluster.effect_size,
                "effect_size_kind": cluster.effect_size_kind or "",
            }
        )
    return rows


def _cluster_effect_audit(
    prepared: PreparedContrast,
    cluster: ClusterRecord,
) -> dict[str, object]:
    nodes = np.asarray(cluster.node_indices, dtype=np.int64)
    arm_a = np.asarray(prepared.values_a).reshape(len(prepared.values_a), -1)[:, nodes]
    arm_b = np.asarray(prepared.values_b).reshape(len(prepared.values_b), -1)[:, nodes]
    participant_means_a = np.mean(arm_a, axis=1)
    participant_means_b = np.mean(arm_b, axis=1)
    mean_a = float(np.mean(participant_means_a))
    mean_b = float(np.mean(participant_means_b))
    difference = mean_a - mean_b
    if prepared.request.design.value == "paired_conditions":
        denominator_kind = "paired_difference_sd"
        denominator = float(np.std(participant_means_a - participant_means_b, ddof=1))
    else:
        denominator_kind = "pooled_within_arm_sd"
        n_a = participant_means_a.size
        n_b = participant_means_b.size
        variance_a = float(np.var(participant_means_a, ddof=1))
        variance_b = float(np.var(participant_means_b, ddof=1))
        denominator = float(np.sqrt(((n_a - 1) * variance_a + (n_b - 1) * variance_b) / (n_a + n_b - 2)))
    if not np.isfinite(denominator):
        raise ValueError("Cluster descriptive effect denominator must be finite.")
    if difference > 0.0:
        direction = "arm_a_greater"
    elif difference < 0.0:
        direction = "arm_b_greater"
    else:
        direction = "no_direction"
    return {
        "arm_a_mean": mean_a,
        "arm_b_mean": mean_b,
        "difference": difference,
        "denominator_sd": denominator,
        "denominator_kind": denominator_kind,
        "direction": direction,
    }


def cluster_membership_rows(
    prepared: PreparedContrast,
    result: ClusterPermutationResult,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for cluster in sorted(result.clusters, key=lambda item: item.cluster_id):
        for node, sensor, harmonic in zip(
            cluster.node_indices,
            cluster.sensor_indices,
            cluster.harmonic_indices,
            strict=True,
        ):
            rows.append(
                {
                    "cluster_id": cluster.cluster_id,
                    "sign": cluster.sign,
                    "node_index": node,
                    "sensor_index": sensor,
                    "sensor": prepared.sensor_names[sensor],
                    "harmonic_index": harmonic,
                    "harmonic_order": int(prepared.harmonic_orders[harmonic]),
                    "harmonic_hz": float(prepared.harmonics_hz[harmonic]),
                    "observed_t": float(result.observed_t[sensor, harmonic]),
                    "cluster_mass": cluster.mass,
                    "cluster_p_value": cluster.p_value,
                    "cluster_significant": cluster.significant,
                }
            )
    return rows


def node_statistic_rows(
    prepared: PreparedContrast,
    result: ClusterPermutationResult,
) -> list[dict[str, object]]:
    cluster_by_id = {cluster.cluster_id: cluster for cluster in result.clusters}
    rows: list[dict[str, object]] = []
    harmonic_count = len(prepared.harmonics_hz)
    for sensor_index, sensor in enumerate(prepared.sensor_names):
        for harmonic_index, harmonic_hz in enumerate(prepared.harmonics_hz):
            cluster_id = int(result.cluster_labels[sensor_index, harmonic_index])
            cluster = cluster_by_id.get(cluster_id)
            rows.append(
                {
                    "node_index": sensor_index * harmonic_count + harmonic_index,
                    "sensor_index": sensor_index,
                    "sensor": sensor,
                    "harmonic_index": harmonic_index,
                    "harmonic_order": int(prepared.harmonic_orders[harmonic_index]),
                    "harmonic_hz": float(harmonic_hz),
                    "observed_t": float(result.observed_t[sensor_index, harmonic_index]),
                    "cluster_id": cluster_id,
                    "cluster_sign": "" if cluster is None else cluster.sign,
                    "cluster_p_value": "" if cluster is None else cluster.p_value,
                    "cluster_significant": "" if cluster is None else cluster.significant,
                    "pointwise_significance_claimed": False,
                }
            )
    return rows


def source_workbook_rows(
    prepared: PreparedContrast,
    project_root: Path,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for record in prepared.source_workbooks:
        project_relative_path = validate_source_workbook(record, project_root)
        source_stat = Path(record.source_path).stat()
        rows.append(
            {
                "arm": record.arm,
                "arm_label": record.arm_label,
                "participant_id": record.participant_id,
                "condition": record.condition,
                "group_id": record.group_id or "",
                "group_label": record.group_label or "",
                "project_relative_path": project_relative_path,
                "source_size_bytes": int(source_stat.st_size),
                "source_mtime_ns": int(source_stat.st_mtime_ns),
                "header_read_seconds": record.header_read_seconds,
                "amplitude_read_seconds": record.amplitude_read_seconds,
            }
        )
    return rows


def dependency_version(distribution: str) -> str | None:
    try:
        return package_version(distribution)
    except PackageNotFoundError:
        return None


def frequency_plan_manifest(prepared: PreparedContrast) -> dict[str, object]:
    plan = prepared.frequency_plan
    target_frequencies = plan.selected_frequencies_hz[plan.target_selected_indices]
    target_errors = target_frequencies - plan.candidate_harmonics_hz
    return {
        "electrode_column": plan.electrode_column,
        "selected_index_basis": "zero-based selected_frequency_columns",
        "noise_window_rule": ("physical +/- half-width inclusive; target and immediate adjacent FFT bins excluded"),
        "frequency_resolution_hz": plan.frequency_resolution_hz,
        "grid_fingerprint": plan.grid_fingerprint,
        "selected_columns_fingerprint": plan.selected_columns_fingerprint,
        "full_frequency_column_count": len(plan.full_frequency_columns),
        "selected_frequency_column_count": len(plan.selected_frequency_columns),
        "selected_frequency_columns": list(plan.selected_frequency_columns),
        "selected_frequencies_hz": [float(value) for value in plan.selected_frequencies_hz],
        "candidate_orders": [int(value) for value in plan.candidate_orders],
        "candidate_harmonics_hz": [float(value) for value in plan.candidate_harmonics_hz],
        "excluded_base_orders": [int(value) for value in plan.excluded_base_orders],
        "excluded_base_harmonics_hz": [float(value) for value in plan.excluded_base_harmonics_hz],
        "target_selected_indices": [int(value) for value in plan.target_selected_indices],
        "noise_selected_indices": [[int(value) for value in row] for row in plan.noise_selected_indices],
        "target_bin_frequencies_hz": [float(value) for value in target_frequencies],
        "target_frequency_errors_hz": [float(value) for value in target_errors],
    }


def export_cluster_maps(
    data: ClusterMapData,
    output_directory: Path,
    *,
    cancel_check: Callable[[], bool] | None,
) -> tuple[Path, ...]:
    """Write descriptive maps inside the caller's unpublished staging tree."""

    from .render_cluster_maps import cluster_map_caption, export_cluster_map_figures

    check_export_cancelled(cancel_check)
    output_directory.mkdir(parents=True, exist_ok=False)
    figure_paths = export_cluster_map_figures(data, output_directory, cancel_check=cancel_check)
    check_export_cancelled(cancel_check)
    metadata_path = output_directory / "cluster_maps.json"
    write_manifest(
        metadata_path,
        {
            "schema_version": 1,
            "purpose": "descriptive harmonic slices of existing FHC clusters",
            "run_label": data.run_label,
            "arm_a_label": data.arm_a_label,
            "arm_b_label": data.arm_b_label,
            "value_label": data.value_label,
            "background": (
                "Analyzed arm-mean A-minus-B difference; paired subtraction "
                "precedes averaging for paired runs."
            ),
            "sensor_names": list(data.sensor_names),
            "harmonic_orders": list(data.harmonic_orders),
            "harmonics_hz": list(data.harmonics_hz),
            "mean_difference": data.mean_difference.tolist(),
            "cluster_labels": data.cluster_labels.tolist(),
            "clusters": [asdict(cluster) for cluster in data.clusters],
            "symmetric_color_limit": data.color_limit,
            "multiplicity_note": data.multiplicity_note,
            "caption": cluster_map_caption(data),
            "figures": [path.relative_to(output_directory).as_posix() for path in figure_paths],
            "pointwise_significance_claimed": False,
            "reselected_or_reclustered": False,
        },
    )
    return (*figure_paths, metadata_path)
