"""Check native sensor calibration against independently encoded physical values."""
import json

import pytest

from Main_App.io.photodiode_recording import inspect_photodiode_source, review_photodiode
from tests.bdf_factory import write_bdf
from tests.test_brain_products_reader import _write_bvcdf, _write_bvrf


pytestmark = [pytest.mark.processing, pytest.mark.project_io]


@pytest.mark.parametrize("pause", [False, True])
def test_status_inputs_and_epoch_continuity_across_read_blocks(tmp_path, monkeypatch, pause):
    from Main_App.io import photodiode_recording

    monkeypatch.setattr(photodiode_recording, "_MAX_CHANNEL_VALUES", 4)
    status = [65536, 65591, 65591, 55, 65536 if pause else 0, 0, 65535, 0]
    path = write_bdf(
        tmp_path / "epoch.bdf", variant="BDF", eeg_names=("PD",), record_onsets=("0",),
        samples_per_record=8, record_duration=".008",
        signal_values={"PD": [[0, 0, 0, 0, 10, 10, 10, 10]], "Status": [status]},
    )
    settings = dict(channel="PD", low_uv=1, high_uv=9, polarity="rising", min_delay_ms=0, max_delay_ms=4)
    assert inspect_photodiode_source(path, include_marker_codes=True).marker_codes == (55, 65535)
    with pytest.raises(ValueError, match="65535"):
        review_photodiode(path, marker_code=65591, **settings)
    if pause:
        with pytest.raises(ValueError, match="epoch"):
            review_photodiode(path, marker_code=55, **settings)
    else:
        match, = review_photodiode(path, marker_code=55, **settings).matches
        assert (match.marker_sample, match.edge_sample, match.latency_ms) == (1, 4, 3)


@pytest.mark.parametrize(("unit", "physical"), [
    ("V", (0.00001, 0.00011)), ("mV", (0.01, 0.11)), ("uV", (10, 110)),
])
@pytest.mark.parametrize("inverted", [False, True])
def test_bdf_sensor_gain_and_dc_offset(tmp_path, unit, physical, inverted):
    # -100 to +100 native counts map to 10 to 110 µV (reversed for inverted sensors).
    path = write_bdf(
        tmp_path / "light.bdf", variant="BDF", eeg_names=("PD",), unit=unit,
        record_onsets=("0",), samples_per_record=4, record_duration=".004",
        digital_ranges={"PD": (-100, 100)},
        physical_ranges={"PD": physical[::-1] if inverted else physical},
        signal_values={"PD": [[-100, 0, 100, 100]], "Status": [[0, 7, 0, 0]]},
    )
    result = review_photodiode(
        path, channel="PD", marker_code=7, low_uv=11, high_uv=100,
        polarity="falling" if inverted else "rising", min_delay_ms=0, max_delay_ms=3,
    )
    assert (result.minimum_uv, result.maximum_uv) == pytest.approx((10, 110))
    match, = result.matches
    assert (match.marker_sample, match.status, match.edge_sample, match.latency_ms) == (1, "matched", 2, 1)


@pytest.mark.parametrize(("unit", "extent"), [("V", .0004), ("mV", .4), ("uV", 400)])
@pytest.mark.parametrize("inverted", [False, True])
@pytest.mark.parametrize("counts_per_uv", [1, 3])
def test_bdf_inclusive_thresholds_use_native_levels(tmp_path, unit, extent, inverted, counts_per_uv):
    import math

    # Sample 2 hits the threshold, then sample 3 exceeds it by one count.
    digital = 400 * counts_per_uv
    limits = (-extent, extent)
    path = write_bdf(
        tmp_path / "threshold.bdf", variant="BDF", eeg_names=("PD",), unit=unit,
        record_onsets=("0",), samples_per_record=5, record_duration=".005",
        digital_ranges={"PD": (-digital, digital)}, physical_ranges={"PD": limits[::-1] if inverted else limits},
        signal_values={"PD": [[0, 19, 20, 21, 0]], "Status": [[0, 7, 0, 0, 0]]},
    )
    level = 20 / counts_per_uv
    for threshold, edge in [(level, 2), (math.nextafter(level, math.inf), 3)]:
        result = review_photodiode(
            path, channel="PD", marker_code=7, low_uv=-threshold if inverted else 0.,
            high_uv=0. if inverted else threshold, polarity="falling" if inverted else "rising",
            min_delay_ms=0, max_delay_ms=3,
        )
        match, = result.matches
        assert (match.marker_sample, match.edge_sample, match.latency_ms) == (1, edge, edge - 1)


def test_active_bdf_code_at_recording_start_cannot_establish_light_delay(tmp_path):
    path = write_bdf(
        tmp_path / "clipped.bdf", variant="BDF", eeg_names=("PD",), record_onsets=("0",),
        samples_per_record=10, record_duration=".010",
        signal_values={"PD": [[0, 0, 0, 10, 10, 0, 0, 0, 10, 10]],
                       "Status": [[7, 7, 0, 0, 0, 0, 7, 0, 0, 0]]},
    )
    result = review_photodiode(path, channel="PD", marker_code=7, low_uv=1, high_uv=9,
                               polarity="rising", min_delay_ms=0, max_delay_ms=4)
    clipped, observed = result.matches
    assert (clipped.marker_sample, clipped.candidate_count, clipped.status) == (0, 1, "ambiguous")
    assert clipped.edge_sample is clipped.latency_ms is None
    assert (observed.marker_sample, observed.edge_sample, observed.latency_ms) == (6, 8, 2)


@pytest.mark.parametrize("symbol", ["\N{MICRO SIGN}", "\N{GREEK SMALL LETTER MU}"])
def test_brainvision_microvolt_symbol_must_have_native_voltage_calibration(tmp_path, symbol):
    path, _ = _write_bvcdf(tmp_path)
    text = path.read_text(encoding="utf-8").replace("Ch1=Fz,,0.5,µV", f"Ch1=Fz,,0.5,{symbol}V")
    path.write_text(text, encoding="utf-8")
    settings = dict(channel="Fz", marker_code=1, low_uv=.25, high_uv=1.5,
                    polarity="rising", min_delay_ms=0, max_delay_ms=3)
    if symbol == "\N{GREEK SMALL LETTER MU}":
        # The pinned reader normalizes this label, but skips its 1e-6 scale factor.
        assert inspect_photodiode_source(path).channels == ("Cz",)
        with pytest.raises(ValueError, match="voltage unit"):
            review_photodiode(path, **settings)
    else:
        result = review_photodiode(path, **settings)
        assert result.maximum_uv == pytest.approx(9)
        match, = result.matches
        assert (match.edge_sample, match.latency_ms) == (2, 2)


@pytest.mark.parametrize("unit", ["uV", "uv", "UV", "Uv"])
def test_bvrf_aux_microvolt_aliases_preserve_amplitude_and_latency(tmp_path, unit):
    path, _ = _write_bvrf(tmp_path)
    header = json.loads(path.read_text(encoding="utf-8"))
    sensor, other = header["EEGModality"]["Channels"]
    sensor.update(Name="Photo", Type="AUX", Unit=unit)
    # MNE relabels this spelling as µV, but the BVRF reader has no scale for it.
    other.update(Name="Other", Type="AUX", Unit="μv")
    path.write_text(json.dumps(header), encoding="utf-8")

    source = inspect_photodiode_source(path)
    assert source.channels == ("Photo",)
    result = review_photodiode(
        path, expected_source=source, channel="Photo", marker_code=1,
        low_uv=0.25, high_uv=1.5, polarity="rising", min_delay_ms=0, max_delay_ms=3,
    )
    # Native counts 0, 2, ..., 18 at 0.5 microvolts/count and 1 kHz.
    assert (result.minimum_uv, result.maximum_uv) == pytest.approx((0, 9))
    match, = result.matches
    assert (match.status, match.marker_sample, match.edge_sample, match.latency_ms) == ("matched", 0, 2, 2)
