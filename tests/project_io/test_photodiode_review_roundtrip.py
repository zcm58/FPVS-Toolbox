"""Run a synthetic continuous recording through file selection, review and export."""
from __future__ import annotations

import csv
from hashlib import sha256

import numpy as np

from Main_App.io.photodiode_export import write_photodiode_csv
from Main_App.io.photodiode_recording import inspect_photodiode_source, review_photodiode


def test_brainvision_trigger_to_csv_with_lost_and_duplicate_flashes(tmp_path):
    rate = 1000
    markers = np.arange(64, 256_064, 256)
    header = tmp_path / "trial.vhdr"
    header.write_text(
        "Brain Vision Data Exchange Header File Version 1.0\n[Common Infos]\n"
        "Codepage=UTF-8\nDataFile=trial.eeg\nMarkerFile=trial.vmrk\nDataFormat=BINARY\n"
        "DataOrientation=MULTIPLEXED\nNumberOfChannels=2\nSamplingInterval=1000\n"
        "[Binary Infos]\nBinaryFormat=INT_16\n[Channel Infos]\nCh1=Fz,,1,uV\n"
        "Ch2=Light,,2,uV\n", encoding="utf-8",
    )
    samples = np.zeros((markers[-1] + 256, 2), dtype="<i2")
    # A scalp channel with unrelated excursions must play no part in matching.
    samples[::2, 0] = 999
    rows = []
    expected = []
    for index, sample in enumerate(markers):
        rows.append(f"Mk{index + 1}=Stimulus,S 7,{sample + 1},1,0\n")
        delay = 3 + index % 11
        if index % 17 == 0:
            expected.append(("missing", "", ""))
            continue
        samples[sample + delay:sample + delay + 3, 1] = 100
        if index % 29 == 0:
            samples[sample + 20, 1] = 100
            expected.append(("ambiguous", "", ""))
        else:
            expected.append(("matched", str(sample + delay), str(float(delay))))
    header.with_suffix(".vmrk").write_text(
        "Brain Vision Data Exchange Marker File, Version 1.0\n[Common Infos]\n"
        "DataFile=trial.eeg\n[Marker Infos]\n" + "".join(rows), encoding="utf-8",
    )
    samples.tofile(header.with_suffix(".eeg"))
    sources = list(tmp_path.iterdir())
    before = {source: sha256(source.read_bytes()).digest() for source in sources}
    selection = inspect_photodiode_source(header)
    assert selection.sfreq == rate
    review = review_photodiode(
        header, expected_source=selection, channel="Light", marker_code=7, low_uv=10,
        high_uv=150, polarity="rising", min_delay_ms=0, max_delay_ms=24,
    )
    path = tmp_path / "timing.csv"
    write_photodiode_csv(path, review)
    with path.open(encoding="utf-8", newline="") as stream:
        result = list(csv.DictReader(stream))
    assert [int(row["marker_sample"]) for row in result] == markers.tolist()
    assert [(row["status"], row["edge_sample"], row["latency_ms"]) for row in result] == expected
    assert {source: sha256(source.read_bytes()).digest() for source in sources} == before
    assert set(tmp_path.iterdir()) == set(sources) | {path}
