# LORETA Visualizer Architecture

This page is the tool-local architecture contract for agents working in
`src/Tools/LORETA_Visualizer/`.

Legacy amplitude-workbook adapters use the shared spectral sheet readers,
which resolve a workbook's declared, validated NumPy companion or retain
legacy Excel-only reads. This storage compatibility does not add a fallback
to the current signed-FIF source-PSD producers or change any source estimator.
The retained compact BCA/FFT-amplitude topography adapter also reads declared
condition companions, including `.fpvs` anchors, through shared selected-column
I/O. Its exact harmonic columns, electrode order, and finite-value checks remain
unchanged; Stats-ready and participant-list reports remain Excel inputs.

Future hardware and FPVS Studio integration are defined in the
[shared roadmap](../../../docs/agent/architecture/hardware-pipeline-studio-roadmap.md).
This architecture describes the implemented Visualizer and isolated source
producers, not universal montage or Studio support. Their current
fsaverage/BioSemi64 model assumptions and repeated-recording restrictions
remain enforced until a separately scoped, versioned extension is qualified.
Changing a processing profile cannot silently authorize a different forward
model, inverse estimator, or cohort aggregation policy.

## Purpose

The LORETA Visualizer is an embedded PySide6 tool for interactive 3D display of
an anatomical brain mesh plus prepared source-activation payloads. It supports
both transparent overlay views for volume/deep payloads and opaque cortical
paint views for the current L2-MNE cortical-surface method, including the
default publication-style split-hemisphere layout.
The Hauk-style L2-MNE route is strictly cortical: its candidate sources and
display values live on the cortical sheet. The independent eLORETA route is an
FPVS Toolbox volumetric extension and must retain its volume-grid locations
even when they do not lie inside the cerebral pial meshes.
It is a new source-localization visualization branch. It is not a revival,
refactor, or design continuation of the removed `Tools.SourceLocalization`
implementation.

The renderer's responsibilities are:

- real-time orbit, zoom, reset, and opacity controls where opacity is relevant;
- driver-tolerant transparent mesh rendering using plain alpha blending rather
  than VTK depth peeling;
- independent left/right hemisphere rotation in publication-style cortical
  display mode;
- an external fsaverage-derived anatomical mesh when available;
- a synthetic fallback mesh when fsaverage is unavailable;
- synthetic scalar source maps for tests/developer rendering validation;
- a payload contract that current and future source-localization producers feed
  without changing renderer internals.

`graphics_support.py` checks that Qt can create a valid desktop OpenGL 3.2+
context before entering VTK. Failed creation, an older negotiated version, or
OpenGL ES returns through the existing renderer-unavailable banner; no source
worker starts. This preflight rejects unsupported contexts but does not certify
every graphics driver. The requirement follows
[VTK's OpenGL backend documentation](https://docs.vtk.org/en/latest/advanced/runtime_settings.html#opengl)
and uses [Qt's actual context format](https://doc.qt.io/qt-6/qopenglcontext.html#create),
which may differ from the requested version. CI checks the failure path without
entering VTK and separately opens the real renderer on native Windows with a
recorded software OpenGL driver. Manual smoke: with unsupported graphics, opening
LORETA must show the actionable error and leave the application usable; with
supported graphics, open the 3D view, rotate, close, and reopen it.

The source-ready beta L2-MNE cortical-surface producer was the first implemented
method. Current L2-MNE cortical and eLORETA volume producers emit the same
prepared payload/manifest format; additional qualified methods should preserve
that boundary.

The retained amplitude-workbook export path introduced in Phase 6C uses real
project condition topographies, an external MNE/fsaverage BioSemi64 template
EEG forward model, and the existing prepared payload/manifest bridge so real
project data can be viewed without changing renderer internals.

Current amplitude-derived project source-map readers consume the shared
`Main_App.projects.dataset_index` records for both flat condition workbook
folders and condition/group workbook subfolders. Canonical participant and
group identity comes only from project metadata through that index. Those
legacy/exploratory routes require the Stats-ready workbook and, for z-scores,
`FullFFT Amplitude (uV)` target and neighboring-bin columns; true multi-group
projects are partitioned before source-input aggregation. In a managed project,
both amplitude-workbook adapters validate the processing-owned Stats-ready
artifact-freshness record before reading its selected harmonic list. A stale,
missing, or fingerprint-mismatched workbook is not a usable GUI prerequisite.

The normal Hauk-informed source-PSD routes instead read the processing-time
harmonic selection and durable, signed time-domain derivatives written while
condition epochs are resident. One rebuild generates both L2-MNE cortical and
eLORETA volume outputs. Frequency QC/harmonic selection and Stats-ready export
are sibling downstream consumers: a Stats workbook failure does not by itself
invalidate otherwise complete source-PSD inputs. Existing valid signed
FIF/JSON derivatives can therefore be reused to rebuild source maps after an
orientation-method update; sensor preprocessing need not be repeated solely to
regenerate the maps. The canonical L2-MNE and eLORETA Hauk source-PSD output
directories are selection-dependent artifacts. A changed accepted list marks
both stale. On-demand generation in LORETA rebuilds them from the durable
time-domain derivatives and archives any preceding directory during replacement.

Project-source orchestration is currently participant-keyed and is therefore
not valid for a project with multiple recording IDs per participant. The Main
App post-processing worker detects repeated-session mode through the canonical
`Main_App.projects.project_recording_context` API and skips the participant-keyed
Stats-ready workbook. LORETA independently checks project-source eligibility.
The recording-aware source-ready derivatives remain durable inputs for a
future recording-aware producer.
The direct compact-workbook adapter enforces this same boundary before reading
Stats-ready or metric workbooks. It checks the canonical dataset-index recording
mode and distinct recording IDs per participant before exclusions can hide
extra visits; a direct caller cannot enable repeated-source aggregation by
excluding one visit.

The default L2 method, `l2_mne_hauk_source_psd_cortical_normal_v1`, selects the
cortical surface-normal component with MNE source PSD `pick_ori="normal"`. The
GUI can instead request historical `l2_mne_hauk_source_psd_v1` when a user
needs to reproduce older pooled-orientation maps. Method IDs, provenance, and
caches remain distinct. Cortical-normal output is an explicit Toolbox adaptation;
Hauk's public 2025 source-PSD call uses MNE's default pooled orientation.

The current eLORETA volume method,
`eloreta_volume_hauk_source_psd_vector_norm_v1`, shares the L2 route's signed
FIF inputs, condition-specific cohorts, selected harmonics, exact frequency-bin plan,
and neighboring-bin z-score algorithm. It nevertheless forms complex
periodic-Hann coefficients at the exact required bins, applies an independent
MNE eLORETA inverse with `pick_ori="vector"` in fsaverage volume source space,
and reduces the resulting three-component coefficient as
`sqrt(sum(abs(Cxyz)^2))` at each source and frequency. It computes separate
participant source-amplitude and z-score arrays; L2-MNE arrays and cortical
masks are never reused as eLORETA values. The old
`eloreta_volume_hauk_source_psd_v1` identity remains readable as a historical,
orientation-basis-dependent result. Both current methods refuse FullFFT
workbooks as fallback source inputs.

## Non-Goals

Outside the dedicated `source_producers/` subpackage, this directory must not
own:

- LORETA, sLORETA, eLORETA, beamformer, MNE inverse, or other source-estimation
  calculations;
- FPVS frequency-domain statistics, harmonic selection, or condition effects;
- preprocessing, BDF loading, Stats methods, project manifests, diagnostics, or
  project-output discovery;
- retired `Tools.SourceLocalization`, `src/quarantine/**`,
  `src/Main_App/Legacy_App/**`, or `src/Main_App/PySide6_App/**` behavior;
- bundled fsaverage or MRI template data in source, docs, quarantine, or
  package data. Automatic fsaverage fetches use the untracked FPVS Toolbox
  root cache instead.

## Ownership

Tool implementation lives inside `src/Tools/LORETA_Visualizer/`.
The root package resolves its public `LoretaVisualizerWindow` export lazily,
so importing source producers or their shared planning/cache owners does not
import the Qt window.

Allowed outside this directory are the narrow shell integrations described by
this contract: Main App navigation, page and icon wiring, project-page cleanup,
focused tests, and documentation. Update the matching active execution plan when
one exists.

## Data Flow

The [amplitude/comparison plan](../../../docs/agent/exec-plans/active/loreta-amplitude-comparison.md)
extends prepared outputs with signed baseline-corrected source amplitude and
on-demand descriptive A/B/A−B comparisons. Producers own participant arithmetic,
pairing and common valid support; GUI workers adapt their prepared mappings.
Renderers consume explicit signed-display metadata with zero-centered diverging
scales. Existing inverse/Z calculations and cache identity remain unchanged.

### Scientific integrity and publication

`source_producers/project_source_publication.py` owns per-method staged output,
directory swap/rollback and the versioned `source_build_receipt.json`. Both
current project exporters use it, including manual and pipeline calls. The
pipeline must not pre-delete these source directories or independently mark them
current. A receipt binds method/options, input/cohort and batch identity to hashes
of the complete payload/report bundle. Current discovery verifies selection
freshness and input/output integrity in a GUI worker; explicit historical imports
remain readable but do not establish current provenance. Partial rebuilds load
only their successful methods; old failed siblings are preserved on disk.

The processing worker verifies each participant manifest once per publication
check, comparing every condition's declared checksum. Each method still checks
its own inputs before publishing. When both source methods run together on
native results, the second can reuse the first method's validated QC release
after rechecking the project, processing ledger, current review decisions,
raw registration and the bytes of every released result and companion.
Publication of the first method can update the derived artifact registry
between those checks. A changed dependency or an unsupported layout takes
the ordinary validation path. This reuse ends when the two methods finish.

`source_producers/source_validity.py` owns `complete_valid_source_support_v1`.
Undefined participant source Z is NaN in memory and JSON null on disk, with
explicit `source_validity` indices/counts. Summaries and statistics use the
intersection of valid locations across the condition's fixed participant cohort;
empty support fails. Original geometry/indexing remains intact and invalid
locations break adjacency. `source_validity_contract.py` validates this prepared
metadata without calculating statistics. Import, color limits, cortical paint,
volume interpolation, MRI inspection and exports preserve missingness even when
the statistical mask is disabled. Historical finite payloads remain readable.

`source_producers/inference_qualification.py` marks current masks exploratory:
full spectral-null centering/sign symmetry and population error control remain
unqualified. Saved adaptive-selection provenance must survive unchanged.
Correction covers one method/group/condition only; mean-t masks shared with
median/trimmed-mean displays are not tests of those summaries or condition
contrasts. Synthetic diagnostic results cannot automatically promote qualification.

The native numerical reference, spectral diagnostic and model recovery tools
live in `source_producers/native_spectral_reference.py`,
`source_spectral_diagnostics.py` and `source_recovery_benchmark.py`. They require
no real project data; fsaverage diagnostics use installed cache only. Rank facts
from already-loaded signed derivatives are cached and reported separately from
inverse covariance rank, without claiming covariance suitability. The existing
descriptive laterality rows additionally retain mask-independent mean-absolute-Z
ROI columns on common support; they are not a new hemisphere significance test.
See [validation and rerun commands](../../../docs/agent/quality/loreta-validation.md)
and the [resumable execution plan](../../../docs/agent/exec-plans/active/loreta-scientific-integrity.md).

The renderer consumes display-ready objects. Calculation outputs must be
prepared and validated before they reach `renderer.py`.

```text
Swappable source calculation producer
L2-MNE cortical surface or eLORETA volume
        |
        | prepared payload JSON / manifest JSON
        v
prepared_payload_validator.py
        |
        | validated coordinates, scalar values, source metadata
        v
Tool-local bridge helpers
source_payloads.py + transforms.py + scalar_fields.py + cortical_paint.py + volume_overlay.py + volume_slices.py
        |
        | SourcePayload in renderer display space
        v
renderer.py
        |
        | PyVista actors and camera controls
        v
Embedded 3D viewport
```

The anatomical side follows a parallel path:

```text
FPVS Toolbox root-local fsaverage cache, allowed configured subjects-dir, or synthetic fallback
        |
        v
fsaverage_mesh.py / synthetic_brain.py
        |
        | BrainMesh + MeshDisplayTransform
        v
renderer.py
```

Demo conditions are local validation data only:

```text
conditions.py + dummy_activation.py
        |
        | synthetic SourcePayload values
        v
renderer.py
```

## Source Producer Boundary

Real source-localization methods should be implemented as calculation
producers, separate from display code. A producer owns method assumptions,
forward/inverse model construction, montage assumptions, FPVS harmonic handling,
condition aggregation, and scalar source metrics. Its output is a prepared
payload JSON file or a prepared manifest plus payload files.

Producer code may use scientific libraries such as MNE, but it must not import
or call `gui.py`, `renderer.py`, `fsaverage_mesh.py`,
`prepared_payload_importer.py`, `source_payloads.py`, `transforms.py`, or
`scalar_fields.py`. The importer and bridge helpers remain the display-side
translation layer.

Phase 6A added the first method as a beta L2-MNE cortical-surface producer:

- target BioSemi ActiveTwo 64-channel / 10-10 montage assumptions first;
- target group-level condition maps first, with individual maps later;
- consume the accepted processing-time oddball harmonic list exactly;
- emit fsaverage-aligned cortical surface payloads with method metadata such as
  `l2_mne_cortical_surface_beta`;
- document that this method is cortical-surface source estimation and does not
  claim hippocampal or other deep localization.

LORETA/eLORETA volume methods are sibling producers that emit
`volume_points`, `volume_mesh`, or ROI mesh payloads. They should not require
renderer, importer, or bridge-helper rewrites.

The original amplitude-workbook beta eLORETA volume path follows that
sibling-producer rule. It adds
`source_space_statistics.py` for method-neutral source-space cluster
permutation helpers, `eloreta_volume.py` for participant-first eLORETA volume
payloads, and `project_eloreta_volume_export.py` for project-local export under
`6 - Source Localization/eLORETA Volume Beta/`. This path remains importable as
legacy/exploratory and is not a fallback for current source-PSD generation.
Volume masks are recomputed with volume adjacency and stored as
`cluster_mask_source_indices` rather than surface vertex indices.

The renderer displays prepared eLORETA `volume_points` through a smoothed,
display-space grid/contour overlay in 3D volume mode. This smoothing is for
visualization only: it is applied after source-mask/exploratory filtering and
does not modify saved source values, source-space statistics, or payload
metadata. The default anatomical backdrop is the detailed fsaverage pial
surface; Source Map Options > Display can select the smooth whole-brain shell.
This session-only choice is shared by comparison panes and swaps only the
backdrop actor, retaining the source overlay and user camera. Missing shell
anatomy falls back to pial. Both anatomical actors are context only. They never
filter prepared volume points, change the values used for the
color scale, or define the valid volume source domain. Display interpolation
may be constrained to the prepared source support, but anatomical context
meshes never act as source or interpolation masks. The contour does not
represent anatomy, newly tested source locations, or additional inferential
cluster extent.
The GUI also exposes an orthogonal MRI slice display for eLORETA volume
payloads as the preferred view for anatomical localization. That view uses the
same prepared payload values and display
filtering, maps display points back into the fsaverage MRI voxel frame, chooses
a shared slice triplet from the loaded condition set for the selected
method/summary/mask state, and interpolates values onto axial, coronal, and
sagittal slices for visualization and publication figure export only.

Phase 6C adds `project_l2_mne_export.py` as calculation-side orchestration. It
is allowed to read shared indexed project workbooks through `project_inputs.py`, use
MNE to build an fsaverage/BioSemi64 template forward model, and write generated
payload/manifest JSON under the active project root. It must not update
`project.json`, change Stats outputs, modify preprocessing data, or teach the
renderer how L2-MNE works.

Phase 6D adds `l2_mne_hauk_zscore.py`,
`project_fullfft_inputs.py`, and
`project_l2_mne_hauk_zscore_export.py` as a separate Hauk-style
source-space z-score path. It reads raw project `FullFFT Amplitude (uV)` target
and neighboring frequency-bin topographies, sums selected harmonics in sensor
space, estimates target/noise source amplitudes through the same inverse model,
and writes `source_value_unit: z-score` payloads. It must not derive z-scores
from already summed BCA values or compact selected-harmonic summaries.

The Hauk source-PSD feature adds `project_time_domain_inputs.py`,
`hauk_source_psd.py`, `project_l2_mne_hauk_source_psd_export.py`, and
`project_eloreta_volume_hauk_source_psd_export.py` as versioned sibling paths.
The GUI-neutral `project_source_psd_inputs.py` owns their shared ledger/cohort
planning, sample-count reconciliation, saved-harmonic resolution, and cohort
provenance. Both producers consume that owner directly; historical public
planning imports from the L2 exporter remain compatibility reexports.
`source_psd_summary.py` groups each producer's completed participant maps in
ledger order and builds the input records for the validation report.
`source_cluster_metadata.py` serializes completed mask results for both
producers, retaining the distinct surface vertex and volume source fields.
Main App processing publishes one signed,
repetition-averaged EEG Raw FIF per participant/condition plus provenance and a
participant commit manifest. Project orchestration derives one explicit
available-case cohort for each group-condition cell, and the read-only adapter
strictly validates every retained participant/condition input. For an incremental
cohort, an older signed derivative also requires the processing ledger's
per-recording manifest pin and reconciled original condition receipt. The input
set records the current cohort and each derivative records its original release.
Source release checks compare participant identities and group assignments
independently of registration order. The reducer uses the existing ledger
order. Checks before publication and under the project lock still require the
same ordered groups, condition availability and QC choices.
Before either
inverse runs, the adapter selects the exact sample count `N` supported by a
unique modal number of participants. Nonmodal participant-condition derivatives are recorded as
condition-specific omissions with their actual and canonical `N`, duration,
and frequency resolution. This keeps all retained participant z-scores on one
FFT resolution and neighboring-noise-bin contract without shortening the
project to an anomalously brief record. A tied modal distribution fails
actionably rather than choosing a scientific contract arbitrarily. Each producer
applies its own EEG-only fsaverage BioSemi64 inverse. Default L2-MNE calls MNE source PSD with
the cortical-normal orientation before amplitude/harmonic aggregation; current
eLORETA applies its inverse to complex exact-bin Hann coefficients and performs
rotation-invariant vector pooling afterward. Each sends its own participant
source z-score arrays through the relevant aggregation, cluster, and
prepared-payload stages. The L2-MNE cortical path additionally retains surface
ROI/lateralization output; the eLORETA volume path does not fabricate cortical
lateralization rows.
When a project has multiple canonical participant groups, the exporter creates
separate group-by-condition aggregation and cluster inputs. Group identity is
preserved in prepared condition metadata; experimental groups are not pooled
silently. A group-condition cell with no retained participants is omitted. A
one-participant cell remains available as a descriptive map and records an
insufficient-participants cluster-mask status.

### Source-PSD cache order and model lifetime

Every rebuild still validates committed manifests, derivative content checksums,
sidecars, FIF headers, reference/channel contracts, and cohort/sample-count
eligibility before using participant results. Each producer checks the compact
participant cache using a validated record before preloading its EEG. Only a
miss opens a preloaded Raw, scans its samples for finite values, and computes
sources; that Raw closes even if computation fails. A warm result therefore
avoids EEG allocation while remaining tied to exactly the bytes whose finite
samples were accepted when the result was computed.

The two native Hauk producers first check the current v2 participant cache.
When a cohort changes, a freshly computed cell can also be found through
`.fpvs_processing/source_psd_cache/native_cells_v1`. Its receipt binds the
original signed FIF, channel order, grid, method and complete inverse to the
six stored numerical vectors and measured rank. The computing process
identifies its library binaries, thread counts, CPU features, implementations
and versions. Fixed input files shared with the coordinator are hashed once
per file generation. A worker-only numerical library is hashed in that worker.
An OpenMP library with no reported version requires its actual binary and
thread count.

An admitted cell is written under the current v2 key. The producer uses the
current participant list, condition availability, QC eligibility and accepted
harmonics to regenerate every public summary and source-build receipt. An
older entry without a native-cell receipt remains eligible for its original
v2 key. Changed scientific inputs, missing implementation evidence (including
a package without readable implementation files), an invalid receipt or an
injected numerical callable use the existing computation path.

`source_model_cache.py` reuses native inverse resources only in the current
process, with an LRU bound of two models. L2 and eLORETA use separate method
identities. The signature includes numerical preparation parameters (including
eLORETA regularization and iterative settings), sampling rate, ordered channel
and actual montage/projector/reference metadata, and MNE/NumPy/SciPy versions.
Every lookup rehashes fixed template inputs: BEM and transform plus the L2
hemispheres' white/sphere surfaces, or the volume model's T1 MRI. That signature
also enters participant result keys, preventing old scientific results from
surviving a dependency, geometry, or template change. Surface orientation modes
share compatible inverse preparation but retain distinct participant method keys.

The in-process model cache keeps a private deep copy of native resources and
supplies independent mutable resources to callers before estimator
closures are created. This trades memory for avoiding repeated forward/inverse
solves; retained native resources are bounded to two entries, in addition to
caller-owned working copies. Worker identity streams the native structure and
ordered numerical buffers into a digest. The on-disk participant cache stores
results, rank and receipts. A new process or cache eviction rebuilds the model.
Warm runs still hash templates/derivatives, validate headers, copy native
resources, and regenerate output summaries; they do not promise zero I/O.
Synthetic tests exercise preparation call counts, eviction, mutation isolation,
cache invalidation, and identical cold/warm participant values without reading
or downloading real fsaverage templates. Full real-template timing and native
solver validation remain a separate manual check.

This method is deliberately Toolbox-specific where appropriate: project-selected
significant oddball harmonics remain authoritative, exact FPVS bins are
required, and neighboring noise uses offsets `-10..-2` and `+2..+10` before
one global minimum/maximum removal and population-SD (`ddof=0`) z scoring. The
method metadata must identify that nine-candidate-bins-per-side rule as an
intentional Toolbox adaptation, not an exact reproduction claim.

The methodological precedents are Hauk et al. (2021), *Face-selective responses
in combined EEG/MEG recordings with fast periodic visual stimulation (FPVS)*
([DOI](https://doi.org/10.1016/j.neuroimage.2021.118460)), and the public
[2025 `FPVS_WORDS` implementation](https://github.com/olafhauk/FPVS_WORDS/tree/f9628b088f181e2b5afeabba9fc167d42140b5a3).
Its executable `FPVSWORDS_PSD_compute.py` supports signed averaging, source PSD,
amplitude-window summation and Z scoring; its imported configuration is absent.
The default cortical-normal output and vector-norm eLORETA path are Toolbox
adaptations. Hauk's executable call leaves MNE's pooled orientation default.
Do not claim that either EEG-only template
implementation exactly reproduces their combined EEG/MEG or individual-anatomy
pipeline.

The supported source models are EEG-only `fsaverage` with Toolbox BioSemi64
geometry. MEG, individual MRI/coregistration, and mixed-modality fusion are
explicit non-goals. The L2-MNE inverse remains MNE-native with `method="MNE"`,
`loose=0.2`, `depth=None`, `fixed=False`, `lambda2=1/9`, and no dSPM,
sLORETA, or eLORETA normalization. The independent volume inverse uses
`method="eLORETA"`, a 10 mm fsaverage volume grid, `loose=1.0`, `depth=None`,
`fixed=False`, and `lambda2=1/9`. Both use MNE's ad-hoc diagonal EEG noise
covariance because the Toolbox workflow does not require a separate
resting/noise acquisition. These EEG/template choices are documented
departures from the reference pipeline's recorded resting covariance,
individual anatomy, and combined EEG/MEG analysis.

Source orientation is producer-owned and versioned. Source Map Options may pass
the default cortical-normal or historical pooled-orientation choice into the
next L2 rebuild, but the visualizer's Method and Display selectors only select
already-prepared results and rendering styles. They never recompute, reinterpret,
or change source orientation. Current eLORETA always uses vector-norm pooling;
it is not a display option.

Phase 6E adds documentation and GUI source-map options around those producer
paths. Project source-map generation excludes participants listed in
`Flagged Participants.xlsx` by default. The GUI may pass an
`include_flagged_subjects` opt-in choice into project rebuild workers and log
compact rebuild summaries, but source-estimation math still belongs only to
`source_producers/`.

## File Responsibilities

- `gui.py`: embedded page, controls, status text, fsaverage worker wiring, and
  user-triggered renderer updates. Source-map rebuild/import controls live in
  the Source Map Options modal. Figure export actions live behind the compact
  Export Figures modal so future display-specific exports can be added without
  crowding the side panel. The method selector groups loaded manifests by
  source method, keeps condition/summary selection method-local, and restricts
  Hauk-style L2-MNE payloads to cortical surface displays and non-cortical
  volume payloads to 3D volume overlay and MRI-slice displays. Workbook release
  signals a cached page to revalidate its managed source maps the next time
  it is shown. A project switch requests cancellation and retires the old page
  after its workers finish.
- `manifest_selection.py` groups prepared entries by method, condition and
  summary. Shared scales and MRI plane references select exact summaries.
  The condition selector can still offer another available summary when a
  user opens a condition that lacks their previous selection.
- `source_display.py` applies display masks and builds the volume point
  reference used by both MRI preview and export. A direct export from the 3D
  overlay uses the same default planes as a fresh MRI preview. Manually chosen
  planes persist for the same reference.
- `source_build_result.py` interprets historical and current producer results,
  counts unique participant omissions across methods, and reports completed
  manifests and partial failures to the page.
- `source_build_progress.py`: in-view build stages, animated participant-condition
  counts, and cancellation. It follows the desktop motion preference.
- `comparison_selection.py`: metric/operand selection, raw manifest identities
  and bundle freshness for producer-prepared descriptive comparisons. GUI workers
  adapt A/B/A−B mappings; matched-cohort summaries stay in `source_producers`.
- `group_comparison.py`: legacy GUI-neutral matching of prepared group maps by explicit
  canonical condition/group metadata, exact summary and numerical method/metric/
  source-space signature. It performs no I/O, aggregation or statistics. The GUI
  loads candidates in a worker, constrains project groups through the public
  project group context, rejects stale results and creates the second 3D pane
  only when a compatible pair exists. Both panes share scale and controls;
  saved masks retain their individual within-group interpretation.
- `camera_link.py`: event-driven, bidirectional camera copying for two renderer
  widgets, with coalesced peer redraws and explicit observer/timer cleanup.
  Cameras unlink before a comparison pane closes. No idle polling is added.
- `renderer.py`: PyVista/VTK scene adapter. It displays base meshes,
  prepared source payloads, opacity where relevant, scalar ranges, cortical
  paint actors, split-hemisphere publication actors, optional whole-brain
  volume-context actors, and camera controls. Anatomical actors never decide
  which prepared volume points or scalar values are valid. It
  disables VTK depth peeling and relies on normal alpha blending so
  transparent brain meshes remain visible across supported Windows 11 and
  CachyOS (Arch Linux) graphics stacks. Rendering occurs on changes/interactions
  or explicitly enabled spin; there is no idle redraw timer. Split actors reuse
  topology/normals and update only rotated points or RGB arrays. Guarded FXAA
  and neutral camera key/fill lighting improve edges and shape without extra
  geometry, shadow passes or source-value changes. It must not calculate source
  estimates.
- `fsaverage_cache.py`: shared fsaverage cache path policy. Automatic fetches
  install fsaverage and keep transient ZIP archives under
  `.fpvs_cache/mne/MNE-fsaverage-data/` in the FPVS Toolbox root. `src/`,
  `docs/`, quarantine, package-data paths, temp directories, and common
  admin-protected system folders are rejected. Stale generic MNE config
  candidates under forbidden paths are ignored; explicit
  `FPVS_FSAVERAGE_SUBJECTS_DIR` overrides under those paths fail fast.
- `fsaverage_mesh.py`: fsaverage discovery/fetch/read/decimation and
  construction of the anatomical display transform. It also preserves
  display-only left/right hemisphere meshes for publication layout and may
  construct a skull-stripped whole-brain context mesh from fsaverage MRI data
  for volumetric display. The combined cortical mesh remains pial for the
  single-surface view;
  fsaverage inflated hemispheres are used only as the split-view display canvas
  when their topology matches the pial/source surface. FreeSurfer `curv` or
  `sulc` morph values may be read as split-view gray-white underlay shading.
  The prepared renderer-facing mesh is cached under the untracked root
  `.fpvs_cache/loreta_visualizer/meshes/` cache and invalidated when the
  fsaverage source files, surface choice, decimation setting, or cache schema
  changes.
  It must not calculate source estimates.
- `synthetic_brain.py`: deterministic fallback brain mesh and `BrainMesh`
  dataclass.
- `conditions.py`: synthetic demo condition metadata retained for validation.
- `dummy_activation.py`: deterministic demo-only scalar source maps retained for
  tests/developer validation, not normal live selector options.
- `prepared_source_fixture.py`: in-memory fixture shaped like the
  prepared source-map handoff used by source producers. It validates
  and adapts coordinates/scalars but does not calculate source estimates.
- `prepared_payload_importer.py`: controlled JSON importer for prepared source
  payloads and source-payload manifests. Payload files include coordinates,
  scalar values, faces, coordinate-space labels, and metadata; manifest files map
  condition labels to relative payload JSON files. This is user-selected file
  input only, not project-output discovery. Prepared JSON accepts UTF-8 with
  or without a byte-order mark. The payload cache checks file identity, size,
  modification time, and the display transform when switching conditions.
  A condition that fails to load clears the displayed map. Opening a single
  payload clears prior manifest selections and uses that payload for its
  figure label and MRI plane reference.
- `prepared_payload_validator.py`: producer-facing validation for prepared
  payload and manifest JSON. It owns format constants, schema descriptors, and
  cross-field checks. It does not render, calculate source estimates, or inspect
  project outputs.
- `cortical_paint.py`: display-only projection from a prepared L2-MNE cortical
  surface payload onto the higher-resolution pial display mesh. It may
  interpolate already-computed values for visualization, but it must not compute
  source estimates or change payload values.
- `volume_overlay.py`: display-only smoothing from prepared volume source
  points onto a regular PyVista grid for 3D contour overlays. Cerebral pial and
  anatomical context meshes must not clip the prepared points or scalar-range
  inputs. Interpolation may be bounded by prepared volume source support, but
  it must not use anatomical context as a mask, mutate saved source values or
  source-space masks, or imply statistical support between grid locations.
- `volume_slices.py`: display/export-only orthogonal MRI slice rendering for
  prepared volume point payloads and the preferred display for anatomical
  localization. It loads native `fsaverage/mri/T1.mgz` full-head anatomy, with
  skull-stripped `brain.mgz` fallback, preserving the recorded tkregister affine.
  Its shared volume-wide grayscale window and physical field of view prevent
  contrast/scale jumps across slices. Historical 0.5 mm display-cache helpers
  remain available to explicit callers; normal viewing neither reads nor
  regenerates that cache. Compact previews use three equal planes in a 2×2
  layout; wide previews and 600-dpi paired PDF/PNG exports use a row. Anatomy
  stays template-derived, never participant MRI or a source-support mask.
  Gaussian display width comes from original source support, and validity holes
  remain transparent. Slice/inspection coordinates and all-condition references
  keep their existing contracts. It must not compute inverse estimates,
  z-scores, cluster masks, or condition effects.
- `source_producers/`: swappable source-localization calculation methods that
  read explicit source-ready inputs and write validated prepared
  payload/manifest JSON. Phase 6A includes method-neutral producer result
  contracts and `l2_mne_cortical.py`, a beta L2-MNE cortical surface producer
  with a deterministic BioSemi64/10-10 source-ready fixture. Phase 6H-A(1)
  lets real project exports attach an MNE-native loose-orientation estimator
  while preserving the same payload contract.
  Phase 6B includes `project_inputs.py`, a read-only adapter that assembles
  source-ready condition topographies from shared dataset-index records for
  existing flat or condition/group project workbooks. It does not infer
  participant or group identity locally. Phase 6C includes
  `project_l2_mne_export.py`, a
  project-local beta export that combines
  those topographies with an external MNE/fsaverage BioSemi64 template forward
  model and writes prepared source-map JSON. Phase 6D includes
  `l2_mne_hauk_zscore.py`, `project_fullfft_inputs.py`, and
  `project_l2_mne_hauk_zscore_export.py`, which produce project-local
  source-space z-score payloads from FullFFT target/noise-bin data. Phase
  6H-A(2) makes that Hauk-style path participant-first by default: project
  inputs preserve participant target/noise-bin topographies, the producer
  computes participant source-space z-score maps, and the export writes group
  raw mean, median, and 20% trimmed-mean prepared payloads plus a participant
  sidecar for future individual viewing. The deprecated group-first z-score
  model is retained only as an advanced comparison fallback and is not exposed
  in the normal Source Map Options GUI. Phase 6H-A(3)
  computes participant-first source-space cluster-permutation masks and stores
  the significant source vertices in payload metadata for publication-style
  display. Phase 6H-A(4) writes a descriptive source-space lateralization
  summary from already-computed participant/group maps and producer masks.
  Phase 6H-A(5) preserves fsaverage source vertex IDs and hemisphere labels,
  reads fsaverage Desikan-Killiany `aparc` temporal labels, and writes the
  primary Hauk-style inferior/middle/superior temporal ROI lateralization rows.
  `source_validation_report.py` writes project-local JSON/Markdown summaries
  from already-generated manifest, payload, participant-sidecar, and
  lateralization files. It is a reporting helper only: it must not estimate
  sources, run statistics, inspect renderer state, or mutate project inputs.
  The legacy beta eLORETA volume producer set uses the participant-first
  FullFFT/z-score input contract. The current
  `project_eloreta_volume_hauk_source_psd_export.py` path instead consumes the
  signed source-ready FIF contract and writes independently computed
  `eloreta_volume_hauk_source_psd_vector_norm_v1` `volume_points` payloads.
  Historical signed-FIF outputs with method identity
  `eloreta_volume_hauk_source_psd_v1` remain loadable but are explicitly
  orientation-basis-dependent legacy results. Both write a participant sidecar
  and method-neutral source-index cluster-mask metadata; neither emits surface
  lateralization rows.
  Later producers may use other LORETA/eLORETA volume or mixed source-space
  models.
- `source_rois.py`: producer-side anatomical ROI helpers that map named
  fsaverage label definitions onto already-computed source spaces using stable
  source vertex IDs and hemisphere labels. It must not estimate sources, render
  payloads, or perform statistics.
- `source_lateralization.py`: producer-side descriptive summaries of
  right/left source activation from already-computed source values. It may use
  producer-provided masks, precomputed anatomical ROIs from `source_rois.py`,
  and coordinate-defined whole-hemisphere/LOT-ROT QC rows, but it must not run
  inverse estimation, perform inferential lateralization tests, or inspect
  renderer state.
- `source_validation_report.py`: producer-side project report generation from
  emitted source-output files. It writes `source_validation_report.json` and
  `source_validation_report.md` beside the Hauk z-score manifest and must not
  calculate source values, derive masks, inspect renderer actors, or discover
  unrelated project files.
- `examples/`: checked-in synthetic JSON payload and manifest fixtures that show
  the expected output shape for future source-localization producers. They are
  format examples only and are not source estimates. This directory also holds
  the shape-level JSON Schema files for external tooling.
- `source_payloads.py`: renderer-facing `SourcePayload` validation,
  finite-value filtering, metadata preservation, non-surface positive-z display
  filtering, and payload conversion to display space.
- `transforms.py`: `MeshDisplayTransform` and coordinate-space constants.
- `scalar_fields.py`: visual scalar color stops and auto/manual color-limit
  resolution.
- `scalar_range_control.py`: finite scientific-notation range entry and adaptive
  stepping, preserving tiny source amplitudes without changing payload values.

When validation code exercises a non-identity native/display transform, demo
payloads intentionally round-trip through native coordinates and
`source_payload_to_display(...)`. This exercises the same bridge that future
real source payloads should use, while keeping the values synthetic.

## Bridge Contract

The bridge helpers are the only place where calculation outputs should be
normalized for rendering.

Allowed bridge behavior:

- validate `N x 3` coordinates and one scalar value per point;
- preserve faces, labels, source model metadata, and value labels;
- reject mismatched coordinate-space labels;
- convert native anatomical/source coordinates into renderer display space;
- treat `fsaverage_surface` and `fsaverage_volume` as compatible
  FreeSurfer/fsaverage millimeter spaces for display normalization while
  preserving their distinct payload labels;
- normalize or bound values for visual color mapping;
- adapt prepared real or synthetic values into `SourcePayload`.

Disallowed bridge behavior:

- compute inverse solutions or LORETA values;
- choose source-localization methods;
- compute FFT, SNR, BCA, harmonic significance, or condition effects;
- discover or write project source-localization outputs; project orchestration
  and producers own those responsibilities;
- copy design or code from removed Source Localization/eLORETA modules.

## Source Payload Contract

Current and future source-localization producers hand this tool a prepared
payload with:

- `format`: `fpvs-loreta-source-payload-v1`;
- `label`: human-readable source-map label;
- `points`: finite `N x 3` coordinates;
- `values`: finite scalar values aligned one-to-one with `points`;
- `coordinate_space`: explicit native/display/source coordinate-space label;
- `kind`: surface points, surface mesh, volume points, volume mesh, or ROI mesh;
- `source_model`: method/model description such as `volume_grid`,
  `cortical_surface`, or a future method-specific label;
- optional VTK-style `faces` for mesh payloads;
- optional metadata that describes provenance without changing renderer logic.
  For participant-first L2-MNE z-score payloads, metadata may include
  `cluster_mask=source_space_cluster_permutation` and
  `cluster_mask_vertex_indices` so the renderer can display only
  producer-computed significant source vertices. For volume or other
  non-surface payloads, metadata may include `cluster_mask_source_indices` for
  the same display-only mask behavior without implying cortical vertices.

`source_producers.source_metrics` augments staged source-PSD bundles and retained
participant diagnostics, preserving inverse/cache identity. Bundles add `source_metric` (`z_score` or
`baseline_corrected_amplitude`). The latter is each participant's summed target
spectral amplitude minus the neighboring-bin mean, without division by noise SD.
Its units remain method/window-specific source spectral units. Full source
geometry and the existing common-valid policy are preserved. It has explicit
`source_value_polarity: signed`, no Z cutoff or inferential cluster metadata,
and symmetric diverging display/export limits; ordinary Z behavior is unchanged.

`source_producers.descriptive_comparison` prepares A/B/A−B mappings from the
bundle's retained participant arrays. Group comparisons subtract independent
cohort summaries for one condition. Within-group condition comparisons intersect
canonical participant IDs and summarize individual differences; constituent A/B
maps use the same complete pairs. Median/trimmed paired differences need not equal
the subtraction of separate medians/trimmed means. Numerical settings, harmonics,
source identities and common support must agree. Incompatible or historical
bundles lacking diagnostics require rebuilding, without inferring missing values.
Bundle receipts, content hashes and recomputed numerical signatures prevent
mixing participant data or payloads across rebuilds.
Prepared mappings record `descriptive_comparison` version 1, `groups`/`conditions`,
direction `A-B`, and `source_comparison_role` (`left`, `right`, `difference`).
All three panels omit independent cluster masks. No contrast p-value is computed.

If a future method changes from LORETA to another inverse model, the renderer
should stay unchanged. The adapter/bridge should map the method output into this
payload contract.

For the beta L2-MNE cortical-surface method, expected payloads should identify
the method in `source_model`/metadata, use a cortical surface payload kind, and
describe the source metric clearly. The eLORETA volume methods use the
same outer payload shape but a volume or ROI payload kind and method-specific
metadata.

The retained amplitude-topography beta L2-MNE producer accepts source-ready arrays: channel names,
selected harmonic topographies, cortical source coordinates/faces, and a
channel-by-source leadfield. It writes payloads and manifests after validation.
`project_inputs.py` can assemble the selected harmonic topographies from
shared indexed flat condition workbooks or condition/group workbooks, but it still
does not compute Stats harmonic selections, export preprocessing data, write
project files, or build
subject-specific MRI forward models.

The project-input adapter reads the all-condition selected harmonics from the
Stats-ready workbook, consumes canonical workbook/participant/group records
from `Main_App.projects.dataset_index`, reads compact per-participant
electrode-level sheets (`BCA (uV)` or `FFT Amplitude (uV)`), applies existing
exclusion files, records flagged participant status, partitions true
multi-group projects before aggregation, and returns `L2MNEFPVSCondition`
objects for calculation producers.

Compact-workbook assembly freezes one accepted frequency-domain QC snapshot
for its participant and workbook selection. In addition to existing whole-
participant exclusions, it omits accepted participant-condition, recording,
and recording-condition exclusions before sheet I/O. Canonical participant and
recording IDs match case-insensitively with surrounding whitespace removed;
condition names retain their exact canonical identity. Within supported
single-recording cohorts, recording exclusions match only the canonical
recording, and condition exclusions do not remove other conditions.
Diagnostics identify each scoped omission, while retained map
metadata records its omitted-workbook count and identities. A group-condition
cell with no retained inputs remains omitted with diagnostics. This changes
neither the selected harmonic list nor the legacy topography averaging method.

The project L2-MNE exporter writes generated files under
`6 - Source Localization/L2-MNE Cortical Surface Beta/` by default. The manifest
can be loaded by the GUI's prepared-manifest importer. The GUI may trigger this
export in a worker thread and then load the resulting manifest, but all inverse
model construction and source-value calculation remain in `source_producers/`.

The project Hauk-style z-score exporter writes generated files under
`6 - Source Localization/L2-MNE Hauk Z-Score Beta/` by default. It uses the
same prepared-manifest importer as every other source payload. Its displayed
values are source-space z-scores, not arbitrary L2-MNE amplitude. It reads
`FullFFT Amplitude (uV)` only and refuses BCA-only or compact-summary-only
workbooks with a user-facing prerequisite message instead of fabricating
source-space z-scores. FullFFT ingestion uses the shared selected-column XLSX
XML reader so project source-map generation streams only `Electrode` plus the
target/noise-bin columns required by the current bin plan. The group-first and
participant-first workbook adapters use the same workbook selection, bin plan,
and channel validation. Only the group-first adapter averages sensor topographies
across workbooks before source estimation. The generated
payloads preserve the signed z-score field
for QC. The default L2-MNE cortical
surface view paints those values onto an opaque split-hemisphere display using
fsaverage inflated hemispheres when available and pial split hemispheres as a
fallback. The split display uses FreeSurfer `curv` gray-white underlay shading
when available, `sulc` as a fallback, and geometry-derived shading as a final
fallback. The alternate single-surface view paints the same values onto the
combined pial mesh. For participant-first maps with producer-computed
cluster-permutation metadata, source vertices outside the significant cluster
mask are shown as shaded cortex and retained positive z-scores use the same
heatmap ramp as the transparent overlay view. Older unmasked payloads fall
back to the manual display cutoff, whose default is `z >= 1.64`. A
condition/group with fewer than two participant maps cannot support the
one-sample permutation stage; its descriptive map is still written with an
explicit insufficient-participants mask status and shown as exploratory.
Empty computed masks also fall back to that exploratory cutoff: underpowered
exact small-sample masks warn that the mask cannot be resolved, and adequately
powered empty Hauk masks warn that no vertices survived the cluster mask. The
viewer can also disable a
saved cluster mask for exploratory z-threshold display and figure export. These
display fallbacks and toggles do not change the saved source values or compute
statistics in the renderer. The
neighboring-bin policy mirrors the Stats-style FPVS neighboring-bin window by
using offsets `-10..-2` and `+2..+10`, dropping the minimum and maximum
neighboring source amplitude per source point before computing the source-space
noise mean and population SD (`ddof=0`).

The time-domain source-PSD exporters write independently calculated prepared
outputs under `6 - Source Localization/L2-MNE Hauk Source PSD Beta/` with
default method identity `l2_mne_hauk_source_psd_cortical_normal_v1`. Source Map
Options can explicitly rebuild the historical pooled-orientation method
`l2_mne_hauk_source_psd_v1` instead. eLORETA outputs are written under
`6 - Source Localization/eLORETA Hauk Source PSD Beta/` with current method
identity `eloreta_volume_hauk_source_psd_vector_norm_v1`; the historical
`eloreta_volume_hauk_source_psd_v1` identity denotes the older
orientation-basis-dependent implementation. Their shared canonical inputs live under
`6 - Source Localization/Source-Ready Time Domain v1/` in
condition-first/group-second layout. An artifact pair is
`<condition label>/[<group>/]<participant>_<condition_id>_avg_raw.fif` and
`<condition label>/[<group>/]<participant>_<condition_id>_avg_raw.json`;
participant commit manifests are
`manifests/[<group>/]<participant>.json`. Each manifest is written only after
all expected condition FIF/sidecar pairs succeed. Readers reject missing,
stale, checksum-mismatched, incompatible-channel, or off-bin retained sets
rather than falling back to amplitude workbooks. Before that strict load, the
project exporter applies `available_case_by_group_condition_v1`: each completed
participant contributes to every canonical condition with a committed
derivative, while an explicitly missing condition or saved project
participant-condition QC exclusion omits only that participant-condition
input. Saved whole-participant exclusions remove that participant from every
source cohort. Each prepared map records its own participant
count and identities. Empty group-condition cells are omitted; one-participant
cells remain descriptive without an inferential cluster mask. Participants
with unknown availability or no available canonical conditions are omitted
globally. Both omission scopes and reasons are written to the prepared
manifest, participant sidecar, validation report, structured log, and GUI
warning status. Large structured-log warning sets are summarized by reason and
condition; individual rows remain in the validation artifacts. A derivative
with a nonmodal sample count is a condition-level
source omission; a tied sample-count distribution, or a retained derivative
that is missing, corrupt, stale, or otherwise incompatible, still stops the
build. The FIF
contains signed EEG volts, exact processed `N` and sampling rate,
montage/reference state, and no FFT or source values.

For each included participant/condition, default L2-MNE computes cortical-normal
source PSD on the complete averaged time series, converts power to amplitude,
and then aligns exact target/noise positions. Current eLORETA instead computes
the required complex periodic-Hann sensor coefficients, preserves them through
`apply_inverse(..., pick_ori="vector")`, and obtains an orientation-invariant
amplitude with `sqrt(sum(abs(Cxyz)^2))`. Both then sum corresponding positions
across the canonical harmonic plan in their own source spaces and apply the
Toolbox neighboring-bin z-score. Independent source-PSD cache misses use a
reusable process pool, capped by the project's RAM/CPU worker policy and
available physical and commit memory for the validated sample and source
geometry. Each worker retains one private inverse model and uses the parent
process's numerical library thread counts. The parent validates cache hits,
publishes results and assembles conditions in the original participant order.
Repeated derivative keys wait for their preceding result to be published.
Only compact method-specific participant
results are cached; source amplitudes are reproducible from the durable
time-domain derivative and are not retained in full by default. Cache keys omit
harmonic-cache bookkeeping fields (source label, save time, and saved cache ID)
and the global selection fingerprint while the full prepared-output provenance
retains them. A fingerprint-only change therefore reuses identical participant
arrays; exact harmonic/bin, derivative-checksum, numerical-model and method
inputs remain key-bound. Project selection acceptance and artifact freshness
still use the current full selection fingerprint.

Participant caches live separately from published maps at project-local
`.fpvs_processing/source_psd_cache/v2`, so rebuilding a map directory preserves
them. Both source exporters enter a `source_psd_cache_scope`. On the first
absent normalized key, a bounded read-only compatibility index discovers older
keys that included selection fingerprints; it retains candidate filenames only
and is discarded at the end of the export. Candidate keys must match their
original canonical metadata hash and the complete normalized requested inputs;
each hit revalidates metadata, NPZ checksum, array schema and explicit validity.
Discovery is limited to 4,096 metadata files, 256 MiB in total, 4 MiB per file,
and eight aliases per normalized key; exceeding a limit causes ordinary
recomputation. Current keys are checked on every request so new writes remain
visible in an existing scope, and corrupt current entries cannot be hidden by
an older alias. New cache entries retain the existing atomic publication format;
compatible entries within v2 are reused without being rewritten or moved.
Old v1 zero-filled caches are preserved but cannot serve new-policy requests;
the numerical key includes the source-validity policy.

The legacy amplitude-derived eLORETA exporter continues to write under
`6 - Source Localization/eLORETA Volume Beta/`. Its manifest and the legacy
amplitude-derived L2-MNE manifest remain importable with explicit method labels,
but neither is used as a fallback when signed FIF inputs are missing or invalid.
Current eLORETA volume payloads use the same saved cluster-mask toggle semantics:
when enabled, saved source-index cluster masks filter displayed source
locations; when disabled or unavailable, volume z-score overlays use
positive-only exploratory display filtering. Pial/anatomical context does not
perform a second source filter. Both MRI slices and 3D contours interpolate the
retained values for display only, and neither adds tested locations or changes
saved payload values.

LORETA checks for current time-domain manifests off the UI thread on first
activation and after a new processing or harmonic release. If none is current
and the project is eligible, the tool starts a cancellable background build
with default cortical-normal L2-MNE and vector-norm eLORETA. If one current
method is available, the GUI loads the valid partial result. Source Map Options
can rebuild both methods and choose the L2 orientation. The build surface shows
activity before participant totals are known, then reports completed
participant-condition cells for each method. One method may report a method-specific
failure without relabeling or discarding a successfully generated sibling
result. The Method selector remains a display selector over loaded manifests,
not a numerical method editor.

Checked-in examples live in `examples/`. The fsaverage-native example is the
preferred reference shape for future calculations that produce coordinates in
the same source space as the anatomical mesh. The display-space examples and
manifest are intended for importer and GUI validation without requiring an
fsaverage cache.

Future calculation producers should use `prepared_payload_validator.py` for
preflight validation before handing JSON to the GUI importer. The JSON Schema
files provide an external-tooling shape contract, while the Python validator
adds cross-field checks that the schema intentionally does not own.

## Verification

The October 2026 validated-improvements slice preserves the numerical inverse
methods while versioning cluster inference separately. Both cortical and volume
producers use `source_space_statistics.py`: exhaustive sign patterns use their
exact tail proportion; sampled patterns use `(b+1)/(B+1)`. Version 2, sampling
mode, requested/actual counts, and minimum attainable p travel with saved masks
and validation reports. Existing masks are read without reinterpretation.

The compact color-scale selector replaces the previous automatic checkbox and
redundant mode label. Current-map and fixed limits are shared by preview/export;
comparison exports use a joint range for their displayed panels. All-conditions
mode uses the selected method and exact summary, never a fallback mean for a
missing median. A missing sibling payload reports a failure and visibly returns
the preview to current-map scaling rather than silently presenting an incomplete
shared scale. The positive-value palette is Matplotlib viridis.

`slice_viewer.py` handles only linked cursor drawing and image hit geometry.
MRI plane axes and orientation derive from the voxel-to-RAS affine, including
fsaverage's tkregister axis permutation. A single preview worker loads anatomy,
selects shared default planes, and renders with an Agg canvas. One pending
navigation request replaces earlier pending positions. Dragging pins the original
plane and paints its crosshair immediately; completed frames from that gesture's
display context may advance the other planes without restoring an older cursor.
Context changes cancel dragging and reject obsolete images/errors. Navigation
reuses scale/reference settings and a worker-owned preview cache: one Agg canvas
and at most 16 slice panels/16 MiB. Context changes replace the cache; publication
exports remain uncached. Manual cursor planes persist across conditions with the same
method/summary/mask reference; Home or Reset restores shared default planes.
Coordinate titles/edge letters appear in the existing figure layout. Tooltips
inspect nearest original prepared grid values and explicitly identify unmasked
inspection; they never report a smoothed pixel as a tested value.

Current source exporters accept a cooperative cancellation callback at
prepublication checkpoints. Publication itself completes without cancellation;
the GUI retains completed sibling methods and stops pending methods. Active
threads defer page closure. Model/input diagnostics extend existing project-local
reports only, without changing source cache signatures or project metadata.

See [validation and smoke notes](../../../docs/agent/quality/loreta-validation.md)
for the synthetic inverse benchmark and its explicit scope.

Use the focused tool gate; it selects `.venv1` or `.venv`, applies the Qt guard,
and runs the tool tests, static checks, and legacy/source-localization audits:

```console
python .agents/scripts/verify.py --scope loreta --tier focused
```

Qt execution is CI-only by default. For viewport behavior, document a
visible/manual smoke path instead.
