"""Real BrainVision loading, marker planning, preprocessing and spectral export."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from Main_App.io.acticap_montages import make_acticap_montage
from Main_App.io.load_utils import open_preflight_eeg_file
from Main_App.io.recorded_eeg_geometry import validate_raw_eeg_geometry
from Main_App.io.recording_sources import companion_identity
from Main_App.io.spectral_data import SPECTRAL_SHEET_NAMES, read_spectral_sheet
from Main_App.processing.preflight_qc import _find_preflight_events, scan_preprocessing_qc
from Main_App.processing.processing_controller import RawFileInfo
from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events
from Main_App.processing.qc_source_prefetch import QcSourcePrefetch
from Main_App.projects import EXPECTED_CYCLES_SOURCE_MANUAL, FrequencyProtocol
from Main_App.projects.hardware import ACTICAP_GACS_64, ACTICAP_GACS_128
from Main_App.workers.process_runner import _run_full_pipeline_for_file


pytestmark = [pytest.mark.processing, pytest.mark.project_io, pytest.mark.integration]
CHANNELS = ["Fz", "Cz", "Pz", "O1", "O2"]
SFREQ = 256


def _recording(
    tmp_path: Path, extension: str, channels: list[str] | None = None, *, seconds: int = 80,
) -> tuple[Path, np.ndarray]:
    channels = channels or CHANNELS
    times = np.arange(seconds * SFREQ) / SFREQ
    amplitudes = (np.array([10, 8, 4, 2, 1]) if channels == CHANNELS else np.linspace(10, 1, len(channels)))[:, None]
    signal_uv = amplitudes * np.sin(2 * np.pi * 2 * times)
    signal_uv += np.linspace(1, 5, len(channels))[:, None] * np.sin(2 * np.pi * 8 * times)
    # Small deterministic noise keeps neighboring-noise metrics well-defined.
    signal_uv += np.random.default_rng(1234).normal(scale=.03, size=signal_uv.shape)
    samples = [2 * SFREQ + index * (SFREQ // 2) for index in range(129)]
    events = np.array([[0, 0, 21], *[[sample, 0, 55] for sample in samples if sample < len(times)]])
    path = tmp_path / f"P01{extension}"
    if extension == ".vhdr":
        path.write_text(
            "Brain Vision Data Exchange Header File Version 1.0\n"
            "[Common Infos]\nCodepage=UTF-8\nDataFile=P01.eeg\nMarkerFile=P01.vmrk\n"
            f"DataFormat=BINARY\nDataOrientation=MULTIPLEXED\nNumberOfChannels={len(channels)}\n"
            f"SamplingInterval={1e6 / SFREQ}\n[Binary Infos]\nBinaryFormat=IEEE_FLOAT_32\n"
            "[Channel Infos]\n" + "".join(f"Ch{i}={name},,1,µV\n" for i, name in enumerate(channels, 1)),
            encoding="utf-8",
        )
        path.with_suffix(".vmrk").write_text(
            "Brain Vision Data Exchange Marker File, Version 1.0\n"
            "[Common Infos]\nCodepage=UTF-8\nDataFile=P01.eeg\n[Marker Infos]\n"
            + "".join(f"Mk{i}=Stimulus,S {code},{sample + 1},1,0\n" for i, (sample, _, code) in enumerate(events, 1)),
            encoding="utf-8",
        )
        signal_uv.T.astype("<f4").tofile(path.with_suffix(".eeg"))
    else:
        path.write_text(json.dumps({
            "BVRF": {"Version": "1.0.0"}, "BVRFHeaderFile": {"Version": "1.0.0"},
            "EEGModality": {
                "BVRFFiles": {"DataFile": {"Version": "1.0.0", "NumericDataType": "Single"},
                              "MarkerFile": {"Version": "1.0.0"}},
                "DataSpecific": {"SamplingFrequencyInHertz": SFREQ},
                "Channels": [{"Name": name, "Type": "EEG", "Unit": "µV", "ResolutionPerBit": 1}
                             for name in channels],
            },
        }), encoding="utf-8")
        path.with_suffix(".bvrm").write_text(
            "Sample\tType\tCode\tValue\n" + "".join(f"{sample}\tStimulus\tS\t{code}\n" for sample, _, code in events),
            encoding="utf-8",
        )
        signal_uv.T.astype("<f4").tofile(path.with_suffix(".bvrd"))
    return path, events


def _settings(path: Path, *, preload_in_memory: bool) -> dict:
    return {
        "project_root": str(path.parent),
        "hardware_platform": "brain_products", "hardware_confirmed": True,
        "electrode_montage": "recorded", "initial_reference": "recorded",
        "initial_reference_channels": [], "drop_reference_channels": False,
        "max_idx_keep": None, "stim_channel": "Status", "downsample_rate": 128,
        "high_pass": 1.0, "low_pass": 40.0, "line_noise_filter_enabled": False,
        "kurtosis_screening_enabled": False, "raw_signal_screening_enabled": False,
        "removed_electrode_detection_mode": "off", "auto_detect_removed_electrodes": False,
        "enable_preprocessed_cache": True, "experimental_ram_preload": preload_in_memory,
        "event_id_map": {"Faces": 21},
        "_fpvs_participant_id_by_file": {str(path.resolve()): "P01"},
        "_fpvs_recording_id_by_file": {str(path.resolve()): "P01"},
        "_fpvs_processing_fingerprint": "brain-products-integration-fixture",
        "_fpvs_processing_fingerprint_version": "integration-v1",
    }


@pytest.mark.parametrize("extension,preload_in_memory,montage,channels", [
    (".vhdr", False, "recorded", CHANNELS), (".bvrh", False, "recorded", CHANNELS),
    (".vhdr", True, "recorded", CHANNELS), (".bvrh", True, "recorded", CHANNELS),
    (".vhdr", False, "standard_1020", CHANNELS),
    (".bvrh", False, "recorded", [f"Sensor{i:02d}" for i in range(64)]),
    pytest.param(".vhdr", False, ACTICAP_GACS_64, None, id="acticap-64-iz"),
    pytest.param(".bvrh", False, ACTICAP_GACS_128, None, id="acticap-128-fcz"),
])
def test_real_recording_to_spectral_export(tmp_path, extension, preload_in_memory, montage, channels):
    template = None
    if channels is None:
        template = make_acticap_montage(montage, recorded_fcz=montage == ACTICAP_GACS_128)
        channels = list(reversed(template.ch_names))
    project_root = tmp_path / "project"
    project_root.mkdir()
    path, expected_events = _recording(project_root, extension, channels)
    settings = _settings(path, preload_in_memory=preload_in_memory)
    settings["electrode_montage"] = montage
    protocol = FrequencyProtocol.from_recurrence(
        8, 4, expected_analyzed_oddball_cycles=128,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    app = SimpleNamespace(log=lambda _: None)
    with open_preflight_eeg_file(app, str(path), acquisition_settings=settings) as raw:
        events, source = _find_preflight_events(raw, stim_channel="Status")
        assert source == "stim"
        np.testing.assert_array_equal(events, expected_events)
        assert raw.ch_names == [*channels, "Status"]
        plan = plan_preflight_qc_events(
            events=events, event_map={"Faces": 21}, sfreq=SFREQ, n_times=raw.n_times,
            frequency_protocol=protocol,
        )
        assert not plan.unresolved_occurrences
    settings.update(frequency_protocol=protocol, _fpvs_preflight_event_plans_by_file={str(path.resolve()): plan.to_payload()})
    result = _run_full_pipeline_for_file(path, settings, {"Faces": 21}, project_root, project_root)
    assert result["status"] == "ok", result
    assert result["post_export_ok"] is True
    assert result["geometry"]["hardware_platform"] == "brain_products"
    assert result["geometry"]["retained_scalp_channels"] == channels
    assert result["geometry"]["geometry_status"] == ("unavailable" if montage == "recorded" else "available")
    if template is not None:
        assert result["geometry"]["montage_id"] == montage
        assert result["geometry"]["coordinate_source"] == "explicit_project_template"
        for name, position in template.get_positions()["ch_pos"].items():
            np.testing.assert_allclose(result["geometry"]["channel_coordinates_m"][name], position, atol=1e-12)
    assert result["audit"]["sfreq"] == 128
    assert result["export_receipts"]
    assert result["preproc_cache_status"] == "stored"
    assert result["source_derivative_status"] == "complete", result["source_derivative_warning"]
    source_root = project_root / "6 - Source Localization" / "Source-Ready Time Domain v1"
    source_sidecars = [json.loads(item.read_text(encoding="utf-8"))
                       for item in source_root.rglob("*.json") if "manifests" not in item.parts]
    assert len(source_sidecars) == 1
    assert source_sidecars[0]["source_signature"]["recording_sources"] == companion_identity(path)["recording_sources"]
    bundles = list(project_root.rglob("*.fpvs"))
    assert len(bundles) == 1
    full_fft = read_spectral_sheet(bundles[0], sheet_name=SPECTRAL_SHEET_NAMES[0])
    assert full_fft.iloc[:, 0].tolist() == channels
    frequencies = np.array([float(name.removesuffix("_Hz")) for name in full_fft.columns[1:]])
    row = np.asarray(full_fft.iloc[0, 1:], dtype=float)
    peak = frequencies[int(np.argmax(row))]
    assert peak == pytest.approx(2.0)
    # The exported amplitudes are µV; 10µV at Fz minus the five-channel 5µV mean.
    expected_uv = 5.0 if channels == CHANNELS else 4.5
    assert row[int(np.argmin(abs(frequencies - 2)))] == pytest.approx(expected_uv, rel=.08)
    second = _run_full_pipeline_for_file(path, settings, {"Faces": 21}, project_root, project_root)
    assert second["status"] == "ok", second
    assert second["preproc_cache_status"] == "hit"
    assert second["geometry"] == result["geometry"]
    cached_fft = read_spectral_sheet(bundles[0], sheet_name=SPECTRAL_SHEET_NAMES[0])
    np.testing.assert_allclose(cached_fft.iloc[:, 1:].to_numpy(dtype=float),
                               full_fft.iloc[:, 1:].to_numpy(dtype=float), atol=1e-8, rtol=0)


@pytest.mark.parametrize("extension, montage, recorded_fcz", [
    (".vhdr", ACTICAP_GACS_128, False),
    (".bvrh", ACTICAP_GACS_64, True),
])
def test_acticap_distinguishes_scalp_auxiliary_and_separate_reference(tmp_path, extension, montage, recorded_fcz):
    template = make_acticap_montage(montage, recorded_fcz=recorded_fcz)
    scalp = list(reversed(template.ch_names))
    external_ref = "Iz" if recorded_fcz else "FCz"
    path, events = _recording(tmp_path, extension, ["Blink", external_ref, *scalp], seconds=3)
    settings = _settings(path, preload_in_memory=False)
    settings.update(electrode_montage=montage, channel_types={"Blink": "eog"}, initial_reference="channels",
                    initial_reference_channels=[external_ref], drop_reference_channels=True)
    with open_preflight_eeg_file(SimpleNamespace(log=lambda _: None), str(path), acquisition_settings=settings) as raw:
        geometry = validate_raw_eeg_geometry(raw, require_coordinates=True)
        assert raw.get_channel_types(picks=["Blink", external_ref, "Status"]) == ["eog", "eeg", "stim"]
        assert geometry["reference_only_channels"] == [external_ref]
        assert geometry["retained_scalp_channels"] == scalp
        assert set(geometry["channel_coordinates_m"]) == set(scalp)
        np.testing.assert_array_equal(_find_preflight_events(raw, stim_channel="Status")[0], events)


@pytest.mark.parametrize("extension, montage, replacement, message", [
    (".vhdr", ACTICAP_GACS_64, "Sensor1", r"Missing electrodes.*Fp1.*Unexpected EEG channels.*Sensor1"),
    (".bvrh", ACTICAP_GACS_128, None, r"Missing electrodes.*Fp1"),
    (".bvrh", ACTICAP_GACS_64, "FCz", r"unambiguous Iz or FCz"),
])
def test_acticap_rejects_incomplete_or_ambiguous_header(tmp_path, extension, montage, replacement, message):
    channels = make_acticap_montage(montage).ch_names.copy()
    channels.remove("Fp1")
    if replacement is not None:
        channels.append(replacement)
    path, _ = _recording(tmp_path, extension, channels, seconds=1)
    settings = _settings(path, preload_in_memory=False)
    settings["electrode_montage"] = montage
    with pytest.raises(ValueError, match=message), open_preflight_eeg_file(
        SimpleNamespace(log=lambda _: None), str(path), acquisition_settings=settings,
    ):
        pass


@pytest.mark.parametrize("extension", [".vhdr", ".bvrh"])
@pytest.mark.parametrize("change_companion", [False, True])
def test_threaded_prefetch_owns_memmap_and_rechecks_all_companions(tmp_path, extension, change_companion):
    path, events = _recording(tmp_path, extension)
    settings = _settings(path, preload_in_memory=False)
    session = QcSourcePrefetch(tmp_path, [SimpleNamespace(path=path, subject_id="P01")], settings)
    with ThreadPoolExecutor(max_workers=1) as workers:
        workers.submit(session.run).result(timeout=30)
        staged = list((tmp_path / ".fpvs_processing").rglob("*_raw.dat"))
        assert len(staged) == 1
        if change_companion:
            companion = path.with_suffix(".eeg" if extension == ".vhdr" else ".bvrd")
            with companion.open("r+b") as handle:
                handle.write(np.array([12.5], dtype="<f4").tobytes())
        raw = workers.submit(session.take, path, settings=settings).result(timeout=30)
        if change_companion:
            assert raw is None
        else:
            assert isinstance(raw._data, np.memmap)
            assert session.source_content_identity_for(raw)["sha256"]
            np.testing.assert_array_equal(raw._fpvs_brain_products_events, events)
            workers.submit(session.release, raw).result(timeout=30)
        workers.submit(session.close).result(timeout=30)
    assert not any(item.exists() for item in staged)


@pytest.mark.parametrize("extension", [".vhdr", ".bvrh"])
def test_real_preprocessing_qc_scanner_preserves_brain_products_marker_plan(tmp_path, extension):
    path, events = _recording(tmp_path, extension)
    settings = _settings(path, preload_in_memory=False)
    settings["frequency_protocol"] = FrequencyProtocol.from_recurrence(
        8, 4, expected_analyzed_oddball_cycles=128,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    result = scan_preprocessing_qc(
        [RawFileInfo(path, "P01", "control")], settings,
        max_workers=1, project_root=tmp_path, event_map={"Faces": 21},
    )
    assert not result.cancelled
    assert len(result.results) == 1
    item = result.results[0]
    assert not item.load_error, item
    assert item.participant_id == "P01"
    assert item.condition_qc["event_plan"]["event_count"] == len(events)
    assert item.condition_qc["event_plan"]["approved_occurrences"]


def test_reviewed_ica_neighbor_repair_and_iir_preserve_brainvision_marker_grid(tmp_path):
    from Main_App.io.acquisition_metadata import resolve_recording_contract
    from Main_App.processing.ica_review_store import available_reviews
    from Main_App.processing.ica_settings import ICA_KEY, normalize_ica_settings
    from Main_App.processing.interpolation_methods import MANUAL_INTERPOLATION_KEY, electrode_positions, selection_receipt, source_revision
    from Main_App.processing.pipeline_plan import default_pipeline_config
    import mne

    root = tmp_path / "project"
    root.mkdir()
    path, expected_events = _recording(root, ".vhdr")
    settings = _settings(path, preload_in_memory=True)
    settings.update(electrode_montage="standard_1020", processing_pipeline=default_pipeline_config())
    settings["processing_pipeline"]["methods"].update(
        interpolation="three_neighbor_mean_eeg_v1", temporal_filter="butterworth_order4_zero_phase_v1")
    settings[ICA_KEY] = {"method": "infomax", "max_iter": 8}
    options = normalize_ica_settings(settings[ICA_KEY])
    options.pop("reviews")
    protocol = FrequencyProtocol.from_recurrence(8, 4, expected_analyzed_oddball_cycles=128,
                                                expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL)
    with open_preflight_eeg_file(SimpleNamespace(log=lambda _: None), str(path), acquisition_settings=settings) as raw:
        events, _ = _find_preflight_events(raw, stim_channel="Status")
        np.testing.assert_array_equal(events, expected_events)
        plan = plan_preflight_qc_events(events=events, event_map={"Faces": 21}, sfreq=SFREQ,
                                        n_times=raw.n_times, frequency_protocol=protocol)
        positions = electrode_positions(raw, resolve_recording_contract(settings))
    receipt = selection_receipt(["O2"], positions, source_revision(path))
    settings[MANUAL_INTERPOLATION_KEY] = {"P01": receipt, "Other": {**receipt, "channels": ["Fz"]}}
    settings.update(frequency_protocol=protocol, _fpvs_preflight_event_plans_by_file={str(path.resolve()): plan.to_payload()})
    original_sources = {p: p.read_bytes() for p in (path, path.with_suffix(".eeg"), path.with_suffix(".vmrk"))}
    def run():
        return _run_full_pipeline_for_file(path, settings, {"Faces": 21}, root, root)
    pending = run()
    assert pending["status"] != "ok" and "Review ICA components" in str(pending), pending
    (_, index), = available_reviews(root, options)
    assert index["channels"] == ["Fz", "Cz", "Pz", "O1"]
    assert not list(root.rglob("*.fpvs"))
    review = {"fit_id": index["fit_id"], "exclude": [0]}
    settings[ICA_KEY]["reviews"] = {"P01": review, "Other": {"fit_id": "1" * 64, "exclude": []}}
    spectra = []
    for expected_cache in ("stored", "hit"):
        result = run()
        assert result["status"] == "ok", result
        assert result["preproc_cache_status"] == expected_cache
        assert result["source_derivative_status"] == "complete", result
        bundle, = root.rglob("*.fpvs")
        frame = read_spectral_sheet(bundle, sheet_name=SPECTRAL_SHEET_NAMES[0])
        assert list(frame.iloc[:, 0]) == CHANNELS
        spectra.append(frame.iloc[:, 1:].to_numpy(dtype=float))
        assert np.isfinite(spectra[-1]).all()
        cache, = (root / ".fpvs_cache").rglob("*raw.fif")
        with mne.io.read_raw_fif(cache, preload=False, verbose=False) as cached:
            # Read the independently persisted status samples, including the condition at sample zero.
            replay = mne.find_events(cached, stim_channel="Status", shortest_event=1,
                                     initial_event=True, consecutive=True, verbose=False)
            expected = expected_events.copy()
            expected[:, 0] //= 2
            np.testing.assert_array_equal(replay, expected)
        source_root = root / "6 - Source Localization" / "Source-Ready Time Domain v1"
        sidecar, = [json.loads(item.read_text(encoding="utf-8")) for item in source_root.rglob("*.json")
                    if "manifests" not in item.parts]
        assert sidecar["source_signature"]["recording_sources"] == companion_identity(path)["recording_sources"]
        metadata = sidecar["processing"]["provenance"]
        for provenance in (metadata, frame.attrs["spectral_metadata"], result["export_receipts"][0]):
            assert provenance["processing_pipeline"]["methods"] == settings["processing_pipeline"]["methods"]
            assert provenance[MANUAL_INTERPOLATION_KEY] == {"P01": receipt}
            assert provenance[ICA_KEY]["reviews"] == {"P01": review}
    np.testing.assert_array_equal(*spectra)
    assert all(p.read_bytes() == content for p, content in original_sources.items())
    # A companion can be overwritten without changing the header, size or mtime.
    import os

    signal = path.with_suffix(".eeg")
    stamp = signal.stat()
    with signal.open("r+b") as stream:
        first_byte = stream.read(1)[0]
        stream.seek(0)
        stream.write(bytes([first_byte ^ 1]))
    os.utime(signal, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    published = bundle.read_bytes()
    stale = run()
    assert stale["status"] != "ok" and "Review manual interpolation" in str(stale), stale
    assert bundle.read_bytes() == published
