"""Rifon XP2’s hemisphere-by-condition analysis using only native uncorrected spectra."""
from __future__ import annotations

import csv
import json

import numpy as np
from scipy import stats

from Tools.Stats.analysis.noise_utils import compute_qc14_standard_metrics

REGIONS = {"left": ("O1", "PO7", "P9"), "right": ("O2", "PO8", "P10")}
ODDBALL_BINS = (72, 144, 216, 288, 432, 504)
CONDITIONS = {"50": "dig-LETT", "51": "lett-DIG"}
PAPER_F = {"hemisphere": 33.024, "condition": 7.922, "interaction": 2.594}


def regional_sums(amplitudes, labels):
    """Six oddball harmonics, with the published neighboring-bin ambiguity kept explicit.

    The standard Toolbox interpretation omits immediate neighbors and trims one minimum
    and maximum across ±2..10. The sensitivity analysis retains twenty candidates
    before trimming (±2..11). The authors did not release corrected spectra or a final
    post-FFT parameter file. The ±2..12 interpretation (20 bins after all exclusions)
    was checked after the first two variants differed from the reported group tests.
    """
    selected = [labels.index(label) for region in REGIONS.values() for label in region]
    channels = amplitudes[selected]
    standard = np.zeros(len(channels))
    alternative = np.zeros(len(channels))
    final_twenty = np.zeros(len(channels))
    estimates = {}
    for index in ODDBALL_BINS:
        default_bins = tuple(index + dx for dx in (*range(-10, -1), *range(2, 11)))
        for row, channel in enumerate(channels):
            level = compute_qc14_standard_metrics(channel, target_idx=index, candidate_bin_indices=default_bins).bca
            if level is None:
                raise ValueError(f"Missing native amplitude support for Rifon harmonic bin {index}.")
            standard[row] += level
        # The outer-bin setting was not deposited. Twelve bins on either side
        # leaves exactly 20 after omitting immediate neighbors and two extremes.
        for outer, sums in ((11, alternative), (12, final_twenty)):
            indices = [index + dx for dx in (*range(-outer, -1), *range(2, outer + 1))]
            background = np.sort(channels[:, indices], axis=1)[:, 1:-1].mean(axis=1)
            sums += channels[:, index] - background
        # The main experiment calls harmonic orders 1–6 "six harmonics" while
        # omitting the base (order five). Preserve that five-term sensitivity
        # alongside the control experiment's literal six non-base harmonics.
        if index == ODDBALL_BINS[-2]:
            estimates["five_terms_toolbox_16_retained"] = standard.copy()
            estimates["five_terms_20_candidates_18_retained"] = alternative.copy()
            estimates["five_terms_20_after_trimming_post_hoc"] = final_twenty.copy()
    estimates["toolbox_16_retained"] = standard
    estimates["20_candidates_18_retained"] = alternative
    estimates["six_terms_20_after_trimming_post_hoc"] = final_twenty
    return {name: {region: float(values.reshape(2, 3)[i].mean()) for i, region in enumerate(REGIONS)}
            for name, values in estimates.items()}


def group_effects(data, *, compare_paper=True):
    """Analyze a complete (participant, condition, hemisphere) matrix with two-level within-person contrasts."""
    values = np.asarray(data, dtype=float)
    n = len(values)
    if n < 2 or (compare_paper and n != 20) or values.shape != (n, 2, 2) or not np.isfinite(values).all():
        raise ValueError("The published comparison requires all 20 participants and both conditions and regions.")
    left, right = values.mean(axis=1).T
    letters, digits = values.mean(axis=2).T
    right_minus_left = values[:, :, 1] - values[:, :, 0]
    contrasts = {"hemisphere": right - left, "condition": digits - letters,
                 "interaction": right_minus_left[:, 1] - right_minus_left[:, 0]}
    effects = {}
    for name, contrast in contrasts.items():
        test = stats.ttest_1samp(contrast, popmean=0.0)
        f_value = float(test.statistic ** 2)
        effects[name] = {"F": f_value, "df": [1, n - 1], "p": float(test.pvalue),
                         "partial_eta_squared": f_value / (f_value + n - 1)}
        if compare_paper:
            effects[name].update(published_F=PAPER_F[name], difference_from_reported_F=f_value - PAPER_F[name])
    margins = {"left": left, "right": right, "letters": letters, "digits": digits}
    return {"means_uV": {key: float(levels.mean()) for key, levels in margins.items()},
            "standard_errors_uV": {key: float(stats.sem(levels)) for key, levels in margins.items()}, "effects": effects}


def write_responses(out, responses, *, deposited_participants=()):
    """Label the data source at the same grain as each scientific endpoint."""
    with (out / "participant_responses.csv").open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("participant", "code", "condition", "baseline", "hemisphere", "sum_amplitude_uV", "spectrum_source"))
        for (pid, code), levels in responses.items():
            source = "deposited amplitude spectrum" if pid in deposited_participants else "native FFT from raw"
            for method, regions in levels.items():
                for region, value in regions.items():
                    writer.writerow((pid, code, CONDITIONS[code], method, region, value, source))


def write_group_effects(out, responses, *, deposited_participants=()):
    ids = sorted({pid for pid, _ in responses})
    effects = {
        method: group_effects([[[responses[pid, code][method][region] for region in REGIONS]
                                for code in CONDITIONS] for pid in ids], compare_paper=len(ids) == 20)
        for method in next(iter(responses.values()))
    }
    result = {"published_match_candidate": {
                  "method": "five_terms_20_after_trimming_post_hoc", "evidence": "reference-informed sensitivity",
                  "interpretation": "First six harmonic orders excluding base, offsets 2–12 per side, remove one pooled minimum and maximum."
              }, "primary_method": "toolbox_16_retained", "primary_harmonics_hz": [1.2, 2.4, 3.6, 4.8, 7.2, 8.4],
              "five_term_sensitivity_hz": [1.2, 2.4, 3.6, 4.8, 7.2], "participants": ids, "participants_using_deposited_spectra": list(deposited_participants),
              "baseline_interpretations": effects}
    (out / "group_effects.json").write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf8")
