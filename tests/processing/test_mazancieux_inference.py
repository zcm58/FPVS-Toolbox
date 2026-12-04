"""Check published one-df contrasts, variance boundaries, and withheld inference."""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from Main_App.validation import mazancieux_models as models
from Main_App.validation.mazancieux_satterthwaite import variance_uncertainty


def synthetic_conditions(random_slope):
    rng = np.random.default_rng(20261201)
    rows = []
    for pid in range(18):
        intercept, slope = rng.multivariate_normal([0, 0], [[1.5, 0.1], [0.1, 0.6]])
        for contrast, c in (("1%", -0.5), ("1.5%", 0.5)):
            for level, x in ((("1", 1.), ("2", 2.), ("3", 3.), ("4", 4.)) if random_slope
                             else (("Incorrect", -0.5), ("Correct", 0.5))):
                if random_slope and (int(x) + 2 * pid + int(c + .5)) % 7 == 1:
                    continue
                y = 1 + intercept + 0.15 * c + (0.18 + (slope if random_slope else 0)) * x
                y += 0.26 * c * x + rng.normal(0, 0.8)
                rows.append({"participant": str(pid), "contrast": contrast, "dimension": "PAS" if random_slope else "accuracy",
                             "nominal_hz": 6.0, "level": level, "roi": "OCC", "snr": y})
    return pd.DataFrame(rows)


def test_reported_df_and_probability_bounds_cover_all_published_effects():
    assert {k: set(v) for k, v in models.PAPER_INFERENCE.items()} == {k: set(v) for k, v in models.PAPER.items()}
    assert sum(map(len, models.PAPER_INFERENCE.values())) == 22
    assert models.PAPER_INFERENCE["PAS", 1.2]["interaction"] == (291.84, "=", .048)
    assert models.PAPER_INFERENCE["accuracy", 1.2]["low"] == (66.92, "=", .333)


def test_withhold_inference_for_singular_random_slope_and_unconverged_fit():
    fit = SimpleNamespace(model=None, reml=True, converged=True, scale=1.0, cov_re=np.diag([2.0, 1e-12]))
    with pytest.raises(ValueError, match="singular boundary"):
        variance_uncertainty(fit)
    fit.converged = False
    with pytest.raises(ValueError, match="converged REML"):
        variance_uncertainty(fit)


def test_unavailable_uncertainty_preserves_estimates_and_reports_missing_p(monkeypatch):
    def singular(_fit):
        raise ValueError("Singular test fit")

    monkeypatch.setattr(models, "variance_uncertainty", singular)
    output = models.eeg_effects(synthetic_conditions(False))
    estimated = output.loc[output.status == "estimated"]
    assert len(estimated) == 4 and np.isfinite(estimated.toolbox_t_ratio).all()
    assert estimated.inference_status.eq("unavailable").all()
    assert estimated.inference_reason.eq("Singular test fit").all()
    assert estimated[["toolbox_df", "toolbox_p_two_sided", "same_decision_at_alpha_05"]].isna().all().all()

def test_derivatives_match_direct_restricted_likelihood_for_unbalanced_slope():
    from scipy.linalg import block_diag
    from statsmodels.tools.numdiff import approx_hess3
    from Main_App.validation.mazancieux_satterthwaite import _score_covariance

    rng = np.random.default_rng(44)
    groups = []
    for n in (3, 4, 7, 6, 5):
        x = np.column_stack([np.ones(n), rng.normal(size=n)])
        groups.append((x, x, rng.normal(size=n)))
    lower = np.tril_indices(2)
    par = np.array([0.85, -0.17, 0.38, 1.3])
    fixed = np.vstack([x for x, _, _ in groups])
    y = np.concatenate([values for _, _, values in groups])

    def objective(theta):
        chol = np.array([[theta[0], 0.], [theta[1], theta[2]]])
        v = block_diag(*(theta[3]**2 * (np.eye(len(z)) + z @ chol @ chol.T @ z.T) for _, z, _ in groups))
        precision = np.linalg.inv(v)
        info = fixed.T @ precision @ fixed
        residual = y - fixed @ np.linalg.solve(info, fixed.T @ precision @ y)
        return np.linalg.slogdet(v)[1] + np.linalg.slogdet(info)[1] + residual @ precision @ residual

    hessian = []
    for j in range(4):
        z = par.astype(complex)
        z[j] += 1e-20j
        score, _ = _score_covariance(groups, z, lower)
        hessian.append(score.imag / 1e-20)
    np.testing.assert_allclose(hessian, approx_hess3(par, objective, epsilon=1e-4), rtol=3e-6, atol=3e-6)

@pytest.mark.parametrize("random_slope,effects,reference_df,reference_p", [
    (False, ["response", "interaction", "low", "high"], [51.] * 4,
     [0.5792039063, 0.1430328207, 0.5140141478, 0.1541577476]),
    (True, ["interaction", "low", "high"], [89.65337408, 23.62914851, 23.10139450],
     [0.002346260947, 0.8751677330, 0.03505636535]),
])
def test_balanced_and_unbalanced_inference_matches_lmertest(random_slope, effects, reference_df, reference_p):
    # R 4.6.2, lme4 2.1.0 (bobyqa REML), lmerTest 3.2.1 contest1D(Satterthwaite).
    # The unbalanced case omits condition cells for different participants.
    output = models.eeg_effects(synthetic_conditions(random_slope)).query("status == 'estimated'").set_index("effect")
    selected = output.loc[effects]
    assert selected.inference_status.eq("estimated").all()
    np.testing.assert_allclose(selected.toolbox_df, reference_df, rtol=0, atol=2e-3)
    np.testing.assert_allclose(selected.toolbox_p_two_sided, reference_p, rtol=0, atol=3e-6)
