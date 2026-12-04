# Rifon Experiment 2 cohort replication

The experimental Toolbox can replay 19 of the 20 participants from continuous EEG. Its spectra agree closely with the deposited amplitudes in both conditions. Participant 307’s released raw file contains an unreadable compressed block. A separately labelled downstream comparison uses 19 native spectra sets and 307’s two deposited spectra to recover the published sample size. [Paper, §3.3](https://doi.org/10.1016/j.cortex.2026.01.011) · [Study archive](https://osf.io/jxezd/) · [Participant 301 precision check](README.md)

## Run from the Toolbox

Open a Toolbox project and choose **Tools → Reproduce Published Study → Rifon**. Select the extracted archive folder, the full cohort, and both conditions. The command-line entry point runs the same installed service.

```text
python -m Main_App.validation rifon_2026 <extracted-study-folder> <project-folder> --participant all --condition both
```

The service identifies the 120 selected source files by their OSF SHA-256 digests. Participant-specific headers supply the trial selections, ICA matrices and retained components, electrode repairs, and common reference. The service follows their recorded order. Participant 308 has no applied ICA filter. Participant 313 has an empty P2 repair, which the historical Letswave operation leaves untouched. Both conditions’ native waveforms, FFTs and regional amplitudes for each readable participant are calculated before the program reads their comparison amplitudes. The early filter reconstruction remains the one qualified on five channels of 301 condition 50. The archive README describes a different filter. An original filter history or filtered continuous recording would settle that difference. [Released EEG README](https://osf.io/download/68c197fe30eb7d6fab0358be/) · [Original single-participant methods](README.md#decisions-and-filter-evidence)

## Native spectra

| Measurement | Result |
| --- | ---: |
| Readable continuous recordings | 19 of 20 |
| Conditions and retained trials | 38 spectra, 112 trials |
| Compared channel–frequency values | 42,024,960 |
| Native amplitudes within 0.000001 µV of the archive | 42,024,952 |
| Largest absolute difference | 0.00000174323 µV, participant 311, condition 50, Fp2 at 0.08333 Hz |
| Bit-identical amplitudes after rounding to the archive’s float32 precision | 33,738,596 |
| Largest difference after rounding | 0.0000000596046 µV |
| Six non-base harmonics plus the base frequency, after rounding | 19,107 of 19,152 exact; remaining 45 within one float32 step |

The spectra include 72 channels and 15,360 shared frequency bins per condition. Toolbox preserves its additional Nyquist bin separately. Both condition-50 and condition-51 outputs for 301 matched every array in the earlier Toolbox benchmark exactly.

The public 307 MAT matches the OSF file digest. Its chunk covering samples 445536–445759 (zero-based, all 73 channels) fails the embedded zlib checksum. A second download of the exact byte range returned the same compressed bytes. The other 59 raw or reference MAT files passed a full compressed-chunk check. OSF lists one version for the damaged file. The project supplies no second raw, filtered continuous or epoched 307 recording. An intact recording from the authors would permit the missing native comparison. [Raw file](https://osf.io/t2rf5/) · [File versions](https://api.osf.io/v2/files/6937fb66ec47f68594bea268/versions/)

## Published group effects

Condition 50 presents letters among digits. Condition 51 presents digits among letters. The left region averages O1, PO7 and P9. The right region averages O2, PO8 and P10. Section 3.3 reports a two-condition by two-hemisphere repeated-measures ANOVA. The archive includes uncorrected amplitudes and SPSS model syntax. The precise post-FFT bin list and noise parameters were reconstructed from the reported methods. [EEG README](https://osf.io/download/68c197fe30eb7d6fab0358be/) · [SPSS syntax](https://osf.io/download/6937fbbde8ca5093b2bea06c/)

Our initial six-term calculation used 1.2, 2.4, 3.6, 4.8, 7.2 and 8.4 Hz. Standard Toolbox correction uses the neighboring offsets ±2 through ±10 and removes one pooled minimum and maximum. At the published sample size this gave F values of 28.190, 6.040 and 4.179. They differ from the paper.

A **reference-informed sensitivity analysis** followed the paper’s main-experiment description of the first six harmonic orders with the base omitted. For Experiment 2 that leaves five terms through 7.2 Hz. Offsets ±2 through ±12 supply 22 candidates, and removing one pooled minimum and maximum leaves exactly 20 noise values. This interpretation reproduced all three printed F statistics in the mixed-input group. The target F values had already been examined. The observed agreement identifies a plausible historical recipe. The original corrected spectra or settings would confirm it.

| Endpoint | Published, N=20 | 19 native + deposited 307, F(1,19) | Native only, F(1,18) |
| --- | ---: | ---: | ---: |
| Hemisphere | 33.024 | 33.023578 | 34.967686 |
| Condition | 7.922 | 7.922270 | 7.252115 |
| Interaction | 2.594 | 2.593806 | 2.206733 |

The mixed-input p values were 0.00001544, 0.011065 and 0.123771. Partial η² was 0.6348, 0.2943 and 0.1201. These agree at the reported precision and are mathematically determined by F and its degrees of freedom. An independent sums-of-squares calculation verified the F values.

| Marginal response | Paper mean (SE), µV | Mixed-input mean (SE), µV |
| --- | ---: | ---: |
| Left hemisphere | 0.15 (0.04) | 0.14744 (0.02945) |
| Right hemisphere | 0.34 (0.05) | 0.34378 (0.04731) |
| Letters | 0.16 (0.04) | 0.16201 (0.04397) |
| Digits | 0.33 (0.05) | 0.32921 (0.04851) |

The SE check used the across-participant standard error of each participant’s marginal mean. All four means and three of the four SEs matched at the printed precision. **Left-hemisphere SE rounds to 0.03 µV in Toolbox and is printed as 0.04 µV in the paper.** The release does not specify a calculation that explains the remaining discrepancy.

## Output and verification receipts

A new run writes its results beneath the active project’s `Study Replications` directory. Each readable participant and condition has `spectra.npz`, `replay_waveform_uV.npy` and `metrics.json`. The top-level `participant_responses.csv` and `group_effects.json` use native participants. `unavailable_raw.json` documents the 307 input. The `mixed_input_group` directory explicitly identifies the source of 307’s responses. Each group file labels the reference-informed recipe alongside the initial and sensitivity estimates.

The native cohort verification run is retained locally at `D:/FPVS-QA/desktop-native-replay-30ikbdie/Study Replications/rifon_2026-cohort-50-51-20261201-005552Z-1494e9dd/report.json`. The frozen group-method reanalysis of those exact native spectra, including both noise-width and harmonic-count sensitivities, is `D:/FPVS-QA/desktop-native-replay-30ikbdie/rifon_independent_group_check.json`. Raw-file integrity evidence is in `D:/FPVS-QA/rifon-xp2-cohort/307_archive_integrity.json`. This run used Python 3.13.9, NumPy 2.3.1, SciPy 1.16.0, MNE 1.9.0 and h5py 3.16.0.
