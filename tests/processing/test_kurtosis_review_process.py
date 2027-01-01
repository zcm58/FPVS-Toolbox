"""Resource models and lifecycle checks for Qt-free spawned QC preparation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import os
from pathlib import Path
from queue import Queue
from threading import Event, Lock, get_ident
import time
from types import SimpleNamespace

import pytest

from Main_App.processing.kurtosis_review_scan import (
    KURTOSIS_REVIEW_FILE_STATUS_CLEAR,
    KURTOSIS_REVIEW_FILE_STATUS_ERROR,
    KurtosisReviewFileResult,
    KurtosisReviewScan,
)
from Main_App.workers import kurtosis_review_process as process_module

GIB = 1024**3


def test_review_admits_full_charge_without_querying_working_sets(monkeypatch):
    from Main_App.workers.review_resource_budget import ReviewMemorySnapshot
    monkeypatch.setattr(process_module, "probe_memory_snapshot", lambda: ReviewMemorySnapshot(128*GIB, 102*GIB, 100*GIB, True))
    monkeypatch.setattr(process_module, "probe_owned_memory", lambda *_: pytest.fail("Unnecessary ownership probe"))
    # Six active recordings, ten persistent worker slots and emergency reserve.
    owners = {100+i: (float(i), i) for i in range(16)}
    assert process_module._review_admission_fits(owners, dict.fromkeys(range(6), 5*GIB), 16, 5*GIB, 8*GIB)
    # A stale identity cannot add an idle owner beyond the pool's population.
    owners[123] = (1.0, 99)
    assert not process_module._review_admission_fits(owners, dict.fromkeys(range(6), 5*GIB), 16, 5*GIB, 8*GIB)


def test_late_worker_identity_keeps_the_floor_without_blocking_full_reservation(monkeypatch):
    from Main_App.workers.review_resource_budget import ReviewMemorySnapshot

    # This process was last seen on a completed job. Its next start message
    # has not arrived yet, so it must not count as another worker or earn credit.
    owners = {123: (1.0, 0)}
    credits = {1: 2 * GIB}
    monkeypatch.setattr(process_module, "probe_owned_memory", lambda *_: pytest.fail("Ambiguous owner"))
    permitted = ReviewMemorySnapshot(8 * GIB, 4 * GIB, 4 * GIB, True)
    assert process_module._review_admission_fits(owners, credits, 1, 0, 0, snapshot=permitted)
    for snapshot in (
        ReviewMemorySnapshot(8 * GIB, 3 * GIB, 4 * GIB, True),
        ReviewMemorySnapshot(8 * GIB, 4 * GIB, 3 * GIB, True),
    ):
        assert not process_module._review_admission_fits(owners, credits, 1, 0, 0, snapshot=snapshot)


@pytest.mark.parametrize(("free_physical","free_commit","owned_physical","owned_commit","expected"), [
    (4, 4, 1, 1, True),  # Exactly enough after the full ownership probes.
    (3, 4, 1, 1, False),  # Physical pressure arose during the working-set query.
    (4, 3, 1, 1, False),  # Windows commit pressure independently blocks admission.
    (4, 4, None, 1, False),
    (4, 4, 1, None, False),
    (4, 4, -1, 1, False),
])
def test_review_reprobes_headroom_after_matched_ownership(monkeypatch, free_physical, free_commit, owned_physical,
                                                        owned_commit, expected):
    from Main_App.workers.review_resource_budget import OwnedMemory, ReviewMemorySnapshot
    events = []
    snapshots = iter((ReviewMemorySnapshot(8*GIB, 4*GIB, 4*GIB, True),
                      ReviewMemorySnapshot(8*GIB, free_physical*GIB, free_commit*GIB, True)))
    def headroom():
        events.append("headroom")
        return next(snapshots)
    def owned(pid, created):
        events.append((pid, created))
        return OwnedMemory(None if owned_physical is None else owned_physical*GIB,
                           None if owned_commit is None else owned_commit*GIB)
    monkeypatch.setattr(process_module, "probe_memory_snapshot", headroom)
    monkeypatch.setattr(process_module, "probe_owned_memory", owned)
    # 2 GiB active + 1 GiB floor + 1 GiB reserve, plus the 1 GiB host margin.
    assert process_module._review_admission_fits({123: (2.0, 0)}, {0: 2*GIB}, 1, 0, GIB) is expected
    assert events == ["headroom", (123, 2.0), "headroom"]


@pytest.mark.parametrize(("total","physical","commit","commit_required"), [
    (8*GIB, 5*GIB, None, True),
    (8*GIB, True, 5*GIB, True),
    (8*GIB, 9*GIB, 5*GIB, True),
    (8*GIB, 5*GIB, -1, True),
    (8*GIB, 5*GIB, 5*GIB, None),
    (float("nan"), 5*GIB, 5*GIB, True),
])
def test_corrupt_host_probe_never_allows_preparation(monkeypatch, total, physical, commit, commit_required):
    from Main_App.workers.review_resource_budget import ReviewMemoryProbeError, ReviewMemorySnapshot
    monkeypatch.setattr(process_module, "probe_memory_snapshot", lambda: ReviewMemorySnapshot(
        total, physical, commit, commit_required))
    with pytest.raises(ReviewMemoryProbeError):
        process_module._review_admission_fits({}, {}, 1, GIB, 0)


def _info(index: int, directory: Path) -> SimpleNamespace:
    return SimpleNamespace(
        path=directory / f"P{index}.bdf", subject_id=f"P{index}",
        recording_id=f"P{index}__session", session_id="session",
        session_label="Session", visit_index=1,
    )


def _result(info: SimpleNamespace, *, evidence=None) -> KurtosisReviewFileResult:
    return KurtosisReviewFileResult(
        path=info.path, participant_id=info.subject_id,
        recording_id=info.recording_id, session_id=info.session_id,
        session_label=info.session_label, visit_index=info.visit_index,
        status=KURTOSIS_REVIEW_FILE_STATUS_CLEAR, evidence=evidence,
    )


def test_review_transport_keeps_only_this_recording_and_preserves_ambiguous_aliases(tmp_path):
    from Main_App.processing.kurtosis_review_scan import _casefold_mapping_entry, _event_plan_for_path, _index_event_plans

    info = _info(1, tmp_path)
    other_visit = _info(2, tmp_path)
    other_visit.subject_id = info.subject_id
    paths = {str(info.path): {"scope": 1}, str(other_visit.path): {"scope": 2}}
    fallback = {**paths, str(tmp_path / "unrelated.bdf"): {"large": True}}
    qc = {info.recording_id: {"a": 1}, f" {info.recording_id.upper()} ": {"b": 2},
          other_visit.recording_id: {"other_visit": True}}
    settings = {"_fpvs_preflight_event_plans_by_file": fallback,
                "_fpvs_kurtosis_checkpoint_should_cancel": lambda: False, "manual_excluded_participants": ["P3"]}
    a, b = process_module._review_job_inputs([info, other_visit], settings, paths, qc)
    assert a.event_plans == a.settings["_fpvs_preflight_event_plans_by_file"] == {str(info.path): {"scope": 1}}
    assert b.event_plans == {str(other_visit.path): {"scope": 2}}
    assert a.settings["manual_excluded_participants"] == ["P3"]
    assert "_fpvs_kurtosis_checkpoint_should_cancel" not in a.settings
    assert a.raw_channel_qc == {info.recording_id: {"a": 1}, f" {info.recording_id.upper()} ": {"b": 2}}
    with pytest.raises(ValueError, match="duplicate case-insensitive"):
        _casefold_mapping_entry(a.raw_channel_qc, info.recording_id, field_name="display")
    paths[str(info.path.parent / "sub") + "/../" + info.path.name] = {"scope": 3}
    a, = process_module._review_job_inputs([info], settings, paths, None)
    assert a.raw_channel_qc is None
    with pytest.raises(ValueError, match="duplicate reviewed"):
        _event_plan_for_path(_index_event_plans(a.event_plans), info.path)
    b, = process_module._review_job_inputs([other_visit], settings, None, {})
    assert b.event_plans is None and b.raw_channel_qc == {}
    assert b.settings["_fpvs_preflight_event_plans_by_file"] == {str(other_visit.path): {"scope": 2}}
    assert len(fallback) == 3 and len(qc) == 3


@pytest.mark.parametrize("fault", [None, "path", "fingerprint", "length", "rate", "origin", "events", "empty"])
def test_scoped_preparation_reservation_requires_approved_bound(tmp_path, monkeypatch, fault):
    import numpy as np

    from Main_App.processing.preflight_qc_plan import plan_preflight_qc_events
    from Main_App.projects import EXPECTED_CYCLES_SOURCE_MANUAL, FrequencyProtocol
    from Main_App.workers.review_resource_budget import ReviewGeometry, estimate_review_memory

    info = _info(1, tmp_path)
    info.path.touch()
    protocol = FrequencyProtocol.from_recurrence(
        6, 3, expected_analyzed_oddball_cycles=4,
        expected_analyzed_oddball_cycles_source=EXPECTED_CYCLES_SOURCE_MANUAL,
    )
    events = np.array([[0, 0, 1], [10, 0, 55], [16, 0, 55], [22, 0, 55], [28, 0, 55], [34, 0, 55]])
    if fault == "origin":
        events[:, 0] += 1
    event_map = {"Faces": 1}
    payload = plan_preflight_qc_events(
        events=events, event_map=event_map, sfreq=12, n_times=1_000_000,
        first_samp=1 if fault == "origin" else 0, frequency_protocol=protocol,
    ).to_payload()
    expected_count = payload["source_analysis_span_plan"]["unique_sample_count"]
    if fault == "fingerprint":
        payload["source_analysis_span_plan"]["unique_sample_count"] += 1
    if fault == "events":
        event_map = {"Faces": 2}
    plans = {} if fault == "empty" else {str(tmp_path / "other.bdf" if fault == "path" else info.path): payload}
    geometry = ReviewGeometry(67, 65, 64, 999_999 if fault == "length" else 1_000_000,
                              13 if fault == "rate" else 12, 6, 67 * 12 * 3, 12)
    settings = {"frequency_protocol": protocol, "high_pass": 1}
    monkeypatch.setattr(process_module, "read_review_geometry", lambda *_a: geometry)
    jobs = process_module._review_job_inputs([info], settings, plans, None)
    selected = process_module._review_resource_plan([info], settings=settings, jobs=jobs, event_map=event_map)
    expected = estimate_review_memory(
        geometry, raw_union_samples=expected_count if fault is None else None,
        builtin_recording_raw_qc=True, builtin_kurtosis=True,
    )
    assert selected.estimates == (expected,)
    assert selected.credits == (expected.healthy_bytes,)
    assert not selected.exclusive[0]
    assert expected.healthy_bytes + selected.emergency_bytes >= expected.fullrate_qc_bytes


def _resource_model(monkeypatch, *, cpu: int, total: int, available: int, sizes: list[int]):
    monkeypatch.setattr(process_module.os, "cpu_count", lambda: cpu)
    monkeypatch.setattr(process_module.psutil, "virtual_memory", lambda: SimpleNamespace(total=total, available=available))
    paths = [SimpleNamespace(stat=lambda size=size: SimpleNamespace(st_size=size)) for size in sizes]
    monkeypatch.setattr(process_module, "Path", lambda value: value)
    return [SimpleNamespace(path=path) for path in paths]


@pytest.mark.parametrize(("cpu", "total_gib", "available_gib", "override", "expected"), [
    (1, 128, 112, None, 1),
    (2, 128, 112, None, 1),
    (8, 64, 48, None, 7),
    (24, 128, 112, None, 16),
    (24, 16, 10, None, 4),
    (24, 32, 20, None, 4),
    (24, 64, 48, None, 7),
    (24, 192, 160, None, 20),
    (24, 128, 112, 3, 3),
    (24, 128, 112, 20, 16),
    (24, 128, 112, 1, 1),
])
def test_worker_count_shares_main_cpu_ram_and_override_policy(monkeypatch, cpu, total_gib, available_gib, override, expected):
    infos = _resource_model(monkeypatch, cpu=cpu, total=total_gib * GIB, available=available_gib * GIB, sizes=[20] * 30)
    assert process_module.review_process_worker_count(infos, override) == expected


@pytest.mark.parametrize("total_gib,requested,expected", [
    (8, None, 1), (16, None, 4), (32, None, 4), (64, None, 7),
    (127, None, 7), (127, 0, 7), (127, 16, 16), (192, None, 7),
    (16, 12, 12), (32, 12, 12), (16, 2, 2), (32, 2, 2),
])
def test_validated_dynamic_prep_uses_ram_tier_or_project_override(
    monkeypatch, total_gib, requested, expected,
):
    from Main_App.workers import mp_env
    from Main_App.workers.review_resource_budget import ReviewGeometry

    infos = _resource_model(monkeypatch, cpu=24, total=total_gib * GIB,
                            available=12 * GIB, sizes=[20] * 30)
    monkeypatch.setattr(mp_env, "cgroup_limits", lambda: (None, None, None))
    monkeypatch.setattr(mp_env.os, "process_cpu_count", lambda: 24, raising=False)
    monkeypatch.setattr(mp_env.psutil, "Process", lambda: SimpleNamespace(cpu_affinity=lambda: list(range(24))))
    geometry = ReviewGeometry(67, 65, 64, 2_097_152, 2048.0, 256.0, 454_656, 2048)
    monkeypatch.setattr(process_module, "read_review_geometry", lambda *_args: geometry)
    plan = process_module._review_resource_plan(infos, requested, settings={})
    assert plan.dynamic and plan.max_workers == expected
    assert plan.budget_bytes == 12 * GIB - max(GIB, total_gib * GIB // 16)
    assert not any(plan.exclusive)



@pytest.mark.parametrize("builtin,qualified", [(False, True), (True, False)])
def test_auto_preparation_retains_shared_ceiling_outside_qualified_path(monkeypatch, builtin, qualified):
    from Main_App.workers.review_resource_budget import ReviewGeometry

    infos = _resource_model(monkeypatch, cpu=24, total=127 * GIB,
                            available=112 * GIB, sizes=[20] * 30)
    monkeypatch.setattr(process_module, "compute_dynamic_worker_ceiling", lambda _requested: 16)
    monkeypatch.setattr(process_module, "_uses_builtin_review_methods", lambda _settings: builtin)
    geometry = ReviewGeometry(67, 65, 64, 2_097_152, 2048.0, 256.0, 454_656, 2048)
    monkeypatch.setattr(process_module, "read_review_geometry", lambda *_args: geometry if qualified else None)
    plan = process_module._review_resource_plan(infos, settings={})
    assert plan.max_workers == 16


@pytest.mark.parametrize("recovered_gib,ordinary_count,exclusive_tail,expected_pools", [
    (28, 14, False, [2, 12]), (7, 14, False, [2, 4]),
    (28, 4, False, [2]), (28, 4, True, [2, 1]),
])
def test_partial_completions_drain_only_when_pending_recordings_can_fill_a_larger_pool(
    monkeypatch, tmp_path, recovered_gib, ordinary_count, exclusive_tail, expected_pools,
):
    from concurrent.futures import Future

    from Main_App.workers.review_resource_budget import ReviewMemoryEstimate, ReviewMemorySnapshot

    credit = 128 * 1024**2
    should_grow = max(expected_pools) > 2
    infos = [_info(index, tmp_path) for index in range(ordinary_count + int(exclusive_tail))]
    estimate = ReviewMemoryEstimate(credit, credit, credit, credit, 0, ())
    plan = process_module._ReviewResourcePlan(
        min(12, len(infos)), 28 * GIB, (credit,) * len(infos),
        estimates=(estimate,) * ordinary_count + ((None,) if exclusive_tail else ()),
        exclusive=tuple(index >= ordinary_count for index in range(len(infos))), dynamic=True,
    )

    class Context(_ThreadContext):
        def Event(self):
            return Event()

        def Array(self, _type, values):
            return list(values)

    context = Context()
    pools, submitted, waits = [], [], []

    class Executor:
        def __init__(self, *, max_workers, **_kwargs):
            assert all(pool.closed for pool in pools), "Old workers must shut down before replacement."
            self.population = max_workers
            self.jobs = []
            self.closed = False
            pools.append(self)

        def submit(self, _function, info, *_args, job_index):
            future = Future()
            self.jobs.append(future)
            submitted.append(job_index)
            future.test_info = info
            return future

        def shutdown(self, **_kwargs):
            assert all(future.done() for future in self.jobs), "A live pool must never be resized."
            self.closed = True

    def staggered_wait(futures, **_kwargs):
        # Complete exactly one owner. The other initial future stays pending,
        # so an eager refill would keep the two-worker pool alive indefinitely.
        pending = list(futures)
        assert pending and not any(future.done() for future in pending)
        if len(pools) == 1 and should_grow:
            assert submitted == [0, 1], "Recovery must pause refills until both original owners finish."
        waits.append((pools[-1].population, len(pending)))
        finished = pending[0]
        finished.set_result(KurtosisReviewScan((_result(finished.test_info),)))
        return {finished}, set(pending[1:])

    def snapshot():
        available = int(4.5 * GIB) if len(submitted) < 2 else recovered_gib * GIB
        return ReviewMemorySnapshot(32 * GIB, available, available, True)

    monkeypatch.setattr(process_module, "_review_resource_plan", lambda *_a, **_k: plan)
    monkeypatch.setattr(process_module, "get_context", lambda _method: context)
    monkeypatch.setattr(process_module, "ProcessPoolExecutor", Executor)
    monkeypatch.setattr(process_module, "probe_memory_snapshot", snapshot)
    monkeypatch.setattr(process_module, "wait", staggered_wait)
    scan = process_module.run_process_review(infos, {}, event_map={}, max_workers=12)
    assert not scan.cancelled and not scan.errors
    assert submitted == list(range(len(infos)))
    assert [result.participant_id for result in scan.results] == [info.subject_id for info in infos]
    assert waits[:2] == [(2, 2), (2, 1 if should_grow else 2)]
    assert [pool.population for pool in pools] == expected_pools
    assert all(pool.closed for pool in pools)


def test_worker_count_can_combine_small_and_large_sources_within_available_memory(monkeypatch):
    infos = _resource_model(monkeypatch, cpu=24, total=128 * GIB, available=80 * GIB, sizes=[1, GIB, GIB])
    # A 1 GiB job can share the 40 GiB budget with either 24 GiB job;
    # the scheduler must never admit both large jobs together.
    assert process_module.review_process_worker_count(infos) == 2
    infos = _resource_model(monkeypatch, cpu=24, total=128 * GIB, available=8 * GIB, sizes=[1] * 10)
    assert process_module.review_process_worker_count(infos) == 4


def test_worker_count_caps_files_and_has_serial_fallback(monkeypatch, tmp_path):
    infos = _resource_model(monkeypatch, cpu=24, total=128 * GIB, available=100 * GIB, sizes=[1] * 2)
    assert process_module.review_process_worker_count(infos) == 2
    assert process_module.review_process_worker_count([]) == 0
    infos = _resource_model(monkeypatch, cpu=24, total=128 * GIB, available=GIB, sizes=[1] * 2)
    assert process_module.review_process_worker_count(infos) == 1


def test_same_stems_are_safe_in_distinct_worker_processes(monkeypatch, tmp_path):
    monkeypatch.setattr(process_module.psutil, "virtual_memory", lambda: SimpleNamespace(total=128 * GIB, available=100 * GIB))
    monkeypatch.setattr(process_module.os, "cpu_count", lambda: 24)
    infos = []
    for index in range(4):
        directory = tmp_path / str(index)
        directory.mkdir()
        path = directory / "P1.bdf"
        path.write_bytes(b"source")
        infos.append(SimpleNamespace(path=path))
    assert process_module.review_process_worker_count(infos) == 4
    assert process_module.review_process_worker_count([SimpleNamespace(path=tmp_path / "missing.bdf")]) == 1


def test_unknown_source_size_reserves_an_exclusive_serial_fallback(monkeypatch):
    infos = _resource_model(monkeypatch, cpu=24, total=128 * GIB, available=8 * GIB, sizes=[1, 1, 1])

    def missing_stat():
        raise FileNotFoundError("injected missing source")

    infos[0].path.stat = missing_stat
    plan = process_module._review_resource_plan(infos)
    assert plan.max_workers == 2
    assert plan.budget_bytes == 4 * GIB
    assert plan.credits == (4 * GIB + 1, GIB, GIB)


def test_unavailable_memory_information_retains_one_job_fallback(monkeypatch):
    def unavailable():
        raise OSError("injected memory probe failure")

    monkeypatch.setattr(process_module.psutil, "virtual_memory", unavailable)
    plan = process_module._review_resource_plan([SimpleNamespace(), SimpleNamespace()], 8)
    assert plan.max_workers == 1 and plan.budget_bytes == 0
    assert plan.credits == (GIB, GIB)

    # Only the historical count query lacks settings. A real scan needs its
    # headroom probes and scoring barriers, even when it would run alone.
    with pytest.raises(process_module.ReviewMemoryProbeError, match="memory availability") as error:
        process_module._review_resource_plan([SimpleNamespace()], 1, settings={})
    assert isinstance(error.value.__cause__, OSError)


def test_resource_plan_preserves_large_file_estimates_and_half_ram_budget(monkeypatch):
    infos = _resource_model(monkeypatch, cpu=24, total=128 * GIB, available=100 * GIB, sizes=[832 * 1024**2, 798 * 1024**2, *([470 * 1024**2] * 8)])
    plan = process_module._review_resource_plan(infos)
    assert plan.max_workers == 4
    assert plan.budget_bytes == 50 * GIB
    assert plan.credits[:2] == (832 * 1024**2 * 24, 798 * 1024**2 * 24)
    assert plan.credits[2:] == (470 * 1024**2 * 24,) * 8


class _Messages(Queue):
    closed = False
    joined = False

    def close(self):
        self.closed = True

    def join_thread(self):
        self.joined = True


class _ThreadContext:
    def __init__(self):
        self.messages = _Messages()
        self.event = Event()

    def Event(self):
        return self.event

    def Queue(self, **_kwargs):
        return self.messages


class _ThreadExecutor(ThreadPoolExecutor):
    def __init__(self, *, max_workers, mp_context, initializer, initargs):
        assert initializer is process_module._review_worker_init
        assert mp_context.event is initargs[0]
        assert mp_context.messages is initargs[1]
        process_module._WORKER_CANCEL, process_module._WORKER_MESSAGES = initargs
        super().__init__(max_workers=max_workers)


def _thread_runner(monkeypatch, worker, *, workers=2):
    context = _ThreadContext()
    monkeypatch.setattr(process_module, "get_context", lambda method: context if method == "spawn" else None)
    monkeypatch.setattr(process_module, "ProcessPoolExecutor", _ThreadExecutor)
    monkeypatch.setattr(process_module, "_review_resource_plan", lambda infos, _maximum, **_kwargs: process_module._ReviewResourcePlan(workers, workers * GIB, (GIB,) * len(infos)))
    monkeypatch.setattr(process_module, "_run_one_review", worker)
    return context


def test_out_of_order_work_preserves_input_order_callbacks_and_timing_logs(monkeypatch, tmp_path, caplog):
    callback_threads = []
    callback_indices = []
    settings_seen = []
    settings = {"frequency_protocol": "protocol", "scientific_parameter": 9, "_fpvs_kurtosis_checkpoint_should_cancel": lambda: False}

    def worker(info, actual_settings, *_args):
        settings_seen.append(actual_settings)
        process_module._emit_worker_message({"type": "progress", "message": f"Preparing {info.subject_id}"})
        process_module._emit_worker_message({"type": "log", "name": "Main_App.processing.kurtosis_review_scan", "level": logging.INFO, "message": f"kurtosis_review_timing file={info.path.name} stage=load elapsed_ms=1"})
        time.sleep(0.1 if info.subject_id == "P0" else 0.01)
        return KurtosisReviewScan((_result(info),))

    context = _thread_runner(monkeypatch, worker)
    caplog.set_level(logging.INFO)
    infos = [_info(index, tmp_path) for index in range(4)]
    scan = process_module.run_process_review(
        infos, settings, event_map={"Condition": 11},
        progress=lambda *_args: callback_threads.append(get_ident()),
        result_progress=lambda index, _results: (callback_indices.append(index), callback_threads.append(get_ident())),
    )
    assert [result.path for result in scan.results] == [info.path for info in infos]
    assert callback_indices[0] == 1
    assert set(callback_threads) == {get_ident()}
    assert settings_seen and all(value == {"frequency_protocol": "protocol", "scientific_parameter": 9} for value in settings_seen)
    assert "_fpvs_kurtosis_checkpoint_should_cancel" in settings
    assert "kurtosis_review_timing file=P0.bdf" in caplog.text
    assert context.messages.closed and context.messages.joined


def test_cancel_before_start_creates_no_pool(monkeypatch, tmp_path):
    monkeypatch.setattr(process_module, "ProcessPoolExecutor", lambda **_kwargs: pytest.fail("A cancelled scan must not create workers"))
    scan = process_module.run_process_review([_info(0, tmp_path)], {}, event_map={}, should_cancel=lambda: True)
    assert scan.cancelled and not scan.results
    empty = process_module.run_process_review([], {}, event_map={})
    assert not empty.cancelled and not empty.results


@pytest.mark.parametrize("total, expected_status, extra, blocked_order", [
    (6, -2, 1, ()), (7, 1, 1, ()), (7, 1, 3, ()), (7, -2, 1, (0, 1, 2)),
    (7, -2, 2, (0, 1, 2)), (7, -2, 2, (2, 1, 0)),
])
def test_scoring_grant_after_hard_capacity_drop(monkeypatch, tmp_path, total, expected_status, extra, blocked_order):
    from concurrent.futures import Future
    from Main_App.workers.review_resource_budget import OwnedMemory, ReviewMemoryEstimate, ReviewMemorySnapshot

    infos = [_info(index, tmp_path) for index in range(3)]
    estimate = ReviewMemoryEstimate(2 * GIB, 2 * GIB, (2 + extra) * GIB, 2 * GIB, extra * GIB, ())
    plan = process_module._ReviewResourcePlan(
        3, 15 * GIB, (2 * GIB,) * 3, (estimate,) * 3, (False,) * 3, emergency_bytes=extra * GIB, dynamic=True,
    )
    snapshot = ReviewMemorySnapshot(16 * GIB, 15 * GIB, 15 * GIB, True)
    context = _ThreadContext()
    context.Event = Event
    context.Array = lambda _type, values: list(values)
    jobs = []

    class Pool:
        def __init__(self, *, max_workers, initargs, **_kwargs):
            assert max_workers == 3
            context.grants, context.status = initargs[2:4]

        def submit(self, _function, *_args, job_index):
            nonlocal snapshot
            assert job_index == len(jobs)
            jobs.append(Future())
            if job_index == 2:
                snapshot = ReviewMemorySnapshot(7 * GIB, 6 * GIB, 6 * GIB, True)
                for i in blocked_order or (0,):
                    required = 2 + extra if blocked_order and i == 0 else 3
                    context.messages.put({"type": "memory_request", "job_index": i,
                                          "required_bytes": required * GIB, "pid": 123 + i, "created": 1.0})
            return jobs[-1]

        def shutdown(self, **_kwargs):
            pass

    # Finish both peers, then lift temporary commit pressure. The requesting
    # worker owns 1 GiB, so its 3 GiB request needs 6 GiB free and 7 GiB total.
    # When all three are waiting, a 4 GiB request cannot fit even alone.
    # Otherwise release the last input to break the collective wait.
    rejected = 0 if extra > 1 else 2
    steps = iter((rejected, *(i for i in blocked_order if i != rejected)) if blocked_order else (2, 1, None, 0))

    def finish(futures, **_kwargs):
        nonlocal snapshot
        index = next(steps)
        if blocked_order:
            # Release one blocked worker. The others can complete after recovery.
            assert context.grants[index].is_set()
            assert context.status[index] == (-2 if index == rejected else 1)
            assert context.status.count(-2) == 1
            snapshot = ReviewMemorySnapshot(16 * GIB, 15 * GIB, 15 * GIB, True)
        else:
            assert context.grants[0].is_set() == (index == 0)
        if index is None:
            snapshot = ReviewMemorySnapshot(total * GIB, (total - 1) * GIB, 6 * GIB, True)
            return set(), set(futures)
        if not blocked_order and index == 1:
            snapshot = ReviewMemorySnapshot(7 * GIB, 6 * GIB, 5 * GIB, True)
        if not blocked_order and index == 0:
            assert context.status[0] == expected_status
        if context.status[index] == -2:
            jobs[index].set_exception(MemoryError("Scoring exceeds physical capacity"))
        else:
            jobs[index].set_result(KurtosisReviewScan((_result(infos[index]),)))
        return {jobs[index]}, set(futures) - {jobs[index]}

    monkeypatch.setattr(process_module, "_review_resource_plan", lambda *_a, **_kw: plan)
    monkeypatch.setattr(process_module, "probe_memory_snapshot", lambda: snapshot)
    monkeypatch.setattr(process_module, "probe_owned_memory", lambda pid, *_: (
        OwnedMemory(GIB, GIB) if pid == 123 else OwnedMemory()
    ))
    monkeypatch.setattr(process_module, "get_context", lambda _method: context)
    monkeypatch.setattr(process_module, "ProcessPoolExecutor", Pool)
    monkeypatch.setattr(process_module, "wait", finish)
    scan = process_module.run_process_review(infos, {}, event_map={})
    assert not scan.cancelled and len(scan.results) == 3
    assert bool(scan.errors) == (expected_status == -2)


def test_cancel_during_final_live_probe_prevents_submission(monkeypatch, tmp_path):
    from Main_App.workers.review_resource_budget import ReviewMemoryEstimate, ReviewMemorySnapshot

    requested = Event()
    estimate = ReviewMemoryEstimate(GIB, GIB, GIB, GIB, 0, ())
    plan = process_module._ReviewResourcePlan(1, 8 * GIB, (GIB,), (estimate,), (False,), dynamic=True)
    context = _ThreadContext()
    context.Array = lambda _type, values: list(values)
    created = []

    class Pool:
        def __init__(self, **_kwargs):
            created.append(self)

        def submit(self, *_args, **_kwargs):
            pytest.fail("Cancellation during admission must prevent submission")

        def shutdown(self, **_kwargs):
            self.closed = True

    def snapshot():
        if created:
            requested.set()
        return ReviewMemorySnapshot(16 * GIB, 12 * GIB, 12 * GIB, True)

    monkeypatch.setattr(process_module, "_review_resource_plan", lambda *_a, **_kw: plan)
    monkeypatch.setattr(process_module, "probe_memory_snapshot", snapshot)
    monkeypatch.setattr(process_module, "get_context", lambda _method: context)
    monkeypatch.setattr(process_module, "ProcessPoolExecutor", Pool)
    scan = process_module.run_process_review([_info(0, tmp_path)], {}, event_map={}, should_cancel=requested.is_set)
    assert scan.cancelled and not scan.results
    assert created[0].closed and context.messages.closed and context.messages.joined


def test_cancellation_stops_submissions_and_waits_for_active_cleanup(monkeypatch, tmp_path):
    requested = Event()
    second_started = Event()
    second_closed = Event()
    started = []

    def worker(info, *_args):
        started.append(info.subject_id)
        if info.subject_id == "P0":
            assert second_started.wait(2)
            return KurtosisReviewScan((_result(info),))
        second_started.set()
        try:
            assert process_module._WORKER_CANCEL.wait(2)
            return KurtosisReviewScan((), cancelled=True)
        finally:
            second_closed.set()

    context = _thread_runner(monkeypatch, worker)
    scan = process_module.run_process_review(
        [_info(index, tmp_path) for index in range(5)], {}, event_map={},
        should_cancel=requested.is_set,
        result_progress=lambda _index, _results: requested.set(),
    )
    assert scan.cancelled
    assert [result.participant_id for result in scan.results] == ["P0"]
    assert set(started) == {"P0", "P1"}
    assert second_closed.is_set() and context.messages.closed and context.messages.joined


def test_interrupt_signals_waiting_review_workers_before_shutdown(monkeypatch, tmp_path):
    started = Event()
    stopped = Event()

    def worker(*_args):
        started.set()
        if process_module._WORKER_CANCEL.wait(2):
            stopped.set()
        return KurtosisReviewScan((), cancelled=True)

    def interrupt(*_args, **_kwargs):
        assert started.wait(2)
        raise KeyboardInterrupt("review interrupted")

    context = _thread_runner(monkeypatch, worker, workers=1)
    monkeypatch.setattr(process_module, "wait", interrupt)
    with pytest.raises(KeyboardInterrupt, match="review interrupted"):
        process_module.run_process_review([_info(0, tmp_path)], {}, event_map={})
    assert stopped.is_set() and context.messages.closed and context.messages.joined


def test_worker_error_remains_recording_local_and_other_results_survive(monkeypatch, tmp_path):
    def worker(info, *_args):
        if info.subject_id == "P1":
            raise RuntimeError("injected child failure")
        return KurtosisReviewScan((_result(info),))

    _thread_runner(monkeypatch, worker)
    scan = process_module.run_process_review([_info(index, tmp_path) for index in range(3)], {}, event_map={})
    assert [result.participant_id for result in scan.results] == ["P0", "P1", "P2"]
    assert [result.status for result in scan.results] == [KURTOSIS_REVIEW_FILE_STATUS_CLEAR, KURTOSIS_REVIEW_FILE_STATUS_ERROR, KURTOSIS_REVIEW_FILE_STATUS_CLEAR]
    assert "injected child failure" in scan.errors[0].error


def test_submission_failure_is_accounted_for_without_losing_other_files(monkeypatch, tmp_path):
    class FailingSubmit(_ThreadExecutor):
        def submit(self, fn, info, *args):
            if info.subject_id == "P1":
                raise RuntimeError("injected submission failure")
            return super().submit(fn, info, *args)

    _thread_runner(monkeypatch, lambda info, *_args: KurtosisReviewScan((_result(info),)))
    monkeypatch.setattr(process_module, "ProcessPoolExecutor", FailingSubmit)
    scan = process_module.run_process_review([_info(index, tmp_path) for index in range(3)], {}, event_map={})
    assert [result.participant_id for result in scan.results] == ["P0", "P1", "P2"]
    assert "injected submission failure" in scan.errors[0].error


def test_startup_failure_closes_transport(monkeypatch, tmp_path):
    context = _thread_runner(monkeypatch, lambda info, *_args: KurtosisReviewScan((_result(info),)))

    def fail_start(**_kwargs):
        raise RuntimeError("injected startup failure")

    monkeypatch.setattr(process_module, "ProcessPoolExecutor", fail_start)
    with pytest.raises(RuntimeError, match="startup failure"):
        process_module.run_process_review([_info(0, tmp_path)], {}, event_map={})
    assert context.event.is_set() and context.messages.closed and context.messages.joined


@pytest.mark.parametrize("settings, expected", [
    ({"max_parallel_workers_override": 3}, 3),
    ({"max_parallel_workers": "1"}, 1),
    ({"max_workers": 1}, 1),
    ({"max_parallel_workers_override": float("inf")}, None),
    ({"max_parallel_workers_override": True}, None),
])
def test_project_worker_override_is_used_unless_explicit_argument_wins(monkeypatch, tmp_path, settings, expected):
    context = _thread_runner(monkeypatch, lambda info, *_args: KurtosisReviewScan((_result(info),)))
    seen = []
    def record_plan(infos, maximum, **_kwargs):
        seen.append(maximum)
        return process_module._ReviewResourcePlan(1, GIB, (GIB,) * len(infos))

    monkeypatch.setattr(process_module, "_review_resource_plan", record_plan)
    infos = [_info(0, tmp_path)]
    process_module.run_process_review(infos, settings, event_map={})
    assert seen == [expected]
    # A fresh transport is needed after the preceding runner closed its queue.
    monkeypatch.setattr(process_module, "get_context", lambda _method: _ThreadContext())
    process_module.run_process_review(infos, settings, event_map={}, max_workers=2)
    process_module.review_process_worker_count(infos, settings=settings)
    process_module.review_process_worker_count(infos, 2, settings=settings)
    assert seen == [expected, 2, expected, 2]
    assert context.messages.closed


def test_first_fit_submissions_reserve_each_file_and_return_input_order(monkeypatch, tmp_path, caplog):
    fourth_started = Event()
    lock = Lock()
    credits = (3 * GIB, 4 * GIB, GIB, GIB)
    active = {}
    observations = []
    started = []

    def worker(info, *_args):
        index = int(info.subject_id[1:])
        with lock:
            started.append(index)
            active[index] = credits[index]
            observations.append(sum(active.values()))
        try:
            if index == 0:
                assert fourth_started.wait(2)
            if index == 3:
                fourth_started.set()
            return KurtosisReviewScan((_result(info),))
        finally:
            with lock:
                active.pop(index)

    _thread_runner(monkeypatch, worker, workers=3)
    monkeypatch.setattr(process_module, "_review_resource_plan", lambda _infos, _maximum, **_kwargs: process_module._ReviewResourcePlan(3, 4 * GIB, credits))
    caplog.set_level(logging.INFO)
    scan = process_module.run_process_review([_info(index, tmp_path) for index in range(4)], {}, event_map={})
    assert started == [0, 2, 3, 1]
    assert [result.participant_id for result in scan.results] == ["P0", "P1", "P2", "P3"]
    assert max(observations) <= 4 * GIB
    assert "peak_reserved_bytes=4294967296" in caplog.text
    assert "oversize_fallbacks=0" in caplog.text


def test_oversized_jobs_run_alone_after_affordable_pending_jobs(monkeypatch, tmp_path, caplog):
    lock = Lock()
    credits = (5 * GIB, GIB, GIB, 6 * GIB)
    active = {}
    observations = []

    def worker(info, *_args):
        index = int(info.subject_id[1:])
        with lock:
            active[index] = credits[index]
            observations.append((tuple(active), sum(active.values())))
        try:
            time.sleep(0.01)
            return KurtosisReviewScan((_result(info),))
        finally:
            with lock:
                active.pop(index)

    _thread_runner(monkeypatch, worker)
    monkeypatch.setattr(process_module, "_review_resource_plan", lambda _infos, _maximum, **_kwargs: process_module._ReviewResourcePlan(2, 2 * GIB, credits))
    caplog.set_level(logging.INFO)
    scan = process_module.run_process_review([_info(index, tmp_path) for index in range(4)], {}, event_map={})
    assert len(scan.results) == 4 and not scan.cancelled
    assert all(len(indices) == 1 if reserved > 2 * GIB else reserved <= 2 * GIB for indices, reserved in observations)
    assert "peak_reserved_bytes=6442450944" in caplog.text
    assert "oversize_fallbacks=2" in caplog.text


def _spawn_probe(info, settings, *_args, job_index=None):
    """Tiny real-spawn task checks initializer, transport and child identity."""
    from threadpoolctl import threadpool_info
    from Main_App.processing import preflight_qc_cache
    from Main_App.processing.prepared_fir import current_prepared_fir_cache
    from Main_App.workers.eeg_worker_runtime import worker_fir_scope

    with worker_fir_scope():
        cache = current_prepared_fir_cache()
    process_module._emit_worker_message({"type": "progress", "message": "Spawned probe ready"})
    return KurtosisReviewScan((_result(info, evidence={
        "pid": os.getpid(), "pools": threadpool_info(),
        "cache_owned": cache is not None,
        "publication_gate": preflight_qc_cache._REVIEW_PUBLICATION_GATE is not None,
        "scientific_setting": settings["scientific_setting"],
    }),))


@pytest.mark.parametrize("dynamic", [False, True])
def test_real_spawn_applies_existing_initializer_without_qt_or_eeg(monkeypatch, tmp_path, dynamic):
    from threadpoolctl import threadpool_info
    from Main_App.workers.review_resource_budget import ReviewMemorySnapshot

    parent_pools = threadpool_info()
    monkeypatch.setattr(process_module, "_run_one_review", _spawn_probe)
    plan = process_module._ReviewResourcePlan(2, 2 * GIB, (GIB,) * 3, (None,) * 3, (False,) * 3, dynamic=dynamic)
    monkeypatch.setattr(process_module, "_review_resource_plan", lambda *_args, **_kwargs: plan)
    monkeypatch.setattr(process_module, "_review_memory_snapshot", lambda: ReviewMemorySnapshot(16 * GIB, 12 * GIB))
    scan = process_module.run_process_review(
        [_info(index, tmp_path) for index in range(3)], {"scientific_setting": 19, "project_root": tmp_path}, event_map={},
    )
    assert len(scan.results) == 3 and not scan.cancelled and not scan.errors
    for result in scan.results:
        assert result.evidence["pid"] != os.getpid()
        assert result.evidence["cache_owned"]
        assert result.evidence["publication_gate"] is dynamic
        assert result.evidence["scientific_setting"] == 19
        assert result.evidence["pools"]
        assert all(pool["num_threads"] == 1 for pool in result.evidence["pools"])
    assert threadpool_info() == parent_pools
