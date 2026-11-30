"""Independent reference checks for recorded light timing."""
from bisect import bisect_right
from collections import Counter
from random import Random

import numpy as np
import pytest

from Main_App.io.photodiode import detect_edges, match_edges


@pytest.mark.parametrize("polarity", ["rising", "falling"])
def test_chunked_detection_and_matching_against_exhaustive_reference(polarity):
    rng = Random(7101)
    for _ in range(100):
        first = rng.randrange(1, 1_000_000)
        size = rng.randrange(20, 161)
        values = np.array(rng.choices([-2, -1, 0, 1, 2], k=size))
        breaks = sorted(rng.sample(range(first + 1, first + size), k=3))
        # Independent sample-at-a-time reference. Only the last excursion
        # outside the dead band in this segment establishes the previous state.
        previous = 0
        transitions = []
        for sample, value in enumerate(values, start=first):
            if sample in breaks:
                previous = 0
            state = int(np.sign(value))
            if state:
                if (previous, state) == ((-1, 1) if polarity == "rising" else (1, -1)):
                    transitions.append(sample)
                previous = state
        splits = sorted(rng.choices(range(size + 1), k=20))
        edges = detect_edges(np.split(values, splits), low=-1, high=1,
                             first_sample=first, polarity=polarity, break_samples=breaks)
        assert list(edges) == transitions

        markers = sorted(rng.choices(range(first, first + size), k=22))
        window = rng.randint(1, 12)
        candidates = [
            [edge for edge in transitions if 0 <= edge - marker <= window
             and bisect_right(breaks, edge) == bisect_right(breaks, marker)]
            for marker in markers
        ]
        owners = Counter(edge for row in candidates for edge in row)
        matches = match_edges(markers, edges, sfreq=1000, min_delay_ms=0,
                              max_delay_ms=window, break_samples=breaks)
        for marker, eligible, result in zip(markers, candidates, matches, strict=True):
            assert result.marker_sample == marker
            assert result.candidate_count == len(eligible)
            if len(eligible) == 1 and owners[eligible[0]] == 1:
                assert result.status == "matched"
                assert result.edge_sample == eligible[0]
                assert result.latency_ms == pytest.approx(eligible[0] - marker)
            else:
                assert result.status == ("ambiguous" if eligible else "missing")
                assert result.edge_sample is None and result.latency_ms is None


def test_dense_overlapping_windows_do_not_expand_to_pairs():
    # 400 million eligible pairs. A timing review only needs counts and
    # unique matches, even when every marker has an unusably broad window.
    count = 20_000
    matches = match_edges(range(count), range(count, 2 * count), sfreq=1000,
                          min_delay_ms=0, max_delay_ms=2 * count)
    assert len(matches) == count
    assert all(row.status == "ambiguous" and row.candidate_count == count for row in matches)
