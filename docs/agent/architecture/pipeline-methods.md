# Processing method modules

The per-recording pipeline executes versioned methods through
`Main_App.processing.pipeline_plan`. It preserves the existing scientific
operations and their order for historical projects. The [experimental methods
guide](../guides/experimental-processing-choices.md) covers Butterworth order
selection, electrode repair methods, recording-bound manual selections and
optional component review.

## Project workflow

`preprocessing.processing_pipeline` stores a JSON-safe schema version and a
complete map of step IDs to registered, versioned method IDs. Existing projects
without this field resolve the historical methods. New projects explicitly save
them. The existing project settings controls remain the user-facing parameter
editor: cutoff frequencies, target sampling, reference choices and optional QC
flags retain their current meanings. Settings drafts, Save/Cancel, project reload
and worker snapshots preserve the method selection.

**Settings > Processing > Guided setup** walks through recording admission,
raw review, reference and channels, ICA, filters, resampling, bad-channel
review, electrode repair, epochs, spectra, and final review.
`projects.pipeline_setup.PipelineSetupDraft`
owns detached project values, backend validation, capability-based control
policy, method summaries, change review and one atomic manifest transaction.
`gui.pipeline_setup_dialog` presents those values; `gui.pipeline_setup_workflow`
holds the processing/navigation guard for its entire modal lifetime.

The project-owned `pipeline_presets` catalog describes each preset's scope,
citation, version and compatible inputs. Applying one updates a detached draft.
Its starting settings are stored in the `tools.pipeline_preset` namespace when
the user saves. Reopening the project compares the current settings with that
saved starting point. Processing captures the preset identity and effective
changes for the result's FFT metadata. The descriptive preset label and version
are independent of numerical method fingerprints. Earlier results keep the
provenance recorded when they were generated.

Opening requires an idle active project with no pending Settings or condition
edits. Navigation edits only the draft. Save validates again and writes in a
worker; Cancel and failed writes preserve the live project. Unrelated manifest
fields are retained and conflicting processing edits are rejected. Saving closes
the cached Settings page so reopening reads the saved values. No processing is
started automatically. Unsupported controls follow the backend's resolved
policy. Advanced marker maps and Studio window evidence remain intact when
unrelated fields change.

Do not add single-option method dropdowns. When another method is implemented
and qualified, expose a compact selector within its existing settings section,
show only its relevant parameters and filter choices by recording capabilities.
Use the catalog's labels and parameter ownership as metadata, not GUI-derived
scientific policy. A method change applies to a subsequent run, never halfway
through an active run. Guided setup configures registered methods within
their scientific stage; the execution order is fixed.

Unknown schemas, incomplete method maps, unknown IDs and methods selected in the
wrong slot fail explicitly. Project files cannot name Python modules or run code.
The project save transaction detects conflicting edits rather than silently
overwriting another saved selection.

## Executable boundaries

| Slots | Implementation owner and contract |
| --- | --- |
| `raw_screening`, `condition_raw_screening` | `processing/raw_channel_qc.py`; existing typed recording or block evidence, preserving review authority and disabled states. |
| `raw_spectral_screening` | `processing/raw_spectral_qc.py`; exact-span volts plus sampling/protocol settings produce `ConditionSpectralQCResult`. |
| `initial_reference`, `reference_channel_drop`, `channel_selection` | `processing/preprocess.py`; resolved recording metadata and project choices operate on the admitted Raw. |
| `temporal_filter`, `line_noise_filter`, `resample` | `processing/preprocess.py`; context-based methods preserve filter provenance, sample-grid rules and checkpoint state. |
| `bad_channel_screening` | Numerical kurtosis evidence only. Checkpoint publication, decisions and review gates remain in orchestration. |
| `interpolation`, `final_reference`, `condition_repairs` | `processing/preprocess.py`, with exact interval branches in `condition_electrode_interpolation.py`; branch interpolation/reference use the same selected methods. |
| `epoching` | `workers/process_runner.py`; approved spans produce occurrence × channel × sample arrays. Mandatory span checks and Epochs metadata remain outside the method. |
| `repetition_average` | Float64 time-domain averaging used by both spectral processing and source-ready derivatives. |
| `spectrum` | `exports/post_process.py`; microvolt time-domain values and sampling frequency produce the established frequency/amplitude arrays. |
| `full_snr`, `target_metrics`, `occurrence_average` | Existing neighboring-noise/SNR/Z/BCA calculations and aggregation, with unchanged reduction order. |

The optional `target_metrics` method `baker_side_max_v1` applies Baker et al.'s
published baseline to individual target bins. Its eligibility method
`project_filter_baker_side_max_v1` checks the actual candidate bins against
the applied filters, notches, FFT grid and other tagged harmonics. Candidate
and retained bin identities travel with the condition result. Reconstruction
from exported rows uses the recorded version. Cohort selection rejects
mixed baselines and workbooks that differ from the current project setting.
The default target method, independent FullSNR slot and cohort
harmonic-selection calculations retain their existing definitions.
[Setup and normalization rule](../guides/experimental-processing-choices.md#target-frequency-baseline)

The optional `derosa_pooled_minmax_v1` target method takes ten neighbors per
side at offsets 2–11 and removes the first minimum and maximum of the pooled
samples. Both ordinary target export and the De Rosa validation use this
calculation. The latter preserves the deposited single precision and original
summation order. The optional `fft_amplitude_undoubled_v1` spectrum returns
|FFT|/N. Eligibility fingerprints include the baseline and normalization so
that a cohort cannot mix amplitudes from different scales.

For Baker and De Rosa target metrics, identical retained bins have zero
population SD and no local Z. Test for equality after each method's trimming
step. Preserve the registered mean, BCA, SNR and retained bin identities.

QC-14 accepts integer FFT bin indices and retains 16 neighbors after
trimming. Near the noise floor, sum the retained bins directly so rounding
cannot switch SNR availability. FullSNR also uses the retained terms when a
large discarded peak would obscure the baseline. Frequency labels follow
the real FFT grid for both odd and even sample counts.

The registry order describes fixed slots and their phases. Review and admission
are separate execution paths; optional review is not falsely reported as a
mandatory numerical operation. The Raw preprocessing owner preserves its locked
reference → channel selection → optional reviewed ICA → temporal filter → optional multi-notch → resampling →
reviewed interpolation → final-reference order. Epoch and spectral owners retain
their own established sequence. There is no user-controlled reorder list.

### Experimental settings and evidence

Filter and interpolation choices are registered versioned IDs in the existing
19-slot schema. Two optional preprocessing keys hold additional operator
decisions. `ica_artifact_review` opts into a recording-scoped Infomax fit after
channel selection and before the analysis filter. A decision (including
keep-all) must identify the exact fit. `manual_interpolation_by_recording`
associates selected EEG channel names with the source and layout reviewed.

The opt-in `iclabel_extended_infomax` solver trains and classifies the same
two-second epochs of 1–100 Hz, common-average-referenced EEG. The fit records
the classifier recipe, package/runtime versions, ONNX model digest, score
matrix and electrode order. Each recording's confirmation binds the fit ID,
five inclusive class thresholds, suggested indices, explicit keep/remove
overrides and final exclusions. The worker verifies the final exclusions
against the stored probabilities before applying them. Threshold changes
invalidate approval and affected outputs while preserving the model and
same-fit overrides for re-review. An empty exclusion list bypasses signal
reconstruction. For excluded components the worker applies the fit in its
scalp-average domain and restores the analysis recording's common mode.

When a user selects ICLabel in Guided setup for the first time, muscle, eye
and heart start at 0.90. Line and channel noise start disabled. Explicit saved
thresholds remain authoritative. An existing ICLabel configuration with no
`thresholds` key resolves to its historical 0.80 for all five classes.
Selecting **Use FPVS defaults** edits the draft. Saving changed thresholds
requires a fresh recording-level confirmation as above.
[Preset evidence and operator guidance](../guides/experimental-processing-choices.md).

An ICA-enabled run binds the within-interval signal-variation check to its
derived results. Older ICA outputs require processing again. A valid older
fit retains its saved decision when each fitted channel varies within at
least one retained interval before the training high-pass. Partial exports
compare the policy versions actually recorded for every retained condition.
The ICA review list matches a separate file revision receipt to the current
recording and its companions. Processing refreshes this receipt when it
verifies an older fit, preserving the fit ID and its approval.
Preflight, incremental classification and preprocessed-cache reuse check the
review against the current recording and its signal and marker companions.
Windows binds the file change identity, including the update sequence number
on journaled volumes. Older experimental Windows selections require review
once under the stronger identity. An unavailable recording's saved selection
can be cleared in the electrode picker.
Absent keys retain the historical numerical path and fingerprints. Per-file
worker settings, checkpoint keys, spectral/derivative provenance and ledger
receipts bind the applicable choices. Independent recordings can reuse
their results when another recording's component or electrode choices change.

BIDS admission, geometry validation, canonical markers, approved analysis spans,
resource admission, cancellation, review authorization and atomic output writes
remain mandatory surrounding operations. Replacing a numerical method does not
replace those safeguards. Cohort harmonic selection, Stats inference and FHC
remain separate locked contracts.

## Extension contract

The lightweight registry module imports no MNE or Qt. `PipelineStep` describes a
slot; `PipelineMethod` identifies its application-owned implementation and any
required boolean recording capabilities. `PipelineRegistry` is immutable and
retains the historical built-ins. `resolve_pipeline_plan(settings)` validates a
project selection; `PipelinePlan.execute(slot, builtin, ...)` invokes the selected
callable with the slot owner's arguments. Built-ins remain late-bound at their
current owners so public APIs and established test seams stay compatible.

Raw preprocessing methods accept `PreprocessingContext`, mutate its owned MNE
Raw and return `None`. `execute_preprocessing_stage` checks replacement methods
against the admitted channel roles/coordinates, marker samples, minimum channel
count and permitted sampling changes. Only removal/selection slots may remove
channels; only resampling may change an eligible sampling grid. Protected native
grids remain fixed. These checks do not certify a new method's scientific validity.

Occurrence aggregation receives the historical accumulated matrix and count.
For a nondefault method it also receives keyword-only `occurrence_values` (a
tuple of detached, read-only arrays in contributing-object order) and
`metric_name` (`fft`, `snr`, `z`, `bca`, `full_snr` or `full_fft`). This permits
real alternatives such as robust aggregation within that step. The default
method allocates no additional occurrence snapshots and retains its ordered
sum/count reduction.

Replacement methods must preserve the availability of target cells, including
notched and tied-noise exclusions. FFT amplitudes and SNR ratios are finite
and nonnegative wherever reported. Baseline-corrected amplitudes and local Z
scores can be negative. FullFFT and FullSNR require complete arrays. Masked
arrays, invalid values or mismatched availability stop publication.

To add a future method:

1. Implement the existing slot-specific input/output contract in its numerical
   owner or a focused module. Register a new versioned ID and callable in
   `get_pipeline_registry`; do not redefine a historical ID.
2. Declare required generic recording capabilities. Add validated method-specific
   parameter persistence and settings controls as needed; the current flat
   parameter settings remain authoritative and are not duplicated in the plan.
3. Preserve timing, channel/geometry and metadata contracts, report effective
   filter/notch support, honor cancellation, and fail instead of emitting partial
   results when the method cannot execute. Replacement exceptions have a distinct
   `PipelineExecutionError`; historical built-in exception handling is unchanged.
   Cooperative review cancellation uses the existing typed exceptions derived
   from `PipelineCancelled` and passes through dispatch unchanged.
4. Exercise full processing, QC preparation, checkpoint reuse, condition repair,
   both export paths and applicable hardware routes. A new method needs separate
   scientific evidence and acceptance, beyond the registry's software checks.
5. Update the locked method documentation and focused tests for any intended
   scientific change. New steps or changed schema semantics need an explicit
   migration; never silently fill a malformed explicit project plan.

## Single-onset trial recordings

For studies with one onset-coded trial per source file, Guided Setup can select
`onset_relative_linear_v1`. Preflight and processing read the admitted native
event sample. They require exactly one occurrence of the selected code and a
complete, continuous source interval from the marker through the requested
crop. The output rate uses the existing project sampling-rate control.

The first sample is at the marker plus the configured offset in seconds and
the signed offset in **native samples**. Subsequent points are spaced by
`native_rate / output_rate` native samples. Filtering, including the configured
low-pass, operates before resampling. The normal final average reference must
succeed. The extractor linearly interpolates the retained EEG once, on that
marker-relative grid. Check recording edges and gaps with exact decimal offsets
and rate ratios. An endpoint exactly on a native sample needs no adjacent sample.
Each epoch records its native onset, first and last
coordinates, sample count and both rates. Downsampling requires a low-pass
cutoff at or below the output Nyquist frequency. An acquisition gap, ambiguous
onset or incomplete recording fails before a trial can contribute.
Keep the original marker sample, native grid, output grid and onset code from
preflight. Check them again at extraction and match every combined epoch to
its reviewed file, repetition and coordinates before averaging. The combined
MNE event indices cannot establish the original onsets.

For a BioSemi recording using the legacy initial EXG pair, the independent
`keep_acquired_reference_v1` option can omit that initial subtraction while
preserving the ordinary scalp-channel selection and final average reference.
Barnes' archived Letswave crop uses a +1 native-sample offset, +2 seconds and
14,999 samples at 250 Hz. Other protocols can use their own values, including a
zero native-sample offset. This trial route requires the recording- and
condition-review stages shown in Guided Setup to be disabled.

## Identity and reuse

`processing.pipeline_settings_freshness` adds a per-recording settings receipt
for guided-setup changes. The draft transaction marks dependent outputs stale
and activates `tools.processing.pipeline_setup_requirements` when scientific
settings change. Processing plans capture the identity before execution;
completed or automatically excluded recordings receive that immutable receipt
in the ledger. Post-processing readiness and the final mark-current transaction
require every active contributor to match current project settings. A partial
Single run or Resume Post-processing cannot release untouched recordings.
Explicit whole-recording exclusions retain their existing handling.

This requirement remains active for subsequent runs/settings edits. It does not
alter the numerical fingerprint or erase caches/results. An unchanged setup
confirmation does not activate it. The GUI clears its harmonic selection cache
and restores Start Processing only after a changed pipeline saves successfully.

`pipeline_fingerprint_payload` produces no extra fields for the exact historical
plan on the default sampling grid, whether implicit or explicitly selected.
Existing default numerical results, fingerprints and caches therefore remain
compatible. A FIR run with a target above 256 Hz or explicit native sampling
binds its minimum 33-second kernel duration so earlier high-rate results that
could have skipped filtering must be regenerated. A different registered
method ID adds its canonical plan to preprocessing, processed-cache, preflight
evidence and processing-ledger identity. Prepared-kurtosis checkpoints inherit
the preprocessing fingerprint. Project/runtime selection disagreement fails
before a new run can label results with the wrong plan.

Checkpoint resume executes the same suffix after prepared evidence. Condition
repairs still branch from pre-interpolation data, apply interpolation and final
reference within approved intervals, then replace only those intervals in the
main stream. They are not ordinary interpolation after final reference.
Replacement repair methods may change EEG values only inside the frozen approved
spans and must return the exact prepared authoritative provenance. Channel/grid,
geometry, canonical events and all other samples are invariant. Verification
snapshots are allocated only for replacement methods; the builtin splice path
adds no signal copies.

The advanced Evoked input path already contains an averaged waveform. It rejects
a nondefault repetition-averaging selection because individual repetitions are
unavailable; ordinary Epochs and source-ready derivatives execute the same
registered averaging method.

Verification is tracked in the
[active implementation plan](../exec-plans/active/modular-processing-methods.md).
The [preprocessing contract](preprocessing-contract.md) remains the numerical
regression authority.
