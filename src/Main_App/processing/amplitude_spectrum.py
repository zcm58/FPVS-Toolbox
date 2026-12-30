"""Positive-frequency amplitude spectra with explicit normalization."""
import numpy as np


UNDOUBLED_SPECTRUM_METHOD = "fft_amplitude_undoubled_v1"
_FFT_WORKSPACE_BYTES = 16 * 1024 * 1024


def undoubled_spectrum(averaged_microvolts, sampling_rate_hz):
    """Return |FFT|/N for the nonnegative frequencies, as in De Rosa et al."""
    sample_count = averaged_microvolts.shape[1]
    hz = np.fft.rfftfreq(sample_count, d=1.0 / sampling_rate_hz)
    return hz, undoubled_amplitudes(averaged_microvolts)


def undoubled_amplitudes(averaged_microvolts):
    """Compute the same magnitudes for spectrum and FullSNR callers."""
    sample_count = averaged_microvolts.shape[1]
    bins = sample_count // 2 + 1
    if (averaged_microvolts.ndim == 2 and averaged_microvolts.dtype == np.float64
            and 2 * averaged_microvolts.nbytes > _FFT_WORKSPACE_BYTES):
        # Split only across channels. Keep the original full FFT and exact
        # normalization for every row, including DC and the last bin.
        rows = max(1, _FFT_WORKSPACE_BYTES // (sample_count * np.dtype(np.complex128).itemsize))
        workspace = np.empty((rows, sample_count), dtype=np.complex128)
        amplitude = np.empty((len(averaged_microvolts), bins), dtype=np.float64)
        for start in range(0, len(amplitude), rows):
            batch = averaged_microvolts[start:start + rows]
            transform = workspace[:len(batch)]
            np.copyto(transform, batch)
            np.fft.fft(transform, axis=1, out=transform)
            target = amplitude[start:start + rows]
            np.abs(transform[:, :bins], out=target)
            target /= sample_count
        return amplitude
    transform = np.fft.fft(averaged_microvolts, axis=1)
    return np.abs(transform[:, :bins]) / sample_count
