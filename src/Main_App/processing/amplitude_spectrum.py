"""Positive-frequency amplitude spectra with explicit normalization."""
import numpy as np


UNDOUBLED_SPECTRUM_METHOD = "fft_amplitude_undoubled_v1"


def undoubled_spectrum(averaged_microvolts, sampling_rate_hz):
    """Return |FFT|/N for the nonnegative frequencies, as in De Rosa et al."""
    sample_count = averaged_microvolts.shape[1]
    hz = np.fft.rfftfreq(sample_count, d=1.0 / sampling_rate_hz)
    transform = np.fft.fft(averaged_microvolts, axis=1)
    amplitude = np.abs(transform[:, :sample_count // 2 + 1]) / sample_count
    return hz, amplitude
