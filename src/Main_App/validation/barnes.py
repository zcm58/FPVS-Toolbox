"""Barnes et al. (2021), raw BioSemi trials to Tables 1–2 and individual detection.

The OSF Letswave workflow specifies the filter widths, onset, 14,999-sample
linear-resampling grid, repetition average and local-noise settings. The article
and the workflow describe different individual rank metrics, so we export both.
"""
from __future__ import annotations

from concurrent.futures import CancelledError
import csv
from hashlib import file_digest
from pathlib import Path
import re

import mne
import numpy as np
from scipy.stats import wilcoxon

from Main_App.exports.post_process import _amplitude_spectrum, _mean_epochs_float64
from Main_App.processing.pipeline_plan import resolve_pipeline_plan
from Main_App.processing.fft_hann_filter import bandpass_mask, filter_segment
from Tools.Stats.analysis.noise_utils import compute_qc14_standard_metrics_for_channels
from .barnes_release import BDF_SHA256

COHORT = (2, 3, 4, 6, 7, 8, 9, 10, 11, 12)
CONDITIONS = ("faces", "words_original", "words_large")
FILE_CONDITIONS = {"facesscram": "faces", "facescram": "faces", "facesram": "faces",
                   "wpwnormal": "words_original", "wpwlarge": "words_large"}
SCALP = tuple(f"{letter}{i}" for letter in ("A", "B") for i in range(1, 33))
REGIONS = {"left": ("A22", "A23", "A25", "A26", "A27"), "right": ("B27", "B28", "B30", "B31", "B32"), "Oz": ("A29",)}
NOISE_OFFSETS = (*range(-10, -1), *range(2, 11))
SAMPLE_COUNT = 14999


def _input_trials(folder: Path, ids):
    by_key = {}
    for path in folder.rglob("*"):
        if path.suffix.lower() != ".bdf" or path.name.startswith("._"):
            continue
        if path.name.lower() == "p07_trail02_wpwnormal.bdf":
            # The source labels the replacement "02real"; the earlier 1-second BDF has no onset.
            continue
        match = re.fullmatch(r"p(\d+)_(?:trial|trail)(\d+)(?:real)?_(.+)", path.stem, re.I)
        if not match:
            continue
        pid, repetition = map(int, match.groups()[:2])
        condition = FILE_CONDITIONS.get(re.sub("[^a-z]", "", match[3].lower()))
        if pid not in ids or condition is None:
            continue
        key = (pid, condition, repetition)
        if key in by_key:
            raise ValueError(f"Duplicate recording for Barnes participant {pid}, {condition}, trial {repetition}.")
        by_key[key] = path
    expected = {(p, c, r) for p in ids for c in CONDITIONS for r in (1, 2, 3)}
    # The sole public version of eegdata.zip lacks all three sub02 face BDFs.
    expected.difference_update((2, "faces", r) for r in (1, 2, 3))
    if set(by_key) != expected:
        raise ValueError(f"Unexpected Barnes trial coverage. Missing {sorted(expected - by_key.keys())}, extra {sorted(by_key.keys() - expected)}.")
    return by_key


def _trial(path):
    with mne.io.read_raw_bdf(path, preload=False, verbose="ERROR") as raw:
        rate = raw.info["sfreq"]
        if rate != 2048 or tuple(raw.ch_names[:64]) != SCALP or "Status" not in raw.ch_names:
            raise ValueError(f"Unexpected BioSemi sampling rate, cap order or status channel in {path.name}.")
        status = raw.get_data(picks=["Status"])[0].astype(np.int64) & 0xffff
        onsets = np.flatnonzero((status == 255) & np.r_[True, status[:-1] != 255])
        if onsets.size != 1:
            raise ValueError(f"Expected one code 255 in {path.name}, found {onsets.size}.")
        # FieldTrip reports sample numbers from one. The archived LW6 BDF importer
        # converts that sample directly to seconds. The full-contrast crop starts 2 s later.
        start = int(onsets[0]) + 1 + 2 * int(rate)
        coords = start + np.arange(SAMPLE_COUNT) * (rate / 250)
        indices = coords.astype(np.intp)
        if indices[-1] + 1 >= raw.n_times:
            raise ValueError(f"Recording ends before the published crop in {path.name}.")
        frac = coords - indices
        full = raw.get_data(picks=list(SCALP), units="uV")
    mask = bandpass_mask(full.shape[1], rate, .1, 100)
    out = np.empty((len(SCALP), SAMPLE_COUNT))
    for offset in range(0, len(SCALP), 8):
        section = slice(offset, offset + 8)
        filtered = filter_segment(full[section], mask)
        out[section] = filtered[:, indices] + frac * (filtered[:, indices + 1] - filtered[:, indices])
    out -= out.mean(axis=0)
    return out, int(onsets[0])


def _paper_metrics(data, index):
    """Article text: ten neighbors on each side after skipping adjacent bins; remove the single largest."""
    neighbors = np.concatenate((data[:, index - 11:index - 1], data[:, index + 2:index + 12]), axis=1)
    retained = np.sort(neighbors, axis=1)[:, :-1]
    mean, sd = retained.mean(axis=1), retained.std(axis=1, ddof=1)
    if np.any(mean <= 0) or np.any(sd <= 0):
        raise ValueError("The article's local noise is unavailable.")
    return [(data[:, index] / mean).mean(), ((data[:, index] - mean) / sd).mean()]


def _article_rank_z(z_profile):
    """Compare the center with 19 flank z-scores after the article's exclusions."""
    # Input positions span offsets -11..11. Omit the two adjacent bins and the
    # largest of the remaining 20 flanks. A tie for the retained maximum fails.
    flanks = np.r_[z_profile[:10], z_profile[13:]]
    return bool(z_profile[11] > np.partition(flanks, -2)[-2])


def _summaries(amplitudes, frequency, *, paper_noise=False):
    rows = []
    extent = 11 if paper_noise else 10
    for roi, labels in REGIONS.items():
        channels = [SCALP.index(label) for label in labels]
        data = amplitudes[channels]
        targets = (10.0007,) if roi == "Oz" else (2.00014, 4.00028, 6.00042)
        windows = []
        for target in targets:
            center = int(np.abs(frequency - target).argmin())
            values = []
            for index in range(center - extent, center + extent + 1):
                if paper_noise:
                    values.append(_paper_metrics(data, index))
                    continue
                metrics = compute_qc14_standard_metrics_for_channels(
                    data, target_idx=index, candidate_bin_indices=[index + off for off in NOISE_OFFSETS],
                )
                if metrics is None or any(m.snr is None or m.local_z is None for m in metrics):
                    raise ValueError(f"Unavailable local noise around {target} Hz in {roi}.")
                # Sample SD in Letswave vs population SD in the Toolbox z statistic;
                # all these interior bins retain 16 values after min/max removal.
                values.append([np.mean([m.snr for m in metrics]),
                               np.mean([m.local_z for m in metrics]) * np.sqrt(15 / 16)])
            windows.append(values)
        profile = np.mean(windows, axis=0)
        window = profile[extent-10:extent+11]
        flags = (window[10] > np.max(np.delete(window, 10, axis=0), axis=0)).tolist()
        row = {"region": roi, "snr": float(window[10, 0]), "z_score": float(window[10, 1]),
               "highest_snr": flags[0], "highest_z": flags[1]}
        if paper_noise:
            row["article_rank_z"] = _article_rank_z(profile[:, 1])
        rows.append(row)
    return rows


def _write(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def run_study(input_dir, output_dir, *, participant=None, progress=None, cancelled=None):
    """Run all ten analyzed participants, or one ID, from extracted trial BDFs."""
    ids = COHORT if participant is None else (int(participant),)
    if not set(ids) <= set(COHORT):
        raise ValueError("Select a Barnes participant from 2–4 or 6–12.")
    trials = _input_trials(Path(input_dir), ids)
    out = Path(output_dir)
    plan = resolve_pipeline_plan()
    rows, paper_rows, receipts = [], [], []
    for pid in ids:
        for condition in CONDITIONS:
            if (pid, condition, 1) not in trials:
                continue
            signals = []
            for repetition in (1, 2, 3):
                if cancelled and cancelled():
                    raise CancelledError()
                path = trials[pid, condition, repetition]
                if progress:
                    progress(len(receipts), len(trials), f"Barnes participant {pid}, {condition}, trial {repetition}")
                with path.open("rb") as stream:
                    digest = file_digest(stream, "sha256").hexdigest()
                if BDF_SHA256.get(path.name.casefold()) != digest:
                    raise ValueError(f"{path.name} differs from the published Barnes BDF.")
                signal, onset = _trial(path)
                signals.append(signal)
                receipts.append(dict(participant=pid, condition=condition, trial=repetition, file=path.name,
                                     sha256=digest, onset_zero_based=onset))
            average = plan.execute("repetition_average", _mean_epochs_float64, np.stack(signals))
            frequency, amplitude = plan.execute("spectrum", _amplitude_spectrum, average, 250.)
            np.savez(out / f"sub{pid:02}-{condition}.npz", frequency_hz=frequency, channels=SCALP, amplitude_uV=amplitude)
            rows.extend({"participant": pid, "condition": condition, **r} for r in _summaries(amplitude, frequency))
            paper_rows.extend({"participant": pid, "condition": condition, **r}
                              for r in _summaries(amplitude, frequency, paper_noise=True))
    _write(out / "responses.csv", rows)
    _write(out / "article_noise_responses.csv", paper_rows)
    _write(out / "inputs.csv", receipts)
    if ids == COHORT:
        _write(out / "group.csv", _group_results(rows))
        _write(out / "article_noise_group.csv", _group_results(paper_rows))
    return dict(participants=list(ids), conditions=list(CONDITIONS), raw_trial_count=len(receipts),
                missing_published_cells=(["Participant 2, faces: no raw trials in archive"] if 2 in ids else []),
                input_stage="Original BioSemi BDF", sampling_rate_hz=250, analyzed_samples=SAMPLE_COUNT,
                crop_start_seconds=2, input_archive="https://osf.io/hkz75/", doi="10.3389/fnins.2021.602798",
                methods=["LW6 FFT bandpass 0.1–100 Hz, widths 0.01 and 1 Hz", "linear resampling",
                         "64-channel average reference", "repetition average", "amplitude FFT",
                         "local noise offsets ±2…10 with one minimum and maximum removed"],
                individual_rank="The archive ranks contiguous 21-bin SNR profiles. The article_noise tables also rank z against 19 flanks after skipping adjacent bins and dropping the highest flank.")


def _group_results(rows):
    groups = []
    for condition in CONDITIONS:
        for region in REGIONS:
            cell = [r for r in rows if r["condition"] == condition and r["region"] == region]
            snr = np.array([r["snr"] for r in cell])
            test = wilcoxon(snr - 1, alternative="greater", method="exact")
            summary = dict(condition=condition, region=region, n=len(snr), median=np.median(snr),
                           sd=snr.std(ddof=1), wilcoxon_v=test.statistic, p_greater=test.pvalue,
                           highest_snr=sum(r["highest_snr"] for r in cell), highest_z=sum(r["highest_z"] for r in cell))
            if "article_rank_z" in cell[0]:
                summary["article_rank_z"] = sum(r["article_rank_z"] for r in cell)
            groups.append(summary)
    return groups
