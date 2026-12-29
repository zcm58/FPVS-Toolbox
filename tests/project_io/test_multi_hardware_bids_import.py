"""Mobile source preservation, event authority and invalid-source admission."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from Main_App.io.bids_import import prepare_bids_recording, read_bids_recording
from Main_App.io.brain_products import close_brain_products_raw
from Main_App.io.hardware_loader import open_profiled_bdf_raw
from Main_App.io.pipeline_events import canonical_recording_events
from tests.project_io.test_unicorn_raw import _fixture, _settings


@pytest.mark.parametrize("platform", ["brain_products", "unicorn", "biosemi_active_three"])
def test_public_preview_and_processing_agree_on_recording_and_channels(tmp_path, platform):
    from Main_App.io.load_utils import load_eeg_file, open_preflight_eeg_file
    from tests.bdf_factory import write_bdf
    from tests.test_brain_products_reader import _write_bvcdf

    settings = dict(project_root=str(tmp_path), hardware_platform=platform,
                    hardware_confirmed=True, electrode_montage="recorded")
    if platform == "brain_products":
        source, _ = _write_bvcdf(tmp_path)
    elif platform == "unicorn":
        source = _fixture(tmp_path / "input.bdf")
        settings = _project_settings(tmp_path)
    else:
        source = write_bdf(tmp_path / "input.bdf", variant="BDF", eeg_names=("Fz", "Cz", "EXG1"))
        settings["channel_types"] = {"EXG1": "eog"}

    host = SimpleNamespace(log=lambda *_args: None)
    full = load_eeg_file(host, str(source), acquisition_settings=settings, preload_in_memory=True, raise_on_error=True)
    try:
        with open_preflight_eeg_file(host, str(source), acquisition_settings=settings) as preview:
            assert full.preload and not preview.preload
            assert full.ch_names == preview.ch_names
            assert full.get_channel_types() == preview.get_channel_types()
            assert full._fpvs_recording_contract == preview._fpvs_recording_contract
            np.testing.assert_array_equal(full.get_data(), preview.get_data())
            np.testing.assert_array_equal(canonical_recording_events(full), canonical_recording_events(preview))
    finally:
        close_brain_products_raw(full)


@pytest.mark.parametrize("format_name", ["bvcdf", "bvrf"])
def test_brain_products_unit_alias_cannot_change_voltage_on_import_or_reuse(tmp_path, format_name):
    from tests.test_brain_products_reader import _write_bvcdf, _write_bvrf

    if format_name == "bvcdf":
        source, _ = _write_bvcdf(tmp_path)
        text = source.read_text(encoding="utf-8")
        source.write_text(text.replace("Ch1=Fz,,0.5,µV", "Ch1=Fz,,0.5,μV"), encoding="utf-8")
    else:
        source, _ = _write_bvrf(tmp_path)
        header = json.loads(source.read_text(encoding="utf-8"))
        header["EEGModality"]["Channels"][0].update(Type="AUX", Unit="μv")
        source.write_text(json.dumps(header), encoding="utf-8")
    settings = dict(hardware_platform="brain_products", hardware_confirmed=True,
                    electrode_montage="recorded", channel_types={"Fz": "eeg"})
    with pytest.raises(ValueError, match="voltage calibration"):
        prepare_bids_recording(source, project_root=tmp_path, settings=settings)

    # A legacy import could already contain the invalid electrical role.
    settings["channel_types"] = {"Fz": "misc"}
    descriptor = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    manifest = json.loads(descriptor.manifest_path.read_text(encoding="utf-8"))
    manifest["recording"]["channel_types"][0] = "eeg"
    descriptor.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="voltage calibration"):
        read_bids_recording(descriptor)


def _project_settings(root, *, annotations=False):
    settings = _settings(annotations=annotations)
    settings.update(project_root=str(root), hardware_platform="unicorn",
                    hardware_confirmed=True, electrode_montage="unicorn8",
                    electrode_mapping_profile="unicorn_factory_v1",
                    downsample_rate=250, stim_channel="Status")
    if annotations:
        settings["recording_event_policy"] = {
            "authority": "annotations", "numeric_annotations": True,
        }
    return settings


@pytest.mark.parametrize("preload", [False, True, "disk"])
@pytest.mark.parametrize("annotations", [False, True])
def test_mobile_bids_units_source_bytes_events_and_preload(tmp_path, preload, annotations):
    options = {"variant": "BDF+C", "status": False,
               "record_onsets": ("0.125",),
               "annotations": ([b"+0.129\x1455\x14\x00", b"+0.133\x1455\x14\x00"],)} if annotations else {}
    source = _fixture(tmp_path / "input.bdf", **options)
    original = source.read_bytes()
    settings = _project_settings(tmp_path, annotations=annotations)
    descriptor = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    manifest = json.loads(descriptor.manifest_path.read_text(encoding="utf-8"))
    assert (descriptor.dataset_root / "sourcedata" / manifest["subject"] / source.name).read_bytes() == original
    normalized = descriptor.header_path.read_bytes()
    header_size = int(original[184:192])
    assert normalized[header_size:] == original[header_size:]
    assert normalized != original  # Only reviewed ?V dimensions are corrected.
    assert source.read_bytes() == original
    assert prepare_bids_recording(source, project_root=tmp_path, settings=settings).reused
    mode = str(tmp_path / "samples.dat") if preload == "disk" else preload
    raw = open_profiled_bdf_raw(SimpleNamespace(), source, settings=settings, preload=mode)
    try:
        expected = [[1, 0, 55], [2, 0, 55]] if annotations else [[1, 0, 55], [2, 0, 55], [3, 0, 1], [4, 0, 255]]
        np.testing.assert_array_equal(canonical_recording_events(raw), expected)
        assert raw.ch_names[:8] == ["Fz", "C3", "Cz", "C4", "Pz", "PO7", "Oz", "PO8"]
        assert raw.get_channel_types() == ["eeg"] * 8 + ["misc"] * 3 + ["stim"]
        assert raw.info["sfreq"] == 250
        np.testing.assert_allclose(raw.get_data(picks=["Fz"])[0, [0, 6]], [-.75, .75], rtol=0, atol=1e-15)
        assert raw.preload is (preload is not False)
        if preload == "disk":
            assert isinstance(raw._data, np.memmap)
    finally:
        close_brain_products_raw(raw)
    if preload == "disk":
        Path(mode).unlink()
    assert source.read_bytes() == original


@pytest.mark.parametrize("channel,values,match", [
    ("VALID", [1] * 249 + [0], "VALID"),
    ("CNT", list(range(249)) + [250], "counter"),
    ("CNT", list(range(249)) + [248], "counter"),
])
def test_mobile_bids_rejects_observed_invalid_telemetry(tmp_path, channel, values, match):
    data = {"CNT": [list(range(250))], "VALID": [[1] * 250], "DT": [[4] * 250], channel: [values]}
    source = _fixture(tmp_path / "input.bdf", signal_values=data)
    with pytest.raises(ValueError, match=match):
        prepare_bids_recording(source, project_root=tmp_path, settings=_project_settings(tmp_path))
    assert not list((tmp_path / ".fpvs_cache" / "bids-import").glob("*/import.json"))


@pytest.mark.parametrize("minimum,unit", [(0, ""), (-8388608, ""), (0, "-")])
@pytest.mark.parametrize("difference", [0, 1, 8388607])
def test_mobile_checks_calibrated_valid_flag_without_rounding(tmp_path, minimum, unit, difference):
    data = {"CNT": [list(range(250))], "VALID": [[8388607] * 249 + [8388607 - difference]],
            "DT": [[4] * 250], "Status": [[55, 55] + [0] * 248]}
    source = _fixture(tmp_path / "input.bdf", unit="uV", signal_values=data,
                      signal_units={"CNT": "", "VALID": unit, "DT": ""},
                      physical_ranges={"VALID": (0, 1)}, digital_ranges={"VALID": (minimum, 8388607)})
    settings = _project_settings(tmp_path)
    if difference:
        with pytest.raises(ValueError, match="VALID"):
            prepare_bids_recording(source, project_root=tmp_path, settings=settings)
        assert not list((tmp_path / ".fpvs_cache" / "bids-import").glob("*/import.json"))
        return
    first = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    cached = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    assert cached.reused and first.manifest_path == cached.manifest_path
    with read_bids_recording(cached) as raw:
        assert raw._fpvs_mobile_import["telemetry"]["valid"]["status"] == "binary_flag_checked"
        assert canonical_recording_events(raw).tolist() == [[0, 0, 55], [1, 0, 55]]


def test_legacy_mobile_import_cannot_skip_valid_review(tmp_path):
    source = _fixture(tmp_path / "input.bdf")
    settings = _project_settings(tmp_path)
    first = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    receipt = json.loads(first.manifest_path.read_bytes())
    receipt["recording"]["mobile_import"]["telemetry_policy"] = "old_policy"
    first.manifest_path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="telemetry"):
        read_bids_recording(first)
    fresh = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    assert not fresh.reused and fresh.manifest_path != first.manifest_path


def test_mobile_cache_requires_preserved_source_even_if_file_and_receipt_row_are_missing(tmp_path):
    source = _fixture(tmp_path / "input.bdf")
    settings = _project_settings(tmp_path)
    prepared = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    receipt = json.loads(prepared.manifest_path.read_bytes())
    retained = prepared.dataset_root / "sourcedata" / receipt["subject"] / source.name
    retained.unlink()
    receipt["outputs"] = [row for row in receipt["outputs"] if "/sourcedata/" not in row["path"]]
    prepared.manifest_path.write_text(json.dumps(receipt), encoding="utf-8")
    repaired = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    assert not repaired.reused
    assert (repaired.dataset_root / "sourcedata" / receipt["subject"] / source.name).read_bytes() == source.read_bytes()


def test_mobile_bids_normalizes_uppercase_status(tmp_path):
    source = _fixture(tmp_path / "input.bdf", unit="uV")
    data = bytearray(source.read_bytes())
    index = data.index(b"Status          ")
    data[index:index + 16] = b"STATUS          "
    source.write_bytes(data)
    descriptor = prepare_bids_recording(source, project_root=tmp_path, settings=_project_settings(tmp_path))
    raw = read_bids_recording(descriptor)
    try:
        assert "Status" in raw.ch_names and "STATUS" not in raw.ch_names
        np.testing.assert_array_equal(canonical_recording_events(raw)[:, 2], [55, 55, 1, 255])
    finally:
        close_brain_products_raw(raw)


def test_mobile_bids_cache_key_includes_explicit_event_policy(tmp_path):
    source = _fixture(tmp_path / "input.bdf")
    settings = _project_settings(tmp_path)
    first = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    settings["recording_event_policy"] = {"authority": "status", "numeric_annotations": False}
    second = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    assert second.manifest_path != first.manifest_path


@pytest.mark.parametrize("onset", ["+0.1", "+2"])
def test_mobile_bids_rejects_native_acquisition_skip_before_reader_clipping(tmp_path, onset):
    from Main_App.io.bdf_format import inspect_bdf_format

    tal = f"{onset}\x150.1\x14  Bad_Acq_Skip lost data\x14\x00".encode()
    source = _fixture(tmp_path / "skip.bdf", variant="BDF+C", annotations=((tal,),))
    evidence = inspect_bdf_format(source)
    assert any(entry.text == "  Bad_Acq_Skip lost data" for entry in evidence.annotations)
    assert any("BAD_ACQ_SKIP" in detail for detail in evidence.processing_blockers)
    with pytest.raises(ValueError, match="BAD_ACQ_SKIP"):
        prepare_bids_recording(source, project_root=tmp_path, settings=_project_settings(tmp_path))


def test_mobile_bids_rejects_discontinuous_storage(tmp_path):
    source = _fixture(tmp_path / "input.bdf", variant="BDF+D")
    with pytest.raises(ValueError, match="discontinuous|BDF.D"):
        prepare_bids_recording(source, project_root=tmp_path, settings=_project_settings(tmp_path))


def test_mobile_bids_retains_quantized_counter_without_false_loss_claim(tmp_path):
    source = _fixture(tmp_path / "input.bdf", unit="uV", physical_ranges={"CNT": (0, 16000000)})
    descriptor = prepare_bids_recording(source, project_root=tmp_path, settings=_project_settings(tmp_path))
    raw = read_bids_recording(descriptor)
    try:
        values = raw.get_data(picks=["CNT"])[0]
        assert np.any(values != np.floor(values))
        assert raw._fpvs_mobile_import["telemetry"]["cnt"]["status"] == "calibration_semantics_unverified"
        assert raw._fpvs_mobile_import["telemetry"]["valid"]["status"] == "identity_counts_checked"
    finally:
        close_brain_products_raw(raw)


def test_mobile_bids_preserves_documented_motion_and_battery_as_auxiliary(tmp_path):
    from tests.project_io.test_unicorn_raw import EEG
    auxiliary = ("CNT", "VALID", "DT", "BAT", "ACC X", "ACC Y", "ACC Z", "GYR X", "GYR Y", "GYR Z")
    values = {name: [[2] * 250] for name in auxiliary}
    values.update(CNT=[list(range(250))], VALID=[[1] * 250])
    source = _fixture(tmp_path / "input.bdf", unit="uV", eeg_names=(*EEG, *auxiliary),
                      signal_units={name: "" for name in auxiliary}, signal_values=values)
    descriptor = prepare_bids_recording(source, project_root=tmp_path, settings=_project_settings(tmp_path))
    raw = read_bids_recording(descriptor)
    try:
        assert raw.get_channel_types(picks=list(auxiliary)) == ["misc"] * len(auxiliary)
        np.testing.assert_array_equal(raw.get_data(picks=["ACC X", "BAT"]), np.full((2, 250), 2))
    finally:
        close_brain_products_raw(raw)


def test_active_three_auxiliary_reference_keeps_voltage_calibration(tmp_path):
    from tests.bdf_factory import write_bdf
    from Main_App.processing.reference import apply_recorded_reference
    source = write_bdf(
        tmp_path / "input.bdf", variant="BDF", record_onsets=("0",), samples_per_record=256,
        eeg_names=("Fz", "Cz", "EXG3", "AUX1"), signal_units={"AUX1": ""},
        signal_values={name: [[value] * 256] for name, value in
                       (("Fz", 10), ("Cz", 20), ("EXG3", 4), ("AUX1", 100))},
    )
    settings = dict(project_root=str(tmp_path), hardware_platform="biosemi_active_three",
                    hardware_confirmed=True, electrode_montage="recorded",
                    initial_reference="channels", initial_reference_channels=["EXG3"],
                    drop_reference_channels=True, channel_types={"AUX1": "misc"})
    raw = open_profiled_bdf_raw(SimpleNamespace(), source, settings=settings, preload=True)
    try:
        np.testing.assert_allclose(raw.get_data(picks=["Fz", "Cz", "EXG3"])[:, 0], [10e-6, 20e-6, 4e-6], rtol=0, atol=1e-20)
        apply_recorded_reference(raw, settings, raw._fpvs_recording_contract)
        np.testing.assert_allclose(raw.get_data(picks=["Fz", "Cz"])[:, 0], [6e-6, 16e-6], rtol=0, atol=1e-20)
        assert "EXG3" not in raw.ch_names
        np.testing.assert_array_equal(raw.get_data(picks=["AUX1"]), np.full((1, 256), 100))
    finally:
        close_brain_products_raw(raw)


def test_mobile_bdf_legacy_receipt_rechecks_original_and_derivative(tmp_path, monkeypatch):
    from Main_App.io import bids_import

    source = _fixture(tmp_path / "old.bdf")
    settings = _project_settings(tmp_path)
    descriptor = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    manifest = json.loads(descriptor.manifest_path.read_text(encoding="utf-8"))
    assert manifest.pop("native_clock_checked") is True
    descriptor.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    checked = []

    def fail_clock(path, _size):
        checked.append(path)
        raise ValueError("invalid native mobile clock")

    monkeypatch.setattr(bids_import, "validate_bdf_record_extent", fail_clock)
    with pytest.raises(ValueError, match="invalid native mobile clock"):
        prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    with pytest.raises(ValueError, match="invalid native mobile clock"):
        bids_import.read_bids_recording(descriptor)
    assert checked == [source, descriptor.header_path]
