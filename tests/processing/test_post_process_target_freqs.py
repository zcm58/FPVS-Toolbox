from __future__ import annotations

import logging
from types import SimpleNamespace

import mne
import numpy as np
import pandas as pd
import pytest
from Main_App.io.condition_data import read_condition_sheet

from Main_App.Shared.post_process import (
    _can_batch_target_noise,
    _create_output_subfolder,
    _eeg_pick_indices,
    _epochs_for_average,
    _mean_epochs_float64,
    _resolve_frequency_protocol,
    post_process,
)
from Main_App.processing.spectral_eligibility import SpectralEligibilityError
from Main_App.projects.frequency_protocol import (
    EXPECTED_CYCLES_SOURCE_MANUAL,
    FrequencyProtocol,
)


def _ready_protocol() -> FrequencyProtocol:
    return FrequencyProtocol.from_recurrence(
        3,
        10,
        expected_analyzed_oddball_cycles=36,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )


@pytest.mark.parametrize(
    "array_kind",
    ["float64", "float32", "noncontiguous"],
)
def test_mean_epochs_float64_matches_copying_expression_byte_exact(
    array_kind: str,
) -> None:
    epoch_data = np.random.default_rng(24).normal(size=(7, 5, 18))
    if array_kind == "float32":
        epoch_data = epoch_data.astype(np.float32)
    elif array_kind == "noncontiguous":
        epoch_data = epoch_data[:, :, ::2]
        assert not epoch_data.flags.c_contiguous

    expected = np.mean(epoch_data.astype(np.float64), axis=0)
    actual = _mean_epochs_float64(epoch_data)

    assert actual.dtype == expected.dtype
    assert actual.shape == expected.shape
    assert actual.tobytes() == expected.tobytes()


def test_mean_epochs_float64_preserves_broadcast_layout_result_bytes() -> None:
    base = np.array(
        [
            [-1.4238250364546312, 1.2637284581291104, -0.8706617379590857],
            [-0.2591732349343976, -0.07534330701052097, -0.740884652085609],
        ],
        dtype=np.float64,
    )
    epoch_data = np.broadcast_to(base, (9, *base.shape))
    assert epoch_data.strides[0] == 0
    assert not epoch_data.flags.c_contiguous
    assert not epoch_data.flags.f_contiguous

    expected = np.mean(epoch_data.astype(np.float64), axis=0)
    actual = _mean_epochs_float64(epoch_data)

    assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize("samples", [1, 127])
@pytest.mark.parametrize("mixed", [False, True])
def test_builtin_epoch_view_preserves_mean_and_isolates_custom_writes(samples, mixed):
    channels = ["eeg", "eog" if mixed else "eeg", "eeg", "eeg"]
    info = mne.create_info(["Fp1", "E1", "Cz", "Oz"], 256.0, channels)
    if mixed:
        info["bads"] = ["Cz"]
    values = np.random.default_rng(451).normal(size=(17, 4, samples))
    epochs = mne.EpochsArray(values, info, tmin=0, verbose=False)
    resident = epochs.get_data(copy=False)
    original = resident.tobytes()
    picks = _eeg_pick_indices(epochs, is_evoked=False)
    indexed = epochs.get_data(picks=picks, copy=True)
    expected = np.mean(indexed.astype(np.float64), axis=0)

    selected = _epochs_for_average(epochs, picks, custom=False)
    assert np.shares_memory(selected, resident) == (not mixed and samples > 1)
    mean = _mean_epochs_float64(selected)
    assert mean.tobytes() == expected.tobytes()
    mean *= 1e6
    custom = _epochs_for_average(epochs, picks, custom=True)
    assert custom.tobytes() == indexed.tobytes()
    custom[:] = 0.0
    assert resident.tobytes() == original


@pytest.mark.parametrize("object_kind", ["epochs", "evoked"])
def test_direct_mne_eeg_pick_matches_copy_pick_byte_exact(object_kind: str) -> None:
    rng = np.random.default_rng(1729)
    info = mne.create_info(
        ["Fp1", "EOG", "Cz", "Pz", "STI"],
        sfreq=256.0,
        ch_types=["eeg", "eog", "eeg", "eeg", "stim"],
    )
    info["bads"] = ["Cz"]
    if object_kind == "epochs":
        original = mne.EpochsArray(
            rng.normal(size=(4, 5, 96)),
            info,
            tmin=0.0,
            baseline=None,
            verbose=False,
        )
        is_evoked = False
    else:
        original = mne.EvokedArray(
            rng.normal(size=(5, 96)),
            info,
            tmin=0.0,
            verbose=False,
        )
        is_evoked = True

    original_bytes = (
        original.data.tobytes()
        if is_evoked
        else original.get_data(copy=True).tobytes()
    )
    expected = original.copy().pick(
        "eeg",
        exclude=[] if is_evoked else "bads",
    )
    picks = _eeg_pick_indices(original, is_evoked=is_evoked)
    actual_names = [original.ch_names[int(index)] for index in picks]
    if is_evoked:
        expected_data = expected.data
        actual_data = original.data[picks, :]
    else:
        expected_data = expected.get_data()
        actual_data = original.get_data(picks=picks, copy=True)

    assert actual_names == expected.ch_names
    assert actual_data.dtype == expected_data.dtype
    assert actual_data.shape == expected_data.shape
    assert actual_data.tobytes() == expected_data.tobytes()
    assert (
        original.data.tobytes()
        if is_evoked
        else original.get_data(copy=True).tobytes()
    ) == original_bytes
    assert original.info["bads"] == ["Cz"]


def test_direct_mne_eeg_pick_defers_empty_selection_to_copy_pick() -> None:
    info = mne.create_info(["EOG"], sfreq=128.0, ch_types=["eog"])
    evoked = mne.EvokedArray(np.zeros((1, 24)), info, verbose=False)

    picks = _eeg_pick_indices(evoked, is_evoked=True)

    assert picks.size == 0
    with pytest.raises(ValueError) as expected_error:
        evoked.copy().pick("eeg", exclude=[])
    assert "could not be interpreted" in str(expected_error.value)


def test_target_noise_batch_guard_is_conservative() -> None:
    amplitudes = np.abs(np.random.default_rng(11).normal(size=(4, 96)))
    target_indices = np.array([20, 40, -1], dtype=np.intp)

    assert _can_batch_target_noise(amplitudes, target_indices)

    with_zero = amplitudes.copy()
    with_zero[:, 30] = 0.0
    assert not _can_batch_target_noise(with_zero, target_indices)

    tied = amplitudes.copy()
    tied[:, 30:51] = 1.0
    assert not _can_batch_target_noise(tied, np.array([40], dtype=np.intp))


@pytest.mark.parametrize("nested", [False, True])
def test_resolve_frequency_protocol_from_run_snapshot(nested: bool) -> None:
    protocol = _ready_protocol()
    settings = (
        {"analysis": {"frequency_protocol": protocol.to_manifest()}}
        if nested
        else {"frequency_protocol": protocol}
    )

    resolved = _resolve_frequency_protocol(SimpleNamespace(settings=settings))

    assert resolved == protocol
    assert float(resolved.presentation_rate_hz) == pytest.approx(3.0)
    assert float(resolved.oddball_rate_hz) == pytest.approx(0.3)


def test_resolve_frequency_protocol_rejects_legacy_rate_and_ceiling_settings() -> None:
    app = SimpleNamespace(
        settings={"analysis": {"oddball_freq": 1.2, "bca_upper_limit": 16.8}}
    )

    with pytest.raises(SpectralEligibilityError, match="fallbacks are retired"):
        _resolve_frequency_protocol(app)


def test_create_output_subfolder_routes_condition_then_group(tmp_path) -> None:
    app = SimpleNamespace(log=lambda _message: None)

    output = _create_output_subfolder(
        app,
        tmp_path,
        "Condition A",
        "Control",
    )

    assert output == str((tmp_path / "Condition A" / "Control").resolve())
    assert (tmp_path / "Condition A" / "Control").is_dir()


def test_create_output_subfolder_raises_instead_of_falling_back(
    tmp_path,
    monkeypatch,
) -> None:
    logs: list[str] = []
    app = SimpleNamespace(log=logs.append)

    def fail_mkdir(*_args, **_kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr("Main_App.Shared.post_process.os.makedirs", fail_mkdir)

    with pytest.raises(OSError, match="disk unavailable"):
        _create_output_subfolder(app, tmp_path, "Condition A", "Control")

    assert logs and "Processing cannot continue" in logs[-1]
    assert "Saving to parent" not in logs[-1]


def test_post_process_logs_export_timing_when_no_data(tmp_path, caplog) -> None:
    class _PathBox:
        def get(self):
            return str(tmp_path)

    logs: list[str] = []
    app = SimpleNamespace(
        save_folder_path=_PathBox(),
        settings={"frequency_protocol": _ready_protocol()},
        preprocessed_data={},
        data_paths=[],
        log=logs.append,
        export_timing_records=[],
    )

    caplog.set_level(logging.DEBUG, logger="Main_App.Shared.post_process")
    post_process(app, ["CondA"])

    assert "[EXPORT TIMING]" in caplog.text
    assert "stage=condition_skip_no_data" in caplog.text
    assert "stage=post_process_total" in caplog.text
    assert {record["stage"] for record in app.export_timing_records} >= {
        "condition_skip_no_data",
        "post_process_total",
    }


def test_post_process_exports_filter_domain_and_structured_notch_hole(tmp_path) -> None:
    sampling_rate = 128.0
    sample_count = 7_680  # 120 cycles at a 2-Hz oddball rate.
    info = mne.create_info(["Oz"], sampling_rate, ["eeg"])
    with info._unlock():
        info["highpass"] = 0.1
        info["lowpass"] = 60.0
    metadata = pd.DataFrame(
        {
            "crop_mode": ["55_onbin"],
            "n55": [121],
            "first55_samp": [0],
            "last55_samp": [sample_count],
            "N_step": [64],
            "fallback_reason": [""],
        }
    )
    epochs = mne.EpochsArray(
        np.random.default_rng(12).normal(size=(1, 1, sample_count)) * 1e-6,
        info,
        tmin=0.0,
        metadata=metadata,
        verbose=False,
    )
    protocol = FrequencyProtocol.from_recurrence(
        10,
        5,
        expected_analyzed_oddball_cycles=120,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    app = SimpleNamespace(
        save_folder_path=SimpleNamespace(get=lambda: str(tmp_path)),
        settings={
            "frequency_protocol": protocol,
            "high_pass": 0.1,
            "low_pass": 60.0,
            "line_noise_filter_enabled": True,
            "_fpvs_fft_multinotch_applied_centers_hz": [50.0],
        },
        preprocessed_data={"Condition A": [epochs]},
        data_paths=[],
        log=lambda _message: None,
    )

    post_process(app, ["Condition A"])

    workbook_path = next(tmp_path.rglob("*.fpvs"))
    bca = read_condition_sheet(workbook_path, sheet_name="BCA (uV)")
    assert "48.0000_Hz" in bca.columns
    assert np.isfinite(bca.loc[0, "48.0000_Hz"])
    assert np.isnan(bca.loc[0, "50.0000_Hz"])
    eligibility = read_condition_sheet(workbook_path, sheet_name="Spectral Eligibility")
    fifty_hz = eligibility.loc[eligibility["Target Frequency (Hz)"] == 50.0].iloc[0]
    assert not fifty_hz["BCA Available"]
    assert "target_inside_applied_notch" in fifty_hz["Unavailable Reasons"]


@pytest.mark.parametrize(("marker_mode", "case", "error"), [
    ("global", "single", None),
    ("condition", "single", None),
    ("recording_flat", "single", None),
    ("recording_session", "single", None),
    ("condition", "aligned", None),
    ("condition", "one_short", "shorter_than_expected"),
    ("condition", "missing", "missing_marker_gap"),
    ("condition", "different_rate", "different sampling grids"),
    ("condition", "missing_repeat", "recorded repetitions"),
    ("condition", "wrong_nave", "recorded repetitions"),
    ("condition", "studio_stop", "unresolved occurrences"),
    ("condition", "studio_boundary", "unresolved occurrences"),
    ("condition", "wrong_visit", "different Studio visit"),
    ("condition", "reviewed", None),
    ("condition", "drift", None),
    ("condition", "phase", None),
    ("condition", "phase_and_drift", None),
    ("condition", "small_shift", None),
    ("condition", "misaligned", "different first oddball offsets"),
    ("condition", "late", "do not cover"),
])
def test_evoked_export_uses_the_recorded_oddball_grid(
    tmp_path, monkeypatch, marker_mode: str, case: str, error: str | None,
) -> None:
    import importlib

    module = importlib.import_module("Main_App.Shared.post_process")
    sampling_rate = 128.0
    sample_count = 7_680
    info = mne.create_info(["Oz"], sampling_rate, ["eeg"])
    with info._unlock():
        info["highpass"] = 0.1
        info["lowpass"] = 60.0
    evoked = mne.EvokedArray(
        np.random.default_rng(24).normal(size=(1, sample_count + 64)) * 1e-6,
        info, tmin=1.0 if case == "late" else 0.0, verbose=False,
    )
    protocol = FrequencyProtocol.from_recurrence(
        10, 5, expected_analyzed_oddball_cycles=120,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    marker_code = 55 if marker_mode == "global" else 51
    identity_settings = {}
    if marker_mode == "condition":
        protocol = protocol.with_condition_oddball_marker_codes({1: marker_code})
    elif marker_mode.startswith("recording"):
        protocol = protocol.with_recording_oddball_marker_codes({
            "CANONICAL": {1: marker_code}, "P01": {1: 55},
        })
        identity_key = "_fpvs_recording_id" if marker_mode == "recording_session" else "_fpvs_participant_id"
        identity_settings[identity_key] = "CANONICAL"
    distractor_code = 51 if marker_mode == "global" else 55
    events = np.asarray([
        [0, 0, 1], [32, 0, distractor_code],
        *[[sample, 0, marker_code] for sample in range(64, sample_count + 65, 64)],
    ], dtype=np.int64)
    count = sample_count + 65
    if case in ("drift", "phase_and_drift"):
        # Five samples of drift across 119 intervals. H5 still supports the base bin.
        events[2:, 0] += np.rint(np.arange(121) * 5 / 119).astype(int)
        count = int(events[-1, 0]) + 1
    if case in ("phase", "phase_and_drift", "small_shift"):
        # Half of a 10 Hz presentation cycle at 128 Hz is 6.4 samples.
        events[32:92, 0] += 6 if case == "small_shift" else 7
    elif case == "one_short":
        events = events[:-1]
    elif case == "missing":
        events = np.delete(events, 42, axis=0)
    elif case in ("aligned", "misaligned"):
        second = events + [count, 0, 0]
        if case == "misaligned":
            second[2:, 0] -= 1
        events = np.vstack([events, second])
        count *= 2
        evoked.nave = 2
    source_rate = 256.0 if case == "different_rate" else sampling_rate
    monkeypatch.setattr(
        module, "_load_events_for_file",
        lambda **_kwargs: (events, count, 0, source_rate),
    )
    crop_calls = []
    original_crop = module._attempt_legacy_55_onbin_crop

    def capture_crop(**kwargs):
        result = original_crop(**kwargs)
        crop_calls.append((kwargs["oddball_marker_code"], result[3], result[0].shape))
        return result

    monkeypatch.setattr(module, "_attempt_legacy_55_onbin_crop", capture_crop)
    messages = []
    app = SimpleNamespace(
        save_folder_path=SimpleNamespace(get=lambda: str(tmp_path)),
        settings={
            "frequency_protocol": protocol, "high_pass": 0.1, "low_pass": 60.0,
            "line_noise_filter_enabled": False,
            **identity_settings,
        },
        preprocessed_data={"Condition A": [evoked]},
        data_paths=[str(tmp_path / "P01.bdf")],
        validated_params={"event_id_map": {"Condition A": 1}},
        log=messages.append,
    )

    if case == "missing_repeat":
        app.preprocessed_data["Condition A"].append(evoked.copy())
    elif case == "wrong_nave":
        evoked.nave = 2
    elif case in ("studio_stop", "studio_boundary", "wrong_visit", "reviewed"):
        from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events

        if case.startswith("studio_"):
            boundary = 58 if case == "studio_stop" else 9
            events = np.insert(events, -1, [sample_count + 14, 0, boundary], axis=0)
        plan = plan_preflight_qc_events(
            events=events, n_times=count, sfreq=sampling_rate, frequency_protocol=protocol,
            event_map={"Condition A": 1}, studio_onset_codes=(1, 9),
        ).to_payload()
        plan["studio_visit_sha256"] = "a" * 64
        app.settings["_fpvs_preflight_event_plans_by_file"] = {"P01.bdf": plan}
        app.settings["_fpvs_studio_visit_sha256"] = ("b" if case == "wrong_visit" else "a") * 64
    if error:
        with pytest.raises(SpectralEligibilityError, match=error):
            post_process(app, ["Condition A"])
        assert app.export_receipts[-1]["status"] == "blocked"
        assert not list(tmp_path.rglob("*.fpvs"))
        return

    post_process(app, ["Condition A"])
    assert crop_calls == [(marker_code, 64, (1, sample_count))]
    result, = tmp_path.rglob("*.fpvs")
    warning = "marker spacing predicts more than half a bin of drift at oddball H8"
    neighbors = read_condition_sheet(result, sheet_name="FFT and neighbors")
    for text, expected in (
        (warning, case in ("drift", "phase_and_drift")),
        ("oddball 31 is at least half a base cycle", case in ("phase", "phase_and_drift")),
    ):
        assert any(text in message for message in messages) == expected
        assert (text in str(neighbors.at[0, "warning"])) == expected


@pytest.mark.parametrize("identity", [None, "UNREGISTERED"])
def test_post_process_requires_canonical_identity_for_recording_marker_maps(tmp_path, identity):
    protocol = _ready_protocol().with_recording_oddball_marker_codes({"P01": {1: 51}})
    settings = {"frequency_protocol": protocol}
    if identity is not None:
        settings["_fpvs_participant_id"] = identity
    app = SimpleNamespace(
        save_folder_path=SimpleNamespace(get=lambda: str(tmp_path)),
        settings=settings,
        preprocessed_data={"Condition A": [object()]},
        data_paths=[str(tmp_path / "P01.bdf")],
        log=lambda _message: None,
    )

    with pytest.raises(SpectralEligibilityError, match="recording|Recording"):
        post_process(app, ["Condition A"])

    assert not list(tmp_path.iterdir())


def test_full_snr_display_cannot_extend_beyond_supported_grid():
    from Main_App.exports.post_process import _full_snr_grid

    for cap, last in ((16, 16), (20, 20), (49.999, 49.99), (50.001, 50), (124.96, 124.96)):
        grid = _full_snr_grid(cap)
        assert round(grid[-1], 2) == last
        assert len(grid) == round((last - 0.5) * 100) + 1
    assert np.array_equal(_full_snr_grid(50), np.arange(0.5, 50.01, 0.01))


def test_locked_fft_convention_includes_doubled_endpoints_only_for_compatibility():
    from Main_App.exports.post_process import _amplitude_spectrum

    for n in (255, 256):
        sample = np.arange(n)
        x = 3 + 5 * np.cos((n // 2) * 2 * np.pi * sample / n)
        frequencies, amplitudes = _amplitude_spectrum(x[None], n)
        assert frequencies[-1] == n // 2
        np.testing.assert_allclose(amplitudes[0, [0, -1]], [6, 10 if n % 2 == 0 else 5])


def test_unrecognized_biosemi_labels_never_remap_voltages_by_position():
    from config import DEFAULT_ELECTRODE_NAMES_64
    from Main_App.exports.post_process import _biosemi64_indices

    names = list(reversed(DEFAULT_ELECTRODE_NAMES_64))
    names[3] = names[3].swapcase()
    assert _biosemi64_indices(names) == list(reversed(range(64)))
    for value in ("Mystery", "", names[0].swapcase()):
        with pytest.raises(ValueError):
            _biosemi64_indices([*names[:-1], value])
