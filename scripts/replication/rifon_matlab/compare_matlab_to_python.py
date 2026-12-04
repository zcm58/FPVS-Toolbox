"""Compare independent finalized MATLAB and Python outputs for this recording."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
from scipy.io import loadmat


def error_summary(x, y):
    difference = x.astype("float64") - y.astype("float64")
    x32, y32 = x.astype("float32"), y.astype("float32")
    return {
        "shape": list(x.shape),
        "max_abs_uV": float(np.max(np.abs(difference))),
        "rms_uV": float(np.sqrt(np.mean(np.square(difference)))),
        "equal_at_float32": int(np.sum(x32 == y32)),
        "max_abs_uV_at_float32": float(np.max(np.abs(x32.astype("float64")-y32))),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolbox", type=Path, required=True, help="Path to the experimental FPVS Toolbox checkout")
    checkout = parser.parse_args().toolbox.resolve(strict=True)
    src = checkout / "src"
    sys.path.insert(0, str(src))
    from Main_App.exports.post_process import _amplitude_spectrum
    from Main_App.processing.pipeline_plan import resolve_pipeline_plan

    assert Path(sys.modules[_amplitude_spectrum.__module__].__file__).resolve().is_relative_to(src)
    root = Path(__file__).resolve().parent
    product = root.parent / "output"
    prefix = "replay_fft0.1_O4_L0.05_H5_N0.5_R1"
    m = loadmat(root / (prefix + ".mat"))["spectrum"]
    channels = json.loads((root / (prefix + ".json")).read_text())["target_channels"]
    waveform = loadmat(root / "matlab_pre_fft_301.mat")["replay_time"]
    own_fft = np.abs(np.fft.rfft(waveform, axis=-1)) / (waveform.shape[-1] / 2)
    native_freq, native_amp = resolve_pipeline_plan().execute("spectrum", _amplitude_spectrum, waveform, 512.0)
    script_wave = np.load(product / "replay_waveform_uV.npy", allow_pickle=False)
    assert script_wave.shape == waveform.shape
    with np.load(product / "spectra.npz", allow_pickle=False) as archive:
        assert np.array_equal(np.asarray(channels), archive["channels"])
        assert np.allclose(archive["frequency_hz"], np.arange(m.shape[1]) / 60, atol=1e-12, rtol=0)
        assert float(archive["toolbox_nyquist_hz"]) == 256
        assert np.array_equal(native_freq[:-1], archive["frequency_hz"])
        assert native_freq[-1] == 256 and native_amp[:,:-1].shape == m.shape
        assert archive["toolbox_uV"].shape == archive["published_uV"].shape == m.shape
        summary = {
            "toolbox_git_commit": subprocess.check_output(
                ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip(),
            "numpy_version": np.__version__,
            "MATLAB_vs_Python_reconstructed_wave": error_summary(waveform, script_wave),
            "MATLAB_vs_Toolbox_spectrum": error_summary(m, archive["toolbox_uV"]),
            "MATLAB_vs_archive": error_summary(m, archive["published_uV"]),
            "native_Toolbox_spectrum_on_MATLAB_wave_vs_MATLAB_spectrum": error_summary(native_amp[:,:-1],m),
            "native_Toolbox_spectrum_on_MATLAB_wave_vs_archive": error_summary(native_amp[:,:-1],archive["published_uV"]),
            "numpy_spectrum_on_MATLAB_wave_vs_MATLAB_spectrum": error_summary(own_fft[:,:-1],m),
            "numpy_nyquist_on_MATLAB_wave_vs_Toolbox_extra_bin": error_summary(own_fft[:,-1],archive["toolbox_nyquist_uV"]),
            "MATLAB_wave_max_abs_nyquist_uV": float(np.max(own_fft[:,-1])),
            "doubled_DC_vs_twice_abs_mean_max_abs_uV": float(np.max(abs(own_fft[:,0] - 2*abs(waveform.mean(axis=1))))),
        }
    (root / "crosscheck_python.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
