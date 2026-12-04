"""Replay the Baker et al. (2025) spectral analysis of the 47 released EEG datasets.

Run on extracted .set/.fdt files from OSF syp3d. Each participant output is
created only after validating event identities, montage, frequency grid and
the production Toolbox repetition-average and spectrum results.
"""

import mne
import numpy as np
from threadpoolctl import threadpool_limits

from Main_App.exports.post_process import _amplitude_spectrum, _mean_epochs_float64
from Main_App.processing.baker_noise_domain import BAKER_TARGET_METRICS_METHOD
from Main_App.processing.pipeline_plan import PIPELINE_SETTINGS_KEY, default_pipeline_config, resolve_pipeline_plan
from Tools.Stats.analysis.noise_utils import compute_qc14_standard_metrics

COHORT = tuple(f"{i:03d}" for i in range(1, 54) if i not in (3, 15, 23, 27, 35, 40))
CONDITIONS = ("HN", "HS", "AN", "AS")
REGIONS = {
    "LOT": ("TP7", "P7", "P5", "PO7", "PO5", "PO3"),
    "MO": ("Oz", "POz", "O1", "O2"),
    "ROT": ("TP8", "P8", "P6", "PO8", "PO6", "PO4"),
}
ODD_HZ = (1.2, 2.4, 3.6, 4.8, 7.2)
BASE_HZ = (6, 12, 18, 24, 30, 36)


def _baker_plan():
    config = default_pipeline_config()
    config["methods"]["target_metrics"] = BAKER_TARGET_METRICS_METHOD
    return resolve_pipeline_plan({PIPELINE_SETTINGS_KEY: config})


def baker_corrected(amplitudes, bins, *, plan=None):
    """Calculate the selected harmonic amplitudes through the registered noise method."""
    plan = plan or _baker_plan()
    result = np.empty((len(amplitudes), len(bins)))
    for j, target in enumerate(bins):
        for i, channel in enumerate(amplitudes):
            metrics = plan.execute("target_metrics", compute_qc14_standard_metrics, channel, target_idx=int(target))
            if metrics.bca is None or not np.isfinite(metrics.bca):
                raise ValueError(f"No valid Baker noise estimate for channel {i + 1}, bin {target}")
            result[i, j] = metrics.bca
    return result


def replay(input_dir, output_dir, participant, *, checkpoint=None):
    path = input_dir / f"{participant}_0.1_100_epoched_ica_pruned_chaninterp.set"
    epochs = mne.read_epochs_eeglab(path, verbose="ERROR")
    labels = epochs.ch_names
    if len(labels) != 61 or len(set(labels)) != 61 or set(epochs.get_channel_types()) != {"eeg"}:
        raise ValueError(f"{participant}: unexpected channel map")
    if set(epochs.event_id) != set(CONDITIONS) or epochs.info["bads"]:
        raise ValueError(f"{participant}: unexpected conditions or unresolved bad electrodes")
    rate = epochs.info["sfreq"]
    if rate != 512 or epochs.tmin != 0:
        raise ValueError(f"{participant}: unexpected sample grid")
    # The released analysis script takes the largest complete set of 1.2-Hz cycles.
    cycles = int(np.floor((len(epochs.times) / rate) / (1 / 1.2)))
    samples = int((1 / 1.2) * cycles * rate)
    if (cycles, samples) != (57, 24320):
        raise ValueError("Unexpected analyzed duration")
    epochs.set_eeg_reference("average", projection=True, verbose="ERROR")
    # Match the reproducibility run for the common-average matrix projection.
    with threadpool_limits(limits=1, user_api="blas"):
        epochs.apply_proj(verbose="ERROR")
    plan = _baker_plan()
    per_condition, n_trials, summaries, harmonics = [], [], [], []
    target_hz = np.array((*ODD_HZ, *BASE_HZ))
    bins = np.rint(target_hz * samples / rate).astype(int)
    rois = [[labels.index(name) for name in names] for names in REGIONS.values()]
    for code in CONDITIONS:
        if checkpoint is not None:
            checkpoint()
        trials = epochs[code].get_data(units="uV", copy=True)[:, :, :samples]
        avg = plan.execute("repetition_average", _mean_epochs_float64, trials)
        hz, amp = plan.execute("spectrum", _amplitude_spectrum, avg, rate)
        if hz.shape != (samples // 2 + 1,) or not np.isfinite(amp).all():
            raise ValueError(f"{participant} {code}: non-finite or incomplete spectrum")
        np.testing.assert_allclose(hz[bins], target_hz, rtol=0, atol=1e-12)
        bca = baker_corrected(amp, bins, plan=plan)
        roi_vals = np.array([bca[idx].mean(axis=0) for idx in rois])
        summaries.append(np.stack((roi_vals[:, : len(ODD_HZ)].sum(axis=1), roi_vals[:, len(ODD_HZ) :].sum(axis=1))))
        per_condition.append(amp)
        harmonics.append(bca)
        n_trials.append(len(trials))
    dest = output_dir / f"{participant}.npz"
    tmp = dest.with_suffix(".tmp.npz")
    np.savez(
        tmp,
        frequency_hz=hz,
        labels=labels,
        conditions=CONDITIONS,
        regions=list(REGIONS),
        trials=n_trials,
        amplitude_uv=per_condition,
        harmonic_hz=target_hz,
        bca_uv=harmonics,
        stats_row=np.stack(summaries, axis=-1).ravel(),
        sample_count=samples,
    )
    tmp.replace(dest)
    return dest

def method_provenance():
    plan = _baker_plan().to_config()["methods"]
    return {
        "mne": mne.__version__, "numpy": np.__version__,
        "repetition_average": plan["repetition_average"], "spectrum": plan["spectrum"],
        "target_metrics": plan["target_metrics"], "analyzed_samples": 24320,
        "sampling_frequency_hz": 512, "reference": "average of the 61 retained EEG channels",
        "common_average_projection_blas_threads": 1,
    }
