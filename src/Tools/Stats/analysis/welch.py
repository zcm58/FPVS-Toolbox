"""Welch estimates, intervals and effect sizes for independent samples."""

import numpy as np
from scipy import stats


def _hedges_g(
    mean_difference: float,
    *,
    n_a: int,
    n_b: int,
    variance_a: float,
    variance_b: float,
) -> float:
    """Return signed small-sample-corrected standardized mean difference."""

    pooled_df = n_a + n_b - 2
    if pooled_df <= 0:
        return np.nan
    pooled_variance = (
        (n_a - 1) * variance_a + (n_b - 1) * variance_b
    ) / pooled_df
    if not np.isfinite(pooled_variance) or pooled_variance <= 0.0:
        return np.nan
    cohen_d = mean_difference / np.sqrt(pooled_variance)
    correction = 1.0 - (3.0 / (4.0 * pooled_df - 1.0))
    return float(correction * cohen_d)


def welch_statistics(
    values_a: np.ndarray,
    values_b: np.ndarray,
    *,
    alpha: float,
    visit_changes: bool = False,
) -> dict[str, object]:
    """Compare two samples; visit-change reports use paired-count and delta labels."""
    n_a = int(values_a.size)
    n_b = int(values_b.size)
    mean_a = float(np.mean(values_a)) if n_a else np.nan
    mean_b = float(np.mean(values_b)) if n_b else np.nan
    sd_a = float(np.std(values_a, ddof=1)) if n_a >= 2 else np.nan
    sd_b = float(np.std(values_b, ddof=1)) if n_b >= 2 else np.nan
    difference = mean_a - mean_b if n_a and n_b else np.nan
    if visit_changes:
        row = {
            "n_pairs_group_a": n_a, "mean_delta_group_a": mean_a, "sd_delta_group_a": sd_a,
            "n_pairs_group_b": n_b, "mean_delta_group_b": mean_b, "sd_delta_group_b": sd_b,
            "estimate_delta_difference_group_a_minus_group_b": difference,
            "standard_error": np.nan,
        }
    else:
        row = {
            "n_group_a": n_a, "mean_group_a": mean_a, "sd_group_a": sd_a,
            "n_group_b": n_b, "mean_group_b": mean_b, "sd_group_b": sd_b,
            "mean_difference_a_minus_b": difference,
        }
    row.update({
        "welch_t": np.nan,
        "welch_df": np.nan,
        "p_raw": np.nan,
        "ci_difference_low": np.nan,
        "ci_difference_high": np.nan,
        "hedges_g": np.nan,
        "inference_status": "not_estimable",
        "status_code": "insufficient_complete_pairs" if visit_changes else "insufficient_group_n",
    })
    if n_a < 2 or n_b < 2:
        return row
    variance_a = sd_a**2
    variance_b = sd_b**2
    variance_term_a = variance_a / n_a
    variance_term_b = variance_b / n_b
    standard_error_squared = variance_term_a + variance_term_b
    if not np.isfinite(standard_error_squared) or standard_error_squared <= 0.0:
        row["status_code"] = "zero_or_invalid_standard_error"
        return row
    denominator = (
        (variance_term_a**2) / (n_a - 1)
        + (variance_term_b**2) / (n_b - 1)
    )
    if not np.isfinite(denominator) or denominator <= 0.0:
        row["status_code"] = "invalid_welch_degrees_of_freedom"
        return row
    welch_df = (standard_error_squared**2) / denominator
    standard_error = np.sqrt(standard_error_squared)
    if visit_changes:
        standard_error = float(standard_error)
    welch_t = difference / standard_error
    p_raw = float(2.0 * stats.t.sf(abs(welch_t), df=welch_df))
    critical = float(stats.t.ppf(1.0 - alpha / 2.0, df=welch_df))
    margin = critical * standard_error
    values = (welch_t, welch_df, p_raw, difference - margin, difference + margin)
    if not all(np.isfinite(value) for value in values):
        row["status_code"] = "invalid_welch_result"
        return row
    if visit_changes:
        row["standard_error"] = standard_error
    row.update(
        {
            "welch_t": float(welch_t),
            "welch_df": float(welch_df),
            "p_raw": p_raw,
            "ci_difference_low": float(difference - margin),
            "ci_difference_high": float(difference + margin),
            "hedges_g": _hedges_g(
                difference,
                n_a=n_a,
                n_b=n_b,
                variance_a=variance_a,
                variance_b=variance_b,
            ),
            "inference_status": "estimated",
            "status_code": "ok",
        }
    )
    return row
