from __future__ import annotations

import copy

import numpy as np
import pytest
import mne

from Main_App.io.eeg_geometry import BIOSEMI64_CHANNELS, biosemi64_geometry_identity
from Main_App.processing.analysis_spans import (
    ANALYSIS_SPAN_PLAN_VERSION,
    AnalysisSpanPlanError,
    merge_relative_spans,
    read_source_analysis_span_plan,
    realize_target_analysis_span_plan,
    relative_spans_from_plan,
    restrict_source_analysis_span_plan_by_condition,
    validate_realized_target_analysis_span_plan,
    validate_source_analysis_span_context,
    validate_source_analysis_span_plan,
    validate_target_analysis_span_markers,
)
from Main_App.processing.kurtosis_qc import evaluate_kurtosis_qc
from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events
from Main_App.processing.preprocess import _kurtosis_scoring_data
from Main_App.projects import EXPECTED_CYCLES_SOURCE_MANUAL, FrequencyProtocol

pytestmark = pytest.mark.processing


def _protocol() -> FrequencyProtocol:
    return FrequencyProtocol.from_recurrence(
        6,
        3,
        expected_analyzed_oddball_cycles=4,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )


def _source_events(first_samp: int = 100) -> np.ndarray:
    return np.asarray(
        [
            [first_samp, 0, 1],
            [first_samp + 10, 0, 55],
            [first_samp + 16, 0, 55],
            [first_samp + 22, 0, 55],
            [first_samp + 28, 0, 55],
            [first_samp + 34, 0, 55],
        ],
        dtype=int,
    )


def _event_plan(first_samp: int = 100) -> dict[str, object]:
    return plan_preflight_qc_events(
        events=_source_events(first_samp),
        event_map={"Faces": 1},
        sfreq=12.0,
        n_times=60,
        first_samp=first_samp,
        frequency_protocol=_protocol(),
    ).to_payload()


def _two_condition_event_plan(first_samp: int = 100) -> dict[str, object]:
    events = np.asarray(
        [
            [first_samp, 0, 1],
            [first_samp + 10, 0, 55],
            [first_samp + 16, 0, 55],
            [first_samp + 22, 0, 55],
            [first_samp + 28, 0, 55],
            [first_samp + 34, 0, 55],
            [first_samp + 40, 0, 2],
            [first_samp + 50, 0, 55],
            [first_samp + 56, 0, 55],
            [first_samp + 62, 0, 55],
            [first_samp + 68, 0, 55],
            [first_samp + 74, 0, 55],
        ],
        dtype=int,
    )
    return plan_preflight_qc_events(
        events=events,
        event_map={"Faces": 1, "Objects": 2},
        sfreq=12.0,
        n_times=100,
        first_samp=first_samp,
        frequency_protocol=_protocol(),
    ).to_payload()


def test_source_plan_records_absolute_relative_and_nonzero_origin() -> None:
    event_plan = _event_plan()
    source_plan = validate_source_analysis_span_plan(
        event_plan_payload=event_plan,
        events=_source_events(),
        sampling_rate_hz=12,
        n_times=60,
        first_samp=100,
        event_map={"Faces": 1},
        protocol=_protocol(),
    )

    assert source_plan["version"] == ANALYSIS_SPAN_PLAN_VERSION
    assert source_plan["source_grid"] == {
        "sfreq_hz": 12.0,
        "n_times": 60,
        "first_samp": 100,
        "sample_origin": "raw.first_samp",
    }
    coordinates = source_plan["spans"][0]["source_coordinates"]
    assert coordinates == {
        "first_samp": 100,
        "start_sample": 110,
        "stop_sample": 134,
        "start_relative_sample": 10,
        "stop_relative_sample": 34,
    }
    assert relative_spans_from_plan(source_plan) == ((10, 34),)


def test_source_context_binds_recording_even_when_two_recordings_use_same_markers():
    protocol = _protocol().with_recording_oddball_marker_codes({"P01": {1: 55}, "P02": {1: 55}})
    event_plan = plan_preflight_qc_events(
        events=_source_events(), event_map={"Faces": 1}, sfreq=12, n_times=60,
        first_samp=100, frequency_protocol=protocol, recording_id="P01",
    ).to_payload()
    kwargs = dict(event_plan_payload=event_plan, event_map={"Faces": 1}, protocol=protocol)
    valid = validate_source_analysis_span_context(**kwargs, recording_id="P01")
    assert valid["protocol_fingerprint"] == protocol.fingerprint
    with pytest.raises(AnalysisSpanPlanError, match="recording identity is stale"):
        validate_source_analysis_span_context(**kwargs, recording_id="P02")
    with pytest.raises(AnalysisSpanPlanError, match="canonical recording identity"):
        validate_source_analysis_span_context(**kwargs)
    validated = validate_source_analysis_span_plan(
        **kwargs, recording_id="P01", events=_source_events(),
        sampling_rate_hz=12, n_times=60, first_samp=100,
    )
    assert validated == valid


def test_target_realization_uses_v3_stim_grid_and_exact_duration() -> None:
    source_plan = read_source_analysis_span_plan(_event_plan())
    target_plan = realize_target_analysis_span_plan(
        source_plan,
        target_sfreq_hz=6,
        target_n_times=30,
        target_first_samp=50,
    )

    coordinates = target_plan["spans"][0]["target_coordinates"]
    assert coordinates == {
        "first_samp": 50,
        "start_sample": 55,
        "stop_sample": 67,
        "start_relative_sample": 5,
        "stop_relative_sample": 17,
    }
    assert relative_spans_from_plan(target_plan) == ((5, 17),)
    assert validate_realized_target_analysis_span_plan(
        target_plan,
        source_plan=source_plan,
        target_sfreq_hz=6,
        target_n_times=30,
        target_first_samp=50,
    ) == target_plan


def test_condition_exclusion_derives_a_fingerprinted_analyzed_subset() -> None:
    parent = read_source_analysis_span_plan(_two_condition_event_plan())

    restricted = restrict_source_analysis_span_plan_by_condition(
        parent,
        excluded_condition_labels=["objects"],
        exclusion_scope={"participant_id": "P01", "recording_id": "P01__visit-1"},
    )

    assert [span["condition_label"] for span in restricted["spans"]] == ["Faces"]
    assert restricted["condition_selection"] == {
        "version": "manual_condition_exclusion_v1",
        "parent_source_plan_fingerprint": parent["fingerprint"],
        "excluded_condition_labels": ["objects"],
        "scope": {"participant_id": "P01", "recording_id": "P01__visit-1"},
    }
    assert restricted["fingerprint"] != parent["fingerprint"]
    target = realize_target_analysis_span_plan(
        restricted,
        target_sfreq_hz=6,
        target_n_times=50,
        target_first_samp=50,
    )
    assert target["condition_selection"] == restricted["condition_selection"]
    assert [span["condition_label"] for span in target["spans"]] == ["Faces"]

    approved, selected = copy.deepcopy(parent), copy.deepcopy(restricted)
    target["condition_selection"]["scope"]["participant_id"] = "P02"
    target["condition_selection"]["excluded_condition_labels"].clear()
    assert restricted == selected
    restricted["source_grid"]["n_times"] += 1
    restricted["spans"][0]["source_coordinates"]["start_sample"] += 1
    assert parent == approved


def test_condition_exclusion_can_account_for_an_all_condition_no_output_state() -> None:
    parent = read_source_analysis_span_plan(_two_condition_event_plan())

    restricted = restrict_source_analysis_span_plan_by_condition(
        parent,
        excluded_condition_labels=["Faces", "Objects"],
        exclusion_scope={"participant_id": "P01"},
    )

    assert restricted["spans"] == []
    assert relative_spans_from_plan(restricted) == ()
    with pytest.raises(AnalysisSpanPlanError, match="No retained analyzed"):
        realize_target_analysis_span_plan(
            restricted,
            target_sfreq_hz=6,
            target_n_times=50,
            target_first_samp=50,
        )


def test_unique_union_never_weights_overlapping_samples_twice() -> None:
    assert merge_relative_spans(
        [(20, 30), (0, 10), (5, 25), (40, 45)],
        n_times=50,
    ) == ((0, 30), (40, 45))


def test_source_validation_rejects_changed_events_and_sample_origin() -> None:
    event_plan = _event_plan()
    changed_events = _source_events()
    changed_events[-1, 0] += 1
    with pytest.raises(ValueError, match="digest is stale"):
        validate_source_analysis_span_plan(
            event_plan_payload=event_plan,
            events=changed_events,
            sampling_rate_hz=12,
            n_times=60,
            first_samp=100,
            event_map={"Faces": 1},
            protocol=_protocol(),
        )
    with pytest.raises(ValueError, match="sample origin is stale"):
        validate_source_analysis_span_plan(
            event_plan_payload=event_plan,
            events=_source_events(),
            sampling_rate_hz=12,
            n_times=60,
            first_samp=99,
            event_map={"Faces": 1},
            protocol=_protocol(),
        )


def test_source_context_rejects_stale_protocol_and_condition_map() -> None:
    event_plan = _event_plan()
    assert validate_source_analysis_span_context(
        event_plan_payload=event_plan,
        event_map={"Faces": 1},
        protocol=_protocol(),
    )["fingerprint"]

    changed_protocol = FrequencyProtocol.from_recurrence(
        12,
        6,
        expected_analyzed_oddball_cycles=4,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    with pytest.raises(AnalysisSpanPlanError, match="protocol is stale"):
        validate_source_analysis_span_context(
            event_plan_payload=event_plan,
            event_map={"Faces": 1},
            protocol=changed_protocol,
        )
    with pytest.raises(AnalysisSpanPlanError, match="event map is stale"):
        validate_source_analysis_span_context(
            event_plan_payload=event_plan,
            event_map={"Objects": 1},
            protocol=_protocol(),
        )


def test_source_and_target_fingerprints_fail_closed_on_tampering() -> None:
    event_plan = _event_plan()
    stale_event_plan = copy.deepcopy(event_plan)
    stale_event_plan["spans"][0]["time_start_sample"] += 1
    with pytest.raises(AnalysisSpanPlanError, match="event-plan fingerprint"):
        read_source_analysis_span_plan(stale_event_plan)

    source_plan = read_source_analysis_span_plan(event_plan)
    target_plan = realize_target_analysis_span_plan(
        source_plan,
        target_sfreq_hz=6,
        target_n_times=30,
        target_first_samp=50,
    )
    stale_target = copy.deepcopy(target_plan)
    stale_target["spans"][0]["target_coordinates"]["start_relative_sample"] += 1
    with pytest.raises(AnalysisSpanPlanError, match="missing or stale"):
        validate_realized_target_analysis_span_plan(
            stale_target,
            source_plan=source_plan,
            target_sfreq_hz=6,
            target_n_times=30,
            target_first_samp=50,
        )


def test_kurtosis_input_uses_only_realized_target_samples() -> None:
    source_plan = read_source_analysis_span_plan(_event_plan())
    target_plan = realize_target_analysis_span_plan(
        source_plan,
        target_sfreq_hz=6,
        target_n_times=30,
        target_first_samp=50,
    )
    data = np.arange(60, dtype=float).reshape(2, 30)
    raw = mne.io.RawArray(
        data,
        mne.create_info(["Cz", "Pz"], sfreq=6.0, ch_types=["eeg", "eeg"]),
        first_samp=50,
        verbose=False,
    )
    outside_changed = raw.copy()
    outside_changed._data[:, :5] = -1_000_000
    outside_changed._data[:, 17:] = 1_000_000
    params = {
        "_fpvs_require_analysis_spans": True,
        "_fpvs_realized_analysis_span_plan": target_plan,
    }

    expected = data[:, 5:17]
    assert np.array_equal(
        _kurtosis_scoring_data(raw, picks=[0, 1], params=params),
        expected,
    )
    assert np.array_equal(
        _kurtosis_scoring_data(
            outside_changed,
            picks=[0, 1],
            params=params,
        ),
        expected,
    )


@pytest.mark.parametrize("storage", ["ram", "memmap", "lazy"])
def test_one_kurtosis_span_matches_concatenated_mne_samples(storage, tmp_path) -> None:
    raw = mne.io.RawArray(
        np.asfortranarray(np.arange(60, dtype=float).reshape(2, 30)),
        mne.create_info(["Cz", "Pz"], sfreq=6.0, ch_types="eeg"),
        first_samp=50,
        verbose=False,
    )
    raw._data[1, 5] = -0.0
    if storage != "ram":
        path = tmp_path / "scoring_raw.fif"
        raw.save(path, fmt="double", verbose=False)
        raw.close()
        preload = str(tmp_path / "scoring.dat") if storage == "memmap" else False
        raw = mne.io.read_raw_fif(path, preload=preload, verbose=False)
        if storage == "memmap":
            assert isinstance(raw._data, np.memmap)
        else:
            assert not raw.preload

    with raw:
        params = {"_fpvs_realized_analysis_span_plan": {
            "target_grid": {"n_times": raw.n_times},
            "unique_relative_spans": [[5, 17]],
            "unique_sample_count": 12,
        }}
        picks = [1, 0]
        baseline = np.concatenate([raw.get_data(picks=picks, start=5, stop=17)], axis=1)
        result = _kurtosis_scoring_data(raw, picks=picks, params=params)
        assert result.shape == baseline.shape and result.dtype == baseline.dtype
        assert result.flags.c_contiguous and result.strides == baseline.strides
        assert result.tobytes() == baseline.tobytes()
        if raw.preload:
            assert not np.shares_memory(result, raw._data)
        result[:] = np.nan
        assert raw.get_data(picks=picks, start=5, stop=17).tobytes() == baseline.tobytes()


@pytest.mark.parametrize("storage", ["ram", "fortran", "memmap", "lazy", "clipped"])
def test_multiple_kurtosis_spans_match_native_concatenation(storage, tmp_path) -> None:
    data = np.arange(90, dtype=np.float64).reshape(3, 30)
    data[1, 4] = -0.0
    data.view(np.uint64)[0, 15] = 0x7FF8000000003210
    if storage == "fortran":
        data = np.asfortranarray(data)
    raw = mne.io.RawArray(
        data, mne.create_info(["Cz", "Pz", "Fp1"], 6, "eeg"), first_samp=50, verbose=False
    )
    if storage in {"memmap", "lazy"}:
        path = tmp_path / "scoring_raw.fif"
        raw.save(path, fmt="double", verbose=False)
        raw.close()
        preload = str(tmp_path / "scoring.dat") if storage == "memmap" else False
        raw = mne.io.read_raw_fif(path, preload=preload, verbose=False)
    with raw:
        plan_times = raw.n_times + 2 if storage == "clipped" else raw.n_times
        spans = [(1, 5), (13, 18), (21, plan_times)]
        params = {"_fpvs_realized_analysis_span_plan": {
            "target_grid": {"n_times": plan_times},
            "unique_relative_spans": [list(span) for span in spans],
            "unique_sample_count": sum(stop - start for start, stop in spans),
        }}
        picks = [1, 0, 2]
        baseline = np.concatenate(
            [raw.get_data(picks=picks, start=start, stop=stop) for start, stop in spans], axis=1
        )
        result = _kurtosis_scoring_data(raw, picks=picks, params=params)

        assert result.shape == baseline.shape and result.dtype == baseline.dtype
        assert result.strides == baseline.strides
        assert result.flags.c_contiguous and result.flags.aligned == baseline.flags.aligned
        assert result.tobytes() == baseline.tobytes()
        if raw.preload:
            assert not np.shares_memory(result, raw._data)


def test_staged_kurtosis_evidence_matches_native_span_concatenation() -> None:
    target_plan = realize_target_analysis_span_plan(
        read_source_analysis_span_plan(_two_condition_event_plan()),
        target_sfreq_hz=12,
        target_n_times=100,
        target_first_samp=100,
    )
    spans = relative_spans_from_plan(target_plan)
    assert len(spans) == 2
    channels = BIOSEMI64_CHANNELS[:24]
    with mne.io.RawArray(
        np.random.default_rng(145).normal(size=(len(channels), 100)),
        mne.create_info(list(channels), 12, "eeg"),
        first_samp=100,
        verbose=False,
    ) as raw:
        picks = list(range(len(channels)))
        baseline = np.concatenate(
            [raw.get_data(picks=picks, start=start, stop=stop) for start, stop in spans], axis=1
        )
        staged = _kurtosis_scoring_data(
            raw, picks=picks, params={"_fpvs_realized_analysis_span_plan": target_plan}
        )
        kwargs = {
            "threshold": 5.0,
            "realized_analysis_span_plan": target_plan,
            "filter_identity": {"method_version": "filter_v1"},
            "downsample_identity": {"method_version": "resample_v1"},
            "geometry_identity": biosemi64_geometry_identity(retained_channels=channels),
        }
        assert evaluate_kurtosis_qc(staged, channels, **kwargs).to_payload() == evaluate_kurtosis_qc(
            baseline, channels, **kwargs
        ).to_payload()


def test_actual_raw_resample_keeps_v3_window_at_nonzero_origin() -> None:
    protocol = FrequencyProtocol.from_recurrence(
        4,
        2,
        expected_analyzed_oddball_cycles=2,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    first_samp = 101
    events = np.asarray(
        [
            [first_samp, 0, 1],
            [first_samp + 1, 0, 55],
            [first_samp + 3, 0, 55],
            [first_samp + 5, 0, 55],
        ],
        dtype=int,
    )
    event_plan = plan_preflight_qc_events(
        events=events,
        event_map={"Faces": 1},
        sfreq=4,
        n_times=12,
        first_samp=first_samp,
        frequency_protocol=protocol,
    ).to_payload()
    source_plan = validate_source_analysis_span_plan(
        event_plan_payload=event_plan,
        events=events,
        sampling_rate_hz=4,
        n_times=12,
        first_samp=first_samp,
        event_map={"Faces": 1},
        protocol=protocol,
    )
    raw = mne.io.RawArray(
        np.arange(12, dtype=float).reshape(1, 12),
        mne.create_info(["Cz"], sfreq=4, ch_types=["eeg"]),
        first_samp=first_samp,
        verbose=False,
    )

    raw.resample(2, npad="auto", window="hann", verbose=False)
    target_plan = realize_target_analysis_span_plan(
        source_plan,
        target_sfreq_hz=raw.info["sfreq"],
        target_n_times=raw.n_times,
        target_first_samp=raw.first_samp,
    )

    assert raw.first_samp == 50  # MNE rounds the absolute origin independently.
    assert raw.n_times == 6
    assert target_plan["spans"][0]["target_coordinates"] == {
        "first_samp": 50,
        "start_sample": 50,
        "stop_sample": 52,
        "start_relative_sample": 0,
        "stop_relative_sample": 2,
    }
    assert relative_spans_from_plan(target_plan) == ((0, 2),)
    target_coordinates = target_plan["spans"][0]["target_coordinates"]
    assert (
        target_coordinates["stop_relative_sample"]
        - target_coordinates["start_relative_sample"]
        == protocol.expected_analyzed_samples(2)
    )


@pytest.mark.parametrize(
    "source_rate,target_rate", [(2048, 256), (2048, 512), (2048, 250), (1000, 256)]
)
@pytest.mark.parametrize("phase,width", [(0, 1), (1, 9), (4, 1), (7, 9)])
@pytest.mark.parametrize("first_samp", [0, 101])
@pytest.mark.parametrize("cycles", [3, 144])
def test_target_start_matches_actual_v3_resampled_stim_events(
    source_rate: int,
    target_rate: int,
    phase: int,
    width: int,
    first_samp: int,
    cycles: int,
) -> None:
    protocol = FrequencyProtocol.from_recurrence(
        6,
        5,
        expected_analyzed_oddball_cycles=cycles,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    n_samples = protocol.expected_analyzed_samples(source_rate) + source_rate * 3 + 7
    stim = np.zeros(n_samples)
    stim[source_rate // 2] = 1
    source_start = source_rate + phase
    marker_samples = np.round(
        source_start + np.arange(cycles + 1) * source_rate / 1.2
    ).astype(int)
    for sample in marker_samples:
        stim[sample : sample + width] = 55
    raw = mne.io.RawArray(
        stim[None, :],
        mne.create_info(["Status"], source_rate, ["stim"]),
        first_samp=first_samp,
        verbose=False,
    )
    source_events = mne.find_events(
        raw, stim_channel="Status", shortest_event=1, verbose=False
    )
    source_plan = read_source_analysis_span_plan(
        plan_preflight_qc_events(
            events=source_events,
            event_map={"Faces": 1},
            sfreq=source_rate,
            n_times=n_samples,
            first_samp=first_samp,
            frequency_protocol=protocol,
        ).to_payload()
    )
    raw.resample(target_rate, npad="auto", window="hann", verbose=False)
    target_events = mne.find_events(
        raw, stim_channel="Status", shortest_event=1, verbose=False
    )
    target_plan = realize_target_analysis_span_plan(
        source_plan,
        target_sfreq_hz=raw.info["sfreq"],
        target_n_times=raw.n_times,
        target_first_samp=raw.first_samp,
    )
    coordinates = target_plan["spans"][0]["target_coordinates"]
    # This is the exact v3 anchor: the first actual oddball after resampling.
    legacy_start = int(target_events[target_events[:, 2] == 55][0, 0])
    assert coordinates["start_sample"] == legacy_start
    assert coordinates["start_relative_sample"] == legacy_start - raw.first_samp
    assert (
        coordinates["stop_relative_sample"] - coordinates["start_relative_sample"]
        == protocol.expected_analyzed_samples(target_rate)
    )
    validate_target_analysis_span_markers(target_plan, target_events)


def test_target_marker_validation_rejects_lost_onset_without_snapping() -> None:
    protocol = FrequencyProtocol.from_recurrence(
        2,
        2,
        expected_analyzed_oddball_cycles=1,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    stim = np.zeros(128)
    stim[16] = 1
    stim[33] = 3  # An earlier nonzero pulse wins MNE's [32, 40) window.
    stim[[39, 71]] = 55
    raw = mne.io.RawArray(
        stim[None, :], mne.create_info(["Status"], 32, ["stim"]), verbose=False
    )
    source_events = mne.find_events(
        raw, stim_channel="Status", shortest_event=1, verbose=False
    )
    source_plan = read_source_analysis_span_plan(
        plan_preflight_qc_events(
            events=source_events,
            event_map={"Faces": 1},
            sfreq=32,
            n_times=128,
            frequency_protocol=protocol,
        ).to_payload()
    )
    with pytest.warns(RuntimeWarning, match="Resampling of the stim channels"):
        raw.resample(4, verbose=False)
    target_plan = realize_target_analysis_span_plan(
        source_plan,
        target_sfreq_hz=4,
        target_n_times=raw.n_times,
        target_first_samp=raw.first_samp,
    )
    target_events = mne.find_events(
        raw, stim_channel="Status", shortest_event=1, verbose=False
    )
    before = copy.deepcopy(target_plan)
    with pytest.raises(AnalysisSpanPlanError, match="lost or merged"):
        validate_target_analysis_span_markers(target_plan, target_events)
    assert target_plan == before


def test_target_marker_validation_requires_exact_project_code_and_sample() -> None:
    source_plan = read_source_analysis_span_plan(_event_plan())
    target_plan = realize_target_analysis_span_plan(
        source_plan, target_sfreq_hz=6, target_n_times=30, target_first_samp=50
    )
    assert target_plan["spans"][0]["oddball_marker_code"] == 55
    validate_target_analysis_span_markers(target_plan, np.asarray([[55, 0, 55]]))
    for events in (
        np.ma.array([[55, 0, 55]], mask=[[False, False, True]]),
        [[55, 0, 55], [70, 0, True]],
        [[55, 0, 55], [70, 0, 2**63]],
        np.asarray([[55, 0, 55, 90]]),
    ):
        with pytest.raises(AnalysisSpanPlanError, match="integer|shape"):
            validate_target_analysis_span_markers(target_plan, events)
    for events in (np.asarray([[55, 0, 54]]), np.asarray([[56, 0, 55]])):
        with pytest.raises(AnalysisSpanPlanError, match="was not shifted"):
            validate_target_analysis_span_markers(target_plan, events)


def test_target_realization_rejects_fractional_duration_and_upsampling() -> None:
    source_plan = read_source_analysis_span_plan(_event_plan())
    with pytest.raises(AnalysisSpanPlanError, match="exact whole number"):
        realize_target_analysis_span_plan(
            source_plan, target_sfreq_hz=1.25, target_n_times=6, target_first_samp=0
        )
    with pytest.raises(AnalysisSpanPlanError, match="non-upsampled"):
        realize_target_analysis_span_plan(
            source_plan, target_sfreq_hz=24, target_n_times=120, target_first_samp=0
        )
