# Free Harmonic Clustering Analysis Architecture

## Boundary

This is a sibling analysis tool under `src/Tools`, separate from Standard FPVS
Screening. Its numerical backend remains headless and widget-free. A thin
project-bound PySide6 surface under `gui/` gathers active-project context,
shows preparation and current-session results, and delegates preparation and
permutation work to workers. Neither layer changes preprocessing, workbook
schemas, harmonic-selection caches, project metadata, ledgers, QC state, or
source workbooks. Both layers validate the same neutral, processing-owned
FullFFT provenance; neither requires the standard Stats harmonic cache.

The [hardware, pipeline, and Studio roadmap](../../../docs/agent/architecture/hardware-pipeline-studio-roadmap.md)
is the future integration target. The current inference core remains BioSemi64
only. A qualified import/processing path for another montage is insufficient:
its spatial graph and statistical behavior require a separately versioned,
validated extension. Preserve the existing graph identity and empirical
calibration scope for current analyses.

The Main App supplies either a snapshot from the confirmed project protocol
or its precise validation reason. A missing snapshot blocks inspection and
offers a `protocol_settings_required` signal that the host routes to Settings >
Protocol. FHC never substitutes application defaults or historical export rates
for a confirmed protocol. Returning with repaired settings restarts inspection;
failed or cancelled inspections clear stale design choices and expose retry
only after worker exit. Neutral FullFFT provenance validation remains a separate
processing-owned gate.

The Main App opens the FHC page directly after checking that a managed project
is selected. Its background inspection validates neutral FullFFT provenance and
requests the shared post-processing remedy when needed. The general downstream
derivative stale flag does not gate entry: an empty or failed Standard harmonic
selection can coexist with current, accepted FullFFT sources.

## Data Flow

```text
managed project root
  -> canonical dataset index and neutral FullFFT provenance validation
  -> QC/cohort freeze independent of standard Summed-BCA selection
  -> common FullFFT header and selected target/noise-column plan
  -> one streamed XML read per participant-condition workbook
  -> raw amplitude tensor and paper SNR/z preparation
  -> retained non-base harmonic domain and participant L2 normalization
  -> one GUI action chaining preparation and inference
  -> paired sign flips or independent group-label permutations
  -> optional repeated-session run-global Holm correction
  -> free-harmonic/spatial connected components and cluster-mass inference
  -> atomic project-local Excel workbook, manifest, tables, and compressed arrays
```

Array order is participant x sensor x harmonic at the public numerical
boundary. Flattening is sensor-major (`sensor * H + harmonic`) so the combined
graph is `spatial_adjacency kron I_H OR I_S kron complete_harmonic_adjacency`.

Connected-component extraction groups active harmonics by sensor from the
flattened active nodes. For each active sensor, it searches the sorted spatial
edge table for that sensor's edges and intersects harmonic sets across active
neighbors. Union calls and mass sums keep their original order for sparse and
dense maps. The active sets live only for one component extraction.

## Modules

- `models.py`: immutable requests, method specifications, prepared tensors,
  cluster results, and export receipts.
- `preparation.py`: exact frequency-window planning, grand-spectrum z selection,
  participant SNR, and L2 normalization.
- `inputs.py`: canonical managed-project discovery, neutral FullFFT provenance,
  cohort/QC enforcement, and selected-column FullFFT ingestion through the
  shared `Main_App.io` reader.
- `analysis.py`: versioned BioSemi64 adjacency, node t statistics, connected
  components, permutation nulls, cluster p-values, and cluster-average effects.
- `null_calibration.py`: GUI-neutral frozen powered-null generators, stable seed
  schedule, exact acceptance bounds, resumable result models, and receipt
  validation. It is developer validation code and is not imported by runtime
  GUI/API paths.
- `api.py`: stable orchestration boundary.
- `reporting.py`: immutable repeated-batch display/report snapshots; one shared
  exploratory reporting criterion over existing run and cluster p-values,
  original outcome indices, and exact membership. No inference or array retention.
- `export_bundle.py` owns project-local staging, checksums, cancellation,
  publication and receipts for all three export paths. `export_evidence.py`
  owns shared result checks, cluster rows, map artifacts and provenance.
  `workbook_tables.py` owns workbook table formatting. `exports.py` and
  `planned_exports.py` assemble the tables and manifest for each format.
- `visualization.py`: compact immutable map snapshots derived from completed
  analyzed arm tensors and exact cluster membership, with repeated-batch
  contrast and run-level multiplicity context.
- `render_cluster_maps.py`: widget-free harmonic difference-map rendering and
  publication PNG/PDF panels using the shared ROI selector geometry and
  publication figure typography.
- `__main__.py`: headless command entry point; no separate scientific behavior.
- `tool_info.py`: shared tabbed Overview, Method, Interpretation, and References
  content plus the contextual harmonic fill-through explanation.
- `gui/backend_adapter.py`: translates active-project and GUI selections into
  immutable backend requests without adding scientific behavior.
- `gui/models.py`: GUI-only prepared/result view models.
- `gui/workers.py`: cancellable inspection plus one signal-driven analysis
  worker that prepares, permutes, and exports sequentially without touching
  widgets.
- `gui/page.py`: embedded `FreeHarmonicClusteringPage` with scroll-free
  Setup, Results, and Cluster maps tabs plus a compact persistent
  status/action footer.
- `gui/cluster_map_view.py`: read-only single-harmonic canvas, run/cluster and
  harmonic selectors, fixed color scale, and exact member inspection.
- `gui/result_details_dialog.py`: focused read-only comparison and exploratory
  details with navigation to the existing cluster maps.
- `gui/exclusion_state.py`: versioned, atomic project-local persistence for the
  GUI's canonical recording exclusions beneath the FHC results parent.
- `gui/analysis_plan_state.py`: independently versioned project-local choices
  for future plans; does not rewrite exclusion preferences or historical plans.
- `gui/recording_exclusions_dialog.py`: source-immutable editor for project-
  persistent canonical recording exclusions; reasons are optional and blank
  explanations persist as `No reason provided` in the audit.
- `gui/__init__.py`: small embedded-GUI import surface.

## Contrast Modes

New GUI analyses use `fhc_analysis_families_v2`. `analysis_plan.py` enumerates
immutable comparisons and assigns correction families before spectra are read.
`planned_inputs.py` owns common-cell preparation, `planned_analysis.py` applies
the existing paired/independent permutation engines and plan-level Holm,
`planned_reporting.py` makes participant-free result/map snapshots, and
`planned_exports.py` publishes the complete plan atomically. No Stats-owned
code or selected harmonic list is used.

The four available scientific families are between-group differences,
between-condition differences, within-group visit changes, and between-group
differences in visit change. All group pairs share the between-group family;
all selected condition pairs and groups share the between-condition family;
all groups' visit changes share ONE family. Thus two groups, two visits and
four conditions default to 4/8/4 comparisons in three families. The condition
family is optional in multi-group/repeated designs and defaults to all pairs
in single-group flat designs. Reference comparisons can instead be selected.
Higher-order condition interactions and omnibus models are not implemented.

Repeated plans have two explicitly ordered visits. Change is first selected
visit minus second selected visit. Complete required cells are selected per
comparison, preserving narrow recording-condition exclusions. Session-average
group or condition comparisons average candidate SNR within participant before
one L2 normalization. Visit comparisons normalize the visits separately;
group-change contrasts compare those differences without renormalization.
The shared selector uses only the union of required eligible plan cells.

Comparison IDs encode scientific recipes, independently of correction-family
assignments. The v2 random seeds depend on comparison ID and base seed, not
family membership or list position. Each plan has a content fingerprint,
immutable copy in its output, and separately saved GUI preferences. Failed
planned tests abort the complete run; output filters do not alter Holm counts.
The additional full-plan Holm is calculated from original run-global p-values.
The v1 empirical calibration is not validation of this new planned pipeline.

The following legacy entry points retain their earlier contracts and outputs:

- `independent_groups`: one condition, two canonical project groups, whole-
  participant label permutation with observed group sizes preserved, and a
  pooled independent t statistic.
- `paired_conditions`: two conditions in the same complete participant cohort,
  optional single canonical group filter, and whole-participant sign flips.

Each run owns one ordered A-minus-B sensor x harmonic family. A collection of
separate condition runs is not automatically corrected across conditions.

Repeated-session projects use the separately versioned
`fhc_repeated_session_batch_v1` contract. It requires exactly two stable groups
and two distinct ordered sessions, freezes one shared harmonic domain across
all declared cells, and emits four participant-level families per condition:

- `session_averaged_groups`: average the two candidate-SNR session tensors
  within a complete participant, L2-normalize the mean once, and compare groups;
- `paired_sessions_within_group:<group A>`: separately normalize each session,
  then sign-flip Visit 2 minus Visit 1 tensors within the first group;
- `paired_sessions_within_group:<group B>`: the same paired contrast within the
  second group; and
- `group_session_change`: compare the normalized-session Visit 2 minus Visit 1
  participant tensors between groups without renormalizing the difference.

All primary families use complete phase-balanced pairs. Missing visits and
analysis-specific recording exclusions with reasons remain in the cohort audit.
The GUI reloads its project-specific exclusions for later batches until the user
changes them; headless requests continue to provide exclusions per run. There is
no imputation, node-wise omission, or recording-level independence.

## Method Identity

The current scientific method version is
`hermann_free_harmonic_clustering_cleanroom_v2`. Version 2 distinguishes the
fixed 197-edge graph and explicit fixed-domain policy from the earlier
169-edge automatic-only prototype. It fixes and exports:

- +/-0.1-Hz physical noise windows;
- target and immediate-adjacent-bin exclusion;
- sample SD (`ddof=1`) for harmonic-selector z;
- `z > 3.29` and fill-through-highest non-base oddball harmonic;
- participant/arm L2 normalization;
- two-sided cluster-entry alpha `.01`;
- complete harmonic adjacency and the fixed, versioned 197-edge FieldTrip-style
  BioSemi64 spatial reconstruction;
- summed signed t mass, separate positive/negative nulls, 10,000 default
  assignments, strict FieldTrip-compatible Monte Carlo comparison with `+1`,
  and `.025` final alpha per direction.

The 197-edge graph is an independent Toolbox reconstruction, not the authors'
adjacency matrix. The manifest labels the implementation Hermann-compatible and
clean-room, but not numerically author-validated until unpublished reference
tensors, adjacency, and outputs become available.

Automatic mode derives eligible oddball harmonics from the project's base and
oddball rates and the observed FullFFT grid, selects the highest strict
grand-spectrum detection found in either contrast arm, and fills through while
excluding every base-rate overlap. Fixed mode replaces the detection step with
a user-selected highest harmonic and applies the same dynamic fill-through and
overlap exclusion. Missing project frequency metadata blocks preparation; the
GUI does not offer local overrides.

`Main_App.processing.full_fft_provenance` records project-relative FullFFT
source identity, exact grid/resolution, base and oddball rates, canonical
cohort/frequency-QC state, and processing/export ledger identity. GUI option
inspection and direct preparation both validate this record. Reviewed whole-
condition exclusions remove only their participant/recording condition cell;
reviewed condition-electrode exclusions on any selected cell block preparation
because this analysis requires the complete BioSemi64 graph. Decisions outside
the selected contrast do not widen that scope, and legacy `auto_*` suggestions
have no authority here. Standard profile
IDs, detected/included harmonics, Summed-BCA selection fingerprints, and the
freshness of Stats-ready/full-audit workbooks are intentionally absent. A
standard profile change therefore cannot change this tool's candidates or
prepared tensors; a changed FullFFT source, cohort/QC state, rate, grid, or
processing/export identity blocks preparation until post-processing rebuilds
the neutral record.

The repeated-session batch extends, but does not rename or recalibrate, the
legacy method. It reuses the fixed numerical graph/cluster-permutation core and
records its own batch contract, shared-domain fingerprint, tensor semantics,
derived per-run seeds, and multiplicity methods. The reviewed powered legacy
receipt is not evidence for the repeated composite tensors, interaction
contrast, shared multi-cell selector, or Holm layers.

## Inference Boundary

Cluster correction applies to one declared electrode x harmonic family,
conditional on the prepared candidate domain, the fixed spatial/free-harmonic
adjacency, node-entry threshold, contrast family, and valid whole-participant
exchangeability. It favors extended effects and does not turn cluster-level
significance into pointwise evidence for a sensor, harmonic, cell, or boundary.
Separate runs are separate uncorrected families.

Within a repeated-session batch, each condition-level electrode x harmonic run
first retains the same signed maximum-cluster correction. Its global two-sided
run p-value is the minimum existing two-sided cluster p-value (already doubled
from its signed-tail p), or 1 when no cluster forms. Holm correction is then applied across every declared
condition separately within each of the four scientific family IDs, with a
second conservative Holm layer across the entire condition x family batch.
Those Holm values are run-level annotations; cluster-specific raw p-values are
never presented as cross-condition adjusted values.

Exploratory reporting selects stored global p < .05 with family Holm p > .05.
Existing Holm inference passes at <= .05; a result that fails only full-batch
Holm is therefore not an exploratory non-survivor of its prespecified family.
The report details only clusters with their own within-run two-sided p < .05.
Filtering never changes the declared correction family, recomputes p-values,
or changes cluster/map membership. Original outcome indices identify maps after
filtering. Direction comes from the prepared A/B labels, including the actual
ordered session subtraction, not inferred chronology. Node membership and
selected-cluster effects remain descriptive.

Automatic mode selects its observed-arm ceiling before permutation and then
holds that domain fixed. The conditional maximum-cluster null does not by
itself establish unconditional error control for the combined adaptive-
selection-plus-permutation procedure.

## Automatic-Domain Validation Layers

A global rejection means that one null replicate produces at least one
significant positive or negative cluster at the raw sign-specific `.025`
threshold.

Layer 1 is the deterministic CI regression smoke: 24 independent-group null
replicates, 199 assignments per replicate, automatic selection repeated end to
end, and at most five global rejections. Its deliberately broad envelope
protects implementation behavior but cannot estimate or establish
unconditional FWER.

Layer 2 is the separate powered
`fhc_automatic_unconditional_null_v1` calibration: 4,000 null replicates using
the production 10,000 assignments, balanced as 2,000 paired and 2,000
independent replicates and four frozen 500-replicate regimes within each design.
Each design must have a one-sided 97.5% exact Clopper-Pearson upper bound below
`.070` (at most 117/2,000), and each regime a one-sided 95% upper bound below
`.10` (at most 38/500).

`null_calibration.py` owns the GUI-neutral frozen generator, deterministic
seeds, acceptance calculations, and receipt validation. The resumable developer
runner under `scripts/manual_diagnostics/` records the method and adjacency
identities, protocol fingerprint, completed scientific rows, rejection counts,
exact bounds, and execution environment. It is never a routine test target.
The frozen protocol and receipt schema live in
`docs/agent/quality/free-harmonic-clustering-null-calibration.md`. The reviewed
v1 receipt is
`docs/agent/quality/free-harmonic-clustering-null-calibration-v1-receipt.json`.
It records 111/2,000 independent-group global rejections (`.0555`; one-sided
97.5% upper bound `.06645369553133039`) and 91/2,000 paired-condition
rejections (`.0455`; upper bound `.055572191006579195`). All eight 500-
replicate design-by-regime cells passed the prespecified 95% upper-bound rule;
the largest was 31/500 (`.062`; upper bound `.08276150904882956`). No replicate
errored or failed to select, selection ceilings varied in every cell, and the
serial/resume/parallel determinism check passed.

This completed calibration is bounded empirical evidence for the frozen
simulated regimes. It does not prove universal error control, statistical
power, or the truth of a real-data result. Automatic-mode inference remains
conditional on the candidate domain, adjacency, node-entry threshold, contrast
family, and whole-participant exchangeability.

## Embedded GUI Contract

- The page is part of the default Quick Tools list and does not depend on the
  Beta Tools setting.
- Flat-project Setup resolves one contrast and displays the A-minus-B direction.
  A repeated-session project is recognized from canonical inspection options
  and replaces the legacy selector with a compact stable-group summary and a
  project-persistent analysis-only recording-exclusion dialog with optional
  reasons. One run action starts the applicable workflow. Completed comparisons
  appear in the dedicated Results tab; detailed cohort, exclusion,
  contrast-family, direction, harmonic, source-coverage, and participant x
  sensor x harmonic provenance remains in the exported workbook.
- Prepared arrays remain worker-local while the automatic permutation and
  export phases run, so source workbooks are not read a second time. After the
  result table receives plain display strings, the page retains no participant
  or permutation tensors. A compact immutable map snapshot retains mean arm
  differences and signed cluster labels on the sensor x harmonic domain.
- Results is hidden before completion. Legacy Results shows current-session
  significant clusters in one bounded table ordered by ascending raw
  sign-specific p-value. Repeated Results shows one compact row per condition x
  family with the global run p-value and both Holm layers. Technical metadata
  and full cluster tables stay in the workbook. All comparisons remains the
  default; an Exploratory findings filter and a focused details dialog expose
  nominal findings without adding a permanent detail pane. The page retains
  only immutable report primitives alongside its compact map snapshots, and
  clears both on setup/project changes. View cluster maps or a table
  row double-click opens the matching cluster/run in a dedicated tab. It has
  no run-history browser.
- The Results card and active table expand into the available tab height.
  A compact filter/action row sits above the table. Rows use the current font
  with a minimum 32-pixel height, single-line elision, and full-text tooltips;
  never calculate wrapped row heights while the tab is hidden. Comparison
  labels consume flexible width and family Holm p-values align to the right.
  The page retains its existing typography and content-native table scrolling.
  No-results status and actions stay compact when both result tables are hidden.
  CI geometry coverage in
  `tests/gui/test_free_harmonic_clustering_page.py::test_results_use_available_height_and_keep_ten_comparisons_visible`
  checks ten long-label comparisons across 1280x800 and 1280x900 page sizes,
  full row visibility, table expansion, toolbar/footer visibility, and unchanged
  labels and original run identities. This layout change does not alter
  inference, correction, exports, filtering rules, or map membership.
- About this analysis uses shared tabbed `ToolInfoContent`. A second contextual
  information dialog explains fixed-domain fill-through and base-overlap
  exclusion.
- Long preparation, permutations, repeated-batch multiplicity correction where
  applicable, and export run sequentially on one worker thread. Cancellation,
  failure, and project switching cannot publish a partial completed bundle.

Visible/manual Results smoke (local Qt execution remains opt-in): open FHC in
a 1280x900 Main App workspace and complete a ten-comparison plan. Confirm the
table fills the Results tab and all ten rows are readable together, with
filters and details/maps actions above it. Resize the window, switch tabs,
and apply each result filter; rows must stay compact and the selected
comparison must still open its original details and maps. Check long labels
in tooltips, a filter with no matches, and a legacy run with no significant
clusters. Status and actions must remain compact and visible. Larger result
sets should scroll only inside the table.

## Output

Every new repeated-batch bundle also contains `exploratory_findings.md`, an
`Exploratory Findings` workbook sheet, and `exploratory_clusters.csv` plus
`exploratory_cluster_membership.csv`. These are additive reporting artifacts
inside the same atomic publication and checksum manifest. They record an
explicit empty result when no run qualifies; all primary batch/cluster tables
remain complete. No old run bundles or source data are rewritten.

### Harmonic difference maps

The interactive and exported maps follow the presentation of Hermann et al.
(2026), Figures 7 and 10: a descriptive mean A-minus-B response surface per
retained harmonic with black positive-cluster and white negative-cluster
markers. Values are means of the actual analyzed tensors, including the
versioned repeated-session composite semantics; they are not t values or raw
amplitude differences. All harmonics in one contrast share symmetric color
limits determined before any viewer filtering.

The renderer reuses the attributed, GUI-neutral BioSemi64 polar coordinates
and projection of the ROI selector. Linear interpolation inside the electrode
convex hull is explicitly a descriptive display transformation. It does not
interpolate p-values, change adjacency, fill mask gaps, or infer a brain
source. A cluster can have disconnected patches within a harmonic because its
connections traverse other harmonics. Cluster significance belongs to the
full sensor x harmonic family; individual members and slices do not have
independent significance. Repeated-session run-level Holm values remain
separate from raw cluster p-values.

The viewer filters to member-containing harmonics by default and also offers
every analyzed harmonic. Exported panels always include every retained
harmonic with one shared scale, split into bounded single-page figures. The
PNG/PDF pairs use 600 dpi and shared Arial figure typography. Caption/data
metadata preserves the plotted values and exact membership. These are
independently implemented visual counterparts, not pixel-identical copies of
the authors' FieldTrip layouts or interpolation. Figure rendering runs within
the existing cancellable export worker and atomic run staging.

Default runs publish beneath:

```text
<project>/3 - Statistical Analysis Results/
  Free Harmonic Clustering Analysis/<run-id>/
```

The output is additive, never overwrites a completed run, uses project-relative
source paths, and writes its completion manifest last before atomically
publishing the staged directory. The legacy single-contrast human-readable artifact is
`Free_Harmonic_Clustering_Results.xlsx`, with ordered Run Summary, Significant
Clusters, All Clusters, Cluster Membership, Harmonic Selection, Participants
and Exclusions, Methods and Provenance, Node Statistics, and Null Distribution
worksheets. CSV, compressed-array, and manifest artifacts remain available for
machine use and audit.

Repeated batches publish the same way but use
`Free_Harmonic_Clustering_Repeated_Session_Batch.xlsx` and batch-oriented
summary, cohort/exclusion, shared-harmonic, cluster/membership, node/null,
methods/provenance, and source-audit tables within one additive directory.

## Portable Workflow Acceptance

Automated tests and visible/manual smoke use synthetic or temporary managed
projects. Exercise project discovery, preparation, frozen plan review,
permutation inference, results/maps, cancellation, project switching, and
additive export. Historical private research reproductions are not a routine
development or release prerequisite; run such validation only when explicitly
scoped by the user. Never bundle private data or make automated tests depend on
it. The separate powered-null receipt has only its documented statistical
validation scope and does not replace workflow acceptance.
