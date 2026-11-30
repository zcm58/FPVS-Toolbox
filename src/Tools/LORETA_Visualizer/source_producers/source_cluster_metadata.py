"""Prepared cluster-mask fields shared by surface and volume source producers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Protocol

from operator import attrgetter

import numpy as np

from .inference_qualification import source_inference_qualification_metadata
from .source_space_statistics import SourceSpaceClusterPermutationResult, cluster_inference_metadata

if TYPE_CHECKING:
    from .l2_mne_hauk_zscore import L2MNEHaukClusterPermutationResult


class ClusterConfig(Protocol):
    cluster_mask_enabled: bool
    metadata: Mapping[str, Any]


CLUSTER_MASK_STATUS_DISABLED = "disabled"
CLUSTER_MASK_STATUS_INSUFFICIENT_PARTICIPANTS = "insufficient_participants"


_SURFACE_DISPLAY = {
    "cluster_mask_publication_alignment": "Hauk-informed exploratory sign-flip mask; spectral-null calibration unverified",
    "cluster_mask_note": (
        "Renderer uses this producer-computed source-space mask as the primary "
        "exploratory L2-MNE display mask; spectral-null error control remains unverified."
    ),
}
_VOLUME_DISPLAY = {
    "cluster_mask_source_space_kind": "volume",
    "cluster_adjacency_source": "mne.spatial_src_adjacency_or_equivalent",
    "cluster_mask_publication_alignment": "Hauk-informed exploratory sign-flip strategy; spectral-null calibration unverified",
    "cluster_mask_note": (
        "Renderer uses this producer-computed source-space mask as the primary "
        "exploratory eLORETA volume display mask; spectral-null error control remains unverified."
    ),
}


def cluster_payload_metadata(
    cluster_result: L2MNEHaukClusterPermutationResult | SourceSpaceClusterPermutationResult | None,
    *,
    config: ClusterConfig,
    participant_count: int | None,
    volume: bool,
    method_label: Callable[[str], str],
) -> dict[str, Any]:
    if not config.cluster_mask_enabled:
        return {
            "cluster_mask": CLUSTER_MASK_STATUS_DISABLED,
            "cluster_mask_primary_display": False,
            "cluster_mask_method": "none",
        }
    if cluster_result is None:
        if participant_count is not None and int(participant_count) < 2:
            return {
                "cluster_mask": "none",
                "cluster_mask_status": CLUSTER_MASK_STATUS_INSUFFICIENT_PARTICIPANTS,
                "cluster_mask_primary_display": False,
                "cluster_mask_method": "none",
                "cluster_mask_requested": True,
                "cluster_mask_participant_count": int(participant_count),
                "cluster_mask_minimum_participant_count": 2,
                "cluster_mask_unavailable_reason": (
                    "At least two participant maps are required for a one-sample "
                    "cluster permutation test."
                ),
            }
        return {
            "cluster_mask": "none",
            "cluster_mask_primary_display": False,
            "cluster_mask_method": "none",
        }
    retained = np.flatnonzero(cluster_result.mask).astype(int)
    significant_clusters = cluster_result.significant_clusters
    if volume:
        display = _VOLUME_DISPLAY
        index_key, count_key = "cluster_mask_source_indices", "cluster_mask_source_index_count"
        size_key, indices = "source_count", attrgetter("source_indices")
    else:
        display = _SURFACE_DISPLAY
        index_key, count_key = "cluster_mask_vertex_indices", "cluster_mask_vertex_count"
        size_key, indices = "vertex_count", attrgetter("vertex_indices")
    return {
        "cluster_mask": "source_space_cluster_permutation",
        "cluster_mask_status": cluster_result.status,
        **cluster_inference_metadata(cluster_result),
        **source_inference_qualification_metadata(config.metadata.get("harmonic_selection")),
        "cluster_mask_primary_display": True,
        "cluster_mask_method": method_label(cluster_result.tail),
        **display,
        index_key: [int(index) for index in retained],
        count_key: int(len(retained)),
        "cluster_mask_source_count": int(len(cluster_result.mask)),
        "cluster_forming_statistic": "one_sample_t_against_zero",
        "cluster_forming_tail": cluster_result.tail,
        "cluster_forming_p_value": float(cluster_result.cluster_forming_p_value),
        "cluster_forming_threshold": float(cluster_result.cluster_forming_threshold),
        "cluster_alpha": float(cluster_result.cluster_alpha),
        "cluster_permutation_count": int(cluster_result.permutation_count),
        "cluster_permutation_seed": int(cluster_result.permutation_seed),
        "cluster_candidate_count": int(len(cluster_result.clusters)),
        "cluster_significant_cluster_count": int(len(significant_clusters)),
        "cluster_significant_clusters": [
            {
                "cluster_id": int(cluster.cluster_id),
                "tail": str(cluster.tail),
                size_key: len(indices(cluster)),
                "cluster_mass": float(cluster.cluster_mass),
                "p_value": float(cluster.p_value),
            }
            for cluster in significant_clusters
        ],
    }


def cluster_manifest_entry_metadata(
    cluster_result: L2MNEHaukClusterPermutationResult | SourceSpaceClusterPermutationResult | None,
    *,
    config: ClusterConfig,
    participant_count: int,
    count_field: str,
) -> dict[str, Any]:
    if not config.cluster_mask_enabled:
        return {
            "cluster_mask": CLUSTER_MASK_STATUS_DISABLED,
            "cluster_mask_status": CLUSTER_MASK_STATUS_DISABLED,
            count_field: 0,
            "cluster_significant_cluster_count": 0,
        }
    if cluster_result is None:
        if int(participant_count) < 2:
            return {
                "cluster_mask": "none",
                "cluster_mask_status": CLUSTER_MASK_STATUS_INSUFFICIENT_PARTICIPANTS,
                "cluster_mask_requested": True,
                "cluster_mask_participant_count": int(participant_count),
                "cluster_mask_minimum_participant_count": 2,
                count_field: 0,
                "cluster_significant_cluster_count": 0,
            }
        return {
            "cluster_mask": "none",
            count_field: 0,
            "cluster_significant_cluster_count": 0,
        }
    return {
        "cluster_mask": "source_space_cluster_permutation",
        "cluster_mask_status": cluster_result.status,
        **cluster_inference_metadata(cluster_result),
        **source_inference_qualification_metadata(config.metadata.get("harmonic_selection")),
        count_field: int(np.count_nonzero(cluster_result.mask)),
        "cluster_mask_source_count": int(len(cluster_result.mask)),
        "cluster_significant_cluster_count": int(len(cluster_result.significant_clusters)),
        "cluster_forming_p_value": float(cluster_result.cluster_forming_p_value),
        "cluster_forming_tail": cluster_result.tail,
        "cluster_forming_threshold": float(cluster_result.cluster_forming_threshold),
        "cluster_alpha": float(cluster_result.cluster_alpha),
        "cluster_permutation_count": int(cluster_result.permutation_count),
    }


def cluster_mask_status(
    cluster_result: L2MNEHaukClusterPermutationResult | SourceSpaceClusterPermutationResult | None,
    *,
    config: ClusterConfig,
    participant_count: int,
) -> str:
    if not config.cluster_mask_enabled:
        return CLUSTER_MASK_STATUS_DISABLED
    if cluster_result is not None:
        return str(cluster_result.status)
    if int(participant_count) < 2:
        return CLUSTER_MASK_STATUS_INSUFFICIENT_PARTICIPANTS
    return "not_computed"
