"""Independent comparison of the published paired behavioural contrasts (paper §3.1)."""
import numpy as np
import pandas as pd
from scipy.special import ndtri
from scipy.stats import ttest_1samp


PAPER_T = {
    "PAS": (4.26, 9.20, 5.01, 1.53, 4.78),
    "confidence": (3.92, 7.77, 4.84, 1.82, 4.40),
}


def behavioural_contrasts(trials: pd.DataFrame) -> pd.DataFrame:
    """Within-participant contrasts; each test retains its own complete participants."""
    records = []
    for measure, references in PAPER_T.items():
        cells = trials.pivot_table(index="participant", columns=["contrast", "accuracy"], values=measure)
        low, high = cells["1%"], cells["1.5%"]
        low_diff = low["Correct"] - low["Incorrect"]
        high_diff = high["Correct"] - high["Incorrect"]
        differences = {
            "Correct minus incorrect": (low_diff + high_diff) / 2,
            "High minus low contrast": (high["Correct"] + high["Incorrect"] - low["Correct"] - low["Incorrect"]) / 2,
            "Greater accuracy effect at high contrast": (high_diff - low_diff) / 2,
            "Correct minus incorrect at 1%": low_diff,
            "Correct minus incorrect at 1.5%": high_diff,
        }
        for (name, contrast), reference in zip(differences.items(), references, strict=True):
            value = contrast.dropna()
            test = ttest_1samp(value, 0)
            records.append({"measure": measure, "effect": name, "participants": len(value), "df": len(value) - 1,
                            "toolbox_t": float(test.statistic), "two_sided_p": float(test.pvalue),
                            "paper_t": reference, "t_difference": float(test.statistic - reference),
                            "agrees_at_published_precision": round(float(test.statistic), 2) == reference})
    return pd.DataFrame.from_records(records)


def discrimination_sensitivity(trials: pd.DataFrame):
    """Reconstruct the released type-one d' calculation and test d' itself."""
    records = []
    for (participant, contrast), trials_cell in trials.groupby(["participant", "contrast"]):
        # The released R analysis selects the four confidence categories 1–4.
        cell = trials_cell.loc[trials_cell.confidence.between(1, 4)]
        s1, s2 = cell.correct_response.eq(102), cell.correct_response.eq(104)
        r2 = cell.decision_response.eq(104)
        hits, false_alarms = int((s2 & r2).sum()), int((s1 & r2).sum())
        if not s1.any() or not s2.any():
            raise ValueError("Computing d' requires both stimulus classes in each participant and contrast.")
        # Four rating bins receive 1/8 count on each side of the type-one criterion.
        hit_rate = (hits + .5) / (s2.sum() + 1)
        false_alarm_rate = (false_alarms + .5) / (s1.sum() + 1)
        records.append(dict(participant=participant, contrast=contrast, trials=len(cell),
                            omitted_ratings=len(trials_cell) - len(cell), s1_trials=int(s1.sum()),
                            s2_trials=int(s2.sum()), hits=hits, false_alarms=false_alarms,
                            d_prime=float(ndtri(hit_rate) - ndtri(false_alarm_rate))))
    subjects = pd.DataFrame.from_records(records)
    cells = subjects.pivot(index="participant", columns="contrast", values="d_prime")
    comparisons = []
    for label, values, reference in (("1%", cells["1%"], 1.73), ("1.5%", cells["1.5%"], 7.92),
                                     ("1.5% minus 1%", cells["1.5%"] - cells["1%"], 4.90)):
        observed = values.dropna()
        test = ttest_1samp(observed, 0)
        comparisons.append(dict(contrast=label, n=len(observed), mean=float(observed.mean()),
                                sd=float(np.std(observed, ddof=1)), toolbox_t=float(test.statistic),
                                two_sided_p=float(test.pvalue), paper_t=reference))
    return subjects, pd.DataFrame.from_records(comparisons)
