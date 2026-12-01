"""Compare available participants' EEG effects with Mazancieux et al., sections 3.2–3.5."""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from scipy.stats import t as student_t
from statsmodels.formula.api import mixedlm

from .mazancieux_satterthwaite import denominator_df, variance_uncertainty

# Published coefficient (when printed) and coefficient/SE. Signs follow the
# paper: high minus low contrast, correct minus incorrect, higher minus lower rating.
PAPER = {
    ("accuracy", 1.2): {"contrast": (None, 5.90), "response": (None, 3.84), "interaction": (None, 3.51),
                         "low": (None, 0.88), "high": (None, 4.97)},
    ("accuracy", 6.0): {"response": (None, 4.48), "interaction": (None, 2.35),
                         "low": (None, 1.61), "high": (None, 4.57)},
    ("PAS", 1.2): {"interaction": (None, 1.98), "low": (0.02, 0.07), "high": (0.33, 3.65)},
    ("PAS", 6.0): {"interaction": (None, 3.59), "low": (-12.15, -3.04), "high": (3.02, 1.39)},
    ("confidence", 1.2): {"response": (None, 3.11), "interaction": (None, 3.86),
                          "low": (-0.05, -0.45), "high": (0.46, 5.55)},
    ("confidence", 6.0): {"interaction": (None, 4.79), "low": (-6.60, -3.11), "high": (6.34, 3.70)},
}

# Retain the printed qualifiers, including the paper's .333 for t(66.92)=.88.
PAPER_INFERENCE = {
    ("accuracy", 1.2): {"contrast": (185.20, "<", .001), "response": (31.47, "<", .001),
                        "interaction": (185.20, "<", .001), "low": (66.92, "=", .333), "high": (82.66, "<", .001)},
    ("accuracy", 6.0): {"response": (85.13, "<", .001), "interaction": (85.13, "=", .021),
                        "low": (83.1, "=", .112), "high": (86.71, "<", .001)},
    ("PAS", 1.2): {"interaction": (291.84, "=", .048), "low": (229.58, "=", .942), "high": (44.73, "<", .001)},
    ("PAS", 6.0): {"interaction": (109.89, "<", .001), "low": (137.58, "=", .003), "high": (48.50, "=", .174)},
    ("confidence", 1.2): {"response": (351.95, "=", .002), "interaction": (351.95, "<", .001),
                          "low": (358.62, "=", .657), "high": (354.89, "<", .001)},
    ("confidence", 6.0): {"interaction": (159.26, "<", .001), "low": (162.18, "=", .002), "high": (160.59, "<", .001)},
}


def _covariance(fit):
    """Conditional fixed-effect covariance, (X' V^-1 X)^-1 for the fitted LMM."""
    info = np.zeros((len(fit.fe_params), len(fit.fe_params)))
    model = fit.model
    for design, random in zip(model.exog_li, model.exog_re_li, strict=True):
        variance = random @ np.asarray(fit.cov_re) @ random.T + fit.scale * np.eye(len(design))
        info += design.T @ np.linalg.solve(variance, design)
    return np.linalg.inv(info)


def eeg_effects(measures: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (dimension, hz), references in PAPER.items():
        face = hz == 1.2
        use = measures[(measures.dimension == dimension) & (measures.nominal_hz == hz)
                       & measures.roi.isin(("OT1", "OT2") if face else ("OCC",))].copy()
        use["contrast_c"] = np.where(use.contrast == "1.5%", 0.5, -0.5)
        use["roi_c"] = np.where(use.roi == "OT2", 0.5, -0.5)
        use["response"] = (use.level.map({"Correct": 0.5, "Incorrect": -0.5}) if dimension == "accuracy"
                           else pd.to_numeric(use.level))
        fixed = "snr ~ contrast_c * response" + (" * roi_c" if face else "")
        random = "1 + response" if dimension == "PAS" or (face and dimension == "accuracy") else "1"
        fit = None
        issue = "At least two participants and both contrast levels are required."
        with warnings.catch_warnings(record=True) as seen:
            warnings.simplefilter("always")
            if use.participant.nunique() >= 2 and use.contrast.nunique() >= 2:
                for method in ("lbfgs", "powell"):
                    try:
                        model = mixedlm(fixed, use, groups=use.participant, re_formula=random)
                        candidate = model.fit(reml=True, method=method, disp=False)
                        if candidate.converged:
                            cov = _covariance(candidate)
                            fit = candidate
                            break
                        issue = "Mixed model did not converge."
                    except (ValueError, np.linalg.LinAlgError) as exc:
                        issue = str(exc)
            notes = " | ".join(dict.fromkeys(str(w.message) for w in seen))
        uncertainty = None
        inference_issue = issue
        if fit is not None:
            try:
                uncertainty = variance_uncertainty(fit)
            except (ValueError, np.linalg.LinAlgError) as exc:
                inference_issue = str(exc)
        for effect, (paper_b, paper_t) in references.items():
            paper_df, qualifier, paper_p = PAPER_INFERENCE[dimension, hz][effect]
            record = {"dimension": dimension, "nominal_hz": hz, "effect": effect, "available_n": use.participant.nunique(),
                      "published_n": 32, "observations": len(use), "fixed_formula": fixed, "random_formula": random,
                      "paper_b": paper_b, "paper_t": paper_t, "paper_df": paper_df,
                      "paper_p_qualifier": qualifier, "paper_p_value_or_bound": paper_p, "fit_warnings": notes,
                      "inference_status": "unavailable", "toolbox_df": None, "toolbox_p_two_sided": None,
                      "same_decision_at_alpha_05": None}
            if fit is None:
                rows.append(dict(record, status="unavailable", reason=issue))
                continue
            contrast = pd.Series(0.0, index=fit.fe_params.index)
            if effect == "contrast":
                contrast["contrast_c"] = 1
            elif effect == "interaction":
                contrast["contrast_c:response"] = 1
            else:
                contrast["response"] = 1
                if effect in ("low", "high"):
                    contrast["contrast_c:response"] = -0.5 if effect == "low" else 0.5
            estimate = float(contrast @ fit.fe_params)
            se = float(np.sqrt(contrast.to_numpy() @ cov @ contrast.to_numpy()))
            if not np.isfinite(estimate) or not np.isfinite(se) or se <= 0:
                rows.append(dict(record, status="unavailable", reason="The fitted contrast or its precision is undefined."))
                continue
            ratio = estimate / se
            record.update(status="estimated", toolbox_b=estimate, toolbox_se=se, toolbox_t_ratio=ratio,
                          t_ratio_difference=ratio - paper_t, direction_matches_paper=bool(np.sign(estimate) == np.sign(paper_t)))
            if uncertainty is not None:
                try:
                    df = denominator_df(contrast.to_numpy(), se**2, uncertainty)
                    pvalue = float(2 * student_t.sf(abs(ratio), df))
                    record.update(inference_status="estimated", toolbox_df=df, toolbox_p_two_sided=pvalue,
                                  same_decision_at_alpha_05=bool((pvalue < .05) == (paper_p < .05)))
                except ValueError as exc:
                    record.update(inference_status="unavailable", inference_reason=str(exc))
            else:
                record.update(inference_status="unavailable", inference_reason=inference_issue)
            rows.append(record)
    return pd.DataFrame.from_records(rows)
