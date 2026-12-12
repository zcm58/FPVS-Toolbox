from dataclasses import replace
from threading import Event
from zipfile import ZipFile
import csv
import io
import json

import numpy as np
import pytest
from PIL import Image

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


@pytest.mark.parametrize("cutoff", [0, 5])
def test_channel_specific_annotations_only_exclude_affected_rois(cutoff):
    import mne
    from types import SimpleNamespace
    from Main_App.processing.oddball_recording import RecordingSelection, recording_traces

    channels = ["O1", "O2"]
    raw = mne.io.RawArray(np.ones((2, 200)), mne.create_info(channels, 100, "eeg"), verbose=False)
    raw.set_annotations(mne.Annotations([1.0], [0.1], ["BAD contact"], ch_names=[["O2"]]))
    request = RecordingSelection("P", "rec", "G", "V", ("A",),
                                 {"Left": ("O1",), "Both": ("O1", "O2")}, EpochOptions(-50, 100, cutoff=cutoff))
    occurrence = dict(condition_code=1, repetition_index=0, condition_label="A")
    markers = [30, 100]
    traces = recording_traces(
        raw, request, {"_fpvs_retained_scalp_channels": channels},
        SimpleNamespace(presentation_rate_hz=5, oddball_rate_hz=1),
        {"marker_integrity_plan": {"occurrences": [dict(occurrence, retained_marker_samples=markers,
            raw_marker_samples=markers, oddball_marker_code=9)]}},
        {"source_grid": {"first_samp": 0, "sfreq_hz": 100}},
        {"spans": [dict(occurrence, fingerprint="span", occurrence_key="run", marker_plan_fingerprint="plan",
            source_coordinates={}, target_coordinates={"start_sample": 0, "start_relative_sample": 0,
                                                       "stop_relative_sample": 200})]},
    )["traces"]
    assert {t.roi: t.count for t in traces} == {"Left": 2, "Both": 0 if cutoff else 1}


def test_selected_baseline_excludes_marker_and_reports_empty_interval():
    signal = np.arange(300, dtype=float)
    opts = EpochOptions(-30, 20, True, baseline_limits_ms=(-20, -10))
    _, total, _, _ = epochs(signal, [491], opts)
    np.testing.assert_array_equal(total, [-1, 0, 1, 2, 3])
    with pytest.raises(ValueError, match="No pre-marker sample"):
        epochs(signal, [491], replace(opts, baseline_limits_ms=(-9, -8)))


@pytest.mark.parametrize("start,short,pre_samples", [(-125, False, 32), (-100, True, 25)])
def test_s11_windows_use_their_own_baseline_and_protocol(start, short, pre_samples):
    signal = np.arange(30720, dtype=float)
    params = dict(source_rate=256, rate=256, base=6, oddball=1.2, lowpass=50)
    opts = EpochOptions(start, 700, True, 48, s11=not short, s11_short_baseline=short)
    times, trace, n, _ = epochs(signal, [1000], opts, **params)
    assert n == 1 and len(times) == pre_samples + 180
    assert times[pre_samples] == 0 and trace[:pre_samples].mean() == pytest.approx(0, abs=1e-9)
    with pytest.raises(ValueError, match="S11"):
        epochs(signal, [1000], opts, **(params | {"oddball": 1}))
    with pytest.raises(ValueError, match="S11"):
        epochs(signal, [1000], replace(opts, start_ms=-50), **params)


def test_pagination_and_paired_participant_coverage():
    from Tools.Oddball_Waveforms.output import figure_pages

    runs = weighted_runs()
    _, curves = summarize([*runs, replace(runs[0], condition="D")], WEIGHTS[0], True)
    assert {v[2] for v in curves.values()} == {1}
    keys = {(f"group{g}", f"region{r}", c): None for g in range(3) for r in range(5) for c in "ABCD"}
    pages = figure_pages(keys, True)
    assert len(pages) == 6
    assert all(len(regions) <= 3 and len(columns) <= 2 for regions, columns in pages)


def test_sparse_group_region_grid_has_no_empty_figure_pages():
    from Tools.Oddball_Waveforms.output import figure_pages

    curves = {("A", f"ROI{i}", "Faces"): None for i in range(5)}
    curves.update({("B", "ROI0", "Objects"): None, ("C", "ROI0", "Objects"): None})
    drawn = []
    pages = figure_pages(curves, False)
    for regions, columns in pages:
        keys = [(group, roi, c) for roi in regions for group, subset in columns for c in subset
                if (group, roi, c) in curves]
        assert keys
        drawn.extend(keys)
    assert sorted(drawn) == sorted(curves)
    assert len(pages) == 3


def weighted_runs():
    a = RunTrace("G", "A", "v1", "a", "C", "ROI0", "Pz", np.array([0.0]), np.array([2e-6]), 1, {})
    return [
        a,
        replace(a, participant="B", recording="b"),
        replace(a, participant="B", recording="b2", session="v2", count=3, total=np.array([30e-6])),
    ]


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
        with Image.open(io.BytesIO(z.read("waveforms.png"))) as png:
            assert png.info["dpi"] == pytest.approx((600, 600), abs=0.01)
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


def test_preview_and_export_figure_labels(tmp_path, monkeypatch):
    from matplotlib.figure import Figure
    from Tools.Oddball_Waveforms.output import summary

    runs = weighted_runs()
    renders = []
    save = Figure.savefig

    def check_labels(fig, *args, **kwargs):
        renders.append(kwargs["format"])
        assert kwargs["dpi"] == 600
        assert [text.get_text() for text in fig.texts] == ["Time (ms)"]
        (ax,) = fig.axes
        assert ax.get_title() == "" and ax.get_ylabel() == "Pz (µV)"
        assert [text.get_text() for text in ax.get_legend().get_texts()] == ["C"]
        return save(fig, *args, **kwargs)

    monkeypatch.setattr(Figure, "savefig", check_labels)
    participants, curves, _ = summary(runs, WEIGHTS[0], False, ["C"], True, False, ["Pz"])
    publish(
        tmp_path / "waveforms.zip",
        None,
        runs,
        [],
        EpochOptions(),
        WEIGHTS[0],
        False,
        True,
        False,
        participants,
        curves,
        Event(),
    )
    assert renders == ["png", "pdf", "png"]


@pytest.mark.parametrize("cutoff, count", [(19.1999, 2), (19.2, 3), (19.2001, 3)])
def test_decimal_harmonic_upper_bound(cutoff, count):
    times = np.arange(1000) / 100
    tone = 10e-6 * np.cos(2 * np.pi * 19.2 * times)
    _, result, n, evidence = epochs(
        tone, [491], EpochOptions(-10, 20, False, cutoff), base=6.4, oddball=1.28,
    )
    assert n == 1
    assert evidence["removed_hz"] == pytest.approx([6.4, 12.8, 19.2][:count])
    np.testing.assert_allclose(result, 0 if count == 3 else tone[99:102], atol=1e-17)


def test_sparse_preview_and_export_retain_panel_order_and_visible_data(tmp_path, monkeypatch):
    from Tools.Oddball_Waveforms import output
    from matplotlib.figure import Figure

    names = ["_Faces", "Control", "Objects", "Scenes"]
    runs = [
        replace(weighted_runs()[0], condition=condition, roi=roi)
        for roi in ("Left", "Right") for condition in names
        if (roi, condition) != ("Left", "_Faces")
    ]
    figures = []
    monkeypatch.setattr(Figure, "savefig", lambda fig, *a, **kw: figures.append(fig))
    subjects, curves, _ = output.summary(runs, WEIGHTS[0], False, names, False, True, ("Left", "Right"))
    path = tmp_path / "sparse.zip"
    publish(path, None, runs, [], EpochOptions(), WEIGHTS[0], False, False, True, subjects, curves, Event())
    with ZipFile(path) as archive:
        rows, cols = json.loads(archive.read("settings.json"))["figure_pages"][0]
        assert rows == ["Left", "Right"]
        assert [subset for group, subset in cols] == [names[:2], names[2:]]
    assert len(figures) == 3
    for fig in figures:
        left, _, right, _ = fig.axes
        assert [t.get_text() for t in right.get_legend().get_texts()] == names[:2]
        assert [t.get_text() for t in left.get_legend().get_texts()] == ["Control"]
        assert left.lines[-1].get_color() == right.lines[-1].get_color()
        assert left.lines[-1].get_marker() == "o"


@pytest.mark.parametrize("length, center, gaps", [(3, 1, []), (10, 5, [(0, 4), (7, 9)])])
def test_half_open_epochs_allow_abutting_gaps_and_run_boundaries(length, center, gaps):
    y = np.arange(length, dtype=float)
    _, trace, count, _ = epochs(y, [91 + center * 4], gaps=gaps)
    assert count == 1
    np.testing.assert_array_equal(trace, y[center - 1:center + 2])


def test_base_removal_includes_highpass_but_never_nyquist():
    y = np.cos(np.arange(100) * 2 * np.pi * 5 / 100)
    with pytest.raises(ValueError, match="Nyquist"):
        epochs(y, [135], EpochOptions(-10, 20, False, 50), lowpass=50)
    _, trace, count, evidence = epochs(y, [135], EpochOptions(-10, 20, False, 5), highpass=5)
    assert count == 1 and evidence["removed_hz"] == [5]
    np.testing.assert_allclose(trace, 0, atol=1e-14)
