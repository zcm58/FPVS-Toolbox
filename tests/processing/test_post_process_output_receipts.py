from __future__ import annotations

from types import SimpleNamespace

import mne
import numpy as np
import pandas as pd
import pytest

from Main_App.Shared.post_process import post_process
from Main_App.processing.output_integrity import OutputIntegrityError
from Main_App.projects.grouping import GroupConfigurationError
from Main_App.projects.frequency_protocol import (
    EXPECTED_CYCLES_SOURCE_MANUAL,
    FrequencyProtocol,
)


def _protocol() -> FrequencyProtocol:
    return FrequencyProtocol.from_recurrence(
        3,
        10,
        expected_analyzed_oddball_cycles=36,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )


def _epochs(*, invalid: float | None = None, sampling_rate: float = 20.0) -> mne.EpochsArray:
    sample_count = int(120 * sampling_rate)
    info = mne.create_info(["Oz"], sampling_rate, ["eeg"])
    with info._unlock():
        info["highpass"] = 0.1
        info["lowpass"] = 9.0
    values = np.random.default_rng(42).normal(
        size=(1, 1, sample_count)
    ) * 1e-6
    if invalid is not None:
        values[0, 0, 100] = invalid
    metadata = pd.DataFrame(
        {
            "crop_mode": ["project_marker_plan_target_grid_v2"],
            "n55": [36],
            "first55_samp": [0],
            "last55_samp": [sample_count - 1],
            "N_step": [int(sampling_rate * 10)],
            "fallback_reason": [""],
            "approved_span_fingerprint": ["a" * 64],
            "marker_plan_fingerprint": ["b" * 64],
            "source_start_sample": [100],
            "source_stop_sample": [100 + sample_count],
            "target_start_sample": [100],
            "target_stop_sample": [100 + sample_count],
            "marker_disposition": ["complete"],
        }
    )
    return mne.EpochsArray(
        values,
        info,
        tmin=0.0,
        metadata=metadata,
        verbose=False,
    )


def _app(tmp_path, epochs: mne.EpochsArray):
    return SimpleNamespace(
        save_folder_path=SimpleNamespace(get=lambda: str(tmp_path)),
        settings={
            "frequency_protocol": _protocol(),
            "high_pass": 0.1,
            "low_pass": 9.0,
            "line_noise_filter_enabled": False,
            "_fpvs_recording_id": "P01__visit_1",
            "output_recording_stem": "P01__visit_1",
            "_fpvs_participant_id": "P01",
            "_fpvs_session_id": "visit_1",
            "_fpvs_expected_plan_run_id": "run-123",
            "_fpvs_processing_fingerprint": "c" * 64,
            "_fpvs_processing_fingerprint_version": "processing-v1",
        },
        preprocessed_data={"Faces": [epochs]},
        data_paths=[],
        log=lambda _message: None,
        export_receipts=[],
    )


def test_current_run_receipt_links_atomic_workbook_and_exact_span(tmp_path):
    app = _app(tmp_path, _epochs())

    post_process(app, ["Faces"])

    assert len(app.export_receipts) == 1
    receipt = app.export_receipts[0]
    assert receipt["version"] == "recording_condition_export_receipt_v1"
    assert receipt["status"] == "written"
    assert receipt["run_id"] == "run-123"
    assert receipt["recording_id"] == "P01__visit_1"
    assert receipt["condition_label"] == "Faces"
    assert receipt["retained_occurrence_count"] == 1
    assert receipt["retained_occurrences"][0]["span_status"] == "exact"
    assert receipt["workbook_write"]["schema_validation"]["status"] == "passed"
    assert receipt["workbook_write"]["artifact"]["sha256"]
    assert {item["value_category"] for item in receipt["finite_integrity"]} == {
        "retained_eeg",
        "bca",
    }


@pytest.mark.parametrize("labels", [
    ("1 - Faces", "2 - Faces"),
    ("1 - Faces", "2 - faces"),
])
def test_colliding_conditions_fail_before_metrics_or_existing_result_overwrite(
    tmp_path, monkeypatch, labels,
):
    app = _app(tmp_path, _epochs())
    app.preprocessed_data = {label: [object()] for label in labels}
    previous = tmp_path / "Faces" / "P01__visit_1_Faces_Results.fpvs"
    previous.parent.mkdir()
    previous.write_bytes(b"previous-result")
    monkeypatch.setattr(
        "Main_App.Shared.post_process._resolve_frequency_protocol",
        lambda *_args: pytest.fail("Colliding names must fail before metric setup."),
    )

    with pytest.raises(GroupConfigurationError, match="same output name"):
        post_process(app, list(labels))

    assert previous.read_bytes() == b"previous-result"
    assert app.export_receipts == []
    assert sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*")) == [
        "Faces", "Faces/P01__visit_1_Faces_Results.fpvs",
    ]


def test_single_session_receipt_uses_registered_participant_not_raw_filename(tmp_path):
    app = _app(tmp_path, _epochs())
    del app.settings["_fpvs_recording_id"]
    app.settings["_fpvs_participant_id"] = "P11"
    app.settings["output_recording_stem"] = "P11"
    app.data_paths = [str(tmp_path / "SC_P11.bdf")]

    post_process(app, ["Faces"])

    receipt = app.export_receipts[0]
    assert receipt["recording_id"] == "P11"
    assert receipt["participant_id"] == "P11"
    assert {item["recording_id"] for item in receipt["finite_integrity"]} == {"P11"}
    assert receipt["path"].endswith("P11_Faces_Results.fpvs")


def test_512_hz_export_preserves_full_spectra_and_calculated_snr(tmp_path):
    from Main_App.io.result_manifest import read_result_manifest

    from Main_App.io.spectral_data import read_spectral_sheet, spectral_companion_identity
    from Tools.Stats.analysis.full_snr import compute_full_snr_from_amplitudes

    epochs = _epochs(sampling_rate=512.0)
    app = _app(tmp_path, epochs)
    post_process(app, ["Faces"])
    receipt = app.export_receipts[0]
    assert receipt["status"] == "written", receipt
    path = receipt["path"]
    descriptor = spectral_companion_identity(path)
    assert descriptor == receipt["workbook_write"]["spectral_companion"]

    # Established production expression, including its Nyquist scaling.
    averaged_uv = np.mean(epochs.get_data(copy=True).astype(np.float64), axis=0) * 1e6
    samples = averaged_uv.shape[1]
    frequencies = np.fft.rfftfreq(samples, d=1 / 512.0)
    expected_fft = np.abs(np.fft.fft(averaged_uv, axis=1)[:, :samples // 2 + 1]) / samples * 2
    full_fft = read_spectral_sheet(path, sheet_name="FullFFT Amplitude (uV)")
    assert full_fft.shape == (1, 30_722)
    assert full_fft["Electrode"].tolist() == ["Oz"]
    assert full_fft.iloc[:, 1:].to_numpy().tobytes() == expected_fft.tobytes()
    metadata = full_fft.attrs["spectral_metadata"]
    np.testing.assert_array_equal(metadata["frequencies_hz"], frequencies)
    assert metadata["fft_sample_count"] == 61_440
    assert metadata["sampling_frequency_hz"] == 512.0

    full_snr = read_spectral_sheet(path, sheet_name="FullSNR")
    snr_grid = np.arange(0.5, 9.0 + 0.01, 0.01)
    calculated_snr = compute_full_snr_from_amplitudes(expected_fft)
    expected_snr = np.interp(snr_grid, frequencies, calculated_snr[0])
    np.testing.assert_array_equal(full_snr.iloc[0, 1:].to_numpy(dtype=float), expected_snr)
    manifest = read_result_manifest(path)
    assert "FullFFT Amplitude (uV)" in manifest["sheet_names"]
    assert "FullSNR" in manifest["sheet_names"]
    assert manifest["spectral_companion"] == descriptor
    assert not list(tmp_path.rglob("*.xlsx"))


def test_compact_export_preserves_calculated_tables_without_excel_copies(
    tmp_path, monkeypatch
):
    import importlib
    from Main_App.io.result_manifest import read_result_manifest
    from Main_App.io.condition_data import CONDITION_DATA_SHEET_NAMES, read_condition_sheet

    module = importlib.import_module("Main_App.Shared.post_process")
    original_write = module.write_results_workbook
    calculated = {}

    def capture_write(*args, **kwargs):
        calculated.update({
            name: frame.copy(deep=True)
            for name, frame in kwargs["dataframes_to_save"].items()
            if name in CONDITION_DATA_SHEET_NAMES
        })
        for argument, name in (
            ("spectral_eligibility_df", "Spectral Eligibility"),
            ("spectral_metric_qc_df", "Spectral Metric QC"),
            ("fft_neighbors_df", "FFT and neighbors"),
        ):
            calculated[name] = kwargs[argument].copy(deep=True)
        return original_write(*args, **kwargs)

    monkeypatch.setattr(module, "write_results_workbook", capture_write)
    app = _app(tmp_path, _epochs())
    post_process(app, ["Faces"])
    receipt = app.export_receipts[0]
    assert receipt["status"] == "written"
    assert receipt["workbook_write"]["condition_companion"]["path"].endswith(".npz")
    path = receipt["path"]
    manifest = read_result_manifest(path)
    assert set(calculated).issubset(manifest["condition_companion"]["sheets"])
    assert not list(tmp_path.rglob("*.xlsx"))

    def no_excel_metrics(*args, **kwargs):
        raise AssertionError("Compact numerical reads must not parse Excel tables")

    monkeypatch.setattr(pd, "read_excel", no_excel_metrics)
    for name, expected in calculated.items():
        actual = read_condition_sheet(path, sheet_name=name)
        pd.testing.assert_frame_equal(actual, expected.reset_index(drop=True), check_exact=True)


@pytest.mark.parametrize("object_count", [1, 2])
@pytest.mark.parametrize("zero_signal", [False, True])
@pytest.mark.parametrize("excel_anchor", [False, True])
def test_metric_rows_reuse_canonical_fingerprint_without_changing_metric_bytes(
    tmp_path, monkeypatch, object_count, zero_signal, excel_anchor
):
    from Main_App.io.condition_data import read_condition_sheet
    from Main_App.processing.spectral_eligibility import SpectralEligibilityResult
    from Tools.Stats.analysis.noise_utils import compute_qc14_standard_metrics

    epochs = _epochs()
    if zero_signal:
        epochs._data[:] = -0.0
    original_bytes = epochs.get_data(copy=True).tobytes()
    app = _app(tmp_path, epochs)
    app.preprocessed_data["Faces"] = [epochs] * object_count
    if excel_anchor:
        app.group_name_for_output = "Faces"
    fingerprint_getter = SpectralEligibilityResult.fingerprint.fget
    fingerprint_reads = []

    def record_fingerprint(result):
        fingerprint_reads.append(result)
        return fingerprint_getter(result)

    monkeypatch.setattr(
        SpectralEligibilityResult, "fingerprint", property(record_fingerprint)
    )

    post_process(app, ["Faces"])

    receipt = app.export_receipts[0]
    assert receipt["status"] == "written", receipt
    assert len(fingerprint_reads) <= 4 * object_count
    eligibility = fingerprint_reads[0]
    expected_fingerprint = fingerprint_getter(eligibility)
    qc = read_condition_sheet(receipt["path"], sheet_name="Spectral Metric QC")
    assert len(qc) == object_count * len(eligibility.targets)
    assert qc["Eligibility Fingerprint"].tolist() == [expected_fingerprint] * len(qc)
    assert all(
        fingerprint_getter(result) == expected_fingerprint
        for result in fingerprint_reads
    )

    # The established scalar numerical expressions remain the byte oracle;
    # provenance reuse must not change zero/non-finite output encodings either.
    averaged_uv = np.mean(epochs.get_data(copy=True).astype(np.float64), axis=0) * 1e6
    sample_count = averaged_uv.shape[1]
    amplitudes = (
        np.abs(np.fft.fft(averaged_uv, axis=1)[:, :sample_count // 2 + 1])
        / sample_count * 2
    )
    expected = {
        name: np.full((1, len(eligibility.targets)), np.nan, dtype=np.float64)
        for name in ("FFT Amplitude (uV)", "SNR", "Z Score", "BCA (uV)")
    }
    for target_index, availability in enumerate(eligibility.targets):
        metric = compute_qc14_standard_metrics(
            amplitudes[0],
            target_idx=availability.target_bin_index,
            candidate_bin_indices=availability.noise_candidate_bin_indices,
            static_metrics_available=availability.standard_metrics_available,
            static_reason_codes=availability.reason_codes,
            target_amplitude_status=availability.target_amplitude_status,
        )
        for name, value in (
            ("FFT Amplitude (uV)", metric.target_amplitude),
            ("SNR", metric.snr),
            ("Z Score", metric.local_z),
            ("BCA (uV)", metric.bca),
        ):
            if value is not None and (
                name != "FFT Amplitude (uV)"
                or metric.target_amplitude_status != "unavailable"
            ):
                expected[name][0, target_index] = value
    for name, values in expected.items():
        frame = read_condition_sheet(receipt["path"], sheet_name=name)
        actual = frame.iloc[:, 1:].to_numpy()
        assert actual.dtype == values.dtype
        assert actual.shape == values.shape
        assert actual.flags.c_contiguous == values.flags.c_contiguous
        assert actual.flags.f_contiguous == values.flags.f_contiguous
        assert actual.tobytes() == values.tobytes()
    assert epochs.get_data(copy=True).tobytes() == original_bytes


def test_dense_spectra_released_between_conditions(tmp_path, monkeypatch):
    from weakref import ref
    from Main_App.exports import post_process as module

    full_snr = module._full_snr
    write = module.write_results_workbook
    matrices, frames = [], []

    def calculate(amplitudes, **kwargs):
        assert all(frame() is None for frame in frames)
        snr = full_snr(amplitudes, **kwargs)
        matrices.extend((ref(amplitudes), ref(snr)))
        return snr

    def publish(**kwargs):
        assert all(matrix() is None for matrix in matrices)
        for name in ("FullFFT Amplitude (uV)", "FullSNR"):
            frames.append(ref(kwargs["dataframes_to_save"][name]))
        frames.append(ref(kwargs["spectral_metric_qc_df"]))
        return write(**kwargs)

    monkeypatch.setattr(module, "_full_snr", calculate)
    monkeypatch.setattr(module, "write_results_workbook", publish)
    app = _app(tmp_path, _epochs())
    app.preprocessed_data["Objects"] = [_epochs(sampling_rate=40.0)]
    post_process(app, ["Faces", "Objects"])

    assert len(matrices) == 4 and len(frames) == 6
    assert [receipt["status"] for receipt in app.export_receipts] == ["written", "written"]


def test_metric_row_fingerprint_refreshes_for_each_condition(tmp_path):
    from Main_App.io.condition_data import read_condition_sheet

    epochs = _epochs()
    changed = _epochs(sampling_rate=40.0)
    app = _app(tmp_path, epochs)
    app.preprocessed_data["Changed"] = [changed]

    post_process(app, ["Faces", "Changed"])

    fingerprints = []
    for receipt in app.export_receipts:
        assert receipt["status"] == "written", receipt
        eligibility = read_condition_sheet(receipt["path"], sheet_name="Spectral Eligibility")
        qc = read_condition_sheet(receipt["path"], sheet_name="Spectral Metric QC")
        expected = eligibility["Eligibility Fingerprint"].unique().tolist()
        assert len(expected) == 1
        assert qc["Eligibility Fingerprint"].unique().tolist() == expected
        fingerprints.extend(expected)
    assert len(fingerprints) == 2
    assert fingerprints[0] != fingerprints[1]


def test_metric_row_fingerprint_reuse_preserves_mixed_input_rejection(tmp_path):
    from Main_App.processing.spectral_eligibility import SpectralEligibilityError

    epochs = _epochs()
    changed = _epochs(sampling_rate=40.0)
    app = _app(tmp_path, epochs)
    app.preprocessed_data["Faces"] = [epochs, changed]

    with pytest.raises(SpectralEligibilityError, match="A partial average is not permitted"):
        post_process(app, ["Faces"])

    assert not list(tmp_path.rglob("*.fpvs"))
    assert app.export_receipts[0]["status"] == "blocked"


@pytest.mark.parametrize("invalid", [np.nan, np.inf, -np.inf])
def test_nonfinite_source_blocks_current_export_and_preserves_prior_workbook(
    tmp_path,
    invalid,
):
    destination = tmp_path / "Faces" / "P01__visit_1_Faces_Results.fpvs"
    destination.parent.mkdir(parents=True)
    prior_bytes = b"prior complete workbook placeholder"
    destination.write_bytes(prior_bytes)
    app = _app(tmp_path, _epochs(invalid=invalid))

    with pytest.raises(OutputIntegrityError, match="NaN or infinite"):
        post_process(app, ["Faces"])

    assert destination.read_bytes() == prior_bytes
    assert len(app.export_receipts) == 1
    receipt = app.export_receipts[0]
    assert receipt["status"] == "blocked"
    assert receipt["failure_stage"] == "retained_signal"
    assert receipt["current_run_artifact"] is None
    assert receipt["prior_artifact"]["sha256"]
    assert receipt["integrity_failure"]["electrode"] == "Oz"


def test_preset_run_exports_settings_delta_without_changing_fft_values(tmp_path):
    import json
    from Main_App.io.condition_data import read_condition_sheet
    from Main_App.io.spectral_data import read_spectral_sheet
    from Main_App.processing.pipeline_plan import fingerprint_settings
    from Main_App.projects.pipeline_presets import PRESET_KEY, preset_settings_snapshot, run_preset_provenance

    epochs = _epochs()
    (tmp_path / "existing").mkdir()
    (tmp_path / "preset").mkdir()
    ordinary = _app(tmp_path / "existing", epochs)
    guided = _app(tmp_path / "preset", epochs)
    manifest = {"preprocessing": {"high_pass": .1, "low_pass": 8., "line_noise_filter_enabled": False},
                "frequency_protocol": guided.settings["frequency_protocol"].to_manifest()}
    manifest["tools"] = {PRESET_KEY: {"id": "toolbox_defaults", "version": 1,
                                    "baseline": preset_settings_snapshot(manifest)}}
    preset = run_preset_provenance(manifest, guided.settings)
    assert preset["changes"]["preprocessing.low_pass"] == {"from": 8., "to": 9.}
    guided.settings["_fpvs_run_pipeline_preset"] = preset
    assert fingerprint_settings(ordinary.settings) == fingerprint_settings(guided.settings)
    for app in (ordinary, guided):
        post_process(app, ["Faces"])
    previous = read_spectral_sheet(ordinary.export_receipts[0]["path"])
    receipt = guided.export_receipts[0]
    frame = read_spectral_sheet(receipt["path"])
    assert "pipeline_preset" not in ordinary.export_receipts[0]
    assert "pipeline_preset" not in previous.attrs["spectral_metadata"]
    assert frame.iloc[:, 1:].to_numpy().tobytes() == previous.iloc[:, 1:].to_numpy().tobytes()
    assert receipt["pipeline_preset"] == frame.attrs["spectral_metadata"]["pipeline_preset"] == preset
    methods = read_condition_sheet(receipt["path"], sheet_name="FFT Metadata")
    assert methods["Processing Preset"].tolist() == [preset["label"]]
    assert methods["Preset Version"].tolist() == [1]
    assert json.loads(methods["Preset Setting Changes"].iat[0]) == preset["changes"]


def test_batch_retains_only_each_recordings_effective_preset_in_native_result(tmp_path):
    from Main_App.io.spectral_data import read_spectral_sheet
    from Main_App.processing.recording_job_settings import recording_job_settings, settings_for_file
    from Main_App.projects.pipeline_presets import PRESET_KEY, preset_settings_snapshot, run_preset_provenance_by_recording

    epochs = _epochs()
    paths = {pid: tmp_path / f"{pid}_source.bdf" for pid in ("P01", "P02")}
    settings = dict(_app(tmp_path, epochs).settings)
    manifest = {"frequency_protocol": settings["frequency_protocol"].to_manifest()}
    manifest["tools"] = {PRESET_KEY: {"id": "toolbox_defaults", "version": 1,
                                      "baseline": preset_settings_snapshot(manifest, settings)}}
    settings.update(manual_interpolation_by_recording={
        "P01_visit": {"channels": ["P7"], "source_fingerprint": "a" * 64, "coordinates_fingerprint": "b" * 64}},
        _fpvs_participant_id_by_file={str(path): pid for pid, path in paths.items()},
        _fpvs_recording_id_by_file={str(path): pid + "_visit" for pid, path in paths.items()})
    settings["_fpvs_run_presets_by_recording"] = run_preset_provenance_by_recording(
        manifest, settings, {pid + "_visit": pid for pid in paths},
    )
    for pid, path in paths.items():
        job = recording_job_settings(path, settings)
        assert "_fpvs_run_presets_by_recording" not in job
        local = settings_for_file(path, job)
        expected = local["_fpvs_run_pipeline_preset"]
        assert bool("manual_interpolation_by_recording" in local) == (pid == "P01")
        assert bool(expected["changes"]) == (pid == "P01")
        if pid == "P01":
            assert expected["changes"]["recording.manual_electrode_repair.channels"]["to"] == ["P7"]
        folder = tmp_path / pid
        folder.mkdir()
        app = _app(folder, epochs)
        app.settings.update(local)
        post_process(app, ["Faces"])
        frame = read_spectral_sheet(app.export_receipts[0]["path"])
        assert frame.attrs["spectral_metadata"]["pipeline_preset"] == expected


@pytest.mark.parametrize(
    "field,value",
    [
        ("crop_mode", ""), ("N_step", None), ("N_step", 1), ("n55", 1),
        ("marker_disposition", "exclude_occurrence"), ("last55_samp", 0),
        ("target_start_sample", 101), ("target_stop_sample", 2499),
        ("N_mod_step", 1), ("source_first_samp", 101), ("target_first_samp", 101),
        ("marker_plan_fingerprint", None), ("approved_span_fingerprint", None),
        ("approved_span_fingerprint", "a" * 64), ("fallback_reason", "bad_crop"),
        ("marker_raw_count", 35), ("marker_retained_count", 35), ("marker_duplicate_count", -1),
    ],
)
def test_inconsistent_metadata_cannot_be_hidden_by_another_valid_repetition(field, value):
    from Main_App.exports.post_process import _validate_target_epoch_metadata

    epochs = _epochs()
    rows = pd.concat([epochs.metadata] * 2, ignore_index=True)
    rows["source_first_samp"] = rows["target_first_samp"] = rows["N_mod_step"] = 0
    rows["marker_raw_count"] = rows["marker_retained_count"] = 36
    rows["marker_duplicate_count"] = 0
    rows.loc[1, "approved_span_fingerprint"] = "d" * 64
    args = (rows, 2, 2400, 20, _protocol().oddball_rate_hz)
    _validate_target_epoch_metadata(*args)
    rows.loc[1, field] = value
    with pytest.raises(ValueError):
        _validate_target_epoch_metadata(*args)


@pytest.mark.parametrize("key,value", [
    ("crop_mode", None), ("crop_mode", ""), ("n55", 36), ("n55", 37.5),
    ("first55_samp", None), ("first55_samp", .5), ("last55_samp", 2399),
    ("N_step", 1), ("N_step", 200.25), ("N_step", True), ("N_step", None),
    ("N_used", 2401), ("N_mod_step", 1), ("fallback_reason", "truncated"),
    ("source_stop_sample", "unknown"), ("target_stop_sample", 2400.5),
    ("marker_raw_count", 3), ("marker_duplicate_count", -1),
])
def test_legacy_crops_require_whole_cycles_in_every_repetition(key, value):
    from Main_App.exports.post_process import _validate_target_epoch_metadata
    from Main_App.processing.spectral_eligibility import SpectralEligibilityError

    row = dict(crop_mode="55_onbin", n55=37, first55_samp=0, last55_samp=2400,
               N_step=200, N_mod_step=0, N_used=2400, fallback_reason="")
    args = (2, 2400, 20, _protocol().oddball_rate_hz)
    assert _validate_target_epoch_metadata(pd.DataFrame([row, row]), *args) == (
        "55_onbin", 37, 0, 2400, 200,
    )
    with pytest.raises(SpectralEligibilityError):
        _validate_target_epoch_metadata(pd.DataFrame([row, {**row, key: value}]), *args)


@pytest.mark.parametrize("field", ["trial_source", "trial_repetition", "receipt_error"])
def test_periodic_export_requires_complete_occurrence_records(tmp_path, monkeypatch, field):
    from Main_App.processing.spectral_eligibility import SpectralEligibilityError

    epochs = _epochs()
    if field == "receipt_error":
        def fail(*_):
            raise ValueError("Cannot read occurrence metadata.")

        monkeypatch.setattr("Main_App.exports.post_process._retained_occurrence_receipts", fail)
    else:
        epochs.metadata[field] = "another.bdf" if field == "trial_source" else 1
    app = _app(tmp_path, epochs)
    with pytest.raises(SpectralEligibilityError, match="trial|occurrence"):
        post_process(app, ["Faces"])
    assert not list(tmp_path.rglob("*.fpvs"))
    assert app.export_receipts[0]["status"] == "blocked"


def test_incomplete_input_list_cannot_publish_a_partial_average(tmp_path):
    from Main_App.processing.spectral_eligibility import SpectralEligibilityError

    app = _app(tmp_path, _epochs())
    app.preprocessed_data["Faces"].append(object())
    with pytest.raises(SpectralEligibilityError, match="partial average"):
        post_process(app, ["Faces"])
    assert not list(tmp_path.rglob("*.fpvs"))
    assert app.export_receipts[0]["status"] == "blocked"


@pytest.mark.parametrize("mode", ["project_marker_plan_target_grid_v2", "55_onbin"])
def test_invalid_approved_span_cannot_publish_as_a_legacy_crop(tmp_path, mode):
    from Main_App.processing.spectral_eligibility import SpectralEligibilityError

    epochs = _epochs()
    epochs.metadata.loc[0, "crop_mode"] = mode
    epochs.metadata.loc[0, "target_stop_sample"] -= 1
    app = _app(tmp_path, epochs)
    with pytest.raises(SpectralEligibilityError):
        post_process(app, ["Faces"])
    assert not list(tmp_path.rglob("*.fpvs"))
    assert app.export_receipts[0]["status"] == "blocked"
