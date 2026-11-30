# MCCTR verification of ICLabel thresholds and overrides

The experimental Guided setup was exercised on seven MCCTR BioSemi recordings, using the same six conditions, source markers, electrode repairs, and 0.1–50 Hz order-6 Butterworth filter as the [preceding processing comparison](mcctr-guided-processing-sensitivity.md). The 6 Hz stimulus, 1.2 Hz oddball, 120-second analyzed intervals and 256 Hz analysis grid were held fixed. Each displayed mean gives equal weight to the six conditions within each participant and then to the seven participants.

## GUI choices and exported amplitudes

| Recipe | Suggested | Manually kept | Manually removed | Excluded | 1.2 Hz (µV) | 6 Hz (µV) | Summed oddball BCA (µV) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| ICA off (prior control) | — | — | — | — | 0.53440 | 0.60332 | 0.24167 |
| 100% thresholds, accept suggestions | 0 | 0 | 0 | 0 | 0.53440 | 0.60332 | 0.24167 |
| 80% thresholds, accept suggestions | 96 | 0 | 0 | 96 | 0.29572 | 0.50123 | 0.21093 |
| 80% thresholds, manual overrides | 96 | 7 | 7 | 96 | 0.40063 | 0.48386 | 0.16608 |

Counts are component decisions summed across recordings. BCA sums the baseline-corrected amplitudes at 1.2, 2.4, 3.6, 4.8 and 7.2 Hz. The [full-precision aggregate CSV](data/mcctr-iclabel-guided-verification.csv) also contains class counts and full-spectrum comparisons.

Three disposable project copies were saved through the visible native GUI. The first two used an inclusive 100% or 80% threshold for each of the five artifact classes and accepted all flags. At the same 80% thresholds, the third copy explicitly kept the first suggested component whenever present and removed the first component outside the suggestions in each recording. This rule was set before inspecting the scores. All three copies used exactly the same fitted model and score matrix within each recording.

At 80%, the class counts were 52 muscle, 11 eye, 1 heart, 26 line noise and 6 channel noise. The manual override changed the removed set in all seven recordings. Compared with accepting the 80% suggestions, the overrides changed the mean 1.2 Hz response by +35.47% and summed oddball BCA by -0.04485 µV.

## Verification

- The analysis used MNE-ICALabel 0.10.0 and ONNX Runtime 1.24.4. The frozen Windows executable returned all seven class scores offline using the same model weights. The model SHA-256 was `b7dc72bc3fa5960b2843fc6d5ba60add842b0a240c6371598be09b595182c04b`. Extended Infomax used average-referenced, 1–100 Hz training epochs. Fits had 57–62 components, and four of seven reached the 200-iteration limit.
- For each recording, five cutoff comparisons were recomputed from the hashed seven-column score matrix. The suggestions, overrides, final exclusion indices, classifier provenance and fit ID agreed across the visible review, reloaded project and all six native export receipts.
- In a separate real-fit GUI check, each artifact threshold was enabled individually with the other four disabled. All five controls selected exactly the components supported by their corresponding score column. The native 2,048 Hz source recordings all covered the classified fit's 1–100 Hz training passband.
- Each completed run produced 42 matched participant-condition spectra. All event samples, occurrence weights, geometry, repaired channels and frequency bins agreed. Across 41,290,368 FullFFT amplitudes per comparison, 0 differed between ICA off and the 100% arm, 41,290,368 between the 100% and 80% arms, and 41,290,368 between the 80% arms with and without overrides.
- An independent check applied the persisted MNE model and the GUI exclusion list to matched ICA-off samples. For each recording it compared eight one-second interior blocks on the fitted channels, subtracting their common reference and each block's temporal mean. These differences permit the spatial ICA projection to be tested after the common temporal filters. The largest relative RMS error between predicted and processed waveforms was 7.57e-09 over 872,448 channel-sample values per arm. All 1,709,568 corresponding status samples matched per arm.
- Each project requested seven workers. The native scheduler ran ICA recordings one at a time. The seven source recording hashes, sizes, timestamps and original project manifest matched after processing.

The test verifies GUI-to-output behavior. These recordings have no adjudicated artifact labels, so accuracy by artifact class and the effects on genuine EEG require a separate validation set.

## Applying the FPVS preset to the saved scores

Across the same seven fits (419 components), the [FPVS starting preset](../guides/experimental-processing-choices.md)
flagged 55 components for review (44 muscle, 10 eye and one heart). The earlier
80% rule across five classes flagged 96. No score in the three enabled classes
equaled 90%, so including the boundary gave the same suggestions as the paper's
strict cutoff in these recordings. This comparison reused the saved probabilities.
It measures review workload and involved no new exclusions or EEG processing.
