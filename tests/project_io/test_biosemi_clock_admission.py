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


def test_existing_extent_receipt_does_not_prove_continuity(tmp_path, monkeypatch):
    from Main_App.io import bids_import

    source = write_bdf(tmp_path / "gap.bdf", record_onsets=("0", "3"))
    with monkeypatch.context() as legacy:
        legacy.setattr(bids_import, "validate_bdf_record_extent", lambda *args: None)
        prior = bids_import.prepare_bids_recording(source, project_root=tmp_path)
    receipt = json.loads(prior.manifest_path.read_bytes())
    assert receipt["native_extent_checked"]
    receipt.pop("native_clock_checked")
    prior.manifest_path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(BdfFormatError, match="not contiguous"):
        bids_import.prepare_bids_recording(source, project_root=tmp_path)
    with pytest.raises(BdfFormatError, match="not contiguous"):
        bids_import.read_bids_recording(prior)
