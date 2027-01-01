# Cache Maintenance

Cached numerical results are disposable copies, separate from recordings,
analysis NumPy companions, exported results, reviewed decisions, and processing
ledgers. Clearing caches must not change numerical methods or output readiness.

## Recording cache preferences

**Settings → Experimental → Performance** controls retention separately for
BIDS imports, kurtosis checkpoints, and preprocessed EEG. Missing preferences
default to on. The controls save with the project and apply to the next run.
Turning a cache off bypasses its saved entries, leaves those files on disk, and
keeps the completed-output and scientific settings fingerprints valid.

With import retention off, the standard BIDS admission still validates and
loads the recording through private temporary storage. Lazy reads keep it for
the lifetime of their read context. Preloaded reads release it after loading.
Separate reads can prepare separate temporary imports during one run.
Prepared kurtosis identity uses the verified temporary import's content key
and preserves reuse across changing scratch paths. Keeping kurtosis checkpoints
off uses the initial-reference signal preview when no prepared trace is available.

The page inventories retained storage off the GUI thread, independently of the
checked state. The per-recording disk and timing figures are MCCTR estimates.
The preprocessed timing is averaged over a parallel batch measured with the
earlier cache format. Saved bytes shown on the page include files retained from
earlier runs. Removing caches is a separate action.

## Automatic QC Retention

`processing/preflight_qc_cache.py` publishes complete checksummed JSON entries.
`processing/preflight_qc_pruning.py` manages replacement within logical recording,
event, and condition-occurrence slots. Numerical settings remain part of the
cache fingerprint; a completed calculation under changed settings can replace
older entries for that same logical slot.

Only validated, unchanged entries recorded before successful publication are
eligible for deletion. A different occurrence, an excluded occurrence with no
replacement, an incomplete write, cancellation, corrupt/unrecognized metadata,
or an ambiguous source identity must not authorize pruning. Source state is
rechecked. Slot indexing handles existing valid entries once, without repeatedly
scanning all JSON evidence for every condition. Workers in one dynamic
review pool serialize raw diagnostic writes before directory creation. The
pool waits at most 250 ms for a peer, then skips caching and retains the
completed report. Namespace locks against other processes remain non-blocking
and release on exit or crash. Their files are retained.
Slot-index and payload atomic replacements allow six bounded PermissionError
attempts using the existing manifest retry schedule for brief Windows
access-denied locks. Persistent index failures still skip pruning conservatively
and preserve complete cache entries; persistent payload failures retain their
existing OSError behavior, which QC callers handle while keeping calculated
results. Publication locks, payload bytes, scientific fingerprints, and
cache-read validation remain unchanged.

## Explicit Cache Clearing

Advanced settings delegates to `gui/toolbox_cache_workflow.py` and
`workers/toolbox_cache_worker.py`. Inventory and removal run outside the UI
thread. A concrete file-count/size preview precedes removal; the dialog holds
the existing processing start/navigation guard and blocks clearing during work.

`processing/toolbox_cache.py` and `toolbox_cache_paths.py` discover only known
disposable caches in the active project, projects under the configured projects
folder, and canonical app-owned cache locations. They revalidate inventoried
files and path boundaries before removal, reject symlink/junction redirects,
retain live memory maps and publication-lock files, and report skipped or
failed items. Unregistered custom output folders are not searched. The Stats
manifest cache is separate from the accepted harmonic selection; only that
cache record is removable and the active project object must be synchronized.
The allowlist includes only recognized randomized staging names for preprocessed
metadata, detectability NPZ files, and MRI templates. Private memory-map PID
names follow the shared `io/memmap_paths.py` parser; historical PID names remain
eligible only when their process is inactive.

Downloaded anatomical templates, project settings, source recordings, analysis
companions/exports, processing ledgers, and review decisions are preserved.
Clearing saved caches does not destroy data already displayed by open tools;
reopening tools or restarting releases remaining tool memory.

Restore excluded participants through **Manage Dataset Exclusions** in Settings,
not cache clearing. Removing the final manual processing exclusion now releases
the cached manual skip on the next processing plan. Clearing cache entries
continues to preserve saved processing and analysis exclusion decisions.

## Visible Smoke (Local Qt Execution Is Not Required)

Open Settings → Application while idle and choose Clear Toolbox Cache. Confirm
the count/size and optional location details, then Cancel and verify no files
changed. Repeat with disposable test-project caches, clear them, and confirm
results/settings/decisions remain. Check Stop, missing/locked files, and busy
processing/tool states. Run QC again to repopulate caches; change one condition
or setting and confirm only replaced logical entries are pruned.
