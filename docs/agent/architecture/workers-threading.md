# Workers And Threading

Long-running work must not block the UI thread.

Future montage-aware processing composition must use these same worker,
cancellation, and lifecycle boundaries. The
[hardware/pipeline roadmap](hardware-pipeline-studio-roadmap.md) requires one
resolved scientific plan across preparation, normal processing, resume, and
condition repair; adding a device must not create a separate GUI execution path.

The canonical active import surface for Main App workers is
`src/Main_App/workers/`. It owns the Qt worker and multiprocessing bridge
implementations used by the main GUI, the process runner, multiprocessing
environment helpers, and the compatibility processing mixin. Historical
`Main_App.Performance` modules alias these same implementations. Logger names
and historical pickle lookup paths remain compatible.

The pool controller owns scheduling, terminal messages and the spawned per-file
entry point. The worker, admission controller and memory estimator share
`Main_App.processing.recording_job_settings` to select one recording's project
identity, group routing, marker plans and reviewed evidence. The per-file
pipeline calls `Main_App.processing.preprocessed_cache` for cache identity,
publication and restoration of Raw samples, geometry, canonical markers and
QC metadata. Filter precision evidence lives in `preprocessed_cache_info`.
Recording and kurtosis-review workers use `Main_App.workers.eeg_worker_runtime`
to set thread limits, allocate private memmaps and activate the process-owned
FIR cache for one recording at a time.

Standalone tools may keep tool-local workers when that is their public import
contract. Plot Generator keeps `_Worker` importable from
`Tools.Plot_Generator.worker`; helper modules under `src/Tools/Plot_Generator/`
own data collection, aggregation, and rendering logic while `worker.py` remains
the QObject signal shell.

Memory-admitted EEG preflight, QC preparation, normal processing and condition-cell
validation use `Main_App.workers.mp_env.compute_dynamic_worker_ceiling`. The ceiling
respects usable process CPUs and affinity, leaves one logical CPU available where
possible, and applies a positive project worker setting as an upper limit. Zero
selects the automatic RAM recommendation. The 8 GB tier (below 12 GiB of
usable capacity) has a hard one-worker ceiling, including with a positive project
setting. The next tiers below 40, 80 and 140 GiB default to 4, 7 and 16 workers.
At 140 GiB and above, usable CPU capacity sets the default. Above the 8 GB tier
an explicit positive setting may raise or lower the RAM recommendation within the
CPU and platform limits. Windows additionally
respects the 61-worker maximum supported by `ProcessPoolExecutor`. Linux
includes the process's cgroup CPU quota and memory limit across its visible
ancestors. Each stage separately checks current physical availability and, on
Windows, commit headroom. On Linux, each visible finite memory limit needs
readable current usage. Processing and QC recheck cgroup CPU limits and the
one-worker RAM tier before admitting new work. A falling limit leaves existing
jobs eligible for phase grants. An active pool retains every worker floor
until it drains. If a requested phase plus those floors and the host reserve
exceeds the new physical limit, report the capacity error immediately.
If every owner needs a grant and their combined reservation exceeds that
limit, reject any request that cannot fit alone first. If the group still
cannot advance, release one owner with a capacity error. A sole owner can finish without
reserving unused emergency memory. It must still pass both live checks.
Unsupported routes retain exclusive native work.
These checks cannot prevent another application allocating after a snapshot.

The shared RAM recommendations also serve `compute_effective_max_workers`.
That older API retains its twenty-worker ceiling for Sensitivity Analysis and
historical callers without live admission.
The GUI resolves project ceilings for each run. Direct preflight and kurtosis
calls use `project_worker_override` for current and legacy settings when the
caller omits `max_workers`. A positive value limits concurrency. Admission can
use fewer workers. Low headroom never changes the explicit RAM preload setting.

Preflight reserves marker and diagnostic-window evidence across the entire
recording. For a confirmed BioSemi64 BDF with characterized source geometry,
NumPy 2.3.1 and raw spectral screening disabled, waveform admission uses the
larger of the native BDF reader peak and a single protocol-locked occurrence's
working set. This includes the resident condition buffer, overlapping channel
selections, reconstruction of unique samples, and spatial and nonfinite-value
scratch. Other supported routes use the full-recording estimate. Each
reservation still has to fit the current physical and commit limits.

Common long-running work:

- EEG preprocessing and post-processing.
- `Main_App.workers.cell_validation_pool` optionally dispatches independent
  recording-condition artifact validation in ordered read-only threads. The
  default `reconcile_recording_condition_outputs` call and metadata-only mode
  retain the native serial loop. Each opted-in task uses a fresh context rather
  than inheriting mutable XLSX/validation caches; every native checksum, schema,
  source/protocol identity and receipt check still runs. Canonical plan order
  determines returned rows and the first exception, regardless of completion
  order. All readers close before the caller publishes a ledger or completion.
  Cell validation and resumed repairs use the shared process CPU, affinity,
  RAM tier and project ceiling. Each submission checks current physical RAM
  and Windows commit headroom without adding back owned memory or applying
  the Raw-worker floor. A 32 MiB scratch allowance plus bounded NPY metadata and
  declaration workspace reserves small header/checksum allocations, without
  loading dense FFT/metric arrays. Unknown, legacy, changed or oversized budget
  inputs run alone through the native validator. Reduced headroom drains current
  reads; an empty queue falls back to native serial work rather than waiting
  permanently or inventing a capacity failure. This is conservative admission,
  not protection against arbitrary concurrent external allocations.
- Frequency-QC provisional harmonic evidence uses the same ordered reader pool
  to hash independent native results. Its credit covers the JSON declaration
  and the fixed-size companion hash buffer. It reads companion bytes directly.
  Historical workbooks use the existing serial identity check.
- Plot generation and export.
- Statistics pipeline runs.
- File scanning over project folders.
- The optional thread-backend preprocessing-QC adapter starts `QcSourcePrefetchWorker` when step 2
  opens. Its QThread preloads sources sequentially, retains them through review,
  and closes them after the scanner releases its exclusive consumers. The
  worker's direct `request_finish()` uses thread-safe cancellation/events;
  a queued slot cannot interrupt its active loader. The GUI bridge handles
  worker/thread-finished signals and uses a responsive event loop for final
  cleanup, never a GUI-thread `wait()` or file deletion. The main window rejects
  Close until the review and worker cleanup release the prefetch bridge.
  Known participant exclusions never enter source hashing/loading. After each
  accepted review stage, the GUI sends current participant exclusions through
  the I/O-free `update_participant_exclusions` call. Pending work is vetoed;
  active reads finish under their existing owner, and background maintenance
  closes newly excluded ready sources and returns their staging budget.
  Borrowed sources remain exclusively owned until scanner release. A later
  re-inclusion can use the normal scanner fallback rather than restart
  speculative work. The worker performs maintenance while awaiting final
  cleanup, never by closing memmaps on the GUI thread.
  Step 6 reuses completed sources and stops queued speculative work. With a
  one-worker limit, finish an active prefetch before starting a foreground
  load. No-action steps 2, 3, and 5 show
  a brief counted summary with Continue; step 4 retains the editable electrode
  table and Save / Next. These controls have no timed delay or preload-completion
  requirement. CI coverage is `tests/gui/test_qc_source_prefetch_qt.py`; local
  verification uses source-cache, scanner, orchestration, and worker doubles.
- The standard GUI's QC-16 preparation uses the spawned review-only pool in
  `Main_App.workers.kurtosis_review_process`. A failed memory probe stops a
  settings-backed scan. Only the legacy settings-free path can use a worker
  count alone. The background scan classifies
  canonical exclusions and validates approved timing before scheduling eligible
  recordings. The CPU/affinity and current project ceiling bound the pool;
  Auto prepares batches on the qualified built-in route with up to seven workers
  within its shared RAM and CPU ceiling. Explicit worker limits and other
  routes retain the shared calculation. Initial memory pressure does not
  permanently shrink the ceiling. Pause refills for growth only when enough
  ordinary recordings remain queued to fill the larger pool after active jobs
  finish. A drained executor can resize with current headroom. A new pool needs
  a first-fit group of pending recordings whose combined credits, shared
  emergency reserve and worker floors fit both live memory limits. If headroom
  drops before submission, replan the idle pool. Uncharacterized recordings
  always run alone in a single-worker pool. On interruption, signal cancellation
  before joining workers that may be waiting for a grant. Every reservation includes all live
  worker floors, even when worker identity is still being established. The
  GUI-neutral `review_resource_budget` module obtains source-bound ordinary
  BDF geometry using the existing validated lazy loader and bounds loading,
  referencing, drops, filtering, resampling, raw AUTO QC, checkpoint restoration
  and target-rate kurtosis allocations. Each disk-backed job owns its preload map
  through the native scan, then closes and removes it before the worker accepts
  another recording. The shared RAM-preload mode allocates no disk map.
  Each preparation job receives the approved path-plan and display-QC entries
  for its recording, preserving ambiguous
  aliases for native validation. For AUTO raw-electrode screening the parent
  bounds the source-rate scratch arrays by the union of all approved intervals
  **before condition exclusions**. It verifies the canonical plan fingerprint,
  recording-specific protocol and event mapping, source sample rate, origin and
  length against the admitted BDF header. Missing or inconsistent plans retain
  the full-recording credit. The worker verifies the actual events and grid
  before screening. The original full-rate scoring reserve and its live grant
  remain available for all RAM tiers. Raw removed-electrode AUTO and
  automatic kurtosis interpolation are distinct settings. Unknown/annotation/
  unpinned routes retain the exclusive legacy source-size fallback. No signal
  arrays or cross-run geometry cache are retained by the scheduler.
  Before admissions, the first-fit queue refreshes OS physical availability
  and Windows CommitLimit-minus-CommitTotal. Reuse the Windows API binding
  and allocate a fresh result buffer for each poll. When both budgets cover all
  reservations and pool floors in full, admission skips process working-set
  queries. Otherwise the queue queries known owners and refreshes host headroom
  before deciding. Only matching-process unique resident pages offset physical
  reservations; private committed bytes offset the commit reservation separately.
  Shared RSS and pagefile-free bytes cannot
  be substituted. Missing ownership probes earn no memory credit. Worker floors
  cover every pool slot, including idle or not-yet-identified processes, with a
  separate host margin. Thus background
  RAM pressure pauses admissions with explicit waiting/resumed progress; recovery
  may reuse or replace the drained pool toward its full ceiling. These conservative estimates are scheduling credits, not a guarantee
  against arbitrary concurrent external allocations. The compatibility thread
  backend refreshes physical and commit headroom before running a second
  recording alongside a native singleton.
  One emergency reserve over active/prospective jobs covers a full-rate scoring
  fallback; unrelated pending recordings cannot prevent a smaller job starting. A
  runtime callback before every scoring copy, including warm checkpoints,
  passes immutable dimensions only; callbacks never enter persisted settings.
  Unexpected larger scoring requests use non-droppable control messages and
  per-job grants. Only one emergency borrower proceeds, prioritized over new
  jobs, and its reservation is released after its future/Raw cleanup completes.
  The unused part of that active/prospective reserve remains reserved during the loan and
  during prospective grant checks, including admission of additional files.
  Requests beyond the covered geometry fail before the scoring allocation.
  When no ordinary population fits current physical/commit headroom, a known
  healthy singleton may run with one pool floor and without reserving an
  unrequested hypothetical full-rate allocation. It stays alone through future
  cleanup. Its actual scoring request can use a smaller realized span, waits
  explicitly under temporary pressure, and fails before allocation if its exact
  bytes plus one worker/host reserve exceed physical capacity. A hypothetical
  full-rate bound alone does not reject otherwise successful healthy processing.
  A healthy preparation bound that cannot fit total physical capacity reports an
  actionable per-recording failure instead of waiting indefinitely. These
  failures are admission policy; they do not claim equivalence to successful
  native paging beyond physical capacity.
  Cancellation and parent failure release blocked requests cooperatively;
  numerical/statistical bodies and preprocessing order remain unchanged.
  Returned evidence keeps input order. Each
  process uses the existing main worker initializer,
  single-thread numerical policy, private memmaps and bounded prepared-FIR cache.
  Jobs call the shared serial evidence preparation and stop before interpolation,
  final reference and exports. Only evidence/progress returns to the parent;
  ordered results and all GUI callbacks remain on the background calling thread.
  Cancellation stops submissions and cooperatively waits for active Raw owners
  to close. The GUI skips parent source prefetch because Raw arrays cannot cross
  the spawn boundary. An explicit thread-backend caller can retain the existing
  prefetch adapter; a supplied prefetch is safely closed on the background scan
  thread before a process pool is budgeted. Prepared checkpoints bind native
  BLAS library/thread identity so earlier GUI-thread preparation cannot be reused
  as exact single-thread worker preparation. Unknown native policy is a cache miss.
- `Main_App.processing.qc_review_diagnostics` has a guarded exact integer-span
  path for the characterized MNE 1.9.0 finite float64, bounded, dyadic sample-rate
  domain. It retains the same consecutive-difference thresholds and onset/stop
  arithmetic; unknown inputs or changed detector/helper code use MNE. No
  preprocessing, interpolation, exclusion or receipt authority changes.
  `qc_review_diagnostics_cache` can reuse only the display-only report after
  binding source bytes/stat, current converted sample bytes, ordered occurrence
  scope, channels/references/bads, geometry/config, diagnostic implementation,
  packages and native numerical policy. The scanner still loads Raw, prepares
  evidence, verifies unchanged source content again, and closes its owner.
  Corrupt/unknown/memory-limited cache operations fall back to computation;
  cancellation propagates. Publication follows the scanner's second source
  proof. The `raw_diagnostics` namespace lives within the existing project
  preflight cache and clears through its existing cache-management workflow.
- `Main_App.io.buffered_fif` changes only the ordinary file I/O buffer to 1 MiB
  in an isolated, fingerprint-guarded copy of the characterized MNE save chain.
  Source-ready export and preprocessed-cache owners retain their paths, FIF
  block geometry, split handling, numerical formats, close/fsync and publication
  guards. No shared MNE global is patched. Unknown runtimes, changed writers or
  overridden Raw methods use public `Raw.save`; buffer allocation failure falls
  back to its original small-buffer open before header/data writing.
- Main App processing runs now receive a precomputed incremental plan from
  `Main_App.processing.processing_ledger` before `MpRunnerBridge.start()`.
  Workers receive only the files selected by that plan. Multi-group runs also
  receive a per-file output group-folder map so post-export writes into the
  condition-first/group-second Excel tree.
- Normal EEG processing uses live physical/Windows-commit admission for the
  complete file lifetime, including loading, preprocessing, condition epochs,
  FFT/export work and cleanup. Pool floors and host reserves remain part of the
  budget, and owned-memory offsets require matching process identity. Active
  jobs are accounted for until they finish; executors resize only after draining.
  Pool sizing checks a group of recordings against live headroom and all
  worker floors. A reduced pool drains for growth only if a larger group fits
  and enough queued recordings remain before the next exclusive boundary.
  Current jobs, phase grants and cancellation continue through
  the drain. Recheck cancellation after admission and progress callbacks,
  before submitting more work. A single recording that cannot fit even at
  total host capacity fails explicitly. If the system RAM cap blocks a
  submission, release a fully idle pool that has run jobs. A fresh executor
  has no worker memory to reclaim. Temporary pressure remains cancellable.
  For a slow run, inspect `processing_memory_admission` for the shortfall
  and `processing_memory_wait_summary` for seconds by reason and activity.
  Windows commit can block admission even with free physical RAM. Compare
  `worker_ceiling` and `peak_in_flight` in `mp_run_summary`.
  The scheduler keeps source order among recordings that fit. An exclusive
  recording waits for its predecessors to finish before starting. Each admitted
  job receives its own event plan and recording-specific kurtosis decision.
  The full project review and processing fingerprint stay with the coordinator.
  This keeps the estimator's 256 MiB metadata budget and one-million-object
  limit independent of cohort size for those two mappings.
  `processing_resource_budget` characterizes the native common-grid BDF route
  on CPython 3.13 with MNE 1.9.0, NumPy 2.3.1, SciPy 1.16.0 and pandas 2.3.0.
  Other runtime versions, custom metadata or unsupported geometries use one
  exclusive native worker until their allocation behavior is characterized.
  A conservative upper estimate larger than installed RAM also selects that
  fallback; it does not prove that the native operation is impossible. Supported
  files validate actual shape at an unconditional finish barrier, including
  disabled kurtosis and warm preparation checkpoints. The initial reservation
  can defer the notch allowance when the requested FIR cutoff would remove all
  notch targets. The worker checks the applied cutoff and obtains the original
  FFT allowance before allocating filter buffers if any target remains. The
  source-rate fallback must obtain its phase credit before repairs and cache
  publication. The later tail barrier accounts for the measured shape through
  epochs and export.
  After the source phase ends, the scheduler can admit more recordings using
  the smaller tail reservation. Resident memory from that process remains
  charged against available system memory. The run summary reports the pool
  size, peak submitted files, and peak overlap of timed worker executions.
- EEG preflight uses the shared worker ceiling with fresh whole-file memory credits
  before submissions. Active thread credits are retained in full because the
  parent also owns unrelated allocations; parent RSS/USS is not reclaimed as
  per-job credit. Unknown or unqualified over-host estimates run exclusively
  through the native chunked route. Unavailable required host information reports an
  actionable resource error. Each admitted recording can independently read its
  BDF and evaluate its spectrum within that same reservation. The coordinator
  can start a smaller recording while a larger one waits for memory. Exclusive
  recordings form queue boundaries. Results retain their canonical order.
  If no ordinary candidate fits and a worker slot is free, preflight can count
  packed Status transitions on confirmed, annotation-free BioSemi64
  recordings with raw spectral screening off, including when the ordinary
  estimate exceeds host capacity. Over-host recovery runs once active work
  drains. Otherwise the probe can run beside active recordings when their
  reservations and the candidate's minimum estimate fit live headroom. It shares
  the recording I/O limit. The coordinator refreshes physical and commit
  headroom before admitting the recording. The count bounds retained marker
  evidence.
  On the pinned, qualified reader, cold BIDS admission and
  native event detection read Status using one output row while preserving
  physical record offsets. A worker admitted at that reservation requires the
  single-row read. The reservation includes the physical decoder batches,
  dense event-array scratch, occurrence scoring and both live memory checks.
  Other inputs retain the ordinary reader allowance. The worker checks the
  source identity and native event count before building the event plan.
- Each persistent processing pool worker owns one bounded prepared-FIR cache
  for that batch. The initializer creates it after configuring numerical thread
  limits. A per-file context is always reset on return or exception; only
  immutable coefficient/kernel bytes survive between that worker's files.
  The 4 MiB cap includes coefficient-key and result buffers. Reinitialization
  closes the prior cache, ordinary process exit closes it, and forced pool
  termination releases it with the process. Direct preprocessing outside an
  explicit cache scope retains no kernel. No cache crosses worker processes,
  batches or project settings serialization.
  Native thread limits remain under the worker initializer's ownership and
  stay fixed during its processing work; kernel preparation observes that
  policy without changing it. Cache identities distinguish native library and
  thread-count changes between calls.
- After a successful Main App processing run, `PostProcessingPipelineWorker`
  runs `processing.post_processing_pipeline.PostProcessingPipeline` in a background
  `QThread`. The operation takes ordinary progress callbacks, closes its read
  caches, and returns its result. The Qt adapter emits that result once. The full
  order is frequency-domain QC acceptance, neutral FullFFT provenance,
  harmonic selection, the standard Stats-ready Summed BCA export, the additive
  full-audit analysis-ready export. This worker is orchestration only. Harmonic
  selection, standard Summed BCA export and full-audit workbook generation
  remain owned by their processing, Stats and `Main_App.exports` modules.
  LORETA checks for current source-map bundles on activation and prepares them
  in its own cancellable worker when needed. Both workflows use the accepted
  canonical included-harmonic list.
  For a canonical repeated-session project, the participant-keyed legacy
  Stats-ready workbook is non-applicable. The worker emits a successful skip
  step without touching an existing artifact. The recording-aware full-audit
  export still runs.
- After accepted frequency-domain QC is marked current, the full pipeline
  writes or revalidates processing-owned neutral FullFFT provenance before it
  attempts harmonic selection or any selection-derived export. That
  header-only record is independent of the standard Summed-BCA selection and
  is the common provenance gate for Free Harmonic Clustering GUI inspection
  and direct preparation.
  Before presenting findings, the worker checks completed candidate workbook
  geometry against the project's montage and channel-label mapping, respecting
  validated cohort exclusions without requiring a completed new review. A
  mismatch reports the saved and requested mapping before ROI/report work.
  Failed neutral provenance stops harmonic selection and its consumers; failed
  harmonic selection stops its dependent exports. The original failure remains
  the recovery reason.
- Accepting the summed-BCA review starts `FrequencyDomainQcDecisionWorker`
  through `gui/frequency_domain_qc_handoff.py`. Report/provenance generation,
  decision persistence, and the tools-metadata reread run on that worker, never
  in the dialog-close callback. The main shell stays on a locked "Saving QC
  Decisions" activity page and regains focus once when the review closes. The
  GUI bridge applies returned tools metadata and resumes the existing pipeline
  only after the save thread exits and its worker has finished destruction.
  The GUI timer checks for native thread exit without blocking the event loop
  or releasing the wrappers during teardown. Save errors keep downstream
  outputs stale, show the failure, and release the run controls. Closing the
  app is blocked until the save finishes. The shared Start/Stop action is
  disabled during this non-cancellable save. The continuation also disables the
  action and labels it "Preparing Outputs…": the post-processing worker has no
  cancellation API. Existing completion, failure and cancelled-review paths
  restore Start Processing or Resume Post-processing; worker progress never
  steals focus.
  This changes scheduling only, not decision validation or pipeline ordering.
  Visible smoke: accept a summed-BCA review, verify the main window and spinner
  remain visible/responsive while saving, then verify processing resumes. A
  save failure must show an error and leave Resume Post-processing available.
  The delayed-save heartbeat smoke test is registered for CI; local Qt execution
  remains prohibited.
- Once harmonic selection succeeds, the worker activates the canonical
  selection fingerprint. A changed fingerprint marks the Stats-ready,
  full-audit, L2-MNE Hauk source-PSD map, and eLORETA Hauk source-PSD map
  derivatives stale before export; an identical fingerprint leaves current
  derivatives current.
  Each successful atomic file or directory publication is marked current
  independently, while a failed rebuild restores the preceding artifact and
  records `failed` for the newly required fingerprint.
- Downstream post-processing starts only after the processing ledger update
  succeeds. The LORETA source producers also require current ledger and
  selection inputs.
- `PostProcessingPipelineWorker` retains its text progress signal for logging
  and also emits structured phase progress as `(phase_id, completed_units,
  total_units, user_message)`. The main-thread GUI bridge uses that contract to
  replace completed per-file rows with downstream progress across frequency-
  domain QC, harmonic selection and workbook export. Numeric progress comes
  from the structured phase signal.
- Within frequency-domain QC, output readiness, ROI coverage, dataset indexing,
  and report generation emit step-1 status messages and INFO timing records.
  The report's friendly substage messages use structured phase progress; technical
  details stay in the log. These timings finish before the GUI review wait and
  never enter scientific report payloads or fingerprints. Visible smoke: verify
  the step-1 description advances through its checks without advancing to step 2
  or displaying technical diagnostics, then complete the unchanged review.
- `ProjectProcessingCacheResetWorker` performs recursive cache inspection and
  deletion in a background `QThread`. The GUI confirms the exact scope first,
  then locks project navigation, the active workspace, the Start button, and
  the shared processing start guard until the worker emits completion or
  failure; the worker never touches widgets.
- Settings harmonic recalculation runs its FullFFT-grid audit and harmonic
  selection in separate background `QThread` workers. Result, failure, text
  progress, structured phase progress, and thread-finished signals must pass
  through the main-thread `_SettingsWorkerUiBridge` before updating GUI state,
  opening review or result dialogs, or releasing controls. The harmonic worker
  emits selection milestones and forwards the synchronous post-processing operation's
  `(phase_id, completed_units, total_units, user_message)` events; numeric
  progress must not be inferred from its free-form status messages. After
  selection is accepted, the worker resumes publication with the exact
  selection metadata. This resume begins after harmonic selection, rebuilds
  the applicable Stats-ready and full-audit workbooks from existing processed
  data. If the fingerprint is unchanged and every applicable workbook still
  exists with a current matching record, it may finish as a no-op. A
  standard selection-only rebuild leaves neutral FullFFT provenance unchanged
  because its source/cohort inputs did not change.
  Repeated-session resumes rebuild the recording-aware full-audit workbook and
  explicitly skip the participant-keyed Stats-ready workbook.
- A confirmed Save-triggered harmonic rebuild shows the shared post-processing
  activity page while the embedded Settings page remains alive and guarded in
  the background. The FullFFT-grid audit uses indeterminate progress, then the
  harmonic and publication phase signals drive the normal progress bar and
  status presentation. The non-cancellable processing action remains disabled.
  Success returns Home; cancellation, grid/validation failure, or a selection
  failure before persistence restores the snapshot and returns to Settings. A
  later publication failure also returns to Settings but keeps the newly saved
  method and correctly stale/failed derivative records. The explicit
  **Recalculate Harmonics** action may remain on Settings with its inline status
  presentation.
- Settings snapshots project preprocessing, app analysis/ROI configuration,
  and its project cache before it persists inputs for recalculation. A failed
  save, failed grid audit, incompatible grid, or cancelled exclusion-review
  dialog restores that snapshot. Starting the worker does not itself mark
  derivatives stale: the old selection and artifacts remain current until a
  replacement selection is successfully persisted. If selection fails before
  that point, Settings restores the snapshot; after a replacement selection is
  persisted, the new method is committed and a later export failure restores
  the preceding file/directory but leaves it stale or failed for the required
  fingerprint. Settings close/reject and application navigation remain locked
  throughout the grid-review-to-harmonic-worker handoff even when the shared
  activity page is visible and Settings is only alive in the background. The
  current implementation does not cooperatively cancel an in-flight
  selection-plus-publication run.
- An accepted participant-condition exclusion changes the FullFFT cohort, not
  only the selected harmonic list. After the grid worker releases its thread,
  Settings therefore resumes the full frequency-domain post-processing path so
  frequency QC and neutral FullFFT provenance are refreshed before selection;
  it still does not reload or preprocess raw EEG.
- Downstream tools may emit a post-processing-required request containing an
  actionable stale reason and canonical project root. The Main App validates
  that root, presents the shared recovery dialog, and delegates acceptance to
  the existing post-processing activity workflow. This route reuses processed
  workbooks and never starts EEG preprocessing or a tool-local rebuild thread.

Rules:

- Active callers should import Qt workers, `MpRunnerBridge`, process-runner
  helpers, and multiprocessing environment helpers through `Main_App.workers`.
- Use `QThread` or `QRunnable` with `QThreadPool`.
- Workers must not touch widgets directly.
- Communicate progress, errors, and completion through signals.
- Keep user-facing errors non-blocking where possible.
- Individual preprocessing file failures emit `file_status`, remain in the
  bridge's final `errors` payload, and leave the batch active. The GUI passes
  them to the processing ledger and QC report, then shows one deduplicated
  completion summary. Ordinary file failures must not finalize or unlock an
  active run. Controller faults also finish through the single `finished`
  snapshot, so the ledger retains completed work before controls unlock.
- `run_project_parallel()` owns the sole terminal `done` message across
  reconciliation, pool creation, submission, harvesting, cancellation, and
  shutdown. It includes explicit `status` (`success`, `error`, `cancelled`),
  `controller_error`, complete result/error/exclusion lists, and
  `interrupted_files`. Without a queue, controller exceptions still propagate
  to the synchronous caller. Completed futures are harvested before stopping
  an exceptional or cancelled pool; unsubmitted files remain accounted for.
- `MpRunnerBridge` uses an in-process thread-safe queue: the controller thread
  is its only producer, and child results arrive through executor futures.
  Polling observes controller death before draining that queue, so a real
  terminal message wins over synthesized abnormal-exit failure without any
  multiprocessing feeder delay. Startup failure is delivered on the next
  timer tick. All terminal paths release bridge state once and allow restart.
  Queue faults request cancellation and retain the run lock until the
  controller stops. The GUI records completed results, reports controller
  failure, and skips downstream processing for that failed run.
- Keep `initialize_recording_worker` and its initializer arguments lightweight.
  Spawn imports their modules before it calls the initializer. Importing
  `process_runner` there would create native thread pools at the parent's size.
  The child sets a one-thread environment before that import. Both recording
  and review workers also call `set_worker_thread_limits()` to limit preloaded
  BLAS/OpenMP and NumExpr without changing the parent.
  `tests/processing/test_worker_thread_limits.py` checks import order, repeated
  work and byte-exact synthetic FIR/notch/resampling/FFT/kurtosis results.
- Log diagnostics with structured logging.
- Main App preprocessing cancellation is a hard-stop request: `MpRunnerBridge.cancel()`
  sets the shared cancel event, `run_project_parallel()` terminates active
  process-pool workers, cancels queued files, emits a cancelled done payload,
  and reports interrupted files so partial outputs are not treated as complete.
- `processing_ledger.record_processing_results()` is the post-run authority for
  marking participant outputs completed, failed, or incomplete. It requires
  expected Excel files to exist before writing a completed ledger entry.

Focused local verification:

```console
python .agents/scripts/verify.py --scope processing --tier focused
```

If the worker change is Stats-owned, use the `stats` scope instead. Qt worker
and focus tests run in CI only by default; document a visible/manual smoke path
for signal and cancellation behavior changed in the GUI.

Controller lifecycle coverage: `tests/processing/test_process_runner_lifecycle.py`
injects setup, creation, submission, worker, cancellation, and cleanup faults.
`tests/gui/test_processing_failure_routing_static.py` exercises the actual
bridge and completion methods with non-Qt doubles. The registered CI-only
`tests/processing/test_mp_runner_bridge_full_pipeline_smoke.py` covers actual
signals, abnormal controller exit, deferred startup failure, and restart.
Visible/manual smoke: start a small run, cancel it while work is active, verify
the completed files remain recorded and interrupted files are identified, then
start it again. Exercise an unavailable output location or injected controller
failure; verify one failure completion, restored controls, and no downstream
continuation before successfully restarting. Local Qt execution remains disabled.

Worker-setting visible/manual smoke: save `0` and a positive maximum in Settings;
neither should show the obsolete RAM-tier override prompt. Verify the field explains
that live memory can reduce active concurrency. Change the saved maximum between
runs and confirm preflight, preparation and normal-run logs use the current
RAM-tier or explicit project ceiling, including the single-worker cap on the
8 GB tier. Do not infer actual
concurrency from the ceiling alone. This path is not executed locally by the
non-Qt checks.
