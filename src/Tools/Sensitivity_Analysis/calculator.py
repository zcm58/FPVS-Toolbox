"""Widget-free sensitivity calculations for common within-participant designs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import math
from numbers import Integral

from pingouin import power_rm_anova
from scipy.optimize import brentq
from scipy.stats import ncf, nct, t
from statsmodels.stats.power import TTestPower

_POWER_TOLERANCE = 1e-5


@dataclass(frozen=True)
class SensitivityResult:
    """A minimum detectable standardized effect and its interpretation."""

    analysis_label: str
    effect_metric: str
    effect_size: float
    magnitude: str
    reporting_text: str
    equivalent_eta_squared: float | None = None


def _validate_common(*, sample_size: int, power: float, alpha: float) -> None:
    if not isinstance(sample_size, Integral) or sample_size < 3:
        raise ValueError("Sample size must be a whole number of at least 3.")
    if not math.isfinite(power) or not 0 < power < 1:
        raise ValueError("Desired power must be between 0 and 1.")
    if not math.isfinite(alpha) or not 0 < alpha < 1:
        raise ValueError("Alpha must be between 0 and 1.")
    if power <= alpha:
        raise ValueError("Desired power must exceed alpha for a positive detectable effect.")


def format_effect(value: float, decimals: int = 2) -> str:
    """Keep conventional precision unless it hides a nonzero effect."""
    rounded = f"{value:.{decimals}f}"
    return f"{value:.3g}" if value and float(rounded) == 0 else rounded


def _solve_effect(
    power_at: Callable[[float], float], target: float, alpha: float, upper: float = 1.0,
) -> float:
    """Bracket a positive effect using the model's forward power calculation."""

    def residual(effect: float) -> float:
        return (power_at(effect) if effect else alpha) - target

    while math.isfinite(upper):
        difference = residual(upper)
        if not math.isfinite(difference):
            break
        if difference >= 0:
            return float(brentq(residual, 0.0, upper))
        upper *= 2
    raise ValueError("A valid detectable effect could not be calculated.")


def interpret_cohens_d(effect_size: float) -> str:
    """Return a conventional Cohen magnitude label for an absolute d value."""

    value = abs(effect_size)
    if value < 0.20:
        return "Below small"
    if value < 0.50:
        return "Small"
    if value < 0.80:
        return "Medium"
    return "Large"


def interpret_cohens_f(effect_size: float) -> str:
    """Return a conventional Cohen magnitude label for an absolute f value."""

    value = abs(effect_size)
    if value < 0.10:
        return "Below small"
    if value < 0.25:
        return "Small"
    if value < 0.40:
        return "Medium"
    return "Large"


def calculate_paired_ttest_sensitivity(
    *,
    sample_size: int,
    power: float = 0.80,
    alpha: float = 0.05,
    alternative: str = "two-sided",
) -> SensitivityResult:
    """Calculate minimum detectable Cohen's dz for paired/one-sample data."""

    _validate_common(sample_size=sample_size, power=power, alpha=alpha)
    if alternative not in {"two-sided", "larger"}:
        raise ValueError("Alternative must be 'two-sided' or 'larger'.")

    try:
        effect_size = float(
            TTestPower().solve_power(
                effect_size=None, nobs=sample_size, alpha=alpha,
                power=power, alternative=alternative,
            )
        )
    except (ValueError, RuntimeError, OverflowError):
        effect_size = math.nan

    df = sample_size - 1
    critical = t.isf(alpha / 2 if alternative == "two-sided" else alpha, df)

    def power_at(effect: float) -> float:
        # T² follows a noncentral F(1, df). This evaluates both tails
        # together even when the separate far tail of the t returns NaN.
        if alternative == "two-sided":
            return float(ncf.sf(critical**2, 1, df, sample_size * effect**2))
        return float(nct.sf(critical, df, math.sqrt(sample_size) * effect))

    if not (
        math.isfinite(effect_size)
        and effect_size > 0
        and math.isclose(power_at(effect_size), power, abs_tol=_POWER_TOLERANCE)
    ):
        effect_size = _solve_effect(power_at, power, alpha)

    sidedness = "two-sided" if alternative == "two-sided" else "one-sided"
    magnitude = interpret_cohens_d(effect_size)
    reporting_text = (
        f"With N = {sample_size}, power = {power:.0%}, alpha = {alpha:g}, and a "
        f"{sidedness} paired/one-sample t-test, the minimum detectable effect is "
        f"Cohen's dz = {format_effect(effect_size)} ({magnitude.lower()})."
    )
    return SensitivityResult(
        analysis_label="Paired / one-sample t-test",
        effect_metric="Cohen's dz",
        effect_size=effect_size,
        magnitude=magnitude,
        reporting_text=reporting_text,
    )


def calculate_rm_anova_sensitivity(
    *,
    sample_size: int,
    measurements: int = 2,
    power: float = 0.80,
    alpha: float = 0.05,
    correlation: float = 0.50,
    epsilon: float = 1.0,
) -> SensitivityResult:
    """Calculate minimum detectable Cohen's f for balanced one-way RM-ANOVA."""

    _validate_common(sample_size=sample_size, power=power, alpha=alpha)
    if not isinstance(measurements, Integral) or measurements < 2:
        raise ValueError("Repeated measurements must be a whole number of at least 2.")
    minimum_correlation = -1 / (measurements - 1)
    if not math.isfinite(correlation) or not minimum_correlation < correlation < 1:
        raise ValueError(
            f"Average correlation must be greater than {minimum_correlation:.2f} "
            "and less than 1 for this number of measurements."
        )
    minimum_epsilon = 1 / (measurements - 1)
    if not math.isfinite(epsilon) or not minimum_epsilon <= epsilon <= 1:
        raise ValueError(
            f"Epsilon must be between {minimum_epsilon:.2f} and 1 for this "
            "number of measurements."
        )

    eta_squared = float(
        power_rm_anova(
            eta_squared=None,
            m=measurements,
            n=sample_size,
            power=power,
            alpha=alpha,
            corr=correlation,
            epsilon=epsilon,
        )
    )

    def power_at(effect: float) -> float:
        f_squared = effect * effect
        return float(
            power_rm_anova(
                eta_squared=f_squared / (1 + f_squared), m=measurements,
                n=sample_size, power=None, alpha=alpha, corr=correlation, epsilon=epsilon,
            )
        )

    # Pingouin's inverse search stops at f² = 1 and its absolute tolerance
    # can also be too coarse for very small effects. Verify the solution.
    effect_size = math.sqrt(eta_squared / (1 - eta_squared)) if 0 < eta_squared < 1 else 0.0
    if not effect_size or not math.isclose(power_at(effect_size), power, abs_tol=_POWER_TOLERANCE):
        upper = 2 * effect_size if effect_size else 1.0
        effect_size = _solve_effect(power_at, power, alpha, upper)
        eta_squared = effect_size ** 2 / (1 + effect_size ** 2)
    magnitude = interpret_cohens_f(effect_size)
    reporting_text = (
        f"With N = {sample_size}, {measurements} repeated measurements, power = "
        f"{power:.0%}, alpha = {alpha:g}, average correlation = {correlation:.2f}, "
        f"and epsilon = {epsilon:.2f}, the minimum detectable effect is Cohen's "
        f"f = {format_effect(effect_size)} ({magnitude.lower()}), equivalent to eta-squared "
        f"= {format_effect(eta_squared, 3)}."
    )
    return SensitivityResult(
        analysis_label="One-way repeated-measures ANOVA",
        effect_metric="Cohen's f",
        effect_size=effect_size,
        magnitude=magnitude,
        reporting_text=reporting_text,
        equivalent_eta_squared=eta_squared,
    )
