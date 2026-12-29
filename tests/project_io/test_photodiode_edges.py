"""Boundary and ambiguity checks for same-clock photodiode timing."""

import numpy as np
import pytest

from Main_App.io.photodiode import detect_edges, match_edges


def detect(*chunks, **settings):
    return detect_edges(chunks, low=-1, high=1, **settings)


@pytest.mark.parametrize("polarity,sign", [("rising", 1), ("falling", -1)])
def test_chunks_and_breaks_preserve_arming_rules(polarity, sign):
    signal = sign * np.array([1, 0, 1, -1, 0, 1, 1, 0, -1, 0, 1, -1, 1])
    # The new segment begins in the middle band and must first reach baseline.
    for split in range(len(signal) + 1):
        assert detect(signal[:split], signal[split:], first_sample=200,
                      break_samples=[200, 209], polarity=polarity) == (205, 212)


def test_single_large_chunk_crosses_internal_block_boundary():
    signal = np.zeros(150_000)
    signal[65_535:65_537] = [-1, 1]
    signal[131_071:131_073] = [-1, 1]
    assert detect(signal, break_samples=[131_072]) == (65_536,)


@pytest.mark.parametrize("bad", [np.inf, -np.inf, np.nan])
def test_nonfinite_after_valid_pulse_invalidates_trace(bad):
    with pytest.raises(ValueError, match="nonfinite"):
        detect([-1, 1], [bad])


@pytest.mark.parametrize("chunk", [np.ones((2, 8)), np.array([1j]), ["a"], [True], [], np.ma.masked_all(4)])
def test_unsupported_trace_fails(chunk):
    with pytest.raises(ValueError):
        detect(chunk)


@pytest.mark.parametrize("overrides", [
    {"low": 1, "high": 1}, {"low": 1, "high": 0}, {"low": np.nan},
    {"polarity": "either"}, {"max_edges": 1.5}, {"first_sample": -1},
    {"max_edges": 1}, {"break_samples": [4]}, {"break_samples": [1, 1]},
    {"break_samples": [0], "first_sample": 10},
])
def test_invalid_detector_bounds_fail(overrides):
    with pytest.raises(ValueError):
        detect_edges([[-1, 1, -1, 1]], **({"low": -1, "high": 1} | overrides))


def compare(markers, edges, **settings):
    return match_edges(markers, edges, **({"sfreq": 1000, "min_delay_ms": -1,
                                         "max_delay_ms": 1} | settings))


def test_multiple_or_shared_candidates_never_claim_an_edge():
    results = compare([2, 3, 10, 10, 20, 30], [1, 3, 10, 19, 25])
    assert [(r.status, r.candidate_count) for r in results] == [
        ("ambiguous", 2), ("ambiguous", 1), ("ambiguous", 1), ("ambiguous", 1),
        ("matched", 1), ("missing", 0),
    ]
    assert all(r.edge_sample is None and r.latency_ms is None for r in results[:4])
    assert (results[4].marker_sample, results[4].edge_sample, results[4].latency_ms) == (20, 19, -1)


def test_breaks_block_latency_in_both_directions_and_allow_valid_neighbor():
    results = compare([10, 11, 20], [11, 19], break_samples=[11, 20])
    assert [r.status for r in results] == ["missing", "matched", "missing"]


def test_fractional_grid_uses_inclusive_latency_endpoints():
    result, = compare([10], [11], sfreq=512, min_delay_ms=1.953125, max_delay_ms=1.953125)
    assert result.latency_ms == 1.953125
    result, = compare([10], [11], sfreq=512, min_delay_ms=1.95, max_delay_ms=1.953124)
    assert result.status == "missing"


@pytest.mark.parametrize("offset", [-7, -1, 1, 7])
def test_reported_delay_can_be_reused_as_an_inclusive_endpoint(offset):
    def latency(low, high):
        result, = compare([10], [10 + offset], sfreq=1200, min_delay_ms=low, max_delay_ms=high)
        return result.latency_ms

    delay = 1000 * offset / 1200
    assert latency(-10, 10) == delay
    assert latency(delay, delay) == delay
    assert latency(-10, np.nextafter(delay, -np.inf)) is None
    assert latency(np.nextafter(delay, np.inf), 10) is None


@pytest.mark.parametrize("markers,edges,settings", [
    ([1.5], [], {}), ([2, 1], [], {}), ([], [1, 1], {}), ([True], [], {}),
    ([], [], {"sfreq": 0}), ([], [], {"min_delay_ms": np.inf}),
    ([], [], {"max_delay_ms": -2}), ([], [], {"break_samples": [2, 1]}),
])
def test_invalid_match_metadata_fails(markers, edges, settings):
    with pytest.raises(ValueError):
        compare(markers, edges, **settings)
