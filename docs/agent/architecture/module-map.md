# Module Map

Use this as a quick orientation map before opening files. Run the relevant
audit from `docs/agent/agent-index.md` first, then use this page to choose the
next narrow file or focused document.

For acquisition expansion and processing composition, use the
[hardware, pipeline, and Studio roadmap](hardware-pipeline-studio-roadmap.md).
Current modules below are not a claim of general multi-montage production or
complete Studio interoperability.

## Main App

- `src/Main_App/gui/`: canonical GUI package for the main-window shell, settings panel, event map, menu, workspace navigation, and icon helpers, style tokens, theme, reusable widgets, operation guard, and update manager. `ui_main.py` owns landing/main page assembly; `event_map.py` owns event-map row construction, binding, Enter-key handling, and entry adapters; `icons.py`, `file_menu.py`, and `menu_bar.py` own shell navigation and menu presentation; `widgets/` owns reusable PySide6 presentation primitives, `theme.py` owns the shared FPVS palette/stylesheet helpers, `op_guard.py` owns the non-blocking GUI operation guard, `project_workflows.py` owns project open/create/load/save GUI orchestration, `processing_inputs.py` owns processing input validation, file/mode UI state, and parameter assembly, `processing_workflows.py` owns processing run start/stop/queue/finalization GUI orchestration, `post_export_workflows.py` owns GUI-side post-processing worker launch/error routing and export completion handling, `tool_workflows.py` owns settings, updates, spatial tool eligibility, and About, and `shell_status.py` owns launch reveal, GUI log routing, and embedded processing activity-page helpers; `main_window.py` is appropriately downsized and should not be targeted for further refactor unless the user explicitly scopes that work.
- `src/Main_App/exports/`: canonical export implementation and adapter surface. `post_process.py` and
  `post_process_excel.py` own post-processing and workbook generation.
  `post_export_adapter.py` bridges process/worker payloads into shared
  post-processing exports; `source_time_domain_export.py` writes the signed,
  repetition-averaged EEG Raw FIF/JSON pairs and participant commit manifests
  consumed by the current source-PSD workflow; `figure_style.py` and
  `table_style.py` own GUI-neutral publication styling. Figure-style imports
  stay lightweight; Stats-dependent workbook builders are loaded lazily through
  compatibility attributes.
- `src/Main_App/io/resource_paths.py`: resource path helper for source and frozen bundles; preserves the historical source asset root.
- `src/Main_App/settings/`: application settings and settings paths. The package initializer and `settings_paths` stay safe for standalone updater imports; `settings_manager` remains application-only and is excluded from that bundle.
- `src/Main_App/processing/`: canonical package for active EEG preprocessing and processing entry-point ownership. `preprocess.py` owns the active preprocessing implementation, `processing.py` owns the stable no-op `process_data` coordinator, `recording_discovery.py` owns raw-file and batch discovery, and `recording_registration.py` owns proposed and confirmed membership. `processing_controller.py` retains the desktop compatibility route. `preflight_qc.py` coordinates GUI-neutral raw QC; `preflight_qc_plan.py` owns condition/event sample planning and shared locked FFT-span reuse; `preflight_qc_cache.py` owns the project-local condition-aware QC cache; and `raw_channel_qc.py`/`raw_spectral_qc.py` own the versioned v1 and condition-aware v2 evaluators.
  `processing_ledger.py` also records source-derivative readiness and confines
  incremental cleanup to ledger-recorded files under the versioned derivative
  root.
  Numerical stages consume generic recording metadata and project settings;
  calibrated QC consumes an explicit qualified spatial profile.
  `acquisition_policy.py` contains compatibility imports only.
- `src/Main_App/io/`: canonical import surface for shared I/O. It owns the
  exact-column/header XLSX reader, project-aware EEG loader, EEG geometry and
  file filters. `bids_import.py` prepares/verifies project-local recording
  imports and `bids_loader.py` supplies project context for MNE loading.
  `recording_contract.py` owns the immutable generic `RecordingContract`;
  `acquisition_metadata.py` resolves hardware defaults, channel/reference/event
  semantics, capabilities, calibrated profiles, and opaque legacy provenance
  upstream of processing. `geometry_metadata.py` validates source identities
  and resolves geometry expectations for generic ledger/cohort consumers.
  `hardware_loader.py`, `brain_products.py`, and `brain_products_bvrf.py` own
  Brain Products admission and format adaptation. BVRF's lossless FIF64
  derivative is an explicit exception to standard raw EEG-BIDS; see the
  [loading contract](eeg-loading-contract.md).
  `spectral_workbook.py` owns reusable archive sessions and FullSNR window reads;
  `xlsx_xml.py` owns common XML decoding without merging reader selection policy.
  `acquisition_profiles.py` owns explicit format/device/montage/event definitions;
  `recording_inspection.py`, `unicorn_units.py`, and `unicorn_raw.py` provide the
  gated alternate-acquisition foundation. `studio_acquisition_evidence.py`
  validates read-only candidate handoff evidence, not scientific eligibility.
- `src/Main_App/projects/`: canonical owner for project model, project manager
  workflows, project metadata scanning, projects-root helpers, preprocessing
  settings normalization, canonical group/participant metadata, and the
  GUI-neutral processed-workbook dataset index consumed by downstream tools.
  `fpvs_config_import.py` imports the supported Studio config subset;
  `frequency_protocol.py` and `analysis_window.py` own the resulting protocol
  and planned-window validation.
- `src/Main_App/updates/`: canonical non-GUI updater backend for typed release
  contracts, GitHub Releases selection, installer downloads, and installer
  launch. GUI scheduling and presentation remain in `src/Main_App/gui/update_manager.py`
  and `src/Main_App/gui/update_dialog.py`.
- `src/Main_App/workers/`: canonical package for Qt workers, the process runner and compatibility processing mixin, and multiprocessing environment helpers.
- `src/Main_App/diagnostics/`: canonical owner for runtime toolbox diagnostics such as preprocessing audit summaries and event-time lock reports. It observes/reports app state and must not own repo-evaluation checks.
- `src/Main_App/Shared/` and `src/Main_App/Performance/`: compatibility module aliases only; active implementations and imports use canonical packages.
- `src/Main_App/Legacy_App/`: retired historical package. Do not recreate it.
- `src/Main_App/PySide6_App/`: retired historical package designation. Do not recreate it.

Current retirement and compatibility rules live in
[Legacy boundaries](legacy-boundaries.md); retired packages are not import owners.

## Tools

- `src/Tools/Free_Harmonic_Clustering/`: clean-room Free Harmonic Clustering
  Analysis backend plus a thin embedded default GUI. It uses canonical
  managed-project identities,
  selected-column FullFFT ingestion through `Main_App.io`, paper-specific SNR/z
  and participant L2 normalization, complete same-sensor harmonic adjacency,
  and paired or independent whole-tensor permutation inference. Its scientific
  modules remain widget-free and separate from Standard FPVS Screening.
- `src/Tools/Stats/`: active statistics UI, pipeline, analysis engines,
  reporting, I/O, and shared helpers grouped by function. Removed
  `Tools.Stats.PySide6` and `Tools.Stats.Legacy` import paths are not supported.
  The Main App exposes this UI through its optional Beta Tools section.
- `src/Tools/Plot_Generator/`: embedded SNR plot generation. The Main App
  imports the compatibility facade in `plot_generator.py`; `gui.py` owns the
  page implementation, `generation_workflow.py` launches QThread work, the
  focused `generation_lifecycle.py` owns cooperative cancel/shutdown and
  completion handling, and `worker.py` keeps `_Worker` as the QObject shell.
  Focused helpers own config, Excel input parsing, data collection, ROI/group
  aggregation, direct paired PNG/PDF publication, spectral-QC evidence, and
  line/overlay rendering. This tool does not own
  scalp maps.
- `src/Tools/Individual_Detectability/`: individual-level detectability workflow.
- `src/Tools/Sequence_Figure/`: embedded FPVS stimulus sequence figure generator.
  `renderer.py` owns widget-free image validation, stimulus-slot drawing, timing
  labels, and PNG/PDF/SVG export; `gui.py` owns the condition tabs and
  manual image-slot controls; `worker.py` keeps rendering off the UI thread.
- `src/Tools/Sensitivity_Analysis/`: embedded, project-independent, input-only
  idealized design-sensitivity calculator. `calculator.py` owns paired/one-sample t-test and one-way
  repeated-measures ANOVA power math; `lmm_simulation.py` owns reproducible
  Monte Carlo sensitivity for the supported random-intercept FPVS mixed model;
  `worker.py` keeps mixed-model fits off the GUI thread; and `gui.py` owns the
  PySide6 page. It reports minimum standardized detectable effects conditional
  on manual assumptions, not observed power or model-fit validation, and has no
  file, project, export, or Stats-pipeline integration.
- `src/Tools/Publication_Maps/`: canonical dataset/group selection,
  publication-oriented scalp-map PNG/PDF figures, finite-sensor rendering, and
  cooperative transactional generation.
- `src/Tools/LORETA_Visualizer/`: embedded 3D LORETA/source-visualization
  viewer. This is a new source-localization visualization branch, not a
  continuation of the removed `Tools.SourceLocalization` implementation.
  `renderer.py` displays base meshes and prepared source payloads only and uses
  plain alpha blending instead of VTK depth peeling for transparent mesh
  compatibility. `fsaverage_cache.py` keeps automatic fsaverage downloads in
  the ignored repository-root `.fpvs_cache/mne/MNE-fsaverage-data/` cache.
  Preserve this root `.fpvs_cache/` local dependency cache during routine
  cleanup unless the user explicitly requests cache removal.
  `source_payloads.py`, `transforms.py`, and `scalar_fields.py` are the bridge
  helpers between calculation outputs and the renderer. Project source
  calculation lives in `source_producers/`. The current normal path uses
  `project_time_domain_inputs.py` to validate committed signed derivatives,
  `hauk_source_psd.py` for exact-bin MNE source PSD and Toolbox neighboring-bin
  z scoring, and `project_l2_mne_hauk_source_psd_export.py` for project-local
  prepared payloads. Workbook-derived L2-MNE/eLORETA producers remain
  legacy/exploratory import paths. Numerical source-localization calculation
  belongs outside renderer/fsaverage/GUI code.
- `.agents/scripts/audit/agent_audit.py` and `.agents/skills/*/scripts/`: repo-evaluation and agent harness checks, not runtime toolbox diagnostics.
- `scripts/manual_diagnostics/`: developer-run project/data investigation utilities, not runtime toolbox APIs.
- `src/Standalone_Scripts/`: developer-only scratch/manual scripts. Agents
  should not read these files or use them as implementation precedent unless
  the user explicitly scopes this folder.

## Dead Or Quarantined

- Historical Source Localization/eLORETA: `src/Tools/SourceLocalization/**` is retired and must remain empty of source files unless restoration is explicitly scoped. The separate `src/Tools/LORETA_Visualizer/**` tool and its existing isolated source producers follow their local `AGENTS.md` and `ARCHITECTURE.md`.
- `src/quarantine/**`, when present: ignored historical quarantine outside
  active runtime. Its absence is valid and agents must not create it merely to
  satisfy documentation.
