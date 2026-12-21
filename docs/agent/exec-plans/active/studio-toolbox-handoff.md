# Shared Studio–Toolbox handoff

Status: Active — source implementation complete; visible/installed acceptance pending.

Authorized 2026-11-10.

## Outcome and boundary

Both applications use one stable `.fpvsconfig` handoff format for setup and
completed-session exports. Application release versions remain provenance;
optional authoring features do not select another envelope revision. Historical
configs remain readable through explicit adapters. Unknown scientific meaning
must fail with an actionable compatibility error.

This work preserves internal project, acquisition-evidence, RunSpec, SessionPlan,
processing-method and fingerprint contracts. It does not change numerical
processing, infer participant/recording associations, package raw EEG, or qualify
hardware and physical timing.

## Implementation

- [x] Agree the shared format marker, integer revision, document kind, producer
  provenance and optional descriptive-metadata boundary in both repositories.
- [x] Have Studio emit one current format and normalize historical configs into
  its canonical model without per-feature envelope branching.
- [x] Have Toolbox accept the same format and historical configs, validate its
  supported scientific subset, and retain completed-session provenance and
  removed-electrode declarations without guessing canonical raw identities.
- [x] Exercise actual Studio producer fixtures through both applications,
  including completed sessions, historical files, malformed input, unsupported
  scientific semantics and optional metadata.
- [x] Update the canonical contracts and user import guidance.
- [x] Carry the recorder and chosen cap through setup, completed-session and
  whole-study handoffs to the saved processing configuration. Keep manual
  selection available for older exports with no declared cap.

## Manual version review

Accept the optional whole-study `manual_version_assignment` only for a visit
with a missing as-run version. Display the saved version and reason in cohort
review and retain the annotation when the Toolbox project is reopened.
Keep incomplete visits as review exceptions. Importing a revised Studio export
after an assignment is cleared removes the active annotation.

For visible acceptance, open the revised import review for a manually assigned
visit. Check the Version column and reason, then defer while its as-run
evidence is missing. Import the cleared revision and verify the label is removed.

## Verification and acceptance

Source verification on 2026-11-10: Toolbox project-I/O focused checks passed
1,319 tests with 14 skips and six existing synthetic BIDS warnings; GUI-focused
non-Qt checks passed 774 tests. Toolbox precommit passed 340 tests with two skips,
all audits, changed-file Ruff and compilation. Independent review found no
actionable defects. Four paired fixture copies are byte-identical across the two
repositories. Both strict MkDocs builds and changed-document relative-link checks
passed. Studio's final project-I/O focused gate passed 868 tests with three skips;
its precommit passed 5,931 tests with 33 skips, including Ruff/compilation,
Windows/Darwin mypy and GC/docs hygiene. Studio's docs-focused gate passed 13 tests.
No local Qt execution was authorized.
After deterministic fixture regeneration, the final consumer import/workflow
checks passed 92 tests with one skip; all four fixture copies remained byte-identical.

For visible acceptance, choose the cap in Studio Recording Setup, export setup
and a completed synthetic session, and import each through Toolbox's New
Project flow. Select the raw folder, then reopen Processing settings and
verify the recorder and cap. Repeat with an older file to check manual hardware
selection and review the captured cap in a whole-study import.
Cancel recording-folder selection and verify the project still requires explicit
raw registration. Unsupported designs must fail before a usable project is saved.

Canonical behavior belongs in [Project I/O](../../architecture/project-io.md);
the [roadmap](../../architecture/hardware-pipeline-studio-roadmap.md) retains the
broader integration and hardware qualification boundaries.

## Experimental Studio 4 integration review

- [x] Exercise new completed-session and whole-study documents, including two
  linked stops and a final restart. Prove receipt and project integrity with
  synthetic recordings and the actual consumer.
- [x] Reject contradictory frame counts, out-of-run markers and inconsistent
  as-run refresh evidence. Keep older missing fields and independently
  configured display targets compatible.
- [x] Check downstream marker treatment, reviewed recording identities,
  reopen and failed writes. Run the affected scopes and precommit.
- [x] Report verified differences between the compiled frame schedule and
  the requested FFT grid in reviewed visits, including clear matches.
  Preserve the analysis protocol, decisions and missing historical evidence.
- [x] Preserve Studio's valid frame −1 condition start in raw Unicorn
  evidence without admitting letter streams for FPVS processing.
  Check a partial log and invalid negative frames against a Studio export.
- [x] Recheck the visible roster at 720 by 450 and 990 by 610, including long
  condition histories and canceling a replacement EEG file selection.

The integration exercise used real Studio exports for full and compact
restarts, both serial and Unicorn protocols and two roster revisions.
Repeated imports preserved the project bytes. The tests cover deferred
execution identity and in-memory changes between preview and confirmation.
Generated BDFs exercised the named 64-channel and 8-channel readers,
preflight, cold and cached processing and spectral export. All 1,244,912
finite numerical cells agreed at six decimals. Physical recording and timing
remain separate checks. The visible cohort test included 96 runs at 125%
scaling and replacement file cancellation.

A second run through the worker used a continuous synthetic BDF with a
partial sequence, 58, a stray oddball, 59 and a complete restart. On both
recorders the unresolved occurrence blocked approval. After explicit
exclusion, all 144 amplitude checks agreed with an independent calculation
on the restarted segment within 3.46 × 10⁻¹² µV. Shifting either boundary
by one sample invalidated the prior review. The raw Unicorn reader also
accepted 273 attempts across three Studio letter streams. Their analysis
remains outside the supported FPVS protocols.

The 6 Hz timing check covered seven Studio modes, three EEG sample rates,
two window sizes and both themes at 100% and 125% Windows scaling.
Only the 59.94, 60.02 and 100 Hz schedules differed from the targets.
A 48-visit review benchmark kept identical decisions with lower median
preview and confirmation time, including a roster with 48 timing notices.

Windows source verification passed project I/O (1,882), processing
(4,117), GUI (851), the visible review and marker suites (18) and
precommit. Totals overlap. Two earlier pytest-qt runs printed a Windows
exception during event processing. The focused retries, final native
suite and two hosted review flows completed without that trace.
Recheck on the installed build.
