"""Automatic thresholds require repeatable states on the selected sensor."""

import numpy as np
import pytest

from Main_App.io.photodiode_recording import review_photodiode
from Main_App.io.photodiode_thresholds import estimate_thresholds
from tests.bdf_factory import write_bdf


def test_two_noisy_plateaus_with_rare_extreme_artifacts():
    rng = np.random.default_rng(241)
    signal = np.tile(np.repeat([-100, 60], 40), 512) + rng.normal(0, 1, 40_960)
    signal[::751] = 1e8
    assert estimate_thresholds(np.split(signal, 8)) == pytest.approx((-60., 20.), abs=.5)


@pytest.mark.parametrize("signal", [
    np.full(256, 10.),
    np.tile(np.r_[100., np.zeros(63)], 20),
    np.tile(np.r_[100., 100., np.zeros(998)], 64),
    np.repeat([0., 100., 0.], 64),
    np.linspace(0., 1., 2048),
    np.random.default_rng(971).normal(size=4096),
    np.tile([np.nan, 50., 100.], 256),
])
def test_uncertain_inputs_require_manual_thresholds(signal):
    with pytest.raises(ValueError, match="repeatable light levels|nonfinite"):
        estimate_thresholds([signal])


def test_disjoint_preview_windows_cannot_manufacture_transitions():
    windows = [np.full(64, value) for value in (10., 20., 10., 20., 10.)]
    with pytest.raises(ValueError, match="repeatable light levels"):
        estimate_thresholds(windows)


@pytest.mark.parametrize("limit", [262_144, 1_000])
def test_short_recording_uses_late_flashes_across_native_blocks(tmp_path, monkeypatch, limit):
    from Main_App.io import photodiode_recording

    # The first 2048 samples are dark. Each remaining 500-sample block
    # contains at most one transition, but the full record has two cycles.
    monkeypatch.setattr(photodiode_recording, "_MAX_CHANNEL_VALUES", limit)
    marker = np.zeros(4000, dtype=int)
    marker[[2494, 3494]] = 7
    light = np.zeros_like(marker)
    light[2500:3000] = light[3500:3750] = 200
    path = write_bdf(
        tmp_path / "late.bdf", variant="BDF", eeg_names=("Photo",), record_onsets=tuple(map(str, range(8))),
        samples_per_record=500,
        signal_values={"Photo": light.reshape(8, 500), "Status": marker.reshape(8, 500)},
    )
    result = review_photodiode(
        path, channel="Photo", marker_code=7, polarity="rising", min_delay_ms=0, max_delay_ms=40,
        low_uv=None, high_uv=None,
    )
    assert (result.low_uv, result.high_uv) == pytest.approx((50, 150))
    assert [match.latency_ms for match in result.matches] == [12, 12]


@pytest.mark.parametrize("polarity,sign", [("rising", 1), ("falling", -1)])
def test_estimated_thresholds_reproduce_manual_review_on_native_source(tmp_path, polarity, sign):
    marker = np.zeros(256, dtype=int)
    marker[4::32] = 7
    light = np.tile(np.r_[np.zeros(10), np.full(8, 200), np.zeros(14)], 8) * sign
    path = write_bdf(
        tmp_path / "flashes.bdf", variant="BDF", eeg_names=("Photo",), record_onsets=("0",),
        samples_per_record=256, signal_values={"Photo": [light], "Status": [marker]},
    )
    options = dict(channel="Photo", marker_code=7, polarity=polarity, min_delay_ms=0, max_delay_ms=40)
    result = review_photodiode(path, low_uv=None, high_uv=None, **options)
    assert result.threshold_method == "automatic"
    assert sorted([50 * sign, 150 * sign]) == pytest.approx([result.low_uv, result.high_uv])
    assert len(result.matches) == 8
    assert all(match.edge_sample - match.marker_sample == 6 for match in result.matches)
    manual = review_photodiode(path, low_uv=result.low_uv, high_uv=result.high_uv, **options)
    assert manual.threshold_method == "manual"
    assert manual.matches == result.matches
    with pytest.raises(ValueError, match="both voltage thresholds"):
        review_photodiode(path, low_uv=0, high_uv=None, **options)
