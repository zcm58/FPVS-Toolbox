"""De Rosa et al. (2022), from deposited amplitude spectra to regional responses."""
from concurrent.futures import CancelledError
from hashlib import sha256
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from scipy.io import loadmat

from Main_App.processing.trimmed_spectral_baseline import trimmed_neighbor_bca
from Tools.Stats.analysis.repeated_m_anova import run_repeated_measures_anova


CONDITIONS = ("Pseudofonts", "Nonwords", "Pseudowords", "Words")  # C1 to C4 in the ROI table
ELECTRODES = tuple(f"{bank}{n}" for bank in "ABCD" for n in range(1, 33))
HARMONICS = np.array([1.2, 2.4, 3.6, 4.8, 6., 12., 18., 24.])
ROI = {"L": (9, 10, 11, 127, 15), "R": (38, 39, 40, 43, 28),
       "Occ": (*range(9, 17), *range(22, 30), 40, 41, 39, 38)}
ELECTRODE_TABLE = "SbjxCondxHarmonicxElectrode_data.txt"
ROI_TABLE = "Summed_BaselineCorrectedAmplitudes.txt"
ARCHIVE = {
    "Pseudofonts.mat": ("8bkth", "2093386d1a8f2db8fe1ba3b9caab74a9c8674543c0522ff7761cff80c0f5f8e3"),
    "Nonwords.mat": ("kb8g2", "064bdc69eb853a48a7a7bbdda12d0d4b16615ff549af585f669fdada119d7fc7"),
    "Pseudowords.mat": ("4u7sa", "23ae1f35ae8f5c75c2c323269b07bfd71279f90269a400b3bfc7aedd88293170"),
    "Words.mat": ("tkuj3", "95f70f375bb77b2ba08f644a18d7206672898c9de4c24f04d127d2a6ec95ac90"),
    ELECTRODE_TABLE: ("n3ecv", "73672fba7507361e2dfab3d827a19fd55675234fcfed9f1ad2e40aaf9ad4709f"),
    ROI_TABLE: ("xv3kw", "4adb4f163aa79be5edc478d0aaba16b42576ec3d70d092af157085afb78adefd"),
}


def _participant_ids(participant):
    if participant is None:
        return np.arange(1, 30)
    value = str(participant).strip()
    if not value.isascii() or not value.isdigit() or len(value) > 3 or not 1 <= int(value) <= 29:
        raise ValueError("Select a De Rosa analysis index from 1 to 29.")
    return np.array([int(value)])


def _find_inputs(source, checkpoint):
    files = {}
    for name, (_, expected) in ARCHIVE.items():
        checkpoint()
        matches = [p for p in source.rglob(name) if p.is_file()]
        if not matches and name in (ROI_TABLE, ELECTRODE_TABLE):
            continue
        if len(matches) != 1:
            raise ValueError(f"Select a study folder containing exactly one copy of {name}.")
        digest = sha256()
        with matches[0].open("rb") as stream:
            while chunk := stream.read(4 * 1024 * 1024):
                checkpoint()
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise ValueError(f"{name} differs from the deposited De Rosa file (SHA-256 mismatch).")
        files[name] = matches[0]
    return files


def _spectra(path, ids, checkpoint):
    """Compute from Y_all, then compare with the stored BC_all at the same coordinates."""
    mat = loadmat(path, variable_names=["Y_all", "BC_all", "f", "Fs", "L"])
    hz = mat["f"].ravel()
    if (mat["Y_all"].shape != (7681, 128, 29) or mat["BC_all"].shape != mat["Y_all"].shape
            or mat["Fs"].item() != 256 or mat["L"].item() != 15360
            or not np.allclose(hz, np.arange(7681) / 60, rtol=0, atol=2e-14)):
        raise ValueError("Unrecognized De Rosa frequency grid, sampling rate or amplitude dimensions.")
    amplitude, reference = mat["Y_all"], mat["BC_all"]
    if len(ids) == 1:
        selection = slice(ids[0] - 1, ids[0])
        amplitude, reference = amplitude[:, :, selection], reference[:, :, selection]
    # The archive zero-fills the first 11 and the final 12 BC rows. One of the
    # upper rows still has a mathematically complete window. Audit it separately.
    first, stop = 11, len(hz) - 11
    candidate_hz = np.union1d(HARMONICS, [7.2, 14.4, 21.6, 28.8])
    targets = np.rint(candidate_hz * 60).astype(int)
    target_bca = trimmed_neighbor_bca(amplitude, targets)
    harmonic_data = dict(zip(candidate_hz, target_bca))
    frequency_rows = []
    for start in range(first, stop, 96):
        checkpoint()
        bins = np.arange(start, min(start + 96, stop))
        errors = trimmed_neighbor_bca(amplitude, bins) - reference[bins]
        maximum = np.max(np.abs(errors), axis=(1, 2))
        rms = np.sqrt(np.mean(errors**2, axis=(1, 2)))
        identical = np.count_nonzero(errors == 0, axis=(1, 2))
        for i, idx in enumerate(bins):
            status = "archive_zero_fill" if idx == stop - 1 else "both_computed"
            frequency_rows.append((hz[idx], status, maximum[i], rms[i], identical[i]))
    return harmonic_data, frequency_rows


def _outputs(condition, values, ids):
    harmonic_rows, roi_rows = [], []
    for hz in HARMONICS:
        for idx, scores in zip(ids, values[hz].T):
            harmonic_rows.append((idx, condition, hz, *scores))
    for region, electrodes in ROI.items():
        response = "base" if region == "Occ" else "oddball"
        frequencies = HARMONICS[4:] if response == "base" else HARMONICS[:4]
        indices = np.array(electrodes) - 1   # authors' one-based MATLAB channel order
        # The authors stored single-precision targets in a double-precision
        # BC matrix before averaging electrodes and summing harmonics.
        sums = sum(values[hz][indices].mean(axis=0, dtype=np.float64) for hz in frequencies)
        roi_rows.extend((idx, condition, response, region, val) for idx, val in zip(ids, sums))
    return harmonic_rows, roi_rows


def _electrode_reference(table, condition, values, ids):
    selected = table[table["contrast"].eq(condition.lower()) & table["sbjID"].isin(ids)]
    # Keep the labels as printed. The paper and MATLAB ROI code select the
    # 6-Hz series; quantify BOTH readings for the differently labelled table.
    corrected_labels = {7.2: 6., 14.4: 12., 21.6: 18., 28.8: 24.}
    rows = []
    for _, record in selected.iterrows():
        idx, label = int(record["sbjID"]), record["harmonic"]
        expected = record.loc[list(ELECTRODES)].to_numpy(dtype=float)
        col = int(np.searchsorted(ids, idx))
        recipe = corrected_labels.get(label, label)
        direct = np.max(np.abs(values[label][:, col] - expected))
        mapped = np.max(np.abs(values[recipe][:, col] - expected))
        rows.append((idx, condition, label, recipe, direct, mapped))
    return rows


def _group_results(roi, out):
    baseline = []
    for (condition, region), rows in roi.groupby(["condition", "region"], sort=False):
        y = rows["amplitude_uv"].to_numpy()
        result = stats.ttest_1samp(y, 0)
        ci = result.confidence_interval()
        baseline.append((condition, region, len(y), y.mean(), ci.low, ci.high,
                         result.statistic, result.df, result.pvalue))
    pd.DataFrame(baseline, columns=["condition", "region", "n", "mean_uv", "ci95_low_uv",
                                    "ci95_high_uv", "t", "df", "p_two_sided"]).to_csv(out / "one_sample_tests.csv", index=False)
    models = []
    for response, within in [("oddball", ["condition", "region"]), ("base", ["condition"])]:
        data = roi.loc[roi.response == response]
        table = run_repeated_measures_anova(data, "amplitude_uv", within, "sbj")
        if response == "base":
            # The single-factor backend includes a residual row and may return
            # empty DF columns. These df follow from the balanced design.
            table = table[table.Effect == "condition"].copy()
            table["Num DF"] = data.condition.nunique() - 1
            table["Den DF"] = table["Num DF"] * (data.sbj.nunique() - 1)
        table["Num DF (GG)"] = table["Num DF"] * table["epsilon (GG)"]
        table["Den DF (GG)"] = table["Den DF"] * table["epsilon (GG)"]
        table.insert(0, "response", response)
        models.append(table)
    pd.concat(models, ignore_index=True).to_csv(out / "anova.csv", index=False)
    base = roi.loc[roi.response == "base"].pivot(index="sbj", columns="condition", values="amplitude_uv")
    pairs = []
    for first, second in combinations(CONDITIONS, 2):
        delta = base[first] - base[second]
        result = stats.ttest_1samp(delta, 0)
        ci = result.confidence_interval()
        pairs.append((first, second, delta.mean(), ci.low, ci.high, result.statistic, result.df,
                      result.pvalue, min(1., 6 * result.pvalue)))
    pd.DataFrame(pairs, columns=["condition_a", "condition_b", "a_minus_b_uv", "ci95_low_uv", "ci95_high_uv",
                                "t", "df", "p_two_sided", "p_bonferroni_six"]).to_csv(out / "base_pairwise.csv", index=False)


def run_study(input_dir, output_dir, *, participant=None, progress=None, cancelled=None):
    """Run the fixed 60-second whole-trial De Rosa protocol in a replay staging directory."""
    def checkpoint():
        if cancelled is not None and cancelled():
            raise CancelledError("De Rosa replay cancelled.")

    source, out = Path(input_dir), Path(output_dir)
    ids = _participant_ids(participant)
    if progress:
        progress(0, 5, "Checking De Rosa source files")
    files = _find_inputs(source, checkpoint)
    out.mkdir(parents=True, exist_ok=True)
    table = pd.read_csv(files[ELECTRODE_TABLE], sep=r"\s+") if ELECTRODE_TABLE in files else None
    spectral_rows, harmonic_rows, roi_rows, electrode_checks = [], [], [], []
    for number, condition in enumerate(CONDITIONS, 1):
        checkpoint()
        if progress:
            progress(number - 1, 5, f"Computing {condition} baseline and regional responses")
        values, audit = _spectra(files[condition + ".mat"], ids, checkpoint)
        harmonics, regions = _outputs(condition, values, ids)
        harmonic_rows.extend(harmonics)
        roi_rows.extend(regions)
        spectral_rows.extend((condition, *row) for row in audit)
        if table is not None:
            electrode_checks.extend(_electrode_reference(table, condition, values, ids))

    checkpoint()
    if progress:
        progress(4, 5, "Comparing references and writing De Rosa results")
    pd.DataFrame(harmonic_rows, columns=["sbj", "condition", "frequency_hz", *ELECTRODES]).to_csv(
        out / "harmonic_amplitudes_uv.csv", index=False, float_format="%.17g")
    roi = pd.DataFrame(roi_rows, columns=["sbj", "condition", "response", "region", "amplitude_uv"])
    roi.to_csv(out / "roi_responses.csv", index=False)
    audit = pd.DataFrame(spectral_rows, columns=["condition", "frequency_hz", "comparison", "max_abs_uv", "rms_uv",
                                                 "exactly_equal_values"])
    audit.to_csv(out / "spectral_agreement.csv", index=False)
    shared = audit[audit.comparison == "both_computed"]
    result = {
        "participant_indices": ids.tolist(), "n_participants": len(ids), "roi_endpoints": len(roi),
        "spectrum_values_compared": len(shared) * len(ids) * len(ELECTRODES),
        "spectrum_values_exact": int(shared.exactly_equal_values.sum()),
        "spectrum_max_abs_uv": float(shared.max_abs_uv.max()), "spectrum_rms_uv": float(np.sqrt(np.mean(shared.rms_uv**2))),
        "last_complete_bin_archive_zero_hz": float(audit.loc[audit.comparison == "archive_zero_fill", "frequency_hz"].iloc[0]),
        "source_boundary": "Deposited uncorrected amplitude spectra (Y_all), after the authors’ preprocessing, averaging and FFT.",
        "out_of_scope": "Raw BDF to FFT, the original visual channel/ICA decisions, Bayes factors, cluster tests and 30-second windows.",
        "sources": {name: {"url": f"https://osf.io/download/{ARCHIVE[name][0]}/", "sha256": ARCHIVE[name][1]}
                    for name in files},
        "roi_reference": None, "electrode_reference": None,
    }
    if table is not None:
        checks = pd.DataFrame(electrode_checks, columns=["sbj", "condition", "source_label_hz", "paper_frequency_hz",
                                                        "literal_max_abs_uv", "paper_frequency_max_abs_uv"])
        checks.to_csv(out / "electrode_reference_agreement.csv", index=False)
        result["electrode_reference"] = {
            "channel_values_compared": len(checks) * len(ELECTRODES),
            "missing_analysis_indices": sorted(set(ids.tolist()).difference(checks.sbj)),
            "literal_max_abs_uv": None if checks.empty else float(checks.literal_max_abs_uv.max()),
            "paper_frequency_max_abs_uv": None if checks.empty else float(checks.paper_frequency_max_abs_uv.max()),
        }
    if ROI_TABLE in files:
        reference = pd.read_csv(files[ROI_TABLE], sep=r"\s+").rename(columns={"amplitude": "reference_uv", "hemisph": "region"})
        reference["condition"] = reference.cond.map({f"C{i}": condition for i, condition in enumerate(CONDITIONS, 1)})
        match = roi.merge(reference, how="left", on=["sbj", "condition", "response", "region"], validate="one_to_one")
        if match.reference_uv.isna().any():
            raise ValueError("Missing a participant or condition in the deposited ROI reference.")
        match["difference_uv"] = match.amplitude_uv - match.reference_uv
        match["matches_five_significant_digits"] = match.amplitude_uv.map(lambda value: float(f"{value:.5g}")) == match.reference_uv
        match.to_csv(out / "roi_reference_agreement.csv", index=False)
        result["roi_reference"] = {"compared": len(match), "max_abs_uv": float(match.difference_uv.abs().max()),
                                   "equal_at_five_significant_digits": int(match.matches_five_significant_digits.sum())}
    if len(ids) > 1:
        _group_results(roi, out)
    checkpoint()
    if progress:
        progress(5, 5, "De Rosa results ready")
    return result
