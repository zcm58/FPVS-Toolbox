"""Deterministic statistics cases for comparing checkouts in the same Python environment."""

import hashlib
from pathlib import Path
import pickle


def stats_parity_outputs(work: Path) -> dict[str, str]:
    """Hash complete tables (including dtypes), metadata, progress and BCA values."""
    import numpy as np
    from Tools.Stats.analysis import (
        group_comparisons, lmm_contrasts, repeated_session_analysis, resampling, robust_tests, stability,
    )
    from tests.stats.analysis import test_repeated_session_analysis as visits
    from tests.stats.analysis import test_lmm_contrasts as mixed
    from tests.stats.analysis import test_fixed_predefined_harmonics as bca
    from tests.stats.analysis.test_resampling import _long_group

    def digest(value: object) -> str:
        return hashlib.sha256(pickle.dumps(value, protocol=5)).hexdigest()

    matrix = np.random.default_rng(1729).normal(size=(8, 2))
    # Keep one estimable cell and one constant cell inside the same family.
    matrix[:, 1] = 0.0
    observations = _long_group(matrix, ["A"] * 4 + ["B"] * 4)
    outputs = {}
    for name, run, group_args in (
        ("sign-flip", resampling.run_one_sample_sign_flip_max_t, {}),
        ("label-permutation", resampling.run_group_label_permutation_max_t, {"group_col": "group"}),
    ):
        for mode, limit in (("exact", 512), ("sampled", 1)):
            progress = []
            result = run(
                observations, dv_col="bca", subject_col="participant",
                n_resamples=37, seed=1729, exact_enumeration_limit=limit,
                progress_callback=lambda done, total: progress.append((done, total)),
                **group_args,
            )
            prefix = f"{name}/{mode}"
            outputs[f"{prefix}/cells"] = digest(result.results)
            outputs[f"{prefix}/metadata"] = digest(result.metadata)
            outputs[f"{prefix}/progress"] = digest(progress)

    work.mkdir(parents=True, exist_ok=True)
    workbook = work / "S1_C1.xlsx"
    bca._write_workbook(workbook, subject_idx=1, condition_idx=1)
    rois = {"Excluded": ["O1"], "Available": ["O2"]}
    coverage = bca._managed_coverage_fixture(path=workbook, rois=rois, excluded_channels=("O1",))
    values = bca.fixed_policy._prepare_fixed_predefined_bca_data(
        subjects=["S1"], conditions=["C1", "C2"], subject_data={"S1": {"C1": str(workbook)}},
        base_freq=6.0, oddball_frequency_hz=1.2, rois=rois, final_roi_coverage=coverage,
        settings=bca.normalize_dv_policy({
            "name": bca.FIXED_PREDEFINED_POLICY_NAME, "fixed_harmonic_frequencies_hz": "1.2",
        }),
        log_func=lambda _message: None,
    )
    outputs["released-BCA/values"] = digest(values)
    cell_args = dict(dv_col="bca", subject_col="participant", condition_col="condition", roi_col="roi")
    incomplete = observations.drop(index=0)
    trimmed = matrix[:, 0]
    reports = {
        "group-cells": group_comparisons.run_group_cell_comparisons(observations, group_col="group", **cell_args),
        "visit-changes": repeated_session_analysis.run_repeated_session_analysis(
            visits._complete_data(), contract=visits._contract(), outcomes=visits.OUTCOMES,
        ),
        "one-sample-stability": stability.run_one_sample_leave_one_out_stability(
            incomplete, analysis_scope="available_case", **cell_args,
        ),
        "group-stability": stability.run_two_group_leave_one_out_stability(
            incomplete, analysis_scope="available_case", group_col="group", group_pair=("B", "A"), **cell_args,
        ),
        "one-sample-trimmed": robust_tests.run_one_sample_trimmed_mean_test(trimmed),
        "two-group-trimmed": robust_tests.run_two_group_trimmed_mean_test(trimmed[:4], trimmed[4:]),
    }
    tables = {f"{case}/{sheet}": frame for case, report in reports.items() for sheet, frame in report.to_frames().items()}
    data = mixed._single_group_data()
    fit = mixed._fit("value ~ C(condition, Sum) * C(roi, Sum)", data)
    tables["mixed-model/condition-within-roi"] = lmm_contrasts.estimate_condition_within_roi_contrasts(fit, data)
    tables["mixed-model/roi-within-condition"] = lmm_contrasts.estimate_roi_within_condition_contrasts(fit, data)
    for label, frame in tables.items():
        # Independent cell encodings compare values regardless of Python object sharing.
        columns = [(name, str(col.dtype), [pickle.dumps(v, protocol=5) for v in col.to_numpy()])
                   for name, col in frame.items()]
        outputs[label] = digest((frame.index.tolist(), columns))
    return outputs
