# Project I/O Architecture

## Repeated-session setup

`Main_App.projects.repeated_session_setup` builds the proposed group-by-visit
manifest and applies the source preflight report to a copy. `project_manager`
owns the dialogs, asynchronous scan, save and activation. Exercise the setup
rules through the [backend](../../../src/Main_App/projects/repeated_session_setup.py)
and the user handoff through the [existing dialog tests](../../../tests/project_io/test_repeated_session_project_setup_qt.py).

## Separate trial recordings

A single-cohort project can register one BioSemi BDF per repetition from **File → Import trial recordings**.
A CSV identifies each source file, participant, condition, positive repetition number and digital onset
code. The optional CSV column `scalp_banks` accepts `A+B` when the 64 scalp sensors are connected
to A/B on a 256-input BioSemi header. A blank field retains the standard channel check.
Relative source paths resolve against the CSV directory. The Barnes archive importer reads the
released filenames and assigns the same fields, recording the unavailable P02 faces condition and the
P07 replacement. Registration stores the reviewed rows in `project.json` under `tools.trial_recordings`.
Sources inside the project retain relative paths. External original recordings remain in place.

With an onset-only frequency protocol and the onset-relative epoch method selected in Guided Setup,
**Start Processing** checks the registered files, including known release hashes, before processing any
participant. Each participant-condition set enters the ordinary repetition average and frequency-domain
exporter as one set of aligned epochs. The native result preserves the exact sampled FFT grid and the
original source code per repetition. The versioned nearest-bin eligibility method records the nominal
target, actual frequency and bin index. Other epoch methods retain the exact-bin requirement.

A completed run publishes standard condition/group `.fpvs` files and `trial_recording_run.json` under
the project's processed-data folder. The receipt records source and crop evidence for each repetition,
output manifest hashes and settings identities. Staged results remain private until every mapped
participant-condition completes. A failed or cancelled run preserves the prior completed results.

## Project-local BIDS admission

All production recording loads carry the active project root into
`Main_App.io.bids_loader`. Imported datasets and their content-verified receipts
live under that root's `.fpvs_cache/bids-import/`. They supplement original
recordings and preserve canonical participant/recording identities in
`project.json`; internal BIDS cache subject labels are not participant IDs for
Stats, groups, exclusions, or exports. Full/lazy/prefetch routes share the same
admission boundary. See [format, precision, and cache contracts](eeg-loading-contract.md#shared-import-boundary).

## Project hardware selection

`Main_App.projects.hardware` owns the confirmed platform and recording-format
suggestion. Optional `preprocessing.hardware_platform`, `hardware_confirmed`,
and `hardware_selection_source` persist in `project.json`. Missing fields retain
the legacy BioSemi policy without adding fingerprint fields. Explicit unknown
platforms cannot fall back to BioSemi. Hardware changes use a warning/confirmation
flow, reset incompatible defaults, and invalidate processing through its policy
fingerprint; outputs are not silently deleted. Concurrent project saves reconcile
the hardware baseline atomically with other geometry settings.

The four choices are BioSemi ActiveTwo (`biosemi`, preserving the legacy key),
BioSemi ActiveThree (`biosemi_active_three`), Brain Products (`brain_products`),
and Unicorn Hybrid Black (`unicorn`). A `.bdf` suffix supplies no manufacturer
or BioSemi-generation evidence. Confirmed BDF projects retain their choice;
BrainVision headers remain format evidence, and incompatible format/platform
pairs fail before processing. `BrainProducts` and `brain products` normalize to
the same Brain Products key.

Brain Products and ActiveThree store initial-reference mode/channels, optional reference-channel
drop, channel-type overrides, and a recording/explicit template montage. Their
unavailable BioSemi QC policies are disabled in the project and GUI. Source
registration accepts header entrypoints for BVCDF and BVRF; companion changes
invalidate cached processing. Future verified Studio adapters can provide
`hardware_evidence`, which remains unconfirmed until the user accepts it; no
undocumented Studio schema field is assumed. See the
[Brain Products loading contract](eeg-loading-contract.md#brain-products-project-route).

Unicorn persists `acquisition_profile` with its versioned `unicorn_hybrid_black`
profile, `unicorn8` montage, sample-wise event decoder and `average_scalp`
reference. The fixed policy retains all eight scalp channels at native 250 Hz
and disallows interpolation. The existing mapping selector can explicitly select
`unicorn_factory_v1`, which saves the documented EEG 1–8 mapping and its evidence
reference. Anatomical labels remain the default; channel count never supplies a
mapping. A supported explicit custom mapping remains in the nested profile.

Optional `recording_event_policy` stores `authority` (`status`, `annotations`,
or `reconcile`), `numeric_annotations`, `named_annotation_codes`, and
`marker_labels`. Its decoder must match the acquisition profile. Annotation
interpretation is an advanced project configuration; the GUI does not invent
annotation codes or provide a new mapping editor. Hardware, profile, and event
settings participate in the same persistence/conflict boundary. See the
[supported project routes](eeg-loading-contract.md#supported-project-routes) for input limits.

## Project processing methods

Optional `preprocessing.processing_pipeline` stores schema version `1.0` and a
complete `methods` map from fixed processing-step IDs to registered, versioned
method IDs. `processing.pipeline_plan` owns normalization and executable method
resolution; project JSON cannot supply executable code. Legacy projects without
this field retain its absence. New-project defaults explicitly name the current
methods. Missing and explicit current methods retain identical processing
fingerprints; unavailable methods or schema versions fail before processing.

`Project.save` reconciles these selections inside the manifest transaction.
Unrelated stale saves retain newer disk selections; competing method changes
fail without replacing the disk manifest or local draft. Settings refreshes
retain the hidden configuration, and `processing_metadata_snapshot` carries a
detached, validated selection and all required acquisition metadata into worker
inputs. The current GUI keeps its existing controls while each step has only
one qualified method. The processing ledger rejects disagreements between
project and runtime method selections and fingerprints non-default selections.


Project-aware workflows should resolve paths from the active project root, not from the process current directory or a developer-machine path.

For current Studio import behavior, read the [config handoff](#studio-config-handoff).
The [roadmap](hardware-pipeline-studio-roadmap.md) tracks additional experiment
and hardware support.

The Unicorn acquisition foundation adds a read-only
`Main_App.io.studio_acquisition_evidence` adapter for Studio's candidate handoff:
top-level schema string `1.0`, nested RecordingSnapshot schema integer `1`, and
`candidate_receiver_validation_pending` status. It preserves ordered send attempts
and errors, participant/session evidence, raw unknowns and run-relative clocks.
It accepts the Studio recording source from project settings, local settings
or the legacy project. A code sequence can match even when the sender's run
receipt is impossible. Report `incomplete_sender_evidence` for an empty
log, an export failure, missing or repeated attempt indices, non-increasing
frames, mismatched codes or roles, decreasing callback times or an attempt outside
the completed frames. Studio can send a `condition_start` at frame −1
before a letter stream's first distractor at frame zero. A separate
`fixation_lead_in` can occur at a negative integer frame and must precede
a frame-zero condition start with a distinct code. Both early marker types
must come first and agree with the map. A lead alone cannot establish that any
frames ran. Raw comparison leaves the FPVS analysis restrictions in place.
Indices can start above zero. Optional callback times are compared only
within each run. Send errors still take precedence.
Code-order comparison requires a caller-reviewed recording ID/hash association;
it does not infer participant membership, import a project, produce EEG samples,
estimate a timing offset, or approve scientific processing. Canonical project
registration and persistence remain owned by the existing APIs below. Production
project schemas remain separate from this candidate evidence contract.

Processed condition discovery supports native `.fpvs` manifest anchors and
historical `.xlsx` workbooks through `Main_App.projects.dataset_index`.
Resolve exact condition folders and generated filename suffixes before
legacy prefixes. Numeric labels such as `01` and `6 Hz` retain their
manifest identity, even when participant IDs overlap.
`Main_App.projects.list_result_files` owns flat/recursive file eligibility and
native-over-exact-legacy-sibling preference for older folder-based consumers;
it does not change their existing cohort or filename interpretation. Native
manifests contain only portable sibling companion descriptors, and numerical
readers validate those companions through the shared Main App I/O layer.
Existing long/wide Excel reports remain unchanged. Reprocessing/exclusion
cleanup retires both exact sibling anchors and their declared companions so
an obsolete XLSX cannot reappear after its native replacement is removed.

Raw discovery and registration share `projects/raw_identity.py`: a separated
`P10` token in `SC_P10.bdf` is participant `P10`, not `SCP10`. Existing manifest
IDs are validated rather than silently renamed because exclusions and other
participant-owned state may depend on them. An explicit repair must preserve
those references and reject conflicting identities. No raw filename change is
needed for a correctly separated participant token.

### Independent source-study identities

The optional `source_studies` registry supplies portable, stable source IDs and
display labels. Participant metadata may retain `source_study_id`,
`source_participant_id`, and `display_label`. Both source identity fields are
required together, and a source/local-ID pair may identify only one canonical
participant. `ACRP1` and `MCCTRP1` may both retain original ID `P1`; they remain
different people. Leading zeros in original labels are preserved. Existing
canonical IDs are never reconstructed from a group label or source prefix.

`registered_raw_identities` and `resolve_registered_raw_identity`, exported from
`Main_App.projects`, resolve exact registered paths before any filename
inference. Discovery and the dataset-exclusions manager share that authority.
`propose_source_participant_id` is only a reviewed registration proposal; it
rejects case-insensitive and sanitized-ID collisions. Source study is separate
from biological group and from repeated-session `recording_sources.source_id`.

`Project.append_registered_inputs` accepts optional new source-study entries
and explicit `trigger_map_assignments` for new processing IDs. It cannot replace
existing source identities or profile assignments. Mapped projects require an
assignment for every added recording; group defaults are not automatic evidence.
The checksum-guarded transaction publishes registrations, maps and scientific
freshness together. A failed or stale save leaves the prior registry intact.

`projects.source_registration` owns source-aware proposals, validation and atomic
commit before strict flat-recording discovery. `prepare_source_registration_review`
inspects configured folders without reading EEG samples; existing registered paths
remain authoritative. The GUI opens this review for source-aware projects or
duplicate bare participant IDs. Existing participant/source identities and raw
ownership are read-only; new namespace, original-ID and project-ID choices are
reviewed before `commit_source_registration_review` checks the manifest and file
list again. Mapped and group-locked projects can append new participants with an
explicit saved trigger profile for each new recording. Group defaults supply
proposals only. Repeated visits continue through repeated-session registration.

### Source trigger maps

`projects.condition_trigger_maps` owns the immutable source interpretation model,
canonical condition catalog, resolver and detached draft. The opt-in
`frequency_protocol.condition_trigger_maps` extension uses schema `1.0` and
requires protocol **1.5.0**, also when an analysis-window policy is present.
Earlier Toolbox versions refuse the unsupported protocol version. Unmapped
projects retain their prior protocol payloads, event maps and fingerprints.

`canonical_conditions` maps stable condition IDs to output labels. Each named
profile supplies every selected condition's actual onset and oddball codes,
plus `boundary_only_onset_codes` for recognized source conditions not analyzed.
`recording_assignments` binds a profile to each canonical processing ID: participant
ID in a flat project, recording ID in a repeated-session project. Coverage includes
currently excluded recordings. `registration_group_defaults` proposes profiles
for later registration and never changes an existing assignment.

Mapped projects retire the active global `event_map` and all competing oddball
marker stores. The ordinary editor does not convert them back to a shared map.
Explicit legacy conversion retains the prior map/protocol in
`tools.trigger_map_migration` and preserves recording-specific oddball differences
as distinct profiles. Invalid coverage, duplicate onset codes, onset/oddball
collisions, selected/boundary overlap, ambiguous output names, or unknown IDs fail
validation. Each source profile may reuse codes belonging to another profile.
All profiles still share one timing and analyzed-length protocol.

Consumers use `project_conditions(context)` for labels/IDs and
`resolve_recording_event_schema(context, processing_id)` for native codes.
The resolved snapshot includes the source profile, canonical condition IDs,
boundary-only onsets and interpretation fingerprint. Its tuples are immutable
and pickleable. Native event samples and codes remain unchanged; recognized
boundary-only events terminate source blocks without creating expected outputs.

Existing per-recording `condition_code` evidence remains the actual source code;
canonical condition IDs and map fingerprints are separate fields. Expected-ledger
joins use canonical condition identity and recording ID, retaining source codes
separately. Numerical APIs receive the label-to-source-onset adapter derived from
the immutable resolved schema, never GUI state.

Scientific catalog, marker or assignment edits conservatively stale all
interpreted processing and downstream results through the full protocol identity.
Raw-byte/event caches may survive only when both their keys and payloads are
source-only; interpreted evidence must follow the changed protocol identity.
Profile display names, boundary labels and future-registration defaults persist
but do not change that identity. Condition display labels remain scientific
identity because they determine existing output names. `TriggerMapDraft` checks
its baseline and returns a validated manifest candidate; the caller publishes it
through the existing transaction. `Project.save` rejects a stale mapped-protocol
baseline and applies processing freshness inside that same transaction.

`apply_condition_catalog_transition` carries explicit participant/recording
condition exclusions through stable IDs during that atomic publication. Home
publishes the draft's remapped candidate and rebases live preprocessing; Settings
remaps once in `Project.save` against the previous disk protocol. Simultaneous
label swaps do not chain or remap twice. Removing a referenced ID or reusing an
unowned historical exclusion label fails closed; accepted condition-electrode
repair requests require their own reviewed resolution before a label/ID change.
The dataset index limits mapped projects to canonical output-folder components
using `condition_output_folder_name`, then exposes the exact saved labels. It
diagnoses and ignores obsolete folders without deleting them. Legacy discovery
is unchanged.

Home and Settings use one source-map editor. Settings applies only to its detached
draft until the outer Save; Home publishes its reviewed draft atomically. Guided
setup preserves the extension but requires leaving the wizard to edit source
maps. See the [visible acceptance path](../exec-plans/active/source-trigger-maps-and-participant-identity.md#remaining-visible-acceptance).

For single-session projects, the dataset index recognizes historical exports
named from a sanitized registered raw stem (for example,
`SCP10_Faces_Results.xlsx`). It maps that prefix to `P10` only when the registered
raw file itself parses to `P10`. Alias collisions with another participant are
errors, and arbitrary embedded P-numbers do not establish identity. Existing
workbooks keep their names, canonical exclusions still apply, and repeated-session
recording identity remains unchanged. Regression coverage lives in
`tests/project_io/test_project_dataset_index.py` and
`tests/processing/test_processing_discovery_v2.py`.

Dense spectral companion validation checks checksums and every array's dtype,
shape, and truncation from its header without materializing dense values.
Within a post-processing run, each freshly hashed, immutable spectral or
condition archive can reuse a successful schema check for the same version,
ordered sheet declaration, size and SHA-256. The bounded cache holds only
those identifiers. Streamed archives undergo the full schema check each time.
Metadata-only reads allocate no dense arrays; sheet values load lazily only
when requested, with the validated file signature checked again. Companion
formats and the existing export schema remain unchanged.

The canonical project root is runtime context: it is the directory containing
the opened `project.json`, exposed as `Project.project_root`. It is not stored
as an absolute manifest field, because copied, renamed, or cross-platform
projects must rebase to the directory that was actually opened. Embedded tools
with the standard explicit/environment/current-project fallback use the public
`Main_App.projects.resolve_active_project_root()` helper; specialized tools may
retain stricter request validation or ancestry discovery when their established
workflow requires it.

Opening an existing project requires its `project.json` at the selected path.
The project chooser reuses its scanned manifest when the file identity, size,
and modification time still match. It reads the current revision if the file
changed while the chooser was open. Opening a moved project from its old
location preserves the active project and leaves the old location untouched.
Manual project setup checks for a newly created manifest under the publication
lock before writing either a flat or a repeated-session project.

Primary paths:

- `src/Main_App/projects/` is the canonical active import surface for project
  model, metadata, manager, projects-root, and preprocessing-settings behavior.
  It owns those implementations.
- `src/Main_App/settings/settings_paths.py`
- tool modules that import, export, or generate files under `src/Tools/`

## Studio config handoff

`Main_App.projects.studio_handoff` owns envelope and supported-semantic validation;
`Main_App.projects.fpvs_config_import` creates the new Toolbox project and retains
source provenance. Current files use `format="fpvs-handoff"`, strict integer
`format_version=2` and `kind="setup"` or `"completed_session"`; application release
provenance is separate in `producer`. Both document kinds use the same format.
Historical `schema_version` values `1.0.0` through `1.15.0` remain readable through
the compatibility boundary. Current files do not combine the two version fields.
Studio and Toolbox release independently. Verify compatibility for the specific
producer and consumer releases before recommending them for a handoff. Earlier
Toolbox builds that accept only 1.x configs reject revision 2. The producer
version records provenance. Establishing a minimum published Toolbox version
requires evidence from the released installer.

Unknown revisions and fields in the interpreted scientific contract fail
explicitly. The documented `metadata` object permits descriptive extensions;
retained authoring/acquisition evidence is not interpreted as EEG. Additional optional
authoring features do not independently increment the handoff revision. Internal
project, acquisition-evidence, method and fingerprint versions are unchanged.

The supported scientific subset is deliberately narrower than Studio authoring:

- FPVS Oddball and Cognitive Load FPVS share one global base/oddball protocol.
  A per-condition base rate equal to the global rate is accepted; differing
  condition rates fail with a specific unsupported-design error.
- Conditions must share positive sequence and oddball-repeat counts. Their
  product is the number of presentations; one fewer bounds the first-to-last
  oddball marker window. Auto uses the recorder's target grid, including
  native 250 Hz for Unicorn. Without a declaration the import dialog waits
  for hardware selection. Source headers finalize the window before QC.
  The import summary and cohort visit details flag planned windows of ten
  or fewer analyzed oddball cycles. Toolbox requires more than ten for its
  standard noise estimate. A short window can still provide FFT amplitudes.
  Check the realized window, filter and noise bins in Spectral Eligibility.
- Explicit condition/default stream-duration overrides and masking/catch designs
  require separate interpretation support and are rejected before project creation.
- The imported names and condition/oddball marker codes pass Toolbox's canonical
  validators. Legacy explicit `frequency_protocol` values remain supported;
  declaring both protocol representations is invalid.

### Recorder and montage selection

Studio's recording setup can declare `recording.electrode_montage` alongside
`recording_backend`. Toolbox saves the compatible pair in the project's
preprocessing settings. The selected backend identifies Studio's named recorder
choice. The effective marker transport can differ, for example ActiveThree
can send serial markers. A raw file extension alone cannot establish a cap.

| Studio recorder choice | Supported declaration for processing |
| --- | --- |
| BioSemi ActiveTwo 64 | `biosemi64` |
| BioSemi ActiveThree | `biosemi128` for the radial ABC cap, or `recorded` |
| Brain Products, TriggerBox or parallel port | `brainproducts_acticap_gacs_64`, `brainproducts_acticap_gacs_128`, or `recorded` |
| Unicorn Hybrid Black, factory wiring | `unicorn8` with the factory EEG 1–8 mapping |

Completed sessions use the recorder and cap captured at execution. An
incompatible pair or disagreement with the exported setup requires review.
Setup and summary acquisition profiles must agree, including the declared
Unicorn channel map. Check each supplied profile against the registered
recorder, montage, decoder, reference policy and versions, even if the
cap field is missing. Studio uses the sample-wise Unicorn decoder and the
[factory channel order](https://github.com/gtec-neurotechnology/unicorn-suite-hybrid-black-user-manual/blob/main/UnicornHybridBlack.md).
Historical files without a cap keep the manual hardware-selection workflow.
Direct imports without that confirmation retain the declared recorder as
unconfirmed until review. Legacy participant removal lists apply after
hardware selection. A nonempty list conflicts with Unicorn's required
eight channels and stops import. Completed-session notes remain review only.
Readers that strictly validate older field sets require an update to accept
a declaration. [Built-in cap templates](eeg-loading-contract.md#built-in-cap-templates)

Completed-session evidence does not replace the planned analysis target, certify
complete EEG or supply an EEG sample-time mapping. Raw recording registration
remains an explicit Toolbox action.
When acquisition evidence is present, the importer verifies supported evidence
and snapshot revisions, successful finalization, matching project/session/
execution/participant identity and ordered run/condition identity. This
transport-neutral identity check is separate from the Unicorn code-order adapter.
For a run with recorded marker attempts, Toolbox checks the local send status,
transport, condition and oddball codes, marker order, frames and run length.
The condition start must be on stream frame zero for the supported FPVS designs.
It compares those attempts to the compiled schedule when available. Trigger
indices can continue across conditions and callback times can be absent.
When present, the completed frame count must be a positive integer. A run
of N frames ends at frame N − 1. Older handoffs may omit the count.
For a historical completed-session summary, Studio can also write an empty
code map, zero planned events and an empty attempt list together. This records
no send log. A retained frame schedule alone cannot confirm delivery.

For completed sessions and cohort visits, compare the supplemental
`image_marker_evidence` with the setup and the shorter analysis list.
Even without a send log, check archived codes, roles, order and cycle count.
When a compiled refresh is present, check the frame of every planned image marker.
Revision 1 carries base-image events. Revision 2 adds a fixation lead-in
before frame zero, with or without base-image events. The first base image
uses the condition code. Check all sends in original order and compare
the renumbered condition and oddball entries with the analysis anchors.
Check the fixation marker against the condition or project duration rounded
up at the compiled refresh rate. Compact studies can instead supply
`pre_stream_fixation_frames` for marked runs. Compare complete marker plans
on retries when both were retained, including in older studies without a duration.
A failed supplemental send still needs review. Only the analysis anchors
define the imported event map.

Studio reserves 58 (early stop) and 59 (linked restart). An optional ordered
`session_markers` array travels with the acquisition receipt, completed-session
evidence and whole-study visits. It records sender attempts separately from
stimulus frames. Accept 58, 59 or 59 followed by 58. Require a continuation
identity for 59. Only a successful 59 can appear on a completed visit.
A failed write remains unresolved. A missing marker cannot prove a clean
finish. The Unicorn comparison includes these attempts on the correct sides
of the run events. No UTC timestamp establishes an EEG sample or delivery.
For a matched study visit, preflight and processing check the recording's
session markers. A completed continuation with a recorded restart needs
one 59 before the first condition. A completed ordinary visit must have
neither boundary. Confirm the recording assignment on any mismatch.

Keep incomplete visits separate as exceptions even when a later visit
finishes. Run `state` covers playback. When present, `completion_status` must
also confirm completion of required tasks for a match. Optional presentation
and attempt numbers start at one. Historical maps without boundary evidence retain their explicit
codes. Reject new conflicting onset and oddball assignments on ordinary
Studio project saves. Independent non-Studio maps retain their own semantics.

For a visible smoke check, use File > Review Studio Cohort with a synthetic
stop, interrupted continuation and completed continuation. Inspect the
three visit rows for 58, 59 then 58, and 59. Defer the two exceptions.
Check the saved recording for the accepted visit and inspect marker review
before processing. Never splice separate recording clocks.

For a Studio EGI DIN run, compare the per-run schedule and trigger log with the
selected Net Station MFF event track using the [read-only marker diagnostic](eeg-loading-contract.md#egi-din-marker-verification).
For an ANT eego mylab TTL run, select the original eego Recorder CNT and keep
its event companions together. [ANT marker verification](eeg-loading-contract.md#ant-eego-wired-ttl-marker-verification)

Studio's requested base/oddball rates are the initial Toolbox protocol and FFT
targets. The source display settings are retained separately. A configured
refresh yields an estimated frame schedule. For a completed run with an identified
condition and regular compiled oddball events, the importer derives its planned
base and oddball rates from the compiled refresh and event frame spacing. For
example, 60.02 Hz across 10 frames per stimulus and 50 frames per oddball gives
6.002 and 1.2004 Hz. A plan alone with inadequate or inconsistent schedule
evidence has no inferred cadence. For older cohort plans without sender logs,
check any available frame count and duty cycle before counting a run as verified.
Require a frame-zero condition start and
all scheduled oddballs with the assigned codes. When the sender log and compiled clock
are available, check oddball and base-image positions independently of
the stored plan. The final stimulus must fit in full. A contradictory
frame count, image period or duty cycle blocks a single-session import
or marks that visit for review. In cohort review, an otherwise clear match
stays visible with **Check timing** when the recorded frame plan gives
different rates from the requested FFT targets. Select it to compare the
base and oddball rates. The details count verified runs if only some have
enough evidence. The comparison uses the compiled visit refresh and keeps
the analysis frequencies and recording decision intact. These rates describe
the compiled frame schedule
in display time. They do not measure panel light, BDF timing, or an EEG sample clock.

Toolbox checks the Brain Products amplifier, recorder rate, pulse width and
active parallel address against the captured launch settings. A recorder
declaration uses Studio's 10 ms pulse default. Protocol-only study setups and
missing snapshot fields supply no pulse evidence.

For Brain Products visits that include a recorder sampling rate, review compares
it with the selected BrainVision header. **Check rate** keeps a new mismatch
out of bulk confirmation. Verify the file and any resampling before selecting
it individually. The header still owns the saved sample grid. The comparison
does not change an earlier match or the analysis target.

The importer retains relevant source fields in the new project at
`.fpvs_imports/studio/<source-sha256>.json`. The `tools.studio_import` receipt in
`project.json` records its portable relative path, source filename/digest,
producer/document kind and `recording_association="unreviewed"`.
Repeated JSON keys and condition labels that resolve to the same results
folder stop the import. Display titles stay intact even when the project
directory needs a shorter or Windows-compatible name. When a Studio export
names a recorder but omits the cap, the hardware prompt opens on that recorder.
A conflicting choice or a changed export requires a fresh review. The project,
hardware choice, EEG folder and source receipt publish together after review.
For a visible check, open a completed Unicorn export without a cap, confirm
Unicorn in the hardware prompt, select the raw folder, then reopen the project.
When available, `presentation_cadence` retains source rates, the configured estimate,
and identified run estimates in the provenance file. The receipt keeps a compact
summary and counts of derived versus total completed runs. The existing import
message reports a difference between the available frame schedule and requested
rates. It also flags 60.02 Hz in setup or in a completed plan's compiled refresh,
including when the plan lacks enough events to infer its own cadence. It explains
the nominal-grid mismatch and keeps the requested exact-bin FFT and recorded EEG
markers in their existing roles.
The importer does not copy
stimulus assets, embedded task media or raw EEG. The configured Toolbox Projects
Root owns the new project; retained provenance moves with that project.
Project settings and provenance are prepared in a temporary child of that root
and published together, so validation/write failure cannot expose a half-created
imported project.

`completed_session.manual_removed_electrodes` stays unbound source evidence with
the exact Studio participant/session identity: null means unknown and `[]` means
reviewed empty. A Studio label such as `007` is not automatically converted to a
Toolbox participant such as `P007`. These declarations cannot become active
participant/recording exclusions without reviewed identity association. The
existing legacy top-level and participant-map electrode imports retain their
manual-mode behavior.

From Welcome, use **Create New Project… → Import FPVS Studio Config…**. The
same import is available from **File → Import FPVS Studio Config…**. For setup
and completed-session files, it applies a declared recorder/cap pair or asks
for the hardware, then asks for the raw EEG folder. It does not import a Studio project folder,
merge sessions into an existing project, or associate EEG files automatically.
The completed-import message identifies the source participant/visit and recorded
electrode choices that still require review against the selected recording.
Each current setup or completed-session import creates a new project. Batch
processing can use all eligible recordings in the selected folder with one
supported setup config. A completed-session config adds evidence for its
named visit. The
[whole-study handoff](../product-specs/fpvs-toolbox.md#whole-study-handoff-after-collection)
uses a separate versioned envelope and reviews the cohort in one operation. Guided processing
setup operates on the project created by the current importer.

Paired producer fixtures and consumer tests establish source compatibility.
Visible GUI acceptance, installed-release compatibility and physical recording
qualification remain separate; see the
[handoff plan](../exec-plans/active/studio-toolbox-handoff.md).

<a id="planned-whole-study-revision-import"></a>

### Whole-study revision import

`Main_App.projects.studio_cohort` reads `fpvs-study-handoff` revision 1,
checks the roster digest and monotonic export sequence, and compares visits
with the externally selected raw folder. `gui.studio_cohort_review` owns
confirmation and exception resolution. **File → Review Studio Cohort…**
reopens the saved evidence without asking for the source file. The
`visits[].recording` snapshot carries each visit's recorder and cap. A
compatible common declaration can configure processing for the reviewed
cohort. Review resolves each shared setup per recorder. On revision, only
an exact match to an older Unicorn approval on the 256 Hz grid permits
updating its automatic window. Manual cycle choices remain in force.
Changing an existing project's cap requires an explicit decision.

A visit carrying `timing_qc_strict_violation` needs review even when playback
completed and all triggers arrived. The whole-study review identifies the issue
and prevents a match, including reuse of an earlier match. Inspect the affected
run in Studio's session summary or `logs/session_condition_history.csv`.
Setup and single-session imports start unbound to any EEG recording.

For both completed sessions and whole-study visits, compare any saved block
order with the observed condition sequence. Completed session positions are
zero-based. For an explicit Studio ordering policy, reject adjacent repeats
in multi-condition orders. Pooled orders have one block. In randomized
blocks each remaining condition appears once per round. The first block of
a continuation can begin partway through a round.

When randomization evidence is present, reconcile the run seeds
and per-condition occurrence numbers with the session. A saved condition
order stays fixed even when stimulus or fixation schedules vary. Compare
a retained session seed with any known condition-order seed. If a visit
and its session summary both record electrode review, the snapshots
must agree, including the distinction between unknown and reviewed empty.
Older handoffs may omit these fields.

A continuation can start above presentation one. Repeated presentations
remain consecutive within each condition. Before matching the EEG, follow
the retained parent visits and check the participant, visit order, protocol,
remaining runs, known seeds and retry numbers. Two continuations claiming the same
parent block matching on both branches. Compare a surviving marker schedule
with the counts and codes in earlier receipts, even if an intermediate
visit retains only the link. Keep attempt numbers unknown across that gap.
An explicitly unstarted occurrence consumes no attempt. A missing ancestor
leaves the earlier history unknown.

At preflight, compare the condition starts in each reviewed recording with
that visit's captured order, including repeated and unselected runs. Use the
native event list before applying any analysis exclusions. An order mismatch
requires checking the EEG assignment in **Review Studio Cohort**. Never swap
files automatically. Identical sequences cannot identify participants.
Unselected recorded starts still end the preceding condition. Keep any extra
boundary codes in the marker plan for worker verification. A linked restart
must precede even an unselected first run, including with recording-specific maps.

New matches retain the start codes. Recover earlier orders from the archived
handoff after verifying the approved visit and setup fingerprints. Bind the
preflight plan and the retained processing result to the approved visit.
Changing one visit requires checking that visit again without rescoring
unchanged recordings.

Each completed run needs a condition ID and matching name from its captured
setup. When the roster includes planned markers, attempts, counts or a code
map, review checks them against that run's own condition and oddball codes
and its captured sequence and repeat counts. Adjacent complete sender logs
must have consecutive trigger indices, counting all original image and
fixation sends. An initial offset is valid. An absent historical sender log
cannot establish the next index. Callback times can be absent. Failed sends, incomplete
sequences and disagreements about frames or order identify the affected run
in the review row. The completed count must match the compiled length when
both are present. Neither planned nor attempted markers may exceed the last
frame. Each recorded run's compiled refresh must match the compiled visit
rate, which can differ from the authored target. Older rosters can omit
those fields.
A contradictory recorder or effective transport requires review even
when a legacy visit omits the montage. Recording proposals use the entry
formats supported for that recorder. An all-deferred selection still needs a
common method to seed the project.
Cohorts with only EGI or ANT marker recordings direct the operator to the MFF
or CNT diagnostic. In a mixed cohort, those visits can be deferred while the
supported recordings continue through review.
The `tools.studio_cohort` manifest namespace records the reviewed membership,
version choice and older receipts. A new study keeps its complete roster and
per-visit setup references without a separate `studio_import` receipt for
the first available setup. That setup can belong to an unselected version.
Canonical recording IDs identify
processing inputs and downstream workbooks. Explicitly reviewed source
folders can contain several visits. Filename-based registration retains its
existing distinct group/visit-folder rules.

Revisions preserve canonical groups, participant source identities, visit labels,
recording-source assignments and recorded timing metadata. New participants in
a project with multiple groups require an explicit group assignment. Batch and
the dataset index use the reviewed selection. The repeated-session Stats reader
also verifies the released workbook hash, roster, processing run and QC release.

For a revised whole-study handoff, verify the stable Studio study UUID and
source project ID. Historical manifests recover the project ID from the
retained handoff. An existing execution keeps its participant and visit number.
Re-exporting the same roster with different file formatting or producer metadata
preserves its accepted receipt and current processing result. A matching title or protocol
alone cannot establish that relationship. Keep the original roster and its
receipts. Use the saved EEG location and reviewed recording identities to
preview changes against the last accepted handoff and the last processed cohort.
Carry forward a match or review only while its source evidence is still valid.
For a mixed-version cohort, record both explicit Boolean confirmations in the
receipt. They cover comparability warnings and cannot override method checks.
Repeat the preview's BrainVision sampling-rate checks at confirmation. A
changed saved rate requires a fresh review.
One physical EEG signal can belong to only one matched visit, including
retained visits. Duplicate filenames linked to the same BDF or BrainVision
headers pointing to a common signal require an explicit recording choice.
Discovery and validation each resolve the project once and check every
approved visit. Reject duplicate recording IDs and batches with missing,
extra or substituted recordings, even when the total count matches.
BDF matches use the reviewed folder, filename, size, modification time,
device, file ID and change metadata. Windows adds the native change time when
the filesystem supplies it, since Python's Windows ctime records creation.
Review and processing selection check file attributes without scanning the BDF signal. Older
approvals without this identity need a fresh match. Recheck that revision
at BIDS admission and before preprocessing cache lookup. Reuse signal-based
results only with matching worker evidence. BIDS admission separately hashes
the complete source when reading or reusing a dataset.
If the EEG folder moves, reconfirm the files in the new folder. Toolbox
checks the entire relative path, including subfolders, against the latest
approved match for each recording in that study. Earlier receipts remain
available for inspection. Moving the folder leaves deferred recordings
deferred. For locked projects the group
and recording locks cover the reviewed folder change. Unrelated registrations
still block relocation. Results exports treat a lone legacy Studio `N/A`
electrode entry as unknown and reject it alongside named electrodes.
An omitted visit whose file changed or disappeared must be archived or
reintroduced for review before it can be included again.
BrainVision approvals include file metadata and SHA-256 for the header,
signal, marker and any impedance companion. Review fingerprints selectable
recordings in the background worker. Commit rechecks the inventory and reads
the component bytes again only for matched or retained recordings. Changed bytes and historical
approvals without content hashes require a fresh recording choice.
The BIDS reader checks the approved hashes against the source identity it
already calculated before reusing or publishing a dataset. For every BIDS
import, including BDF, preflight binds event, screening and occurrence caches
to that admitted content. Equal file sizes and times do not prove equal samples.
Unreadable recordings are shown separately
so the remaining visits can still be reviewed. Study discovery reports damaged
sibling projects individually. A unique readable match can reopen. When no match
is found, the analyst can explicitly accept the named unreadable projects and
continue creating the study. Publication checks for a newly discoverable match
and any additional unreadable projects before publishing.
Keep an explicitly deferred missing recording in the roster with its status
separate from a QC exclusion. When a revision omits a processed visit, retain
its registration, review and prior results until the analyst explicitly
resolves the discrepancy. Preserve the evidence behind any resulting decision.

Accept the revision into that same project after confirmation. Revalidate the
preview against the same source export and current project before saving the
accepted roster, reviewed changes and result status together. Compare the
reviewed metadata, setups, visit order and each visit's evidence again before
publication. A deferral cannot remove a known execution ID or change the
recorded participant and visit number. During confirmation the per-visit
receipt bytes also verify the ordered roster revision. Each distinct setup
is parsed once while building that decision, with fresh recorder and
montage checks for each visit. An identical revision leaves registrations,
reviews and result status intact. Cancellation or an identity conflict leaves
the existing project untouched. Follow the
[registration and release rules](#multi-group-processing-foundation) for new
inputs and the [product contract](../product-specs/fpvs-toolbox.md#whole-study-handoff-after-collection)
for results tied to the prior cohort.

Before crediting a revised roster with completed processing, compare each
admitted visit with its saved worker evidence. Check the visit fingerprint
and the approved BDF file identity or BrainVision component hashes. A match
on participant, session and path alone can refer to an older run. Keep this
check usable offline. Bind completion to the reviewed visit and preserve
explicit exclusions made before loading EEG when every cell was excluded.
The batch fingerprint covers the full design. A reviewed Studio recording's
reuse check covers its own registration, session, source and file assignments
along with shared analysis settings. Adding a participant or another session
does not by itself require preprocessing unchanged visits again.
When a revision removes a visit, Batch Processing can verify and retain
every remaining recording without launching EEG workers. The background
task reconciles a new condition matrix before group analysis. Release
requires the exact active roster, including when reading cached results.
Resuming an already reconciled batch checks the visit and source approvals
against the saved worker evidence without reopening the EEG files.
ROI coverage and final release also check the current processing ledger after
registration completes. Historical releases retain their available checks.

Studio receipts and previous workbooks use regular files under
`.fpvs_imports/studio`. Each parent must resolve within the project.
Preserving a workbook records the
SHA-256 of the copied bytes. **Open previous Excel result** verifies the
canonical XLSX path, checksum and workbook format before desktop dispatch.
Earlier history entries can use the checksum in their recorded release.
For a visible smoke check, open a previous result from a disposable Studio
project, then replace the archived copy with an unrelated text file and confirm
that the same button reports the checksum failure.

## Manifest transactions

`Main_App.projects.manifest_store` owns manifest publication. Active writers
hold the public `project_manifest_transaction(manifest_path)` context across
the entire read, validation, patch, and publish operation. This includes
Project saves and legacy bandpass migration, frequency QC decisions, canonical
harmonic selection/history, Stats harmonic caches, FullFFT provenance, artifact
freshness, condition-interpolation state, dataset exclusions, and cache-clear snapshot validation. Callers
retain their existing namespace, schema, and conflict checks; the owner does
not merge stale complete manifests or silently replace unreadable JSON.

Transactions use a resolved-path thread lock plus a native cross-process
sidecar lock (Windows byte lock or POSIX `flock`), each with a 30-second
acquisition limit. Nested helpers in the same thread reuse the transaction.
Only the manifest's parent is resolved; linked, hard-linked, reparse, and
nonregular manifest leaves are rejected. `Main_App.io.safe_file` opens the
sidecar exclusively when absent and checks both the path and descriptor identity
before lock initialization. Processing run-log appends use the same guard.
`processing.ledger_store` owns the processing ledger and run-history writes.
Run planning, receipt verification and history readers share that storage owner.
`processing.processing_fingerprint` builds the versioned settings identity
used by run planning and historical recording receipts.
The stable `.project.json.lock` sidecar is retained after release, and OS
locks are released on process exit. The owner publishes via a unique temporary
file in the manifest directory, flushes and fsyncs it, then atomically replaces
the manifest. Failed writes/replacements preserve the preceding manifest and
remove the temporary file. Windows replacement retries cover brief scanner
locks and propagate persistent failure.

`Main_App.io.atomic_write.replace_with_retry` owns the opt-in replacement retry
policy shared by manifests and condition-interpolation JSON artifacts. It retries
only permission failures, with six attempts and 0.28 seconds of total scheduled
delay; other I/O errors propagate immediately. Each caller still owns its
same-directory staging, cleanup, and synchronization. Other atomic writers do
not acquire this retry policy implicitly.

`Main_App.io.atomic_write.rename_with_retry` applies that same bounded policy
to the BIDS import's final staged-directory publication. It keeps `os.rename`
semantics and the importer's unique destination, source verification, and
staging cleanup. A brief open handle on a descendant file can deny a Windows
directory rename even after the importer has closed its own handles. Persistent
permission failures still abort publication; this does not change import cache
identity or payload bytes.

`Project.save` reconciles newer disk geometry and worker-authored tool metadata
inside this transaction. `projects.manifest_roster` prepares group, participant,
session and recording fields. A successful write establishes the saved
baselines for the live project. Reviewed SNR exclusions and the downstream
stale flag share one write. If saving an exclusion, first group lock or legacy
detector choice fails, retry starts from the last accepted decision.
Its existing explicit tool-namespace update policy
is unchanged. Dataset exclusion revisions still reject stale edits instead of
merging them. Dataset discovery builds all group, participant, session, and
recording identity from its single captured manifest using the pure
`project_recording_context_from_manifest(root, manifest)` normalizer; it does
not reload recording identity midway through a scan.

Approved raw-input registration shares this transaction lock around its
checksum-guarded atomic replacement. It rechecks the reviewed manifest after
acquiring the lock and immediately before replacement; a concurrent update
requires a fresh review rather than overwriting the newer project state.

Condition-interpolation source reconciliation holds the transaction only for
its short read/retire/save operation. Repair execution keeps a captured repair
namespace snapshot while EEG processing and output validation run without the
manifest lock. Pending/completion saves compare that snapshot under the lock;
a newer accepted request or completion receipt causes an explicit conflict
and remains intact. Receipts from earlier requests cannot mark newer requests
complete, and retry can adopt already generated valid outputs.

`tests/project_io/test_project_manifest_transactions.py` covers partial-write
and replacement failures, overlapping runtime metadata writers in threads and
spawned processes, and lock recovery after abrupt process exit. Dataset-index
tests change the on-disk manifest between capture and normalization to enforce
snapshot consistency. These are GUI-neutral checks and require no Qt run.

Disposable cache ownership, automatic QC replacement, and the Advanced settings
cache-clearing action are documented in [Cache Maintenance](cache-maintenance.md).
Cache removal preserves analysis companions, review decisions, and ledgers.

`Main_App.io.atomic_write` owns exclusive staging for non-manifest publications:
the processing ledger, preprocessed-cache metadata, Individual Detectability
NPZ caches, FHC preferences, source-export JSON/text/provenance, and MRI display
templates. Callers keep their serializers and replacement-retry policies;
the helper writes through the `mkstemp` descriptor, flushes/fsyncs, replaces the
destination, and cleans its own staging file on failure. Existing guessed
`.tmp` links are never opened. Ledger/log writes reject redirected processing
state directories; FIF-cache writes reject redirected directories and linked
FIF leaves before MNE serialization. Regression coverage is in
`tests/project_io/test_atomic_write_security.py`, manifest transaction tests,
`tests/processing/test_preprocessed_cache_filter_info.py`, and the MRI slice tests.

Raw discovery, individual raw selection, and repeated-source preflight retain
the canonical participant/recording identity when an exact raw path is already
registered. Filename inference assigns identities only to unregistered inputs;
it must not rename historical participant IDs. Registry source/group conflicts,
duplicate identities or raw-path ownership, missing raw files, and confirmation
of new inputs remain validated independently.

## Dataset Exclusion Management

`processing/dataset_exclusions.py` is the GUI-neutral adapter for a single
project's whole-participant and whole-recording exclusions. It combines existing
preprocessing skip lists with frequency-QC manual entries and reviewed
whole-owner decisions; it does not migrate these distinct processing and
analysis scopes into a new scientific policy. Participant/group/recording
identity and processed-file availability use the canonical project dataset
index. Existing overlapping scopes remain visible until explicitly edited.

The snapshot revision binds edits to the loaded project state. Saves patch
only requested scopes/reasons, preserve condition decisions and unrelated
metadata, retain exclusion history, and atomically replace the active
`project.json`. Scope changes invalidate affected downstream readiness and
saved harmonic cache entries. A restored current review exclusion must lose
its active authority while retaining its original audit record.

`gui/dataset_exclusions_dialog.py` owns the flat modal editor;
`workers/dataset_exclusions.py` loads/saves snapshots outside the GUI thread.
`gui/dataset_exclusions_workflow.py` holds the processing/navigation guard and
synchronizes saved skip lists into the active Project and open Settings cache,
preserving unrelated pending Settings edits. Apply saves immediately. The
Settings page exposes one manager instead of separate processing and frequency
participant-exclusion controls.

`processing/processing_ledger.py` rechecks current manual participant and
recording scopes before reusing a cached manual exclusion. Restoring its last
active processing scope makes that recording eligible for incremental QC and
processing without deleting the ledger or caches. Header-only and automatic
QC exclusion validation retain their existing behavior.

## Settings Storage

FPVS Toolbox uses a strict hybrid settings model:

- App-level settings use `FPVS_CONFIG_HOME` when set. Otherwise they use
  `%LOCALAPPDATA%/FPVS Toolbox/settings/` on Windows and
  `$XDG_CONFIG_HOME/FPVS Toolbox/settings/` on CachyOS, falling back to
  `~/.config/FPVS Toolbox/settings/` when `XDG_CONFIG_HOME` is unset or relative.
  Non-Windows `FPVS_CONFIG_HOME` overrides are expanded and made absolute;
  use an absolute override to keep its location stable across launch folders.
  Windows override expansion, relative-path handling, `%LOCALAPPDATA%` lookup,
  and missing-variable errors remain unchanged.
- `Main_App.settings.settings_manager.SettingsManager` is the single active writer for app-level settings.
  Ordinary saves merge keys changed since that instance last loaded or saved
  into the latest INI, then publish atomically under an in-process lock. An
  unrelated save from an older settings instance cannot resurrect a deleted
  ROI. Explicit reset/import operations replace the configuration. Reloading
  starts with a fresh parser so removed options do not linger in memory.
  If damaged preferences prevent launch, the desktop offers to restore app
  defaults. Recovery preserves the original bytes beside the current INI or
  at the original legacy location. An imported profile must resolve its
  interpolation references before it replaces active preferences.
  ROI names containing semicolons use a JSON name list in the same section
  so names stay aligned to their electrode groups. Other names keep the
  historical semicolon-separated representation.
- Project-specific settings stay in the active project's `project.json`.
- The experimental removed-electrode detector choice remains in the
  `preprocessing` namespace for compatibility with existing processing inputs.
  Its versioned choice status and source distinguish an actual saved selection
  from a provisional value. New projects record Off as a ready choice. An
  existing valid mode wins over a legacy boolean; a legacy boolean maps to a
  ready Auto or Off choice; a project with neither loads as provisional Off and
  `confirmation_required`. Routine saves keep that unresolved choice absent,
  and only the explicit confirmation API may persist it. Manual participant and
  recording electrode maps survive independently of this automatic-detector
  choice.
- Project-owned QC-17 configuration lives separately from raw preprocessing in
  the top-level, versioned `experimental_qc` record. Its
  `summed_bca_screening` subsection defaults to enabled review-only screening
  with the accepted absolute electrode-amplitude and flagged-cell/electrode
  count thresholds. Retired cohort-relative ROI thresholds are ignored when
  loading older settings and are omitted from newly saved settings. Existing
  projects with no record receive the electrode-screening defaults and
  persist them on their next save. This settings record is distinct from
  `tools.frequency_domain_qc` findings and decisions; the Wave 1 foundation
  does not reinterpret or change prior automatic exclusion state.
- Project-wide FPVS timing lives in the top-level, versioned
  `frequency_protocol` record. Protocol v1.1 stores exact rational identities for
  the presentation rate, integer oddball recurrence, canonical oddball rate,
  and one expected analyzed oddball-cycle count. The cycle source is `manual`
  or `fpvs_studio_import`; analyzed seconds are derived as cycles divided by
  oddball rate and are never stored as an independent setting. Direct-Hz entry
  is accepted only within half of one four-decimal display unit (0.00005 Hz) of
  an exact whole-stimulus recurrence, then canonicalized to presentation rate
  divided by that recurrence. The direct value as entered is retained for
  audit but is excluded from the canonical scientific fingerprint. A new
  project seeds 6 Hz/every 5 but remains
  `incomplete` until a duration or advanced cycle count is supplied. An existing
  manifest with no protocol loads as `confirmation_required` and a routine
  save keeps the record absent, so historical outputs are not silently
  relabeled with guessed defaults. Marker-less protocol v1.0 records retain
  their validated rate, recurrence, direct-entry audit text, cycle count, and
  cycle source while migrating to v1.1 `confirmation_required`; the proposed
  marker remains unclaimed until the user saves from Protocol. Accepting 55 at
  that point records `legacy_default_55`, while editing the code records
  `manual`. Saving an unrelated Settings tab preserves an unresolved protocol
  unchanged. Processing and harmonic recalculation still require a ready,
  explicitly confirmed protocol.
- Projects can opt into condition-specific oddball marker identity through
  protocol v1.2 `condition_oddball_marker_codes`. JSON keys are condition-onset
  codes, with their explicitly assigned oddball code as the value. The immutable
  protocol normalizes sorted pairs and resolves markers by onset code, never
  condition label or display order. The mapping must cover exactly the declared
  onset codes; no oddball code may overlap any onset code, and missing entries
  never fall back to the shared code. Settings > Protocol owns the project-only
  switch and bounded mapping table. The mapping enters the protocol fingerprint,
  invalidating earlier marker decisions and processing identities. Single-code
  projects keep their v1.1 payload and fingerprint exactly; when recording
  schemas are disabled, turning off the condition switch restores that contract.
  Older app versions reject v1.2 rather than
  silently processing a mapped project as shared-code data.
- Protocol v1.3 adds `recording_oddball_marker_codes`: explicit canonical
  recording-ID-to-condition-map assignments for projects with mixed acquisition
  trigger conventions. Flat projects use registered participant IDs; repeated
  projects use registered recording IDs. Each inner map covers every declared
  condition-onset code and rejects onset/oddball collisions. Normalization keeps
  deterministic immutable pairs. The runtime resolver requires a canonical ID
  and a configured map; neither missing identity nor an unassigned recording
  falls back to project condition markers or the shared code.
  Settings > Protocol owns the opt-in **Recording-specific trigger schemas**
  editor. Its canonical registry rows let users explicitly assign the project
  condition markers or a shared marker, individually or in selected batches.
  New recordings remain unassigned; Apply requires complete registered coverage,
  and only saving Settings persists the draft. Disabling recording schemas
  returns to the configured project-wide condition/shared scheme.
  All recordings retain the same full protocol payload and fingerprint in run
  settings and export provenance. Per-recording resolution does not create
  independent protocol hashes. A marker plan additionally binds its recording
  ID; a plan belonging to another recording is rejected even when trigger codes
  happen to match. Changing assignments invalidates earlier protocol-bound
  reviews and processing reuse. Existing v1.1/v1.2 projects keep their previous
  payloads and fingerprints when no recording maps are enabled. Trigger maps
  never rewrite condition-onset events or silently merge their occurrences.
- Electrode geometry is project-specific scientific state in the
  `preprocessing` namespace. The confirmed hardware determines the available
  [montages](eeg-loading-contract.md#built-in-cap-templates). For ActiveTwo,
  the montage is `biosemi64`, displayed as **BioSemi ActiveTwo 64**. The default
  `electrode_mapping_profile` is `anatomical_labels`; the alternative
  `biosemi64_1020_ab_v1` means only the standard BioSemi 64-channel 10/20
  A1-A32/B1-B32 wiring. It does not support BioSemi ABC/equiradial or custom
  layouts. Both values normalize and round-trip with the project and are
  passed into workers rather than reread from app-global settings.
  GUI processing parameter construction forwards both fields into the frozen
  run plan and worker settings. Omitting them would silently process with the
  anatomical default while final validation reads a different project choice.
  Legacy BioSemi defaults use BioSemi64 with
  anatomical labels. The A/B profile is an input-label translation for sources
  actually labeled A1-A32/B1-B32, not a different montage or a round-trip rename
  of already anatomical channel names.
  Project saves reconcile these two geometry fields against the last observed
  disk values: unchanged local fields adopt a newer saved correction, while
  explicit local changes remain authoritative. Other preprocessing fields keep
  their existing save behavior. `Project.refresh_electrode_geometry_settings()`
  performs the same reconciliation without writing; processing parameter
  construction calls it before freezing the run plan. Unreadable or malformed
  saved geometry blocks the operation with an error rather than overwriting it
  or building a run from stale settings. A successful save advances the saved
  baseline; a failed save does not.
  Open Settings panels separately track the geometry values displayed in their
  controls. Unchanged selectors adopt refreshed project geometry; edited
  selectors remain pending through validation and failed saves. Successful
  saves synchronize and rebase the controls, so a later unrelated save cannot
  resubmit a stale mapping from the panel's older general settings cache.
- Harmonic Selection and Summation is project-specific scientific state in the
  `preprocessing` namespace. New projects persist the
  `dzhelyova_poncet_two_consecutive_failures` v1 profile with all retained
  scalp electrodes. Loading an older project with no profile/version must
  preserve the exact `legacy_fpvs_toolbox` v1 behavior; normalization must not
  silently migrate that project to the new-project default. Fixed-profile
  exact-list/upper-harmonic/upper-frequency inputs and any frozen electrode
  mask travel with the project rather than app-global settings.
- `preprocessing.manual_excluded_participant_conditions` stores a normalized,
  deterministic participant-ID-to-condition-list mapping. Participant and
  condition matching is case-insensitive. These are downstream cohort
  exclusions: the raw recordings and generated workbooks remain available for
  audit, and changing the map does not request raw EEG reprocessing.
- Stats may store reusable analysis metadata in `project.json` under
  `tools.stats`. The group-significant harmonics cache lives at
  `tools.stats.group_significant_harmonics_cache`, is keyed by selected
  participants/conditions, canonical group assignments, source-workbook
  fingerprints, named harmonic profile/version and parameters, selection
  electrode mask, applicable ROI definitions for Legacy, and the current
  project preprocessing/event-map signature. Cache entries retain evaluated,
  detected, and included harmonics, pooling-cell sample sizes/weights, stopping
  provenance, and the canonical selection fingerprint. Project saves must
  preserve this namespace when Stats or processing-end harmonic QC updates it
  directly from a worker.
- Neutral FullFFT provenance lives at
  `tools.processing.full_fft_provenance`. It stores only project-relative
  source identity, rates, grid/resolution, cohort/QC, processing/export
  identity, the validated canonical BioSemi64 geometry identity, and their
  fingerprints. It contains no Stats profile, selected harmonic list, or
  Summed-BCA freshness state. Copied projects therefore resolve every recorded
  source beneath the copied active project root. Missing, legacy, or mixed
  geometry records make this provenance stale and block downstream FullFFT
  analysis until the affected EEG is reprocessed under one project geometry.
- Per-artifact selection freshness lives at
  `tools.post_processing.artifact_freshness`. Its active selection fingerprint
  and project-relative records use `current`, `stale`, or `failed` status. The
  tracked selection-dependent derivatives are the Stats-ready workbook, the
  full-audit workbook, the L2-MNE Hauk source-PSD map directory, and the
  eLORETA Hauk source-PSD map directory; the harmonic-selection summary is
  tracked as the current accepted-selection audit. A changed fingerprint
  invalidates all four derivatives; an identical fingerprint does not. Legacy
  cache keys or deterministic legacy metadata hashes are accepted only to
  migrate an older project into the registry.
- v2.1 multi-group projects store canonical group definitions in
  `project.json` under `groups`. Keys are stable readable `group_id` slugs;
  entries carry `label`, `folder_name`, and `raw_input_folder`. Participant
  entries use `group_id` plus `raw_file`; legacy `group` values may be read only
  as migration/input compatibility. Harmonic pooling, cache identity, and
  Stats-ready inference columns use the canonical `group_id`. The optional
  `group_label` is a separate display field and may duplicate another group's
  label without merging those groups.
- Every declared group requires a nonblank `raw_input_folder`. Its
  `folder_name` must be a safe single Windows path component; absolute paths,
  separators/traversal, reserved device names, and trailing dots/spaces are
  invalid. Group raw folders and output `folder_name` values must be unique.
- Grouped manifests do not persist a top-level `input_folder`; the registered
  group raw roots are the complete source of truth. New projects default to
  batch processing.
- `group_count == 1` projects keep the normal single-group shape and do not
  write `groups` metadata.
- Repeated-session projects opt into schema v2.2 with three additive
  namespaces: `sessions`, `recording_sources`, and `recordings`. A session owns
  a stable `session_id`, display label, and positive `visit_index`; a recording
  source owns exactly one canonical `group_id` x `session_id` raw folder; a
  recording owns one participant, source, session, direct-child BDF path,
  visit index, and optional `days_from_baseline`. `participant_id` remains the
  person/pairing identity and its `group_id` cannot change between sessions.
  `recording_id` is the durable processing, ledger, derivative, workbook, and
  recording-scoped QC identity.
- The repeated-project creation flow collects groups and ordered sessions
  separately, requires one source folder per group x session cell, and runs a
  BDF-header-free identity preflight in a cancellable background worker when
  source files already exist. Project creation resumes on the GUI thread only
  after that worker returns an accepted audit; cancellation or failure creates
  no project manifest. The
  preflight blocks duplicate participant/session recordings, cross-session
  group drift, nested BDFs, empty cells in a partially populated design, and
  optionally declared filename-token conflicts. Missing participant sessions
  remain explicit warnings and are imported without imputation. A completely
  empty source scaffold remains valid.
- Schema v2.1 manifests retain their exact field and preprocessing-setting
  shape. Loading a legacy project may synthesize compatibility recording
  identity in memory, but must not rewrite the manifest as v2.2.
- Generated incremental-processing state lives under the active project root at
  `.fpvs_processing/processing_ledger.json` and
  `.fpvs_processing/processing_runs.jsonl`. This folder is recoverable state,
  not canonical project configuration. Each current ledger result records the
  canonical/retained BioSemi64 geometry identity and interpolation request,
  outcome, successful channels, and error text. A missing or mismatched
  geometry identity classifies an otherwise completed input as changed/stale.
- New processing history entries add `successful_participant_ids` and
  `successful_participant_count` from the actual successful run inputs, deduplicating
  repeated visits and excluding skipped or excluded inputs. Historical entries are
  not rewritten. `processing.processing_history` reads a bounded recent tail and
  selects a complete, non-cancelled positive-work run; failed, incomplete and
  zero-work entries do not replace the last completion. Legacy QC-20 identities
  supply participant counts only when they match that run's successful recordings;
  otherwise the count stays unknown. This read-only history is independent of
  downstream QC/analysis readiness and current output freshness.
- Condition-aware preflight QC stores recoverable, atomically written JSON
  entries under `.fpvs_processing/preflight_qc/v4_biosemi64_geometry`. The GUI
  must pass the active absolute project root explicitly; the cache helper
  rejects relative roots and never derives a location from the current working
  directory. Cache entries contain derived QC payloads only, are safe to
  delete, and are treated as misses when missing, corrupt, schema-incompatible,
  fingerprint-stale, or built for another geometry identity.
- **File > Reset Project Processing Cache...** makes the next data-quality,
  raw-preprocessing, and incremental-planning run cold by deleting only
  `.fpvs_processing/preflight_qc/v4_biosemi64_geometry`,
  `.fpvs_cache/preprocessed`, `.fpvs_processing/processing_ledger.json.tmp`, and
  `.fpvs_processing/processing_ledger.json` beneath the active absolute project
  root. `Main_App.processing.project_processing_cache` owns this exact deletion
  boundary. It must preserve `.fpvs_processing/processing_runs.jsonl`, every
  other `.fpvs_cache` child, `project.json`, raw data, current outputs, logs,
  saved manual QC choices, and review workbooks. Existing participant outputs
  remain until the next run begins; normal processing then replaces the outputs
  it recomputes. The ledger reset deliberately removes its derived
  participant-status/QC provenance; if the following run is cancelled, that
  index remains absent until a later run rebuilds it.
- Processing-end harmonic selection writes
  `Quality Check/Harmonic_Selection_Summary.xlsx` under the active project root
  and saves the authoritative active/history record under
  `tools.processing.harmonic_selection`. A matching
  `tools.stats.group_significant_harmonics_cache` entry is reusable calculation
  state, not the downstream source of truth. The summary is registered as
  current for the accepted selection, while a changed canonical fingerprint
  marks the Stats-ready and full-audit workbooks plus the L2-MNE and eLORETA
  Hauk source-PSD map directories stale before their rebuild. The raw data,
  FullFFT sheets, generated condition workbooks, and neutral FullFFT provenance
  are not altered by a selection-only recalculation.
- After accepted processing-end harmonic selection, the background
  post-processing pipeline also writes
  `3 - Statistical Analysis Results/Analysis_Ready_Summed_BCA_Full_Audit.xlsx`.
  This additive external-analysis export uses the canonical union of active
  and manually excluded processed workbooks. It retains every available
  participant, condition, and electrode value; project and frequency-domain
  QC decisions are recorded as flags rather than applied as filters. Group
  labels still come only from `project.json`, and the already accepted
  processing-time harmonic list is not recalculated on the audit cohort.
  Canonical replacements are published atomically. The worker archives an old
  file below `.fpvs_processing/stale_artifacts/` before replacement, restores
  it if publication fails, and keeps the new fingerprint's freshness record
  failed rather than destroying or relabeling the preceding reproducible file.
- Processing-end frequency-domain QC writes reviewed summed-BCA plausibility
  decisions into `project.json` under `tools.frequency_domain_qc` and writes
  `Quality Check/Frequency_Domain_QC_Review.txt` after user acceptance. This
  namespace stores read-only thresholds, automatic participant-electrode
  exclusions, automatic participant exclusions, manual participant exclusions,
  the last accepted review fingerprint, and whether downstream
  frequency-domain outputs are stale. Automatic exclusions are recalculated
  from current processed workbooks; manual participant exclusions persist until
  the user clears them in Settings.
- `%APPDATA%\FPVS_Toolbox\*.ini` files and old Qt `QSettings` locations are legacy migration inputs only; do not add new writers there.
- Do not write settings to the install directory, repo directory, `Program Files`, or the process current working directory.
- Protocol v1.4 adds an optional `analysis_window` owned by
  `Main_App.projects.analysis_window`. It stores Studio's planned maximum cycle
  bound or a manually requested duration, plus configured target and verified
  source sampling rates. Resolved cycles remain the downstream authority. The
  resolver uses the least common multiple of `denominator(fs / f_oddball)`
  across source and effective target grids (no upsampling), then floors inside
  the planned bound. These inputs and the resolved count share one fingerprint.
  Prior v1.1-v1.3 records retain their exact manifest and numerical identities;
  an explicit Advanced override removes the automatic policy. Before QC and
  artifact classification, source headers finalize and save one project-wide
  target, including all configured sources during Single mode. Previously
  verified source grids remain relevant when processing a subset. Recording
  duration and observed marker counts never set this target.
- FPVS Studio imports follow the [shared handoff boundary](#studio-config-handoff).
  Imported protocol values and source evidence remain separate from reviewed raw
  registration; no observed participant span supplies the planned target implicitly.
- The preprocessing runner may create a generated cache under the active project
  root at `.fpvs_cache/preprocessed/`. Cache keys include source file path,
  size, mtime, MNE version, loader profile, preprocessing settings, and the
  canonical BioSemi64 geometry identity. Cache metadata records the retained
  scalp set and interpolation outcome. A cached FIF is accepted only after its
  channels and canonical coordinates are revalidated and its runtime geometry
  identity is reattached. Cache files are generated artifacts, not project
  configuration, and are ignored by git when a project root is inside the repo.
  After a new preprocessed cache entry is written, older cache entries whose
  metadata points at the same source file are pruned.
- Multi-group Excel output layout is condition-first/group-second:
  `1 - Excel Data Files/<Condition>/<Group>/<Participant>_<Condition>_Results.xlsx`.
  Single-group output remains flat under each condition folder.
- Repeated-session Excel output preserves the same condition-first/group-second
  directories but uses
  `<recording_id>_<condition>_Results.xlsx`. `WorkbookRecord` carries the
  participant, recording, session, visit, interval, and group fields; duplicate
  identity is `(recording_id, condition)`. `subject_data()` rejects repeated
  projects because its participant-only key cannot represent two visits;
  session-aware consumers use `recording_data()` and recording/session filters.
- Experimental LORETA Visualizer source-map exports are generated under the
  active project root at `6 - Source Localization/`, with method-specific
  subfolders such as `L2-MNE Hauk Z-Score Beta/` and
  `L2-MNE Cortical Surface Beta/`. These are generated payload/manifest files,
  not `project.json` settings.
- Source-PSD input derivatives are durable generated outputs under
  `6 - Source Localization/Source-Ready Time Domain v1/`. Artifact routing is
  `<condition label>/[<group>/]<participant>_<condition_id>_avg_raw.fif` with a
  sibling `<participant>_<condition_id>_avg_raw.json`; the optional group folder
  therefore remains second. Participant commit manifests are
  `manifests/[<group>/]<participant>.json` and are published only after all
  expected condition pairs succeed. These derivatives are distinct from
  resettable `.fpvs_cache/preprocessed` Raw files and are not deleted by
  **Reset Project Processing Cache**. Incremental reprocessing may replace only
  the planned participant's ledger-recorded derivative files. Ledger paths are
  project-relative so copied projects rebase safely; every resolved cleanup
  target must remain beneath the active project root.
- Time-domain Hauk-informed prepared outputs use
  `6 - Source Localization/L2-MNE Hauk Source PSD Beta/`. Source derivative,
  inverse-cache, and prepared-output state must not be written to `project.json`.

## Multi-Group Processing Foundation

`Main_App.projects.grouping` is the canonical, GUI-neutral normalizer for group
and participant metadata. It exposes immutable `GroupInfo`, `ParticipantInfo`,
and `ProjectGroupContext` records plus a read-only `project.json` loader that
does not create project directories. `Main_App.projects.project.Project` uses
the same normalizer when loading and saving. Active processing carries stable
`group_id` values from registered raw folders through participant review,
incremental planning, worker routing, and post-processing export.

The processing contract is deliberately strict:

- Batch mode scans every registered group raw-input folder and does not fall
  back to only `project.input_folder` for a grouped project.
- Grouped manifests omit top-level `input_folder`, and the active `Project`
  exposes `input_folder = None`; all grouped consumers must use
  `ProjectGroupContext.groups`.
- Participant IDs must be unique across the whole project. Duplicate IDs across
  files or groups, including case-only manifest duplicates, hard-block
  processing. Ambiguous group aliases hard-block project loading.
- New participant/group/raw-file assignments require review before they are
  saved. Canceling review must not mutate `project.json`.
- Missing registered group folders and missing participant `raw_file` paths
  hard-block processing before or after group lock. Files selected outside a
  registered raw root, registered files that are not direct `.bdf` children of
  their assigned root, and known participants discovered in a different group
  also hard-block processing.
- The processing ledger computes expected condition/group workbook paths before
  work starts. The active process runner passes a per-source-file group folder
  to post-processing, which writes the condition-first/group-second layout.
- Condition output names retain their established numeric-prefix stripping and
  separator replacement. GUI draft validation, processing/expected-plan creation,
  direct workers, and standard condition export reject labels that share the same
  normalized output name, compared ignoring case on both Windows and Linux,
  before processing or replacing any results. Valid output names and formats are
  unchanged; advanced recipe naming retains its separate export contract.
- QC-20's versioned expected-plan record builds the complete
  recording-by-condition matrix from the processing plan before numerical
  result accounting. It keys recordings by canonical recording ID when one
  exists, preserves participant/group/session/source metadata, and binds exact
  QC-19 occurrence spans to the project frequency-protocol, marker-evidence,
  raw-file, processing, and BioSemi64 geometry fingerprints. A current run file
  without a fully reviewed marker plan is rejected. Explicit current
  recording/condition exclusions instead store scoped no-output decisions and
  do not require a workbook for that scope. Reprocess-all and single-file
  reprocessing extend the reviewed plan set for any previously skipped files
  before output cleanup. A skipped legacy cell stays
  `legacy_unknown`; existing workbook presence or the old `partial` warning
  cannot promote it to a verified final outcome.
- In an incremental batch, QC-20 can carry a recording's previously reconciled
  occurrence plan and the SHA-256 of each original export receipt. Reconciliation
  verifies the original anchor and companions and preserves the producing run
  ID. A new recording requires its own reviewed plan and export receipts.
  Registration, frequency-domain QC, harmonic selection and source aggregation
  evaluate the resulting full cohort.
- Completed entries can store a settings fingerprint for that recording and
  digests of the preflight decisions supplied for it. Changes to its filters,
  montage, marker decisions, exclusions or channel choices invalidate reuse.
  An older entry can recover this evidence from the project-local condition
  interpolation run snapshot when the complete original processing fingerprint
  reproduces and the original QC-20 outcomes validate. Reprocessing supplies
  fresh evidence when those checks fail.
- For a later condition repair on a retained recording, the new run snapshot
  restores its original reviewed event spans and channel decisions only when
  their stored digests match. If they cannot be verified, that recording needs
  fresh review before its conditions can be repaired.
- Missing per-file group routing and output-directory creation errors hard-fail;
  the exporter does not redirect a workbook to a parent folder.
- The first current-run grouped workbook sets `groups_locked`,
  `groups_locked_at`, and a group-definition fingerprint. This includes a
  partial-condition result or completed participant before cancellation.
  Project creation and participant review alone do not lock the layout. Later
  direct model or manifest changes to locked group definitions hard-fail.

For v2.2, batch discovery enumerates explicit recording sources instead of the
common group roots. The same participant is expected across different
sessions, but more than one BDF for one participant/session, reuse of a
recording ID, or group drift across visits blocks before BDF loading. The
processing ledger and expected-output planner key by recording ID, and the
group/session/source/recording fingerprint locks with the first repeated
output. Participant-wide, recording-wide, participant-condition, and
recording-condition exclusions remain distinct. Per-recording removed-
electrode choices override the participant-level compatibility fallback.

Opening a locked repeated-session project uses the canonical saved recording
paths that still exist, without scanning source folders for new membership.
Unequal visit counts, extra unregistered BDFs and unavailable raw files do not
prevent inspection of existing processed data. Raw preparation errors are
logged as non-blocking notices and are not reported as empty source folders.
Batch processing still performs strict source discovery and registration checks;
opening a project does not register additions, unlock assignments or waive
analysis provenance, QC release or method-specific eligibility requirements.

Starting processing on a locked project stages new BDFs through
`prepare_raw_registration_review` and asks for explicit confirmation before
registration. Configured raw roots supply the canonical group and, for v2.2,
session/source identity. Missing individual visits remain allowed. Duplicate
visits, conflicting filenames, changed existing assignments and missing
registered inputs still block processing. Single-file mode proposes only the
selected addition, while repeated-session source validation covers all sources.

`Project.append_registered_inputs` is the narrow append-only exception to the
registry lock. It revalidates the reviewed manifest revision, preserves existing
registry entries and the lock timestamp, and atomically publishes additions,
the updated recording fingerprint and downstream invalidation together.
Cancel, stale confirmation or failed persistence does not add files. Ordinary
saves reject an older registration fingerprint instead of overwriting a newer
registry. Raw files and existing outputs are untouched by this operation.
The processing-owned pending-registration receipt requires current expected-plan
and outcome accounting for the additions before downstream release can resume;
see [Post-Processing Export Contract](post-processing-export-contract.md).

The shared read-only group/participant context is now available from
`Main_App.projects`. `Main_App.projects.dataset_index` is the single
GUI-neutral owner for processed-workbook discovery, condition and participant
identity, canonical group IDs/labels, duplicate selection, and discovery
diagnostics. It accepts the project root, configured Excel root, condition
folder, or group folder without creating directories. Exact manifest
participant IDs take precedence over legacy filename matching; canonical
grouped copies take precedence over stale flat copies.

Full index scans skip descendants of `.FIF Files` and `LORETA Results`
(case-insensitive) before reading their contents. Errors confined to those
subtrees are outside the scan. An explicitly selected file or scan root keeps
its normal eligibility, and the public `list_result_files` listing stays unfiltered
by folder name.

After discovery and duplicate resolution, `projects.dataset_selection` restricts
recordings and their metadata to the matched Studio roster, then partitions
workbooks by saved QC decisions. Matching exclusions retain participant-condition,
whole-recording and recording-condition precedence in that order.

For managed project scans, the shared index applies
`manual_excluded_participant_conditions` only after canonical participant/group
identity and duplicate priority are resolved. Active `workbooks`, condition
partitions, and selection helpers omit those records, while
`excluded_workbooks` and `excluded_participant_condition` diagnostics preserve
the resolved paths for review. Unmanaged scans do not apply manifest
exclusions.

Group membership always comes from the normalized participant metadata in
`project.json`. A generated group folder is retained on `WorkbookRecord` only
to validate routing and report mismatches; it must never assign or override a
group. Downstream tools may retain thin compatibility adapters for established
return shapes, but they must query `load_project_dataset_index(...)` rather
than implement manifest-group normalization, participant-ID parsing, or
workbook/group discovery themselves. See
`docs/agent/exec-plans/active/multi-group-project-foundation.md`.

Rules:

- Preserve existing output formats, filenames, sheet names, and folder layout unless explicitly asked to change them.
- Active callers should import project model/settings/manager helpers through
  `Main_App.projects`.
- Use `tmp_path` in tests instead of hard-coded local paths.
- Handle `QFileDialog` Cancel without exceptions or stale UI state.
- Treat repeated operations and existing output files as normal user behavior.
- File-selection dialogs must use PySide6 `QFileDialog`. Single-file mode
  accepts `.bdf`, `.vhdr`, and `.bvrh` recording entrypoints inside the active
  project's registered raw source:
  the input folder for single-group projects, or a registered group raw folder
  for multi-group projects. It updates `data_paths`, `_selected_bdf`, the input
  line edit, logs, and Start enabled state without changing project paths.
- Loading a multi-group project must not silently recreate missing registered
  raw folders; missing registered raw folders hard-block processing regardless
  of lock state.
- Confirmed `Reprocess All` clears generated workbook/native `.fpvs` anchors
  and managed numerical companions under the managed Excel output root, plus
  the explicitly enumerated downstream output folders and processed-data QC
  reports in `processing_ledger.py`. It preserves source recordings, settings,
  logs, preflight review metadata, and unrelated files in the Excel root.
  Incremental stale reruns remove only the selected participant's expected
  anchors/companions and ledger-recorded source derivatives.
- User-facing warnings/errors must use PySide6-safe message helpers, not Tk dialogs. Worker/background callers should log rather than block on a GUI popup.

Focused local verification:

```console
python .agents/scripts/verify.py --scope project-io --tier focused
```

The driver includes the project-path audit and safe project I/O contracts. File
dialog pytest-qt coverage is CI-only by default; document a visible/manual smoke
path when dialog behavior changes. Run the skill-local audit directly only as
an initial diagnostic before manually searching for hard-coded paths.


## Project-open and Settings failure boundaries

`Project.load` rejects unreadable JSON, invalid UTF-8, and non-object manifests
before creating default input/result directories. A missing manifest still
supports explicit new-project creation; valid legacy/default manifests retain
their existing normalization. Metadata scanning marks invalid documents, and
both picker and recent-project open paths report the manifest error without
replacing the current project or refreshing its cached GUI pages.
A valid project's activation is separate from app-level preference persistence:
failed data-folder mirror or recent-project writes report a preference warning
while completing that project's condition widgets and ready notification. Live
paths remain aligned with the opened Project; persistence failures cannot leave
a new project paired with the previous project's condition controls.

The existing project picker retains its dialog and row order. Rows own their
`ProjectMetadata` identity; duplicate titles gain folder suffixes and every row
has a full-root tooltip. Manual New validates one canonical Windows folder
component and resolved containment directly inside the configured Projects Root
before source selection or writes. Valid names keep their existing layout.

Settings validates the current protocol before prompting and compares the live
and on-disk trigger configuration again under the manifest lock. An invalid
document, missing previously saved manifest or stale draft stops publication
and leaves the edit available to retry. A first save into a new project also
checks that its manifest destination is still empty. The project commit
restores the live Project on a failed write. The dialog updates its
preprocessing cache only after that write succeeds. Home and Settings preserve
the original event assignments and protocol document on first conversion to
source trigger maps, including historical integer codes stored as text.
Preferences commit independently after the project. A
preference failure restores the local configuration and reports the partial
save. A requested harmonic rebuild remains stale until a successful rebuild.
[Project commit](../../../src/Main_App/projects/settings_commit.py) ·
[Application preferences](../../../src/Main_App/settings/editor_preferences.py)
Condition input and backend planning validate the same sanitized output folder
through `projects.grouping.validate_group_folder_name`; valid names and marker
IDs retain their existing output naming and scientific behavior.

Visible smoke with disposable projects: select each of two projects sharing a
title, cancel the picker, reject an invalid/traversing New name, open a truncated
or non-object manifest while another project is active, and verify the previous
workspace remains intact. Inject a project-save failure, verify the draft stays
editable and processing settings retain their saved values, then retry normally.
Inject a preference write failure during a valid project open; verify the new
project's label, conditions, paths, and ready notification all agree, with a
preference warning instead of a failed-open message or uncaught exception.
Enter a reserved or empty sanitized condition name and verify inline feedback
and disabled Start; correct it and verify the normal path. Registered Qt tests
cover these transitions; local execution requires approved visible Qt.
