"""Independent public scheduling and real scalar IPC controls, without EEG I/O."""

from concurrent.futures import Future
from copy import deepcopy
from dataclasses import replace
from multiprocessing import get_context
from queue import Queue
from threading import Event
import time
from types import SimpleNamespace

import pytest

from Main_App.workers import mp_env
from Main_App.workers import process_runner as runner
from Main_App.workers import processing_admission as admission_module
from Main_App.workers.review_resource_budget import OwnedMemory, ReviewMemorySnapshot


GIB = 1024**3


class _Messages(Queue):
    closed = False

    def close(self):
        self.closed = True

    def cancel_join_thread(self):
        pass


class _Context:
    def __init__(self):
        self.messages = _Messages()

    def Queue(self):
        return self.messages

    def Event(self):
        return Event()

    def Array(self, _type, count, **_kwargs):
        return [0] * count


def _estimate():
    return SimpleNamespace(healthy_bytes=2 * GIB, emergency_extra_bytes=GIB)


def _controller(monkeypatch, tmp_path, *, snapshot, unknown=(), count=4, worker_ceiling=3):
    context, pools, submissions, lifecycle = _Context(), [], [], []
    params = runner.RunParams(
        tmp_path, [tmp_path / f"P{i}.bdf" for i in range(count)],
        {"sentinel": [1, -0.0, "unchanged"]}, {"A": 21, "B": 22}, tmp_path, 3,
    )

    class Pool:
        def __init__(self, **kwargs):
            assert all(pool.closed for pool in pools), "Resize must drain and close the former pool."
            self.population, self.closed, self._processes = kwargs["max_workers"], False, {}
            pools.append(self)
            lifecycle.append(("create", self.population))

        def submit(self, function, path, settings, event_map, save_folder, project_root, index):
            assert function is runner._process_admitted_file
            future = Future()
            future.path = path
            submissions.append((path, deepcopy(settings), deepcopy(event_map), self.population))
            lifecycle.append(("submit", path.name))
            return future

        def shutdown(self, **_kwargs):
            self.closed = True
            lifecycle.append(("shutdown", self.population))

    def complete(futures, **_kwargs):
        done = set(futures)
        for future in done:
            if not future.done():
                future.set_result({"file": str(future.path), "status": "ok", "audit": {}})
                lifecycle.append(("complete", future.path.name))
        return done, set()

    monkeypatch.setattr(admission_module, "build_processing_estimate", lambda path, *_:
                        None if path.name in unknown else _estimate())
    monkeypatch.setattr(admission_module, "probe_memory_snapshot", snapshot)
    monkeypatch.setattr(admission_module, "probe_owned_memory", lambda *_: OwnedMemory())
    monkeypatch.setattr(runner, "get_context", lambda _method: context)
    if worker_ceiling is not None:
        monkeypatch.setattr(runner, "compute_dynamic_worker_ceiling", lambda _: worker_ceiling)
    monkeypatch.setattr(runner, "ProcessPoolExecutor", Pool)
    monkeypatch.setattr(runner, "wait", complete)
    monkeypatch.setattr(runner, "_memory_ok", lambda _: (True, 20.0))
    monkeypatch.setattr(runner, "_scavenge_stale_memmaps", lambda: None)
    monkeypatch.setattr(runner, "_condition_repair_sources_for_files", lambda *_: {})
    monkeypatch.setattr(runner, "reconcile_condition_interpolation_sources", lambda *_a, **_k: ({}, []))
    monkeypatch.setattr(runner, "_with_current_condition_repairs", lambda settings, *_a, **_k: dict(settings))
    return params, context, pools, submissions, lifecycle


@pytest.mark.parametrize("recover", [False, True])
def test_fresh_pressure_before_first_enqueue_recovers_or_cancels(monkeypatch, tmp_path, recover):
    probes = 0
    cancel = Event()

    def snapshot():
        nonlocal probes
        probes += 1
        if probes >= 8 and not recover:
            cancel.set()
        return ReviewMemorySnapshot(16 * GIB, (12 if recover and probes >= 8 else 1) * GIB,
                                    12 * GIB, True)

    params, context, pools, submissions, _ = _controller(monkeypatch, tmp_path, snapshot=snapshot)
    messages = Queue()
    outcome = runner.run_project_parallel(params, messages, cancel)
    assert probes >= 8
    assert context.messages.closed and all(pool.closed for pool in pools)
    assert [row for row in messages.queue if row["type"] == "done"] == [outcome]
    if recover:
        assert outcome["status"] == "success" and len(submissions) == 4
    else:
        assert outcome["status"] == "cancelled" and not submissions
        assert outcome["interrupted_files"] == [str(path) for path in params.data_files]


@pytest.mark.parametrize("stage", ["before_setup", "source_check", "final_memory_probe"])
def test_cancel_rechecked_before_reconciliation_and_submission(monkeypatch, tmp_path, stage):
    cancel = Event()
    params, context, pools, submissions, _ = _controller(
        monkeypatch, tmp_path, snapshot=lambda: ReviewMemorySnapshot(16 * GIB, 12 * GIB, 12 * GIB, True),
    )
    if stage == "final_memory_probe":
        def memory_ok(_ratio):
            cancel.set()
            return True, 20.0
        monkeypatch.setattr(runner, "_memory_ok", memory_ok)
    else:
        if stage == "before_setup":
            cancel.set()
        def sources(*_args):
            assert stage == "source_check"
            cancel.set()
            return {}
        monkeypatch.setattr(runner, "_condition_repair_sources_for_files", sources)
        monkeypatch.setattr(runner, "reconcile_condition_interpolation_sources",
                            lambda *_a, **_kw: pytest.fail("Cancelled run must not reconcile repairs"))
    messages = Queue()
    outcome = runner.run_project_parallel(params, messages, cancel)
    assert list(messages.queue) == [outcome]
    assert outcome["status"] == "cancelled" and not submissions
    assert outcome["interrupted_files"] == [str(path) for path in params.data_files]
    if stage == "final_memory_probe":
        assert context.messages.closed and all(pool.closed for pool in pools)
    else:
        assert not pools


def test_public_scheduler_preserves_source_order_and_worker_payloads(monkeypatch, tmp_path):
    def snapshot():
        return ReviewMemorySnapshot(32 * GIB, 24 * GIB, 24 * GIB, True)
    params, context, pools, submissions, _ = _controller(monkeypatch, tmp_path, snapshot=snapshot)
    original_settings, original_events = deepcopy(params.settings), deepcopy(params.event_map)
    outcome = runner.run_project_parallel(params, Queue())
    assert outcome["status"] == "success" and outcome["count"] == 4
    assert [row[0] for row in submissions] == params.data_files
    assert all(row[1] == original_settings and row[2] == original_events for row in submissions)
    assert params.settings == original_settings and params.event_map == original_events
    assert context.messages.closed and all(pool.closed for pool in pools)


@pytest.mark.parametrize("host_gib,live_gib,quota_cpus", [(8, 8, None), (32, 8, None), (32, 32, 2)])
def test_live_limits_serialize_public_processing_despite_explicit_override(
    monkeypatch, tmp_path, host_gib, live_gib, quota_cpus,
):
    def snapshot():
        return ReviewMemorySnapshot(live_gib * GIB, 7 * GIB, 7 * GIB, True, quota_cpus)

    monkeypatch.setattr(mp_env, "cgroup_limits", lambda: (None, None, None))
    monkeypatch.setattr(mp_env.os, "process_cpu_count", lambda: 24, raising=False)
    monkeypatch.setattr(mp_env.psutil, "virtual_memory", lambda: SimpleNamespace(total=host_gib * GIB))
    monkeypatch.setattr(mp_env.psutil.Process, "cpu_affinity", lambda _: list(range(24)), raising=False)
    params, context, pools, submissions, lifecycle = _controller(
        monkeypatch, tmp_path, snapshot=snapshot, worker_ceiling=None,
    )
    params = replace(params, max_workers=16)
    monkeypatch.setattr(admission_module, "build_processing_estimate", lambda *_:
                        SimpleNamespace(healthy_bytes=GIB // 2, emergency_extra_bytes=0))

    outcome = runner.run_project_parallel(params)

    assert outcome["status"] == "success"
    assert [row[0] for row in submissions] == params.data_files
    assert [pool.population for pool in pools] == [1]
    assert lifecycle[1:-1] == [
        (event, path.name) for path in params.data_files for event in ("submit", "complete")
    ]
    assert context.messages.closed and all(pool.closed for pool in pools)


@pytest.mark.parametrize(("physical", "commit"), [(8, 14), (14, 8)])
def test_normal_runner_reuses_one_worker_when_a_second_recording_cannot_fit(
    monkeypatch, tmp_path, physical, commit,
):
    params, context, pools, submissions, lifecycle = _controller(
        monkeypatch, tmp_path,
        snapshot=lambda: ReviewMemorySnapshot(16 * GIB, physical * GIB, commit * GIB, True),
        worker_ceiling=4,
    )
    monkeypatch.setattr(admission_module, "build_processing_estimate", lambda *_:
                        SimpleNamespace(healthy_bytes=4 * GIB, emergency_extra_bytes=0))

    assert runner.run_project_parallel(params)["status"] == "success"
    assert [pool.population for pool in pools] == [1]
    assert [row[0] for row in submissions] == params.data_files
    assert lifecycle[1:-1] == [
        (event, path.name) for path in params.data_files for event in ("submit", "complete")
    ]
    assert context.messages.closed and pools[0].closed


def test_idle_pool_starts_smaller_pending_files_before_the_next_exclusive_boundary(monkeypatch, tmp_path):
    def snapshot():
        available = (8 if len(submissions) < 2 else 20) * GIB
        return ReviewMemorySnapshot(32 * GIB, available, available, True)

    # The coordinator's first probe occurs after the fixture has been created.
    params, _, pools, submissions, lifecycle = _controller(
        monkeypatch, tmp_path, snapshot=snapshot, count=5, worker_ceiling=4,
    )
    def estimate(path, *_):
        if path == params.data_files[3]:
            return None
        return SimpleNamespace(healthy_bytes=(9 if path == params.data_files[0] else 2) * GIB,
                               emergency_extra_bytes=0)

    monkeypatch.setattr(admission_module, "build_processing_estimate", estimate)
    assert runner.run_project_parallel(params)["status"] == "success"
    assert [pool.population for pool in pools] == [2, 1]
    assert [row[0] for row in submissions] == [params.data_files[i] for i in (1, 2, 0, 3, 4)]
    assert lifecycle.index(("complete", "P0.bdf")) < lifecycle.index(("submit", "P3.bdf"))
    assert lifecycle.index(("complete", "P3.bdf")) < lifecycle.index(("submit", "P4.bdf"))


@pytest.mark.parametrize("recover", [True, False])
def test_soft_cap_reclaims_used_pool_only_after_drain(monkeypatch, tmp_path, recover):
    cancel = Event()
    checks = 0

    def snapshot():
        # A retained worker keeps usage above 85% even though both credits fit.
        pressure = submissions and (not pools[0].closed or not recover)
        return ReviewMemorySnapshot(32 * GIB, 9 * GIB // 2 if pressure else 5 * GIB, 12 * GIB, True)

    def virtual_memory():
        nonlocal checks
        checks += 1
        if checks >= 6:
            cancel.set()
        memory = snapshot()
        return SimpleNamespace(percent=100 * (1 - memory.physical_available_bytes / memory.total_bytes))

    memory_ok = runner._memory_ok
    params, context, pools, submissions, lifecycle = _controller(
        monkeypatch, tmp_path, snapshot=snapshot, count=2, worker_ceiling=2,
    )
    monkeypatch.setattr(admission_module, "build_processing_estimate", lambda *_:
                        SimpleNamespace(healthy_bytes=GIB // 4, emergency_extra_bytes=0))
    monkeypatch.setattr(runner, "_memory_ok", memory_ok)
    monkeypatch.setattr(runner.psutil, "virtual_memory", virtual_memory)

    outcome = runner.run_project_parallel(replace(params, memory_check_interval_s=0.01), cancel_event=cancel)

    assert outcome["status"] == ("success" if recover else "cancelled")
    assert lifecycle[:4] == [("create", 2), ("submit", "P0.bdf"), ("complete", "P0.bdf"), ("shutdown", 2)]
    assert [row[0] for row in submissions] == (params.data_files if recover else params.data_files[:1])
    assert len(pools) <= 2
    assert context.messages.closed and all(pool.closed for pool in pools)


def test_normal_runner_reports_soft_cap_idle_wait_separately_from_ram_and_commit(
    monkeypatch, tmp_path, caplog,
):
    params, _, _, submissions, _ = _controller(
        monkeypatch, tmp_path, count=2,
        snapshot=lambda: ReviewMemorySnapshot(32 * GIB, 24 * GIB, 24 * GIB, True),
    )
    mem_checks = iter([(False, 90.0)])
    monkeypatch.setattr(runner, "_memory_ok", lambda _: next(mem_checks, (True, 20.0)))

    with caplog.at_level("INFO", logger=runner.logger.name):
        assert runner.run_project_parallel(params)["status"] == "success"

    assert len(submissions) == 2
    assert "reason=system_ram_soft_limit activity=idle active_files=0" in caplog.text
    assert "memory_percent=90.0 memory_soft_limit_ratio=0.85" in caplog.text
    assert "processing_memory_wait_summary reason=system_ram_soft_limit activity=idle episodes=1 wait_seconds=" in caplog.text
    assert "reason=physical_ram" not in caplog.text and "reason=windows_commit" not in caplog.text
    assert "pool_starts=1" in caplog.text


def test_budget_and_dispatch_use_the_same_recording_evidence(monkeypatch, tmp_path):
    params, _, _, submissions, _ = _controller(monkeypatch, tmp_path, snapshot=lambda:
        ReviewMemorySnapshot(32 * GIB, 24 * GIB, 24 * GIB, True))
    files = params.data_files
    plans_key = "_fpvs_preflight_event_plans_by_file"
    decisions_key = "kurtosis_review_decisions_by_recording"
    # Include a filename-only historical plan and an explicit repeated-recording ID.
    params.settings.update({
        plans_key: {str(files[0]): {"plan": 0}, files[1].name: {"plan": 1},
                    str(files[2]): None, files[2].name: {"plan": 2}},
        decisions_key: {" visit a ": {"Pz": "reviewed"}, "VISIT A": {"Pz": "older duplicate"},
                        "p1": {"Fz": "rejected"}, "outside batch": {"X": "unrelated"}},
        "_fpvs_recording_id_by_file": {str(files[0]): "Visit A"},
        "_fpvs_processing_fingerprint": "project-wide",
        "_fpvs_expected_plan_fingerprint": "expected-cells",
    })
    original = deepcopy(params.settings)
    admitted = {}

    def estimate(path, job, events):
        admitted[path] = deepcopy(job)
        return _estimate()

    monkeypatch.setattr(admission_module, "build_processing_estimate", estimate)
    assert runner.run_project_parallel(params)["status"] == "success"
    assert params.settings == original
    for path, submitted, _, _ in submissions:
        assert submitted == admitted[path]
        assert str(files[0]) not in submitted[plans_key] or path == files[0]
        assert "outside batch" not in submitted[decisions_key]
        baseline = runner._settings_for_file(path, original)
        current = runner._settings_for_file(path, submitted)
        for key in (plans_key, decisions_key):
            baseline.pop(key)
            current.pop(key)
        assert baseline == current
        if path == files[-1]:
            for settings in (original, submitted):
                with pytest.raises(RuntimeError, match="No reviewed preflight marker plan"):
                    runner._preflight_event_plan_for_file(path, settings)
        else:
            assert runner._preflight_event_plan_for_file(path, original) == runner._preflight_event_plan_for_file(path, submitted)


def test_unknown_middle_file_drains_and_runs_exclusively_then_pool_recovers(monkeypatch, tmp_path):
    def snapshot():
        return ReviewMemorySnapshot(32 * GIB, 24 * GIB, 24 * GIB, True)
    params, context, pools, submissions, lifecycle = _controller(
        monkeypatch, tmp_path, snapshot=snapshot, unknown={"P1.bdf"},
    )
    outcome = runner.run_project_parallel(params, Queue())
    assert outcome["status"] == "success"
    assert [row[0] for row in submissions] == params.data_files
    assert [row[3] for row in submissions] == [1, 1, 2, 2]
    assert lifecycle.index(("complete", "P0.bdf")) < lifecycle.index(("submit", "P1.bdf"))
    assert lifecycle.index(("complete", "P1.bdf")) < lifecycle.index(("submit", "P2.bdf"))
    assert context.messages.closed and all(pool.closed for pool in pools)


@pytest.mark.parametrize("recovered_available,expected_population", [
    (28 * GIB, 12),
    (11 * GIB // 2, 3),
])
def test_staggered_completions_drain_reduced_pool_after_full_or_partial_recovery(
    monkeypatch, tmp_path, recovered_available, expected_population,
):
    def snapshot():
        # With a 2-GiB host margin and 1-GiB runtime floors, 4.5 GiB
        # supports two 128-MiB jobs but cannot create a three-worker pool.
        available = 9 * GIB // 2 if len(submissions) < 2 else recovered_available
        return ReviewMemorySnapshot(32 * GIB, available, available, True)

    params, context, pools, submissions, lifecycle = _controller(
        monkeypatch, tmp_path, snapshot=snapshot, count=14,
    )
    params = replace(params, max_workers=12)
    monkeypatch.setattr(runner, "compute_dynamic_worker_ceiling", lambda _: 12)
    monkeypatch.setattr(admission_module, "build_processing_estimate", lambda *_:
                        SimpleNamespace(healthy_bytes=GIB // 8, emergency_extra_bytes=0))

    def complete_one(futures, **_kwargs):
        # Completing every future together hides the starvation: the former
        # controller refilled a small pool after each staggered completion.
        pending = list(futures)
        future = pending[0]
        future.set_result({"file": str(future.path), "status": "ok", "audit": {}})
        lifecycle.append(("complete", future.path.name))
        return {future}, set(pending[1:])

    monkeypatch.setattr(runner, "wait", complete_one)
    original_settings, original_events = deepcopy(params.settings), deepcopy(params.event_map)
    messages = Queue()
    outcome = runner.run_project_parallel(params, messages)

    assert outcome["status"] == "success" and outcome["count"] == 14
    assert [pool.population for pool in pools] == [2, expected_population]
    third_submission = lifecycle.index(("submit", "P2.bdf"))
    assert lifecycle.index(("complete", "P0.bdf")) < third_submission
    assert lifecycle.index(("complete", "P1.bdf")) < third_submission
    assert lifecycle.index(("shutdown", 2)) < lifecycle.index(("create", expected_population))
    assert [row[3] for row in submissions] == [2, 2] + [expected_population] * 12
    assert [row[0] for row in submissions] == params.data_files
    assert all(row[1] == original_settings and row[2] == original_events for row in submissions)
    assert params.settings == original_settings and params.event_map == original_events
    assert [row for row in messages.queue if row["type"] == "done"] == [outcome]
    assert context.messages.closed and all(pool.closed for pool in pools)


@pytest.mark.parametrize("exclusive_tail", [False, True])
def test_recovery_refills_free_slot_when_remaining_batch_cannot_grow(monkeypatch, tmp_path, exclusive_tail):
    def snapshot():
        available = (10 if len(submissions) < 2 else 28) * GIB
        return ReviewMemorySnapshot(32 * GIB, available, available, True)

    params, _, pools, submissions, lifecycle = _controller(
        monkeypatch, tmp_path, snapshot=snapshot, count=5 if exclusive_tail else 4,
        unknown={"P4.bdf"} if exclusive_tail else (),
    )

    def complete_one(futures, **_kwargs):
        future, *pending = futures
        future.set_result({"file": str(future.path), "status": "ok", "audit": {}})
        lifecycle.append(("complete", future.path.name))
        return {future}, set(pending)

    monkeypatch.setattr(runner, "wait", complete_one)
    result = runner.run_project_parallel(params, Queue())
    assert result["status"] == "success"
    assert [row[0] for row in submissions] == params.data_files
    assert lifecycle.index(("submit", "P2.bdf")) < lifecycle.index(("complete", "P1.bdf"))
    assert [pool.population for pool in pools] == ([2, 1] if exclusive_tail else [2])
    if exclusive_tail:
        assert lifecycle.index(("complete", "P3.bdf")) < lifecycle.index(("submit", "P4.bdf"))


def _request_in_spawned_child(arguments, result_queue):
    worker = admission_module.ProcessingWorkerAdmission(*arguments)
    worker.start(0)
    worker.request(3 * GIB)
    result_queue.put(("granted", worker.credit))


def test_real_spawn_queue_event_and_shared_status_grant_then_release_child(monkeypatch, tmp_path):
    context = get_context("spawn")
    monkeypatch.setattr(admission_module, "build_processing_estimate", lambda *_: _estimate())
    monkeypatch.setattr(admission_module, "probe_memory_snapshot", lambda:
                        ReviewMemorySnapshot(16 * GIB, 12 * GIB, 12 * GIB, True))
    monkeypatch.setattr(admission_module, "probe_owned_memory", lambda *_: OwnedMemory())
    admission = admission_module.ProcessingAdmission([tmp_path / "synthetic.bdf"], {}, {}, context)
    result_queue = context.Queue()
    child = context.Process(target=_request_in_spawned_child,
                            args=(admission.initializer_args(), result_queue))
    admission.population = 1
    admission.submitted(0)
    try:
        child.start()
        deadline = time.monotonic() + 20
        while child.is_alive() and time.monotonic() < deadline:
            admission.grant_waiting()
            child.join(timeout=0.01)
        assert not child.is_alive(), "Synthetic grant transport failed to make progress."
        assert child.exitcode == 0
        assert result_queue.get(timeout=2) == ("granted", 3 * GIB)
        assert admission.grant_status[0] == 1 and admission.grant_events[0].is_set()
    finally:
        admission.cancel_event.set()
        if child.pid is not None:
            child.join(timeout=1)
            if child.is_alive():
                child.terminate()
                child.join(timeout=2)
        admission.close()
        result_queue.close()
        result_queue.join_thread()
    assert not child.is_alive()
