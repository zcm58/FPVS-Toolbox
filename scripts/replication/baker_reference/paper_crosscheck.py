"""Recompute published EEG and repeated-measures results from original MATLAB spectra outputs."""

from pathlib import Path
import json
import csv
from itertools import combinations
import numpy as np
from scipy import stats
from scipy.io import loadmat
from scipy.linalg import helmert

ROOT = Path(__file__).resolve().parent
IDS = [i for i in range(1, 54) if i not in {3, 15, 23, 27, 35, 40}]
CONDS = ["HN", "HS", "AN", "AS"]
ROIS = ["LOT", "MO", "ROT"]
ENDPOINTS = ["oddball", "base"]


def contrasts(data, included):
    """Balanced fully-within ANOVA. Project onto orthonormal contrasts per effect."""
    x = data.astype(float)
    direction = []
    for ix, n in enumerate(data.shape[1:]):
        direction.append(helmert(n) if ix in included else np.ones((1, n)) / np.sqrt(n))
    scores = np.einsum("sijk,ai,bj,ck->sabc", x, *direction).reshape(len(data), -1)
    grand = scores.mean(axis=0)
    effect = len(data) * np.sum(grand**2)
    error = np.sum((scores - grand) ** 2)
    df1 = scores.shape[1]
    df2 = (len(data) - 1) * df1
    F = (effect / df1) / (error / df2)
    return dict(
        F=float(F),
        df1=int(df1),
        df2=int(df2),
        p=float(stats.f.sf(F, df1, df2)),
        partial_eta_sq=float(effect / (effect + error)),
    )


def analyze(table):
    rows = []

    def compare(name, stat, value, target):
        prec = len(target.split(".")[1]) if "." in target else 0
        rows.append(
            dict(
                name=name,
                statistic=stat,
                estimate=float(value),
                published=target,
                agreement_at_print_precision=bool(abs(float(target) - value) <= 0.5 * 10**-prec),
            )
        )

    x = table.reshape(len(IDS), 2, 3, 2, 2)  # subject, endpoint, ROI, oddball emotion, pose
    mean_reports = [
        ("odd happy", x[:, 0, :, 0, :], ".556"),
        ("odd angry", x[:, 0, :, 1, :], ".253"),
        ("odd neutral pose", x[:, 0, :, :, 0], ".423"),
        ("odd smiling pose", x[:, 0, :, :, 1], ".386"),
        ("odd LOT", x[:, 0, 0], ".305"),
        ("odd MO", x[:, 0, 1], ".473"),
        ("odd ROT", x[:, 0, 2], ".435"),
        ("odd LOT, happy, neutral pose", x[:, 0, 0, 0, 0], ".463"),
        ("odd LOT, happy, smiling pose", x[:, 0, 0, 0, 1], ".386"),
        ("base happy", x[:, 1, :, 0, :], "1.31"),
        ("base angry", x[:, 1, :, 1, :], "1.27"),
        ("base LOT", x[:, 1, 0], ".788"),
        ("base MO", x[:, 1, 1], "1.77"),
        ("base ROT", x[:, 1, 2], "1.33"),
    ]
    for name, vals, rep in mean_reports:
        compare(name, "mean_uV", vals.mean(), rep)
    for i, rep in enumerate([".30", ".27"]):
        compare("odd LOT happy " + ["neutral", "smile"][i], "SD_uV", np.std(x[:, 0, 0, 0, i], ddof=1), rep)
    names = ("ROI", "emotion", "pose")
    anova = {}
    published = {
        ("oddball", "ROI"): "15.34",
        ("oddball", "emotion"): "89.21",
        ("oddball", "pose"): "4.92",
        ("oddball", "ROI:emotion:pose"): "3.92",
        ("base", "ROI"): "70.86",
        ("base", "emotion"): "6.00",
    }
    for endpoint, kind in enumerate(ENDPOINTS):
        anova[kind] = {}
        for dim in range(1, 4):
            for term in combinations(range(3), dim):
                variable = ":".join(names[t] for t in term)
                res = contrasts(x[:, endpoint], term)
                anova[kind][variable] = res
                if (kind, variable) in published:
                    compare(kind + " " + variable, "F", res["F"], published[(kind, variable)])
    difference = x[:, 0, 0, 0, 0] - x[:, 0, 0, 0, 1]
    t, p = stats.ttest_1samp(difference, 0)
    compare("odd LOT, happy, neutral minus smile", "paired_t", t, "3.08")
    compare("odd LOT, happy, neutral minus smile", "six-test Bonferroni p", p * 6, ".018")
    stat = dict(
        n=len(difference),
        mean_neutral_minus_smile_uV=difference.mean(),
        ci95=list(stats.t.interval(0.95, len(difference) - 1, loc=difference.mean(), scale=stats.sem(difference))),
        t=float(t),
        p_two_sided=float(p),
        p_bonferroni_six_pose_comparisons=float(min(1, 6 * p)),
        paper_t=3.08,
        paper_p_corrected=0.018,
    )
    return rows, anova, stat


def main():
    rows = []
    for i in IDS:
        d = loadmat(
            ROOT / "matlab" / f"{i:03d}.mat", variable_names=["stats_row", "subject", "ntrials"], simplify_cells=True
        )
        assert int(d["subject"]) == i
        rows.append(d["stats_row"])
    data = np.asarray(rows, dtype=float)
    assert data.shape == (47, 24)
    assert np.isfinite(data).all()
    keys = [f"{measure}_{roi}_{condition}" for measure in ENDPOINTS for roi in ROIS for condition in CONDS]
    with (ROOT / "reference_stats.csv").open("w", newline="", encoding="utf-8") as out:
        w = csv.writer(out)
        w.writerow(["participant", *keys])
        w.writerows([[f"{i:03d}", *v] for i, v in zip(IDS, data)])
    report, anova, primary = analyze(data)
    with (ROOT / "published_checks.csv").open("w", newline="", encoding="utf-8") as out:
        w = csv.DictWriter(out, fieldnames=report[0])
        w.writeheader()
        w.writerows(report)
    (ROOT / "group_reference.json").write_text(
        json.dumps(dict(primary=primary, anova=anova, printed_checks=report), indent=2), encoding="utf-8"
    )
    print(json.dumps(primary, indent=2))
    print("Mismatches against reported print precision:", [r for r in report if not r["agreement_at_print_precision"]])


if __name__ == "__main__":
    main()
