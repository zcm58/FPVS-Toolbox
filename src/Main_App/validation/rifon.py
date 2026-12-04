"""Compute the native Rifon XP2 spectra and compare them to the deposited amplitudes.

The study-specific adapter uses the released LW headers. Only after generating the
Toolbox spectrum does this script open the published amplitude array for comparison.
"""

from dataclasses import dataclass
from hashlib import file_digest, sha256
import csv
import json
import platform

import h5py
import numpy as np
import scipy
from scipy.io import loadmat
from threadpoolctl import threadpool_limits

from Main_App.exports.post_process import _amplitude_spectrum
from Main_App.processing.pipeline_plan import resolve_pipeline_plan
from .rifon_301_decisions import apply_author_decisions
from .archive_manifest import REFERENCE_NAMES
from .rifon_results import ODDBALL_BINS, regional_sums
from .rifon_manifest import RIFON_XP2
from .rifon_301_preprocessing import preprocess


class UnreadablePublishedRecording(ValueError):
    """The digest-verified OSF file has a known unreadable source chunk."""


def read_array(path, header):
    # MATLAB v7.3 reverses HDF5 dimension order. Check all singleton axes.
    with h5py.File(path) as source:
        data = source["data"]
        if data.shape != tuple(header["datasize"][::-1]) or data.dtype != np.float32:
            raise ValueError(f"Unexpected array axes or storage precision in {path}")
        try:
            return np.ascontiguousarray(data[:, 0, 0, 0, :, 0].T)
        except OSError:
            if header["name"] != "307_DL" or data.chunks != (224, 1, 1, 1, 73, 1):
                raise
            _, chunk = data.id.read_direct_chunk((445536, 0, 0, 0, 0, 0))
            with open(path, "rb") as raw:
                intact_release = file_digest(raw, "sha256").hexdigest() == RIFON_XP2["307"]["raw_signal.mat"][2]
            if not intact_release or sha256(chunk).hexdigest() != "27daa23f16880926410b751db45d42e9cb0dad54daac0fe4775bba75bffe7e36":
                raise
            raise UnreadablePublishedRecording(
                "The published 307 DL.mat has an unreadable compressed chunk at raw samples 445536–445759 "
                "(zero-based, all 73 channels). An intact original recording is required to replay its FFT."
            ) from None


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


@dataclass
class NativeSpectrum:
    waveform: np.ndarray
    frequency: np.ndarray
    amplitude: np.ndarray
    labels: list
    header: dict
    early: dict
    review: dict
    direct_dft: dict
    spectrum_method: str
    regional_sums: dict


def compute_native(raw_header_path, signal_path, review_header_path, *, condition, use_gui_defaults=False, checkpoint=None):
    """Calculate waveforms, spectra and regional responses without access to reference amplitudes."""
    if condition == "51" and use_gui_defaults:
        raise ValueError("Held-out validation uses the frozen condition-50 reconstruction.")
    raw_header, ref_header = [loadmat(path, simplify_cells=True)["header"]
                              for path in (raw_header_path, review_header_path)]
    epochs, early = preprocess(read_array(signal_path, raw_header), raw_header,
                               ref_header, condition=condition, use_gui_defaults=use_gui_defaults, checkpoint=checkpoint)
    # The accepted comparison used a single BLAS thread. Thread-dependent summation
    # in the archived ICA projection can change a few stored float32 samples.
    with threadpool_limits(limits=1, user_api="blas"):
        wave, labels, late = apply_author_decisions(epochs, raw_header, ref_header, condition=condition)
    if checkpoint is not None:
        checkpoint()
    plan = resolve_pipeline_plan()
    freq, amplitude = plan.execute("spectrum", _amplitude_spectrum, wave, 512.0)
    dft = verify_dft(wave, freq, amplitude)
    if labels != [ch["labels"] for ch in ref_header["chanlocs"]] or amplitude.shape != (72, 15361):
        raise ValueError("Incompatible channel, frequency, or spectrum dimensions")
    if not np.isfinite(amplitude).all():
        raise ValueError("The native spectrum contains non-finite entries")
    return NativeSpectrum(wave, freq, amplitude, labels, ref_header, early, late, dft,
                          plan.to_config()["methods"]["spectrum"], regional_sums(amplitude, labels))


def compare_to_archive(result, spectrum_path, out, source_sha256, *, checkpoint=None, export_tables=True):
    """Read the reference only after the participant's requested native conditions are complete."""
    native = result.amplitude[:, :-1]
    freq, amplitude, labels = result.frequency, result.amplitude, result.labels
    ref = read_array(spectrum_path, result.header)
    hz = result.header["xstart"] + np.arange(ref.shape[1]) * result.header["xstep"]
    np.testing.assert_array_equal(freq[:-1], hz)
    if not np.isfinite(ref).all():
        raise ValueError("The reference spectrum contains non-finite entries")
    delta = native - ref
    holdout = [result.early["participant"] != "301" or result.early["condition"] == "51" or c not in {"EXG5", "C1", "Fz", "O2", "AF3"} for c in labels]
    oddball = list(ODDBALL_BINS)
    tagged = [*oddball, 360]
    ch, bi = np.unravel_index(np.abs(delta).argmax(), delta.shape)
    np.savez_compressed(out / "spectra.npz", frequency_hz=hz, channels=np.array(labels),
                        toolbox_uV=native, published_uV=ref, toolbox_minus_published_uV=delta,
                        saved_precision_difference_uV=native.astype(np.float32).astype(np.float64) - ref,
                        toolbox_nyquist_hz=freq[-1], toolbox_nyquist_uV=amplitude[:, -1])
    np.save(out / "replay_waveform_uV.npy", result.waveform, allow_pickle=False)
    if checkpoint is not None:
        checkpoint()
    if export_tables:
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
        "direct_dft": result.direct_dft, "toolbox_spectrum_method": result.spectrum_method,
        "native_regional_sums_uV": result.regional_sums,
        "python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
        "h5py": h5py.__version__, "ica_projection_blas_threads": 1, "early": result.early, "review": result.review,
        "source_sha256": source_sha256,
    }
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics

def replay(files, out, source_sha256, *, condition="50", use_gui_defaults=False, checkpoint=None, export_tables=True):
    """Historical single-condition script entry point."""
    header_name, spectrum_name = REFERENCE_NAMES[condition]
    result = compute_native(files["raw_header.lw5"], files["raw_signal.mat"], files[header_name],
                            condition=condition, use_gui_defaults=use_gui_defaults, checkpoint=checkpoint)
    return compare_to_archive(result, files[spectrum_name], out, source_sha256, checkpoint=checkpoint,
                              export_tables=export_tables)
