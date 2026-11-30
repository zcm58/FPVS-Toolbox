"""Compare Rifon Experiment 2 participant 301 against the selected condition's released FFT.

Run with the experimental checkout's src directory on PYTHONPATH, and h5py installed.
The study-specific adapter uses the released LW headers. Only after generating the
Toolbox spectrum does this script open the published amplitude array for comparison.
"""

import argparse
import csv
import json
import platform
from pathlib import Path

import h5py
import numpy as np
import scipy
from scipy.io import loadmat

from Main_App.exports.post_process import _amplitude_spectrum
from Main_App.processing.pipeline_plan import resolve_pipeline_plan
from rifon_301_decisions import apply_author_decisions
from rifon_301_inputs import REFERENCE_NAMES, ensure_inputs
from rifon_301_preprocessing import preprocess


def read_array(path, header):
    # MATLAB v7.3 reverses HDF5 dimension order. Check all singleton axes.
    with h5py.File(path) as source:
        data = source["data"]
        if data.shape != tuple(header["datasize"][::-1]) or data.dtype != np.float32:
            raise ValueError(f"Unexpected array axes or storage precision in {path}")
        return np.ascontiguousarray(data[:, 0, 0, 0, :, 0].T)


def verify_dft(wave, freq, amplitudes):
    """Direct sinusoidal projections at six bins, all channels, independently of FFT."""
    bins = np.array([0, 1, 72, 360, len(freq) - 2, len(freq) - 1])
    time = np.arange(wave.shape[1], dtype=float) / 512
    result = np.empty((len(wave), len(bins)))
    for i, index in enumerate(bins):
        phase = (2 * np.pi * freq[index]) * time
        result[:, i] = (2 / len(time)) * np.hypot(wave @ np.cos(phase), wave @ np.sin(phase))
    residual = float(np.max(np.abs(result - amplitudes[:, bins])))
    np.testing.assert_allclose(amplitudes[:, bins], result, atol=1e-9, rtol=1e-10)
    return {"frequencies_hz": freq[bins].tolist(), "max_abs_error_uV": residual}


def error_metrics(native, ref):
    error = native - ref
    absolute = np.abs(error)
    return {
        "values": int(error.size),
        "identical_float64": int(np.count_nonzero(native == ref)),
        "identical_at_archive_precision": int(np.count_nonzero(native.astype(np.float32) == ref)),
        "within_1e-6_uV": int(np.count_nonzero(absolute <= 1e-6)),
        "within_1e-4_uV": int(np.count_nonzero(absolute <= 1e-4)),
        "within_1e-3_uV": int(np.count_nonzero(absolute <= 1e-3)),
        "median_abs_error_uV": float(np.median(absolute)),
        "p95_abs_error_uV": float(np.quantile(absolute, .95)),
        "p99_abs_error_uV": float(np.quantile(absolute, .99)),
        "max_abs_error_uV": float(absolute.max()),
        "rms_error_uV": float(np.sqrt(np.mean(error ** 2))),
        "relative_l2_error": float(np.linalg.norm(error) / np.linalg.norm(ref.astype(np.float64))),
    }


def archive_precision(native, ref):
    """Compare positive IEEE-754 single amplitudes at the released precision."""
    saved = native.astype(np.float32)
    error = saved.astype(np.float64) - ref
    units = np.abs(saved.view(np.uint32).astype(np.int64) - ref.view(np.uint32).astype(np.int64))
    return {
        "values": int(ref.size),
        "exact": int(np.count_nonzero(units == 0)),
        "max_float32_steps": int(units.max()),
        "rms_error_uV": float(np.sqrt(np.mean(error ** 2))),
        "max_abs_error_uV": float(np.abs(error).max()),
    }


def write_tables(out, labels, hz, native, ref):
    error = native - ref
    saved_error = native.astype(np.float32).astype(np.float64) - ref
    with (out / "by_frequency.csv").open("w", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(["bin_zero_based", "frequency_Hz", "mean_abs_error_72_uV", "rms_error_72_uV",
                         "largest_error_channel", "toolbox_uV", "published_uV", "signed_difference_uV",
                         "exact_channels_at_archive_precision", "max_abs_error_at_archive_precision_uV"])
        for i, frequency in enumerate(hz):
            col = error[:, i]
            j = int(np.argmax(np.abs(col)))
            writer.writerow([i, frequency, np.mean(np.abs(col)), np.sqrt(np.mean(col**2)),
                             labels[j], native[j, i], float(ref[j, i]), col[j],
                             np.count_nonzero(saved_error[:, i] == 0), np.max(np.abs(saved_error[:, i]))])
    with (out / "by_channel.csv").open("w", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(["channel", "rms_error_uV", "max_abs_error_uV", "frequency_of_max_Hz",
                         "toolbox_uV", "published_uV", "signed_difference_uV"])
        for j, label in enumerate(labels):
            row = error[j]
            i = int(np.argmax(np.abs(row)))
            writer.writerow([label, np.sqrt(np.mean(row**2)), abs(row[i]), hz[i], native[j, i],
                             float(ref[j, i]), row[i]])
    # Full precision, one row per frequency, one column per named channel, spreadsheet friendly.
    np.savetxt(out / "all_signed_differences_uV.csv.gz", np.column_stack((hz, error.T)), delimiter=",",
               fmt="%.17g", header="frequency_Hz," + ",".join(labels), comments="")


def main(base, use_gui_defaults=False, *, held_out_51=False):
    inp = base / "input"
    condition = "51" if held_out_51 else "50"
    if held_out_51 and use_gui_defaults:
        raise ValueError("Held-out validation uses the frozen condition-50 reconstruction.")
    out = base / ("output_51" if held_out_51 else "output")
    if use_gui_defaults:
        out = base / "gui_default_control"
    header_name, spectrum_name = REFERENCE_NAMES[condition]
    source_sha256 = ensure_inputs(inp, condition)
    out.mkdir(parents=True, exist_ok=True)
    raw_header, ref_header = [loadmat(inp / name, simplify_cells=True)["header"]
                              for name in ("raw_header.lw5", header_name)]
    epochs, early = preprocess(read_array(inp / "raw_signal.mat", raw_header), raw_header,
                               ref_header, condition=condition, use_gui_defaults=use_gui_defaults)
    wave, labels, late = apply_author_decisions(epochs, raw_header, ref_header, condition=condition)
    plan = resolve_pipeline_plan()
    freq, amplitude = plan.execute("spectrum", _amplitude_spectrum, wave, 512.0)
    dft = verify_dft(wave, freq, amplitude)
    ref = read_array(inp / spectrum_name, ref_header)
    hz = ref_header["xstart"] + np.arange(ref.shape[1]) * ref_header["xstep"]
    np.testing.assert_array_equal(freq[:-1], hz)
    if labels != [ch["labels"] for ch in ref_header["chanlocs"]] or amplitude.shape != (72, 15361):
        raise ValueError("Incompatible channel, frequency, or spectrum dimensions")
    native = amplitude[:, :-1]
    if not (np.isfinite(native).all() and np.isfinite(ref).all()):
        raise ValueError("The spectra contain non-finite entries")
    delta = native - ref
    holdout = [held_out_51 or c not in {"EXG5", "C1", "Fz", "O2", "AF3"} for c in labels]
    oddball = [72, 144, 216, 288, 432, 504]  # 1.2-Hz harmonics through 8.4 Hz, excluding base
    tagged = [*oddball, 360]
    ch, bi = np.unravel_index(np.abs(delta).argmax(), delta.shape)
    np.savez_compressed(out / "spectra.npz", frequency_hz=hz, channels=np.array(labels),
                        toolbox_uV=native, published_uV=ref, toolbox_minus_published_uV=delta,
                        saved_precision_difference_uV=native.astype(np.float32).astype(np.float64) - ref,
                        toolbox_nyquist_hz=freq[-1], toolbox_nyquist_uV=amplitude[:, -1])
    np.save(out / "replay_waveform_uV.npy", wave, allow_pickle=False)
    write_tables(out, labels, hz, native, ref)
    metrics = {
        "all": error_metrics(native, ref),
        "scalp": error_metrics(native[:-4], ref[:-4]),
        "external": error_metrics(native[-4:], ref[-4:]),
        "held_out_channels": error_metrics(native[holdout], ref[holdout]),
        "archive_precision": archive_precision(native, ref),
        "archive_precision_105_Hz_and_above": archive_precision(native[:, hz >= 105], ref[:, hz >= 105]),
        "archive_precision_six_oddball_harmonics_plus_base": archive_precision(native[:, tagged], ref[:, tagged]),
        "archive_precision_six_oddball_harmonics": archive_precision(native[:, oddball], ref[:, oddball]),
        "oddball_1_2_Hz": error_metrics(native[:, 72], ref[:, 72]),
        "base_6_Hz": error_metrics(native[:, 360], ref[:, 360]),
        "non_dc": error_metrics(native[:, 1:], ref[:, 1:]),
        "maximum": {"channel": labels[ch], "frequency_Hz": float(hz[bi]),
                    "toolbox_uV": float(native[ch, bi]), "published_uV": float(ref[ch, bi]),
                    "difference_uV": float(delta[ch, bi])},
        "direct_dft": dft, "toolbox_spectrum_method": plan.to_config()["methods"]["spectrum"],
        "python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
        "h5py": h5py.__version__, "early": early, "review": late,
        "source_sha256": source_sha256,
    }
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps({k: metrics[k] for k in ("all", "maximum", "direct_dft")}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="Working directory for immutable inputs and reports")
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--gui-defaults", action="store_true", help="Use historical LW5 GUI transition widths as a control")
    variant.add_argument("--held-out-51", action="store_true", help="Validate the frozen condition-50 settings on condition 51")
    args = parser.parse_args()
    main(args.base, args.gui_defaults, held_out_51=args.held_out_51)
