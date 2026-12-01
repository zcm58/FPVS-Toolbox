"""Independent comparison of the published paired behavioural contrasts (paper §3.1)."""
import pandas as pd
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
