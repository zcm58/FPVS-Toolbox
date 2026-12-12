# Preprocessing Contract

This page records the active preprocessing owner and the behavior that must stay
stable during Main App refactors. Treat it as the regression lock for the EEG
preprocessing path.

## Shared MNE input and generic recording contract

Supported native recordings now enter through the project-local BIDS import
boundary described in the [loading contract](eeg-loading-contract.md). The
numerical pipeline receives MNE Raw and the immutable
`io.recording_contract.RecordingContract`. `io.acquisition_metadata` resolves
reference methods, channel ordering/limits, geometry, event interpretation,
historical provenance, and QC qualification upstream. `io.geometry_metadata`
owns acquisition-specific geometry interpretation for ledgers, cohort identity,
and repair eligibility. Shared processing uses these generic facts and project
settings, without native-format readers, manufacturer dispatch, or manufacturer
defaults. `processing.acquisition_policy` is a compatibility import shim only;
do not add implementations or new production imports there.

The existing numerical algorithms remain in `processing`; `reference.py` owns
the generic recorded/selected-channel reference operation. Calibrated spatial
QC consumes an explicit upstream `CALIBRATED_SPATIAL_PROFILE`, including its
ordered channel domain, coordinate identity, and geometry validator. Generic
metadata does not qualify that method for an arbitrary montage. Current
BioSemi and Brain Products methods, fingerprint bytes, processing order, and
reference behavior remain locked. Historical brand names in serialized method
identifiers are opaque compatibility data, never runtime dispatch authority.
Policy selection must never be inferred from a converted filename. Imported
recordings do not acquire new scientific capabilities from BIDS conventions.

The [hardware, pipeline, and Studio roadmap](hardware-pipeline-studio-roadmap.md)
sets the future direction: a shared pipeline whose steps are resolved from
explicit acquisition/montage capabilities and versioned scientific policies.
The current BioSemi order and numerical guards below remain the regression
baseline. The [versioned method foundation](pipeline-methods.md) now dispatches
fixed processing slots, including review, preprocessing, epochs and spectral
operations. Each slot currently exposes only its existing production method.
Alternate methods must not bypass these contracts or reuse incompatible state.

## Current Decision

`src/Main_App/processing/preprocess.py` is large because it preserves a
behavior-sensitive pipeline, not because it is automatically a refactor target.
The maintainer-authorized modular-method extraction keeps scientific stage
bodies here and uses a typed execution context to preserve public APIs and
late-bound numerical helpers. Do not refactor it for size alone. Prefer
documentation, characterization tests,
and focused regression checks unless there is a concrete bug, behavior change,
or maintenance task that requires code movement.

If the pipeline is working and no near-term preprocessing change is planned, the
lowest-risk maintenance path is:

1. Keep this contract current.
2. Add focused tests before any behavior-sensitive edit.
3. Split code only when the extraction boundary is obvious and fully covered.

## Brain Products acquisition policy

`io/acquisition_metadata.py` resolves the historical
`brain_products_recorded_eeg_v1` policy into the generic recording contract.
The numerical engine uses shared reference, filter, optional FFT multi-notch,
downsampling and final average-reference stages. The upstream adapter preserves
these acquisition-specific boundaries:

- Project hardware must be confirmed as `brain_products`. The initial reference
  defaults to the reference already represented in the recording. An explicitly
  selected list of recorded EEG reference channels may be applied; those channels
  are retained unless the project explicitly requests dropping them. No EXG pair
  or 64-channel limit is inferred.
- `io/recorded_eeg_geometry.py` owns the ordered EEG identity. Geometry comes from
  recorded head coordinates or an explicitly selected MNE montage template.
  Unknown coordinates remain unavailable and do not prevent ordinary spectral
  processing. Interpolation requires complete finite head coordinates, sufficient
  retained electrodes, and successful MNE interpolation. Missing template labels
  fail instead of receiving fabricated positions.
- BioSemi-calibrated raw-signal, removed-electrode and normalized-kurtosis screens
  remain unavailable for this policy. An incompatible enabled setting fails
  explicitly; unavailable evidence never claims that a recording passed screening.
  Independently reviewed manual whole-recording bad channels may be interpolated
  when their geometry supports it. Condition-local repairs and spatial burden
  methods remain gated pending montage-specific qualification.
- Channel order, coordinates, capability state and policy have versioned
  fingerprints. A hardware/reference/montage change cannot reuse evidence under a
  former identity. The historical BioSemi fingerprint and numerical path are
  unchanged when the Brain Products policy is not selected.
- `processing/recorded_cohort_geometry.py` owns
  `recorded_eeg_spectral_cohort_v1` for nonspatial FullFFT and ROI coverage.
  Participants and repeated recordings may have different measured coordinates
  while sharing the same ordered original/retained scalp labels, montage,
  mapping and processing fingerprint. The cohort preserves every source's full
  validated geometry and fingerprint; changing a source's coordinates invalidates
  saved provenance. It has no aggregate electrode coordinates and cannot supply
  a spatial montage. FullFFT uses explicit recorded-cohort method versions while
  preserving the existing BioSemi method versions and exact geometry checks.
- `processing/hardware_capabilities.py` consumes the upstream contract's
  qualification flags to keep fixed BioSemi spatial tools gated at launch and
  at their public project-input boundaries. This covers Scalp
  Maps, LORETA and Free Harmonic Clustering even when recorded channel labels
  happen to match BioSemi64. Automatic source phases skip without producing a
  fresh artifact; compatible spectral and statistical table exports continue.
- Stats Summed BCA consumes frozen recorded-montage coverage. A template ROI
  whose electrodes were not recorded remains unavailable, never a reduced ROI
  or a substituted value. Stats-ready workbooks retain those cells as missing
  with an `ROI_Availability` sheet and an explicit all-unavailable summary when
  no ROI is computable. Available configured ROIs retain the exact selected
  harmonic sum. Other missing electrodes still fail source validation.

The reference and montage operations use the documented MNE APIs:
[EEG referencing](https://mne.tools/1.9/auto_tutorials/preprocessing/55_setting_eeg_reference.html),
[Raw montage and interpolation methods](https://mne.tools/1.9/generated/mne.io.Raw.html),
and [BrainVision loading](https://mne.tools/1.9/generated/mne.io.read_raw_brainvision.html).
These APIs support the implementation choices; they do not establish scientific
equivalence of different caps or qualify the Toolbox's BioSemi-specific QC
thresholds for other acquisition systems.

## Experimental condition-specific electrode repairs

Experimental QC settings v1.3 separates optional screens from mandatory input
validity. New projects explicitly persist all optional screens off; loading an
older manifest preserves its previous defaults and saved choices.
`raw_signal_screening_enabled` groups amplitude, transient and candidate-burden
review. Removed-electrode detection remains an independent consumer of the
shared measurements; raw-spectral review is independent of both.
`kurtosis_screening_enabled` controls scoring, QC-derived repairs and review as
one unit. Off skips these stages and checkpoint reuse but preserves manual
electrode authority, reference/filter/downsample order and final reference.
Disabled evidence must be reported as disabled, never clean or accepted.
Runtime snapshots and reusable preprocessing identities bind the effective
switches so a changed choice cannot reuse differently processed data.
The processing ledger persists those switches per recording. Pre-review
geometry, neutral FullFFT provenance and final release reject stale choices;
Resume Postprocessing cannot relabel old outputs as newly processed. Legacy
implicit-on identities remain reusable, and a historical raw-spectral-off run
requires matching saved source/run evidence.
Canonical event plans, trigger/protocol validation, geometry and output
integrity remain mandatory, including when every optional screen is off.

The backend also accepts evidence-bound `explicit_authorized_signal_review`
receipts for a user-authorized signal review performed outside the GUI. They
require a reviewer identity and reason and bind the same recording, channel,
current score, analyzed intervals and source identity as GUI receipts. For that
reviewed candidate, an explicit approval or rejection takes precedence over the
project's experimental auto-all setting; unreviewed recordings retain the saved
auto-all behavior. These receipts never claim that a GUI visit occurred. Changes
invalidate the affected recording's processed cache and prevent incremental
carry-forward of its prior outputs. Exact pre-interpolation checkpoints remain
reusable because they contain samples and evidence, not repair authority; current
receipts are validated again after loading. No detector statistic, threshold,
filter, reference order or condition-repair method changes.

Review preparation and production bind condition exclusions from the full
configured condition catalog, including a condition with no observed onset.
Such a condition contributes no samples, but its explicit exclusion remains in
the source/target plan provenance. A historical review that omitted this scope
must be regenerated and rebound through normal review and run identities; equal
sample values do not authorize reuse of a stale evidence fingerprint.

Frequency-domain QC may request one electrode repair in one recording-condition
when both summed-BCA review and its repair option are enabled and the reviewer
confirms an artifact.
It cannot remove an electrode or a whole ROI from downstream calculations.
Approvals are durable in `tools.condition_electrode_interpolation`; disabling the
option prevents new requests and does not undo previous repairs.

`condition_electrode_interpolation.py` branches from the same pre-interpolation
Raw stage. Within each exact reviewed analyzed interval it interpolates the union
of approved recording-wide bad channels and condition-specific channels, applies
the usual final average reference, then replaces only that interval's EEG samples.
Filtering, resampling, original trigger coordinates, and epoch construction retain
their existing order. Repairs change the analyzed signal intentionally; the final
reference can change other electrodes within that repaired condition as well.

`condition_interpolation_executor.py` runs in the post-processing worker before
QC/selection. It reuses the normal process runner with a durable snapshot of the
reviewed timing and settings. Only requested condition artifacts are rewritten;
other condition NumPy/native outputs and source FIF/JSON derivatives remain intact.
The merged recording-condition ledger and completed repair provenance must validate
before release. Failed repairs stay pending for retry. A missing/stale run snapshot
routes the user back to normal Processing; trigger timing is never guessed.
Whole-cohort artifact validation may use ordered read-only threads through
`Main_App.workers.cell_validation_pool`, including the normal-run adoption check.
Its CPU/affinity and user ceiling comes from the current project configuration
only after the reviewed run snapshot still binds that project and expected-plan fingerprint;
missing/stale inputs retain serial validation and the existing Processing block.
Automatic validation uses the shared RAM-tier worker ceiling. Live available
RAM and Windows commit headroom account for background use.
Every checksum and receipt check remains native. Per-record EEG repair still
uses one normal process worker and completes shutdown before its plan/ledger/
completion publication; validation threads cannot publish later recordings.
Normal runs save their snapshot in the background and can supply completed repair
receipts directly, avoiding a second processing run.

Approvals bind to the reviewed raw path/size/timestamp. Replaced or missing raw
sources retire the old requests into audit history with a warning. Explicit
condition/recording exclusions suspend repairs without erasing their history;
missing condition inputs do not silently suspend them. Each repaired condition
retains the requested channels, interpolation union, exact interval coordinates,
and repair fingerprint in its export provenance. Final QC and harmonics recompute
after a newly completed repair, including one adopted from a normal run.

## Active Owner

`src/Main_App/processing/preprocess.py` is the canonical active implementation
owner for EEG preprocessing.

`src/Main_App/processing/fft_multinotch.py` owns the internal, versioned
frequency-domain line-noise mask and application helper. It has no settings or
GUI responsibilities; `preprocess.py` remains the public pipeline orchestrator
and decides whether and where the helper runs.

Current app processing must call:

```python
from Main_App.processing.preprocess import perform_preprocessing
```

Compatibility paths such as `Main_App.perform_preprocessing` and
`Main_App.workers.processing_mixin` may delegate to this import surface, but
active runtime code must not import retired `Main_App.Legacy_App` preprocessing
paths.

The public preprocessing surface is:

- `begin_preproc_audit(raw, params, filename)`
- `perform_preprocessing(raw_input, params, log_func, filename_for_log)`
- `finalize_preproc_audit(before, raw, params, filename, events_info=..., fif_written=..., n_rejected=...)`

Callers should not depend on private helpers or split-stage internals.

## Processing Route

The [oddball-locked waveform tool](../guides/oddball-waveforms.md) requests signed
run samples through `prepare_waveform_recording`. It shares processing and cache
validation through the realized target-span and event checks. Its worker then
reduces individual marker windows and returns to the tool before spectral
export. The native marker map, approved crop, reviewed repairs and reference
determine the samples available to this branch.

The canonical file-level process runner is
`src/Main_App/workers/process_runner.py`. Its single-file worker route is:

1. Exclude header-only BioSemi recordings before load.
2. Check the strict project-root preprocessed Raw cache.
3. On cache miss, load BDF through `Main_App.io.load_utils.load_eeg_file`.
4. Run raw channel-health QC for hard participant exclusions.
5. Capture pre-state with `begin_preproc_audit`.
6. Run `perform_preprocessing`.
7. Store a cache entry only after successful preprocessing.
8. Extract events from the configured stim channel.
9. Build epochs per event-map label.
10. Run post-export through `Main_App.exports.post_export_adapter`.
11. When post-export succeeds, publish the source-ready signed time-domain EEG
    derivative from the already-built condition epochs. This serialization step
    performs no new preprocessing, FFT, or source estimation.
12. Finalize the preprocessing audit with `finalize_preproc_audit`.
13. Clean up worker memory and temporary memmap paths.

The default-off experimental RAM-preload setting changes how raw BDFs are
materialized during QC and at step 3. It is passed from the project preprocessing
manifest through the GUI's validated parameters to the workers and is excluded
from scientific processing fingerprints and cache identity. Switching it does
not change preprocessing order, rates, numerical methods, or exports. A cache
hit skips BDF loading, so speed comparisons must use comparable cache misses.

EEG scheduling uses `compute_dynamic_worker_ceiling` for usable CPU/affinity,
the automatic RAM recommendation and the current project maximum.
A setting of `0` selects the [RAM-tier default](workers-threading.md).
The 8 GB tier always has a one-worker ceiling. On higher tiers a positive setting
overrides the recommendation within the CPU and platform limits. The GUI
resolves the current saved setting before each preflight, preparation and normal
run; an earlier run's worker count is not a new project limit. Actual concurrent
jobs depend on fresh physical RAM and Windows commit headroom, with background
use and stage-specific reserves included. Normal processing must budget the
complete file lifetime through epochs, FFTs, exports and cleanup, rather than
reuse a preparation-only bound. These scheduling credits are conservative
estimates and cannot prevent arbitrary later external allocations. RAM preload
stays explicitly enabled or disabled; memory admission does not silently toggle it.

GUI kurtosis-review preparation uses the same numerical stages in a spawned,
CPU/RAM-budgeted review-only process pool. It stops before interpolation and
final reference, saves exact prepared state, and returns evidence for review;
the ordinary process runner continues from that state after approval. Both
pools use the same single-thread native numerical policy and per-worker bounded
FIR cache. The prepared checkpoint version is
`prepared_kurtosis_float64_v3_reference_grid`: native BLAS library/thread identity
is part of its cache key. Changing that policy requires fresh preparation because
FIR coefficient reductions can differ in the last floating-point bits. Unknown
native policy disables checkpoint reuse. Filtering, resampling, analysis-span,
evidence, approval and export contracts remain unchanged; no GUI-global native
thread policy is changed by the background review.

A warm checkpoint can decode the same in-memory bytes that passed SHA-256
when its size fits both the existing job reservation and live memory headroom
at the project's worker ceiling. Large archives and memory-constrained jobs
stream through the original reader. Source identity, geometry, cancellation
and QC evidence are checked on both paths.

When a verified checkpoint restores an in-memory RawArray, its saved evidence
covers every scored channel. The review preview reads samples only for channels
with pending decisions. Its sample count and occurrence boundaries still come
from the validated span plan, including when no channels need a preview.

The loader and preprocessed-Raw cache must supply a validated canonical
BioSemi64 runtime identity before raw QC or preprocessing continues. Cache
identity includes the montage, mapping profile, geometry/coordinate
fingerprints, and retained scalp set; an older or mismatched cache entry is a
miss and is not relabeled as current.

GUI processing must route through the active process runner. Single-file runs use
the same runner with `max_workers=1`. Do not add a fallback path that bypasses
the process runner or calls retired legacy preprocessing.

Before the processing ledger plan is chosen, the GUI may run the embedded
preflight QC workflow in `src/Main_App/gui/preprocessing_qc_workflow.py`. This
workflow is review-first: it scans the selected BDF pool for BioSemi
recording-not-started files, loads eligible raw files in a `QThread` for
conservative removed-electrode/raw-channel/spectral QC summaries, compares one
locked FFT-grid observation per participant-condition against a unique strict
majority when one exists, asks the user to confirm any participant-condition
grid exclusions, asks the user to confirm the manual removed-electrode table,
offers participant-level exclusions, and reports remaining suspicious
findings. The grid identity is the sampling-rate-independent integer count of
project-defined oddball cycles in the planned crop. The expected count and
oddball rate come from the confirmed project frequency protocol; the review
does not hard-code 1.2 Hz or 120 seconds or alter the locked shortest-common
crop calculation. Incremental runs compare current raw observations with FullFFT
headers from earlier completed recordings under the same confirmed protocol.
Each selected recording supersedes all its older headers, including when its raw
scan fails or finds only a technical header. A completed condition spectrum
proves that the condition existed, even though its header does not store the
original trigger count. The review can therefore flag a newly mismatching older
recording. Existing exclusions and ledger-incomplete recordings cannot vote.
When this review changes a previous recording's own crop decision, the extra
preflight checks that recording alongside the raw files reviewed earlier in the
same run. Its vote and published marker plans then cover both sets, including
files originally reported as header-only. Unchanged inputs use the normal
validated caches.
Frequency-domain-excluded participants do not define the historical reference. When valid
grids are tied, the review shows each cohort without guessing which one to
preselect. Accepted manual
removed-electrode, participant-condition, and participant-exclusion decisions
are saved to project preprocessing settings before
`classify_processing_inputs()` runs. Confirmed
recording-not-started files are passed to the process runner through
`_fpvs_preflight_recording_not_started_files` so they can be recorded as
`recording_not_started` exclusions without creating child-process work. The raw
BDF files are never modified.

Incremental processing runs classify the selected BDF pool before embedded
preflight QC and only scan files whose ledger state is new, stale, incomplete,
or missing expected outputs. Files already recorded as completed or excluded
for the current raw-file metadata and processing fingerprint keep their prior
QC decisions. If preflight QC adds participant-specific project metadata for
new files, the GUI carries forward still-valid completed states and refreshes
only skipped ledger fingerprint metadata so later runs do not rescan old files.

When the user chooses a reprocessing scope,
`processing_ledger.additional_preflight_infos_for_chosen_scope` returns the
chosen recordings that still need QC-19 marker review, in plan order. It
honors participant, recording and header exclusions and recognizes existing
plans keyed by processing ID or resolved raw path. The GUI passes the returned
recordings to its existing review with `preserve_existing_plans=True`.
Cancelling stops the launch before output preparation.

Settings provides a separate processed-workbook FullFFT-grid review for already
completed files. It reads workbook headers on a worker thread, uses the same
active harmonic-selection cohort and strict-majority oddball-cycle identity,
retains already excluded pairs for editing, and lets the user add or clear
participant-condition exclusions. Valid tied grids are shown without an
automatic choice, and recalculation remains blocked until the proposed included
cohort has exactly one valid FFT grid.

The same review also exposes fingerprint-matched, zero-occurrence missing
condition cells from the last processing outcome, using current canonical
project identities. These are separate review-only rows, initially unchecked,
and never enter FFT-grid observations or reference calculations. Whole-recording
technical exclusions and failed/deleted output artifacts are not condition
choices. Changed missing-condition exclusions require rerunning Processing;
Settings must not resume harmonic selection or post-processing against the old
outcome ledger. This review reuses the existing worker-side ledger read.

Epoch building in the process runner must preserve locked FFT crop behavior.
Marker identification uses the project protocol's code for each condition-onset
ID. An opt-in condition mapping applies consistently to preflight marker review,
approved occurrence validation, runner epoch/source metadata, post-processing
crop selection, and expected-ledger checks. Markers assigned to other conditions
do not contribute to the current occurrence. The mapping changes neither the
expected cycle count nor the filter/resampling/reference order or crop rules;
changing it invalidates the earlier protocol-bound review and processing state.

Protocol v1.3 additionally supports explicitly assigned recording-specific
marker maps when acquisition trigger conventions changed within a project.
`recording_oddball_marker_codes` uses canonical recording IDs; a single-session
project uses its registered participant IDs. Every assigned recording carries
its complete condition-onset-to-oddball map. Missing recording identity, an
unassigned recording, or an incomplete condition map stops processing; the
runner never guesses from the filename, observed trigger counts, or another
recording's schema. The configured project condition map can be copied into a
recording assignment, but it is not an implicit fallback.

The same immutable project protocol, including all recording assignments,
travels through every file's run settings, marker review, cache/ledger identity,
and output provenance. Its fingerprint is shared across recordings; do not
replace it with a reduced per-recording protocol. Only marker resolution uses
the current canonical recording ID. Recording-specific marker plans also bind
that ID, so a reviewed plan cannot be reused for another recording. Expected
ledger validation checks both the global protocol fingerprint and this recording
binding. Post-processing requires canonical run identity before exporting either
Epochs or legacy Evoked inputs under a recording-specific protocol.

These assignments change trigger interpretation only. They do not merge adjacent
condition-onset blocks, relabel an unexpected onset, or infer a missing condition.
An unexpected repetition count remains a separate condition/occurrence finding.

An unresolved marker occurrence in an already excluded participant-condition or
recording-condition cell receives a deterministic `persisted_condition_exclusion`
receipt from native preflight. This records the saved exclusion setting, subject,
condition, source identity and marker fingerprints; it records no human reviewer,
GUI interaction or review timestamp. It can only exclude the occurrence and
cannot approve, pad or reconstruct an analysis interval. The expected ledger,
kurtosis scan and process runner check that the exclusion remains configured;
removing or changing its scope requires new preflight. Existing GUI review
receipts and clean-occurrence fingerprints retain their prior behavior.

Preflight computes the marker-plan fingerprint once for the full recording
and uses it for every current receipt and the serialized plan. Runner
validation rebuilds that plan from the current events and independently
computes one fingerprint before verifying the supplied receipts.

An explicit user-authorized review outside the GUI may exclude an individual
occurrence through `marker_integrity.build_authorized_marker_exclusion_decision`.
Its `explicit_authorized_marker_review` receipt requires a named reviewer,
non-default reason, UTC review time and evidence reference, bound to the current
marker-plan/occurrence fingerprints and exact source, participant, recording and
session scope. Supply the receipt through preflight's `marker_review_decisions`
input. This authority can only exclude: it cannot retain a gap, supply bounds,
pad or reconstruct an interval. Complete restarted occurrences keep their own
unchanged automatic spans; runner validation rechecks the exclusion receipt.
Existing GUI decisions and clean-occurrence fingerprints are unchanged.

When valid `55_onbin` repetition crops exist for a condition, those repetitions
must keep `N % N_step == 0` and metadata `N_mod_step == 0`. Do not downgrade
the whole condition or any repetition to fixed-epoch fallback. Do not silently
skip fallback repetitions. If a selected repetition cannot produce a valid
`55_onbin` crop, the normal processing run must fail before post-export.
Downstream `FullFFT Amplitude (uV)` columns are expected to include the exact
nominal oddball harmonics from this crop behavior.

The source-ready derivative uses those same aligned `55_onbin` epochs. It
averages repetitions sample-by-sample in signed volts and preserves exact `N`,
sampling frequency, crop/bin metadata, EEG channel order, montage, bad-channel
provenance, and final average-reference state. It must not introduce a second
crop plan, nearest-bin fallback, spectral window, rectification, or magnitude
operation.

The process runner logs `[TIMING] file=... section=... elapsed_ms=...` for
cache lookup, load, pre-audit, preprocessing, cache store, events, epochs,
export, post-audit, and cleanup when those stages run. The returned per-file
result includes `timings_ms` and `preproc_cache_status` so users can compare
first-run and cache-hit runtimes.

The preprocessed Raw cache version is `preprocessed-raw-v16-reference-grid-evidence`.
The cache binds the selected initial channels, active average-reference
projector membership, realized sampling frequency, sample count and first
sample to the stored result. The reader checks the projected samples and
requires the same evidence before a hit can serve spectra or waveforms.
It writes double-precision FIF samples for ordinary and condition-repaired
recordings. Older disposable entries miss and rebuild when the recording next
runs. Existing published outputs retain their normal incremental ledger
validation through `processing_fingerprint_v13_v3_trigger_alignment`. The
processing fingerprint stores the project frequency protocol's canonical payload and
fingerprint, so equivalent protocol objects and manifests have one identity
while a rate, analyzed-cycle count, recurrence, or marker-code change
invalidates reuse. The
raw channel-health QC threshold, removed-electrode QC mode, per-file manual
removed-electrode list, baseline raw-amplitude metadata, and rare-burst
candidate list are part of the cache payload so changes to those settings
invalidate cached preprocessed Raw files. The downstream-only
`manual_excluded_participant_conditions` setting is deliberately omitted from
the raw-processing fingerprint: it does not change EEG preprocessing or
workbook generation. It remains part of the Stats harmonic-cache signature so
changing the included workbook cohort requires harmonic recalculation. The
cache identity also includes the
line-noise-filter enabled state, selected 50 or 60 Hz mains frequency, method
version, half-width, and component count. It also includes the project-owned
BioSemi64 montage and mapping profile plus the canonical coordinate and
retained-scalp-set identity. Current cache metadata persists
raw-QC, manual removed-electrode, kurtosis, and interpolated bad-channel names
plus the interpolation request/status/error, requested/applied/skipped FFT
multi-notch centers, and complete geometry identity so cache-hit runs can still
produce complete participant QC and preprocessing provenance. The cache also
restores the evidence, decisions, and reviewed channel lists for the kurtosis audit.
Cache metadata also stores the exact observed pre-FIF sampling rate and filter
edges in a checksummed snapshot bound to the cache key. On reuse,
`processing/preprocessed_cache_info.py` validates those values against current
settings and their exact float32 FIF-header representation before restoring the
original Info values. This prevents header serialization from changing strict
spectral eligibility (for example, 0.1 Hz becoming 0.10000000149011612 Hz).
Missing or inconsistent snapshots require recomputation. Filter validation uses
the existing strict tolerance. Filter-info v2 also binds successful execution of
the requested FIR to the snapshot. The pre-interpolation kurtosis checkpoint
must carry that same stage evidence when FIR was requested. A matching
acquisition header alone cannot authorize either type of reuse.

The preprocessed cache key includes revisions of every source component.
Each cache sidecar records all generated FIF parts. Cache lookup checks the
first file before loading and verifies all parts after loading. New reviewed run
snapshots and completed ledger entries bind the same source revisions.
Waveform preparation and condition repairs reject a recording changed since
review or processing, including a same-size rewrite with a restored mtime.
The revision combines file identity, size, modification and change times.
Windows uses FileBasicInfo change time, with a SHA-256 fallback when the
filesystem lacks that field. These are local change checks, not cryptographic
proof against forged metadata. A copy or metadata change can require fresh
processing. Studio approvals still require their separate source hashes.
Historical ledgers retain the checks supported by their original evidence.

Cache replay tests compare cold and warm FullFFT, FullSNR, target FFT, BCA,
SNR, and Z Score values to six decimal places across the supported hardware
routes. Events, realized spans, and spectral eligibility must match exactly.

The cache key also binds the current canonical frequency-protocol payload and
fingerprint, the exact condition event map, and the reviewed source-span-plan
fingerprint. Processing validates that reviewed plan against the current
protocol and event map before attempting a cache lookup; an internally valid
plan from an older project context cannot authorize reuse.

For a Studio-matched BrainVision or BVRF recording, the worker records the
per-file SHA-256 digests verified during BIDS admission. The preprocessed cache
key includes only that recording's approved digests. Reuse requires its saved
admission evidence to match. Completed recordings and exclusions based on raw
channel QC retain this evidence as `source_sha256_by_file` in the processing
ledger. A changed Studio approval or missing historical evidence requires a
fresh run for signal-based results. When every condition is explicitly
excluded, the worker records the no-data decision before loading the recording.
Restoring a condition makes the recording eligible for processing again.
Source digests are independent of the scientific method fingerprint.

After frequency-domain QC is accepted, processing completion calculates the
project-wide significant-harmonic list once through
`Main_App.processing.harmonic_selection_qc`, persists its exact fingerprinted
selection in `project.json`, and writes
`Quality Check/Harmonic_Selection_Summary.xlsx`. Active downstream project
tools load this processing-time selection. They must stop with reprocessing or
Settings-recalculation guidance when it is missing or stale rather than
calculating another list. Settings recalculation must force a fresh calculation
from the current FullFFT workbooks without deleting the previous durable entry
at startup; the current fingerprint is replaced only after the recalculation
and project-metadata write succeed.

## Canonical BioSemi64 Geometry

The supported acquisition geometry is the MNE `biosemi64` template. The full
BDF header must first resolve to all 64 canonical anatomical sensors through
either direct anatomical labels or the explicit `biosemi64_1020_ab_v1`
standard 10/20 A1-A32/B1-B32 wiring profile. That profile does not support
BioSemi ABC/equiradial or custom layouts. CMS/DRL remain outside recorded data;
the selected EXG mastoid signals remain coordinate-free through the initial
reference and are then dropped. `biosemi64` is a standard cap-template
geometry; it does not claim participant-specific digitized electrode locations.

After the optional channel limit, preprocessing freezes the retained canonical
scalp set and validates the Raw coordinates and runtime identity. The ordinary
path retains 64 sensors. A configured reduced path retains the first N members
of the frozen canonical BioSemi order while preserving their source data order;
its reduced-set fingerprint prevents it from masquerading as a complete
64-channel result. Geometry validation is metadata/eligibility enforcement at
the existing boundary after step 3; it is not an added signal transform and
does not change the locked order below.

Historical processing that used `standard_1005` has a different geometry
identity. It cannot reuse the current preflight or preprocessed-Raw cache, and
processed cohorts with missing, legacy, or mixed geometry provenance cannot
publish current FullFFT provenance. Reprocess a historical recording before a
new analysis or publication when interpolation occurred or a geometry-based
rule informed its channel decisions. Even without interpolation, regenerate
scalp maps so values are drawn at the BioSemi64 positions.

The deterministic synthetic QC-15 diagnostic held signals and bad-channel
lists fixed while changing only `standard_1005` versus `biosemi64`. With no bad
channels, voltage and FFT/BCA/SNR/local-z values were identical, although plot
coordinates still differed. With interpolation, the repaired channel changed;
the following average reference spread part of that difference to other
channels. The largest frozen-scenario differences were 1.4691 microvolts in a
sample, 0.0693 microvolts in exact-bin FFT amplitude, 0.0677 microvolts in BCA,
0.3221 in SNR, and 1.3269 in local z, with six threshold-decision changes
across the reported pre- and post-reference stages. These are synthetic
sensitivity results, not an estimate of effects in representative lab data.
See
`docs/agent/quality/biosemi64-geometry-sensitivity.md` for the reproducible
protocol, limits, and required lab-data follow-up.

## Raw QC Signal Review and Technical Exclusions

`src/Main_App/processing/raw_channel_qc.py` owns pre-preprocessing
removed-electrode detection, signal-review evidence, and independent technical
no-sample failures. It runs after a BDF is loaded and before
`begin_preproc_audit` so interpolation cannot hide the original evidence.
The calibration surface for automatic removed-electrode detection lives in
`src/Main_App/processing/removed_electrode_detection.py`. Keep threshold
constants, user-facing method wording, and low-variance, high-amplitude, and
spatial-predictability decision rules there so future training-data updates have
one obvious adjustment point. Use
`docs/agent/quality/removed-electrode-detection-calibration.md` before changing
those defaults.

`src/Main_App/processing/preflight_qc.py` coordinates the embedded GUI preflight
scan without importing Qt. The normal GUI route supplies an explicit active
project root and condition event map, which enables condition-aware preflight
QC `v7_analyzed_condition_scope`. A caller that omits either required
input receives an explicit `not_evaluated` planning result. It does not run the
retired whole-recording/first-90-second signal checks.

The v6 path reads the complete configured Status channel to plan events, then requests
EEG samples only from each shared marker-derived locked FFT span. The
time-domain and spectral intervals are identical to the samples that normal
processing will analyze; there is no fixed minimum or maximum condition
duration. Repetitions of one condition retain the shared shortest valid on-bin
length selected by the FFT crop contract. A present condition with an invalid
marker-derived crop fails that participant's condition-aware preflight result
explicitly without reading a substitute onset-based or fixed-duration interval.
A condition configured in the project but absent from one recording retains the
normal processing path's existing missing-condition warning behavior.
The event plan records the source Raw sampling rate, `n_times`, and
`first_samp`; its half-open absolute bounds are converted to Raw-relative
indices for reads. It also carries stable event-plan, protocol, occurrence,
approved-span, and source-span fingerprints. Normal processing validates this
exact plan against the source event stream before any signal-based raw QC.

For an in-memory occurrence that preflight owns, consecutive regular
half-overlapping diagnostic windows can reuse the shared half's exact
percentile rank candidates. The producer does not mutate the borrowed data
while the built-in evaluator runs. Reuse state clears at the occurrence
boundary. Full-occurrence metrics, nonfinite or noncontiguous data, short
or tail-aligned windows, and other callers keep the established row evaluation.
The optimization requires the pinned NumPy interpolation implementation and
default numerical error policy. Bounds near floating-point extremes use its
established percentile implementation directly.
The calculation order, review evidence, and method fingerprints are unchanged.

Processing-time raw-channel metrics use the unique union of approved source
spans. After the continuous filter/downsample stages, the approved starting
marker maps to the same stimulus sampling window used by MNE in the v3 release.
This uses the realized source/target recording lengths, not nearest-sample
rounding or a nominal-rate floor. The stop is the aligned start plus the exact
project duration in target samples; no padding or duration rounding is allowed.
Before kurtosis, each downsampled start must match an actual event with the
approved oddball code. The runner repeats this check for cached data. A missing
or colliding boundary marker stops processing rather than moving the crop.
This mapping supports the single-segment recorded-stimulus BDF route;
downsampled annotation-only or concatenated-segment inputs fail explicitly.
The versioned target plan supplies the unique samples for the existing kurtosis
statistic and the exact relative slices for epoch creation. Source trigger
coordinates remain unchanged. Matching v3 does not eliminate the inherent
output-grid timing quantization from its continuous downsampling method.
MNE may independently round the absolute `first_samp` when it resamples a Raw;
the target plan therefore records that observed target origin and maps interval
times relative to the Raw start. It does not rescale source absolute indices.
Interpolation still operates on the resident continuous Raw at its established
pipeline position. Missing or stale source/target plans stop processing, and
the preprocessed cache and source-ready provenance bind both plan identities.
Time-domain QC computes exact float64 metrics once over every unique sample in
each approved occurrence. Supplementary transient screening uses 5-second
windows with a nominal 2.5-second hop. A final full window ends at the exact
occurrence stop when needed; an occurrence shorter than 5 seconds gets one
unpadded window. Repeated overlapping flags report the union of flagged-window
coverage and do not estimate artifact duration. Cap-wide window amplitude
findings remain visible when a short burst is diluted in the full-occurrence
aggregate. A channel feeds the removed-electrode confirmation table only when
low variance recurs across every evaluated occurrence. Extra evidence in one
occurrence does not erase that persistent low-variance reason. High-
amplitude, rare-burst, spatial, occurrence-local, and transient findings remain
visible review evidence and are not interpolation suggestions.

The retired project epoch-window fields are not part of normalized
preprocessing or runtime parameters. When an older manifest contains custom
values, project loading moves them to
`compatibility.processing_fingerprint_v9` solely to reproduce existing v9
ledger and source-ready sidecar identities. That compatibility metadata must
never control extraction, preprocessing, or QC.

The v6 spectral QC uses the same shared per-condition, shortest-repetition,
integer-oddball-cycle FFT span planner as normal processing. It evaluates the
Hann-windowed FFT for every channel in deterministic memory-bounded batches;
focused parity tests require byte-identical per-channel amplitudes relative to
the all-channel formula. Evaluation continues through the configured retained
upper band, bounded by the source and configured downsample-target
Nyquist frequencies. The configured downsample target remains 256 Hz by
default; 128 Hz is only that target's Nyquist frequency and no 128 Hz
resampling is introduced. Neighboring noise explicitly uses +/-12 FFT bins,
excludes the target and immediately adjacent bins, and removes one global
minimum and maximum, leaving 20 bins for the mean and population standard
deviation. Expected FPVS harmonics, effective configured mains-notch centers,
their collisions, and unexpected off-harmonic peaks are reported separately.

Condition-aware signal findings are review-only in preflight v6 and in the
normal process runner. Severe raw amplitude and candidate count, fraction,
hemisphere, and connected-cluster crossings enter the existing explicit
recording/participant decision review; continuing does not promote their
channels to interpolation targets. Technical integrity failures and saved
manual exclusions remain independent. Each review row begins unselected and
must be explicitly kept or excluded; an exclusion can use recording or
participant scope. Participant concurrency uses the shared RAM-tier or user ceiling,
with fresh physical/Windows-commit admission before each file is submitted.
Whole-file credits include condition buffers, event/marker work and retained
evidence, rather than treating the bounded condition buffer as a full-file bound.
Active thread reservations are not offset by the shared parent process's memory.
Unknown or over-host estimates run alone through the native chunked route;
missing required host information reports a resource error. The GUI and backend
share `preflight_worker_count` for the ceiling; actual admitted work can be lower.
Each admitted recording may perform its own BDF reads and spectral evaluations
under the shared RAM-tier or explicit worker ceiling. A
condition buffer larger than 256 MiB is filled in 10-second chunks into a
temporary condition-only float64 memmap; no full-recording preflight memmap is
created. The scheduler preserves deterministic result order and checks cancellation
between condition reads, diagnostic windows, FFT channel batches, and cache writes.

Raw-channel metrics and spatial normalization use guarded finite-float64
reductions to avoid redundant NaN masks and scratch copies. Unsupported
layouts or nonfinite values retain the original NaN-aware formulas. Spatial
donor finiteness is checked once per row in bounded batches, and donor scratch
is released after each prediction. Native preloaded recordings fill one
float64 buffer for the approved sample union and release each span after it is
copied. Recording-wide spatial QC can normalize that owned buffer in place
after channel metrics are computed. The median, donor order, finite-index
copies, norm/dot operations and BLAS thread settings remain unchanged. Frozen
baseline tests compare IEEE float bits, ordered findings and complete evidence
payloads, including nonfinite, signed-zero, overflow and strided inputs. This
optimization does not change thresholds, authority, dependency versions or
cache identities; existing exact evidence remains reusable.

Successful participant results
are cached atomically under the active project root at
`.fpvs_processing/preflight_qc/v7_analyzed_condition_scope`; a missing, corrupt, or
fingerprint-stale entry is a cache miss. The key includes raw path/size/mtime,
relevant settings, method and dependency versions, the canonical BioSemi64
geometry identity, and the resolved event/span plan. The v6 directory/method identity,
`locked_fft_span_v1` completion policy, and geometry fingerprint invalidate
results produced under earlier geometry or fixed-minimum coverage.

The project lifecycle action **File > Reset Project Processing Cache...**
forces the next run through a cold data-quality, raw-preprocessing, and
incremental-planning path. It removes the preflight cache above, the
preprocessed-Raw cache at
`.fpvs_cache/preprocessed`, and the incremental completion ledger at
`.fpvs_processing/processing_ledger.json` (plus a leftover ledger temporary
file). Clearing the ledger is required because input classification occurs
before preflight QC and otherwise omits completed files from the scan. The
action preserves raw data, `project.json`, manual QC settings, current outputs,
review workbooks, and `.fpvs_processing/processing_runs.jsonl`. It does not
attempt to flush operating-system filesystem caches. Once the following run
begins, normal participant-output cleanup replaces the outputs being
recomputed.

Downstream tool caches, including Stats harmonic-selection caches, are outside
this raw-processing reset and retain their normal fingerprint invalidation.

`src/Main_App/processing/preflight_qc_plan.py` owns the condition/event plan,
and `src/Main_App/processing/preflight_qc_cache.py` owns the GUI-neutral cache
primitive. `raw_channel_qc.py` and `raw_spectral_qc.py` retain their existing v1
APIs alongside their versioned condition-aware evaluators. Current raw-spectral
review is project-owned, experimental, and review-only. It starts off in new
projects. Existing projects preserve their saved choice, with On as the legacy
default for missing settings. Off is recorded as `not_performed_disabled`.
Only current enabled evidence can contribute flags.
The v3 evaluator classifies peaks only by the canonical project FFT-bin
grid from `spectral_eligibility.py`; the historical 0.08-Hz approximation remains
legacy provenance. It records the legacy Hann-spectrum score (which omits Hann
coherent-gain correction), local mean ratio, local standardized score, analyzed
duration/cycles, scalp channels, and exact condition/occurrence scope. It also
reports every configured target- or QC-14-noise-bin notch collision even when no
peak crosses a screening threshold. These findings never repair or remove data.
Output ordering must remain deterministic for reporting.
For grouped projects, `HeaderOnlyPreflight` and `PreflightQcFileResult` retain
the canonical `group_id` from `RawFileInfo`. The GUI resolves that ID through
`ProjectGroupContext` and shows the configured group label in live scan status,
empty-recording review, removed-electrode review, possible-exclusion review and
details, and remaining review flags. A missing or unknown grouped assignment is
an error; folder names are not a membership fallback. In v2.1, participant
exclusions and removed-electrode maps remain keyed by project-wide unique
participant ID.

For repeated-session v2.2 projects, every preflight and processing observation
also carries canonical `recording_id`, `session_id`, session label,
`visit_index`, source, and stable group identity. Caches, candidate maps,
accepted/rejected electrode provenance, explicit exclusions, remaining review
flags, condition-crop decisions, ledger rows, and QC exports key per-file state
by recording ID so a second visit cannot overwrite the first. Participant ID
remains the person/pairing identity. Declared sessions without a recording are
shown as missing coverage and are never fabricated.

The project preprocessing setting `removed_electrode_detection_mode` now has a
versioned choice status and source. New projects explicitly default to Off.
Existing valid modes remain ready choices; legacy booleans map to ready Auto or
Off choices. If neither was saved, the project loads as provisional Off with
`confirmation_required`, and a routine save does not materialize that guess.
`require_removed_electrode_detection_choice_ready()` is the GUI-neutral guard
used by processing input validation. Before an unresolved legacy project can
process, the GUI asks once whether to enable the experimental detector,
recommends Off, and persists the explicit choice and migration provenance. The
legacy `auto_detect_removed_electrodes` boolean remains a compatibility
projection and is `True` only when the mode is Auto. Participant and recording
manual maps are normalized and preserved independently.

Preflight and processing use the same saved automatic-detector mode. Reviewing
removed electrodes activates the independent manual-list switch without
changing Auto or Off. When conservative auto-detect is enabled,
persistently flat/very low-variance scalp channels can be automatically added to
`raw.info["bads"]` before preprocessing. The second-pass raw-QC detector adds
flag-only candidate lists for extreme high-amplitude outliers, rare-burst
channels, and spatially inconsistent channels. These flag-only categories stay
in the signal-review table and are never prefilled into the removed-electrode
or interpolation list.
Spatial channels are only flagged when local predictability is both low and a
robust outlier within the participant's own montage. Low-variance raw-QC bad
channels are excluded from kurtosis donor/pick calculations and are included in
the later spherical interpolation target list.

Raw channel QC also records recording-level baseline raw-amplitude medians. A
severe review flag is recorded when both the scalp-channel median STD is at
least 10,000 uV and median P2P99 is at least 100,000 uV. A warning starts at
2,000 uV median STD or 10,000 uV median P2P99. Neither level automatically
excludes a recording. The GUI explains that referencing may reduce shared
electrical noise and links to BioSemi's CMS/DRL/referencing explanation. It
does not imply that referencing repairs clipping or missing data. Metrics,
severity, reviewed decisions, and analyzed scope are retained in provenance.

The independent `manual_removed_electrodes_enabled` switch controls the
PID-to-electrode `manual_removed_electrodes` map in project preprocessing
settings. When enabled, valid manual entries remain authoritative under Auto or
Off: they are treated as confirmed removed-electrode raw-QC candidates, added
to `raw.info["bads"]`, excluded from kurtosis donor/pick calculations, and
included in the later spherical interpolation target list. Under Auto they are
combined with accepted detector interpolation candidates while retaining a
separate manual source label. When the switch is disabled, stored maps remain
dormant and do not affect processing. Manual entries can contribute to
candidate count, fraction, hemisphere, and BioSemi64 connected-cluster review
findings, but those findings cannot exclude a recording automatically. When
the experimental detector is Off, it emits no low-variance, high-amplitude,
rare-burst, spatial, or detector-derived burden evidence. Independent manual
entries retain their own authority.

Repeated projects may additionally store
`manual_removed_electrodes_by_recording`. An explicit recording row, including
an empty row, overrides the participant-level compatibility fallback for that
recording only. Likewise
`manual_excluded_recordings` and
`manual_excluded_recording_conditions` are distinct from participant-wide and
participant-condition scopes. GUI review tables must show participant,
recording, session/phase-at-visit, visit index, group, and scope; excluding one
recording must leave its sibling visit active unless the participant-wide scope
was explicitly chosen.

### Electrode review and interpolation

Use recording notes to confirm physically removed leads. In Step 4, keep
a correct suggestion under **Accepted Auto flags** or clear it to dismiss
the suggestion. Enter other removals under **Reviewer flagged**, which also
shows saved entries outside the current suggestions. **Confirmed removals**
combines the two columns. Toolbox uses spherical interpolation to estimate
these channels from the remaining EEG channels.

The confirmation list records the review decision. With Auto on, processing
can independently interpolate a low-variance channel even after its flag
is dismissed. A dismissal does not set a keep-channel override. With Auto off,
enabled manual lists still apply. Other QC methods can independently request
repair. Check **Successfully Interpolated Electrodes** and **Interpolation
Outcome** for recording-wide repairs. See [condition-specific repairs](#experimental-condition-specific-electrode-repairs)
for their separate review and evidence. A low-variance flag alone cannot
establish that an electrode was disconnected.

During embedded preflight QC, the removed-electrode review keeps provenance
separate from the final compatibility map. It stores the original FPVS
Toolbox-flagged set, the subset the user accepts, any auto flags the user
rejects, manual additions for physically removed electrodes missed by automatic
review, the final confirmed set, the manual-only auto misses, auto/manual
overlap, and an agreement status. The final confirmed set is still saved to
`manual_removed_electrodes` so preprocessing behavior stays compatible. The
provenance fields are copied into per-file audit, raw-QC exclusion payloads,
preprocessed-cache metadata, and processing-ledger entries; skipped incremental
runs can therefore still report the prior auto/manual comparison without
rescanning already-current files.
The saved `Data_Quality_Check_Review_Flags.xlsx` workbook uses the canonical
`PID`, `Group`, `Source File`, and `Flagged Item` columns so its group label is
visible and `qc_summary_export` can merge its flags through the existing named
columns.
The Step 7 panel shows the recordings reviewed on this pass. Its saved workbook
covers the project. It keeps ordinary preflight flags and additional signal
diagnostics in their original two passes and in native recording order. An
incremental scan replaces both sets for each reviewed recording, including
recordings with no current flags. Other current recordings keep their findings.
The project-local `.fpvs_processing/preflight_review_flags/rows_v1.json.gz`
snapshot also supports regenerating the workbook. Projects without the
snapshot can carry forward rows from the historical named-column workbook.

The project preprocessing setting `manual_excluded_participants` stores
participant IDs that should be skipped without removing their raw `.bdf` files
from the project. These exclusions are edited in Settings > Quality Control >
Manage Dataset Exclusions and may also be populated by downstream QC tools such as the SNR
Plot Generator when a whole-participant spectral failure is detected. The
process runner resolves the PID through the same participant/file mapping used
for manual removed-electrode metadata and records an `excluded` preflight result
with reason `manual_participant_exclusion`. Parent-side parallel processing
handles these manual exclusions before child-process submission, so excluded
participants do not pay the BDF load/preprocessing cost and the worker pool can
move directly to eligible files.

The default `max_bad_chans` is `20`. The following provisional crossings create
recording-level review findings on the BioSemi64 scalp surface:

- More channels than `max_bad_chans` are flat, very low amplitude, extreme
  high-amplitude outliers, or spatially inconsistent.
- More than 50 percent of scalp channels are flat, very low amplitude, extreme
  high-amplitude outliers, or spatially inconsistent.
- At least 50 percent of a hemisphere is flat, very low amplitude, extreme
  high-amplitude outliers, or spatially inconsistent.
- When removed-electrode auto-detection is enabled, the largest connected
  bad-channel cluster on the scalp montage has at least six electrodes.

The count and fraction rules use strict `>` comparisons. Hemisphere and cluster
rules use `>=`. A connected cluster of four or five is a warning-level review;
six or more is a severe review. Both use the canonical BioSemi64 coordinates.

The hemisphere rule remains separate from the global fraction rule so a
one-sided concentration stays visible when the full-scalp fraction is lower.
Each structured finding carries its observed value, denominator, comparator,
threshold, channel names, candidate sources, rule version, and review-only
authority. These rules do not change the cohort or delete outputs. An explicit
recording- or participant-scope exclusion still uses the established manual
review path. The raw BDF is never modified.

At the end of a GUI processing run, excluded files are reported in a modal
summary alongside header-only BioSemi recordings. The summary must state that
the final processed dataset excludes those files and that the raw BDF files were
not altered. The processing ledger records excluded participants and removes
their expected managed Excel outputs so downstream Excel-based tools do not
silently include stale workbooks from an earlier run.

The GUI finish handler also writes
`Quality Check/Processing_QC_Summary.xlsx` under the active project root. The
workbook has one row per participant in the processing plan and reports the PID,
manually removed electrodes, auto-detected low-SD removed-electrode candidates,
preflight auto/manual removed-electrode comparison fields,
auto-detected high-amplitude removed-electrode candidates, auto-detected
spatial-consistency removed-electrode candidates, kurtosis-rejected electrodes,
final interpolated electrodes, total rejected/interpolated electrode count,
raw-QC warning rules, missing condition outputs, and whether that participant is
included in the final processed dataset. It also includes an exclusion reason
column for excluded or failed participants.
This export is generated from the current per-file results plus the processing
ledger so incremental runs can include participants completed in earlier runs.
The desktop reads one fresh ledger snapshot after result accounting and shares
it across the completion warnings and both QC workbook sheets. Standalone
exports read the ledger once per report.

For repeated projects, the summary has one row per recording and adds
Recording ID, Session ID and label, Visit Index, and Group. The v2.1 sheet name
and participant-only column shape remain unchanged for legacy projects.

The workbook retains all column positions, sheet names and values. Five
Excel captions distinguish a dismissed suggestion from a reviewer addition.
Each changed header has a note with its previous name. Programs reading
earlier exports by name should accept both captions. The existing
`QC_SUMMARY_HEADERS` and `build_processing_qc_rows` use the original keys.
`QC_SUMMARY_DISPLAY_HEADERS` gives the Excel names in the same order.
Repeated visits keep their recording identity prefix.

| Earlier Excel header and Python key | Current Excel header |
| --- | --- |
| Accepted FPVS Auto-Flagged Electrodes | Auto Flags Accepted |
| Rejected FPVS Auto-Flagged Electrodes | Auto Flags Dismissed |
| Manual Additions | Reviewer Flagged |
| Final Confirmed Removed Electrodes | Confirmed Removals |
| Manually Confirmed Only (Auto Missed) | Confirmed Outside Preflight Flags |

For example, if you clear the O2 suggestion and add P10, **Auto Flags
Dismissed** records O2. **Reviewer Flagged** and **Confirmed Removals** record
P10 if there are no other channels. Check the outcome columns to determine
whether processing also repaired O2.

Future calibration changes that can alter which raw files or channels enter the
processed dataset must update focused tests and bump the preprocessing cache and
processing-fingerprint labels listed in the calibration guide.

If a worker reports success and at least one, but not all, expected condition
workbooks exist, the processing ledger records that participant as `completed`
with `condition_completeness` set to `partial` and `completion_warning` set to
`missing_expected_outputs`. The available condition workbook(s) are preserved and
remain part of the processed dataset; missing conditions are flagged in the GUI
run summary and in `Processing_QC_Summary.xlsx`. This is a condition-completeness
warning, not a hard participant exclusion. If no expected condition workbook is
created for a successful worker result, the ledger records a failure with reason
`no_expected_outputs` because there is no usable condition-level export for that
participant.

QC-20's Wave 1 foundation stores a separate, versioned
`expected_recording_condition_plan` in that ledger before result accounting.
It freezes canonical recording/session identity, raw-file identity, project
conditions, protocol and geometry fingerprints, reviewed marker evidence, and
each exact planned occurrence span. Every declared condition receives a cell,
including a condition with no observed onset. Current cells are `planned`;
skipped entries without current occurrence evidence are `legacy_unknown`.
Current project-level recording and recording-condition exclusions are frozen
as explicit no-output decisions with their reason, exact scope, evidence
fingerprint, planning timestamp, and truthful reviewer-identity status. They do
not require a marker plan or workbook for the excluded scope. The expected
matrix is written only after any destructive reprocess confirmation and before
the first generated output is removed. A reprocess scope that adds previously
skipped files runs current pre-processing QC for those files and merges their
reviewed marker plans before the matrix is frozen.
Those planning states never claim a final processing outcome.
`processing_ledger.py` reconciles the current export receipts against the expected
matrix through `recording_condition_outcomes.py`, recording validated outputs
or explicit no-output states. The historical `condition_completeness=partial`
compatibility flag alone does not establish a current `partially_retained`
outcome or authorize downstream release; available files retain their existing
handling while current receipts and reviewed decisions determine eligibility.
`post_processing_pipeline_worker.py` requires pre-review output readiness,
then uses `roi_coverage.py` for the final reviewed coverage and QC-20 release
receipt. Missing/stale receipts, unresolved expected cells, or changed review
fingerprints block release rather than silently accepting partial processing.

## Pipeline Order

This order is locked behavior. It matches the project decision to align the
Toolbox preprocessing sequence with the Volfart et al. (2021) FPVS
implementation: FIR filtering happens before downsampling. Do not change this
order during ownership, file-organization, performance, cache, GUI, or
documentation refactors:

1. Initial reference using the selected reference pair.
   The qualified BioSemi64 native path evaluates the same float64 pair mean
   and subtracts it in bounded blocks with MNE reference metadata. Other
   inputs use MNE’s public pair reference.
2. Drop the selected reference pair channels.
3. Optional channel limit through `max_idx_keep`, preserving the stim channel
   when needed.
4. FIR filter using the current PySide6/legacy-parity cutoff mapping.
5. Optional smart FFT Hann multi-notch filtering of retained mains components.
6. Downsample when requested.
7. Kurtosis evidence, its decision gate, and authorized bad-channel interpolation.
8. Final average reference.

The retained BioSemi64 identity is frozen after step 3 and checked before
geometry-dependent QC/interpolation. This validation boundary does not move or
renumber the eight signal-processing stages.

The order is part of the app contract. A refactor that preserves each individual
operation but reorders stages is a statistical-method behavior change. Any
future reorder requires an explicit user request, a fingerprint/cache version
bump, an update to this contract, and focused tests equivalent to
`tests/processing/test_filter_downsample_order.py`.

## Locked Behavior

`perform_preprocessing` mutates the incoming `raw_input` object in place and
returns the processed `Raw` object plus the number of kurtosis-identified bad
channels. On critical errors caught by its outer guard it returns
`(None, num_kurtosis_bads_identified)`.

The `params` dictionary is also mutable during a run:

- `_fpvs_initial_ref_ok` and `_fpvs_initial_ref_pair` are removed at run start.
- On successful selected-pair referencing, those audit keys are written back.
- The filter fingerprint is computed from the preprocessing order version,
  `high_pass`, `low_pass`, `downsample_rate` or `downsample`, `reject_thresh`,
  reference channels, stim channel, line-noise-filter enabled state, selected
  mains frequency, and the versioned FFT multi-notch constants.

Invalid filter cutoff ordering is intentionally fail-fast: if both cutoffs are
present and `high_pass >= low_pass`, `perform_preprocessing` raises
`ValueError` before entering the broad pipeline error guard.

A requested temporal FIR must succeed. The standard file worker checks
potentially short kernels with MNE on the reviewed native and target grid
before loading EEG. The 8,449-point kernel and its duration scaling are
unchanged. An unsupported design stops the recording. An execution error
aborts before resampling, QC checkpoints, cache publication, spectra or
waveforms. The worker validates realized edges independently of cache writes,
including disabled caches and replay after a miss. A validated cache hit needs
no second FIR. Explicitly disabled filtering still skips that stage.

The ledger records FIR completion separately from the sampling rates.
Incremental processing rechecks historical outcomes when a reported rate
above 256 Hz could have used a short kernel. A demonstrably unsupported
design requires processing again. Neither this check nor a newly prepared
waveform retroactively validates an old export.

A failed required initial reference, downsample, electrode repair or final
average reference stops that recording before reusable publication. Neither
scoring nor a review checkpoint may proceed after failed downsampling.
Recordings with BAD_ACQ_SKIP are unsupported even when the skip falls outside
the approved crop. Filtering and resampling use the surrounding signal. An
ordinary unrelated annotation does not count as an acquisition skip.

Downsampling verifies the realized frequency, MNE's per-segment rounded
sample count and rounded first sample. A target at or above the acquisition
frequency leaves the native grid intact. Both the explicit downsample_rate
and older downsample setting select the target. An explicit value takes
precedence. Each completed processing run must have an active EEG average
projector over the usable electrodes. The worker checks that the scalp mean
at every processed sample is zero within 10⁻¹³ volts, a numerical tolerance
for projection roundoff. This check is independent of optional cache writes.

Incremental planning marks an inconsistent sampling rate, failed reference
or modern native receipt without final reference evidence for reprocessing.
These safeguards do not rewrite historical outputs or infer an operation
from an older Excel-only receipt. Older reference flags alone cannot establish
whether signal processing actually succeeded.

Focused controls are in tests/processing/test_signal_admission.py.

## Stage Details

Reference handling:

- Default reference channels are `EXG1` and `EXG2` when params do not provide
  `ref_channel1` and `ref_channel2`.
- Selected reference channels are coerced to EEG type when MNE requires it.
- Selected reference channels are dropped after initial referencing if present.
- The audit layer relies on `_fpvs_initial_ref_ok` and
  `_fpvs_initial_ref_pair` when the selected pair is applied successfully.

Channel limiting:

- `max_idx_keep` selects the first N members of the frozen canonical BioSemi64
  order after reference-channel drop; the loader has already validated all 64
  acquisition identities.
- The configured stim channel is appended to the keep list when it would
  otherwise be dropped.
- Current behavior uses `raw.pick_channels(final_keep, ordered=False)`.
- Selection membership follows canonical order while `ordered=False` preserves
  the recorded source order of retained data.
- The process runner requests a 64-sensor loader subset plus the selected
  reference pair and stim channel. After complete-header validation, the loader
  selects all canonical BioSemi64 sensors by identity and preserves their BDF
  source order; it does not assume that the first 64 header entries define
  anatomy. This avoids loading unused `EXG3` through `EXG8` before the existing
  channel-drop stage.

Filtering:

- `l_freq` is `high_pass` when `high_pass > 0`; otherwise it is `None`.
  A zero high-pass therefore uses the omitted-edge spectral contract and
  requires explicit DC in the observed metadata. Negative cutoffs and a
  zero low-pass remain invalid.
- `h_freq` is `low_pass`.
- Filtering uses MNE FIR settings:
  `method="fir"`, `phase="zero-double"`, `fir_window="hamming"`,
  `fir_design="firwin"`, `l_trans_bandwidth=0.1`,
  `h_trans_bandwidth=0.1`, `skip_by_annotation="edge"`.
- The historical `filter_length=8449` sample kernel is preserved at the
  downsample target rate. When filtering now runs before downsampling, the
  sample count is scaled to the current sampling rate to preserve the same
  filter duration and MNE transition-band validity.
- `Main_App.processing.prepared_fir` may reuse only MNE's exact direct
  `np.convolve(h, h[::-1])` result in an explicit processing-worker batch.
  A runtime and implementation guard protects an isolated copy of the existing
  MNE call chain; it never patches MNE/NumPy globals. Filter design, warnings,
  annotation segmentation, padding, FFT sizing and application still run for
  each file. Unsupported runtimes or implementations use public `Raw.filter`;
  unsupported coefficients use the original convolution without retention.
  No filtering, resampling, Hann-notch or statistical
  method/version settings change.
- Kernel identity includes the live native BLAS configuration: even identical
  coefficients can produce different last bits at different thread counts.
  Unavailable/unrecognized configuration bypasses reuse, and a visible change
  during convolution prevents admission. The processing worker owns a stable
  native-thread policy; concurrent external reconfiguration during a native
  call is outside that ownership contract, not an atomicity guarantee supplied
  by this cache. No thread count is forced or changed by kernel preparation.
- The code logs filter snapshot, mutation, Nyquist, range, applied-cutoff, and
  mismatch diagnostics. These messages are part of the current regression
  surface because they help diagnose accidental cutoff changes.

FFT multi-notch line-noise filtering:

- The optional line-noise stage runs after the existing FIR and immediately
  before downsampling. It does not move or change any existing pipeline stage.
- New project settings default to the filter enabled at a 60 Hz mains
  frequency. The alternative is 50 Hz.
- The requested components are the fundamental plus two harmonics:
  50, 100, and 150 Hz or 60, 120, and 180 Hz.
- `fft_hann_multinotch_v1` uses an FFT-domain Hann notch with a 0.5 Hz
  half-width around each effective center. The center gain is zero and the
  mask returns to unity at the center plus or minus 0.5 Hz.
- The stage is smart: it applies only requested components whose notch support
  overlaps frequencies retained by the preceding FIR and that fit below the
  raw-data Nyquist limit. For example, a 1--100 Hz FIR retains the 50 Hz
  fundamental and the supported portion of the 100 Hz notch for the 50 Hz
  setting, while it retains the 60 Hz fundamental but not 120 or 180 Hz for the
  60 Hz setting. When no requested component remains effective, FFT/IFFT
  processing is skipped.
- When `line_noise_filter_enabled` is false, the helper is not called and no
  FFT data round trip occurs. The EEG processing result therefore follows the
  pre-feature numerical path unchanged.
- The enabled state, selected mains frequency, method version, half-width, and
  component count are processing provenance and cache-invalidating inputs.

Evidence and implementation rationale:

- Retter and Rossion's FPVS preprocessing used a 0.1--120 Hz band-pass followed
  by an FFT multi-notch described as 0.5 Hz wide at the first three 50 Hz
  harmonics ([Neuropsychologia 91, 9--28, 2016](https://doi.org/10.1016/j.neuropsychologia.2016.07.028)).
- The Letswave preprocessing guide explicitly omits a 50 Hz notch when its
  0.05--30 Hz band-pass has already excluded that contamination
  ([Letswave preprocessing tutorial](https://letswave.cn/tu_ch1_2)). This is the
  basis for skipping a requested notch whose complete support is above the
  preceding FIR transition.
- The paper supplies the 0.5 Hz numeric precedent and three-component harmonic
  count; `fft_hann_multinotch_v1` makes the otherwise ambiguous width semantics
  reproducible by defining 0.5 Hz as the Hann half-width. This Toolbox-specific
  definition must be reported as such rather than attributed verbatim to the
  paper.
- Edge-annotated spans are transformed independently, matching MNE's documented
  rule that filtering on either side of an `edge` annotation treats the spans
  as independent signals
  ([MNE `Raw.filter` documentation](https://mne.tools/stable/generated/mne.io.Raw.html#mne.io.Raw.filter)).

Downsampling:

- Downsampling runs after the FIR and optional FFT multi-notch stages.
- It runs only when `downsample_rate` is truthy and the current sampling
  frequency is greater than the requested target.
- It uses MNE `raw.resample(..., npad="auto", window="hann", verbose=False)`.
- `processing/guarded_stim_resample.py` may replace only MNE's private Status
  window helper through isolated copies of the characterized `Raw.resample`
  wrapper/body. On CPython 3.13 / MNE 1.9.0 / NumPy 2.3.1, finite native
  contiguous float64 data with exact factors of 2, 4, 8 or 16 select the
  same first nonzero value in each verified integer-width window, preserving
  an all-zero window's first zero sign. Downsampling ratios down to 1:32
  can also accelerate at least 32 contiguous windows with widths from one
  to 32 input samples, using the original MNE window edges. That path scans
  nonzero samples in blocks of up to 8,192 windows and maps each first marker
  back to its output window. The original conversion, NumPy dispatcher,
  allocation and window-setup prefix supplies both paths. All optional
  indices and selected rows finish allocating before the first output write.
  The 2048-to-256 Hz production path uses width 8.
  Runtime, code, typed defaults, forwarding, NumPy
  dependencies, builtin bindings, closure state and the current bound method
  are checked before mutation, including globals absent at construction.
  Unsupported windows and optional mask-allocation failure retain the
  original loop with its existing prefix arrays. Overrides and changed
  implementations use the original public method. EEG resampling, original
  and resampled event checks/warnings, annotations, Info and sample-offset
  updates remain in the unchanged MNE bodies; no shared module is patched.

Kurtosis review and interpolation:

- The GUI binds `project_root` from the active `Project` in the kurtosis
  worker's settings copy. This runtime context must reach the scanner as well
  as the process runner; adding it only in the runner silently disables
  checkpoint publication during review and repeats the
  reference/filter/downsample/scoring prefix. Keep the location out of the
  shared validated settings so existing processing-ledger fingerprints remain
  unchanged. It is not a saved absolute manifest setting. The review page
  explains continuation at interpolation after current decisions are accepted.
- QC preparation may reuse an exact checkpoint under the active project's
  `.fpvs_cache/prepared_kurtosis/`. `prepared_kurtosis_cache.py` owns atomic,
  checksummed uncompressed NumPy archives with float64 samples;
  `prepared_raw_codec.py` preserves supported MNE metadata, annotations,
  geometry, and numerical evidence without pickle. Unsupported metadata or a
  damaged/incomplete entry falls back to the ordinary calculation. One latest
  complete checkpoint is retained per source recording.
  Failed reference/filter/resampling preparation never publishes a checkpoint.
  Archive SHA-256 is computed as its uncompressed NumPy ZIP bytes are written.
  The write still flushes and syncs the archive and atomically publishes its
  manifest. Readers authenticate both historical and new archives.
- Reuse is bound to the source file and actual input sample hashes, source
  metadata/annotations, full analyzed-span plan, channel selection/direct bads,
  reference/filter/notch/resampling inputs, and numerical-library/method versions.
  A hit skips only the already-completed reference/filter/downsample/scoring
  prefix. The shared `_finish_preprocessing_at_kurtosis` rebuilds decisions from
  current policy and receipts, then performs interpolation and final reference
  in the original order. No GUI approval is stored as reusable numerical evidence.
  The scanner and runner still validate their current source Raw before this
  checkpoint boundary. The scanner can take exclusive ownership of an unchanged
  source preloaded during interactive QC, avoiding BDF decoding at step 6;
  current file/sample hashing and numerical checkpoint checks still run. The
  runner's source loading, trigger positions, and data precision are unchanged.
  For supported `bids_import_v1` provenance, the checkpoint key excludes the
  import's two measured durations and its reuse flag. A hit reports those three
  diagnostics from the current load. The key still binds the published paths,
  acquisition metadata, geometry, canonical events, reviewed spans, native
  numerical policy, original source bytes and loaded sample bytes. Other BIDS
  fields retain their exact identity, including unknown fields. An older
  checkpoint whose key included the import timings rebuilds once on use.
- In the same processing run, QC preparation can pass the built-in automatic
  raw-channel result for the reviewed interval union to the recording worker.
  This transient evidence uses the decoded sample SHA-256 already established
  by preparation or raw diagnostic identity. After reopening the source, the
  recording worker checks current source and loaded samples, validated geometry,
  reviewed spans, electrode settings, and the native numerical policy. If any
  check fails or the receipt is unavailable, it runs the ordinary detector.
  The handoff stays outside project persistence and scientific fingerprints.
  Preflight's condition-level findings keep their review-only authority.
- Kurtosis runs only when `reject_thresh` is truthy.
- EEG picks exclude existing bads and exclude the stim channel when the stim
  channel exists and is not typed as EEG.
- Scoring uses only the union of current marker-reviewed, included analyzed
  occurrences after filtering and downsampling. Interpolation itself remains a
  fixed repair on the continuous processed recording.
- The versioned EEGLAB-inspired variant uses
  `scipy.stats.kurtosis(..., fisher=True, bias=False, nan_policy="propagate")`,
  removes 10 percent from each tail of the finite channel distribution, and
  normalizes with its trimmed mean and population standard deviation.
- On the pinned NumPy and SciPy runtime, large inputs score complete channel
  rows in batches of eight. If any row contains NaN, scoring follows SciPy's
  recording-wide choice of a one-dimensional reduction for unaffected rows.
  The gathered scoring waveform is released after the preview is built and
  before interpolation.
- A nonfinite input/statistic, too few valid reference channels, or degenerate
  reference scale remains unavailable and blocks unsupported automatic action;
  it is never converted to a zero score.
- `abs(signed_normalized_score) > reject_thresh` creates evidence. Confirmed
  manual/physical bad channels retain direct authority. The initial eligible
  corroborator registry is empty. The GUI offers an enabled-by-default,
  experimental rule for pending valid findings with strict
  `abs(signed_normalized_score) > 10.0`. Applying it creates a distinct
  `gui_enabled_experimental_abs_z_gt_10_v1` receipt and
  `experimental_automatic` channel decision, not an individual manual approval
  or independent corroboration. Disabling it restores individual review.
  Settings > Experimental > Preprocessing QC > Signals saves the project preference
  `kurtosis_review_auto_interpolate_extreme` (default True) for the initial
  checkbox state of new review decisions. The review can override it and still
  requires Apply decisions; the preference does not change existing receipts,
  numerical scoring, or processing/cache fingerprints.
  A separate per-project `kurtosis_auto_interpolate_all` preference (default
  False) authorizes every valid flag above the existing configured absolute
  normalized threshold, and takes precedence over the >10 rule. Settings >
  Experimental > Preprocessing QC > Signals and the review dialog expose this policy. Its versioned
  `gui_enabled_experimental_all_flags_v1` authority is experimental; invalid
  statistics still need an explicit decision. Turning it off invalidates
  auto-all receipts even for scores above 10. The policy is included in the
  interpolation plan, preprocessing cache, processing fingerprint, and QC report.
  Other findings require an explicit Interpolate or Keep channel decision.
- The GUI displays recording/session, electrode, analyzed condition and
  occurrence scope, raw kurtosis, signed normalized score, threshold,
  corroborator status, review-only raw-channel context, and a compact trace.
  A compact table and one selected-row evidence panel expose these details.
  Manual choices have no default; reasons are optional and omitted comments are
  recorded as `No reason provided`. The dialog states that approval repairs
  the electrode throughout the processed recording. Cancel, close, missing or
  stale evidence, and non-GUI execution do not create manual approval. An
  explicitly saved experimental project policy applies consistently in workers.
- Review scanning and the processing worker derive the same condition-selection
  identity (`participant_id`, `recording_id` falling back to the participant).
  Source file paths remain bound separately in review receipts. The scanner
  also applies the same current raw-QC direct bad channels when the experimental
  removed-electrode detector is enabled; cached display findings cannot grant
  this authority. The two stages must agree on selection metadata and donor
  exclusions for unchanged inputs; genuinely changed evidence still requires review.
- The legacy thread-backend scan may run at most two independent recordings
  concurrently, guarded by available CPU/RAM and distinct loader memmap names. Verified whole-participant,
  recording, and all-analyzed-condition exclusions are resolved before resource
  estimates or scheduling. Excluded file sizes and duplicate stems cannot
  reduce the worker pool for retained recordings. Missing or invalid source
  plans remain errors, not inferred exclusions. An active speculative read
  still counts against loading concurrency even if its participant has just
  been excluded. Each job retains the
  shared processing order and numerical implementation and stops before
  interpolation/final reference even when automatic decisions are ready. If
  review turns off an auto-on scan's policy, the workflow rescans to collect
  previously omitted manual decisions before continuing. Owned Raw objects may
  be reused without an extra copy. Results retain input order, progress callbacks
  run on the calling worker, and cancellation waits for active stages to close
  their Raw objects. Stage timings separate loading/preprocessing from scoring.
- Structured kurtosis progress reports eligible total, completed eligible
  entries, exclusions and failures independently. The GUI reports successful
  processing separately from exclusions and failed entries; an all-excluded
  scan completes at zero eligible recordings. The existing three-argument
  progress callback retains its full-request accounting for compatibility.
  Skip/error records remain in original input order, and these scheduling and
  presentation changes do not alter numerical evidence or cache fingerprints.
- A decision receipt is valid only for its recording, channel, evidence
  fingerprint, processing settings, analyzed spans, and BioSemi64 geometry.
  Changed evidence requires review again. Only authorized channels are appended
  to `raw.info["bads"]`.
- Pre-marked bads are also sent through the same interpolation boundary when
  kurtosis is disabled or finds no additional channels.
- Interpolation requires a validated runtime BioSemi64 identity and accepts
  only retained canonical scalp sensors, using
  `raw.interpolate_bads(reset_bads=True, mode="accurate", verbose=False)`.
- Requested targets are recorded before the call. The successful-interpolation
  list is populated only after MNE returns and clears every requested bad.
  Missing/mismatched geometry, an invalid target, an MNE interpolation error,
  or an uncleared target records a failed status and aborts the recording.

Final average reference:

- Final average reference is required after kurtosis/interpolation.
- At least two usable EEG channels are required. A single retained channel
  cannot serve as its own average reference.
- It uses `raw.set_eeg_reference(ref_channels="average", projection=True)` and
  then `raw.apply_proj(verbose=False)`.

Stim-channel preservation:

- The configured stim channel defaults to `config.DEFAULT_STIM_CHANNEL`.
- The optional channel-limit stage must preserve it when present.
- The pipeline logs whether the stim channel is present at the very end.

## Audit Contract

`begin_preproc_audit` captures the pre-state before preprocessing mutates the
`Raw` object. `finalize_preproc_audit` computes the post-state, compares it with
the pre-state, and logs either `preproc_audit` or `preproc_audit_mismatch`.

Audit payload behavior currently covered by tests:

- The final sampling frequency reflects downsampling. The audit distinguishes
  a selected initial pair from the final average reference. A recording using
  its recorded reference has no requested initial channel pair.
- The stim channel is reported.
- `sha256_head` is populated.
- `fif_written` is reported as an integer flag.
- `save_preprocessed_fif` is not copied into the audit payload.
- Geometry provenance contains the canonical montage/version, coordinate and
  scalp-set fingerprints, mapping profile, and retained scalp set.
- Interpolation provenance distinguishes requested channels, successfully
  interpolated channels, `not_needed`/`succeeded`/`failed` status, and any
  error. Failed or unknown interpolation is never represented as zero burden.
- A clean synthetic round trip reports no audit problems.

Audit logging should not change pipeline behavior. Existing defensive logging
guards are allowed to keep audit/logging failures from changing preprocessing
results.

### Retained analysis windows

For a completed recording, copy each retained condition and run’s native
marker count, rate and boundary evidence into the ledger. The **Analysis
Windows** sheet in the Preprocessing QC Report is a dated snapshot.
A focused electrode repair replaces only the repaired runs’ evidence in
the ledger. A future report uses those values. Clear missing replacement
rows and leave measurements absent for older runs without evidence.

With native marker times in seconds and zero-based marker number i,
drift in cycles is `(t[i] - t[0]) * nominal_Hz - i`. Positive end drift
means the last marker was late. Report the largest absolute excursion
over the train as well. Rate is the number of intervals divided by the
first-to-last elapsed time. Both require at least two markers. At each
end of the prepared FFT span report the largest absolute retained scalp
sample in µV and its electrode. A large endpoint or drift warrants
inspection of the adjacent signal and markers. Neither changes the crop,
the event count, the rejection rules or the FFT grid.

Check [window diagnostics](../../../tests/processing/test_window_diagnostics.py)
and [focused repairs](../../../tests/processing/test_condition_interpolation_execution.py).

## Regression Rules

- Do not change filtering math, reference handling, rejection thresholds, event
  handling, output data shapes, export inputs, or processing order unless the
  user explicitly requests a behavior change.
- Do not change the mutability contract of `raw_input` or `params` without a
  migration plan and tests.
- Do not remove or rename the public preprocessing functions without updating
  all active callers and compatibility exports.
- Do not add `Legacy_App` or `PySide6_App` preprocessing imports.
- Do not introduce GUI toolkit dependencies into preprocessing.
- Do not convert unrelated warning-and-continue stages to hard failures without
  explicit approval. The locked FFT crop contract is the exception already
  approved here: missing `55_onbin` behavior must hard-fail.
- If an internal mode cannot use the active process runner, fail clearly rather
  than silently falling back to legacy preprocessing.
- Refactors may split or move files only after focused tests prove the public
  behavior and generated outputs are unchanged.

## Focused Verification

### Diagnostic inspection and review presentation

`processing/qc_signal_view.py` owns bounded, read-only signal requests and
peak-preserving extrema previews. `workers/qc_signal_view_worker.py` performs
source/checkpoint reads; `gui/qc_signal_viewer.py` owns presentation and
cancellation. The viewer can inspect acquisition samples, the configured
initial-reference preview, reference-channel comparisons, and the existing
float64 pre-interpolation checkpoint. Exact source and target sample grids are
carried separately; occurrence gaps are never displayed as continuous EEG.
Prepared views validate the active project-root checkpoint, source identity,
array dimensions and evidence identity. Each read verifies content hashes before
reusing a bounded overview, including same-size edits with restored timestamps.
Panning reuses the overview after verification and reads only bounded detail
samples. Closing cancels and waits through signals, never a
blocking GUI-thread wait.

`processing/qc_review_episodes.py` groups coincident diagnostic-window coverage
within one recording, condition and occurrence. Every underlying finding is
retained. Whole-occurrence or unlocalized evidence cannot bridge independent
time windows. This grouping is presentation only, with no new cause,
independence, duration or decision-authority claim.

`processing/qc_review_diagnostics.py` adapts MNE's public
`preprocessing.annotate_amplitude` to bounded channel/occurrence slices and
describes exact flatlines, repeated extreme plateau candidates and abrupt
consecutive-sample transitions. Results retain method/MNE version, settings,
sample fingerprints, exact assessed intervals, output limits and unavailable
states. The scanner assesses already-loaded acquisition data before the
existing preprocessing function mutates it. Neither returned annotations nor
MNE bad-channel suggestions are applied. New shadow evidence never enters the
kurtosis corroborator registry and cannot authorize interpolation/exclusion.
See [calibration requirements](../quality/kurtosis-screening-calibration.md).

Kurtosis review supports selected undecided manual decisions, next-undecided
navigation and undo. Bulk actions preserve existing choices, reasons and
automatic policies and exclude hidden/automatic rows. The proposed repair map
includes current choices and upstream repairs, excludes undecided candidates
as donors, and states whole-recording consequences. The confirmed burden
review receives the actual normalized retained scalp set and successful repair
channels; it does not reconstruct that denominator from the nominal cap size.
`gui/qc_repair_support.py` presents this donor geometry without a new risk
threshold. Optional spatial holdout uses MNE interpolation on bounded copied
samples of usable electrodes; its descriptive error is not damaged-electrode
ground truth or a release criterion.

Use the processing scope for preprocessing ownership, routing, or behavior
changes. The driver selects `.venv1` or `.venv` and excludes Qt execution
locally:

```console
python .agents/scripts/verify.py --scope processing --tier focused
```

Processing-window pytest-qt coverage runs in CI only by default. For GUI wiring
changes, also document a visible/manual processing smoke path.

For the kurtosis checkpoint handoff, start a fresh processing run in a visible
1280x900 workspace with Debug logging enabled. Complete step 6 and confirm its
text explains reuse after review. Accept the current channel decisions, then
check the processing log for
`Reusing exact prepared kurtosis checkpoint` for unchanged recordings: source
validation still runs, followed by the authorized interpolation and final
reference. Cancel review and confirm processing does not continue. On a later
run, change a filter setting and confirm the old checkpoint/decision evidence
is not reused. Checkpoints belong under that project's
`.fpvs_cache/prepared_kurtosis/`; switching projects must use the newly opened
project's root. The headless GUI-settings/scanner handoff regression lives in
`tests/processing/test_project_frequency_protocol_inputs.py`; damaged/missing
cache fallback and stale-receipt rejection remain covered by
`tests/processing/test_prepared_kurtosis_cache.py`.

For the QC-15 Settings smoke path, launch the application normally, open a
project, and visit **Settings > Preprocessing**. Confirm that **Electrode
montage** shows the single disabled choice **BioSemi ActiveTwo 64**, that
**Channel mapping profile** offers anatomical labels and the explicitly named
standard 10/20 A1-A32/B1-B32 profile, and that its tooltip excludes
ABC/equiradial/custom caps. Save each applicable profile, close and reopen the
project, and confirm the selection round-trips through `project.json`. With a
matching BDF, start preflight and processing and confirm the log reports a
validated BioSemi64 montage; a deliberately mismatched profile must stop at
loading with a clear geometry error. Do not run this visible path through an
offscreen Qt platform.

For documentation-only edits to this contract, confirm the diff only touches
docs unless the user explicitly asked for implementation changes.
