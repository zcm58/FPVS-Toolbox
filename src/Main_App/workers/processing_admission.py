"""Live file admission for the normal EEG process pool, without GUI state."""

from __future__ import annotations

from dataclasses import dataclass
from queue import Empty

from Main_App.workers.mp_env import set_blas_threads_multiprocess
from Main_App.workers.processing_resource_budget import build_processing_estimate
from Main_App.workers.review_resource_budget import (
    ReviewMemoryProbeError,
    ReviewMemorySnapshot,
    memory_admission_fits,
    phase_capacity_action,
    probe_memory_snapshot,
    probe_owned_memory,
    single_review_capacity_bytes,
)


@dataclass(frozen=True)
class AdmissionWait:
    reason: str
    snapshot: ReviewMemorySnapshot | None = None
    physical_shortfall_bytes: int | None = None
    commit_shortfall_bytes: int | None = None

    @classmethod
    def for_shortfall(cls, snapshot, physical_bytes, commit_bytes):
        if commit_bytes is None:
            reason = "commit_unavailable"
        elif physical_bytes and commit_bytes:
            reason = "physical_and_commit"
        elif physical_bytes:
            reason = "physical_ram"
        else:
            reason = "windows_commit"
        return cls(reason, snapshot, physical_bytes, commit_bytes)


class ProcessingAdmission:
    """Reserve whole-file credits, persistent worker floors and one fallback.

    Only PID/creation-time matched workers earn resident/private memory credit.
    A source-rate fallback borrows the single emergency reserve until its file
    completes. Uncharacterized files retain an exclusive native execution path.
    """

    def __init__(self, files, settings, event_map, context):
        from Main_App.processing.recording_job_settings import recording_job_settings

        self.job_settings = tuple(recording_job_settings(path, settings) for path in files)
        self.estimates = tuple(
            build_processing_estimate(path, settings, event_map)
            for path, settings in zip(files, self.job_settings, strict=True)
        )
        snapshot = self.snapshot()
        self.exclusive = tuple(
            estimate is None
            or single_review_capacity_bytes(snapshot, estimate.healthy_bytes) > snapshot.total_bytes
            for estimate in self.estimates
        )
        self.credits = tuple(
            0 if exclusive else estimate.healthy_bytes
            for estimate, exclusive in zip(self.estimates, self.exclusive, strict=True)
        )
        self.events = context.Queue()
        self.grant_events = tuple(context.Event() for _ in files)
        self.grant_status = context.Array("b", len(files), lock=False)
        self.cancel_event = context.Event()
        self.active = {}
        self.final_tails = set()
        self.workers = {}
        self.requests = {}
        self.emergency_owner = None
        self.solo_owner = None
        self.population = 0
        self.last_wait: AdmissionWait | None = None
        self.phase_wait: AdmissionWait | None = None

    @staticmethod
    def snapshot():
        snapshot = probe_memory_snapshot()
        if (type(snapshot.total_bytes) is not int or snapshot.total_bytes <= 0
                or type(snapshot.physical_available_bytes) is not int
                or not 0 <= snapshot.physical_available_bytes <= snapshot.total_bytes
                or (snapshot.commit_required and type(snapshot.commit_available_bytes) is not int)
                or (snapshot.commit_available_bytes is not None and snapshot.commit_available_bytes < 0)):
            raise ReviewMemoryProbeError("Live processing RAM/Windows commit headroom is unavailable.")
        return snapshot

    def initializer_args(self):
        return (self.events, self.grant_events, self.grant_status, self.cancel_event,
                self.estimates, self.exclusive)

    def drain(self):
        while True:
            try:
                message = self.events.get_nowait()
            except Empty:
                return
            index = message.get("index")
            if type(index) is not int or not 0 <= index < len(self.estimates):
                raise ReviewMemoryProbeError("Invalid processing memory-control job identity.")
            if message.get("type") == "started":
                self.workers[int(message["pid"])] = (float(message["created"]), index)
            elif message.get("type") == "request":
                self.requests[index] = message.get("required_bytes")
            elif message.get("type") == "tail":
                # A finished Future can arrive ahead of its last queue message.
                if index not in self.active:
                    continue
                estimate = self.estimates[index]
                if self.exclusive[index] or estimate is None or index in self.final_tails:
                    raise ReviewMemoryProbeError("Unexpected final processing phase.")
                required = estimate.tail_bytes(*message["shape"])
                if required <= 0 or required > self.active[index]:
                    raise ReviewMemoryProbeError("Final processing phase exceeds its granted credit.")
                self.active[index] = required
                self.final_tails.add(index)
                if self.emergency_owner == index:
                    self.emergency_owner = None
            else:
                raise ReviewMemoryProbeError("Invalid processing memory-control message.")

    def fits(self, index=None, *, population=None, solo=False, granting=None, snapshot=None,
             owned_memory=None, group=(), on_denial=None):
        if owned_memory is None:
            self.drain()
            owned_memory = self._owned_memory()
        snapshot = self.snapshot() if snapshot is None else snapshot
        population = self.population if population is None else population
        credits = dict(self.active)
        if granting is not None:
            credits[granting[0]] = granting[1]
        indices = set(credits).union(group)
        if index is not None:
            indices.add(index)
        if any(self.exclusive[item] for item in indices) and len(indices) > 1:
            return False
        if self.solo_owner is not None and indices - {self.solo_owner}:
            return False
        reserve = 0 if solo else max((
            self.estimates[item].emergency_extra_bytes
            for item in indices
            if not self.exclusive[item] and item != self.solo_owner and item not in self.final_tails
        ), default=0)
        owner = granting[0] if granting is not None else self.emergency_owner
        if owner is not None:
            reserve = max(0, reserve - max(0, credits[owner] - self.credits[owner]))
        active_owned, idle_owned = owned_memory
        candidate_credit = sum(self.credits[item] for item in group) if group else 0
        if index is not None:
            candidate_credit += self.credits[index]
        return memory_admission_fits(
            snapshot, active_credits=credits, active_owned=active_owned,
            idle_owned=idle_owned, worker_count=population,
            candidate_credit=candidate_credit, emergency_reserve=reserve, on_denial=on_denial,
        )

    def _owned_memory(self):
        active_owned, idle_owned = {}, []
        for pid, (created, item) in tuple(self.workers.items()):
            # The final tail starts after source/cache work. Previous-phase
            # allocations may still be resident: reserve the whole tail on top.
            if item in self.final_tails:
                continue
            owned = probe_owned_memory(pid, created)
            if owned.uss_bytes is None and owned.private_commit_bytes is None:
                continue
            if item in self.active:
                active_owned[item] = owned
            else:
                idle_owned.append(owned)
        # A reused worker can already be running the next file while its new
        # start message is still in transit. Until all active identities are
        # known, no apparent idle process earns credit against an idle floor.
        if len(active_owned) < len(self.active):
            idle_owned = []
        return active_owned, idle_owned

    def _record_denial(self, snapshot, physical_bytes, commit_bytes):
        previous = self.last_wait
        if (previous is None or max(physical_bytes, commit_bytes or 0)
                < max(previous.physical_shortfall_bytes or 0, previous.commit_shortfall_bytes or 0)):
            self.last_wait = AdmissionWait.for_shortfall(snapshot, physical_bytes, commit_bytes)

    def _probe(self):
        self.drain()
        owned = self._owned_memory()
        return self.snapshot(), owned

    def first_fitting(self, indices, *, solo=False, population=None, probe=None):
        """Keep source order among jobs that fit; drain at exclusive boundaries."""
        self.last_wait = None
        snapshot, owned = self._probe() if probe is None else probe
        if self.requests:
            self.last_wait = self.phase_wait or AdmissionWait("phase_grant_pending", snapshot)
            return None
        if not snapshot.permits_workers(len(self.active) + 1):
            self.last_wait = AdmissionWait("live_worker_limit", snapshot)
            return None
        reason = "exclusive_boundary" if any(self.exclusive[item] for item in self.active) else "queue_boundary"
        if self.solo_owner is not None:
            reason = "solo_owner"
        on_denial = self._record_denial
        for offset, index in enumerate(indices):
            if self.exclusive[index] and (offset or self.active):
                reason = "exclusive_boundary"
                break
            if self.fits(index, solo=solo or self.solo_owner == index, population=population,
                         snapshot=snapshot, owned_memory=owned, on_denial=on_denial):
                self.last_wait = None
                return offset
            if self.exclusive[index]:
                break
        if self.last_wait is None:
            self.last_wait = AdmissionWait(reason, snapshot)
        return None

    def joint_fit(self, indices, population, *, probe=None):
        """Prove a source-order group can occupy the proposed worker population."""
        needed = population - len(self.active)
        if (not 0 < needed <= len(indices) or self.solo_owner is not None
                or any(self.exclusive[item] for item in self.active)):
            return False
        snapshot, owned = self._probe() if probe is None else probe
        if self.requests or not snapshot.permits_workers(population):
            return False
        group = []
        for index in indices:
            if self.exclusive[index]:
                break
            if self.fits(group=(*group, index), population=population, snapshot=snapshot, owned_memory=owned):
                group.append(index)
                if len(group) == needed:
                    return True
        return False

    def next_population(self, indices, ceiling):
        """Choose a drained pool size and any required singleton owner."""
        self.solo_owner = None
        probe = self._probe()
        for population in range(min(ceiling, len(indices)), 0, -1):
            if self.joint_fit(indices, population, probe=probe):
                self.last_wait = None
                return population, None
        # Check the known healthy native path without a hypothetical fallback.
        offset = self.first_fitting(indices, solo=True, population=1, probe=probe)
        if offset is None and indices:
            # Transient pressure can clear. A smaller host or cgroup cannot
            # release more than its total, even for a drained singleton.
            snapshot = probe[0]
            if single_review_capacity_bytes(snapshot, self.credits[indices[0]]) > snapshot.total_bytes:
                raise ReviewMemoryProbeError(
                    "Processing cannot fit the minimum recording and worker reserves within physical "
                    "memory capacity. Check the available host or container memory limit and restart processing."
                )
        return (0, None) if offset is None else (1, indices[offset])

    def submitted(self, index):
        self.active[index] = self.credits[index]

    def completed(self, index):
        self.active.pop(index, None)
        self.final_tails.discard(index)
        self.requests.pop(index, None)
        if self.emergency_owner == index:
            self.emergency_owner = None
        if self.solo_owner == index:
            self.solo_owner = None

    def reset_pool(self, population, solo_index=None):
        if self.active:
            raise RuntimeError("Cannot resize a processing pool with active files.")
        self.drain()
        self.workers.clear()
        self.population = population
        self.solo_owner = solo_index

    def grant_waiting(self):
        self.drain()
        self.phase_wait = None
        for index, required in tuple(self.requests.items()):
            if index not in self.active:
                raise ReviewMemoryProbeError("Processing memory request has no active file.")
            estimate = self.estimates[index]
            status = 0
            if (type(required) is not int or required <= 0 or estimate is None
                    or required > estimate.healthy_bytes + estimate.emergency_extra_bytes):
                status = -1
            elif required <= self.active[index]:
                status = 1
            elif self.emergency_owner is not None and self.emergency_owner not in self.requests:
                if self.phase_wait is None:
                    self.phase_wait = AdmissionWait("fallback_reserve_occupied")
                continue
            else:
                snapshot, owned_memory = self._probe()
                action = phase_capacity_action(
                    snapshot, self.population, index, required, self.active, self.requests,
                    self.credits, self.estimates, borrower=self.emergency_owner,
                )
                if action == "wait":
                    continue
                if action == "solo":
                    self.solo_owner = index
                if action == "reject":
                    status = -2
                else:
                    self.last_wait = None
                    if self.fits(granting=(index, required), snapshot=snapshot,
                                 owned_memory=owned_memory, on_denial=self._record_denial):
                        self.active[index] = required
                        self.emergency_owner = index
                        status = 1
                    elif self.phase_wait is None:
                        self.phase_wait = self.last_wait
            if status:
                self.grant_status[index] = status
                self.grant_events[index].set()
                del self.requests[index]

    def close(self):
        self.cancel_event.set()
        self.events.close()
        self.events.cancel_join_thread()


_worker_admission: ProcessingWorkerAdmission | None = None


def initialize_recording_worker(native_initializer, *admission_args) -> None:
    """Limit the child before its first numerical import, including profiling hooks."""
    global _worker_admission
    set_blas_threads_multiprocess()
    native_initializer()
    _worker_admission = ProcessingWorkerAdmission(*admission_args)


def current_worker_admission() -> ProcessingWorkerAdmission | None:
    return _worker_admission


class ProcessingWorkerAdmission:
    """One child's phase barriers; no settings, EEG values or results mutate."""

    def __init__(self, events, grants, statuses, cancelled, estimates, exclusive):
        self.events, self.grants, self.statuses = events, grants, statuses
        self.cancelled, self.estimates, self.exclusive = cancelled, estimates, exclusive
        self.index = None
        self.credit = 0
        events.cancel_join_thread()

    def start(self, index):
        import os
        import psutil

        self.index = index
        estimate = self.estimates[index]
        self.credit = estimate.healthy_bytes if estimate is not None else 0
        self.events.put({"type": "started", "index": index, "pid": os.getpid(),
                         "created": psutil.Process().create_time()})

    def request(self, required):
        index = self.index
        if index is None or self.exclusive[index] or required <= self.credit:
            return
        self.statuses[index] = 0
        self.grants[index].clear()
        self.events.put({"type": "request", "index": index, "required_bytes": required})
        while not self.cancelled.is_set():
            if self.grants[index].wait(0.1):
                status = self.statuses[index]
                if status == 1:
                    self.credit = required
                    return
                if status == -2:
                    raise MemoryError(
                        "Actual processing phase plus active pool and host reserves exceeds physical RAM. "
                        "Retry with fewer workers or more memory."
                    )
                raise MemoryError("Actual processing phase exceeds its validated memory reservation.")
        raise InterruptedError("Processing cancelled while awaiting memory admission.")

    def before_notch(self, channels, samples, sfreq):
        if self.index is not None and not self.exclusive[self.index]:
            estimate = self.estimates[self.index]
            if estimate.deferred_notch_bytes:
                geometry = estimate.geometry
                if (not 0 < channels <= geometry.loaded_channels or samples != geometry.source_n_times
                        or sfreq != geometry.source_rate_hz):
                    raise MemoryError("Actual FFT multi-notch grid exceeds its validated memory reservation.")
                self.request(estimate.deferred_notch_bytes)

    def before_kurtosis(self, *shape):
        import math
        from Main_App.workers.review_resource_budget import actual_scoring_bytes

        if self.index is not None and not self.exclusive[self.index]:
            estimate = self.estimates[self.index]
            geometry = estimate.geometry
            target_samples = math.ceil(
                geometry.source_n_times * geometry.target_rate_hz / geometry.source_rate_hz)
            # Repairs and cache publication follow scoring before the tail
            # barrier. Source-rate fallback therefore needs its complete file
            # credit now, even when kurtosis alone fits the healthy reservation.
            prefix = (estimate.source_rate_phase_bytes
                      if shape[1] == geometry.source_n_times or shape[1] > target_samples
                      else estimate.healthy_bytes)
            self.request(max(prefix, actual_scoring_bytes(*shape, builtin_kurtosis=estimate.builtin_kurtosis)))

    def before_tail(self, raw):
        if self.index is not None and not self.exclusive[self.index]:
            estimate = self.estimates[self.index]
            shape = (len(raw.ch_names), int(raw.n_times), float(raw.info["sfreq"]))
            required = estimate.tail_bytes(*shape)
            self.request(required)
            self.events.put({"type": "tail", "index": self.index, "shape": shape})
            self.credit = required

    def before_finish(self, raw):
        """Always guard repairs/cache publication, including disabled kurtosis."""
        if self.index is not None and not self.exclusive[self.index]:
            estimate = self.estimates[self.index]
            actual_tail = estimate.tail_bytes(len(raw.ch_names), int(raw.n_times), float(raw.info["sfreq"]))
            required = (estimate.source_rate_phase_bytes
                        if float(raw.info["sfreq"]) == estimate.geometry.source_rate_hz
                        else estimate.healthy_bytes)
            self.request(max(required, actual_tail))
