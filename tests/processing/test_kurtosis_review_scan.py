from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from threading import Barrier, Event, get_ident
from types import SimpleNamespace

import numpy as np
import pytest

from Main_App.io.eeg_geometry import BIOSEMI64_CHANNELS, BIOSEMI64_MONTAGE_ID
from Main_App.processing import kurtosis_review_scan as scan_module
from Main_App.processing.kurtosis_qc import (
    KURTOSIS_DECISION_APPROVE,
    build_kurtosis_review_decision,
)
from Main_App.processing.kurtosis_review_scan import (
    KURTOSIS_REVIEW_FILE_STATUS_ERROR,
    KURTOSIS_REVIEW_FILE_STATUS_REVIEW_REQUIRED,
    KURTOSIS_REVIEW_FILE_STATUS_SKIPPED,
    KURTOSIS_REVIEW_PENDING_NEW,
    KURTOSIS_REVIEW_PENDING_STALE,
    KURTOSIS_REVIEW_SKIP_ALL_CONDITIONS_EXCLUDED,
    KURTOSIS_REVIEW_SKIP_RECORDING_EXCLUDED,
    reconcile_kurtosis_review_decisions,
    scan_kurtosis_review,
)
from Main_App.projects import EXPECTED_CYCLES_SOURCE_MANUAL, FrequencyProtocol
from Main_App.workers import mp_env
from Main_App.workers.review_resource_budget import ReviewMemorySnapshot


class _FakeRaw:
    def __init__(self) -> None:
        self.info = {"sfreq": 100.0}
        self.n_times = 1_000
        self.first_samp = 0
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _fingerprint(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()


def _protocol() -> FrequencyProtocol:
    return FrequencyProtocol.from_recurrence(
        10,
        5,
        expected_analyzed_oddball_cycles=10,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )


def _settings(**updates: object) -> dict[str, object]:
    result: dict[str, object] = {
        "frequency_protocol": _protocol(),
        "ref_channel1": "EXG1",
        "ref_channel2": "EXG2",
        "stim_channel": "Status",
        "max_idx_keep": 64,
        "reject_thresh": 5.0,
        "removed_electrode_detection_mode": "manual",
        "manual_removed_electrodes_enabled": True,
        "manual_removed_electrodes": {"P01": ["Fp2"]},
    }
    result.update(updates)
    return result


def _info(path, participant: str, recording: str | None = None):  # noqa: ANN001
    return SimpleNamespace(
        path=path,
        subject_id=participant,
        recording_id=recording,
        session_id="session-1" if recording else None,
        session_label="Visit 1" if recording else None,
        visit_index=1 if recording else None,
    )


def _source_plan(*conditions: str) -> dict[str, object]:
    return {
        "spans": [
            {"condition_label": condition, "occurrence_key": f"{index}:1"}
            for index, condition in enumerate(conditions, start=1)
        ]
    }


def _prepared(
    *,
    condition: str = "Objects",
    ready: bool = False,
    raw_kurtosis: float = 12.25,
) -> dict[str, object]:
    channel = BIOSEMI64_CHANNELS[0]
    channel_evidence: dict[str, object] = {
        "channel": channel,
        "raw_kurtosis": raw_kurtosis,
        "signed_z": -6.125,
        "threshold": 5.0,
        "exceeds_threshold": True,
        "validity": "valid",
        "validity_reason": None,
    }
    channel_evidence["fingerprint"] = _fingerprint(channel_evidence)
    evidence: dict[str, object] = {
        "method_version": "eeglab_inspired_trimmed_kurtosis_v1",
        "corroborator_registry_version": "kurtosis_corroborators_v1_empty",
        "scoring_scope": {
            "analysis_span_fingerprint": "b" * 64,
            "occurrences": [
                {
                    "condition_label": condition,
                    "repetition_index": 0,
                    "occurrence_key": "2:0",
                }
            ],
        },
        "channels": [channel_evidence],
    }
    evidence["fingerprint"] = _fingerprint(evidence)
    return {
        "evidence": evidence,
        "decision_plan": {
            "ready_for_interpolation": ready,
            "blocking_reasons": [] if ready else [f"review_required:{channel}"],
            "channel_decisions": (
                []
                if ready
                else [
                    {
                        "channel": channel,
                        "state": "review_required",
                        "corroborator_assessments": [
                            {
                                "eligible": False,
                                "reason": "method_not_registered",
                                "finding": {
                                    "method_id": "experimental_detector",
                                    "method_version": "v1",
                                    "authority": "review_only",
                                },
                            }
                        ],
                    }
                ]
            ),
        },
        "signal_preview": {
            "unit": "uV",
            "source_sample_count": 501,
            "channels": {channel: [-2.0, 0.5, None, 3.0]},
        },
    }


def _configure_active_scan(
    monkeypatch,
    *,
    loaded_raws: list[_FakeRaw],
    prepared: dict[str, object] | None = None,
) -> dict[str, object]:
    captured: dict[str, object] = {}

    def _load(_app, filepath: str, **kwargs):  # noqa: ANN001
        captured.setdefault("loader_calls", []).append((filepath, kwargs))
        raw = _FakeRaw()
        loaded_raws.append(raw)
        return raw

    monkeypatch.setattr(scan_module.load_utils, "load_eeg_file", _load)
    monkeypatch.setattr(
        scan_module,
        "validate_loaded_geometry",
        lambda raw, contract, **kwargs: captured.setdefault("geometry", (raw, contract)),
    )
    monkeypatch.setattr(
        scan_module,
        "_find_raw_events",
        lambda raw, *, stim_channel: ([[0, 0, 1]], "stim"),
    )
    monkeypatch.setattr(
        scan_module,
        "validate_source_analysis_span_context",
        lambda **kwargs: _source_plan("Faces", "Objects"),
    )

    def _validate_plan(**kwargs):  # noqa: ANN003
        captured["validated_plan"] = kwargs
        return _source_plan("Faces", "Objects")

    monkeypatch.setattr(scan_module, "validate_source_analysis_span_plan", _validate_plan)

    def _restrict(plan, *, excluded_condition_labels, exclusion_scope):  # noqa: ANN001
        captured["excluded_conditions"] = tuple(excluded_condition_labels)
        captured["exclusion_scope"] = dict(exclusion_scope)
        excluded = {value.casefold() for value in excluded_condition_labels}
        return {"spans": [row for row in plan["spans"] if row["condition_label"].casefold() not in excluded]}

    monkeypatch.setattr(
        scan_module,
        "restrict_source_analysis_span_plan_by_condition",
        _restrict,
    )

    def _prepare(raw, params, log_func, filename, *, direct_bad_channels, copy_raw):  # noqa: ANN001
        captured["prepare"] = {
            "raw": raw,
            "params": params,
            "filename": filename,
            "direct_bad_channels": tuple(direct_bad_channels),
            "copy_raw": copy_raw,
        }
        log_func("prepared")
        return prepared or _prepared()

    monkeypatch.setattr(scan_module, "prepare_kurtosis_review_evidence", _prepare)
    return captured


@pytest.mark.parametrize("ram_preload", [False, True])
def test_scan_validates_raw_and_limits_evidence_to_current_conditions(
    tmp_path,
    monkeypatch,
    ram_preload,
) -> None:
    path = (tmp_path / "P01_visit-1.bdf").resolve()
    path.touch()
    loaded: list[_FakeRaw] = []
    captured = _configure_active_scan(monkeypatch, loaded_raws=loaded)
    progress: list[tuple[str, int, int]] = []

    scan = scan_kurtosis_review(
        [_info(path, "P01", "P01__visit-1")],
        _settings(
            manual_excluded_participant_conditions={"p01": ["faces"]},
            experimental_ram_preload=ram_preload,
        ),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {"reviewed": True}},
        raw_channel_qc_by_recording={
            "p01__VISIT-1": {
                "candidate_sources": {"fp1": ["high_amplitude"]},
                "high_amplitude_channels": ["FP1"],
                "spatial_outlier_channels": ["Fp1"],
                "transient_high_amplitude_channels": ["fP1"],
                "transient_review_findings": [
                    {
                        "channel": "FP1",
                        "condition_label": "Objects",
                        "occurrence": 0,
                        "category": "high_amplitude",
                    }
                ],
            }
        },
        progress=lambda message, completed, total: progress.append((message, completed, total)),
    )

    assert scan.cancelled is False
    assert not scan.errors
    assert len(scan.results) == 1
    result = scan.results[0]
    assert result.status == KURTOSIS_REVIEW_FILE_STATUS_REVIEW_REQUIRED
    assert result.analyzed_conditions == ("Objects",)
    assert result.review_required_channels == (BIOSEMI64_CHANNELS[0],)
    item = result.review_items[0]
    assert item.occurrence_summary == "Objects (occurrence 1)"
    assert item.raw_kurtosis == 12.25
    assert item.signed_normalized_score == -6.125
    assert item.corroborator_summary == ("None approved; experimental_detector v1: method_not_registered")
    assert item.display_only_channel_health == (
        "Candidate sources: high amplitude",
        "Channel flags: persistent high amplitude, persistent spatial outlier, transient high amplitude",
        "Transient flag: high amplitude in Objects occurrence 1",
    )
    assert item.display_only_channel_health_summary.endswith("review-only; not an approved corroborator")
    assert all(not state.eligible for state in item.corroborator_states)
    assert item.signal_preview == (-2.0, 0.5, None, 3.0)
    assert captured["excluded_conditions"] == ("Faces",)
    assert captured["exclusion_scope"] == {
        "participant_id": "P01",
        "recording_id": "P01__visit-1",
    }
    assert captured["validated_plan"]["recording_id"] == "P01__visit-1"
    assert captured["prepare"]["direct_bad_channels"] == ("Fp2",)
    assert captured["prepare"]["copy_raw"] is False
    assert captured["prepare"]["params"]["_fpvs_source_analysis_span_plan"] == {
        "spans": [{"condition_label": "Objects", "occurrence_key": "2:1"}]
    }
    assert "raw_channel_qc_by_recording" not in captured["prepare"]["params"]
    loader_kwargs = captured["loader_calls"][0][1]
    assert loader_kwargs["electrode_montage"] == BIOSEMI64_MONTAGE_ID
    assert loader_kwargs["first_n_channels"] == len(BIOSEMI64_CHANNELS)
    assert loader_kwargs.get("preload_in_memory", False) is ram_preload
    geometry_contract = captured["geometry"][1]
    assert geometry_contract.canonical_scalp_order == BIOSEMI64_CHANNELS
    assert geometry_contract.channel_limit == len(BIOSEMI64_CHANNELS)
    assert geometry_contract.load_reference_channels == ("EXG1", "EXG2")
    assert loaded[0].closed is True
    assert progress[-1] == (
        f"Finished kurtosis review scan for {path.name}",
        1,
        1,
    )


@pytest.mark.parametrize("exclusion_scope", ["participant", "recording"])
def test_scan_preserves_configured_exclusion_without_observed_onset(
    tmp_path, monkeypatch, exclusion_scope,
):
    path = tmp_path / "P01.bdf"
    path.touch()
    captured = _configure_active_scan(monkeypatch, loaded_raws=[])
    key = f"manual_excluded_{exclusion_scope}_conditions"
    identity = "P01" if exclusion_scope == "participant" else "P01__visit-1"
    scan = scan_kurtosis_review(
        [_info(path, "P01", "P01__visit-1")],
        _settings(**{key: {identity: ["Absent"]}}),
        event_map={"Faces": 1, "Objects": 2, "Absent": 3},
        reviewed_event_plans_by_file={str(path): {}},
    )
    assert not scan.errors
    assert scan.results[0].analyzed_conditions == ("Faces", "Objects")
    assert captured["excluded_conditions"] == ("Absent",)
    assert captured["prepare"]["params"]["_fpvs_source_analysis_span_plan"] == _source_plan("Faces", "Objects")


def test_scan_all_observed_excluded_with_additional_absent_exclusion_skips_load(tmp_path, monkeypatch):
    path = tmp_path / "P01.bdf"
    path.touch()
    loaded = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded)
    scan = scan_kurtosis_review(
        [_info(path, "P01")],
        _settings(manual_excluded_participant_conditions={"P01": ["Faces", "Objects", "Absent"]}),
        event_map={"Faces": 1, "Objects": 2, "Absent": 3},
        reviewed_event_plans_by_file={str(path): {}},
    )
    assert not scan.errors
    assert scan.results[0].skip_reason == KURTOSIS_REVIEW_SKIP_ALL_CONDITIONS_EXCLUDED
    assert not loaded


def test_mapped_scan_preserves_absent_exclusion_with_empty_global_event_map(tmp_path, monkeypatch):
    path = tmp_path / "P01.bdf"
    path.touch()
    captured = _configure_active_scan(monkeypatch, loaded_raws=[])
    labels = {"faces": "Faces", "objects": "Objects", "absent": "Absent"}
    protocol = _protocol().with_condition_trigger_maps({
        "schema_version": "1.0",
        "canonical_conditions": {key: {"label": label} for key, label in labels.items()},
        "profiles": {"source": {"conditions": {key: {"onset_code": index, "oddball_code": index + 50}
                                                   for index, key in enumerate(labels, 1)}}},
        "recording_assignments": {"P01__visit-1": "source"},
    })
    scan = scan_kurtosis_review(
        [_info(path, "P01", "P01__visit-1")],
        _settings(frequency_protocol=protocol, manual_excluded_participant_conditions={"P01": ["Absent"]}),
        event_map={}, reviewed_event_plans_by_file={str(path): {}},
    )
    assert not scan.errors
    assert scan.results[0].analyzed_conditions == ("Faces", "Objects")
    assert captured["excluded_conditions"] == ("Absent",)
    assert captured["prepare"]["params"]["_fpvs_source_analysis_span_plan"] == _source_plan("Faces", "Objects")


@pytest.mark.parametrize("prefetch_hit", [True, False])
def test_scan_adopts_preload_without_reloading_and_keeps_current_choices(tmp_path, monkeypatch, prefetch_hit):
    path = tmp_path / "P01.bdf"
    path.touch()
    loaded = []
    captured = _configure_active_scan(monkeypatch, loaded_raws=loaded)
    raw = _FakeRaw()
    releases = []
    settings = _settings(manual_excluded_participant_conditions={"P01": ["Faces"]})

    def take(current_path, *, settings: dict, should_cancel):
        assert current_path == path
        assert settings["manual_excluded_participant_conditions"] == {"P01": ["Faces"]}
        return raw if prefetch_hit else None

    def release(owned):
        releases.append(owned)
        owned.close()

    result = scan_kurtosis_review(
        [_info(path, "P01")], settings, event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {}},
        source_prefetch=SimpleNamespace(take=take, release=release, begin_consumption=lambda: False),
    )
    assert not result.errors
    assert result.results[0].analyzed_conditions == ("Objects",)
    assert captured["prepare"]["direct_bad_channels"] == ("Fp2",)
    assert len(loaded) == (0 if prefetch_hit else 1)
    assert releases == ([raw] if prefetch_hit else [])
    assert captured["prepare"]["raw"].closed


@pytest.mark.parametrize("loading", [True, False])
def test_active_prefetch_shares_foreground_concurrency_budget(tmp_path, monkeypatch, loading):
    _ample_scan_resources(monkeypatch)
    path = tmp_path / "P01.bdf"
    path.touch()
    _configure_active_scan(monkeypatch, loaded_raws=[])
    limits = []

    def workers(_infos, requested):
        limits.append(requested)
        return 1

    monkeypatch.setattr(scan_module, "_review_worker_count", workers)
    source = SimpleNamespace(
        begin_consumption=lambda: loading,
        take=lambda *_args, **_kwargs: None,
    )
    result = scan_kurtosis_review(
        [_info(path, "P01")], _settings(), event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {}}, source_prefetch=source, max_workers=2,
    )
    assert not result.errors
    assert limits == [1 if loading else 2]


@pytest.mark.parametrize("limit", ["tier", "explicit", "project"])
def test_one_worker_tier_releases_active_prefetch_before_loading(tmp_path, monkeypatch, limit):
    _ample_scan_resources(monkeypatch)
    if limit == "tier":
        monkeypatch.setattr(mp_env, "cgroup_limits", lambda: (None, 8 * 1024**3, 7 * 1024**3))
    path = tmp_path / "P01.bdf"
    path.touch()
    order = []
    captured = _configure_active_scan(monkeypatch, loaded_raws=[])
    native_load = scan_module.load_utils.load_eeg_file

    def load(*args, **kwargs):
        order.append("scan")
        return native_load(*args, **kwargs)

    monkeypatch.setattr(scan_module.load_utils, "load_eeg_file", load)
    source = SimpleNamespace(begin_consumption=lambda: True, close=lambda: order.append("close"))
    result = scan_kurtosis_review(
        [_info(path, "P01")], _settings(max_workers=1 if limit == "project" else 8),
        event_map={"Faces": 1, "Objects": 2}, reviewed_event_plans_by_file={str(path): {}},
        source_prefetch=source, max_workers={"tier": 8, "explicit": 1, "project": None}[limit],
    )
    assert not result.errors
    assert order == ["close", "scan"]
    assert captured["prepare"]["raw"].closed


@pytest.mark.parametrize("failure", ["cancel", "geometry", "preprocessing"])
def test_scan_releases_preloaded_source_on_every_interrupted_path(tmp_path, monkeypatch, failure):
    path = tmp_path / "P01.bdf"
    path.touch()
    loaded = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded)
    raw = _FakeRaw()
    taken, released = [], []

    def take(*_args, **_kwargs):
        taken.append(raw)
        return raw

    def fail(*_args, **_kwargs):
        raise ValueError("current input rejected")

    def release(owned):
        released.append(owned)
        owned.close()

    if failure == "geometry":
        monkeypatch.setattr(scan_module, "validate_loaded_geometry", fail)
    if failure == "preprocessing":
        monkeypatch.setattr(scan_module, "prepare_kurtosis_review_evidence", fail)
    scan = scan_kurtosis_review(
        [_info(path, "P01")], _settings(), event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {}},
        source_prefetch=SimpleNamespace(take=take, release=release, begin_consumption=lambda: False),
        should_cancel=lambda: failure == "cancel" and bool(taken),
    )
    assert scan.cancelled if failure == "cancel" else scan.errors
    assert released == [raw]
    assert raw.closed
    assert loaded == []


@pytest.mark.parametrize("source_changed", [True, False])
def test_scan_reuses_owned_source_and_checkpoint_digests_and_rejects_content_mismatch(
    tmp_path, monkeypatch, source_changed,
):
    from Main_App.processing import qc_signal_view

    path = tmp_path / "P01.bdf"
    path.write_bytes(b"original source")
    identity = qc_signal_view.source_content_identity(path)
    prepared = _prepared()
    prepared["signal_preview"]["signal_view"] = {
        "checkpoint_source_identity": {**identity, "sha256": "changed"} if source_changed else identity,
    }
    loaded = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded, prepared=prepared)
    raw = _FakeRaw()
    observed = []

    def owned_identity(owned):
        observed.append(owned)
        assert not owned.closed
        return dict(identity)

    def duplicate_hash(*_args, **_kwargs):
        raise AssertionError("Established source digests should be reused without extra file reads")

    monkeypatch.setattr(qc_signal_view, "source_content_identity", duplicate_hash)
    prefetch = SimpleNamespace(
        begin_consumption=lambda: False, take=lambda *_args, **_kwargs: raw,
        source_content_identity_for=owned_identity, release=lambda owned: owned.close(),
    )
    scan = scan_kurtosis_review(
        [_info(path, "P01")], _settings(), event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {}}, source_prefetch=prefetch,
    )
    assert observed == [raw]
    assert raw.closed
    assert loaded == []
    if source_changed:
        assert scan.results[0].status == KURTOSIS_REVIEW_FILE_STATUS_ERROR
        assert "Recording changed" in scan.results[0].error
    else:
        assert not scan.errors
        assert scan.results[0].source_identity == identity
        assert scan.review_items[0].signal_view["source_identity"] == identity


@pytest.mark.parametrize("copy_raw", [True, False])
@pytest.mark.parametrize("fails", [True, False])
def test_review_preparation_preserves_default_copy_and_owned_input_lifetime(
    monkeypatch,
    copy_raw,
    fails,
) -> None:
    from Main_App.processing import preprocess as preprocess_module

    class Raw:
        def __init__(self):
            self.ch_names = ["Fp1"]
            self.info = {"bads": []}
            self.copies = []
            self.loaded = False
            self.closed = False

        def copy(self):
            child = Raw()
            self.copies.append(child)
            return child

        def load_data(self):
            self.loaded = True

        def close(self):
            self.closed = True

    def prepare(raw, params, *_args):
        assert raw.loaded
        assert raw.info["bads"] == ["Fp1"]
        if fails:
            raise RuntimeError("synthetic preparation error")
        params["_fpvs_kurtosis_qc_evidence"] = {"unchanged": True}
        params["_fpvs_kurtosis_decision_plan"] = {"ready_for_interpolation": True}
        return raw, 0

    monkeypatch.setattr(preprocess_module, "perform_preprocessing", prepare)
    source = Raw()
    kwargs = {} if copy_raw else {"copy_raw": False}
    if fails:
        with pytest.raises(RuntimeError, match="synthetic preparation error"):
            preprocess_module.prepare_kurtosis_review_evidence(
                source,
                {},
                lambda _message: None,
                direct_bad_channels=["Fp1"],
                **kwargs,
            )
    else:
        result = preprocess_module.prepare_kurtosis_review_evidence(
            source,
            {},
            lambda _message: None,
            direct_bad_channels=["Fp1"],
            **kwargs,
        )
        assert result["evidence"] == {"unchanged": True}
    assert source.closed is False
    if copy_raw:
        assert source.info["bads"] == []
        assert len(source.copies) == 1
        assert source.copies[0].closed is True
    else:
        assert source.info["bads"] == ["Fp1"]
        assert source.copies == []


@pytest.mark.parametrize("outcome", ["cancel", "preparation_failure", "load_failure"])
def test_worker_releases_owned_preload_on_early_exit(tmp_path, monkeypatch, outcome):
    from Main_App.io import memmap_paths
    from Main_App.workers import kurtosis_review_process as pool

    source = tmp_path / "P01.bdf"
    source.write_bytes(b"recording")
    monkeypatch.setattr(memmap_paths.tempfile, "gettempdir", lambda: str(tmp_path))
    worker_dir = memmap_paths.process_memmap_directory()
    unrelated = worker_dir / "unrelated.dat"
    unrelated.write_bytes(b"sibling")
    loaded = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded)
    cancel = Event()
    monkeypatch.setattr(pool, "_WORKER_CANCEL", cancel)
    maps = []
    requested_paths = []

    def load(_app, _path, *, preload_path, raise_on_error, **_kwargs):
        assert raise_on_error and not preload_path.exists()
        assert preload_path.parent.parent == worker_dir
        requested_paths.append(preload_path)
        if outcome == "load_failure":
            preload_path.write_bytes(b"incomplete preload")
            raise OSError("Synthetic native scratch write failure")
        raw = _FakeRaw()
        raw._data = np.memmap(preload_path, mode="w+", dtype=np.float64, shape=(2, 12))
        maps.append(raw._data._mmap)
        loaded.append(raw)
        if outcome == "cancel":
            cancel.set()
        return raw

    def fail_after_replacing_data(raw, *_args, **_kwargs):
        raw._data = np.array(raw._data)
        raise RuntimeError("Synthetic preparation failure")

    monkeypatch.setattr(scan_module.load_utils, "load_eeg_file", load)
    if outcome == "preparation_failure":
        monkeypatch.setattr(scan_module, "prepare_kurtosis_review_evidence", fail_after_replacing_data)

    scan = pool._run_one_review(
        _info(source, "P01"), _settings(), {"Faces": 1, "Objects": 2},
        {str(source): {}}, None,
    )

    assert len(requested_paths) == 1 and not requested_paths[0].parent.exists()
    assert all(raw.closed for raw in loaded)
    assert all(mmap.closed for mmap in maps)
    assert unrelated.read_bytes() == b"sibling"
    assert source.read_bytes() == b"recording"
    if outcome == "cancel":
        assert scan.cancelled and not scan.results
    else:
        assert not scan.cancelled and len(scan.errors) == 1
        expected = "native scratch write" if outcome == "load_failure" else "preparation failure"
        assert expected in scan.errors[0].error


def _ample_scan_resources(monkeypatch):
    monkeypatch.setattr(mp_env.os, "process_cpu_count", lambda: 8, raising=False)
    monkeypatch.setattr(mp_env.psutil, "Process", lambda: SimpleNamespace(cpu_affinity=lambda: range(8)))
    monkeypatch.setattr(mp_env, "cgroup_limits", lambda: (None, None, None))
    monkeypatch.setattr(
        scan_module.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=128 * 1024**3, available=64 * 1024**3),
    )
    monkeypatch.setattr(scan_module, "probe_memory_snapshot", lambda: ReviewMemorySnapshot(
        128 * 1024**3, 64 * 1024**3, 64 * 1024**3, True,
    ))


def test_parallel_scan_preserves_exact_evidence_order_and_callback_thread(tmp_path, monkeypatch):
    _ample_scan_resources(monkeypatch)
    paths = [(tmp_path / f"P0{index}.bdf").resolve() for index in (1, 2)]
    for path in paths:
        path.touch()
    infos = [_info(path, path.stem) for path in paths]
    loaded = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded)
    kwargs = {
        "event_map": {"Faces": 1, "Objects": 2},
        "reviewed_event_plans_by_file": {str(path): {"reviewed": True} for path in paths},
    }
    sequential = scan_kurtosis_review(infos, _settings(), max_workers=1, **kwargs)
    original_prepare = scan_module.prepare_kurtosis_review_evidence
    both_preparing = Barrier(2)
    worker_threads = set()

    def prepare(*args, **prepare_kwargs):
        worker_threads.add(get_ident())
        both_preparing.wait(timeout=5)
        return original_prepare(*args, **prepare_kwargs)

    monkeypatch.setattr(scan_module, "prepare_kurtosis_review_evidence", prepare)
    calling_thread = get_ident()
    updates = []

    def progress(message, completed, total):
        assert get_ident() == calling_thread
        updates.append((message, completed, total))

    parallel = scan_kurtosis_review(infos, _settings(), max_workers=2, progress=progress, **kwargs)
    assert parallel == sequential
    assert len(worker_threads) == 2
    assert calling_thread not in worker_threads
    assert all(raw.closed for raw in loaded)
    assert [completed for _, completed, _ in updates] == sorted(completed for _, completed, _ in updates)
    assert updates[-1][1:] == (2, 2)


def test_parallel_cancel_closes_inflight_raw_without_starting_more_files(tmp_path, monkeypatch):
    _ample_scan_resources(monkeypatch)
    paths = [(tmp_path / f"P0{index}.bdf").resolve() for index in (1, 2, 3)]
    for path in paths:
        path.touch()
    loaded = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded)
    original_prepare = scan_module.prepare_kurtosis_review_evidence
    both_preparing = Barrier(2)
    can_cancel = Event()
    release = Event()
    calling_thread = get_ident()

    def prepare(*args, **kwargs):
        both_preparing.wait(timeout=5)
        can_cancel.set()
        assert release.wait(timeout=5)
        return original_prepare(*args, **kwargs)

    def cancel():
        assert get_ident() == calling_thread
        if can_cancel.is_set():
            release.set()
            return True
        return False

    monkeypatch.setattr(scan_module, "prepare_kurtosis_review_evidence", prepare)
    excluded_path = tmp_path / "excluded" / paths[0].name
    statuses = []
    scan = scan_kurtosis_review(
        [*[_info(path, path.stem) for path in paths], _info(excluded_path, "excluded")],
        _settings(manual_excluded_participants=["excluded"]),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {"reviewed": True} for path in paths},
        should_cancel=cancel,
        status_progress=statuses.append,
        max_workers=2,
    )
    assert scan.cancelled is True
    assert len(loaded) == 2
    assert all(raw.closed for raw in loaded)
    assert all(result.path != paths[2] for result in scan.results)
    assert scan.results[-1].path == excluded_path
    assert scan.results[-1].status == KURTOSIS_REVIEW_FILE_STATUS_SKIPPED
    _assert_progress_partition(statuses, 4)
    assert statuses[-1].excluded_count == 1


def test_parallel_scan_respects_memory_cpu_and_memmap_collision_limits(tmp_path, monkeypatch):
    _ample_scan_resources(monkeypatch)
    paths = [(tmp_path / name).resolve() for name in ("P01.bdf", "P02.bdf")]
    for path in paths:
        path.touch()
    infos = [_info(path, path.stem) for path in paths]
    assert scan_module._review_worker_count(infos, None) == 2
    assert scan_module._review_worker_count(infos, 10) == 2
    assert scan_module._review_worker_count(infos, 1) == 1
    collision = [_info(paths[0], "P01"), _info(tmp_path / "other" / "p01.bdf", "P02")]
    assert scan_module._review_worker_count(collision, 2) == 1
    monkeypatch.setattr(mp_env.os, "process_cpu_count", lambda: 1)
    assert scan_module._review_worker_count(infos, 2) == 1
    monkeypatch.setattr(mp_env.os, "process_cpu_count", lambda: 8)
    monkeypatch.setattr(mp_env, "cgroup_limits", lambda: (None, 8 * 1024**3, 7 * 1024**3))
    assert scan_module._review_worker_count(infos, 2) == 1
    monkeypatch.setattr(mp_env, "cgroup_limits", lambda: (None, None, None))
    monkeypatch.setattr(
        scan_module.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=128 * 1024**3, available=3 * 1024**3),
    )
    assert scan_module._review_worker_count(infos, 2) == 1


@pytest.mark.parametrize("during_probe", [False, True])
def test_thread_review_cancellation_stops_new_admissions(tmp_path, monkeypatch, during_probe):
    infos = [_info(tmp_path / f"P{i}.bdf", f"P{i}") for i in range(4)]
    requested = Event()
    started = []

    def scan(jobs, *_args, **_kwargs):
        started.append(jobs[0])
        return scan_module.KurtosisReviewScan(())

    def snapshot():
        if during_probe:
            requested.set()
        gib = 1024**3
        return ReviewMemorySnapshot(16 * gib, 12 * gib, 12 * gib, True)

    monkeypatch.setattr(scan_module, "_review_thread_credit", lambda _path: 1024**3)
    monkeypatch.setattr(scan_module, "probe_memory_snapshot", snapshot)
    monkeypatch.setattr(scan_module, "_scan_kurtosis_review_serial", scan)
    result = scan_module._scan_review_parallel(
        infos, _settings(), event_map={"Objects": 2}, reviewed_event_plans_by_file=None,
        raw_channel_qc_by_recording=None, progress=None, should_cancel=requested.is_set, max_workers=2,
        result_progress=lambda *_args: requested.set(),
    )
    assert result.cancelled
    assert {job.path for job in started} == {info.path for info in infos[:1 if during_probe else 2]}


@pytest.mark.parametrize("limited", ["physical", "commit"])
def test_thread_review_rechecks_headroom_before_replacing_completed_job(tmp_path, monkeypatch, limited):
    _ample_scan_resources(monkeypatch)
    paths = [tmp_path / f"P0{index}.bdf" for index in (1, 2, 3)]
    for path in paths:
        path.touch()
    infos = [_info(path, path.stem) for path in paths]
    both_started = Barrier(2)
    release_second = Event()
    pressure_seen = []
    waiting_for_headroom = False
    native_wait = scan_module.wait

    def scan(jobs, *_args, **_kwargs):
        if jobs[0] in infos[:2]:
            both_started.wait(timeout=5)
        if jobs[0] is infos[1]:
            assert release_second.wait(timeout=5)
        if jobs[0] is infos[2]:
            assert release_second.is_set()
        return scan_module.KurtosisReviewScan(())

    def result_complete(index, _results):
        nonlocal waiting_for_headroom
        if index == 0:
            waiting_for_headroom = True

    def snapshot():
        gib = 1024**3
        if not waiting_for_headroom:
            return ReviewMemorySnapshot(128 * gib, 64 * gib, 64 * gib, True)
        pressure_seen.append(True)
        return ReviewMemorySnapshot(
            128 * gib, (9 if limited == "physical" else 64) * gib, (9 if limited == "commit" else 64) * gib, True,
        )

    def wait_for_workers(futures, **kwargs):
        if pressure_seen and not release_second.is_set():
            release_second.set()
            assert len(futures) == 1
        return native_wait(futures, **kwargs)

    monkeypatch.setattr(scan_module, "_scan_kurtosis_review_serial", scan)
    monkeypatch.setattr(scan_module, "probe_memory_snapshot", snapshot)
    monkeypatch.setattr(scan_module, "wait", wait_for_workers)
    assert not scan_module._scan_review_parallel(
        infos, _settings(), event_map={"Objects": 2}, reviewed_event_plans_by_file=None,
        raw_channel_qc_by_recording=None, progress=None, should_cancel=None, max_workers=2,
        result_progress=result_complete,
    ).cancelled
    assert pressure_seen


@pytest.mark.parametrize("excluded", [False, True])
@pytest.mark.parametrize("rejected", [False, True])
def test_auto_detector_uses_current_spans_and_direct_authority(tmp_path, monkeypatch, excluded, rejected):
    path = (tmp_path / "P01.bdf").resolve()
    path.touch()
    loaded = []
    captured = _configure_active_scan(monkeypatch, loaded_raws=loaded)
    monkeypatch.setattr(scan_module, "relative_spans_from_plan", lambda _plan: ((10, 500),))

    def current_raw_qc(raw, settings, *, filename, analysis_spans):
        assert raw is loaded[0]
        assert settings["_fpvs_manual_removed_electrodes"] == ["Fp2"]
        assert filename == path.name
        assert analysis_spans == ((10, 500),)
        return SimpleNamespace(excluded=excluded, channels_to_interpolate=("Fp2", "AF7"))

    monkeypatch.setattr(scan_module, "evaluate_raw_channel_qc", current_raw_qc)
    review = {"original_auto_flagged": ["AF7"], "rejected_auto_flagged": ["af7"]}
    scan = scan_kurtosis_review(
        [_info(path, "P01")],
        _settings(removed_electrode_detection_mode="auto",
                  _fpvs_removed_electrode_review_by_pid={"P01" if rejected else "P02": review}),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {"reviewed": True}},
        raw_channel_qc_by_recording={"P01": {"low_variance_channels": ["O2"]}},
    )
    assert not scan.errors
    assert loaded[0].closed
    if excluded:
        assert scan.results[0].skip_reason == scan_module.KURTOSIS_REVIEW_SKIP_RAW_QC_EXCLUDED
        assert "prepare" not in captured
    else:
        assert captured["prepare"]["direct_bad_channels"] == (("Fp2",) if rejected else ("Fp2", "AF7"))


def test_scan_skips_fully_excluded_recordings_and_condition_sets(
    tmp_path,
    monkeypatch,
) -> None:
    participant_path = (tmp_path / "P01.bdf").resolve()
    condition_path = (tmp_path / "P02.bdf").resolve()
    participant_path.touch()
    condition_path.touch()
    monkeypatch.setattr(
        scan_module,
        "validate_source_analysis_span_context",
        lambda **kwargs: _source_plan("Faces", "Objects"),
    )
    monkeypatch.setattr(
        scan_module.load_utils,
        "load_eeg_file",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("excluded files must not load Raw")),
    )

    scan = scan_kurtosis_review(
        [_info(participant_path, "P01"), _info(condition_path, "P02")],
        _settings(
            manual_excluded_participants=["p01"],
            manual_excluded_participant_conditions={
                "P02": ["objects", "faces"],
            },
        ),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(condition_path): {"reviewed": True}},
    )

    assert [result.status for result in scan.results] == [
        KURTOSIS_REVIEW_FILE_STATUS_SKIPPED,
        KURTOSIS_REVIEW_FILE_STATUS_SKIPPED,
    ]
    assert [result.skip_reason for result in scan.results] == [
        KURTOSIS_REVIEW_SKIP_RECORDING_EXCLUDED,
        KURTOSIS_REVIEW_SKIP_ALL_CONDITIONS_EXCLUDED,
    ]


def test_scan_keeps_per_file_errors_and_continues(tmp_path, monkeypatch) -> None:
    first = (tmp_path / "P01.bdf").resolve()
    second = (tmp_path / "P02.bdf").resolve()
    first.touch()
    second.touch()
    loaded: list[_FakeRaw] = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded)
    original_loader = scan_module.load_utils.load_eeg_file

    def _load(app, filepath: str, **kwargs):  # noqa: ANN001
        if filepath == str(first):
            raise OSError("synthetic read failure")
        return original_loader(app, filepath, **kwargs)

    monkeypatch.setattr(scan_module.load_utils, "load_eeg_file", _load)

    scan = scan_kurtosis_review(
        [_info(first, "P01"), _info(second, "P02")],
        _settings(),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={
            str(first): {"reviewed": True},
            str(second): {"reviewed": True},
        },
    )

    assert scan.cancelled is False
    assert [result.status for result in scan.results] == [
        KURTOSIS_REVIEW_FILE_STATUS_ERROR,
        KURTOSIS_REVIEW_FILE_STATUS_REVIEW_REQUIRED,
    ]
    assert scan.results[0].error == "synthetic read failure"
    assert scan.errors == (scan.results[0],)
    assert loaded[0].closed is True


@pytest.mark.parametrize("phase", ["Loading ", "Checking removed electrodes", "Preprocessing "])
def test_cancellation_from_progress_skips_next_expensive_stage(tmp_path, monkeypatch, phase):
    path = tmp_path / "P01.bdf"
    path.touch()
    loaded = []
    captured = _configure_active_scan(monkeypatch, loaded_raws=loaded)
    cancelled = []

    def progress(message, *_):
        if message.startswith(phase):
            cancelled.append(message)

    monkeypatch.setattr(scan_module, "relative_spans_from_plan", lambda _plan: ((10, 500),))
    monkeypatch.setattr(scan_module, "evaluate_raw_channel_qc", lambda *a, **kw: pytest.fail("QC after cancellation"))
    settings = _settings(raw_signal_screening_enabled=False)
    if phase.startswith("Checking"):
        settings.update(removed_electrode_detection_mode="auto", auto_detect_removed_electrodes=True)
    result = scan_kurtosis_review(
        [_info(path, "P01")], settings, event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {}}, progress=progress,
        should_cancel=lambda: bool(cancelled),
    )
    assert cancelled and result.cancelled and not result.results
    assert len(loaded) == int(phase != "Loading ")
    assert all(raw.closed for raw in loaded)
    assert "prepare" not in captured


def test_scan_cancellation_is_cooperative_and_closes_loaded_raw(
    tmp_path,
    monkeypatch,
) -> None:
    path = (tmp_path / "P01.bdf").resolve()
    path.touch()
    loaded: list[_FakeRaw] = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded)

    scan = scan_kurtosis_review(
        [_info(path, "P01")],
        _settings(),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {"reviewed": True}},
        should_cancel=lambda: bool(loaded),
    )

    assert scan.cancelled is True
    assert scan.results == ()
    assert loaded[0].closed is True


def _review_payload_bits(scan):
    from Main_App.processing.preflight_qc_reuse import encode_evidence

    def path_values(value):
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, dict):
            return {key: path_values(item) for key, item in value.items()}
        if isinstance(value, tuple):
            return tuple(path_values(item) for item in value)
        if isinstance(value, list):
            return [path_values(item) for item in value]
        return value

    return encode_evidence([path_values(asdict(result)) for result in scan.results])


def _assert_progress_partition(updates, requested):
    assert updates
    for update in updates:
        assert update.eligible_total + update.excluded_count == requested
        assert 0 <= update.completed_eligible <= update.eligible_total
        assert 0 <= update.failed_count <= update.completed_eligible


@pytest.mark.parametrize("workers", [1, 2])
def test_eligible_only_scheduling_preserves_full_order_bits_and_progress(tmp_path, monkeypatch, workers):
    _ample_scan_resources(monkeypatch)
    first = tmp_path / "P01.bdf"
    second = tmp_path / "P02.bdf"
    first.touch()
    second.touch()
    duplicate_excluded = tmp_path / "excluded" / "p01.bdf"
    conditions_excluded = tmp_path / "P03.bdf"
    invalid = tmp_path / "missing-plan.bdf"
    infos = [
        _info(second, "P02"), _info(duplicate_excluded, "excluded"),
        _info(invalid, "invalid"), _info(first, "P01"),
        _info(conditions_excluded, "P03", "recording-03"),
    ]
    settings = _settings(
        manual_excluded_participants=["EXCLUDED"],
        manual_excluded_recording_conditions={"recording-03": ["Faces", "Objects"]},
        manual_excluded_participant_conditions={"P01": ["Faces"]},
    )
    plans = {str(path): {"reviewed": True} for path in (first, second, conditions_excluded)}
    loaded = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded)
    kwargs = dict(event_map={"Faces": 1, "Objects": 2}, reviewed_event_plans_by_file=plans)
    baseline = scan_module._scan_kurtosis_review_serial(infos, settings, **kwargs)
    expected_bits = _review_payload_bits(baseline)
    original_stat = type(first).stat

    def guarded_stat(path, *args, **kwargs):
        assert path not in (duplicate_excluded, conditions_excluded, invalid), "Non-runnable source reached file-size estimation"
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(type(first), "stat", guarded_stat)
    estimates = []
    original_estimator = scan_module._review_worker_count

    def estimate(eligible, requested):
        estimates.append(tuple(info.subject_id for info in eligible))
        return original_estimator(eligible, requested)

    monkeypatch.setattr(scan_module, "_review_worker_count", estimate)
    if workers == 2:
        both_preparing = Barrier(2)
        original_prepare = scan_module.prepare_kurtosis_review_evidence

        def prepare(*args, **kwargs):
            both_preparing.wait(timeout=5)
            return original_prepare(*args, **kwargs)

        monkeypatch.setattr(scan_module, "prepare_kurtosis_review_evidence", prepare)
    calling_thread = get_ident()
    statuses = []
    legacy = []

    def status(update):
        assert get_ident() == calling_thread
        statuses.append(update)

    actual = scan_kurtosis_review(
        infos, settings, max_workers=workers, status_progress=status,
        progress=lambda message, completed, total: legacy.append((message, completed, total)),
        **kwargs,
    )
    assert _review_payload_bits(actual) == expected_bits
    assert [result.participant_id for result in actual.results] == [info.subject_id for info in infos]
    assert estimates == [("P02", "P01")]
    assert all(raw.closed for raw in loaded)
    _assert_progress_partition(statuses, 5)
    assert statuses[0] == scan_module.KurtosisReviewProgress(3, 1, 2, 1)
    assert statuses[-1] == scan_module.KurtosisReviewProgress(3, 3, 2, 1)
    assert legacy[-1][1:] == (5, 5)
    assert [completed for _, completed, _ in legacy] == sorted(completed for _, completed, _ in legacy)


def test_all_excluded_needs_no_source_io_or_worker_estimate_and_stops_prefetch(tmp_path, monkeypatch):
    paths = [tmp_path / f"P0{index}.bdf" for index in (1, 2, 3)]
    began = []
    statuses = []

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Excluded recordings must not allocate workers or read source data")

    monkeypatch.setattr(scan_module, "_review_worker_count", forbidden)
    monkeypatch.setattr(scan_module.load_utils, "load_eeg_file", forbidden)
    from Main_App.processing import qc_signal_view
    monkeypatch.setattr(qc_signal_view, "source_content_identity", forbidden)
    monkeypatch.setattr(scan_module, "validate_source_analysis_span_context", lambda **_kwargs: _source_plan("Faces", "Objects"))
    source = SimpleNamespace(
        begin_consumption=lambda: began.append(True) or True,
        take=forbidden,
    )
    scan = scan_kurtosis_review(
        [_info(paths[0], "P01"), _info(paths[1], "P02", "recording-02"), _info(paths[2], "P03")],
        _settings(
            manual_excluded_participants=["p01"],
            manual_excluded_recordings=["RECORDING-02"],
            manual_excluded_participant_conditions={"P03": ["Faces", "Objects"]},
        ),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(paths[2]): {}},
        source_prefetch=source, status_progress=statuses.append,
    )
    assert began == [True]
    assert scan.cancelled is False
    assert [result.skip_reason for result in scan.results] == [
        KURTOSIS_REVIEW_SKIP_RECORDING_EXCLUDED,
        KURTOSIS_REVIEW_SKIP_RECORDING_EXCLUDED,
        KURTOSIS_REVIEW_SKIP_ALL_CONDITIONS_EXCLUDED,
    ]
    assert statuses == [scan_module.KurtosisReviewProgress(0, 0, 3)]


def test_active_excluded_prefetch_still_reserves_one_large_job_slot(tmp_path, monkeypatch):
    _ample_scan_resources(monkeypatch)
    paths = [tmp_path / f"P0{index}.bdf" for index in (1, 2)]
    for path in paths:
        path.touch()
    excluded = tmp_path / "excluded" / paths[0].name
    _configure_active_scan(monkeypatch, loaded_raws=[])
    began = []
    taken = []
    estimates = []
    original_estimator = scan_module._review_worker_count

    def estimate(infos, requested):
        estimates.append((tuple(info.subject_id for info in infos), requested))
        return original_estimator(infos, requested)

    monkeypatch.setattr(scan_module, "_review_worker_count", estimate)
    source = SimpleNamespace(
        begin_consumption=lambda: began.append(excluded) or True,
        take=lambda path, **_kwargs: taken.append(path) or None,
    )
    scan = scan_kurtosis_review(
        [_info(excluded, "excluded"), *[_info(path, path.stem) for path in paths]],
        _settings(manual_excluded_participants=["excluded"]),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {} for path in paths},
        source_prefetch=source, max_workers=2,
    )
    assert not scan.errors
    assert began == [excluded]
    assert taken == paths
    assert estimates == [(("P01", "P02"), 1)]


@pytest.mark.parametrize("plan", [None, {}, {"source_analysis_span_plan": {}}, {"source_analysis_span_plan": {"spans": []}}])
def test_all_condition_exclusion_does_not_hide_invalid_or_missing_metadata(tmp_path, monkeypatch, plan):
    path = tmp_path / "invalid-plan.bdf"
    statuses = []

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Invalid metadata needs neither a source read nor a numerical worker")

    monkeypatch.setattr(scan_module, "_review_worker_count", forbidden)
    monkeypatch.setattr(scan_module.load_utils, "load_eeg_file", forbidden)
    scan = scan_kurtosis_review(
        [_info(path, "P01")],
        _settings(manual_excluded_participant_conditions={"P01": ["Faces", "Objects"]}),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={} if plan is None else {str(path): plan},
        status_progress=statuses.append,
    )
    assert len(scan.errors) == 1
    assert scan.results[0].skip_reason is None
    assert statuses == [scan_module.KurtosisReviewProgress(1, 1, 0, 1)]


def test_metadata_cancellation_starts_no_source_work(tmp_path, monkeypatch):
    paths = [tmp_path / f"P0{index}.bdf" for index in (1, 2)]
    cancelled = False
    validated = []
    statuses = []

    def validate(**kwargs):
        nonlocal cancelled
        validated.append(kwargs)
        cancelled = True
        return _source_plan("Faces", "Objects")

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Cancelled metadata planning must not start source work")

    monkeypatch.setattr(scan_module, "validate_source_analysis_span_context", validate)
    monkeypatch.setattr(scan_module, "_review_worker_count", forbidden)
    monkeypatch.setattr(scan_module.load_utils, "load_eeg_file", forbidden)
    scan = scan_kurtosis_review(
        [_info(path, path.stem) for path in paths], _settings(),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {} for path in paths},
        should_cancel=lambda: cancelled, status_progress=statuses.append,
    )
    assert scan.cancelled is True
    assert scan.results == ()
    assert len(validated) == 1
    assert statuses == [scan_module.KurtosisReviewProgress(2, 0, 0)]


def test_runtime_raw_qc_skip_moves_to_excluded_without_counting_as_processed(tmp_path, monkeypatch):
    paths = [tmp_path / f"P0{index}.bdf" for index in (1, 2)]
    for path in paths:
        path.touch()
    loaded = []
    _configure_active_scan(monkeypatch, loaded_raws=loaded)
    monkeypatch.setattr(scan_module, "relative_spans_from_plan", lambda _plan: ((10, 500),))
    monkeypatch.setattr(
        scan_module, "evaluate_raw_channel_qc",
        lambda _raw, _settings, *, filename, analysis_spans: SimpleNamespace(
            excluded=filename == paths[0].name, channels_to_interpolate=(),
        ),
    )
    statuses = []
    scan = scan_kurtosis_review(
        [_info(path, path.stem) for path in paths],
        _settings(removed_electrode_detection_mode="auto", auto_detect_removed_electrodes=True),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {} for path in paths},
        max_workers=1, status_progress=statuses.append,
    )
    assert scan.results[0].skip_reason == scan_module.KURTOSIS_REVIEW_SKIP_RAW_QC_EXCLUDED
    assert scan.results[1].status == KURTOSIS_REVIEW_FILE_STATUS_REVIEW_REQUIRED
    assert statuses == [
        scan_module.KurtosisReviewProgress(2, 0, 0),
        scan_module.KurtosisReviewProgress(1, 0, 1),
        scan_module.KurtosisReviewProgress(1, 1, 1),
    ]
    assert all(raw.closed for raw in loaded)


@pytest.mark.parametrize("cancelled", [True, False])
def test_raw_review_diagnostic_cancellation_stops_before_prepare_but_optional_failure_does_not(
    tmp_path, monkeypatch, cancelled,
):
    from Main_App.processing import qc_review_diagnostics

    path = tmp_path / "P01.bdf"
    path.touch()
    loaded = []
    captured = _configure_active_scan(monkeypatch, loaded_raws=loaded)
    plan = _source_plan("Objects")
    plan["spans"][0].update(
        repetition_index=0,
        source_coordinates={"start_relative_sample": 100, "stop_relative_sample": 900},
    )
    monkeypatch.setattr(scan_module, "validate_source_analysis_span_plan", lambda **_kwargs: plan)

    def diagnose(*_args, **_kwargs):
        if cancelled:
            raise qc_review_diagnostics.QCReviewDiagnosticsCancelled("Cancelled during raw diagnostics")
        raise OSError("Optional diagnostics unavailable")

    monkeypatch.setattr(qc_review_diagnostics, "build_raw_qc_review_diagnostics", diagnose)
    scan = scan_kurtosis_review(
        [_info(path, "P01")], _settings(), event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {"reviewed": True}},
    )
    assert scan.cancelled is cancelled
    assert ("prepare" not in captured) is cancelled
    assert loaded and all(raw.closed for raw in loaded)
    if not cancelled:
        assert scan.results[0].source_identity["path"] == str(path.resolve())
        assert scan.results[0].review_diagnostics["status"] == "unavailable"
        assert scan.results[0].review_diagnostics["authority"] == "review_only"
        assert scan.results[0].review_diagnostics["source_identity"] == scan.results[0].source_identity


def test_clear_kurtosis_result_retains_review_only_diagnostics_without_scientific_flags(tmp_path, monkeypatch):
    from Main_App.processing import qc_review_diagnostics

    path = tmp_path / "P01.bdf"
    path.touch()
    _configure_active_scan(monkeypatch, loaded_raws=[], prepared=_prepared(ready=True))
    plan = _source_plan("Objects")
    plan["spans"][0].update(
        repetition_index=0,
        source_coordinates={"start_relative_sample": 100, "stop_relative_sample": 900},
    )
    monkeypatch.setattr(scan_module, "validate_source_analysis_span_plan", lambda **_kwargs: plan)
    report = {"authority": "review_only", "localized_events": [{"channel": "Fp1", "kind": "abrupt_jump"}]}
    monkeypatch.setattr(qc_review_diagnostics, "build_raw_qc_review_diagnostics", lambda *_args, **_kwargs: report)
    scan = scan_kurtosis_review(
        [_info(path, "P01")], _settings(), event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {"reviewed": True}},
    )
    result = scan.results[0]
    assert result.status == scan_module.KURTOSIS_REVIEW_FILE_STATUS_CLEAR
    assert result.review_items == ()
    assert result.review_diagnostics["localized_events"] is report["localized_events"]
    assert result.review_diagnostics["source_identity"]["path"] == str(path.resolve())
    assert result.decision_plan["ready_for_interpolation"] is True


@pytest.mark.parametrize("source_changed", [False, True])
@pytest.mark.parametrize("cache_hit", [False, True])
def test_raw_diagnostic_cache_never_skips_preparation_or_source_guard_and_defers_publication(
    tmp_path, monkeypatch, source_changed, cache_hit,
):
    from Main_App.processing import qc_review_diagnostics, qc_review_diagnostics_cache, qc_signal_view

    path = tmp_path / "P01.bdf"
    path.write_bytes(b"current source bytes")
    identity = qc_signal_view.source_content_identity(path)
    prepared = _prepared(ready=True)
    prepared["signal_preview"]["signal_view"] = {
        "checkpoint_source_identity": {**identity, "sha256": "changed"} if source_changed else identity,
    }
    loaded = []
    captured = _configure_active_scan(monkeypatch, loaded_raws=loaded, prepared=prepared)
    plan = _source_plan("Objects")
    plan["spans"][0].update(repetition_index=0, source_coordinates={"start_relative_sample": 100, "stop_relative_sample": 900})
    monkeypatch.setattr(scan_module, "validate_source_analysis_span_plan", lambda **_kwargs: plan)
    report = {"authority": "review_only", "localized_events": [{"channel": "Fp1", "kind": "abrupt_jump", "value": -0.0}]}
    key = object()
    calls = []
    monkeypatch.setattr(qc_review_diagnostics_cache, "build_raw_diagnostics_cache_key", lambda *_a, **_k: key)
    monkeypatch.setattr(qc_review_diagnostics_cache, "load_raw_diagnostics", lambda *_a, **_k: deepcopy(report) if cache_hit else None)

    def calculate(*_args, **_kwargs):
        calls.append("calculate")
        assert not cache_hit
        return deepcopy(report)

    def publish(observed_key, observed_report, **_kwargs):
        calls.append("publish")
        assert observed_key is key
        assert not loaded[0].closed
        assert "prepare" in captured and not source_changed
        assert observed_report == report

    monkeypatch.setattr(qc_review_diagnostics, "build_raw_qc_review_diagnostics", calculate)
    monkeypatch.setattr(qc_review_diagnostics_cache, "save_raw_diagnostics", publish)
    scan = scan_kurtosis_review([_info(path, "P01")], _settings(), event_map={"Objects": 2},
                               reviewed_event_plans_by_file={str(path): {"reviewed": True}})
    assert "prepare" in captured
    assert loaded and all(raw.closed for raw in loaded)
    assert ("calculate" in calls) is not cache_hit
    assert ("publish" in calls) is (not cache_hit and not source_changed)
    if source_changed:
        assert scan.errors and "Recording changed" in scan.results[0].error
    else:
        assert not scan.errors
        assert scan.results[0].review_diagnostics == {**report, "source_identity": identity}


@pytest.mark.parametrize("execution_backend", ["thread", "process"])
def test_disabled_kurtosis_screening_skips_validation_and_worker_allocation(monkeypatch, execution_backend):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Disabled kurtosis screening must not validate inputs or allocate workers")

    monkeypatch.setattr(scan_module, "_validate_review_request", forbidden)
    scan = scan_kurtosis_review(
        [_info(Path("missing.bdf"), "P01")], {"kurtosis_screening_enabled": False},
        event_map={}, execution_backend=execution_backend,
    )
    assert scan.results == () and not scan.cancelled


@pytest.mark.parametrize("execution_backend", ["thread", "process"])
def test_disabled_raw_screening_bypasses_diagnostic_cache_but_preserves_kurtosis(
    tmp_path, monkeypatch, execution_backend,
):
    from Main_App.processing import qc_review_diagnostics, qc_review_diagnostics_cache
    from Main_App.workers import kurtosis_review_process

    path = tmp_path / "P01.bdf"
    path.touch()
    loaded = []
    captured = _configure_active_scan(monkeypatch, loaded_raws=loaded)

    def forbidden(*_args, **_kwargs):
        pytest.fail("Disabled raw screening must not read, build, or publish diagnostics")

    for name in ("build_raw_diagnostics_cache_key", "load_raw_diagnostics", "save_raw_diagnostics"):
        monkeypatch.setattr(qc_review_diagnostics_cache, name, forbidden)
    monkeypatch.setattr(qc_review_diagnostics, "build_raw_qc_review_diagnostics", forbidden)

    def process_runner(infos, settings, *, result_progress, **kwargs):
        scan = scan_module._scan_kurtosis_review_serial(
            infos, settings, event_map=kwargs["event_map"],
            reviewed_event_plans_by_file=kwargs["reviewed_event_plans_by_file"],
        )
        result_progress(0, scan.results)
        return scan

    monkeypatch.setattr(kurtosis_review_process, "run_process_review", process_runner)
    scan = scan_kurtosis_review(
        [_info(path, "P01")], _settings(raw_signal_screening_enabled=False),
        event_map={"Faces": 1, "Objects": 2}, execution_backend=execution_backend,
        reviewed_event_plans_by_file={str(path): {"reviewed": True}},
    )
    assert not scan.cancelled and not scan.errors
    assert "prepare" in captured and loaded and all(raw.closed for raw in loaded)
    assert scan.results[0].status == KURTOSIS_REVIEW_FILE_STATUS_REVIEW_REQUIRED
    assert scan.results[0].review_items and scan.results[0].review_diagnostics == {}


def test_unavailable_unreviewable_evidence_is_a_file_error(
    tmp_path,
    monkeypatch,
) -> None:
    path = (tmp_path / "P01.bdf").resolve()
    path.touch()
    loaded: list[_FakeRaw] = []
    unavailable = _prepared(ready=True)
    unavailable["decision_plan"] = {
        "ready_for_interpolation": False,
        "blocking_reasons": ["kurtosis_evidence_unavailable"],
        "channel_decisions": [],
    }
    _configure_active_scan(
        monkeypatch,
        loaded_raws=loaded,
        prepared=unavailable,
    )

    scan = scan_kurtosis_review(
        [_info(path, "P01")],
        _settings(),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {"reviewed": True}},
    )

    assert scan.results[0].status == KURTOSIS_REVIEW_FILE_STATUS_ERROR
    assert "without a reviewable channel" in str(scan.results[0].error)
    assert scan.can_continue is False


def _scan_one_pending_item(tmp_path, monkeypatch, *, raw_kurtosis: float = 12.25):
    path = (tmp_path / "P01_visit-1.bdf").resolve()
    path.touch(exist_ok=True)
    _configure_active_scan(
        monkeypatch,
        loaded_raws=[],
        prepared=_prepared(raw_kurtosis=raw_kurtosis),
    )
    scan = scan_kurtosis_review(
        [_info(path, "P01", "P01__visit-1")],
        _settings(),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {"reviewed": True}},
    )
    assert len(scan.review_items) == 1
    return scan, scan.review_items[0]


def _approve_receipt(item):  # noqa: ANN001
    return build_kurtosis_review_decision(
        item.evidence,
        channel=item.channel,
        decision=KURTOSIS_DECISION_APPROVE,
        reason="Reviewed the signal and approved the fixed recording-wide repair.",
        review_scope=item.review_scope,
        reviewed_at_utc="2026-09-04T18:22:00Z",
    ).to_payload()


def test_reconciliation_reuses_only_current_case_insensitive_receipts(
    tmp_path,
    monkeypatch,
) -> None:
    scan, item = _scan_one_pending_item(tmp_path, monkeypatch)
    receipt = _approve_receipt(item)
    unrelated = deepcopy(receipt)
    unrelated["channel"] = "Fp2"

    reconciled = reconcile_kurtosis_review_decisions(
        scan,
        {
            "p01__VISIT-1": {
                item.channel.swapcase(): receipt,
                "Fp2": unrelated,
            },
            "old-recording": {item.channel: receipt},
        },
    )

    assert reconciled.pending_items == ()
    assert reconciled.scan.can_continue is True
    assert reconciled.pending_status_by_recording == {}
    assert reconciled.processing_decisions_by_recording == {item.recording_id: {item.channel: receipt}}


def test_reconciliation_marks_missing_receipt_as_new(
    tmp_path,
    monkeypatch,
) -> None:
    scan, item = _scan_one_pending_item(tmp_path, monkeypatch)

    reconciled = reconcile_kurtosis_review_decisions(scan, {})

    assert reconciled.processing_decisions_by_recording == {}
    assert reconciled.pending_items[0].review_status == KURTOSIS_REVIEW_PENDING_NEW
    assert reconciled.pending_status_by_recording == {item.recording_id: {item.channel: KURTOSIS_REVIEW_PENDING_NEW}}


def test_reconciliation_reprompts_auto_all_receipts_after_option_is_disabled(tmp_path, monkeypatch) -> None:
    scan, item = _scan_one_pending_item(tmp_path, monkeypatch)
    receipt = build_kurtosis_review_decision(
        item.evidence, channel=item.channel, decision=KURTOSIS_DECISION_APPROVE,
        reason="Experimental setting enabled", review_scope=item.review_scope, experimental_auto_all=True,
    ).to_payload()
    decisions = {item.recording_id: {item.channel: receipt}}
    enabled = reconcile_kurtosis_review_decisions(scan, decisions, kurtosis_auto_interpolate_all=True)
    assert enabled.pending_items == ()
    disabled = reconcile_kurtosis_review_decisions(scan, decisions)
    assert disabled.pending_items[0].review_status == KURTOSIS_REVIEW_PENDING_STALE
    assert disabled.processing_decisions_by_recording == {}


def test_reconciliation_reprompts_changed_evidence_as_stale(
    tmp_path,
    monkeypatch,
) -> None:
    _, original_item = _scan_one_pending_item(tmp_path, monkeypatch)
    receipt = _approve_receipt(original_item)
    changed_scan, changed_item = _scan_one_pending_item(
        tmp_path,
        monkeypatch,
        raw_kurtosis=13.5,
    )
    assert changed_item.evidence["fingerprint"] != original_item.evidence["fingerprint"]

    reconciled = reconcile_kurtosis_review_decisions(
        changed_scan,
        {"P01__VISIT-1": {changed_item.channel.lower(): receipt}},
    )

    assert reconciled.processing_decisions_by_recording == {}
    assert len(reconciled.pending_items) == 1
    assert reconciled.pending_items[0].review_status == KURTOSIS_REVIEW_PENDING_STALE
    assert reconciled.pending_status_by_recording == {
        changed_item.recording_id: {changed_item.channel: KURTOSIS_REVIEW_PENDING_STALE}
    }


@pytest.mark.parametrize("limit", ["max_parallel_workers_override", "max_parallel_workers", "max_workers"])
def test_process_review_passes_eligible_inputs_and_requested_limit_after_prefetch_release(tmp_path, monkeypatch, limit):
    from Main_App.workers import kurtosis_review_process as pool

    path = (tmp_path / "P01.bdf").resolve()
    path.touch()
    excluded_path = tmp_path / "missing_excluded.bdf"
    _configure_active_scan(monkeypatch, loaded_raws=[])
    closed = []
    source = SimpleNamespace(begin_consumption=lambda: True, close=lambda: closed.append(True))
    infos = [_info(path, "P01"), _info(excluded_path, "excluded")]
    updates = []
    calling_thread = get_ident()

    def forbidden_budget(*_args):
        pytest.fail("The scanner must not freeze the pool's per-file credit plan")

    def run(eligible, settings, *, result_progress, progress, max_workers, **kwargs):
        assert get_ident() == calling_thread and max_workers == 4
        assert closed == [True]
        assert [item.path for item in eligible] == [path]
        scan = scan_module._scan_kurtosis_review_serial(
            eligible, settings, event_map=kwargs["event_map"],
            reviewed_event_plans_by_file=kwargs["reviewed_event_plans_by_file"],
        )
        result_progress(0, scan.results)
        progress("Finished parallel review", 1, 1)
        return scan

    monkeypatch.setattr(pool, "review_process_worker_count", forbidden_budget)
    monkeypatch.setattr(pool, "run_process_review", run)
    scan = scan_kurtosis_review(
        infos, _settings(manual_excluded_participants=["excluded"], **{limit: 4}),
        event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {}}, source_prefetch=source,
        execution_backend="process", status_progress=updates.append,
    )
    assert not scan.cancelled and not scan.errors
    assert [result.path for result in scan.results] == [path, excluded_path]
    _assert_progress_partition(updates, 2)
    assert updates[-1].excluded_count == 1 and updates[-1].completed_eligible == 1


def test_process_review_cancel_during_prefetch_release_never_starts_a_pool(tmp_path, monkeypatch):
    from Main_App.workers import kurtosis_review_process as pool

    path = (tmp_path / "P01.bdf").resolve()
    path.touch()
    _configure_active_scan(monkeypatch, loaded_raws=[])
    cancelled = []
    source = SimpleNamespace(begin_consumption=lambda: True, close=lambda: cancelled.append(True))

    def forbidden(*_args, **_kwargs):
        pytest.fail("Cancelled review must not allocate or budget a pool")

    monkeypatch.setattr(pool, "review_process_worker_count", forbidden)
    monkeypatch.setattr(pool, "run_process_review", forbidden)
    scan = scan_kurtosis_review(
        [_info(path, "P01")], _settings(), event_map={"Faces": 1, "Objects": 2},
        reviewed_event_plans_by_file={str(path): {}}, source_prefetch=source,
        execution_backend="process", should_cancel=lambda: bool(cancelled),
    )
    assert scan.cancelled and scan.results == ()


def test_unknown_review_backend_is_rejected_before_source_work(monkeypatch):
    monkeypatch.setattr(scan_module, "_validate_review_request", lambda *_args: pytest.fail("Unexpected I/O"))
    with pytest.raises(scan_module.KurtosisReviewScanError, match="execution backend"):
        scan_kurtosis_review([], {}, event_map={}, execution_backend="unknown")
