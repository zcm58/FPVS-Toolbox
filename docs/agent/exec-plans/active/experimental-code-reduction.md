# Experimental code reduction

The branch `experimental/toolbox-code-reduction` starts at `9814909c`.
Use a separate checkout at that commit to repeat the first comparison.
For each later round, record the reference and candidate commits, run the same
inputs on both, and count tracked production Python lines under `src/`,
excluding `Standalone_Scripts/`. Count new helper modules in the candidate.

Round two uses the first qualified experiment, `ab692acc`, as its second
reference. Run the comparison once against main at `9814909c` and once against
a checkout of `ab692acc` to detect drift from either reference.

## Run the comparison

From the experimental checkout, use the same Python environment for both
revisions. Install the pinned Toolbox test dependencies if needed.

```console
python scripts/manual_diagnostics/compare_refactor_outputs.py --baseline ../FPVS-Toolbox-Repo
python .agents/scripts/verify.py --scope repo --tier precommit
```

The comparison runs in temporary projects. For BrainVision it checks the source
recording files, native result manifests, complete metrics and spectra archives,
and decoded samples from the preprocessed and source-ready FIFs. It checks
channel order, channel types, first sample and sampling rate. Each fixture
runs once from scratch and again using its cache. It also compares cortical and
volumetric source-map files, seeded sign-flip and label-shuffle results, progress
callbacks and QC-released BCA values. Round two adds FullFFT workbook inputs
for both source aggregation orders, FHC publication bundles, project metadata
migrations and selection, and additional statistical inference cases.
The Settings, runner and LORETA ownership pass uses `021451a0` as its immediate
reference. Compare recording geometry, event summaries, analysis spans and QC
evidence passed downstream for both cache states. Separate regressions cover
Settings retrying after a missing or damaged manifest is restored, preserving
legacy trigger assignments during migration, recovering from unreadable repair
snapshots, and MRI export and preview choosing the same automatic planes for
the exact selected summary.

The next ownership pass starts at `ffaba80f`. Exercise recording discovery
through confirmed registration, opening the new project, saving a channel
review and repeating it. Compare the saved assignments, receipts, run settings
and downstream stale flag. For harmonic selection, compare the exact metadata
and fingerprints across all four profiles and the prior saved schema. Exercise
both reviewed and unreviewed frequency exclusions. For Individual Detectability,
export the same two participants twice and compare PDF, PNG and cached array
bytes, including an above-threshold and a below-threshold participant. The
comparison fixes the PDF creation date. The FHC comparison covers single runs,
repeated-session batches and analysis plans, including ordered file checksums.

Failure-path regressions exercise manifest writes denied after review or raw
registration, a project change during review, and a failed FHC report before
publication. A later save must preserve only accepted decisions and membership.
Canceled or failed exports must clean up their staging directories.

The save and reader ownership pass starts at `9270c00a`. Compare matched
recordings, workbook order, duplicate diagnostics and overlapping QC exclusions
for a repeated-session project. Compare the returned result, messages and phase
order when a current harmonic selection resumes. Failure tests exercise denied
manifest writes and retries, a cancellation during Stats export, invalid fixed
scalp-map ranges, and the number of header reads when processing one recording.

The command exits with a failure if the
outputs differ or a required stage fails. A matching result
qualifies the exercised cases. When trimming another workflow, add an input
that reaches the changed behavior and run its focused verification gate.

## Try the desktop build

Launch `python src/main.py` from each checkout with the same environment.
Use a disposable copy of the same project for each run and give each checkout
its own `FPVS_CONFIG_HOME` if saving preferences. For the packaged version,
run the **Windows release acceptance** workflow on the experimental branch and
use its qualified installer artifact on a disposable Windows machine. It uses
the regular Toolbox installer identity.
