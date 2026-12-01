"""Compare a finished ordinary Toolbox GUI project with independent Letswave outputs."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd
from scipy.io import loadmat

from Main_App.io.spectral_data import read_spectral_sheet
from Main_App.projects import load_project_dataset_index


def compare(project, report, reference, authors_script):
    index = load_project_dataset_index(project)
    channel_source = authors_script.read_text(encoding="utf-8", errors="replace")
    labels = re.search(r"chanLabel\s*=\s*\{([^}]+)\}", channel_source).group(1)
    montage = [name.upper() for name in re.findall(r"'([^']+)'", labels)]
    assert len(set(montage)) == len(montage) == 64
    padding = pd.read_csv(reference / "trial_padding.csv")
    assert len(padding) == 87 and not padding.file.duplicated().any()
    cell_results = []
    for record in index.workbooks:
        key = record.participant_id, record.condition
        original = loadmat(reference / f"{key[0]}_{key[1]}.mat", simplify_cells=True)
        # Confirm the original MATLAB row identity before substituting scalp names.
        assert list(original["labels"]) == [f"{bank}{n}" for bank in "AB" for n in range(1, 33)]
        published = np.asarray(original["amplitude_uv"])
        result = read_spectral_sheet(record.path)
        meta = result.attrs["spectral_metadata"]
        assert meta["full_fft_units"] == "uV" and meta["fft_sample_count"] == 14_999
        frequencies = np.array(meta["frequencies_hz"])
        assert len(frequencies) == 7500 and published.shape == (64,7499)
        np.testing.assert_allclose(frequencies[:-1], original["frequency_hz"], rtol=0, atol=5e-14)
        result = result.set_index("Electrode")
        result.index = result.index.str.upper()
        assert result.index.is_unique and set(result.index) == set(montage)
        diff = np.abs(result.loc[montage].to_numpy()[:, :-1] - published)
        assert np.isfinite(diff).all()
        trials = padding[(padding.participant == int(key[0][1:])) & (padding.condition == key[1])]
        assert set(trials.repetition) == {1,2,3}
        worst = np.unravel_index(diff.argmax(), diff.shape)
        cell_results.append(dict(participant=key[0], condition=key[1], shared_values=diff.size,
                                 max_abs_uv=float(diff[worst]), rms_uv=float(np.sqrt(np.mean(diff**2))),
                                 worst_electrode=montage[worst[0]], worst_bin_hz=float(frequencies[worst[1]]),
                                 shortened_padding=int(trials.shorter_padding.sum())))
    assert len(cell_results) == 29
    join = ["participant","condition","region"]
    observed = pd.read_csv(report / "responses.csv")
    expected = pd.read_csv(reference / "responses.csv")
    combined = observed.merge(expected, on=join, how="outer", validate="one_to_one",
                              indicator=True, suffixes=("_gui","_matlab"))
    assert len(combined) == 87 and combined._merge.eq("both").all()
    err = (combined.snr_gui - combined.snr_matlab).abs()
    assert np.isfinite(err).all()
    matches = combined.highest_snr_gui.eq(combined.highest_snr_matlab.astype(bool))
    cells = pd.DataFrame(cell_results)
    return cells, dict(shared_amplitudes=int(cells.shared_values.sum()),
                       max_abs_uv=float(cells.max_abs_uv.max()),
                       rms_uv=float(np.sqrt(np.average(cells.rms_uv**2, weights=cells.shared_values))),
                       gui_only_last_bin_hz=float(frequencies[-1]),
                       trials_with_shortened_padding=int(cells.shortened_padding.sum()),
                       unchanged_padding_cells=int(cells.shortened_padding.eq(0).sum()),
                       region_comparisons=len(err), max_snr_difference=float(err.max()),
                       rank_decisions_matched=int(matches.sum()))


def compare_article(report, reference):
    keys = ["participant","condition","region"]
    gui = pd.read_csv(report / "responses.csv")
    matlab = pd.read_csv(reference / "article_responses.csv")
    cells = gui.merge(matlab, on=keys, how="outer", validate="one_to_one", indicator=True)
    assert len(cells) == 87 and cells._merge.eq("both").all()
    snr_error = (cells.snr - cells.article_snr).abs()
    z_error = (cells.local_z - cells.article_z).abs()
    assert np.isfinite(snr_error).all() and np.isfinite(z_error).all()
    return dict(region_comparisons=len(cells), max_snr_difference=float(snr_error.max()),
                max_local_z_difference=float(z_error.max()),
                rank_decisions_matched=int(cells.highest_local_z.eq(cells.article_rank.astype(bool)).sum()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("project","report","reference","authors_script","output"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--article-report", type=Path)
    args = parser.parse_args()
    cells, summary = compare(args.project, args.report, args.reference, args.authors_script)
    args.output.mkdir(parents=True, exist_ok=True)
    cells.to_csv(args.output / "barnes_guided_cells.csv", index=False)
    table = Path(__file__).parent / "validation_results" / "barnes_published_tables.csv"
    groups = pd.read_csv(args.report / "group.csv")
    compared = pd.read_csv(table).merge(groups, on=["condition","region"], how="outer", indicator=True,
                                        suffixes=("_paper","_gui"), validate="one_to_one")
    assert len(compared) == 9 and compared._merge.eq("both").all()
    compared["same_significance_at_0_05"] = compared.p_greater.lt(.05) == compared.p_printed.map(
        lambda value: float(value.removeprefix("<")) < .05)
    compared.drop(columns=["_merge","group","session"]).to_csv(args.output / "barnes_guided_groups.csv", index=False)
    if args.article_report:
        sensitivity = compare_article(args.article_report, args.reference)
        summary["article_noise_and_rank"] = sensitivity
        pd.read_csv(args.article_report / "group.csv").to_csv(args.output / "barnes_guided_article_groups.csv", index=False)
        if (sensitivity["max_snr_difference"] > 1e-8 or sensitivity["max_local_z_difference"] > 1e-8
                or sensitivity["rank_decisions_matched"] != 87):
            raise SystemExit("The article interpretation differs from the independent calculation.")
    text = json.dumps(summary, allow_nan=False, indent=2)
    (args.output / "barnes_guided_summary.json").write_text(text+"\n", encoding="utf-8")
    print(text)
    if summary["max_abs_uv"] > 1e-8 or summary["max_snr_difference"] > 1e-8 or summary["rank_decisions_matched"] != 87:
        raise SystemExit("The run exceeds the declared absolute comparison tolerances.")
