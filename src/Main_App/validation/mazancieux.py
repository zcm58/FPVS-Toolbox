"""Recompute Mazancieux et al.'s power-SNR endpoints from public raw data."""
from __future__ import annotations

from concurrent.futures import CancelledError
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
import json

import pandas as pd

from .mazancieux_release import FILES
from .published_replay import _sha256


RECORDINGS = {name.split("/")[1].split(".")[0]: name for name in FILES if name.endswith(".bdf")}
PUBLISHED_MISSING_EEG = ("27", "32")


RECIPES = {
    "released_code": "Resample to 250 Hz, FIR 0.1–30 Hz, then PyPREP and interpolation.",
    "paper_order_100hz": "PyPREP and interpolation on native data, FIR 0.1–100 Hz, then resample to 250 Hz. Unspecified parameters follow the released implementation.",
}


def run_study(input_dir, output_dir, *, participant=None, progress=None, cancelled=None,
              recipe="released_code", completed_runs_root=None) -> dict:
    from .mazancieux_preprocessing import prepare_epochs
    from .mazancieux_alignment import AlignmentError, read_alignment
    from .mazancieux_receipts import ALGORITHM_VERSION, PREVIOUS_COMPLETE_VERSION, copy_verified, identity, write_receipt
    from .mazancieux_spectra import condition_results, response_table

    source, output = Path(input_dir), Path(output_dir)
    if recipe not in RECIPES:
        raise ValueError("Choose the released-code method or the paper-order 0.1–100 Hz sensitivity method.")
    ids = sorted(RECORDINGS, key=int) if participant is None else [str(participant)]
    for pid in ids:
        if pid not in RECORDINGS:
            raise ValueError(f"No published Mazancieux BDF is available for participant {pid}.")
    inputs = {}
    for pid in ids:
        for name in (RECORDINGS[pid], f"Behaviour/sub-{pid}/FreqTagStim_sub-{pid}.csv"):
            if not (source / name).is_file():
                raise ValueError(f"Missing Mazancieux archive file: {name}. Select an individual participant or extract every available recording.")
            inputs[name] = FILES[name]

    def check():
        if cancelled and cancelled():
            raise CancelledError("Mazancieux replay cancelled.")

    results = []
    behaviour = []
    review_counts = []
    reused = []
    included_ids = []
    exclusions = {}
    for position, pid in enumerate(ids):
        def notify(label):
            check()
            if progress:
                progress(position, len(ids), f"Participant {pid} · {label}")

        notify("Verify archive files")
        bdf, csv = RECORDINGS[pid], f"Behaviour/sub-{pid}/FreqTagStim_sub-{pid}.csv"
        for name in (bdf, csv):
            if _sha256(source / name, check) != inputs[name]:
                raise ValueError(f"{name} differs from the published Mazancieux archive.")
        trials = response_table(source / csv, pid)
        behaviour.append(trials.assign(participant=pid))
        notify("Match recorded PAS and accuracy markers to behavioural blocks")
        try:
            alignment, audit = read_alignment(source / bdf, source / csv, trials)
        except AlignmentError as exc:
            if participant is not None:
                raise
            exclusions[pid] = str(exc)
            continue
        chosen = alignment.loc[alignment.disposition == "included"].reset_index(drop=True)
        folder = output / f"sub-{pid}"
        expected = identity(pid, recipe, {bdf: inputs[bdf], csv: inputs[csv]})
        cached = copy_verified(completed_runs_root, folder, expected, check)
        if (not cached and audit["retained_behavioural_blocks"] == list(range(len(trials)))
                and len(chosen) == len(trials) == len(audit["source_code_10_samples"])):
            # V1 paired complete epochs positionally. Identical imported blocks,
            # corroborated by both kinds of raw response markers, permit reuse.
            cached = copy_verified(completed_runs_root, folder, dict(expected, algorithm=PREVIOUS_COMPLETE_VERSION), check)
        if cached:
            notify("Reused verified EEG and ROI files")
            evidence = json.loads((folder / "preprocessing.json").read_text(encoding="utf-8"))
            measures = pd.read_csv(folder / "roi_snr.csv", dtype={"participant": str, "level": str},
                                   float_precision="round_trip")
            reused.append(pid)
        else:
            with TemporaryDirectory(dir=output, prefix=f".prep-{pid}-") as temp:
                epochs, channels, evidence = prepare_epochs(source / bdf, Path(temp), notify, recipe=recipe,
                                                           retained_start_indices=audit["retained_start_indices"])
            measures = condition_results(epochs, channels, chosen, pid, check)
            del epochs
            folder.mkdir(exist_ok=True)
            measures.to_csv(folder / "roi_snr.csv", index=False)
        if evidence["source_code_10_samples"] != audit["source_code_10_samples"]:
            raise ValueError("Measured EEG epoch identity differs from the independent Status-channel evidence.")
        indices = alignment["source_start_index"]
        samples = dict(enumerate(evidence["resampled_code_10_samples"]))
        alignment["event_sample_250hz"] = pd.array(indices.map(samples), dtype="Int64")
        alignment.to_csv(folder / "trial_alignment.csv", index=False)
        evidence["trial_alignment"] = audit
        (folder / "preprocessing.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        write_receipt(folder, expected, check)
        included_ids.append(pid)
        review_counts.append({"participant": pid, "sequences": len(chosen), "behaviour_blocks": len(trials),
                              "interpolated_channels": len(evidence["interpolated_channels"]),
                              "excluded_ica_components": len(evidence["ica_excluded_components_zero_based"])})
        results.append(measures)
    check()
    if not results:
        raise AlignmentError(f"No participant had a verifiable EEG/behaviour alignment: {exclusions}")
    combined = pd.concat(results, ignore_index=True)
    combined.to_csv(output / "roi_snr.csv", index=False)
    summary = pd.DataFrame(review_counts)
    summary.to_csv(output / "preprocessing_counts.csv", index=False)
    checks = {}
    if participant is None:
        from .mazancieux_behavior import behavioural_contrasts, discrimination_sensitivity
        from .mazancieux_models import eeg_effects

        notify("Fit published EEG fixed and random effects on the available cohort")
        eeg = eeg_effects(combined)
        eeg.to_csv(output / "eeg_paper_comparison.csv", index=False)
        checks["EEG_models"] = {"available_n": len(included_ids), "published_n": 32,
                               "statsmodels_version": version("statsmodels"),
                               "paper_effects": len(eeg), "estimated": int(eeg.status.eq("estimated").sum()),
                               "df_and_p_estimated": int(eeg.inference_status.eq("estimated").sum()),
                               "agree_at_alpha_05": int(eeg.same_decision_at_alpha_05.eq(True).sum()),
                               "method": "Available-cohort REML models with one-df Satterthwaite tests and two-sided p values. The paper's lmerTest results refer to 32 participants. Singular or non-estimable contrast uncertainty is reported in the comparison table."}

        for field, published in (("interpolated_channels", 6.59), ("excluded_ica_components", 1.38)):
            checks[field] = {"available_cohort_mean": float(summary[field].mean()),
                             "available_cohort_sd": float(summary[field].std()) if len(summary) > 1 else None, "available_n": len(included_ids),
                             "published_mean": published, "published_n": 32}
        extra = [f"Behaviour/sub-{pid}/FreqTagStim_sub-{pid}.csv" for pid in PUBLISHED_MISSING_EEG]
        if all((source / name).is_file() for name in extra):
            for pid, name in zip(PUBLISHED_MISSING_EEG, extra, strict=True):
                if _sha256(source / name, check) != FILES[name]:
                    raise ValueError(f"{name} differs from the published Mazancieux archive.")
                inputs[name] = FILES[name]
                behaviour.append(response_table(source / name, pid).assign(participant=pid))
            all_trials = pd.concat(behaviour, ignore_index=True)
            audit = behavioural_contrasts(all_trials)
            audit.to_csv(output / "behaviour_paper_comparison.csv", index=False)
            subjects, sensitivity = discrimination_sensitivity(all_trials)
            subjects.to_csv(output / "participant_d_prime.csv", index=False)
            sensitivity.to_csv(output / "d_prime_paper_comparison.csv", index=False)
            checks["behaviour"] = {"participants": 32, "effects": len(audit),
                                   "agree_at_published_precision": int(audit["agrees_at_published_precision"].sum())}
        else:
            checks["behaviour"] = {"status": "Full behavioural comparison requires both sub-27 and sub-32 task logs."}
    if progress:
        progress(len(ids), len(ids), "Finished individual ROI spectra")
    return {"participants": included_ids, "alignment_exclusions": exclusions, "published_cohort_n": 32, "archive_available_n": 30,
            "published_participants_without_bdf": list(PUBLISHED_MISSING_EEG),
            "input_stage": "Raw BioSemi EEG and behavioural frame logs",
            "source_sha256": inputs, "n_roi_condition_rows": len(combined), "cohort_checks": checks,
            "algorithm_version": ALGORITHM_VERSION, "verified_participant_reuse": reused,
            "comparison_scope": "Power-SNR reconstruction. Public raw EEG is missing for two published participants. Original PyPREP seed, software versions and participant-level EEG endpoints were not released.",
            "recipe": recipe, "preprocessing_order": RECIPES[recipe],
            "shared_method": "PyPREP RANSAC seed 21 is fixed for this replay. MNE FastICA seed 21, Fp1/Fp2 absolute correlation >0.5, average reference and single-precision FIF round-trip. Welch on 10001 samples. SNR uses RMS of 20 neighboring powers, skipping two bins per side."}
