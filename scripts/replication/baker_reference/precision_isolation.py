"""Measure the impact of arithmetic precision on the published MATLAB-to-Toolbox comparison."""

import json
from pathlib import Path
import numpy as np
from scipy.io import loadmat
from paper_crosscheck import IDS

ROOT = Path(__file__).resolve().parent


def main():
    totals = {}
    for i in IDS:
        pid = f"{i:03d}"
        original = loadmat(ROOT / "matlab" / (pid + ".mat"), simplify_cells=True)
        double = loadmat(ROOT / "matlab_double_control" / (pid + ".mat"), simplify_cells=True)
        with np.load(ROOT.parent / "toolbox" / (pid + ".npz")) as tb:
            np.testing.assert_array_equal(original["labels"], tb["labels"])
            np.testing.assert_array_equal(original["condition_labels"], tb["conditions"])
            np.testing.assert_array_equal(double["labels"], original["labels"])
            np.testing.assert_array_equal(double["condition_labels"], original["condition_labels"])
            np.testing.assert_allclose(double["frequency_hz"], tb["frequency_hz"], rtol=0, atol=1e-12)
            for name, x, y in [
                ("FFT_toolbox_minus_author", tb["amplitude_uv"], original["amplitude_uv"]),
                ("FFT_toolbox_minus_double_control", tb["amplitude_uv"], double["amplitude_uv"]),
                ("FFT_matlab_double_minus_native_matlab", double["amplitude_uv"], original["amplitude_uv"]),
                ("ROI_toolbox_minus_author", tb["stats_row"], original["stats_row"]),
                ("ROI_toolbox_minus_double_control", tb["stats_row"], double["stats_row"]),
            ]:
                assert x.shape == y.shape
                err = x - y
                assert np.isfinite(err).all()
                total = totals.setdefault(name, dict(count=0, ss=0.0, max_abs=0.0, within_1e_minus_6_uV=0))
                total["count"] += int(err.size)
                total["ss"] += np.sum(err**2)
                total["within_1e_minus_6_uV"] += int(np.count_nonzero(np.abs(err) <= 1e-6))
                idx = np.unravel_index(np.abs(err).argmax(), err.shape)
                maxerr = float(abs(err[idx]))
                if maxerr > total["max_abs"]:
                    total.update(max_abs=maxerr, worst_subject=pid, worst_indices_zero_based=[int(z) for z in idx])
                    if err.ndim == 3:
                        c, ch, b = idx
                        total.update(
                            condition=str(tb["conditions"][c]),
                            channel=str(tb["labels"][ch]),
                            frequency_hz=float(tb["frequency_hz"][b]),
                        )
    for val in totals.values():
        val["rms"] = (val.pop("ss") / val["count"]) ** 0.5
    (ROOT / "precision_isolation.json").write_text(json.dumps(totals, indent=2), encoding="utf-8")
    print(json.dumps(totals, indent=2))


if __name__ == "__main__":
    main()
