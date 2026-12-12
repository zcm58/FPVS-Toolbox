import pytest

np = pytest.importorskip("numpy")
mne = pytest.importorskip("mne")

from Main_App.processing.preprocess import (  # noqa: E402
    begin_preproc_audit,
    finalize_preproc_audit,
    perform_preprocessing,
)
from Main_App.io.eeg_geometry import (  # noqa: E402
    attach_raw_biosemi64_geometry,
    cached_biosemi64_montage,
)


def _build_raw():
    sfreq = 256.0
    samples = int(40 * sfreq)  # Longer than the 0.1 Hz high-pass filter.
    # The reference pair is dropped before the final scalp average.
    ch_names = ["EXG1", "EXG2", "Pz", "Cz", "Status"]
    ch_types = ["eeg", "eeg", "eeg", "eeg", "stim"]
    info = mne.create_info(ch_names=ch_names, sfreq=sfreq, ch_types=ch_types)
    data = np.random.RandomState(7).randn(len(ch_names), samples) * 1e-6
    stim = np.zeros(samples)
    stim[10] = 3
    data[-1] = stim
    raw = mne.io.RawArray(data, info)
    raw.set_montage(cached_biosemi64_montage(), on_missing="ignore", verbose=False)
    attach_raw_biosemi64_geometry(
        raw,
        electrode_mapping_profile="anatomical_labels",
        retained_channels=("Pz", "Cz"),
        reference_channels=("EXG1", "EXG2"),
        stim_channel="Status",
    )
    return raw


def test_fif_flag_audit_reports_zero(tmp_path):
    raw = _build_raw()
    params = {
        "downsample": 256,
        "downsample_rate": 256,
        "low_pass": 50.0,
        "high_pass": 0.1,
        "reject_thresh": 0.0,
        "ref_channel1": "EXG1",
        "ref_channel2": "EXG2",
        "max_idx_keep": 2,
        "stim_channel": "Status",
    }

    before = begin_preproc_audit(raw, params, "flag.bdf")
    processed, rejected = perform_preprocessing(raw, params, lambda msg: None, "flag.bdf")
    assert processed is not None, params.get("_fpvs_preprocessing_error")
    events = mne.find_events(processed, stim_channel="Status", shortest_event=1)
    audit, problems = finalize_preproc_audit(
        before,
        processed,
        params,
        "flag.bdf",
        events_info={"stim_channel": "Status", "n_events": int(len(events)), "source": "stim"},
        fif_written=0,
        n_rejected=rejected,
    )

    assert audit["fif_written"] == 0
    assert "save_preprocessed_fif" not in audit
    assert problems == []
