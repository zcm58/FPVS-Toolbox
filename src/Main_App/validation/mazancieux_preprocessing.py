"""Continuous EEG preprocessing in the order of the released Mazancieux analysis."""
from __future__ import annotations

import gc
from importlib.metadata import version
from time import perf_counter

import mne
import numpy as np
from threadpoolctl import threadpool_limits


def prepare_epochs(bdf, scratch, notify, *, recipe="released_code", retained_start_indices=None):
    """Return 64-channel trials and the interpolation/ICA decisions from one BDF."""
    from pyprep.find_noisy_channels import NoisyChannels

    start = perf_counter()
    timings = {}

    def stage(label):
        timings[label] = round(perf_counter() - start, 3)
        notify(label)

    with mne.utils.use_log_level("WARNING"), threadpool_limits(limits=4, user_api="blas"):
        stage("Read BioSemi BDF")
        with mne.io.read_raw_bdf(bdf, stim_channel="Status", preload=True) as raw:
            montage = mne.channels.make_standard_montage("biosemi64")
            if raw.get_channel_types() != ["eeg"] * 64 + ["stim"] or raw.ch_names[-1] != "Status":
                raise ValueError("The Mazancieux release requires 64 ordered BioSemi EEG channels and Status.")
            source_rate = raw.info["sfreq"]
            source_events = mne.find_events(raw, shortest_event=1)
            raw.rename_channels(dict(zip(raw.ch_names[:64], montage.ch_names, strict=True)))
            raw.set_montage(montage)
            if recipe == "released_code":
                raw.resample(250, events=source_events)
                stage("Filter 0.1–30 Hz")
                raw.filter(0.1, 30.0, fir_design="firwin")
            stage("Detect bad channels with PyPREP")
            # The original RANSAC seed was unspecified. Keep this replay repeatable.
            detector = NoisyChannels(raw, random_state=21)
            detector.find_all_bads()
            detected = set(detector.get_bads())
            bads = [name for name in montage.ch_names if name in detected]
            del detector
            if bads:
                raw.info["bads"] = bads
                raw.interpolate_bads()
            if recipe == "paper_order_100hz":
                stage("Filter native EEG at 0.1–100 Hz and resample to 250 Hz")
                raw.filter(0.1, 100.0, fir_design="firwin")
                raw.resample(250, events=source_events)
            stage("Fit FastICA and score Fp1/Fp2 correlations")
            ica = mne.preprocessing.ICA(method="fastica", random_state=21, max_iter="auto")
            ica.fit(raw)
            raw.set_channel_types({"Fp1": "eog", "Fp2": "eog"})
            excluded, scores = ica.find_bads_eog(raw, measure="correlation", threshold=0.5)
            raw.set_channel_types({"Fp1": "eeg", "Fp2": "eeg"})
            if excluded:
                ica.apply(raw, exclude=excluded)
            raw.set_eeg_reference("average")
            evidence = {
                "recipe": recipe,
                "source_rate_hz": source_rate,
                "source_code_10_samples": source_events[source_events[:, 2] == 10, 0].tolist(),
                "interpolated_channels": bads, "pyprep_seed": 21, "ica_seed": 21,
                "ica_fitted_components": int(ica.n_components_), "ica_iterations": int(ica.n_iter_),
                "ica_excluded_components_zero_based": [int(i) for i in excluded],
                "fp1_fp2_component_correlations": np.asarray(scores).tolist(),
                "versions": {name: version(name) for name in ("mne", "pyprep", "scikit-learn", "numpy", "scipy")},
            }
            del ica
            stage("Write study-precision intermediate")
            # The original spectral analysis reopens an MNE single-precision FIF.
            cleaned = scratch / "preprocessed_raw.fif"
            raw.save(cleaned, fmt="single")
        del raw
        gc.collect()
        with mne.io.read_raw_fif(cleaned, preload=False) as saved:
            grid_events = mne.find_events(saved, shortest_event=1)
            starts = grid_events[grid_events[:, 2] == 10, 0]
            if len(starts) != len(evidence["source_code_10_samples"]):
                raise ValueError("A sequence marker was lost while resampling.")
            selected = grid_events[grid_events[:, 2] == 10]
            if retained_start_indices is not None:
                selected = selected[np.asarray(retained_start_indices, dtype=np.intp)]
            picked = mne.Epochs(saved, selected, event_id=10, tmin=1.667, tmax=41.667,
                                baseline=None, picks="eeg", preload=True)
            values = picked.get_data(copy=False)
            if len(picked) != len(selected) or values.shape[1:] != (64, 10001):
                raise ValueError("An incomplete 40-second sequence prevents alignment with behavioural responses.")
            evidence["resampled_code_10_samples"] = starts.tolist()
            evidence["epoch_start_offset_samples"] = int(round(picked.tmin * 250))
            evidence["epoch_samples_including_endpoint"] = int(values.shape[-1])
            stage("Calculate condition spectra")
            evidence["elapsed_seconds_at_stage_start"] = timings
            return values, picked.ch_names, evidence
