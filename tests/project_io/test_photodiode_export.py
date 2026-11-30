from concurrent.futures import ThreadPoolExecutor
import csv
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from Main_App.io.photodiode import PhotodiodeMatch
from Main_App.io.photodiode_export import write_photodiode_csv


@pytest.fixture
def report():
    return SimpleNamespace(
        source=SimpleNamespace(path=Path("elsewhere") / "=example.bdf", sfreq=500, n_samples=2000),
        channel=" +diode", marker_code=31, polarity="falling", low_uv=-2, high_uv=1,
        min_delay_ms=-10, max_delay_ms=20, minimum_uv=-10, maximum_uv=10, edge_count=3,
        matches=(PhotodiodeMatch(42, "matched", 1, 39, -6.0),
                 PhotodiodeMatch(80, "missing", 0, None, None),
                 PhotodiodeMatch(91, "ambiguous", 2, None, None)),
    )


def test_export_concurrent_publication_and_signed_missing_values(tmp_path, report):
    path = tmp_path / "timing.csv"

    def publish(_):
        try:
            write_photodiode_csv(path, report)
        except FileExistsError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(publish, range(16))) == 1
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["status"] for row in rows] == ["matched", "missing", "ambiguous"]
    assert [row["latency_ms"] for row in rows] == ["-6.0", "", ""]
    assert rows[0]["recording"] == "'=example.bdf"
    assert rows[0]["channel"] == "' +diode"
    assert [p.name for p in tmp_path.iterdir()] == ["timing.csv"]


def test_failed_export_leaves_no_partial_file(tmp_path, report):
    def interrupted():
        yield PhotodiodeMatch(1, "missing", 0, None, None)
        raise OSError("reader interrupted")

    report.matches = interrupted()
    with pytest.raises(OSError, match="interrupted"):
        write_photodiode_csv(tmp_path / "partial.csv", report)
    assert not list(tmp_path.iterdir())


def test_cannot_use_source_file_or_windows_stream_as_export(tmp_path, report):
    source = tmp_path / "recording.bdf"
    source.write_bytes(b"source")
    with pytest.raises(ValueError, match="csv"):
        write_photodiode_csv(source, report)
    if os.name == "nt":
        with pytest.raises(ValueError, match="csv"):
            write_photodiode_csv(tmp_path / "recording.bdf:data.csv", report)
    assert source.read_bytes() == b"source"
