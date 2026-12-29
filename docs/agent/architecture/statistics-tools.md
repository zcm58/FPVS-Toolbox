# Statistics And Tool Modules

Statistics and tool code is organized under one active Stats package. Old `PySide6` and `Legacy` Stats import namespaces have been removed.

Montage expansion must preserve each tool's scientific eligibility. Follow the
[hardware, pipeline, and Studio roadmap](hardware-pipeline-studio-roadmap.md):
channel/ROI geometry, FHC adjacency, interpolation, and source models require
their own validated capability contracts. A newly readable recording must not
automatically enable a spatial method qualified only for BioSemi64.

Primary paths:

- `src/Tools/Free_Harmonic_Clustering/`: independent analysis package for the
  Hermann-style sensor x harmonic cluster-permutation method. Its numerical
  backend remains GUI-neutral and its thin PySide6 page is a default embedded
  workspace tool.
  It reads original FullFFT condition workbooks, not Stats-ready Summed BCA,
  validates processing-owned neutral FullFFT provenance rather than a Stats
  harmonic cache, and does not alter or consume the standard Stats profile,
  included list, noise, or summation rules.
  Its inference unit is a two-level paired or independent contrast on a complete
  BioSemi64 tensor. The current GUI freezes an analysis-family plan covering
  flat or two-visit projects, including paired conditions, groups, visit changes,
  and group differences in visit change; legacy single-contrast APIs remain.
- `src/Tools/Stats/`: active single- and multi-group statistics GUI, controller,
  workers, analysis helpers, QC helpers, reporting, I/O, and shared helpers
  grouped by function. Its GUI is exposed through the optional Beta Tools
  section. The root contains only package/docs files.
- `src/Tools/Stats/data/shared_rois.py` and `src/Tools/Stats/data/roi_resolver.py`: shared ROI helpers.
- Removed CustomTkinter Stats UI source is not part of the active tree; use Git history for reference if needed.
- `src/Tools/Plot_Generator/`: plot generation GUI, QThread launch workflow,
  `_Worker` QObject shell, worker config, Excel input/data collection helpers,
  ROI/group aggregation helpers, Matplotlib rendering,
  and manifest helpers.
- `src/Tools/Individual_Detectability/`: `export_run.run_detectability_export`
  owns managed input binding, prevalidation and figure export. The Qt worker
  relays progress, logs, errors and completion. [Tool contract](../../../src/Tools/Individual_Detectability/AGENTS.md)
- `src/Tools/Sensitivity_Analysis/`: standalone manual sensitivity calculator
  for minimum detectable Cohen's dz, Cohen's f, or a simulation-based
  standardized contrast for the current random-intercept FPVS mixed model. It
  uses only values entered on its embedded page and remains outside project I/O
  and the Stats pipeline. Mixed-model simulation tests sum-coded condition,
  ROI, or interaction coefficient blocks with an omnibus Wald test and reports
  Monte Carlo, convergence, failure, and singular-fit diagnostics.
- `src/Tools/Publication_Maps/`: embedded Scalp Maps tool. Current scope is
  BCA, SNR, and z-score publication scalp maps. It must load the authoritative
  processing-time significant-harmonic selection from project metadata; it must
  not calculate or silently replace that list. It discovers processed inputs
  through `Main_App.projects.dataset_index`, selects exactly one canonical group
  before aggregation, and treats an ordinary all-groups action as separate
  group-scoped runs. Exactly-two-group comparison mode still aggregates those
  groups independently, then places one selected condition side by side with a
  shared per-metric scale and no difference statistic. It then aggregates exact
  selected metric columns per electrode before condition-level averaging and
  transactional PNG/PDF figure export. It does not write auxiliary source-data
  workbooks.
  The 3D option displays those same electrode aggregates on a bundled generic
  MakeHuman head aligned to the head-coordinate landmarks. The mesh
  is a display template. Its skin, ears and face provide anatomical context.
  Preview and Export share the same settings checks, including the upper and
  lower limits for each selected metric. Only Export requires an output folder.
  Front and back views share a color scale. The default 3D magnitude palette
  draws on the appearance of Figure 5A of Feuerriegel et al. (2018). The
  article does not specify the surface interpolation used for that figure.
  The colorbar shows the unshaded palette. A soft overhead light modulates
  chromatic paint on the cap while preserving hue and coverage.
  Subthreshold Z stays white. The 3D field uses Sibson natural-neighbor
  coordinates in an azimuthal equidistant cap projection. The native viewer
  and print renderer sample the same field at a resolution adapted to electrode
  spacing and preserve the value at every electrode. They interpolate scalar
  values before applying the palette or Z threshold.
  Every 2D top view uses MNE's cubic interpolation and extrapolates to the
  head outline. The combined 3D back and 2D top export labels the separate
  interpolation methods and shares the electrode values, palette and scale.
  The 3D field covers the finite sensors' convex hull. Gray anatomy outside
  that region has no displayed value. Dots mark contributing electrodes visible from each
  direction. The native and exported front/back presets use the same viewing
  angles. The native PyVistaQt viewer shares the LORETA desktop OpenGL
  check and supports rotation, zoom and pan. Switching panels retains the
  camera. Opening the viewer writes no files. Exporting a chosen view checks
  its source identities and managed QC release again before publishing the
  paired PNG and PDF. This display needs neither individual MRI data nor an inverse
  solution. Electrode-wise significance maps require separate statistical
  results. The paper's Figure 5 distinguishes these from harmonic-sum
  topographies. [Feuerriegel et al. (2018)](https://doi.org/10.1016/j.biopsycho.2018.09.002)
  Requested input failures are fatal rather than partial-cohort success, and
  missing montage sensors are omitted rather than converted to zero.
  Its GUI reads base frequency and BCA upper-limit values from Settings and
  exposes low/high BCA color selectors plus an optional fixed BCA colorbar
  range for rendered palette endpoints and scaling. Rendered labels use shared
  publication figure typography from `Main_App.exports.figure_style`, and the
  BCA colorbar label is
  `Baseline-corrected amplitude (µV)`.

### Scalp-map electrode geometry

Managed maps use the selected QC-released
recordings' head-frame coordinates in metres, including measured layouts and
explicit cap templates. The display preserves the existing BioSemi64 mapping.
For compatible measured layouts it averages each electrode's position across
distinct contributing recordings once. Comparison panels share this geometry.
Cohorts must agree on hardware, montage, channel mapping, scalp and reference
identities, and the source of positions. A selected fallback supplies a
complete matching set of positions for a recording without usable geometry.
Its name and use are recorded in the analysis metadata. Fallback files accept
head-coordinate tables, dig FIF or CapTrak BVCT. The position selection applies
only to the visualization. Four finite, non-collinear electrodes are required
for an interpolated map.

### BioSemi64 geometry eligibility for fixed-model analyses

Fixed-model Free Harmonic Clustering starts from processing-owned FullFFT provenance that
contains the complete canonical BioSemi64 geometry identity. Every active
workbook must match a completed processing-ledger row with the same montage,
geometry version, coordinate fingerprint, mapping profile, retained sensor set,
and geometry fingerprint. Missing pre-QC-15 metadata, legacy `standard_1005`
identity, or mixed geometry/retained-set inputs blocks analysis and calls for
EEG reprocessing. An analysis tool must not infer current geometry from a
workbook's channel-name column or silently relabel old outputs.

This eligibility gate applies to Free Harmonic Clustering through its existing
neutral FullFFT provenance validation. It does not alter that method's frozen
197-edge FieldTrip-style BioSemi64 spatial graph, cluster statistic, adjacency,
or numerical algorithm. Standard harmonic selection and its downstream Stats,
map, and source consumers continue to use the separately locked canonical
selection contract after geometry-valid FullFFT inputs are established.

Publication-ready table figures:

- Use `.agents/skills/publication-table-export/` for reusable table-only
  SVG/PNG generation that writes final assets under the active project root in
  `9 - Tables`.
- Use Great Tables for report-facing table layout when the output is intended
  for manuscripts, posters, or publication supplements. Keep the data frame
  small, explicit, and ordered in manuscript reading order; do not infer values
  from prose when source workbooks are available.
- Final table figures should be table-only assets by default. Do not embed a
  table number, title, caption, prose description, source note, or methods
  explanation in the PNG/SVG unless the user explicitly asks for those elements
  in the graphic. Put that text in the manuscript, Markdown/DOCX report, source
  workbook, audit JSON, or adjacent HTML preview instead.
- Match toolbox publication-table styling through the GUI-neutral
  `Main_App.exports.table_style` owner instead of importing GUI typography or
  GUI style tokens. Keep body/header roles, borders, surfaces, and text colors
  centralized there rather than adding exporter-local values.
- Export both vector SVG and high-resolution PNG for final publication tables.
  PNG exports should be 600 DPI unless the user requests a different target.
  SVGs should keep text as text, not rasterized screenshots, when the exporter
  can do so reliably.
- Keep publication table dimensions intentional. Use the 6.5-inch journal text
  width for broad tables; use a narrower explicit width for compact tables so
  columns do not look padded out. Verify final pixel dimensions, DPI metadata,
  and that no embedded caption/title text leaked into table-only exports.

Stats grouping:

- Public entry point: `Tools.Stats.StatsWindow`; implementation lives in `ui.stats_window` and `ui.stats_main_window`.
- The public window export is lazy. Importing analysis settings, canonical
  harmonic contracts, or processing harmonic orchestration must not import Qt.
  Versioned profile/settings definitions and the accepted-selection contract
  are owned by `Main_App.processing.harmonic_settings` and
  `Main_App.processing.canonical_harmonics`; the old Stats analysis paths are
  compatibility re-exports, not additional implementations.
- `ui/`: window mixins, dialogs, widget assembly, and small widgets.
- `controller/`: run coordination, mode-specific pipeline state, cancellation,
  and worker scheduling. Showing the Stats page checks the accepted project
  harmonics in the background. Screening and Stats-ready export each start a
  fresh check or join the current project's in-progress check. The user can
  cancel the launch while it runs. All queued steps share that launch's policy.
  Data preparation verifies the processing-owned sources when it consumes them.
- `workers/`: Qt worker wrappers and GUI-agnostic statistical job execution.
  `multigroup_workers.py` owns the prepared-data worker boundary used by both
  native modes despite its historical filename. `report_worker.py` records the
  actual path when the full or numeric-only report reaches disk. Cancellation
  after publication keeps that path available to the controller and user.
- `data/`: Stats-facing project scan adapters, project-root context, subject
  IDs, and missing input detection. Processed-workbook discovery, manifest
  group identity, and participant/group matching are owned by
  `Main_App.projects.dataset_index`; `stats_data_loader` preserves legacy
  return shapes only.
- `analysis/`: Summed BCA DV policy facade and helpers, statistical engines, and vectorized FullSNR/SNR/noise helpers.
- `analysis/inference_contracts.py`, `analysis/design_audit.py`, and
  `analysis/prepared_analysis.py`: locked Standard FPVS Screening settings,
  fixed named Holm families, participant-first available-observation auditing,
  and the prepared payload shared by every native worker.
- `analysis/mixed_effects_model.py`, `analysis/multigroup_model.py`, and
  `analysis/lmm_contrasts.py`: the primary Condition x ROI and exactly-two-group
  Group x Condition x ROI random-intercept LMMs, hierarchy-preserving omnibus
  block tests, and fitted-model asymptotic Wald contrasts.
- `analysis/anova_compatibility.py` and `analysis/repeated_m_anova.py`:
  automatic, nonfatal, secondary exact-balance ANOVA compatibility.
- `analysis/robust_tests.py` and `analysis/stability.py`: optional secondary
  trimmed/rank and leave-one-participant-out sensitivity engines.
- `analysis/posthoc_tests.py`, `analysis/group_comparisons.py`, and
  `analysis/resampling.py`: legacy compatibility surfaces. Paired post-hocs,
  standalone Welch cell tests, and complete-matrix max-|t| are not primary
  Standard FPVS Screening routes.
- `analysis/canonical_harmonics.py`: compatibility export of the processing-owned
  shared API for resolving the saved
  processing-time FPVS Toolbox harmonic-selection result and deterministic
  scientific fingerprint. The result keeps evaluated, detected, and included
  harmonics separate. Processing remains the only active project workflow
  allowed to calculate and persist it. Scalp Maps and the default Individual
  Detectability workflow consume this API and fail clearly when the saved
  selection is missing or stale instead of recalculating it.
- `qc/`: outlier, manual exclusion, QC exclusion, and QC report helpers.
  QC screening keeps the shared dataset-index subject/condition mapping as its
  file source. For `.xlsx` workbooks it reads only the `BCA (uV)` harmonic
  columns and union of ROI electrodes through the `Main_App.io` selected-column
  reader; the former Stats module is a compatibility adapter. It then
  vectorizes the per-ROI harmonic means. Non-`.xlsx` inputs retain the
  serialized full-reader fallback. Missing mappings/files, QC thresholds, and
  exclusion/reporting semantics are unchanged.
- `reporting/`: plain-language summaries, workbook formatting, run reports, and logging.
- The in-app Run log retains the complete workflow audit trail. Routine
  pipeline, worker, model, QC, and export messages are DEBUG-only in the IDE
  console; missing-file diagnostics, genuine warnings, and errors remain
  visible at the default application logging level.
- `reporting/inference/`: the mode-neutral native report bundle, including
  At a Glance, detailed methods/checks, the complete test inventory, named
  correction families, limitations, and additive source-result sheets.
- `reporting/summary/`: focused rule-based summary builders split by models,
  frame/file loading, ANOVA compatibility, legacy post-hoc language, and
  mixed-model language. `reporting/summary_utils.py` is a compatibility facade
  only.
- `common/`: shared dataclasses, enums, constants, and lightweight window types.
- `io/`: Excel/dataframe I/O helpers. `stats_ready_export.py` owns the optional
  `Stats_Ready_Summed_BCA.xlsx` workbook builder/writer used for external
  JASP, R/RStudio, and SAS workflows.
- `Main_App.exports.analysis_ready_workbook` owns the automatic additive
  `Analysis_Ready_Summed_BCA_Full_Audit.xlsx` export. It preserves the standard
  filtered Stats-ready workbook, uses the accepted processing-time harmonics,
  includes every canonical available workbook and electrode, and represents
  QC decisions as flags for independently specified R, JASP, SAS, or Python
  models.

Rules:

- Preserve statistical output schemas and plain-language reporting unless explicitly changing them.
- Keep GUI imports PySide6-only.
- Keep the public Stats entry point stable: `Tools.Stats.StatsWindow`.
- New active code should import from `Tools.Stats.<functional area>`, not removed `Tools.Stats.Legacy` or `Tools.Stats.PySide6` paths.
- New summary-reporting code should import from `Tools.Stats.reporting.summary`; keep `Tools.Stats.reporting.summary_utils` as a compatibility facade.
- `Main_App.processing.harmonic_selection_qc` owns the authoritative
  project-wide harmonic selection and summation calculation at processing
  completion and explicit Settings recalculation. The exact fingerprinted
  selection in
  `project.json` is the downstream source of truth. Active project consumers
  must load it; they must not derive a condition-, participant-, ROI-, or
  tool-specific replacement. A missing or stale cache is a user-actionable
  post-process/recalculate error; it does not imply that raw EEG preprocessing
  must be repeated.
- Harmonic selection, Stats DV aggregation, and primary analysis-ready exports
  require the current processing-owned QC-20 final-release receipt. The receipt
  binds the exact recording-condition outcome ledger, reviewed QC-03/QC-17
  decision fingerprint, QC-21 final coverage, frozen ROI definition, and
  current workbook artifacts. A changed workbook, review decision, ROI
  definition, or coverage record invalidates the release and its saved
  harmonic selection.
- QC-21 requires exactly one finite source row for every frozen eligible scalp
  electrode before downstream exclusions. A primary raw ROI value uses every
  configured unique ROI member; it never averages an available subset.
  Successful interpolation restores a member and remains visible in
  provenance. A reviewed condition-specific electrode exclusion makes only
  an affected raw ROI cell unavailable. If any member of the frozen
  whole-scalp normalization set is unavailable, every whole-scalp-normalized
  ROI derivative for that recording-condition is unavailable. Summed BCA also
  requires every canonical selected harmonic to be finite before summing.
  Sum the full electrode-by-harmonic block with `math.fsum` and divide
  once by the electrode count. Keep exactly constant participant values
  at zero sample variance in diagnostics and inference. This comparison
  uses exact equality and leaves existing method-specific limits in place.
- The Stats page may link users to
  `Settings > Harmonics`, but
  it must not clear the
  saved selection, claim that the next Stats run will recalculate it, or start
  a second recalculation workflow. FFT-grid review, background calculation,
  persistence verification, and success/failure feedback remain owned by the
  canonical Settings workflow.
- Stats-ready exports must stay explicit and additive. Keep
  `Export Stats-Ready Workbook` as a distinct action, reuse the active Summed
  BCA DV facade, preserve `subject_id`, the stable canonical `group_id`, and a
  separate human-readable `group_label`, and surface missing metadata instead
  of silently changing values. Pooling, cache identity, and inference use
  `group_id`; labels are presentation only, and duplicate labels must not
  collapse distinct groups. Every standard
  consumer receives the exact canonical `included_harmonics_hz` and selection
  fingerprint. It must not reinterpret the detected list, refill an internal
  gap, truncate a cutoff, or choose its own harmonic set. One common included
  list applies to every participant, group, selected condition, electrode, and
  ROI so comparisons keep one dependent-variable definition.
- The four v1 profile IDs and algorithms are locked:
  - `legacy_fpvs_toolbox` reproduces older project values: equal weight for
    every available participant-condition workbook, the saved Legacy electrode
    scope (including mutable ROI union), strict local `z > 1.64` detections,
    fill through the highest detection, and the one-pass isolated-highest gap
    guard. When more than 10 eligible non-base harmonics lie strictly between
    the two highest detected peaks, it records the upper peak as detected but
    omits that peak and every intervening harmonic above the next-highest peak.
    Exactly 10 remains allowed and the guard is not applied recursively.
  - `fixed_preregistered_domain` accepts an exact Hz list, an upper oddball-
    harmonic index, or an upper frequency. It generates the requested domain,
    always removes dynamically derived base-rate overlaps, and requires exact
    `{frequency:.4f}_Hz` BCA columns. Base-overlap exclusion is not a user-
    selectable switch. It performs no local-Z detection and is
    independently selected only when the research provenance actually supports
    that statement. New projects seed this alternative as upper oddball-
    harmonic index 6 so its default follows the project rate; missing-mode
    legacy projects retain the historical exact-frequency list.
    For an FFT spanning N verified oddball cycles, harmonic k occupies bin
    k × N. The resolution is the oddball frequency divided by N. BCA column
    positions and spacing alone establish neither value. Recalculate older
    fixed selections in Settings to refresh this metadata.
  - `significant_only_exploratory` evaluates a bounded common adaptive domain
    and includes only the strict local `z > 1.64` detections. It is same-sample
    post-selection, not a confirmatory correction for searching harmonics.
  - `dzhelyova_poncet_two_consecutive_failures` calculates condition-specific
    Z-scores, averages them equally, stops after two consecutive eligible
    non-base candidates have `z <= 1.64`, and includes every eligible harmonic
    through the candidate immediately before that failure pair. A base-rate
    overlap neither enters the sum nor counts as a failure. Reaching the end of
    the project filter/Nyquist-backed technical domain before the failure pair
    is a hard error; there is no user BCA ceiling to raise.
- Missing/unversioned existing projects resolve to `legacy_fpvs_toolbox` v1.
  Genuinely new projects must persist
  `dzhelyova_poncet_two_consecutive_failures` v1 explicitly; they must not rely
  on the absence fallback. Unknown profiles or unsupported versions fail with
  a migration error instead of guessing.
- Adaptive non-legacy pooling is balanced and locked. First average
  participants within every declared group x condition cell. Then weight
  declared groups equally within condition, compute the local-Z spectrum
  separately for each condition, and weight declared condition Z-scores
  equally. Export each cell's participant IDs, N, within-cell participant
  weight, group weight, condition weight, and effective participant weight. An
  entirely missing declared group x condition cell blocks selection instead of
  silently renormalizing the remaining cells; the remedy is to complete the
  dataset or choose a fixed/preregistered domain. Equal group weighting is the
  declared common-selector estimand, not a claim that it is universally
  preferable to population weighting.
- Adaptive non-Legacy repeated-session projects use the separately versioned
  `participant_first_equal_group_session_condition_local_z_v1` selector
  estimand. Workbooks and frequency-domain QC are keyed by `recording_id`,
  while `participant_id` remains the pairing identity. Within every declared
  stable-group x session x task-condition cell, multiple recording observations
  are averaged within participant first, participants are averaged within the
  cell, and declared groups are weighted equally. Local Z is calculated
  separately for every session x task-condition spectrum and those cell Z
  scores are weighted equally to produce one common harmonic list for all
  recordings, groups, sessions, task conditions, electrodes, and ROIs. An
  individual missing visit remains missing and is audited; an entirely empty
  declared group x session x task-condition cell blocks adaptive selection
  rather than being fabricated or silently renormalized. Fixed/preregistered
  selection reads every available recording but performs no adaptive pooling.
  Repeated cache/provenance identity includes recording-to-participant,
  stable-group, session, source, and visit assignments plus every source
  workbook fingerprint. The single-session v2.1 pooling and fingerprints are
  unchanged.
- Non-legacy adaptive profiles select over all retained scalp electrodes by
  default or one nonempty frozen a-priori electrode mask stored with project
  state and provenance. They cannot derive their mask from mutable Stats ROIs.
  Changing downstream ROI definitions therefore does not change or invalidate
  an all-scalp/frozen selection. Dynamic ROI-union selection remains a Legacy-
  only compatibility behavior.
- Adaptive local-Z math remains locked across profiles. Candidate spacing comes
  from the immutable project oddball rate. The candidate domain is the common
  intersection of processing-owned spectral eligibility across included
  workbooks; there is no live 16.8-Hz, 40-Hz, or BCA-ceiling path. For each
  condition spectrum and eligible candidate, compute
  `(target_amplitude - noise_mean) / noise_std`. Use +/-10 FFT bins around the
  target, exclude target-1, target, and target+1, require at least four finite
  noise bins, drop distinct minimum and maximum bins even when all values tie,
  and calculate the population SD (`ddof=0`). Detection is strict `z > 1.64`.
  Never switch to workbook `Z Score` sheets, SNR, nearest-bin matching,
  inclusive `>=`, sample SD, or a different noise rule without an explicitly
  scoped statistical-method change. Candidate and BCA columns remain exact
  nominal oddball-harmonic columns generated by the locked FFT crop behavior;
  do not add a nearest-bin workaround. A target or required noise bin inside an
  effective notch is unavailable. Adaptive profiles skip that hole without
  counting it as a detection or failure; fixed/preregistered profiles preserve
  the declaration and fail rather than silently shrinking it.
- Frequency review and harmonic selection use the same registered project
  settings. Saved electrode lists and legacy field names survive normalization.
  Invalid settings block selection. Unregistered project keys cannot override
  the version 1 detection threshold or fixed-list tolerances.
- The project harmonic-cache identity includes the named profile/version,
  profile parameters, canonical group assignments, frozen/all-scalp/Legacy
  electrode scope, eligible cohort, event/preprocessing signature, exact
  source-workbook fingerprints, and the Legacy isolated-highest guard version
  when applicable. A mismatch requires Recalculate Harmonics or normal post-
  processing. Recalculation reads existing FullFFT/BCA workbooks and resumes
  selection-dependent exports; it never requires EEG preprocessing or FFT
  regeneration.
- A saved frozen mask must name the requested electrodes. Direct calls with
  different exclusions, scalp membership, groups or eligible orders use
  separate cache entries. An explicitly empty domain stops before lookup.
  Repeated-session summaries distinguish each visit within its group and
  condition.
- Within one processing-time adaptive selection, the memory-cache key and
  canonical metadata can use the workbook identities verified after frequency
  exclusions. Before publishing, Toolbox independently verifies the companions,
  current settings, reviewed release and saved selection. A changed input
  leaves the previous accepted selection and QC workbook available.
- Processing completion and explicit Settings recalculation must verify that
  the exact current fingerprint was persisted to `project.json` before
  reporting success. An in-memory selection alone is insufficient because
  downstream tools load the durable record. If manifest persistence fails,
  report a recalculation failure instead of allowing a later source-map cache
  error; an eligible in-memory hit may first repair the missing durable entry.
- Harmonic-cache identity includes the frequency-domain QC method, thresholds,
  participant/electrode exclusions, and normalized participant-condition
  cohort, but not `frequency_domain_qc.downstream_outputs_stale`. That field is
  workflow state toggled around regeneration, not a scientific input. The
  canonical selection metadata receives a deterministic
  `selection_fingerprint`; accepting an identical fingerprint leaves current
  derivatives intact, while a changed fingerprint marks the Stats-ready,
  full-audit, L2-MNE Hauk source-PSD map, and eLORETA Hauk source-PSD map
  artifacts stale before rebuilding them. Per-artifact current, stale, and
  failed state lives in processing-owned project metadata rather than in a
  tool-local interpretation. A recorded `current` state is insufficient when the
  canonical target has been removed; downstream readiness also verifies that
  the recorded file or directory still exists.
- Reviewed frequency-domain QC exclusions are applied before final harmonic selection,
  Summed BCA DV aggregation, Stats-ready export, SNR Plot ROI collection, Scalp
  Maps metric collection, and source-map input preparation. Full participant or
  recording exclusions retain their accepted scope. The experimental summed-BCA
  review screens electrodes only and permits explicit broader exclusions or
  enabled, artifact-confirmed condition-specific electrode repair. ROI amplitude
  findings and decisions are retired; managed Stats must not reconstruct them
  from historical review evidence. Projectless Stats does not run the former
  ROI cohort amplitude screen or reuse its cached reports; its compatibility
  receipt records screening as not performed. Nonfinite-DV integrity checks
  and QC-21 fixed-electrode coverage remain separate requirements for ROI
  aggregation and final release.
- `Main_App.processing.frequency_qc_exclusions` decodes saved manual exclusions
  and signed review decisions into participant, recording and condition scopes.
  The processing ledger and dataset exclusion editor use this same decoder.
  Frequency-domain QC owns applying decisions, updating the manifest and
  checking whether the saved evidence is current.
- `Tools.Stats.analysis.harmonic_selection_metadata` owns the saved adaptive
  selection, its metadata and historical formats. Calculation and metadata use
  the same frequency coordinates and legacy gap guard from
  `harmonic_selection_domain`. The processing QC reader uses the metadata
  owner to restore saved results.
- Adaptive harmonic-selection profiles must fail fast from workbook headers
  when exact nominal oddball-harmonic columns are missing. Header
  preflight happens in the Stats worker before QC screening, grand-average
  amplitude row loading, and `BCA (uV)` aggregation, so an off-grid FullFFT
  workbook should not trigger expensive downstream sheet reads.
- `analysis/dv_policy_group_significant.py` may reuse pure frequency-column
  parsing for eight ordered headers, each limited to 32,768 built-in string
  labels of at most 128 characters. Keys include every ordered label; reuse
  requires the original parser/code/defaults and built-in conversions/sorter.
  Cached tuples are immutable; callers receive detached lists. Nonfinite
  frequencies retain fresh original rows, preserving NaN equality behavior.
  Custom inputs, replaced helpers and larger headers use the original parser,
  and allocation failure falls back to direct parsing. This
  memo holds no scientific arrays or file identities, bypasses no source
  validation, and changes no harmonic profile, base exclusion, grid check,
  neighboring-noise calculation or canonical selected list.
- Managed project participant-condition exclusions are applied by the shared
  dataset index before that header preflight, so an explicitly excluded
  workbook cannot block harmonic selection while its file remains on disk for
  audit. The Settings review reads only FullFFT headers, identifies each grid
  by the exact project-oddball-rate bin index (the integer analyzed oddball-
  cycle count), and flags
  shorter or longer grids that differ from a unique strict project majority.
  Its reference uses the same completed, frequency-domain-active participant
  cohort as harmonic selection. If valid grids tie, it presents every cohort
  without guessing and does not start recalculation until the proposed included
  workbooks share one valid grid. It does not change Stats' exact-column or
  neighboring-noise rules.
- For recurring rates such as 6/7 Hz, use the verified oddball bin times the
  harmonic order on the complete zero-based FullFFT grid. The four-decimal
  column name is a display value. Keep nominal frequencies separate from
  matched labels and reject duplicate or reordered bins. At a four-decimal
  midpoint, the verified FullFFT bin may round either way. For example, bin
  240 at 250 Hz in 15,360 samples represents 3.90625 Hz. Keep its actual
  FullFFT label in the audit row and use the nominal BCA label for summation.
  Generate a fixed range's midpoint labels from the base and recurrence when
  they reproduce the project rate. Explicit frequency lists remain as entered.
- After the canonical harmonic list is selected, the `BCA (uV)` sheet must also
  contain every exact included project-harmonic column formatted as
  `{frequency:.4f}_Hz`. Do not use
  tolerance matching, nearest-column matching, or policy fallbacks for selected
  canonical harmonics; missing exact included columns are hard failures.
- Stats folder scans consume the shared project dataset index and may rebind
  the window to the manifest-owning project root
  only when the selected Excel folder belongs to that manifest-defined Excel
  subfolder. When rebinding, clear project-bound scan/results/export state so
  stale subjects, conditions, groups, and output paths do not survive.
- Repeated-session v2.2 projects never enter that participant-only folder scan.
  `ui/repeated_session_dialog.py` loads the canonical full-audit `ROI Long`
  sheet through `io/repeated_session_project.py` in a background task and
  requires canonical participant, recording, group, session, and visit fields.
  Preserve literal text cells such as `001` and `NA` when matching participants,
  conditions and ROIs. Convert numeric measures and visit indices separately.
  The GUI reports manifest-level recording-pair coverage and requires explicit
  Condition x ROI outcome selection before running inference.
- `analysis/repeated_session_contracts.py` and
  `analysis/repeated_session_analysis.py` own repeated-session inference v1.
  It requires exactly two stable groups and two ordered sessions. Within each
  declared outcome, one participant delta is visit 2 minus visit 1. The primary
  estimand is Group A minus Group B in those deltas, tested two-sided with
  Welch inference, a confidence interval, and Hedges g. One Holm family spans
  all declared outcomes; non-estimable declared tests conservatively remain in
  the family. Secondary two-sided one-sample tests of paired deltas use one
  separate Holm family across both groups and outcomes and report Cohen's dz.
- Repeated inference is complete-pair per declared outcome with no imputation,
  no cross-outcome complete-case deletion, and no model or test fallback.
  Participant-session, outcome-pair, delta, coverage, method, schema, and long-
  data frames are exported atomically to
  `Repeated_Session_Change_Analysis.xlsx`. Optional
  `days_from_baseline` is provenance only and is not a covariate.
- If phase and visit order are aligned, every repeated result and GUI surface
  must use `session/phase-at-visit` wording and disclose that phase cannot be
  isolated from order, elapsed time, repetition, practice, or habituation. Do
  not add a default saturated Group x Session x Condition x ROI screen or
  silently promote legacy cross-phase results.
- Standard FPVS Screening is a locked first-round workflow, not a general
  statistical model builder and not a substitute for a study-specific final
  analysis. Covariates, random slopes, longitudinal or nested structure, more
  than two groups, and other confirmatory questions require a planned custom
  model.
- Analysis mode is manifest-owned. A normal single-group project uses the
  single pipeline. Standard multi-group screening requires exactly two
  canonical manifest `group_id` values. Do not add an "ignore groups" or
  pair-selection shortcut; a pooled analysis requires a separately defined
  single-group project.
- Both modes freeze the QC/manual-eligible cohort, then retain every finite
  selected Summed BCA observation without imputation, provided every required
  fixed-effect cell is structurally observed. Never drop a participant to
  improve condition coverage. Export frozen and contributing participants,
  complete/partial/structurally excluded conditions, participant and model-cell
  coverage, per-cell Ns, and missing observations.
- The primary models use sum coding and a participant random intercept:
  single-group `Condition x ROI`; exactly-two-group
  `Group x Condition x ROI`. Final coefficient estimates use REML.
  Hierarchy-preserving full-versus-reduced omnibus comparisons refit under ML
  on the identical finite row set and use the asymptotic chi-square reference.
  These are not Kenward-Roger or Satterthwaite F tests.
- Positive-response screening is prespecified one-sided `greater than zero`.
  The single `response_core_cells` family spans retained Condition x ROI cells.
  Multi-group `group_response_cells` spans Group x Condition x ROI cells.
  Factorial and fitted-model contrast questions remain two-sided.
- Standard screening fixes Holm family-wise correction for the named
  `response_core_cells`, `group_response_cells`, `group_core_cells`,
  `planned_contrasts`, `omnibus_effects_strict`, and
  `anova_compatibility_effects` families. Family ID, label, size, raw p-value,
  adjusted p-value, and decision must travel together into reporting.
- There is no user-selectable analysis profile, missing-data scope, response
  direction, correction method, or strict-omnibus toggle. Compatibility
  widgets may remain hidden for API stability but cannot alter worker or report
  configuration.
- In single-group screening, the Holm-corrected LMM Condition x ROI interaction
  controls whether automatic interaction explanation is reported. Condition
  differences within ROI and ROI differences within Condition come from the
  accepted fitted LMM and must be labelled
  `LMM-derived model-estimated contrast` with asymptotic Wald inference.
  Legacy paired-t post-hocs do not control or replace this explanation.
- The exactly-two-group LMM retains the four accurately labelled
  hierarchy-preserving group-related ML likelihood-ratio block tests. "Any
  group-related effect" is a joint block test of every Group-containing term,
  not a pure Group main effect. Its decomposition rows must retain their actual
  nested formulas.
- Prespecified Group A minus Group B contrasts run from the accepted fitted LMM
  in every estimable Condition x ROI cell, even when the broader group-pattern
  family is nonsignificant. They are signed `group_a - group_b`, two-sided,
  report estimates, SEs, intervals, Wald statistics, coverage, and varying cell
  Ns, and use one global `group_core_cells` Holm family. Never infer a group
  difference by comparing within-group response significance.
- ANOVA is automatic, nonfatal, secondary compatibility evidence only. The
  single check requires one finite, unique observation in every declared
  participant x Condition x ROI cell and retains canonical
  Greenhouse-Geisser/sphericity-aware `p_reported` handling. The multi check
  additionally requires equal group sizes and uses a combined
  `response_cell = Condition x ROI` within factor. It is a broad
  `Group x response-cell` compatibility check, not a decomposition of separate
  Group x Condition x ROI components. ANOVA never gates, validates, replaces,
  or enters the primary LMM conclusion.
- Shapiro-Wilk, finite-value, sample-size, variance, residual-tail,
  convergence, and singularity checks are diagnostics. They do not select or
  replace the primary model. Robust and leave-one-participant-out results are
  optional secondary sensitivities and must not be promoted to a primary
  conclusion.
- Available-observation likelihood inference assumes ignorable/MAR missingness
  after conditioning on modeled variables. Reports must state the assumption,
  absence of imputation, and risk that MNAR exclusions can bias estimates and
  p-values. Partial repeated measures do not prove missingness is harmless.
- The participant-level sign-flip/group-label max-|t| implementation requires a
  complete participant-by-cell matrix. It is unavailable in the locked
  available-observation screening route. `analysis/resampling.py` remains a
  compatibility/test surface, not a queued optional method.
- `analysis/posthoc_tests.py` and `analysis/group_comparisons.py` likewise
  preserve legacy paired-test and Welch APIs for compatibility or detailed
  historical exports. New primary work must use `analysis/lmm_contrasts.py`.
- Harmonic-selection provenance remains part of the inference contract. A
  same-sample adaptive significant-harmonic list makes positive-response
  p-values exploratory post-selection evidence. A fixed list is treated as
  independently selected only when its provenance is explicitly attested and
  documented; there is no profile control that can change this fact.
- At a Glance keeps positive-response evidence, Condition/ROI pattern,
  supported interaction explanation, direct two-group cell differences, and
  broader group pattern separate. It uses canonical Holm-adjusted reportable
  decisions without printing a dense p-value inventory and never translates
  nonsignificance into equivalence, absence, causality, or model validation.
  Keep it short, omit inapplicable questions, name at most two positive primary
  examples, and show only concise coverage plus the workbook filename.
  Sensitivity inventories and any sensitivity disagreement remain
  detailed-workbook evidence rather than At a Glance content. Detailed Methods
  and source sheets retain estimates, intervals, effects, formulas,
  diagnostics, corrections, exclusions, frozen/contributing Ns, per-cell Ns,
  missingness, coverage, provenance, sensitivities, and source frames.
- FullSNR helpers are vectorized for speed, but must preserve the legacy
  +/-10-bin noise window, immediate-neighbor exclusion, min-bin behavior, and
  zero-division handling exactly.
- Add new analysis logic under the functional subpackage that owns it, and expose stable caller-facing surfaces through the package facade when needed.
- Run `python .agents/scripts/audit/agent_audit.py --check stats-structure` after Stats structural changes; it flags removed namespace usage and tkinter imports in active Stats code.
- Run `python .agents/scripts/audit/agent_audit.py --check stats-reporting-legibility` after Stats reporting changes; it flags oversized reporting modules and large function/class spans.
- Use focused tests around changed data transformations and exports.

## Relationship To Published FPVS Statistics

The native methods are grounded in published FPVS practice, but "grounded in"
does not mean numerically identical to every paper:

| Published precedent | Toolbox implementation | Required interpretation |
| --- | --- | --- |
| [Dzhelyova et al. (2017)](https://academic.oup.com/cercor/article/27/8/4106/3056435) and the cited Poncet-style convention evaluate condition grand spectra and stop after two consecutive harmonics fail a local `z > 1.64` screen. | The named `dzhelyova_poncet_two_consecutive_failures` profile implements that stopping convention, skips base-rate overlaps in the failure count, and sums the eligible common range through the preceding cutoff. Its multi-group extension first balances declared group x condition cells and then averages condition Z-scores equally. | This profile is publication-aligned for the stopping rule, but the balanced multi-group estimand is an explicit Toolbox extension and the local-Z search is still same-sample adaptive rather than formal across-harmonic familywise correction. |
| Published FPVS studies also use an a-priori upper harmonic or fixed included set when justified by prior work or a prespecified protocol. | `fixed_preregistered_domain` accepts an exact frequency list, upper harmonic index, or upper frequency and applies one exact common list after mandatory dynamic base-overlap exclusion. | The profile is confirmatory only when the domain was actually fixed independently; selecting it after inspecting these data does not create independent provenance. |
| No cited publication directly defines the Toolbox's one-pass greater-than-10 isolated-highest gap guard. | `legacy_fpvs_toolbox` retains equal-available-workbook pooling, fill through the highest detection, and that guard solely for numerical reproducibility of older projects. | Legacy is defensible as a versioned reproducibility policy, but it must not be reported as an exact Dzhelyova/Poncet implementation. |
| Summed baseline-corrected amplitude as the dependent variable, with Condition/Expression and ROI as within-subject factors, Group as a between-subject factor, and a participant random intercept appears in [Vandenheever et al. (2025)](https://doi.org/10.1016/j.ijpsycho.2025.113212), [Van der Donck et al. (2020)](https://doi.org/10.1111/jcpp.13201), [Vettori et al. (2020)](https://doi.org/10.3389/fpsyt.2020.00332), and [Samaey et al. (2024)](https://doi.org/10.1186/s12916-024-03610-w). | Single-group Condition x ROI and multi-group Group x Condition x ROI mixed models use Summed BCA and participant grouping. | The dependent variable and factorial mixed-model structure have direct FPVS precedent. |
| Several cited R/lmer analyses report omnibus F tests and contrasts with Kenward-Roger denominator degrees of freedom; Van der Donck and Samaey used REML-based models, and Samaey also used selected random slopes. | `statsmodels` provides final REML estimates, while the Toolbox refits explicit nested models under ML and uses asymptotic chi-square likelihood-ratio tests. | Toolbox LRT p-values are not F tests using Kenward-Roger or Satterthwaite denominator-degree-of-freedom approximations and may differ materially, especially in small samples. Report the backend and test exactly. |
| Vandenheever, Van der Donck, and Samaey used Bonferroni-adjusted planned/post-hoc contrasts; Vettori used fitted-model `emmeans` contrasts with Tukey adjustment. | Standard screening fixes Holm family-wise correction for each named family. Explanatory and direct group-cell contrasts are model-estimated from the accepted LMM and use two-sided asymptotic Wald inference. | Holm is a defensible family-wise correction and is usually less conservative than simple Bonferroni, but neither its family definitions nor the Toolbox's asymptotic Wald contrasts numerically replicate Bonferroni-, Tukey-, `emmeans`-, or Kenward-Roger-based results. |
| FPVS work also uses repeated-measures ANOVA on summed harmonics with Greenhouse-Geisser correction and Holm correction across prespecified F tests, for example [Feuerriegel et al. (2018)](https://doi.org/10.1016/j.biopsycho.2018.09.002). | ANOVA runs only as automatic secondary compatibility evidence for an exact complete matrix; multi-group compatibility additionally requires equal group sizes. The canonical Greenhouse-Geisser-aware `p_reported` and fixed Holm family are retained when it runs. | This preserves a published-method comparison for balanced designs, but ANOVA never validates, gates, replaces, or enters the primary available-observation LMM conclusion. |
| Frequency-domain reporting guidance recommends a priori ROIs, correction when multiple ROIs are tested, and maximum-statistic permutation methods for joint high-dimensional inference ([Keil et al., 2022](https://doi.org/10.1111/psyp.14052)). | The standard route uses prespecified ROI x Condition questions and fixed named Holm families. Robust and leave-one-participant-out checks are optional detailed-workbook sensitivities; participant-level max-|t| is unavailable because the current implementation requires a complete participant-by-cell matrix. | Maximum-statistic methods remain relevant published guidance for suitable complete designs, but the legacy resampling module is not a queued Standard FPVS Screening method and no incomplete-data claim is made for it. |

The anxiety study by Vandenheever et al. fitted a separate ROI x Group model
for each facial expression in an adult sample aged 18--28. The Toolbox's
unified Group x Condition x ROI model is a deliberate generalization. It
reports hierarchy-preserving group-pattern blocks separately and always runs
the prespecified fitted-LMM Group A minus Group B contrast in every estimable
Condition x ROI cell, with one global Holm family; those direct cells are not
gated by a broader interaction. It is not an exact reimplementation of the
paper's four models, Bonferroni family, or inferential backend.

For a sample aged 13--15 years, Samaey et al.'s 12--16-year-old cohort provides
an age-relevant FPVS precedent, not a validation of this sample's group
conclusions. That study had 120 adolescents, included age and gender
covariates, considered random slopes, and used a different exposure definition.
The current covariate-unadjusted group model therefore estimates an association
within the analyzed sample. It does not establish anxiety as a cause, a
developmental mechanism, a diagnosis, or generalizability to other
adolescents. If age, gender, medication, depression, recruitment site, or
another covariate belongs to the scientific question, use a prespecified
covariate model in validated external software until that model is implemented
natively.

Focused local verification:

```console
python .agents/scripts/verify.py --scope stats --tier focused
```

Run the affected tool scope as well when Stats changes cross into Publication
Maps or Plot Generator. Stats window/layout pytest-qt tests
are CI-only by default.
