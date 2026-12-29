from dataclasses import replace
from fractions import Fraction
from threading import Event
from zipfile import ZipFile
import csv
import io
import json

import numpy as np
import pytest

from Main_App.processing.oddball_waveforms import EpochOptions, RunTrace, WEIGHTS, epoch_sum, summarize
from Tools.Oddball_Waveforms.output import publish, stamp


def epochs(y, markers, opts=EpochOptions(-10, 20), **kwargs):
    params = dict(
        source_origin=91,
        target_origin=13,
        target_start=13,
        source_rate=400,
        rate=100,
        base=5,
        oddball=1,
        lowpass=40,
        highpass=0.1,
    )
    return epoch_sum(y, markers, options=opts, **(params | kwargs))


def test_digital_grid_and_dispositions():
    y = np.zeros(300)
    y[[10, 101]] = -2e-6
    times, total, n, ev = epochs(y, [91, 131, 131, 494, 891], gaps=[(200, 201)])
    assert n == 2 and ev["counts"] == {"accepted": 2, "edge": 1, "gap": 1}
    assert ev["duplicates"] == 1
    np.testing.assert_array_equal(times, [-10, 0, 10])
    np.testing.assert_allclose(total * 1e6, [0, -4, 0])
    assert abs(ev["events"][2][2]) <= 5
    with pytest.raises(ValueError, match="collide"):
        epochs(y, [131, 132])
    y[10] = np.nan
    assert epochs(y, [131])[3]["counts"] == {"nonfinite": 1}


def test_baseline_removal_and_exact_bins():
    t = np.arange(1000) / 100
    y = 8 + np.sin(2 * np.pi * 5 * t) + 0.25 * np.cos(2 * np.pi * 3 * t)
    opts = EpochOptions(-10, 20, True, 10)
    _, total, count, ev = epochs(y, [491], opts)
    expected = 0.25 * np.cos(2 * np.pi * 3 * t[99:102])
    np.testing.assert_allclose(total, expected - expected[0], atol=1e-13)
    assert count == 1 and ev["shared_hz"] == [5, 10]
    _, _, count, ev = epochs(y, [491], opts, gaps=[(10, 12)])
    assert count == 0 and ev["counts"] == {"gap in base-removal run": 1}
    with pytest.raises(ValueError, match="exact"):
        epochs(y[:-1], [491], opts)
    with pytest.raises(ValueError, match="S11"):
        epochs(y, [491], replace(opts, s11=True))


def test_decimal_cutoff_removes_the_last_base_multiple():
    y = np.sin(2 * np.pi * 9.6 * np.arange(1000) / 100)
    opts = EpochOptions(-10, 200, cutoff=9.6)
    _, total, _, ev = epochs(y, [491], opts, base=3.2, oddball=0.64)
    assert ev["removed_hz"] == ev["shared_hz"] == [3.2, 6.4, 9.6]
    np.testing.assert_allclose(total, 0, atol=1e-13)
    with pytest.raises(ValueError, match="exact"):
        epochs(y, [491], opts, base=3.20000000001)


def test_one_cycle_uses_the_studio_recurrence_before_display_rounding():
    rate = Fraction(6, 7)
    opts = EpochOptions(0, 1166.6667, one_cycle=True)
    settings = dict(rate=1200, source_rate=1200, base=6, oddball=rate)
    t, _, n, _ = epochs(np.zeros(1400), [91], opts, **settings)
    assert len(t) == 1400 and n == 1
    with pytest.raises(ValueError, match="duration"):
        epochs(np.zeros(1400), [91], replace(opts, one_cycle=False), **settings)


@pytest.mark.parametrize("marker", [131.5, True, "131"])
def test_epoch_samples_cannot_be_truncated_or_coerced(marker):
    with pytest.raises(ValueError, match="integer"):
        epochs(np.zeros(300), [marker])


def test_selected_baseline_excludes_marker_and_reports_empty_interval():
    signal = np.arange(300, dtype=float)
    opts = EpochOptions(-30, 20, True, baseline_limits_ms=(-20, -10))
    _, total, _, _ = epochs(signal, [491], opts)
    np.testing.assert_array_equal(total, [-1, 0, 1, 2, 3])
    with pytest.raises(ValueError, match="No pre-marker sample"):
        epochs(signal, [491], replace(opts, baseline_limits_ms=(-9, -8)))


def test_pagination_and_paired_participant_coverage():
    from Tools.Oddball_Waveforms.output import figure_pages

    runs = weighted_runs()
    _, curves = summarize([*runs, replace(runs[0], condition="D")], WEIGHTS[0], True)
    assert {v[2] for v in curves.values()} == {1}
    keys = {(f"group{g}", f"region{r}", c): None for g in range(3) for r in range(5) for c in "ABCD"}
    pages = figure_pages(keys, True)
    assert len(pages) == 6
    assert all(len(regions) <= 3 and len(columns) <= 2 for regions, columns in pages)


def weighted_runs():
    a = RunTrace("G", "A", "v1", "a", "C", "ROI0", "Pz", np.array([0.0]), np.array([2e-6]), 1, {})
    return [
        a,
        replace(a, participant="B", recording="b"),
        replace(a, participant="B", recording="b2", session="v2", count=3, total=np.array([30e-6])),
    ]


def test_sparse_waveforms_keep_selected_conditions_in_preview_and_export(tmp_path, monkeypatch):
    from matplotlib.figure import Figure
    from Tools.Oddball_Waveforms import output

    names = ["_Faces", "Control", "Missing", "Scenes"]
    runs = [
        replace(weighted_runs()[0], condition=condition, roi=roi)
        for roi in ("Left", "Right") for condition in names
        if condition != "Missing" and (roi, condition) != ("Left", "_Faces")
    ]
    figures = []
    monkeypatch.setattr(Figure, "savefig", lambda fig, *a, **kw: figures.append(fig))
    with pytest.raises(ValueError, match="No complete"):
        output.summary(runs, WEIGHTS[0], True, names, False, True, ("Left", "Right"))
    subjects, curves, _ = output.summary(runs, WEIGHTS[0], False, names, False, True, ("Left", "Right"))
    path = tmp_path / "sparse.zip"
    publish(path, None, runs, [], EpochOptions(), WEIGHTS[0], False, False, True, subjects, curves, Event())
    with ZipFile(path) as archive:
        settings = json.loads(archive.read("settings.json"))
        rows, columns = settings["figure_pages"][0]
        assert rows == ["Left", "Right"]
        assert [subset for group, subset in columns] == [names[:2], names[2:]]
        assert settings["selected_conditions"] == names
        assert settings["conditions_without_curves"] == ["Missing"]
    assert len(figures) == 3
    for fig in figures:
        left, _, right, _ = fig.axes
        assert [t.get_text().split(" (")[0] for t in right.get_legend().get_texts()] == names[:2]
        assert [t.get_text().split(" (")[0] for t in left.get_legend().get_texts()] == ["Control"]
        assert left.lines[-1].get_color() == right.lines[-1].get_color()
        assert left.lines[-1].get_marker() == "o"


def test_single_sample_and_underscore_condition_are_visible():
    from matplotlib.figure import Figure
    from Tools.Oddball_Waveforms.viewer_plot import RegionPlot

    ax = Figure().subplots()
    curves = {"_Faces": (np.array([2e-6]), None)}
    plot = RegionPlot(ax, np.array([0.0]), curves, {"_Faces": ("blue", "-")}, [], "Pz", "")
    plot.update_visibility(set(), False, [], True)
    assert plot.traces["_Faces"][0].get_marker() == "o"
    assert ax.get_legend().get_texts()[0].get_text() == "_Faces"


@pytest.mark.parametrize("mode,expected", zip(WEIGHTS, [5.0, 6.8, 4.0]))
def test_weighting(mode, expected):
    runs = weighted_runs()
    _, curves = summarize(runs, mode)
    mean, sem, n, epochs_, k = curves["G", "Pz", "C"]
    assert mean[0] * 1e6 == pytest.approx(expected) and (n, epochs_, k) == (2, 5, 3)
    assert (sem is None) == (mode == WEIGHTS[1])
    with pytest.raises(ValueError, match="No complete"):
        summarize(runs, mode, True, ("C", "missing"))
    assert summarize(runs[:1], mode)[1]["G", "Pz", "C"][1] is None


def test_export_bundle_and_conflict(tmp_path, monkeypatch):
    runs = weighted_runs()
    pub = tmp_path / "waveforms.zip"
    pair = summarize(runs, WEIGHTS[0])
    args = (runs, [], EpochOptions(), WEIGHTS[0], False, True, False, *pair)
    publish(pub, None, *args, Event())
    with ZipFile(pub) as z:
        row = next(csv.DictReader(io.StringIO(z.read("groups.csv").decode())))
        assert float(row["amplitude_uV"]) == pytest.approx(5.0)
        assert z.read("waveforms.pdf").startswith(b"%PDF")
        assert z.read("waveforms.png").startswith(b"\x89PNG")
        assert len(json.loads(z.read("ledger.json"))["runs"]) == 3
    before = pub.read_bytes()
    cancel = Event()
    cancel.set()
    with pytest.raises(InterruptedError):
        publish(pub, stamp(pub), *args, cancel)
    with pytest.raises(FileExistsError):
        publish(pub, None, *args, Event())

    def fail_replacement(src, dst):
        raise PermissionError("Destination is open")

    monkeypatch.setattr("Tools.Oddball_Waveforms.output.os.replace", fail_replacement)
    with pytest.raises(PermissionError, match="Destination is open"):
        publish(pub, stamp(pub), *args, Event())
    assert pub.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))
