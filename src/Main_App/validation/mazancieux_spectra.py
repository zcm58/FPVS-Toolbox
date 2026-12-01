"""Translate behavioural responses and compute the released Welch SNR for each ROI."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.signal import welch

ROIS = {"OCC": ("Oz", "O1", "O2"), "OT1": ("O1", "PO3", "PO7", "P7", "P9"),
        "OT2": ("O2", "PO4", "PO8", "P8", "P10")}
TARGETS = (1.2, 6.0)


def response_table(path, participant):
    columns = ["subject", "block_num", "contrast_type", "decision_resp", "correct_response", "pas_resp", "conf_resp"]
    frames = pd.read_csv(path, usecols=columns)
    answers = frames.loc[frames["decision_resp"].notna()].copy().reset_index(drop=True)
    if (answers.empty or not answers["subject"].eq(int(participant)).all()
            or not np.array_equal(answers["block_num"], np.arange(len(answers)))):
        raise ValueError("The behavioural log must have one ordered response per sequence for this participant.")
    if not (answers["decision_resp"].isin([102, 104]) & answers["correct_response"].isin([102, 104])
            & answers["pas_resp"].isin(range(49, 53)) & answers["conf_resp"].isin(range(49, 55))).all():
        raise ValueError("Unexpected behavioural response codes in a recorded sequence.")
    contrast = answers["contrast_type"].str.extract(r"^Contrast_(1(?:\.5)?)_(?:male|female)$", expand=False)
    if contrast.isna().any():
        raise ValueError("Unexpected stimulus contrast in the behavioural log.")
    return pd.DataFrame({"block": answers["block_num"], "contrast": contrast + "%",
                         "correct_response": answers["correct_response"].astype(int),
                         "decision_response": answers["decision_resp"].astype(int),
                         "PAS": answers["pas_resp"].astype(int) - 48,
                         "accuracy": np.where(answers["decision_resp"] == answers["correct_response"], "Correct", "Incorrect"),
                         "confidence": answers["conf_resp"].astype(int) - 48})


def target_snr(waveforms, sampling_rate):
    """MEG/EEG Kit's single-harmonic SNR divides target power by RMS neighbor power."""
    frequencies, power = welch(waveforms, fs=sampling_rate, nperseg=waveforms.shape[-1], window="hann",
                               detrend="constant", axis=-1, scaling="density")
    bins = np.array([np.argmin(abs(frequencies - hz)) for hz in TARGETS])
    candidates = bins[:, None] + np.r_[-12:-2, 3:13]
    if candidates.min() < 0 or candidates.max() >= len(frequencies):
        raise ValueError("The Welch spectrum does not cover both full SNR neighborhoods.")
    rms_noise = np.sqrt(np.mean(power[:, candidates] ** 2, axis=-1))
    if not np.isfinite(rms_noise).all() or np.any(rms_noise <= 0):
        raise ValueError("The ROI contains an unavailable Welch noise estimate.")
    return frequencies[bins], np.sqrt(power[:, bins] ** 2) / rms_noise


def condition_results(epochs, channels, trials, participant, check):
    if len(epochs) != len(trials) or epochs.shape[1:] != (len(channels), 10001):
        raise ValueError("Behavioural responses and complete 10001-sample EEG trials must align one-to-one.")
    channel_index = {name: n for n, name in enumerate(channels)}
    roi_picks = {roi: [channel_index[ch] for ch in names] for roi, names in ROIS.items()}
    records = []
    for contrast, group in trials.groupby("contrast", sort=False):
        subsets = [("contrast", "all", group.index)]
        for dimension in ("PAS", "accuracy", "confidence"):
            for level, rows in group.groupby(dimension, sort=True):
                if dimension != "confidence" or level <= 4:
                    subsets.append((dimension, str(level), rows.index))
        for dimension, level, indices in subsets:
            check()
            frequencies, snr = target_snr(epochs[indices].mean(axis=0), 250)
            for roi, picks in roi_picks.items():
                for i, value in enumerate(snr[picks].mean(axis=0)):
                    records.append({"participant": participant, "contrast": contrast, "dimension": dimension,
                                    "level": level, "trials": len(indices), "roi": roi,
                                    "nominal_hz": TARGETS[i], "measured_bin_hz": frequencies[i], "snr": value})
    return pd.DataFrame.from_records(records)
