# Experimental processing choices

Implement the staged recording walkthrough and opt-in filter, ICA and
interpolation methods on the experimental branch. Preserve established
scientific defaults, legacy hashes and native timing restrictions.

The [operator guide and methods review](../../guides/experimental-processing-choices.md)
covers published variation, the implemented choices and their interpretation.
The [method registry contract](../../architecture/pipeline-methods.md) owns integration.

## Software verification

- Each Butterworth order matched the MNE comparison. Tests measured the
  gain at cutoff and exercised annotations, resampling, QC and cache reuse.
- A generated BrainVision recording passed the normal review and export route
  with order-4 Butterworth, reviewed ICA and a manually selected three-neighbor
  repair. Both cold and cached runs preserved the 130 trigger events, including
  the onset at sample zero, after resampling. The source companions were
  byte-identical after processing.
- Native Windows Qt tests exercised step navigation, unsupported hardware,
  Save/Cancel, reopening, ICA review, and the 3D electrode picker. The
  default-output comparison with main matched 271 checks across 13 fixtures.
- A Windows mouse walkthrough reproduced a skipped reference edit in the
  repair picker. With an eight-channel synthetic recording limited to five,
  returning through Back and the sidebar now offered exactly five electrodes.
  The saved sixth-order Butterworth, keep-all ICA and three-neighbor recipe
  reproduced the expected 2 Hz amplitudes and repaired waveform after reload.
- Twenty synthetic filter, sampling and repair configurations each ran cold
  and from cache. All 130 source events survived on the expected sample grids.
  Across four additional high-rate/grid cases within that matrix, exported
  amplitudes agreed with an independent FFT to within 9 × 10⁻¹⁶ µV.

## Remaining qualification

Before promoting the new methods as validated research presets, compare
retained harmonics and artifact suppression on representative de-identified
recordings with an analyst's reference decisions. In the ICLabel-assisted
workflow, evaluate per-class performance against independent expert labels
before recommending population- or montage-specific thresholds.
