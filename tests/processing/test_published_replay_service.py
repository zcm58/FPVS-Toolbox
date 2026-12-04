from concurrent.futures import CancelledError
import hashlib
import json

import numpy as np
import pytest

from Main_App.validation import published_replay as service
from Main_App.validation import rifon_study


@pytest.fixture
def workspace(tmp_path):
    source = tmp_path / "extracted"
    source.mkdir()
    root = tmp_path / "project"
    root.mkdir()
    (root / "project.json").write_text("{}")
    return source, root


def test_rifon_finds_original_filenames_by_contents_and_rejects_wrong_condition(tmp_path, monkeypatch):
    needed = ("raw_header.lw5", "raw_signal.mat", "reference_50_header.lw6", "reference_50_spectrum.mat")
    source = tmp_path / "archived processing folder"
    source.mkdir()
    files = {}
    requested = {}
    for name in needed:
        raw = f"released contents of {name}".encode()
        path = source / f"experiment 2 participant 301 {name}"
        path.write_bytes(raw)
        files["301", name] = path
        requested["301", name] = ("OSF-file-ID", len(raw), hashlib.sha256(raw).hexdigest())

    assert rifon_study.archive_files(tmp_path, requested, lambda: None, service._sha256) == files
    damaged = files["301", "reference_50_header.lw6"]
    damaged.write_bytes(b"x" * damaged.stat().st_size)
    with pytest.raises(ValueError, match="reference_50_header.lw6"):
        rifon_study.archive_files(tmp_path, requested, lambda: None, service._sha256)


@pytest.mark.parametrize("pid", [3, 0, "002/setup", "0" * 12, True, 1.5])
def test_baker_rejects_noncohort_and_malformed_ids(pid):
    with pytest.raises(ValueError, match="47-person"):
        service._baker_ids(pid)


def test_baker_checks_companion_and_published_data(workspace):
    source, root = workspace
    (source / "034_0.1_100_epoched_ica_pruned_chaninterp.set").touch()
    with pytest.raises(ValueError, match=r"034.*\.fdt"):
        service.run_published_replay("baker_2025", source, root, participant=34)
    (source / "034_0.1_100_epoched_ica_pruned_chaninterp.fdt").touch()
    with pytest.raises(ValueError, match="differs from the published"):
        service.run_published_replay("baker_2025", source, root, participant="034")
    assert not any((root / "Study Replications").iterdir())


def test_project_requirement_and_cancel_before_work(workspace):
    source, root = workspace
    with pytest.raises(ValueError, match="project.json"):
        service.run_published_replay("rifon_2026", source, source)
    with pytest.raises(CancelledError):
        service.run_published_replay("baker_2025", source, root, cancelled=lambda: True)
    assert not (root / "Study Replications").exists()


def test_repeat_outputs_are_distinct_and_cancellation_leaves_no_partial_run(workspace, monkeypatch):
    from Main_App.validation import rifon

    source, root = workspace
    monkeypatch.setattr(rifon_study, "archive_files", lambda src, requested, *_: dict.fromkeys(requested, src))
    metrics = {"all": {"max_abs_error_uV": 1e-8, "within_1e-6_uV": 504},
               "archive_precision": {"exact": 504, "values": 504, "max_abs_error_uV": 1e-8},
               "archive_precision_six_oddball_harmonics_plus_base": {"exact": 504, "values": 504},
               "review": {"averaged_trials": 3}}
    from types import SimpleNamespace
    calls = []

    def fake_native(*args, condition, checkpoint):
        calls.append(("compute", condition))
        return SimpleNamespace(regional_sums={"toolbox_16_retained": {"left": 0.1, "right": 0.2}}, condition=condition)

    def fake_compare(result, reference_path, out, hashes, *, checkpoint, export_tables):
        calls.append(("compare", result.condition))
        (out / "spectrum.txt").write_text(result.condition)
        return metrics

    monkeypatch.setattr(rifon, "compute_native", fake_native)
    monkeypatch.setattr(rifon, "compare_to_archive", fake_compare)
    results = {service.run_published_replay("rifon_2026", source, root, condition="51") for _ in range(2)}
    assert len(results) == 2
    for out in results:
        report = json.loads((out / "report.json").read_text())
        assert report["study"] == "rifon_2026" and report["conditions"] == ["51"]
        assert (out / "spectrum.txt").read_text() == "51"
    phase = []
    with pytest.raises(CancelledError):
        service.run_published_replay("rifon_2026", source, root,
                                     progress=lambda i, n, m: phase.append(i),
                                     cancelled=lambda: phase == [0, 1, 2])
    assert set((root / "Study Replications").iterdir()) == results
    calls.clear()
    service.run_published_replay("rifon_2026", source, root, participant=313, condition="both")
    assert calls == [("compute", "50"), ("compute", "51"), ("compare", "50"), ("compare", "51")]


def test_baker_uses_registered_method_and_preserves_author_interior_rule():
    from Main_App.validation.baker import _baker_plan, baker_corrected

    values = np.random.default_rng(91).random((61, 140))
    bins = [22, 61, 125]
    expected = []
    for target in bins:
        left = values[:, target - 12:target - 1]
        right = values[:, target + 2:target + 13]
        mask = np.concatenate((left < left.max(1, keepdims=True), right < right.max(1, keepdims=True)), axis=1)
        noise = np.concatenate((left, right), axis=1)
        expected.append(values[:, target] - np.sum(noise, axis=1, where=mask) / mask.sum(1))
    plan = _baker_plan()
    assert plan.to_config()["methods"]["target_metrics"] == "baker_side_max_v1"
    np.testing.assert_allclose(baker_corrected(values, bins, plan=plan), np.array(expected).T, atol=4e-16, rtol=0)


def test_rifon_explicit_cohort_covers_each_archived_condition():
    ids, codes = rifon_study.selection("all", "both")
    assert ids == tuple(str(i) for i in range(301, 321))
    assert codes == ("50", "51")
    for pid in ids:
        entries = rifon_study.RIFON_XP2[pid]
        assert set(entries) == {"raw_header.lw5", "raw_signal.mat", "reference_50_header.lw6",
                                "reference_50_spectrum.mat", "reference_51_header.lw6", "reference_51_spectrum.mat"}
        assert len({entry[2] for entry in entries.values()}) == len(entries)
    with pytest.raises(ValueError, match="301.320"):
        rifon_study.selection("299", "both")

@pytest.mark.parametrize(("conditions", "epoch_selection", "code", "expected"), [
    (["51", "51", "51", "50", "50", "50", "51"], [2, 3, 4, 5, 6, 7], "51", [2, 3, 7]),
    (["50", "50", "50", "51", "51", "51"], [2, 3, 4, 5, 6], "50", [2, 3]),
    (["51", "51", "51", "50", "50", "50"], [1, 2, 3, 4, 5], "50", [4, 5]),
])
def test_rifon_saved_epoch_selections_precede_condition_split(conditions, epoch_selection, code, expected):
    from Main_App.validation.rifon_301_preprocessing import _reviewed_events

    raw = {"events": [{"code": c, "epoch": 1, "latency": 10 * i} for i, c in enumerate(conditions, 1)]}
    history = {"history": [{"configuration": {"gui_info": {"function_name": "LW_arrange_epochs"},
                                              "parameters": {"epoch_idx": epoch_selection}}}]}
    retained, selected, times = _reviewed_events(raw, history, ["50", "51"], code)
    assert retained == epoch_selection
    assert selected == expected
    assert times == [10 * i for i in expected]

def test_rifon_baseline_and_roi_use_native_bins_and_prespecified_channels():
    from Main_App.validation.rifon_results import ODDBALL_BINS, REGIONS, regional_sums

    names = [name for channels in REGIONS.values() for name in channels]
    levels = np.ones((len(names), 600))
    levels[:, ODDBALL_BINS] = np.arange(1, 7)[:, None] + 1.0
    # A very large adjacent bin must not leak into either background estimate.
    levels[:, ODDBALL_BINS[0] + 1] = 250.0
    result = regional_sums(levels, names)
    for name, values in result.items():
        assert values == ({"left": 10.0, "right": 25.0} if name.startswith("five_terms") else {"left": 12.0, "right": 30.0})


def test_known_unreadable_release_is_kept_out_of_native_results_and_labels_mixed_inference(workspace, monkeypatch):
    from types import SimpleNamespace
    import csv

    from scipy import io
    from Main_App.validation import rifon, rifon_results

    source, root = workspace
    monkeypatch.setattr(rifon_study, "archive_files", lambda _, requested, *args: {
        key: source / "-".join(key) for key in requested
    })
    def levels(pid, condition):
        rng = np.random.default_rng(int(pid) * 100 + int(condition))
        return {"toolbox_16_retained": {"left": float(rng.uniform()), "right": float(rng.uniform())}}

    def native(raw_header, signal, review_header, *, condition, checkpoint):
        pid = str(raw_header.name[:3])
        if pid == "307":
            raise rifon.UnreadablePublishedRecording("Known invalid chunk at 445536")
        return SimpleNamespace(regional_sums=levels(pid, condition))

    def compare(native, path, folder, hashes, **kwargs):
        assert not path.name.startswith("307")
        return {"review": {"averaged_trials": 3}, "all": {"max_abs_error_uV": 1e-9, "within_1e-6_uV": 2},
                "archive_precision": {"values": 2, "exact": 1, "max_abs_error_uV": 1e-9},
                "archive_precision_six_oddball_harmonics_plus_base": {"values": 2, "exact": 2}}

    monkeypatch.setattr(rifon, "compute_native", native)
    monkeypatch.setattr(rifon, "compare_to_archive", compare)
    monkeypatch.setattr(io, "loadmat", lambda *args, **kwargs: {"header": {"chanlocs": [{"labels": "E1"}]}})
    monkeypatch.setattr(rifon, "read_array", lambda path, header: np.array([float(path.name.split("_")[1])]))
    monkeypatch.setattr(rifon_results, "regional_sums", lambda array, _: levels("307", int(array[0])))

    with pytest.raises(rifon.UnreadablePublishedRecording, match="445536"):
        service.run_published_replay("rifon_2026", source, root, participant="307", condition="both")
    out = service.run_published_replay("rifon_2026", source, root, participant="all", condition="both")
    report = json.loads((out / "report.json").read_text())
    assert len(report["requested_participants"]) == 20 and len(report["participants"]) == 19
    assert set(report["unavailable_raw_participants"]) == {"307"}
    native_effect = json.loads((out / "group_effects.json").read_text())
    assert native_effect["participants_using_deposited_spectra"] == []
    effect = native_effect["baseline_interpretations"]["toolbox_16_retained"]["effects"]["hemisphere"]
    assert effect["df"] == [1, 18] and "published_F" not in effect
    mixed = out / "mixed_input_group"
    assert json.loads((mixed / "group_effects.json").read_text())["participants_using_deposited_spectra"] == ["307"]
    with (mixed / "participant_responses.csv").open() as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 80
    assert {r["participant"] for r in rows if r["spectrum_source"] == "deposited amplitude spectrum"} == {"307"}


def test_letswave_mat_reader_checks_axis_order_and_archived_precision(tmp_path):
    import h5py
    from Main_App.validation.rifon import read_array

    header = {"datasize": np.array([1, 3, 1, 1, 1, 5])}
    signal = np.arange(15, dtype=np.float32).reshape(3, 5)
    path = tmp_path / "published.mat"
    with h5py.File(path, "w") as archive:
        archive.create_dataset("data", data=signal.T.reshape(5, 1, 1, 1, 3, 1), compression="gzip")
    np.testing.assert_array_equal(read_array(path, header), signal)
    with pytest.raises(ValueError, match="axes or storage precision"):
        read_array(path, {"datasize": np.array([1, 5, 1, 1, 1, 3])})
    with h5py.File(path, "w") as archive:
        archive.create_dataset("data", data=signal.T.astype(float).reshape(5, 1, 1, 1, 3, 1))
    with pytest.raises(ValueError, match="axes or storage precision"):
        read_array(path, header)
