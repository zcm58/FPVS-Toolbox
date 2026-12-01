"""Compare Baker raw spectra and ROI endpoints to MATLAB and to the published statistics."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy import stats
from scipy.io import loadmat

from Tools.Stats.analysis.noise_utils import compute_qc14_standard_metrics_for_channels
from baker_cohort import BASE_HZ, COHORT, CONDITIONS, ODD_HZ, REGIONS


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as dst:
        writer = csv.DictWriter(dst, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def roi_f(values):
    """Univariate repeated-measures F for an N x 3 region contrast (paper df=2,92)."""
    n, k = values.shape
    residual = values - values.mean(axis=1, keepdims=True)
    col = residual.mean(axis=0)
    return float(n * np.sum(col**2) * (n - 1) / np.sum((residual - col) ** 2))


def standard_noise_control(amplitude, labels, hz):
    """Change only the noise rule; keep Baker's channels, trials, bins and ROIs."""
    estimates = []
    for freq in (*ODD_HZ, *BASE_HZ):
        index = int(np.argmin(np.abs(hz - freq)))
        offsets = [*range(-10, -1), *range(2, 11)]
        results = compute_qc14_standard_metrics_for_channels(
            amplitude, target_idx=index, candidate_bin_indices=[index + dx for dx in offsets]
        )
        estimates.append([result.bca for result in results])
    bca = np.asarray(estimates, dtype=float)
    if not np.isfinite(bca).all():
        raise ValueError("Incomplete standard-noise control")
    regional = np.array([bca[:, [labels.index(label) for label in names]].mean(axis=1) for names in REGIONS.values()])
    return np.stack((regional[:, : len(ODD_HZ)].sum(axis=1), regional[:, len(ODD_HZ) :].sum(axis=1)))


def effects(rows):
    odd, base = rows.reshape(len(COHORT), 2, 3, 4).transpose(1, 0, 2, 3)
    result = {}
    for label, values in (("odd", odd), ("base", base)):
        across = values.mean(axis=1)
        happy, angry = across[:, :2].mean(axis=1), across[:, 2:].mean(axis=1)
        neutral, smile = across[:, ::2].mean(axis=1), across[:, 1::2].mean(axis=1)
        result[label] = {
            "happy_mean": float(happy.mean()),
            "angry_mean": float(angry.mean()),
            "neutral_mean": float(neutral.mean()),
            "smile_mean": float(smile.mean()),
            "emotion_F": float(stats.ttest_rel(happy, angry).statistic ** 2),
            "pose_F": float(stats.ttest_rel(neutral, smile).statistic ** 2),
            "roi_F": roi_f(values.mean(axis=2)),
            "three_way_F": roi_f(values[:, :, 0] - values[:, :, 1] - values[:, :, 2] + values[:, :, 3]),
        }
    paired = stats.ttest_rel(odd[:, 0, 0], odd[:, 0, 1])
    ci = paired.confidence_interval()
    result["left_happy"] = {
        "neutral_mean": float(odd[:, 0, 0].mean()),
        "smile_mean": float(odd[:, 0, 1].mean()),
        "difference": float((odd[:, 0, 0] - odd[:, 0, 1]).mean()),
        "ci95": [float(ci.low), float(ci.high)],
        "t": float(paired.statistic),
        "df": int(paired.df),
        "p_raw": float(paired.pvalue),
        "p_bonferroni_six": min(1.0, float(paired.pvalue) * 6),
    }
    return result


def compare(base):
    summaries, rois, native_rows, ref_rows, standard_rows = [], [], [], [], []
    for pid in COHORT:
        m = loadmat(base / "reference" / "matlab" / f"{pid}.mat", simplify_cells=True)
        with np.load(base / "toolbox" / f"{pid}.npz", allow_pickle=False) as n:
            if str(m["subject"]) != pid or int(m["n_samples"]) != int(n["sample_count"]):
                raise ValueError(f"{pid}: participant or grid mismatch")
            for left, right in (("labels", "labels"), ("conditions", "condition_labels"), ("trials", "ntrials")):
                np.testing.assert_array_equal(n[left], m[right])
            hz = n["frequency_hz"]
            np.testing.assert_allclose(hz, m["frequency_hz"], atol=5e-14, rtol=0)
            native, ref = n["amplitude_uv"], m["amplitude_uv"]
            if native.shape != ref.shape or not np.isfinite(native).all() or not np.isfinite(ref).all():
                raise ValueError(f"{pid}: spectrum shape or finite check failed")
            labels = n["labels"].tolist()
            standard_rows.append(np.stack([standard_noise_control(a, labels, hz) for a in native], axis=-1).ravel())
            for j, code in enumerate(CONDITIONS):
                delta = native[j] - ref[j]
                err = np.abs(delta)
                ch, b = np.unravel_index(err.argmax(), err.shape)
                summaries.append(
                    dict(
                        participant=pid,
                        condition=code,
                        trials=int(n["trials"][j]),
                        values=err.size,
                        squared_error_sum=float(np.sum(delta**2)),
                        max_abs_uv=err[ch, b],
                        worst_channel=labels[ch],
                        worst_Hz=hz[b],
                        worst_toolbox_uv=float(native[j, ch, b]),
                        worst_matlab_uv=float(ref[j, ch, b]),
                        equal_float32=int(np.sum(native[j].astype(np.float32) == ref[j])),
                        within_rifon_max=int(np.sum(err <= 2**-26)),
                        within_1e_6_uv=int(np.sum(err <= 1e-6)),
                        within_1e_5_uv=int(np.sum(err <= 1e-5)),
                    )
                )
            native_rows.append(n["stats_row"])
            ref_rows.append(m["stats_row"])
            if not (np.isfinite(native_rows[-1]).all() and np.isfinite(ref_rows[-1]).all()):
                raise ValueError(f"{pid}: non-finite ROI endpoint")
            for i, (a, b) in enumerate(zip(native_rows[-1], ref_rows[-1], strict=True)):
                rois.append(
                    dict(
                        participant=pid,
                        response=("oddball", "base")[i // 12],
                        roi=list(REGIONS)[(i % 12) // 4],
                        condition=CONDITIONS[i % 4],
                        toolbox_uv=a,
                        matlab_uv=float(b),
                        difference_uv=a - b,
                        toolbox_standard_noise_control_uv=standard_rows[-1][i],
                    )
                )
    output = base / "comparison"
    output.mkdir(exist_ok=True)
    write_csv(output / "spectral_agreement.csv", summaries)
    write_csv(output / "participant_roi_agreement.csv", rois)
    count = sum(s["values"] for s in summaries)
    roi_difference = np.array(native_rows) - ref_rows
    summary = dict(
        n_participants=len(COHORT),
        n_condition_records=len(summaries),
        n_epochs=sum(s["trials"] for s in summaries),
        n_spectral_cells=count,
        spectral_rmse_uv=float(np.sqrt(sum(s["squared_error_sum"] for s in summaries) / count)),
        worst=max(summaries, key=lambda s: s["max_abs_uv"]),
        spectrum_counts={
            k: sum(s[k] for s in summaries)
            for k in ("equal_float32", "within_rifon_max", "within_1e_6_uv", "within_1e_5_uv")
        },
        roi_cells=roi_difference.size,
        roi_max_abs_uv=float(np.abs(roi_difference).max()),
        roi_rmse_uv=float(np.mean(roi_difference**2) ** 0.5),
        roi_within_1e_6=int(np.sum(np.abs(roi_difference) <= 1e-6)),
        toolbox=effects(np.array(native_rows)),
        matlab=effects(np.array(ref_rows, dtype=float)),
        toolbox_standard_noise_control=effects(np.array(standard_rows)),
        standard_noise_control_max_endpoint_change_uv=float(np.max(np.abs(np.array(standard_rows) - native_rows))),
    )
    published = {
        ("odd", "happy_mean"): (0.556, 3),
        ("odd", "angry_mean"): (0.253, 3),
        ("odd", "emotion_F"): (89.21, 2),
        ("odd", "pose_F"): (4.92, 2),
        ("odd", "roi_F"): (15.34, 2),
        ("odd", "three_way_F"): (3.92, 2),
        ("base", "emotion_F"): (6.00, 2),
        ("base", "roi_F"): (70.86, 2),
        ("left_happy", "neutral_mean"): (0.463, 3),
        ("left_happy", "smile_mean"): (0.386, 3),
        ("left_happy", "t"): (3.08, 2),
        ("left_happy", "p_bonferroni_six"): (0.018, 3),
    }
    paper = [
        dict(
            endpoint=".".join(keys),
            paper=expected,
            toolbox=summary["toolbox"][keys[0]][keys[1]],
            printed_decimals=digits,
            matches_printed_digits=round(summary["toolbox"][keys[0]][keys[1]], digits) == expected,
        )
        for keys, (expected, digits) in published.items()
    ]
    write_csv(output / "published_effects.csv", paper)
    summary["published_effects_matching_printed_digits"] = sum(r["matches_printed_digits"] for r in paper)
    summary["published_effects_checked"] = len(paper)
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path)
    compare(p.parse_args().base)
