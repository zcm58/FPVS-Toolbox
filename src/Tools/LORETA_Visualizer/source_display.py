"""Prepare source values and MRI plane references for preview and publication."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .cortical_paint import payload_cluster_mask, source_payload_uses_zscores, uses_cortical_surface_paint
from .prepared_payload_importer import load_prepared_source_payload_json
from .source_payloads import (
    SOURCE_KIND_VOLUME_POINTS, SourcePayload, filter_source_payload_by_mask,
    filter_source_payload_values_above, make_source_payload, source_payload_is_signed,
)
from .transforms import MeshDisplayTransform


def activation_display_payload(
    payload: SourcePayload,
    *,
    transparent_mesh_display: bool = False,
    use_cluster_mask: bool = True,
) -> SourcePayload:
    if source_payload_is_signed(payload):
        return payload
    if source_payload_uses_zscores(payload) and (
        transparent_mesh_display or not uses_cortical_surface_paint(payload)
    ):
        if use_cluster_mask:
            cluster_mask = payload_cluster_mask(payload)
            if cluster_mask is not None and np.any(cluster_mask):
                return filter_source_payload_by_mask(payload, cluster_mask, filter_label="cluster_mask")
        return filter_source_payload_values_above(payload, threshold=0.0)
    return payload


def load_mri_reference_payload(
    paths: tuple[Path, ...], display_transform: MeshDisplayTransform, *, use_cluster_mask: bool,
) -> SourcePayload | None:
    """Combine visible points from the eligible volume maps for MRI plane selection."""
    points, values = [], []
    for path in paths:
        payload = load_prepared_source_payload_json(path, display_transform=display_transform)
        if payload.kind != SOURCE_KIND_VOLUME_POINTS:
            continue
        displayed = activation_display_payload(payload, transparent_mesh_display=True, use_cluster_mask=use_cluster_mask)
        if len(displayed.points):
            points.append(displayed.points)
            values.append(displayed.values)
    if not points:
        return None
    return make_source_payload(
        points=np.vstack(points), values=np.concatenate(values), kind=SOURCE_KIND_VOLUME_POINTS,
        label="MRI plane reference", normalize_values=False,
    )
