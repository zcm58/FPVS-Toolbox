"""Check native time evidence before BioSemi imports can flatten the samples."""

import csv
import json

import pytest

from Main_App.io.bdf_format import BdfFormatError, validate_bdf_record_extent
from tests.bdf_factory import write_bdf


@pytest.mark.parametrize("variant,onsets", [
    ("BDF+C", ("0", "1.00390625")),
    ("BDF+C", ("1", "2")),
    ("BDF+C", ("0", "0.5")),
    ("BDF+C", ("0", "ABC")),
    ("BDF+D", ("0", "1")),
    ("BDF+D", ("0", "3")),
])
def test_import_rejects_discontinuity_before_the_reader(tmp_path, variant, onsets):
    path = write_bdf(tmp_path / "clock.bdf", variant=variant, record_onsets=onsets)
    with pytest.raises(BdfFormatError):
        validate_bdf_record_extent(path, path.stat().st_size)


@pytest.mark.parametrize("description", ["BAD_ACQ_SKIP", "bad_acq_skip lost data"])
@pytest.mark.parametrize("onset", ["+0", "+0.125", "+1"])
def test_aligned_and_unaligned_skips_are_not_continuous_samples(tmp_path, onset, description):
    entry = f"{onset}\x150.5\x14{description}\x14\x00".encode()
    path = write_bdf(tmp_path / "skip.bdf", annotations=((entry,),))
    with pytest.raises(BdfFormatError, match="BAD_ACQ_SKIP"):
        validate_bdf_record_extent(path, path.stat().st_size)


@pytest.mark.parametrize("change", ["wrong_marker", "unlabelled", "missing_clock"])
def test_malformed_clock_is_not_silently_accepted(tmp_path, change):
    path = write_bdf(tmp_path / "clock.bdf", variant="BDF" if change == "wrong_marker" else "BDF+C")
    payload = bytearray(path.read_bytes())
    if change == "missing_clock":
        payload = payload.replace(b"+1\x14\x14\x00", bytes(5))
    else:
        payload[192:197] = b"24BIT" if change == "unlabelled" else b"BDF+C"
    path.write_bytes(payload)
    with pytest.raises(BdfFormatError):
        validate_bdf_record_extent(path, len(payload))


@pytest.mark.parametrize("variant", ["BDF", "BDF+C"])
def test_fractional_origin_generic_bad_and_classic_are_supported(tmp_path, variant):
    path = write_bdf(tmp_path / "good.bdf", variant=variant, record_onsets=("0.125", "1.125"),
                     annotations=((b"+0.5\x150.1\x14BAD movement\x14\x00",),))
    validate_bdf_record_extent(path, path.stat().st_size)


@pytest.mark.parametrize("duration", ["0", "-1", "1e-999", "1e999", "NaN"])
def test_classic_bdf_cannot_assume_a_one_second_record(tmp_path, duration):
    source = write_bdf(tmp_path / "clock.bdf", variant="BDF", record_duration=duration)
    with pytest.raises(BdfFormatError, match="duration"):
        validate_bdf_record_extent(source, source.stat().st_size)


@pytest.mark.parametrize("channel", [0, 2])
@pytest.mark.parametrize("variant", ["BDF", "BDF+C"])
def test_uniform_eeg_and_status_grid_excluding_annotation_bytes(tmp_path, variant, channel):
    source = write_bdf(tmp_path / "mixed.bdf", variant=variant, eeg_names=("Fz", "Pz"), record_onsets=("0",))
    payload = bytearray(source.read_bytes())
    count = int(payload[252:256])
    field = 256 + 216 * count + 8 * channel
    payload[field:field + 8] = b"500     "
    start = int(payload[184:192]) + 3 * 250 * channel
    payload[start:start] = bytes(3 * 250)
    source.write_bytes(payload)
    with pytest.raises(BdfFormatError, match="native sample grid"):
        validate_bdf_record_extent(source, len(payload))


@pytest.mark.parametrize("physical,digital", [
    ((100, 100), (-100, 100)), (("nan", 100), (-100, 100)),
    (("-1e308", "1e308"), (-100, 100)), ((0, "1e-9999"), (-100, 100)),
    ((-100, 100), (100, 100)), ((-100, 100), (100, -100)),
    ((-100, 100), (-8388609, 8388607)), ((-100, 100), (-8388608, 8388608)),
])
def test_native_calibration_must_be_representable(tmp_path, physical, digital):
    source = write_bdf(tmp_path / "bad.bdf", eeg_names=("Fz", "Oz"), variant="BDF",
                       physical_ranges={"Oz": physical}, digital_ranges={"Oz": digital})
    with pytest.raises(BdfFormatError, match="physical|calibration|range"):
        validate_bdf_record_extent(source, source.stat().st_size)


@pytest.mark.parametrize("platform", ["biosemi", "biosemi_active_three"])
def test_bids_keeps_integer_clock_through_import_reuse_and_reopen(tmp_path, platform):
    from Main_App.io.bids_import import prepare_bids_recording, read_bids_recording

    source = write_bdf(tmp_path / "clock.bdf", samples_per_record=42, record_duration="0.07",
                       record_onsets=("0", "0.07"), signal_values={"Status": [[0] * 42, [55] + [0] * 41]})
    settings = {"hardware_platform": platform, "hardware_confirmed": True}
    first = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    sidecar, = first.header_path.parent.glob("*_eeg.json")
    assert json.loads(sidecar.read_bytes())["SamplingFrequency"] == 600
    table, = first.header_path.parent.glob("*_events.tsv")
    with table.open(encoding="utf-8", newline="") as stream:
        row, = csv.DictReader(stream, delimiter="\t")
        assert (int(row["sample"]), float(row["onset"])) == (42, 0.07)
    cached = prepare_bids_recording(source, project_root=tmp_path, settings=settings)
    assert cached.reused
    with read_bids_recording(cached) as raw:
        assert (raw.info["sfreq"], raw.info["lowpass"], raw.n_times) == (600, 300, 84)

    receipt = json.loads(first.manifest_path.read_bytes())
    for bad_rate in ("600", None, 42 / 0.07):
        receipt["recording"]["sfreq"] = bad_rate
        first.manifest_path.write_text(json.dumps(receipt), encoding="utf-8")
        with pytest.raises(ValueError, match="Reimport"):
            read_bids_recording(first)
    assert not prepare_bids_recording(source, project_root=tmp_path, settings=settings).reused


def test_inverted_physical_range_keeps_negative_gain(tmp_path):
    from Main_App.io.bids_import import prepare_bids_recording, read_bids_recording

    source = write_bdf(tmp_path / "negative.bdf", record_onsets=("0",),
                       physical_ranges={"Fz": (100, -100)}, digital_ranges={"Fz": (-100, 100)},
                       signal_values={"Fz": [[9] * 250]})
    recording = prepare_bids_recording(source, project_root=tmp_path)
    with read_bids_recording(recording) as raw:
        assert raw.get_data(picks=["Fz"])[0, 0] == pytest.approx(-9e-6)


def test_epoch_flag_cannot_split_a_held_code_in_bids_or_invalidate_raw_bytes(tmp_path):
    from Main_App.io.bids_import import prepare_bids_recording, read_bids_recording

    status = [65536, 65591, 55, 0, 65535]
    source = write_bdf(tmp_path / "start.bdf", variant="BDF", record_onsets=("0",), samples_per_record=5,
                       signal_values={"Status": [status]})
    prepared = prepare_bids_recording(source, project_root=tmp_path)
    assert prepared.header_path.read_bytes() == source.read_bytes()
    table, = prepared.header_path.parent.glob("*_events.tsv")
    with table.open(encoding="utf-8", newline="") as stream:
        entries = [(int(row["sample"]), int(row["value"])) for row in csv.DictReader(stream, delimiter="\t")]
    assert entries == [(1, 55), (4, 65535)]
    reused = prepare_bids_recording(source, project_root=tmp_path)
    assert reused.reused
    with read_bids_recording(reused) as raw:
        assert raw.get_data(picks=["Status"])[0].tolist() == status
    receipt = json.loads(prepared.manifest_path.read_bytes())
    assert receipt["recording"].pop("biosemi_epoch_samples") == 2
    prepared.manifest_path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="Reimport"):
        read_bids_recording(prepared)
    assert not prepare_bids_recording(source, project_root=tmp_path).reused


@pytest.mark.parametrize("variant", ["BDF", "BDF+C"])
def test_start_epoch_after_pause_is_not_continuous(tmp_path, variant):
    from Main_App.io.bids_import import prepare_bids_recording

    values = [[65536, 0, 55, 0], [65591, 65536, 0, 0]]
    source = write_bdf(tmp_path / "pause.bdf", variant=variant, samples_per_record=4,
                       signal_values={"Status": values})
    with pytest.raises(BdfFormatError, match="epoch"):
        prepare_bids_recording(source, project_root=tmp_path)


@pytest.mark.parametrize("missing,params,error", [
    ("native_clock_checked", {"record_onsets": ("0", "3")}, "not contiguous"),
    ("native_ranges_checked", {"digital_ranges": {"Fz": (100, -100)}}, "range"),
])
def test_legacy_receipts_recheck_native_header(tmp_path, monkeypatch, missing, params, error):
    from Main_App.io import bids_import

    source = write_bdf(tmp_path / "legacy.bdf", **params)
    with monkeypatch.context() as legacy:
        legacy.setattr(bids_import, "validate_bdf_record_extent", lambda *args: None)
        prior = bids_import.prepare_bids_recording(source, project_root=tmp_path)
    receipt = json.loads(prior.manifest_path.read_bytes())
    assert receipt["native_extent_checked"]
    receipt.pop(missing, None)
    prior.manifest_path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(BdfFormatError, match=error):
        bids_import.prepare_bids_recording(source, project_root=tmp_path)
    with pytest.raises(BdfFormatError, match=error):
        bids_import.read_bids_recording(prior)
