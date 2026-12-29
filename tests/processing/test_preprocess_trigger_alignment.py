from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

import mne
import numpy as np
import pytest

from Main_App.diagnostics import event_time_lock_report
from Main_App.io.eeg_geometry import (
    BIOSEMI64_CHANNELS,
    attach_raw_biosemi64_geometry,
    cached_biosemi64_montage,
)
from Main_App.processing import preprocess
from Main_App.processing.analysis_spans import (
    AnalysisSpanPlanError,
    read_source_analysis_span_plan,
)
from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events
from Main_App.projects import EXPECTED_CYCLES_SOURCE_MANUAL, FrequencyProtocol

pytestmark = pytest.mark.processing


def _recording(first_samp: int = 0) -> tuple[mne.io.RawArray, dict]:
    """Place the first oddball away from both an integer and a half sample."""

    scalp = list(BIOSEMI64_CHANNELS[:20])
    names = [*scalp, "EXG1", "EXG2", "Status"]
    data = np.random.default_rng(505).normal(scale=1e-6, size=(len(names), 1_000))
    data[-1] = 0.0
    data[-1, 10] = 1
    data[-1, 103 + np.arange(11) * 50] = 55
    raw = mne.io.RawArray(
        data,
        mne.create_info(names, 100.0, ["eeg"] * 22 + ["stim"]),
        first_samp=first_samp,
        verbose=False,
    )
    raw.set_montage(cached_biosemi64_montage(), on_missing="ignore", verbose=False)
    attach_raw_biosemi64_geometry(
        raw,
        electrode_mapping_profile="anatomical_labels",
        retained_channels=scalp,
        reference_channels=("EXG1", "EXG2"),
        stim_channel="Status",
    )
    protocol = FrequencyProtocol.from_recurrence(
        10,
        5,
        expected_analyzed_oddball_cycles=10,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    event_plan = plan_preflight_qc_events(
        events=mne.find_events(raw, stim_channel="Status", shortest_event=1, verbose=False),
        event_map={"Condition": 1},
        sfreq=100.0,
        n_times=raw.n_times,
        first_samp=raw.first_samp,
        frequency_protocol=protocol,
    ).to_payload()
    return raw, read_source_analysis_span_plan(event_plan)


def _params(source_plan: dict) -> dict:
    return {
        "downsample_rate": 25,
        "low_pass": None,
        "high_pass": None,
        "line_noise_filter_enabled": False,
        "reject_thresh": 1e12,
        "ref_channel1": "EXG1",
        "ref_channel2": "EXG2",
        "max_idx_keep": 20,
        "stim_channel": "Status",
        "_fpvs_source_analysis_span_plan": source_plan,
        "_fpvs_require_analysis_spans": True,
        "_fpvs_participant_id": "P001",
        "_fpvs_recording_id": "P001",
    }


@pytest.mark.parametrize("first_samp", [0, 73])
def test_preprocessing_scores_from_actual_v3_resampled_trigger(first_samp: int) -> None:
    raw, source_plan = _recording(first_samp)
    original_source_plan = deepcopy(source_plan)
    # Exercise the exact v3 Raw resampling call independently of span mapping.
    reference = raw.copy().resample(25, npad="auto", window="hann", verbose=False)
    observed_events = mne.find_events(
        reference, stim_channel="Status", shortest_event=1, verbose=False
    )
    observed_start = int(observed_events[observed_events[:, 2] == 55][0, 0])
    assert observed_start - reference.first_samp == 25
    assert round(103 * 25 / 100) == 26

    params = _params(source_plan)
    processed, rejected = preprocess.perform_preprocessing(
        raw, params, lambda _message: None, "P001.bdf"
    )

    assert processed is not None, params.get("_fpvs_preprocessing_error")
    assert rejected == 0
    target_plan = params["_fpvs_realized_analysis_span_plan"]
    coordinates = target_plan["spans"][0]["target_coordinates"]
    assert coordinates["start_sample"] == observed_start
    assert coordinates["stop_sample"] - coordinates["start_sample"] == 125
    assert params["_fpvs_analysis_scoring_sample_count"] == 125
    assert params["_fpvs_kurtosis_qc_evidence"]["scoring_scope"]["unique_sample_count"] == 125
    np.testing.assert_array_equal(
        mne.find_events(processed, stim_channel="Status", shortest_event=1, verbose=False),
        observed_events,
    )
    assert source_plan == original_source_plan
    assert target_plan["spans"][0]["source_coordinates"] == source_plan["spans"][0]["source_coordinates"]


@pytest.mark.parametrize("changed_boundary", ["missing", "shifted"])
def test_changed_resampled_boundary_blocks_before_scoring_or_interpolation(
    monkeypatch: pytest.MonkeyPatch, changed_boundary: str
) -> None:
    raw, source_plan = _recording()
    original_source_plan = deepcopy(source_plan)
    raw._data[-1, 103] = 0
    if changed_boundary == "shifted":
        raw._data[-1, 107] = 55
    reached: list[str] = []

    def unexpected_scoring(*_args, **_kwargs):
        reached.append("scoring")
        raise AssertionError("A mismatched trigger must block before kurtosis scoring.")

    def unexpected_interpolation(*_args, **_kwargs):
        reached.append("interpolation")
        raise AssertionError("A mismatched trigger must block before interpolation.")

    monkeypatch.setattr(preprocess, "evaluate_kurtosis_qc", unexpected_scoring)
    monkeypatch.setattr(preprocess, "_interpolate_current_bads", unexpected_interpolation)
    params = _params(source_plan)

    processed, rejected = preprocess.perform_preprocessing(
        raw, params, lambda _message: None, "P001.bdf"
    )

    assert processed is None
    assert rejected == 0
    assert "no longer matches an actual oddball marker" in params["_fpvs_preprocessing_error"]
    assert reached == []
    assert "_fpvs_realized_analysis_span_plan" not in params
    assert "_fpvs_kurtosis_qc_evidence" not in params
    assert source_plan == original_source_plan


def test_downsampled_annotation_only_recording_requires_recorded_stimulus() -> None:
    raw, source_plan = _recording()
    raw.set_annotations(mne.Annotations([1.03], [0.0], ["55"]))
    raw.drop_channels(["Status"])
    raw.resample(25, npad="auto", window="hann", verbose=False)
    params = _params(source_plan)

    with pytest.raises(AnalysisSpanPlanError, match="recorded stimulus channel"):
        preprocess._realize_analysis_spans_for_raw(raw, params, preprocess.resolve_recording_contract(params, raw=raw))

    assert "_fpvs_realized_analysis_span_plan" not in params


def test_downsampled_concatenated_recording_requires_single_segment() -> None:
    raw, source_plan = _recording()
    raw.append(raw.copy())
    raw.resample(25, npad="auto", window="hann", verbose=False)
    params = _params(source_plan)

    with pytest.raises(AnalysisSpanPlanError, match="single recording segment"):
        preprocess._realize_analysis_spans_for_raw(raw, params, preprocess.resolve_recording_contract(params, raw=raw))

    assert "_fpvs_realized_analysis_span_plan" not in params


@pytest.mark.parametrize("remove_boundary", [False, True])
def test_native_sample_encoding_validates_actual_marker_without_resampling(remove_boundary):
    raw, source_plan = _recording()
    contract = replace(preprocess.resolve_recording_contract({}, raw=raw), event_encoding="sample")
    params = _params(source_plan)
    if remove_boundary:
        raw._data[-1, 103] = 0
        with pytest.raises(AnalysisSpanPlanError, match="no longer matches an actual oddball marker"):
            preprocess._realize_analysis_spans_for_raw(raw, params, contract)
        assert "_fpvs_realized_analysis_span_plan" not in params
    else:
        target_plan = preprocess._realize_analysis_spans_for_raw(raw, params, contract)
        assert target_plan["spans"][0]["target_coordinates"]["start_sample"] == 103
        assert raw.info["sfreq"] == 100.0


@pytest.mark.parametrize("gap", [0, 1])
@pytest.mark.parametrize("epoch", [False, True])
def test_studio_status_byte_changes_survive_native_and_downsampled_review(gap, epoch):
    from Main_App.io.acquisition_metadata import attach_recording_contract, prepare_working_triggers
    from Main_App.processing.kurtosis_review_scan import _find_raw_events as review_events
    from Main_App.processing.preflight_qc import _find_preflight_events
    from Main_App.workers.process_runner import _find_raw_events

    status = np.zeros(512)
    status[74:78 - gap] = 101
    status[78:82] = 11
    status[156:160] = 55
    raw = mne.io.RawArray(
        status[None, :], mne.create_info(["Status"], 512, ["stim"]), verbose=False,
    )
    if epoch:
        raw._data[0, :125] += 65536
        raw._fpvs_biosemi_epoch_samples = 125
    protocol = FrequencyProtocol.from_recurrence(
        6, 5, oddball_marker_code=55, oddball_marker_code_source="fpvs_studio_import",
    )
    attach_recording_contract(raw, {"frequency_protocol": protocol.to_manifest()})
    expected = [[74, 101], [78, 11], [156, 55]]
    for extract in (_find_preflight_events, review_events):
        events, source = extract(raw, stim_channel="Status")
        assert source == "stim"
        assert events[:, [0, 2]].tolist() == expected
    prepare_working_triggers(raw, stim_channel="Status")
    events, _ = _find_raw_events(raw, mne_module=mne, stim_channel="Status")
    assert events[:, [0, 2]].tolist() == expected
    # The two codes can become adjacent even if a low sample was recorded.
    raw.resample(256, verbose=False)
    events, _ = _find_raw_events(raw, mne_module=mne, stim_channel="Status")
    assert events[:, [0, 2]].tolist() == [[37, 101], [39, 11], [78, 55]]


def test_studio_only_checks_held_bytes_used_by_the_reviewed_plan():
    from Main_App.io.acquisition_metadata import validate_native_trigger_edges

    settings = {"_fpvs_studio_visit_sha256": "visit"}
    plan = {
        "occurrences": [{"condition_code": 1, "oddball_marker_code": 55}],
        "studio_boundary_codes": [11],
        "session_markers": [{"code": 59}],
    }
    valid = np.array([[10, 1079, 1], [20, 1024, 55], [30, 1031, 7], [40, 0, 59]])
    validate_native_trigger_edges(settings, valid, plan)
    for code in (1, 11, 55, 59):
        with pytest.raises(ValueError, match=f"sample 50.*{1024 + code} to {code}"):
            validate_native_trigger_edges(settings, np.array([[50, 1024 + code, code]]), plan)


def test_saved_studio_raw_retains_adjacent_starts_on_reload(tmp_path):
    from Main_App.io.acquisition_metadata import restore_processed_geometry
    from Main_App.workers.process_runner import _find_raw_events

    raw, _ = _recording()
    raw._data[-1, 7:10] = 101
    raw.drop_channels(["EXG1", "EXG2"])
    path = tmp_path / "saved_raw.fif"
    raw.save(path, verbose=False)
    protocol = FrequencyProtocol.from_recurrence(
        6, 5, oddball_marker_code=55, oddball_marker_code_source="fpvs_studio_import",
    )
    with mne.io.read_raw_fif(path, preload=False, verbose=False) as restored:
        restore_processed_geometry(restored, {"frequency_protocol": protocol}, {})
        events, _ = _find_raw_events(restored, mne_module=mne, stim_channel="Status")
        assert events[:2, [0, 2]].tolist() == [[7, 101], [10, 1]]


def test_studio_status_read_failure_cannot_turn_notes_into_events():
    from Main_App.io.acquisition_metadata import attach_recording_contract
    from Main_App.processing.kurtosis_review_scan import _find_raw_events as review_events
    from Main_App.processing.preflight_qc import _find_preflight_events
    from Main_App.workers.process_runner import _find_raw_events

    raw, _ = _recording()
    raw.drop_channels(["Status"])
    raw.set_annotations(mne.Annotations([0.3, 0.6], [0.01, 0.01], ["visit", "note"]))
    protocol = FrequencyProtocol.from_recurrence(
        6, 5, oddball_marker_code=55, oddball_marker_code_source="fpvs_studio_import",
    )
    attach_recording_contract(raw, {"frequency_protocol": protocol})
    for extract in (_find_preflight_events, review_events, _find_raw_events):
        extra = {"mne_module": mne} if extract is _find_raw_events else {}
        with pytest.raises(ValueError, match="(?i)stim|Status|channel"):
            extract(raw, stim_channel="Status", **extra)


def test_time_lock_report_retains_nonzero_changes_without_recounting_held_codes():
    raw, _ = _recording()
    raw._data[-1, 7:10] = 101
    events, _ = event_time_lock_report._extract_events(raw, "Status", 1)
    assert events[:2, [0, 2]].tolist() == [[7, 101], [10, 1]]


def test_report_does_not_pair_repeated_triggers_after_a_missing_occurrence():
    pre = np.array([[13, 0, 55], [42, 0, 55], [125, 0, 55], [177, 0, 55]])
    post = np.array([[3, 0, 55], [31, 0, 55], [44, 0, 55]])
    result = event_time_lock_report._compare_pre_post_events(pre, 100, post, 25)
    assert result["event_loss_flags"]["55"] is True
    assert result["timing_diff_seconds_by_code"]["55"] == {
        "n_compared": 0, "max_abs_diff": None, "mean_abs_diff": None,
    }


@pytest.mark.parametrize("case", ["start", "pause", "notes", "gap"])
def test_native_bdf_status_report_tracks_only_recorded_triggers(tmp_path, case):
    from tests.bdf_factory import write_bdf

    status = np.zeros(200, dtype=np.int64)
    if case != "notes":
        status[[13, 45, 125, 177]] = 55
        status[:54] |= 65536
    if case == "pause":
        status[100] |= 65536
    path = write_bdf(
        tmp_path / "report.bdf", samples_per_record=100, record_onsets=("0", "2" if case == "gap" else "1"),
        signal_values={"Status": status.reshape(2, 100).tolist()},
        annotations=((b"+0.5\x14manual note\x14\x00",),),
    )
    settings = dict(epoch_start=0.0, epoch_end=0.04, downsample=25, heartbeat_seconds=0)
    if case != "start":
        with pytest.raises(ValueError, match={"pause": "epoch", "gap": "contiguous", "notes": "trigger"}[case]):
            event_time_lock_report.generate_report(path, tmp_path, **settings)
        return
    report = event_time_lock_report.generate_report(path, tmp_path, **settings)
    for stage, samples in (("pre_resample", [13, 45, 125, 177]), ("post_resample", [3, 11, 31, 44])):
        events = report[stage]["events"]
        assert events["counts_by_code"] == {"55": 4}
        assert [row["sample"] for row in events["first_10_onsets_by_code"]["55"]] == samples
        assert report[stage]["epochs"]["per_code"]["55"]["observed_duration_seconds"] == 0.04
