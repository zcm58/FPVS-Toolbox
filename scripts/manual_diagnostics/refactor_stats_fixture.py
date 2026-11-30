"""Deterministic statistics cases for comparing checkouts in the same Python environment."""

import hashlib
from pathlib import Path
import pickle


def stats_parity_outputs(work: Path) -> dict[str, str]:
    """Hash complete tables (including dtypes), metadata, progress and BCA values."""
    import numpy as np
    from Tools.Stats.analysis import resampling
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
    return outputs
