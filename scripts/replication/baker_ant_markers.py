"""Compare native ANT trial-marker order with the archived Baker EEG review."""

import argparse
import csv
from collections import Counter
from pathlib import Path

from scipy.io import loadmat

from Main_App.io.ant_cnt_events import read_ant_cnt_events
from baker_cohort import COHORT

CODES = {1: "HN", 2: "HS", 3: "AN", 4: "AS"}


def align_count(source, retained):
    """Count subsequence matches; repeated adjacent codes may have multiple alignments."""
    ways = [1] + [0] * len(retained)
    for code in source:
        for j in range(len(retained), 0, -1):
            if code == retained[j - 1]:
                ways[j] += ways[j - 1]
    return ways[-1]


def audit(base):
    summary, markers = [], []
    for pid in COHORT:
        x = read_ant_cnt_events(base / "raw" / f"{pid}.cnt")
        events = [e for e in x.events if e.kind == "stimulus" and e.studio_code in CODES]
        labels = [CODES[e.studio_code] for e in events]
        clean_file = next((base / "clean").glob(pid + "_*.set"))
        clean = loadmat(clean_file, variable_names=["event", "srate"], simplify_cells=True)
        retained = [e["type"] for e in clean["event"]]
        if clean["srate"] != x.sampling_rate_hz:
            raise ValueError(f"{pid}: raw and cleaned rates differ")
        for e in events:
            markers.append((pid, e.source_order, e.source_code, e.sample, CODES[e.studio_code]))
        n = align_count(labels, retained)
        summary.append(
            (
                pid,
                x.container,
                x.reader_version,
                x.sampling_rate_hz,
                len(events),
                len(retained),
                n,
                " ".join(labels),
                " ".join(retained),
            )
        )
    for name, rows, header in [
        (
            "raw_review",
            summary,
            [
                "participant",
                "container",
                "antio_version",
                "sampling_rate_hz",
                "raw_trial_onsets",
                "reviewed_epochs",
                "possible_ordered_alignments",
                "raw_sequence",
                "reviewed_sequence",
            ],
        ),
        ("raw_markers", markers, ["participant", "source_order", "source_code", "sample", "condition"]),
    ]:
        with (base / f"{name}.csv").open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
    print(
        len(summary),
        "participants,",
        sum(x[4] for x in summary),
        "raw trial onsets,",
        sum(x[5] for x in summary),
        "reviewed epochs, alignment counts",
        Counter(x[6] for x in summary),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    audit(parser.parse_args().base)
