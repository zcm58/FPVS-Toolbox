"""Read-only, sample-exact analysis of independently written acquisition files."""

import hashlib
from math import nextafter

import pytest

from Main_App.io import photodiode_recording as review
from tests.bdf_factory import write_bdf
from tests.test_brain_products_reader import _write_bvcdf, _write_bvrf


pytestmark = [pytest.mark.processing, pytest.mark.project_io]


def _bdf(path):
    return write_bdf(path, variant="BDF", samples_per_record=8, record_onsets=("0", "1"),
                     eeg_names=("Diode",), signal_values={
                         # A rising level and sustained marker straddle a read boundary.
                         "Diode": [[-1, 0, 0, 0, 7, 0, 0, 0], [7, 7, 7, 0, 0, 0, 0, 0]],
                         "Status": [[0, 0, 5, 4, 0, 0, 4, 4], [4, 0, 0, 4, 0, 0, 0, 0]],
                     })


def _run(path, channel="Diode", code=4, **opts):
    args = {"polarity": "rising", "marker_code": code, "low_uv": 1., "high_uv": 6.,
            "min_delay_ms": 0., "max_delay_ms": 250.}
    return review.review_photodiode(path, channel=channel, **(args | opts))


@pytest.mark.parametrize("offset", [-1, 1])
def test_decimal_record_duration_preserves_exact_delay(tmp_path, offset):
    diode = [0] * 100
    diode[50 + offset] = 7
    path = write_bdf(tmp_path / "decimal.bdf", variant="BDF", samples_per_record=100,
                     record_duration="0.3", record_onsets=("0",), eeg_names=("Diode",),
                     signal_values={"Diode": [diode], "Status": [[0] * 50 + [4] + [0] * 49]})
    exact, = _run(path, min_delay_ms=-3., max_delay_ms=3.).matches
    assert exact.latency_ms == 3. * offset
    limit = nextafter(3., 0.)
    outside, = _run(path, min_delay_ms=-limit, max_delay_ms=limit).matches
    assert outside.status == "missing"


def test_bdf_preview_suggests_only_observed_status_words_and_allows_later_codes(tmp_path):
    records = 32
    status = [[0xFF0007, 0, 0, 5]] + [[0xFE0007, 0, 0, 5]] * 29 + [[0, 22, 0, 0]] * 2
    path = write_bdf(tmp_path / "preview.bdf", variant="BDF", eeg_names=("Diode",),
                     samples_per_record=4, record_onsets=tuple(map(str, range(records))),
                     signal_values={"Status": status})
    source = review.inspect_photodiode_source(path, include_marker_codes=True)
    assert source.marker_codes == (5, 7)
    assert review.inspect_photodiode_source(path).marker_codes == ()
    late = _run(path, code=22, expected_source=source)
    assert [m.marker_sample for m in late.matches] == [121, 125]


def test_bdf_matches_source_table_samples_across_read_boundaries(tmp_path, monkeypatch):
    path = _bdf(tmp_path / "native.bdf")
    original = path.read_bytes()
    source = review.inspect_photodiode_source(path)
    assert source.channels == ("Diode",) and source.sfreq == 8 and source.n_samples == 16
    monkeypatch.setattr(review, "_MAX_CHANNEL_VALUES", 8)
    result = _run(path, expected_source=source)
    assert result.minimum_uv == pytest.approx(-1) and result.maximum_uv == pytest.approx(7)
    assert result.edge_count == 2
    assert [(row.marker_sample, row.edge_sample, row.latency_ms, row.status) for row in result.matches] == [
        (3, 4, 125., "matched"), (6, 8, 250., "matched"), (11, None, None, "missing"),
    ]
    assert path.read_bytes() == original and list(tmp_path.iterdir()) == [path]


def test_bdf_reports_high_input_changes_during_a_held_studio_code(tmp_path, monkeypatch):
    import csv
    from openpyxl import load_workbook
    from Main_App.io.photodiode_export import write_photodiode_csv, write_photodiode_workbook

    # The auxiliary bit drops at a block boundary while the low byte stays 55.
    path = write_bdf(tmp_path / "held.bdf", variant="BDF", samples_per_record=8, eeg_names=("Diode",),
                     signal_values={
                         "Diode": [[0] * 8, [8, 8, 0, 0, 0, 8, 0, 0]],
                         "Status": [[0] * 6 + [1079, 1079], [55, 55, 0, 0, 55, 0, 0, 0]],
                     })
    monkeypatch.setattr(review, "_MAX_CHANNEL_VALUES", 16)
    result = _run(path, code=55)
    assert result.held_low_byte == ((8, 1079),)
    assert [(m.marker_sample, m.latency_ms) for m in result.matches] == [(8, 0.), (12, 125.)]
    assert _run(path, code=1079).matches[0].latency_ms == 250.
    write_photodiode_csv(tmp_path / "review.csv", result)
    with (tmp_path / "review.csv").open(encoding="utf-8") as stream:
        assert [r["previous_status_if_low_byte_held"] for r in csv.DictReader(stream)] == ["1079", ""]
    write_photodiode_workbook(tmp_path / "review.xlsx", result)
    book = load_workbook(tmp_path / "review.xlsx", read_only=True)
    try:
        assert "1 marker" in dict(book["Overview"].values)["Check trigger inputs"]
        assert book["Marker details"]["G2"].value == 1079
    finally:
        book.close()


@pytest.mark.parametrize("writer", [_write_bvcdf, _write_bvrf])
def test_brainvision_calibration_and_marker_namespace(tmp_path, writer):
    path, _ = writer(tmp_path)
    snapshot = {p.name: hashlib.sha256(p.read_bytes()).digest() for p in tmp_path.iterdir()}
    source = review.inspect_photodiode_source(path, include_marker_codes=True)
    assert source.marker_codes == (1, 2)
    assert source.channels == ("Fz", "Cz")
    result = _run(path, "Fz", 1, low_uv=.25, high_uv=1.5, max_delay_ms=3, expected_source=source)
    assert result.minimum_uv == 0. and result.maximum_uv == pytest.approx(9.)
    row, = result.matches
    assert (row.marker_sample, row.edge_sample, row.latency_ms) == (0, 2, 2.)
    assert snapshot == {p.name: hashlib.sha256(p.read_bytes()).digest() for p in tmp_path.iterdir()}


def test_refuses_replaced_sources_cancellation_and_absent_codes(tmp_path):
    path = _bdf(tmp_path / "native.bdf")
    source = review.inspect_photodiode_source(path)
    path.rename(path.with_suffix(".tmp"))
    _bdf(path)
    with pytest.raises(ValueError, match="changed"):
        _run(path, expected_source=source)
    with pytest.raises(ValueError, match="not found"):
        _run(path, code=27)
    with pytest.raises(InterruptedError):
        _run(path, should_cancel=lambda: True)
    with pytest.raises(ValueError, match="voltage unit"):
        _run(path, "Status")
    path.unlink()


@pytest.mark.parametrize("duration", ["1e-400", "1e400", "1e-307"])
def test_reject_unrepresentable_record_clock(tmp_path, duration):
    path = write_bdf(tmp_path / "rate.bdf", variant="BDF", record_duration=duration)
    with pytest.raises(ValueError, match="record duration"):
        review.inspect_photodiode_source(path)


def test_truncated_and_discontinuous_sources_refused(tmp_path):
    path = _bdf(tmp_path / "unfinished.bdf")
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError, match="truncated"):
        _run(path)
    plus = write_bdf(tmp_path / "discontinuous.bdf", variant="BDF+D")
    with pytest.raises(ValueError, match=r"BDF\+"):
        review.inspect_photodiode_source(plus)
    path, _ = _write_bvcdf(tmp_path)
    markers = tmp_path / "events.vmrk"
    with markers.open("a", encoding="utf-8") as f:
        f.write("Mk5=New Segment,,4,1,0\n")
    with pytest.raises(ValueError, match="continuous"):
        review.inspect_photodiode_source(path)


@pytest.mark.parametrize("unit", ["", "\u03bcV"])
def test_unit_must_be_explicit_and_supported(tmp_path, unit):
    path, _ = _write_bvcdf(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace("0.5,µV", f"0.5,{unit}"), encoding="utf-8")
    assert review.inspect_photodiode_source(path).channels == ("Cz",)
    invalid = write_bdf(tmp_path / "invalid.bdf", variant="BDF", unit="lux")
    with pytest.raises(ValueError, match="voltage unit"):
        review.inspect_photodiode_source(invalid)


@pytest.mark.parametrize("resolution", ["", "0", "-2", "NaN", "Inf"])
def test_uncalibrated_sensor_cannot_produce_a_review(tmp_path, resolution):
    path, _ = _write_bvcdf(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace("0.5,µV", f"{resolution},µV"), encoding="utf-8")
    with pytest.raises((ValueError, RuntimeError)):
        _run(path, "Fz", 1)


def test_review_refuses_mid_scan_change_and_releases_reader(tmp_path, monkeypatch):
    path = _bdf(tmp_path / "native.bdf")
    monkeypatch.setattr(review, "_MAX_CHANNEL_VALUES", 8)
    calls = 0

    def changed():
        nonlocal calls
        calls += 1
        if calls == 3:
            import os
            info = path.stat()
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
        return False

    with pytest.raises(OSError, match="changed"):
        _run(path, should_cancel=changed)
    path.unlink()
