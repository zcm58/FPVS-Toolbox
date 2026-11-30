from __future__ import annotations

import pytest
from scipy.stats import f, ncf, nct, t

from Tools.Sensitivity_Analysis.calculator import (
    calculate_paired_ttest_sensitivity,
    calculate_rm_anova_sensitivity,
    interpret_cohens_d,
    interpret_cohens_f,
)


def test_paired_ttest_matches_reference_solution() -> None:
    result = calculate_paired_ttest_sensitivity(
        sample_size=24,
        power=0.80,
        alpha=0.05,
        alternative="two-sided",
    )

    assert result.effect_metric == "Cohen's dz"
    assert result.effect_size == pytest.approx(0.5971839033)
    assert result.magnitude == "Medium"
    assert result.equivalent_eta_squared is None
    assert "N = 24" in result.reporting_text


def test_rm_anova_returns_f_and_equivalent_eta_squared() -> None:
    result = calculate_rm_anova_sensitivity(
        sample_size=24,
        measurements=2,
        power=0.80,
        alpha=0.05,
        correlation=0.50,
        epsilon=1.0,
    )

    assert result.effect_metric == "Cohen's f"
    assert result.effect_size == pytest.approx(0.2985920501)
    assert result.equivalent_eta_squared == pytest.approx(0.0818589010)
    assert result.magnitude == "Medium"


@pytest.mark.parametrize(
    ("effect_size", "expected"),
    [
        (0.19, "Below small"),
        (0.20, "Small"),
        (0.50, "Medium"),
        (0.80, "Large"),
    ],
)
def test_cohens_d_interpretation_boundaries(
    effect_size: float,
    expected: str,
) -> None:
    assert interpret_cohens_d(effect_size) == expected


@pytest.mark.parametrize(
    ("effect_size", "expected"),
    [
        (0.09, "Below small"),
        (0.10, "Small"),
        (0.25, "Medium"),
        (0.40, "Large"),
    ],
)
def test_cohens_f_interpretation_boundaries(
    effect_size: float,
    expected: str,
) -> None:
    assert interpret_cohens_f(effect_size) == expected


def test_rm_anova_rejects_invalid_design_assumptions() -> None:
    with pytest.raises(ValueError, match="Average correlation"):
        calculate_rm_anova_sensitivity(
            sample_size=24,
            measurements=3,
            correlation=-0.50,
        )

    with pytest.raises(ValueError, match="Epsilon"):
        calculate_rm_anova_sensitivity(
            sample_size=24,
            measurements=4,
            epsilon=0.20,
        )


@pytest.mark.parametrize("participants", [3, 24, 100_000])
@pytest.mark.parametrize("alternative", ["two-sided", "larger"])
def test_extreme_paired_design_reaches_requested_power(participants, alternative):
    alpha, power = 0.001, 0.99
    result = calculate_paired_ttest_sensitivity(
        sample_size=participants, power=power, alpha=alpha, alternative=alternative,
    )
    df = participants - 1
    nc = participants**0.5 * result.effect_size
    if alternative == "two-sided":
        achieved = ncf.sf(f.isf(alpha, 1, df), 1, df, nc**2)
    else:
        achieved = nct.sf(t.isf(alpha, df), df, nc)
    assert achieved == pytest.approx(power, abs=1e-5)


def test_small_repeated_design_can_require_large_effect():
    result = calculate_rm_anova_sensitivity(sample_size=3)
    achieved = ncf.sf(f.isf(0.05, 1, 2), 1, 2, 12 * result.effect_size**2)
    assert achieved == pytest.approx(0.80)


def test_large_repeated_design_retains_forward_power_precision():
    n, measurements, correlation = 100_000, 10_000, 0.99
    result = calculate_rm_anova_sensitivity(sample_size=n, measurements=measurements, correlation=correlation)
    df1, df2 = measurements - 1, (n - 1) * (measurements - 1)
    nc = n * measurements * result.effect_size**2 / (1 - correlation)
    assert ncf.sf(f.isf(0.05, df1, df2), df1, df2, nc) == pytest.approx(0.8, abs=1e-5)


@pytest.mark.parametrize("kwargs", [
    {"sample_size": 3.5}, {"sample_size": float("nan")},
    {"sample_size": 12, "measurements": 2.5}, {"sample_size": 12, "power": 0.05},
])
def test_unrepresentable_design_is_rejected(kwargs):
    with pytest.raises(ValueError):
        calculate_rm_anova_sensitivity(**kwargs)
