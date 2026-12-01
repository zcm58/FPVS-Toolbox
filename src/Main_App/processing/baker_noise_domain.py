"""The frequency bins used by Baker et al.'s two-sided normalization."""
from __future__ import annotations

BAKER_TARGET_METRICS_METHOD = "baker_side_max_v1"
BAKER_ELIGIBILITY_VERSION = "project_filter_baker_side_max_v1"


def baker_target_method():
    from Main_App.processing.pipeline_plan import PipelineMethod

    return PipelineMethod("target_metrics", BAKER_TARGET_METRICS_METHOD,
                          "Baker et al. · remove each side’s maximum", _compute_target_metrics)


def _compute_target_metrics(*args, **kwargs):
    from Tools.Stats.analysis.baker_noise import compute_baker_target_metrics

    return compute_baker_target_metrics(*args, **kwargs)


def baker_candidate_bins(target: int, bin_count: int) -> tuple[int, ...]:
    """Return source indices in order, respecting the authors' one-sided edges."""
    if not 0 <= target < bin_count:
        return ()
    left = range(max(0, target - 12), target - 1)
    right = range(target + 2, min(bin_count, target + 13))
    if target < 3:
        return tuple(right)
    if target >= bin_count - 3:
        return tuple(left)
    return (*left, *right)
