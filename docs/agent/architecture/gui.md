# GUI Architecture

The active desktop UI is PySide6.

The main window resolves optional tool window classes on first use. The
six deferred exports keep their public class identities and the page factories
continue to own project binding and widget reuse. The native packaged smoke
opens and reopens the embedded pages before shutting down their workers.

For a desktop change, start with [project opening and drafts](#project-opening-and-drafts),
[Settings saves](#settings-edits-and-persistence), [export completion](#export-completion-and-tool-routing),
[layout](#visual-layout-rules), or [worker signals](#worker-and-signal-boundaries).
For an action that crosses packages, the [desktop workflow guide](gui-backend.md)
links the page, backend and regression tests.

Primary paths:

- `src/Main_App/gui/`: canonical active import surface for main-window,
  settings-panel, menu, icon, style-token, theme, widget, and
  update-manager imports.
- `src/Main_App/gui/components/`: canonical shared component layer for new
  and migrated GUI surfaces. It re-exports presentation widgets and adds
  standard window/dialog shells, action rows, surface sizing, and message
  helpers.
- `src/Main_App/gui/components/review_dialog.py`: shared discard protection for
  frequency-domain, kurtosis and interpolation-burden QC review dialogs. Each
  captures its populated initial choices; Cancel, Escape and window close ask
  before discarding changed decisions, reasons, scopes or repair confirmations.
  View-only filtering does not prompt, and applying still requires each review's
  existing validation. Keep reviewing is the default and escape action.
- `src/Main_App/gui/widgets/`: shared PySide6 presentation primitives for
  reusable buttons, cards, form rows, the busy spinner, the welcome brain
  animation, and inline status widgets.
- `src/Main_App/gui/theme.py` owns the application-wide Fusion palette and
  stylesheet. MainWindow applies the saved application appearance before
  building the workspace. Light and Dark override the Qt color scheme. Auto
  follows the Qt platform scheme and responds to changes while Toolbox is
  open. The standalone updater reads the same preference without loading project
  settings. Appearance-aware page styles use `set_themed_stylesheet()`. Custom
  UI painters resolve shared tokens through `theme_color()`.
- `src/Main_App/gui/menu_bar.py` builds File, View, and Tools.
  Like Studio, it uses an ordinary Qt menu bar with NoFocus and no menu QSS
  overrides. `theme.py` retains the platform style before applying workspace
  Fusion, then applies it to the menu bar and its popups for native hover,
  transitions and keyboard feedback. With Qt’s Windows 11 default, use its
  native WindowsVista menu style and palette inside Fusion. Windows paints
  light backgrounds for these menus even in a dark workspace, so the menu bar,
  popups and submenus use the WindowsVista foreground colors. Attaching Windows11 menus to
  Fusion crashes during normal Windows startup on Qt 6.9.1.
  `file_menu.py` groups project, Settings, cache, and application actions,
  including About. View contains Home (Ctrl+1) and Experiment Library, including
  on Welcome. Tools contains default and optional beta actions.
- `shell_actions.py` owns shared Home, Settings and tool action identities.
  Native menus reuse those actions, with project validation and beta notices
  retained by MainWindow.
- `experiment_library_page.py` presents the flat public-dataset browser. Its
  `experiment_library_workflow.py` controller owns workers and guarded project
  opening. `workers.experiment_library_worker` performs anonymous discovery and
  installation through `projects.experiment_library`. Download, verification
  and setup share one inline action area. Installed receipts support offline opening.
- `src/Main_App/gui/typography.py`: canonical font family, role sizes, font
  weights, monospace font, and QSS font helpers used by the main app,
  component layer, and migrated tool windows.
- `src/Main_App/gui/op_guard.py`: non-blocking re-entrancy guard for
  GUI-triggered operations.

## Project opening and drafts

- The [project workflow module](../../../src/Main_App/gui/project_workflows.py) owns project open/create/load/save GUI
  orchestration and the confirmed active-project processing-cache reset used by
  `MainWindow` compatibility wrappers.
  Opening a locked repeated-session project uses existing registered raw paths
  rather than scanning new source files as a processing batch. Raw input issues
  remain non-blocking log notices while processed-data inspection stays available;
  analysis tools retain their own provenance and eligibility checks. Visible
  smoke: open a processed project with unequal visit counts and an extra BDF in
  a source folder; confirm it opens without a Project Data Error or false empty
  folder warning, preserves registered membership, and opens existing analyses.
  Repeat with an unavailable raw folder; starting processing must still report
  the actual source/registration issue. The [non-Qt rejected-open test](../../../tests/gui/test_project_open_failure_routing.py) checks that a failed open leaves the current project active.
- `condition_input_model.py` validates complete condition drafts for both Save
  and Start; `event_map.py` presents row errors without dropping entered values.
  `project_drafts.py` tracks condition and cached Settings changes at project
  replacement and exit. Save must finish before leaving; an asynchronous save
  keeps the current project active. Ordinary workspace navigation preserves drafts.

## Settings edits and persistence

- The [Settings panel](../../../src/Main_App/gui/settings_panel.py) retains Settings state, validation, persistence and worker
  lifetimes. `settings_preprocessing_page.py`, `settings_protocol_page.py`,
  `settings_harmonic_page.py`, `settings_experimental_page.py` and
  `settings_preferences_pages.py` construct their named pages through the existing
  panel methods. `settings_experimental_preprocessing_page.py` owns the signal,
  removed-electrode and raw-spectral subsection builders called by the Experimental
  coordinator in their original construction order. Builders attach controls and signals to the same panel; they
  neither save settings nor own a competing state model. Existing patchable
  callbacks remain on the panel, including application projects-root actions.
  [Save and rollback tests](../../../tests/gui/test_settings_save_failure.py) exercise failed writes and concurrent protocol edits.
- `settings_feedback.py` owns Settings value snapshots and inline preprocessing
  feedback. Selection-only ROI navigation is not an edit; incomplete ROI entries
  are drafts. Full saves rebase the snapshot; partial harmonic recalculation
  retains unrelated Settings edits. Invalid fields do not trap keyboard focus;
  Save selects the invalid tab and field and shows inline guidance.

## Processing and quality review

- `run_outcome_model.py` summarizes actual recording results; `run_outcome.py`
  presents the session-local last outcome and existing output/report/log actions.
  Completion retains the selected single BDF, while a missing file disables Start.
- `processing_history_label.py` shows the saved run below the Home processing form.
  A `workers.processing_history_worker` reads the opened project's bounded
  history off the UI thread; queued results are guarded by project root and request
  identity. Project opening/returning Home and processing completion refresh it.
  `processing_history_model.py` formats the local completion time and distinct
  successful participant count. Home hides absent history and identifies unavailable
  or incomplete history. This is processing recency, not downstream analysis readiness. At
  1200 × 800 verify long timestamps/counts wrap without hiding Start Processing.
- `src/Main_App/gui/processing_workflows.py`: processing run start/stop,
  queue polling, worker completion/error, and finalization GUI orchestration
  used by `MainWindow` compatibility wrappers.
- `src/Main_App/gui/frequency_domain_qc_dialog.py`: modal review dialog shown
  after condition processing and before final harmonic selection for experimental
  summed-BCA flags. Individual electrodes and Other findings sections share a
  searchable five-column list; ROI review is retired.
  The list keeps identities, conditions, targets, absolute values, and decision status visible without horizontal
  scrolling. A resizable selected-finding pane shows complete signed/absolute
  evidence, canonical group/session identity, and the existing decision choices
  with optional reasons. Review context holds screening rules, participant or
  recording summaries, and unavailable cohort-input statuses; unavailable input
  counts also remain visible above the list. Decisions stay keyed by finding
  fingerprint across selection, sorting and filtering, start undecided even with
  prior context, and pass unchanged to the existing validator. Each column header
  opens the shared `components.ColumnFilterMenu`: natural text or exact numeric
  sorting, searchable value checkboxes, Apply/Cancel, and clear-column filtering.
  Column filters combine with text search; checked header icons identify active
  filters and Clear filters resets search, column and electrode-group filters.
  Switching sections resets these filters; column menus show values for the
  current section and electrode group. Hidden findings still require decisions.
  Readiness counts distinguish missing choices, unconfirmed interpolation and
  conflicting exclusion scopes. Next needs attention follows the displayed sort
  order across all findings, switching sections and clearing filters if needed,
  and focuses the exact choice or artifact confirmation requiring attention.
  These presentation checks do not replace validation when submitting or saving.
  Unknown participants or missing
  required grouped assignments block review instead of inferring membership.
  No scientific calculations or exclusion authority belong to this presentation.
  `frequency_domain_qc_review_model.py` groups existing electrode findings by
  exact participant, recording and electrode identity across flagged conditions.
  The electrode-group selector opens an Electrode group detail tab with the full
  affected condition list and explicit Retain all / Interpolate all actions. These
  fill existing fingerprint-keyed decisions, including flags hidden by filters;
  interpolation is offered only when the project's experimental
  `condition_specific_interpolation_enabled` setting is on (default off).
  Individual electrode and whole-ROI exclusions are never offered. Existing
  whole condition, recording and participant exclusions retain their exact scopes.
  Each repair requires an explicit artifact-confirmation checkbox; the group
  checkbox confirms every listed condition and resets when the group changes.
  A large summed-BCA response alone is not sufficient artifact evidence.
  The backend applies repair before final reference and regenerates analysis;
  the dialog never repairs spectral metrics. No other participant,
  recording, electrode or unflagged condition is added to a repair. Per-finding choices
  remain editable and optional reason text is preserved in the review controls.
  Undo restores the last group's prior choices, reasons and artifact confirmations;
  a later individual decision, reason or confirmation edit invalidates it.
  The selected-finding pane explains each decision's consequences: retention adds
  no exclusion, broader exclusions include unflagged data in that scope while
  preserving processed files, and repair regenerates outputs with re-referencing
  that can change other channels. Group actions show hidden/replaced choices.
  Footer copy identifies choices as unsaved until submission and saving complete.
  The existing validator and persistence
  remain authoritative (including their existing retained-reason normalization).
  Visible smoke (Qt execution is CI-only locally): open the review at 1280x900,
  resize the dialog down to 1000x650, and verify the list and action buttons fit;
  choose decisions/reasons, sort by participant, condition and value, combine
  column filters with search, and confirm choices and evidence persist on the
  same finding. Check column-menu Apply, Cancel, Select all and Clear selection,
  zero matches, clear-column/reset, numeric ordering, and hidden attention targets.
  Inspect long evidence and unavailable-input context, use Next needs attention, then
  verify incomplete Apply is rejected and completed choices submit normally.
  Switch available sections, select one participant-recording electrode group,
  filter to one condition, and verify the group panel still lists every affected
  flag. With the experimental setting off, confirm no electrode/ROI exclusion
  or interpolation action is offered. Enable it in Settings, reopen review,
  confirm that repair is blocked until the artifact checkbox is checked, and
  verify changing groups or manual decisions requires fresh confirmation.
  Retain/interpolate the group, undo, then override one finding and verify the
  other participants and recordings are unchanged. Exercise this
  path in the registered `test_frequency_domain_qc_dialog_qt.py` CI coverage;
  pure grouping and actual bulk-action tests run in the local GUI scope.
- `src/Main_App/gui/frequency_domain_qc_handoff.py`: asynchronous accepted-review
  handoff to `FrequencyDomainQcDecisionWorker`. It keeps the main processing
  page visible, receives saved metadata on the GUI thread, and resumes the
  existing post-processing pipeline only after the save worker exits. See
  [Workers And Threading](workers-threading.md) for lifecycle and smoke checks.
- `src/Main_App/gui/participant_condition_exclusions_dialog.py`: compact FFT-crop
  exclusion review. Needs attention is the initial view when any condition has
  missing output, an invalid/different grid, or no reference. All conditions and
  selected-exclusion views plus text search keep matching rows accessible. Five
  fixed-height columns show identity, condition, cycle count, status and the
  existing exclusion checkbox; the selected-condition pane keeps full source,
  group/session/visit details and explicit recording/all-visits scope. The pure
  `condition_exclusion_review_model.py` formats brief guidance before technical
  evidence without changing FFT checks or exclusion authority. Hidden checks,
  unobserved saved exclusions, candidate defaults and new-missing unchecked
  defaults remain intact. Saving still uses the existing settings handoff and
  missing-output Processing-rerun requirement.
  Visible smoke (Qt is CI-only locally): open at 1000x650 and 1280x900, review a
  missing condition and a different crop, search/switch views, change a checkbox
  and recording/all-visits scope, and confirm the same choices survive hiding
  and revealing rows. Verify full paths and recovery guidance in the detail pane,
  no horizontal table scroll, and Cancel leaves saved exclusions unchanged.
- `src/Main_App/gui/interpolation_burden_review_dialog.py`: explicit post-processing
  retain/exclude choices with a remaining-decision count and Next needs attention.
  Incomplete Apply scrolls and focuses the first unfinished decision. This adds
  navigation only; thresholds, recording/all-visits scopes and saving are unchanged.
  Visible smoke: use a long repeated-session list at 1280x900, leave one late row
  undecided, and verify navigation, focus, footer visibility and guarded dismissal.
- `src/Main_App/gui/processing_inputs.py`: processing input validation,
  single/batch mode UI state, `.bdf` file selection, start-button readiness,
  trigger-detection placeholder behavior, and preprocessing parameter assembly
  used by `MainWindow` compatibility wrappers.
  On locked projects, new raw inputs are staged for an **Add BDF Files** review
  through `participant_review.py`. The shared dialog shows canonical
  participant/group/session identity, filenames and full-path tooltips;
  **Add Files and Continue** confirms append-only registration before normal QC
  and processing. Cancel leaves the registry unchanged and starts no processing.
  The proposal is revalidated after confirmation and a changed active project
  or failed save stops before planning. Single-file selection remains read-only
  until the same confirmation at processing start. Metadata staging does not
  load EEG samples. Visible smoke: confirm and cancel new participants and
  missing visits, verify existing assignments and outputs survive, and check
  both processing modes and the dialog at 1280x900 on Windows and CachyOS.
  Qt dialog execution remains CI-only locally.
- `src/Main_App/gui/preprocessing_qc_workflow.py`: embedded preprocessing
  data-quality review phases. It scans for BioSemi recordings that were never
  started, reviews possible removals against recording notes, offers
  participant-level hard exclusions, and reports
  suspicious findings before the processing ledger plan is chosen. Important
  user-facing instructions are first shown in modal dialogs, then the embedded
  processing activity page groups the step into "what to do now", "checks in
  this step", live status, and progress sections so users have a clear visual
  path through the scan. Editable or reviewable tables are shown only when the
  current step needs a user decision, and the main window continues
  repainting/responding during scan handoffs.
  In Step 4, **Accepted Auto flags** contains editable suggestions.
  Clear a suggestion to dismiss it. **Reviewer flagged** contains additional
  removals from the reviewer or a saved list. **Confirmed removals** combines
  both editable columns. Toolbox interpolates those channels using the remaining
  EEG channels. Auto can also interpolate a low-variance channel after its
  suggestion is dismissed. See [review decisions and actual repairs](preprocessing-contract.md#electrode-review-and-interpolation).
  For repeated visits, **Participant default** applies only where no
  recording-specific override is present. An explicit empty override also
  takes precedence.

  Visible smoke check at 1200 × 800 and 1280 × 900 with a synthetic participant
  and then repeated visits. Clear O2, add P10 under **Reviewer flagged** and
  verify **Confirmed removals** changes from O2 to blank to P10. Check scope,
  missing visits and both actions are reachable. Cancel without saving.
  Review-only findings are saved
  under the active project's
  `Quality Check/Data_Quality_Check_Review_Flags.xlsx` workbook before
  processing continues. Raw preflight results retain canonical `group_id`
  provenance, and every file/participant review table plus live scan status
  displays the manifest group label. Exclusion and removed-electrode settings
  remain keyed by globally unique participant ID. The normal scan passes the
  active project root and complete event map to the GUI-neutral worker so the
  condition-aware v3 path and its project-local cache are used. Live status
  distinguishes planning, condition/time-block scanning, exact on-bin spectral
  scanning, cache reuse, and participant completion while the progress value
  counts completed participant files. The GUI caps the displayed worker count
  at the backend's four-participant QC limit. The backend independently caps
  BDF readers and spectral evaluators at two each. Cancellation requests are
  relayed through the worker and take effect between condition reads,
  time-domain blocks, FFT channel batches, and cache writes; widgets remain
  signal consumers and never read BDF data directly.
- `src/Main_App/gui/marker_occurrence_review.py` and
  `marker_occurrence_panel.py`: Step 2 presents a compact, recording-aware
  explanation of the actual marker finding and three choices with consequences.
  Required duration comes from the declared cycles/rate; availability comes
  only from the existing proposed crop and verified candidate list. The former
  "Retain Full Occurrence" label is now **Keep planned window**, reflecting
  its unchanged fixed crop and independent-evidence requirement. No choice
  is recommended or applied automatically. Canonical group, participant,
  session, file, condition and repetition remain visible. Complete original
  sample/time/interval evidence opens on demand in a read-only **Technical
  details** dialog. The embedded panel temporarily replaces the generic status,
  checklist and evidence table and restores their visibility on decision,
  cancellation or failure. It performs no raw I/O, inference or persistence.
  Visible smoke (Qt is CI-only locally): at 1280x900, review gap, short-marker
  coverage and extra-marker cases; check all actions and explanations fit,
  unavailable windows stay disabled, Details/Close makes no decision, each
  follow-up Back returns to the same repetition, and Cancel stops processing.
  After an accepted choice, confirm the next decision and subsequent QC pages
  restore normally. CI coverage is in `test_marker_occurrence_panel_qt.py`;
  pure summary, decision and lifecycle checks run in the local GUI scope.
- `src/Main_App/gui/signal_review_model.py` and `signal_review_panel.py`:
  presentation-only Step 7 signal-review browser. The workflow attaches short
  type, condition, occurrence, and channel fields while collecting the existing
  four- or seven-column review rows; the complete original rows and workbook
  export remain unchanged. A compact tree groups items by their full recording
  identity, with text search and finding-type filters. Its resizable evidence
  pane shows the selected item's complete text. Disabled and unevaluated checks
  are assessment statuses, not detected signal problems; repeated findings are
  retained. Matching selected findings and recording/episode expansion survive
  search and type-filter changes. The browser temporarily replaces the shared
  status narrative and table, restoring their visibility on Continue, Cancel,
  or failure. A compact
  workbook action opens the exact saved active-project report through the
  cross-platform path helper and reports open/save failures inline.

## Export completion and tool routing

- The [post-export workflow](../../../src/Main_App/gui/post_export_workflows.py) owns worker launch, error routing and export completion for `MainWindow`. The [completion tests](../../../tests/gui/test_main_window_excel_popup_logic.py) cover native and Excel results. The [export contract](post-processing-export-contract.md#native-condition-results) covers publication and integrity.
- `src/Main_App/gui/tool_workflows.py`: settings-dialog, update-check, and
  about-dialog helpers used by `MainWindow`. Settings editing lives in
  `settings_panel.py` and is routed through the main workspace stack.
- `src/Main_App/gui/update_dialog.py`: user-facing update check, release-note
  preview, installer download progress, final install confirmation, and
  install busy guard.
- `src/Main_App/gui/update_manager.py`: compatibility facade for startup/manual
  update checks. It preserves debounce and pytest startup skip while delegating
  update metadata, download, and install work to `Main_App.updates` and
  `update_dialog.py`.
- `src/Main_App/gui/shell_status.py`: launch reveal, GUI log routing, and
  embedded processing activity-page helpers used by `MainWindow` compatibility
  wrappers. GUI log formatting and backend/IDE routing policy are delegated to
  `Main_App.diagnostics.log_router`.
- `src/Main_App/gui/processing_log_dialog.py`: focused modal viewer for the
  persistent Main App processing log. **Tools > Processing Log** opens the
  viewer. The activity page's **View log** button opens the same viewer while
  navigation is locked. A failed run with a recorded failure reason links to it from Home.
- `src/Main_App/gui/roi_electrode_selector.py`: focused, settings-agnostic
  BioSemi64 map presentation. It owns the scalable nose-up map, accessible
  electrode controls, active-ROI styling, and color-ring visualization for
  electrodes shared by multiple ROIs.
- `src/Main_App/gui/roi_electrode_selector_state.py`: GUI-neutral ordered
  per-ROI membership state that preserves legacy duplicates and unmapped-label
  occurrences.
- `src/Main_App/gui/roi_visual_editor_state.py`: GUI-neutral ordered collection
  state for stable draft-row identity, pair projection, partial-draft
  validation, protected built-in ROI identity, and deterministic contrast-safe
  presentation colors.
- `src/Main_App/gui/roi_settings_widgets.py`: presentation-only right-side ROI
  controls, color palette, and keyboard-order helpers.
- `src/Main_App/gui/roi_settings_editor.py`: embedded map/list coordinator that
  retains the ordered `(name, electrodes)` compatibility API consumed by
  Settings. None of the ROI editor modules reads or writes settings directly.
- `src/Main_App/updates/`: non-GUI updater backend. It owns GitHub Release
  selection, typed update contracts, installer downloads, and installer launch.
  This package must not import Qt widgets or create windows.
- `src/Tools/*/`: tool-specific embedded PySide6 pages, workers, and processing
  helpers. Active user-facing tools do not launch through standalone subprocess
  or command-line entry points.

## Workspace navigation

The main app shell uses the outer `MainWindow.stacked` widget for landing vs
application shell navigation. Inside the application shell, `workspace_stack`
switches the full-width workspace beneath the menu bar. The native window
title shows the active project name. The preprocessing page remains
`homeWidget`; the
Settings page, Standard FPVS Screening, Sensitivity Analysis, SNR Plot Generator,
Free Harmonic Clustering Analysis and Individual Detectability
are embedded in this workspace stack.

The shell has no top toolbar: the project header follows the menu bar directly.
The debug indicator uses the menu bar's top-right corner and retains the
existing Settings toggle. `Main_App.gui.icons.application_icon` loads
`assets/ToolBox_Icon.ico` for the application and main-window title bar; the
PyInstaller spec also collects this logo under the bundle's `assets/` directory.
Visible smoke: restart from source and a rebuilt Windows package, inspect the
top-left title-bar logo on Welcome, Home and Settings, and confirm no strip
separates File/View/Tools from the project header. Toggle Debug Mode, Save and
return Home; only the menu-row indicator should change. Repeat at 1200 × 800 and
Windows 150% scaling. Registered logo/layout coverage remains CI-only locally.

The Settings category list opens seven pages: **Processing**, **Protocol**, **Harmonics**,
**ROIs**, **Quality Control**, **Experimental**, and **Application**. The first
four contain project processing values, the presentation/oddball protocol,
harmonic selection/summation, and ROI definitions respectively. Quality Control
contains Dataset Exclusions. Summed-BCA thresholds live with their project
screening controls on the Experimental page.
Application presents **Appearance**, **Screening alpha**, and **Debug logging**
in one form. **Projects and cache** groups **Change Projects Folder…** and
**Clear Toolbox Cache…** below it. Experimental separates
**Preprocessing QC**, **Post-processing QC**, **Performance** and **Beta Tools**.
Preprocessing QC has flat **Signals**, **Electrodes** and **Raw-Spectral Review**
pages. Signals groups raw signal checks and kurtosis screening with its dependent
repair policies; Electrodes retains independent automatic detection and manual
lists. Raw-spectral review retains its expandable read-only thresholds.
Post-processing QC contains interpolation-burden, unexpected SNR peak and Stats
finite-value review switches on **Results**, plus summed-BCA limits and its
dependent condition repair option on **Summed-BCA Screening**. Saved limits remain
editable while screening is off so invalid drafts can always be corrected.
Each screen has a brief modal explanation. New projects explicitly
start all optional screens off; migration preserves prior choices, including a
legacy SNR-tool preference. Mandatory input/output validity checks remain active.
**Performance** contains the project-only, default-off RAM preload switch and
[recording cache preferences](cache-maintenance.md#recording-cache-preferences).
The cache section shows current retained space alongside per-recording estimates.
**Beta Tools** contains the application-wide visibility
toggle, applied after saving and restarting. The condition-specific interpolation
setting controls new repair requests; turning it off keeps previously accepted
signal repairs.
Each section has its own vertical space within the
supported workspace, including when raw-spectral details are expanded.
Settings uses the main workspace gutters and places its category list in a
dedicated column beside the page content and shared actions. A shared header
surface connects the Settings and category headings. `settings_navigation.py`
moves a teal marker between categories over 150 ms using Studio's easing. The
category and page update immediately. Programmatic navigation, hidden Settings pages,
and a disabled animation preference snap the marker into place. The Processing
card groups Guided setup with its parameters, and Protocol shows its status
above the Timing and Trigger markers tabs. Tool shortcuts and validation
continue to navigate through the existing page host.
Nested Protocol and Experimental tabs stay unframed around their section cards.
One shared Save/Cancel row applies the full Settings draft from every category.
Invalid summed-BCA input reveals its sub-tab before focusing the affected field.
Save compares harmonic, protocol, ROI and QC choices with the editor's original
values before checking for processed results. An unchanged or unrelated draft
skips the processing ledger. A draft affecting downstream results uses one
fresh lookup for its prompts and invalidation decisions. Explicit harmonic
recalculation checks again after saving its inputs.

Visible smoke: at 1200 × 800 and Windows 125% and 150% scaling, open Settings
from the shell and from a tool shortcut in Light and Dark. Click a category
and use the arrow keys to switch quickly. Check that the title updates at once
and the marker settles on the final selection. Repeat with Windows Animation
effects turned off. Make an invalid edit and verify Save selects and focuses its
field. Cancel and reopen to confirm the prior saved values. Check the
Application actions and the embedded QC and Stats surfaces in the same workspace.
Check that Quality Control opens Dataset Exclusions and that only Experimental
shows the project’s summed-BCA thresholds. In Harmonics, switch between Legacy,
adaptive and Fixed profiles to check the available electrode scopes and the
fixed overlap rule. Toggle kurtosis screening from Experimental and verify
its Processing threshold stays saved and only becomes editable when applicable.
Save Settings on a project with a custom trigger channel and reopen it.
In Standard FPVS Screening, check the Stats-ready workbook action under
Advanced and the results report after a successful run.

**Processing > Guided setup** opens the optional seven-page processing wizard.
It uses shared dialog/form components, a numbered page list, current-method
tables, and a final configuration/change review. There are no single-option
method dropdowns or additional main-window controls. Backend-owned draft and
capability policy live in `projects/pipeline_setup.py`; the dialog does not
choose scientific policy from hardware labels. Existing advanced marker maps
and Studio timing evidence survive unrelated edits.

`gui/pipeline_setup_workflow.py` requires a saved Settings/conditions draft and
an idle active project, then holds the existing navigation/start guard while
the modal is open. `gui/pipeline_setup_dialog.py` saves through a `QThread`,
blocks navigation/close only while saving, reports transaction errors in place,
and accepts only after the worker finishes. After success the normal Settings
completion path retires the page. Nothing starts processing on save.

Visible acceptance (pending locally): from the 1200 × 800 workspace, open
Settings > Processing > Guided setup for each supported hardware profile.
Check all seven pages fit, review unchanged settings, use Back/page navigation,
edit and Cancel, then edit
and Save pipeline. Reopen/restart to verify persistence. Check unsupported
controls, hardware-change confirmation, invalid cutoffs, failed save recovery,
advanced marker-map preservation and reprocessing guidance. Pending Settings
edits and active processing must block entry. Qt tests in
`tests/gui/test_pipeline_setup_dialog_qt.py` cover navigation, cancellation,
save failure/success and worker lifetime in CI.
The ROI map uses BioSemi64 anatomical labels, matching the default preprocessing
geometry. The former `10-10` ROI-preset
setting is a read-compatibility alias only; named ROI electrodes and saved custom
presets are preserved, and future saves use the `biosemi64` preset key. This does
not relabel historical processing geometry or bypass its provenance validation.
Preprocessing uses project-owned hardware controls in
`gui/settings_hardware_controls.py`: BioSemi64 keeps its locked geometry, while
confirmed Brain Products projects expose recorded/selected reference,
channel-type overrides, and supported montage choices. Hardware changes require
confirmation; the existing ROI map is still specifically BioSemi64 and does not
establish a general montage-aware ROI editor.
Visible smoke (Qt is CI-only locally): open a BioSemi project and confirm its
locked preprocessing geometry and ROI memberships. Open a confirmed Brain
Products project and check reference/montage controls and unavailable BioSemi
QC policies. Switch main/Experimental tabs to check the native gray line is
absent. Save/reopen and confirm project settings and ROI lists are unchanged.
Quality Control exposes the unified Dataset Exclusions manager, distinguishing
skipping processing from excluding already-processed data from analysis.
Changing analysis exclusions marks downstream frequency-domain outputs stale
and requires regeneration.
The exclusions dialog retains its own explicit Apply/Cancel transaction.
The project preference `kurtosis_review_auto_interpolate_extreme` (default True)
sets the initial >10 experimental checkbox for new kurtosis review decisions.
It is editable under **Experimental > Preprocessing QC > Signals**; per-review overrides and
**Apply decisions** remain authoritative. This review default does not change
existing receipts, scoring, processing fingerprints, or the precedence of
auto-all. Do not put app-level visibility or diagnostics toggles in Preprocessing.

The ROIs tab is a flat, visual-first embedded editor without an enclosing
`SectionCard`. A scalable BioSemi64 scalp map fills the left side and an ordered
list of named, color-coded ROIs fills the right. Selecting a row makes that ROI
active; pointer or Space-key activation of a map node changes only the active
ROI. An electrode may belong to any number of ROIs. Ordered color-ring segments
show those overlapping memberships, while active-row controls, checked/focus
styling, tooltips, and accessible descriptions keep the state understandable
without relying on color alone. Electrode counts remain accessible metadata;
they are not visible layout rows.

ROI names are the only normal text-entry surface. Configured labels that are
not present on the BioSemi64 map remain visible as occurrence-preserving legacy
entries with explicit removal controls; repeated labels must not be collapsed.
The only supported map is labeled **BioSemi 64** in the GUI and uses the
canonical `biosemi64` settings key. LOT, ROT, and Central are built-in ROIs:
the editor appends any missing built-in to the in-memory draft, protects the
last case-insensitive saved occurrence from rename or deletion, and keeps its
electrode membership editable. Existing row order and earlier duplicate-name
rows remain unchanged. Presentation colors, protection identity, and internal
row IDs are draft-only metadata and never enter the ROI settings schema.

The preset controls are not part of the ROI screen. Existing `[roi_presets]`
data and `SettingsManager` compatibility APIs remain intact but Settings does
not load or rewrite them. Full clears that would remove retained unmapped
occurrences require a second explicit activation. Wholly blank custom
placeholders are ignored, while partially defined rows—including an emptied
built-in ROI—block Save and focus the missing input.

All embedded ROI edits remain in memory until the outer Settings **Save** uses
`SettingsManager` and the existing harmonic recalculation/rollback workflow.
Outer **Cancel** discards the draft, and the embedded Settings page is retired
after Save or Cancel so an abandoned draft cannot survive into a later
Settings session. A worker-driven acceptance waits for both Settings worker
owners to release. The UI bridge defers cleanup during a result/error handler's
nested modal event loop, so the page and its controls survive until the handler
returns, including when shared progress-page presentation is unavailable.
Both initial harmonic and frequency-QC signatures use the persisted ROI pairs,
before missing built-ins are injected into the draft. Saving those additions
therefore uses the current frequency-QC rebuild path; it never silently treats
the added ROIs as already reviewed. The saved schema remains the ordered ROI name/electrode
pairs plus the existing montage and custom-preset keys. After a committed ROI
change or rollback, Settings refreshes the cached Stats and SNR pages
independently. SNR reloads through `Main_App.processing.roi_settings`, preserves
a still-valid selected ROI, and otherwise returns to `(All ROIs)`; active
worker requests remain snapshotted.

The Protocol tab has flat **Timing** and **Trigger markers** pages. Timing owns
rates, analysis-window inputs and their resolved previews. Trigger markers owns
the shared marker, condition table and recording-schema controls. The table
expands inside its own vertical layout and uses native table scrolling; it has
no fixed height and does not share a form row with the timing controls. One
status banner remains visible below both pages, and validation reveals the page
containing an invalid field. Sizes use Qt's logical coordinates and the shared
theme metrics, without monitor-resolution or Windows-scaling overrides.

The Protocol editor edits only the active project's versioned FPVS protocol. It
accepts a presentation rate plus either an every-N-stimuli recurrence or a
direct oddball rate that resolves to a whole-stimulus recurrence, shows the
canonical oddball rate, stores a positive expected analyzed oddball-cycle
count, and stores the project oddball marker code. New projects default to
**Duration (seconds)**. **Auto from Studio** preserves the imported planned
bound and shows the resolved duration read-only. **Cycles (advanced)** retains
explicit-cycle editing, and existing fixed-cycle projects open in that mode.
The resolved duration preview shows any complete-cycle/grid flooring before
saving. The preprocessing downsample draft participates in automatic/duration
resolution; it cannot silently reuse an old target grid. Unchanged hidden
controls do not create Settings drafts. Manual and Studio input policies are
pure adapters over the canonical project protocol, not separate FFT methods.
Existing projects without trustworthy protocol metadata show proposed legacy
rates but remain unconfirmed until the user supplies a duration or advanced
cycle count and saves
from Protocol. Marker-less v1.0 records keep their known rates and cycle fields
while requiring marker confirmation; records without a cycle count still
require one. Saving from another unchanged Settings tab leaves either
unresolved form untouched; it does not turn a
proposal into project provenance.

Visible smoke for window setup: at 1200 × 800, create a project and verify
Duration entry, use the default 6 Hz/every 5 protocol, enter 121 seconds at
256 Hz and check the 120-second preview,
change downsample, Save/reopen and Cancel/reopen. Import a Studio project and
verify Auto, marker edits retaining Auto and an explicit Advanced override.
Check keyboard access, long condition-marker names and the shared Save/Cancel
footer without page-level scrolling. Registered Qt tests cover these controls;
local Qt execution requires an explicitly approved visible environment.
Processing input validation consumes the resulting frozen project protocol,
derives the temporary numeric compatibility fields from it, and blocks before
QC when the protocol is unconfirmed, incomplete, invalid, or uses the same code
for an oddball marker and condition onset. Saving one project never changes
another project's protocol or the application-level rate defaults.

The project-specific **Harmonic Selection and Summation** card on the dedicated
Harmonics tab edits
the processing-owned method profile rather than creating a Stats-local policy.
Its profile choices and stable backend IDs are:

- **Stop after two consecutive failures (recommended)**,
  `dzhelyova_poncet_two_consecutive_failures`;
- **Fixed / preregistered harmonic domain**,
  `fixed_preregistered_domain`;
- **Significant harmonics only (exploratory)**,
  `significant_only_exploratory`; and
- **Legacy Toolbox selection**,
  `legacy_fpvs_toolbox`.

The information button beside Method profile opens the shared `ToolInfoDialog`
for the currently selected profile. Brief explanations and method-specific
publication links live in `HARMONIC_METHOD_INFO` in `settings_harmonic_page.py`.
Use the dialog for publication names. References must be
checked against primary-source methods and describe any different thresholds,
pooling, or response measures. Fixed-domain examples do not establish
preregistration. Legacy's isolated-peak guard has no verified publication
precedent. See the [comparison with published FPVS methods](statistics-tools.md#relationship-to-published-fpvs-statistics).
These are presentation changes: persisted profile IDs, versions, defaults,
fingerprints and calculations remain unchanged.

Visible smoke (Qt execution is CI-only locally): at 1080p/100% and 4K/150%,
open Settings > Harmonics, select each method, and open its information button
by mouse and keyboard. Check the matching title, brief explanation and only
that method's references; follow a publication link in the browser. Resize the
dialog down to its minimum, scroll to the last reference, and close with Close
and Escape. Confirm Save/Cancel and draft values are unaffected by reading
help. Repeat on the 1200 × 800 workspace and after moving monitors.

The card must expose only scientifically valid controls for the selected
profile. Fixed mode chooses an exact Hz list, upper oddball-harmonic index, or
upper frequency in Hz and always excludes dynamically identified base-rate
overlaps; this exclusion is displayed as a locked rule, not an optional
setting. Non-legacy adaptive modes use all retained scalp
electrodes or a nonempty frozen selection mask; mutable ROI-union scope is
available only for Legacy. The visible explanation must distinguish locally
detected harmonics from the exact included Summed-BCA list and identify
same-sample adaptive profiles as exploratory.

Applying a project method change requires confirmation and starts background
recalculation plus selection-dependent post-processing. The UI must report that
this uses existing FullFFT/BCA workbooks and does not rerun EEG preprocessing.
For a Save-triggered immediate rebuild, the embedded Settings page remains
alive and guarded in the background while `workspace_stack` shows the shared
`processing_page`. The grid audit begins with indeterminate progress; harmonic
selection and selection-dependent publication then use the normal spinner,
progress bar, phase title, step count, and status message. The processing action
is disabled and labelled as in progress because this worker has no cooperative
cancel action. A successful run closes the Settings workflow and returns Home.
The explicit **Recalculate Harmonics** action may remain Settings-local and use
its inline status banner instead of changing workspace pages.

Before either workflow starts, Settings snapshots project preprocessing, app
analysis/ROI settings, and its project cache. A validation or save failure,
failed/incompatible grid review, user cancellation of the exclusion-review
dialog, or pre-persistence selection failure restores that snapshot. A
Save-triggered activity page then returns to the still-live Settings page so
the user can review or correct the inputs. Derivative freshness is not changed
merely because the worker starts. Once a replacement selection is persisted,
Settings cannot be closed or rejected and shell navigation remains locked until
publication finishes; a publication failure returns to Settings with the new
method committed and its dependent outputs marked stale or failed. Project
switching must not retain another project's method, activity-page state, or
worker state.

ROI edits (including removals, renames, and electrode membership changes) also
invalidate frequency-domain QC, regardless of the harmonic-selection electrode
scope. Save-and-rebuild and Recalculate Harmonics route these edits through
Resume Post-processing with the saved ROI list; they must not take the
harmonic-only shortcut with old QC evidence. Once that handoff is committed,
canceling QC keeps the saved ROI edits and leaves outputs stale. Rollback of
an earlier, uncommitted settings transaction restores the visible ROI editor
as well as the saved settings. Historical QC evidence remains audit history.
The Experimental Summed-BCA Review screens individual electrodes only: it has
no ROI findings tab, ROI amplitude decisions, or cohort-relative ROI controls.
Saved ROI findings and decisions are audit-only and cannot enter the active
review, its counts, or its exclusion actions. Electrode grouping, explicit
Retain decisions, and enabled condition-specific interpolation remain available.
ROI definitions still govern normal aggregation, harmonic-profile provenance,
and the fixed-electrode coverage checks before final release.

Visible smoke: open a project with historical electrode and ROI findings and
resume post-processing. Confirm that only electrode findings are counted and
reviewable, with no ROIs tab or ROI cohort controls in Experimental settings.
Retain one electrode finding and verify the electrode-group actions and
enabled artifact-confirmed interpolation still work. Remove a temporary ROI,
save with rebuild now, then cancel review and reopen Settings; the ROI should
still be absent, and Resume Post-processing should use the remaining ROIs.
Repeat Save with rebuild later and confirm QC is marked stale. Qt behavior is
covered in CI; local checks exercise the routing without loading Qt.

The Tools menu owns the default and beta tool registrations in
`menu_bar.py`. Optional tools appear under **Tools > Beta Tools** after
enabling `tools.enable_beta_tools` in Settings and restarting.
`MainWindow._open_beta_tool` shows the beta notice once per registered tool
per app session. `shell_status.py` locks the menu during processing,
processing-cache reset, and Scalp Maps generation, then restores its prior
enabled state. The View > Home shortcut follows the same lock.

At 1200 × 800 in Light and Dark, move across File, View and Tools without
clicking: each title highlights without opening a menu. Blank space and leaving
clear hover. Open a menu and move into its popup, then use Alt, arrows and
Escape: the selected item and open title remain clear. Processing-disabled
menus must accept no commands. Registered main-window Qt smoke covers these
states; run locally only in an approved visible session.

The main window defaults to 1200 × 800 and uses that minimum for Welcome, Home,
Settings, embedded tools, and Processing Activity. Navigation preserves the
window's current size and maximized state. Stack size policies keep hidden
pages from enlarging the shell. Standalone dialogs size to their content.

`project_welcome.py` places two wide buttons directly on the Welcome background,
with **Open Existing Project** as the primary action.
**Create New Project** opens a chooser for **Import FPVS Studio Config** and
**Create Project Manually**. The chooser closes before invoking either File
action. Cancel and Escape return to Welcome. A Studio import confirms hardware,
requests a recordings folder, and opens Home when it succeeds.

Home shows **Current Project**, **Data Input Folder** and **Conditions** above a
compact input summary and the centered **Start Processing** action. A project
opens in folder scope. **Process a single file** opens the existing native
picker and switches scope only after a valid selection. **Use the input folder**
returns to batch. This choice is transient and does not modify saved project
options or condition drafts. The existing Browse action retains the group-folder
workflow for grouped projects.

`home_input_summary.py` uses a worker and the canonical read-only discovery
paths to count candidate files and group assignments. Project and scope changes
invalidate stale results. The workbook location comes from the configured
project subfolder. Previewing files does not register them, and processing start
still performs its existing validation and registration review.

Below the form Home shows available processing history and the current session's
run outcome, with **Open Output Folder** and **Review Issues** actions. Each
tool checks its inputs through the existing Tools menu actions. The
[post-Batch actions](../product-specs/fpvs-toolbox.md#after-batch-processing)
reuse those commands. `run_outcome.py` opens the workbook reported by the
post-processing worker after verifying its active artifact fingerprint.

Processing Activity puts progress above the run details and file table. Its
post-processing and QC states keep phase labels and review instructions where
they help the operator follow or decide the next step.

The Conditions strip sits under the processing controls and shows the
configured count. **Edit conditions** reveals the same live rows and source
controls at full width, with Analysis out of view while editing. The list scrolls inside the editor.
Closing it keeps the draft. Project load collapses the editor, and invalid
Save opens it and focuses the first invalid field. Source-mapped projects
show **View conditions** with their canonical catalog.

For visible acceptance, open an unprocessed grouped project at 1200 × 800 and
1280 × 900 in Light and Dark. Confirm the Toolbox title-bar icon, current project
name, matching Browse and Edit conditions widths, candidate count, group
breakdown and workbook path, and centered green-play Start Processing button.
Cancel the single-file picker, then select a recording and return to the folder.
Check that the count refreshes when changing projects or input folders, and that
Tools > Processing Log opens the same modal viewer. Check that Start Processing
returns to the center of Home after a run or cancellation.

Tab through the Welcome actions and check visible focus. Cancel the existing-project
picker, then dismiss Create New Project with Cancel and Escape. Open a
disposable project and visit Home, Settings, each embedded tool, and Processing
Activity. Check that the window size stays at 1200 × 800 and that the controls
fit without page-level scrolling. Repeat navigation after enlarging and
maximizing the window.

Exercise both project creation methods with disposable fixtures. For Studio
import, confirm hardware and select the recordings folder. On Home, check
keyboard navigation, long condition lists, invalid Save from Settings, and
last-run controls alongside the analysis shortcuts. Confirm Scalp Maps and
LORETA appear after enabling Beta Tools and restarting.
Check that the shortcuts use the same notices and output checks as Tools.
Verify that the menu bar contains File, View, and Tools and that **File > About**
opens the app information dialog. From Settings or a tool, verify that
**View > Home** and **Ctrl+1** return to Home at the current window size.

When the active project changes through create/open/import/path workflows, the
main shell must return to Home and discard project-bound embedded page instances.
Tools should be recreated from the new `currentProject` on the next tool
open so stale project roots, default folders, and settings editors cannot
survive a project switch. Sequence Figure retains its manual image/label inputs
and any running export; its cached page refreshes the project root, output
default, and result-folder action on each open. An in-flight export keeps its
original immutable specification and thread ownership through cleanup.

Main-window close is deferred during processing, finalization, queued
post-processing, a Sequence Figure export, and owned background-thread cleanup,
without waiting on the UI thread.
Visible smoke: start a disposable processing run and attempt Exit during the
run and post-processing; confirm close is refused until completion or stop
cleanup. Start a Sequence Figure export and attempt Exit and update installation;
both must be refused through thread cleanup, then allowed when idle. Follow the
tool-local project-switch smoke in `src/Tools/Sequence_Figure/AGENTS.md`.
In the condition editor, enter `1 - Faces` and `2 - Faces` (then `2 - faces`);
confirm the later row shows an output-name error and processing is disabled.
Rename the second condition to `2 - Objects`, confirm validation clears, and
verify the usual `Faces` and `Objects` output names in a disposable run.
Local Qt execution remains CI-only without explicit safe-visible approval.

## Visual Layout Rules

Default to flat forms for setup and preferences. Use section headings and
spacing to group a short set of controls. A `SectionCard` can frame a coherent
review or data surface. Do not place `SectionCard` widgets inside another visible card,
card-styled tab pane, bordered setup container, or other framed parent unless
the user explicitly requests that nested-card look.

When a screen needs tabs, splitters, or setup pages that contain subsection
cards, keep the parent page visually flat: no pane border, filled background,
or rounded outer frame around the child cards. SNR Plots uses flat forms for
plot selection, legend labels, and axis and QC options.

New or substantially revised embedded tool pages must fit the 1280 × 900
workspace without a page-level `QScrollArea`. Also check the page inside the
main window at its 1200 × 800 minimum. Its controls must remain reachable
without enlarging the shell or adding page-level scrolling. Split controls
into purpose-based tabs or progressive pages when space is tight. Tables,
log/text viewers and focused dialogs can scroll within their own bounds.

Before adding a new card-like wrapper, ask whether it communicates a distinct
top-level group. If it only exists to hold other cards or to make a tab page
look enclosed, use an unframed `QWidget` plus layout spacing instead.

## Component Layer

New and migrated GUI surfaces should import shared UI building blocks from
`src/Main_App/gui/components/`. This is the canonical component layer for
windows, dialogs, action rows, message helpers, and reusable presentation
widgets.

Canonical public import forms:

```python
from Main_App.gui import components
from Main_App.gui.components import SectionCard, make_action_button
```

Prefer `Main_App.gui.components` for FPVS-specific shells, action buttons,
action rows, section cards, subsection headers, path rows, status banners,
message helpers, window/dialog sizing, and typography helpers. `SectionCard`
titles and local subsection headings must use `SubsectionHeaderLabel` so font,
size, color, and weight stay editable from one shared component/style contract.
Direct imports from `Main_App.gui.widgets` should stay inside the component
layer or existing compatibility code unless a surface has a specific reason to
depend on a lower-level widget implementation.

Typography presentation is owned by `src/Main_App/gui/typography.py` and
re-exported through `Main_App.gui.components`. To change the global app font
family, base font size, role-specific sizes, role weights, tab fonts, navigation
fonts, header fonts, action-button emphasis, or fixed-width log font, edit the
typography role tokens and helpers there. Runtime surfaces should use
`apply_font_role()`, `font_for_role()`, or `fixed_width_font()` instead of
locally constructing `QFont`, calling `setPointSize()`, or embedding
hard-coded `font-size`/`font-weight` QSS. Style builders such as `theme.py`,
`style_tokens.py`, and `labels.py` should consume typography helpers rather
than own independent font values.

Subsection header presentation is owned by
`Main_App.gui.typography` for size/weight and
`src/Main_App/gui/widgets/labels.py` for the `subsectionHeader` widget/QSS
selector contract. Runtime surfaces should import `SubsectionHeaderLabel` from
`Main_App.gui.components`.

`Main_App.gui.components.__all__` is the public component export contract.
Changing that list is a shared-GUI API change: update component smoke tests,
keep imports side-effect free, and record the decision in the active component
layer plan.

`PostProcessingRequiredDialog` is the shared downstream-tool recovery prompt.
It explains the stale reason, states that existing processed workbooks are
reused and EEG preprocessing is not rerun, and offers **Run Post-processing**
or **Not Now**. Tools report the affected project identity and reason; the Main
App shell verifies that identity against the active project and owns the call
to the existing post-processing workflow. Tool pages must not start their own
post-processing workers.

`ActionRow` is now used by the main shell, Settings, Plot Generator, Stats,
and focused dialogs.
When migrating more action rows, preserve button labels, order, variants,
enabled states, signal connections, and object names, then add focused smoke
coverage for the touched surface.

`ToolInfoContent`, `ToolInfoDialog`, `make_info_button`, and `show_tool_info`
provide the shared modal information-dialog path for tool-level explanatory
copy. Keep the modal shell, browser/link behavior, close-button behavior, icon
button properties, and theme-facing presentation in `Main_App.gui.components`;
keep each tool's editable user-facing text in a small tool-local Python content
module. `ToolInfoTab` and the optional `ToolInfoContent.tabs` tuple provide a
backward-compatible tabbed layout for tools whose explanatory material is too
complex for one page; content without tabs retains the original single-browser
dialog.

`PathPickerRow` is used by Plot Generator and Individual Detectability.
`StatusBanner` is used by Stats and Individual Detectability.
Keep path defaults, filters, settings keys,
project-root behavior, and file-dialog Cancel no-op behavior owned by the
surface workflow; the shared widgets are presentation contracts, not I/O
policy owners.

The component contract suite in `tests/gui/test_ui_components_smoke.py` now
pins shared component imports, object names, signal emission, invalid variants,
enabled-state preservation, theme selectors, and basic layout sizing. Extend
that suite before changing shared component behavior so migrated surfaces get a
single stable contract.

Lower-level PySide6 primitives live in `src/Main_App/gui/widgets/`. Keep this
package focused on presentation-only widgets such as reusable buttons, cards,
form rows, animation widgets, the busy spinner, and inline status widgets.
`components/` may re-export these widgets so tool windows can migrate to one
stable import surface without duplicating style or geometry decisions.

The component layer is intentionally thin. It should centralize shared shell
and presentation conventions, not own backend processing, file export behavior,
project mutation, or tool-specific orchestration.

Allowed direct Qt composition:

- Use direct `QLabel`, `QLineEdit`, `QComboBox`, `QCheckBox`, `QTableWidget`,
  `QTreeWidget`, splitters, and simple layouts when the control is local and
  has no durable FPVS-specific behavior.
- Do not wrap a one-off Qt control just to make imports look uniform.
- Keep domain-specific surfaces local when they own non-reusable behavior such
  as workspace selection, color swatches, result tables, export details, or
  tool-specific logs.

Promote a local GUI pattern to `Main_App.gui.components` only when all of these
are true:

1. The pattern is duplicated in at least two surfaces, or a planned surface is
   likely to reuse it.
2. It encodes FPVS-specific styling, object names, geometry, project-path
   behavior, validation, messaging, or signal wiring.
3. It can be introduced without changing labels, defaults, processing behavior,
   generated data, persisted settings, or output formats.
4. It can be covered by locally safe contract tests or CI-only pytest-qt smoke
   coverage.
5. It does not import retired paths, start workers, touch project state, access
   the filesystem at import time, or create windows as an import side effect.

The main app shell provides the local implementation reference for existing
cards, forms, status feedback and action buttons. Reuse `set_appearance_mode()`
in `src/Main_App/gui/theme.py` and the tokens in `src/Main_App/gui/style_tokens.py`.
Use the [shared desktop direction](../design-docs/DESIGN.md) to guide visual and
interaction changes.

`src/Main_App/gui/main_window.py` has been appropriately refactored and downsized into the shell/coordinator for the main window. Do not choose it as a future refactor target just to reduce size. Further `main_window.py` refactors require explicit user direction and a concrete clarity or feature-maintenance benefit.

Shell-specific implementations live under `src/Main_App/gui/`, including the main window assembly, event-map row behavior, workspace navigation, menus, navigation icons, style tokens, and update manager. Project workflow orchestration is split into `Main_App.gui.project_workflows`, processing input orchestration is split into `Main_App.gui.processing_inputs`, processing run orchestration is split into `Main_App.gui.processing_workflows`, post-export completion handling is split into `Main_App.gui.post_export_workflows`, tool/menu action orchestration is split into `Main_App.gui.tool_workflows`, and shell feedback is split into `Main_App.gui.shell_status`, while `MainWindow` keeps public wrapper methods for actions and tests.

General GUI utilities should live under `Main_App.gui` when they coordinate UI-facing behavior. Non-GUI resource/path helpers should live under `Main_App.io`; lightweight application-settings paths belong in `Main_App.settings`.

Updater boundary:

- `Main_App.gui.update_manager` schedules startup checks and opens the update
  dialog for manual checks or installable startup updates.
- `Main_App.gui.update_dialog` presents discovery, download progress, and
  explicit install confirmation. `update_lifecycle` keeps workers alive until
  completion or cancellation; `update_install_guard` blocks handoff during
  processing, export, and QC work. The existing main-window close path is
  preserved, and no update functions are added to `main_window.py`.
- `Main_App.updates.helper_client` calls the separately packaged updater over
  a private versioned protocol. Its backend owns network metadata, cache,
  verification, installation, and restart. `updater_window` is its independent
  Update & Repair surface and uses the Toolbox theme/component adapters.
- See [updater.md](updater.md) for the shared Studio contracts, Toolbox
  adapters, install scopes, packaging, migration, and verification requirements.
- A failed check, missing asset, ambiguous asset, download failure, or launch
  failure must surface as an error/no-install state. Do not silently open the
  GitHub release page as a fallback update path.

Widgets must not own backend processing, file export behavior, project mutation, or dialog orchestration. Keep those responsibilities in GUI controllers, backend modules, workers, or tool-specific code.

## Component Boundaries

Black-box and retired paths:

- Do not add new GUI components under `src/Main_App/Legacy_App/**`,
  `src/Main_App/PySide6_App/**`, or `src/Tools/SourceLocalization/**`.
- Do not import active GUI code from those retired paths.
- If old behavior is needed for compatibility, consume it through the current
  purpose-based APIs or a thin adapter outside protected folders.

Qt import rules:

- Import `QAction` only from `PySide6.QtGui`.
- Do not introduce Tkinter, CustomTkinter, CTkMessagebox, PyQt, or mixed-toolkit
  compatibility shims in active GUI code.

### Worker and signal boundaries

- Components and widgets are presentation-only. They must not start long work,
  read or mutate worker internals, or inspect backend dataframes.
- Long-running EEG, plotting, export, statistics, and resize work must remain
  in `QThread`, `QRunnable`, `QThreadPool`, process-runner code, or the
  existing tool worker owner.
- Embedded preprocessing data-quality checks load raw BDFs in a `QThread` through
  `preprocessing_qc_workflow.py`; the review dialogs only consume completed
  scan summaries and must not perform raw loading on the UI thread.
- Automatic post-processing SNR plot/QC generation uses the Plot Generator
  `_Worker` in `QThread` and must not duplicate Excel parsing or rendering code
  in the Main App GUI.
- Workers must communicate progress, errors, completion, and reports through
  signals or existing message callbacks. Workers must not read or mutate Qt
  widgets directly.

Project-path discipline:

- Shared path components may present a path field and button, but the owning
  workflow must preserve current project-root resolution, file-dialog filters,
  default directories, settings keys, and Cancel no-op behavior.
- Project I/O must remain under the active project root or an explicitly
  user-selected path already allowed by the existing surface.
- Do not hard-code user, machine, or study paths in GUI components.

Error UX and logging:

- Prefer non-blocking inline status for recoverable validation, missing-path,
  busy, and completion state.
- Preserve modal `QMessageBox` behavior where it is already part of a
  confirmation, destructive action, or completion workflow unless the slice
  explicitly changes and tests that behavior.
- Production error paths should use structured logging with the operation name,
  relevant project/path context, and exception details. Do not add `print` or
  silent `pass` patterns.

Rules:

- Keep widgets, layouts, signals, and user feedback in GUI modules.
- For new GUI surfaces, start from `Main_App.gui.components` before adding
  local geometry, action rows, dialogs, or message boxes.
- Keep processing and file format logic in backend, worker, or tool-core modules.
- Import `QAction` from `PySide6.QtGui`.
- Do not introduce Tkinter, CustomTkinter, or CTkMessagebox imports in repo code; the active UI toolkit is PySide6.
- Do not run long work in slots on the UI thread.

Focused local verification:

```console
python .agents/scripts/verify.py --scope gui --tier focused
```

The driver runs the safe import/static checks. Main-window and dialog pytest-qt
coverage is CI-only by default; document a visible/manual smoke path for the
changed interaction. Run the GUI audit directly only as an initial diagnostic
before manually searching broad GUI folders.

For the Step 7 signal-review browser, open a project at 1280x900, reach Review
Signal Flags, and confirm the recording groups, filters, evidence pane, workbook
action, and Continue/Cancel buttons fit without page-level scrolling. Select
findings using both mouse and keyboard; check complete evidence and identity for
multiple recordings of the same participant. Search for a channel and condition,
filter by assessment status, and clear a search with no matches. Open the saved
workbook and compare its rows with the full displayed evidence. Confirm Continue
returns to the normal processing table, and Cancel followed by another QC run
does not retain the previous browser or hide the shared status/table widgets.
The registered `tests/gui/test_signal_review_panel_qt.py` owns CI-only interaction
and layout coverage; widget-free identity coverage lives in
`tests/gui/test_signal_review_model.py`.

For processing readiness changes, use a project with a declared condition that
has no start marker. In Step 3, verify that the missing condition appears
unchecked and cannot be skipped; Cancel must stop the run without saving an
exclusion. Save an intentional condition exclusion and verify a subsequent run
can complete with the existing ledger checks. Repeat with two recordings of
one participant and check the selected recording/all-visits scope. Trigger a
required post-processing failure and verify that progress and completion say
incomplete, display the concrete reason, and that opening SNR shows the same
reason. After successful core post-processing, SNR must open normally; an
optional source-map export failure must not block it. Qt execution is CI-only;
local regression checks execute the orchestration functions with widget-free
doubles plus the pure preflight and recording-condition models.

For Protocol-tab changes, the visible smoke path is: open two projects in turn,
save distinct recurrence/direct-Hz protocols, reopen each project and verify its
own values; confirm that direct-Hz entry displays the implied integer recurrence
and derived duration; save an unrelated tab in an old unconfirmed project and
verify the proposed protocol stays unconfirmed; confirm an unchanged imported
marker retains its Studio source; verify an old unconfirmed project and a new
project with no cycle count cannot start processing; and verify a marker code
matching a condition-onset code is rejected. Keep Qt execution in CI unless the
user has approved a visible local Qt session.

For Protocol layout, use 1920x1080 at 100% Windows scaling and 3840x2160 at
150%, then repeat at 125% and 200%, resize the window and move it between
monitors with different scaling. Visit Timing and
Trigger markers, enable both condition and recording-specific markers, and
use a long condition list. Verify the table scrolls to the final condition,
never overlaps the recording controls, and leaves the status and Save/Cancel
visible. Switch duration/cycle modes, save and reopen, and trigger an invalid
rate and marker to check page selection. CI covers fixed logical workspaces
and runs the Protocol geometry regression again with `QT_SCALE_FACTOR` values
1.25, 1.5 and 2; this does not replace native Windows display verification.

For Settings changes, open a project at 1200 × 800 and visit all seven main tabs,
all four Experimental sections, the three Preprocessing QC pages and both
Post-processing QC pages. Confirm
every information button opens a brief readable explanation and every label and threshold field is
readable without clipping, including all eight read-only Raw-Spectral Advanced rows,
by scrolling the category, and the bottom action row remains visible. Repeat with the supported display
scaling settings on Windows and Linux. Confirm automatic detection has only
Off and On choices, manual lists can be edited and enabled independently,
and all five summed-BCA thresholds survive switching sub-tabs, Save, and
reopen. Confirm condition-specific interpolation is off for new and older
projects, survives Save/reopen when enabled, and only allows individual
electrode repair after artifact confirmation in frequency QC.
Enter an invalid summed-BCA value, switch to Preprocessing QC, and Save:
Post-processing QC must be visible with inline guidance and the invalid field
selected. For an older project with no saved detector choice,
verify the prompt and warning fit, and saving another setting leaves the
choice pending. Change values across several tabs, Save from a different tab,
and reopen to confirm every edit persists; repeat with Cancel and confirm no
draft is saved. Check Application contains Screening alpha, debug logging, and
the project folder and cache actions. Verify Quality Control opens Dataset
Exclusions. Check summed-BCA thresholds under Experimental. Toggle the >10
review default under Experimental > Preprocessing QC > Signals, Save/reopen, and start a new
kurtosis review: confirm its initial checkbox follows the saved default, can
still be overridden for the current review, and saves decisions only after
Apply decisions. Confirm existing receipts remain valid and auto-all retains
precedence. Under Experimental > Performance, confirm RAM preloading starts off,
is disabled without a project, survives Save/reopen for that project, and Cancel
discards the draft. Verify it is absent from Preprocessing and reachable by
keyboard on the Performance page. Toggle Beta Tools in its Experimental sub-tab,
Save, restart, and confirm the Tools menu updates. All controls and the single shared footer
must fit without page-level scrolling. Qt execution remains
CI-only unless a safe visible local session is explicitly approved.

Using a disposable project, verify all optional screens off, each independently
on, and all on. Kurtosis policy controls depend only on kurtosis screening;
condition repair requests depend on summed-BCA review. Disabling the removed
detector must not disable raw-signal or raw-spectral review. Manual electrodes
and explicit exclusions remain effective. Save/reopen and Cancel must preserve
the correct choices. Change a preprocessing screen after a completed run and
confirm the rerun-Processing message; change summed-BCA/burden review and confirm
Resume Post-processing. Revisit cached SNR/Stats pages to check their displayed
QC state and next worker request follow the committed project settings.

## Source trigger maps and participant identity

`trigger_maps_dialog.py` owns the reusable Assignments, Condition maps and Review
dialog. Home commits through `trigger_maps_workflow.py`; Settings holds a detached
payload until its own Save. The model and scientific validation belong to
`projects.condition_trigger_maps`. Existing shared-map projects keep their
condition rows and marker editors. Opting in is one-way in the editor. Mapped
Home shows the canonical condition catalog without a fictional global onset
column, and the old oddball-schema entry routes to the same source-map editor.

Each recording has an explicit saved map. Group defaults affect future
registration proposals only; the bulk assignment action changes selected
recordings in the draft. The source selector bounds table width. Boundary-only
source onsets remain editable separately from analyzed conditions. Removed
analyzed conditions become source boundaries so their markers still terminate
the preceding block.

Source participant registration previews project IDs alongside source study,
original ID, group and raw file. Existing project IDs are read-only. New IDs
must be unique under case and filename sanitization; the same source-local P1
in different studies remains independent. Selection and persistence use project
IDs, never display labels. Appended recordings require an explicit source-map
choice in their registration review. Source folder inspection and atomic
registration run in a `QRunnable`; queued signals return the result to a modal
progress dialog without blocking Qt. The progress dialog stays open through
publication so a completed append cannot arrive after the caller has cancelled.
QC and exclusion tables use `recording_qc_identity.participant_identity_label`
to show source study and original ID alongside the project ID. Selection state
still uses the original canonical participant/recording keys.

Home rejects dirty Settings or condition drafts and active work. Settings checks
its saved protocol baseline under the manifest transaction before publication.
Cancel and failed save preserve both live state and disk. Scientific mapping
changes invalidate interpreted processing and downstream results. Guided setup
preserves maps and shows their summary; leave the wizard through Save or Cancel
before editing maps in Settings > Protocol.

Non-GUI checks live in `tests/gui/test_trigger_maps_model.py` and the Settings
transaction tests. `tests/gui/test_trigger_maps_dialog_qt.py` is registered for
CI. Visible smoke at 1280x900: open a legacy project, register source P1/P1 as
distinct project IDs, opt into source maps, edit differing onset/oddball codes,
and inspect boundary-only markers. Verify missing assignments and local marker
collisions block Apply; changing a group default does not reassign existing
recordings. Cancel, then Save/reopen. From Settings, Apply to Settings followed
by Cancel must discard the map draft. Open guided setup and verify its summary
and retained maps after an unrelated edit. Keep all three editor tabs and the
footer visible without a page-level scroll area. Add P2 to each source folder,
start Batch, confirm distinct proposed IDs and source maps, and verify Cancel
leaves the registry unchanged. Accept, reopen and inspect both new identities.
