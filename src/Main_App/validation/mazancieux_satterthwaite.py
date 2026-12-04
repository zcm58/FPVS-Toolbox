"""One-df Satterthwaite inference for Gaussian REML random-coefficient fits.

See Kuznetsova, Brockhoff and Christensen (2017), doi:10.18637/jss.v082.i13,
and lmerTest's as_lmerModLT and contest1D.lmerModLmerTest functions:
https://github.com/runehaubo/lmerTestR/tree/master/R .
"""
from __future__ import annotations

import numpy as np


def _score_covariance(groups, params, lower):
    """REML deviance gradient and fixed-effect covariance in lme4's (theta, sigma) coordinates."""
    q = int(lower[0].max()) + 1
    chol = np.zeros((q, q), dtype=params.dtype)
    chol[lower] = params[:-1]
    sigma = params[-1]
    p = groups[0][0].shape[1]
    info = np.zeros((p, p), dtype=params.dtype)
    rhs = np.zeros(p, dtype=params.dtype)
    blocks = []
    for x, z, y in groups:
        u = z @ chol
        relative = np.eye(len(y)) + u @ u.T
        precision = np.linalg.solve(sigma**2 * relative, np.eye(len(y)))
        wx = precision @ x
        info += x.T @ wx
        rhs += wx.T @ y
        blocks.append((x, z, y, u, relative, precision, wx))
    cov = np.linalg.inv(info)
    beta = cov @ rhs
    score = np.zeros(len(params), dtype=params.dtype)
    for x, z, y, u, relative, precision, wx in blocks:
        wr = precision @ (y - x @ beta)
        # Only each participant's diagonal block contributes to tr(P dV);
        # dV is block diagonal because participants are independent.
        projection = precision - wx @ cov @ wx.T - np.outer(wr, wr)
        for j, (row, col) in enumerate(zip(*lower, strict=True)):
            score[j] += 2 * sigma**2 * z[:, row] @ projection @ u[:, col]
        score[-1] += 2 * sigma * np.sum(projection * relative)
    return score, cov


def variance_uncertainty(fit):
    """Observed REML variance-parameter covariance and derivatives of Cov(beta).

    lmerTest uses twice the inverse Hessian of the REML deviance. We evaluate
    the same derivatives by complex step on the analytic REML score. Transposes
    are intentionally ordinary transposes so that the extension is analytic.
    """
    model = fit.model
    if not fit.reml or not fit.converged or not np.isfinite(fit.scale) or fit.scale <= 0:
        raise ValueError("A converged REML fit with positive residual variance is required.")
    chol = np.linalg.cholesky(np.asarray(fit.cov_re) / fit.scale)
    if np.any(chol.diagonal() < 1e-4):
        raise ValueError("Random-effect covariance is on a singular boundary.")
    lower = np.tril_indices(chol.shape[0])
    params = np.r_[chol[lower], np.sqrt(fit.scale)]
    groups = list(zip(model.exog_li, model.exog_re_li, model.endog_li, strict=True))
    hessian = np.empty((len(params), len(params)))
    gradients = []
    for j in range(len(params)):
        step = 1e-20 * max(1.0, abs(params[j]))
        perturbed = params.astype(complex)
        perturbed[j] += 1j * step
        score, covariance = _score_covariance(groups, perturbed, lower)
        hessian[:, j] = score.imag / step
        gradients.append(covariance.imag / step)
    hessian = (hessian + hessian.T) / 2
    if not np.isfinite(hessian).all() or np.any(hessian.diagonal() <= 0):
        raise ValueError("Observed REML variance-parameter information is unavailable.")
    scale = np.sqrt(hessian.diagonal())
    normalized = hessian / np.outer(scale, scale)
    if np.linalg.eigvalsh(normalized).min() <= np.sqrt(np.finfo(float).eps):
        raise ValueError("Observed REML variance-parameter information is singular or indefinite.")
    return 2 * np.linalg.inv(normalized) / np.outer(scale, scale), np.asarray(gradients)


def denominator_df(contrast, variance, uncertainty):
    parameter_cov, gradients = uncertainty
    gradient = np.einsum("i,kij,j->k", contrast, gradients, contrast)
    sampling_variance = float(gradient @ parameter_cov @ gradient)
    if not np.isfinite(sampling_variance) or sampling_variance <= 0 or variance <= 0:
        raise ValueError("The sampling variance of the contrast precision is unavailable.")
    df = 2 * variance**2 / sampling_variance
    if not np.isfinite(df) or df <= 0:
        raise ValueError("The contrast has no finite positive denominator degrees of freedom.")
    return float(df)
