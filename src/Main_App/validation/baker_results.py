"""Summarize Baker's participant-level responses and prespecified within-person contrasts."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
from scipy import stats

from .baker import COHORT, CONDITIONS, REGIONS


def roi_f(values):
    """Univariate repeated-measures F for an N x 3 region contrast (paper df=2,92)."""
    n, k = values.shape
    residual = values - values.mean(axis=1, keepdims=True)
    col = residual.mean(axis=0)
    return float(n * np.sum(col**2) * (n - 1) / np.sum((residual - col) ** 2))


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


def write_baker_results(output_dir: Path, participant_outputs: dict[str, Path]) -> None:
    """Write each measured response and fit the paper's tests only on the complete cohort."""
    if not participant_outputs or not set(participant_outputs) <= set(COHORT):
        raise ValueError("Baker results require distinct IDs from the published cohort.")
    rows = []
    with (output_dir / "participant_responses.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["participant", "response", "region", "condition", "summed_amplitude_uV"])
        for pid in sorted(participant_outputs):
            with np.load(participant_outputs[pid], allow_pickle=False) as result:
                if tuple(result["regions"]) != tuple(REGIONS) or tuple(result["conditions"]) != CONDITIONS:
                    raise ValueError(f"Unexpected Baker condition or region order for participant {pid}.")
                values = result["stats_row"]
            if values.shape != (24,) or not np.isfinite(values).all():
                raise ValueError(f"Incomplete Baker response for participant {pid}.")
            rows.append(values)
            for response, regional in zip(("oddball", "base"), values.reshape(2, 3, 4), strict=True):
                for region, conditions in zip(REGIONS, regional, strict=True):
                    writer.writerows((pid, response, region, code, value) for code, value
                                     in zip(CONDITIONS, conditions, strict=True))
    if set(participant_outputs) == set(COHORT):
        group = effects(np.asarray(rows))
        with (output_dir / "group_effects.json").open("w", encoding="utf-8") as out:
            json.dump(group, out, indent=2, allow_nan=False)
        # Printed article values are comparator data, evaluated after fitting the cohort.
        published = (
            ("odd", "happy_mean", .556), ("odd", "angry_mean", .253),
            ("odd", "emotion_F", 89.21), ("odd", "three_way_F", 3.92),
            ("left_happy", "neutral_mean", .463), ("left_happy", "smile_mean", .386),
            ("left_happy", "t", 3.08), ("left_happy", "p_bonferroni_six", .018),
        )
        with (output_dir / "published_comparison.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["analysis", "statistic", "toolbox", "printed_in_article"])
            for outcome, statistic, printed in published:
                writer.writerow([outcome, statistic, group[outcome][statistic], printed])
