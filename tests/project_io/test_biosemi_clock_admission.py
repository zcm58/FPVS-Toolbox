"""Check native time evidence before BioSemi imports can flatten the samples."""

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


def test_inverted_physical_range_keeps_negative_gain(tmp_path):
    from Main_App.io.bids_import import prepare_bids_recording, read_bids_recording

    source = write_bdf(tmp_path / "negative.bdf", record_onsets=("0",),
                       physical_ranges={"Fz": (100, -100)}, digital_ranges={"Fz": (-100, 100)},
                       signal_values={"Fz": [[9] * 250]})
    recording = prepare_bids_recording(source, project_root=tmp_path)
    with read_bids_recording(recording) as raw:
        assert raw.get_data(picks=["Fz"])[0, 0] == pytest.approx(-9e-6)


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
