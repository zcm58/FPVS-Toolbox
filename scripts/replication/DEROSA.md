# De Rosa et al. (2022) · Frequency-based neural discrimination

The native De Rosa replay starts with the authors’ uncorrected FFT amplitudes, before noise subtraction, harmonic summation or statistical analysis. Each deposited condition MAT contains the 29 analyzed participants, all 128 BioSemi channels and 7,681 frequencies from 0 to 128 Hz. The sampling rate was 256 Hz and each epoch contained 15,360 samples (60 seconds). The source has already undergone the authors’ channel and ICA review, epoching, rereferencing, trial averaging and FFT. [Paper](https://doi.org/10.1016/j.cortex.2022.01.005) · [Study archive](https://osf.io/tcrq8/)

## Run in Toolbox

1. Download **Pseudofonts.mat**, **Nonwords.mat**, **Pseudowords.mat** and **Words.mat** from the [processed frequency data](https://osf.io/pcvxe/). Keep them in one study directory. To run the two additional independent comparisons, include **SbjxCondxHarmonicxElectrode_data.txt** from that dataset and **Summed_BaselineCorrectedAmplitudes.txt** from the [ROI analysis archive](https://osf.io/6agtx/). Each file may appear once within the selected directory or its subdirectories.
2. In an active Toolbox project, open **Reproduce published study**, choose **De Rosa · Words and letter strings**, select the study folder and run the full cohort. A single participant index refers to the deposited matrix (1–29). The archive does not establish a mapping to raw BDF filenames.
3. In the completed project output, `harmonic_amplitudes_uv.csv` contains native results for every electrode. `roi_responses.csv` contains one summed response per participant, condition and region. Full-cohort output includes one-sample tests with mean amplitudes and 95% confidence intervals, repeated-measures ANOVAs and six paired base-condition contrasts with Bonferroni correction. `spectral_agreement.csv` reports discrepancies for each condition and frequency, and `report.json` records checksums, participant indices and available comparisons.

## Validation

| Check | Native result |
| --- | --- |
| Complete cohort | 29 participants × 4 conditions × 128 electrodes |
| BCA against the independently saved MATLAB matrix | All **113,705,984** comparable amplitudes exactly equal. Maximum and RMS difference **0 µV**. |
| Target-electrode reference table | 114,688 values across 28 analysis indices. Maximum difference **5.11 × 10⁻¹⁵ µV** against the eight frequencies specified by the paper. |
| Summed regional responses | All **348 of 348** equal at the ROI table’s five significant digits. Maximum difference before rounding **0.000034712 µV**. |
| Base condition effect | Greenhouse–Geisser F(2.119, 59.320) = 3.130, p = 0.04825, matching the reported F = 3.13 and p = 0.048. |
| Oddball response | All eight condition-by-hemisphere one-sample tests found a positive response (each two-sided p < .05). Condition F(3, 84) = 1.243, p = .29937. Hemisphere F(1, 28) = 0.441, p = .51229. Interaction F(3, 84) = 2.343, p = .07885. |

Toolbox reads `Y_all` for computation and `BC_all` for comparison. It skips the immediately adjacent bins, pools offsets 2–11 on both sides, removes the first occurrence of the minimum and maximum, and takes the mean in source order at the input’s single precision. For each ROI, it averages electrodes at each frequency in double precision and sums the four oddball frequencies (1.2, 2.4, 3.6 and 4.8 Hz) or four base frequencies (6, 12, 18 and 24 Hz). The replay consumes neither reference table as processing input. [Authors’ frequency analysis](https://osf.io/52ebs/) · [Authors’ ROI method](https://osf.io/a5tmv/)

### Differences in the source

- The electrode table omits analysis index 4. Its four higher-frequency rows are labeled **7.2, 14.4, 21.6 and 28.8 Hz**. Taken literally those labels differ from the computed amplitudes by up to **3.093 µV**. The rows match the **6, 12, 18 and 24 Hz** base harmonics specified by the article and the ROI code. The report retains both labels and both comparisons.
- The released spectral routine fills the first 11 and final 12 bins with zero. One of those upper bins (127.81667 Hz) has a complete mathematical noise window. Toolbox records its calculated result separately from the jointly computed range. Its largest absolute difference from the zero placeholder is **0.00011285 µV**. None of the eight targets lies in this region.
- The public manuscript’s oddball ANOVA text lists some F, degrees-of-freedom and p combinations that disagree with the data and with each other. For example, it pairs an interaction F(3, 84) of 2.343 with p = .7885. That statistic gives p = .07885, also recovered from the participant responses. Both exceed .05. [Authors’ public manuscript, section 3.2.1](https://iris.sissa.it/retrieve/handle/20.500.11767/127729/152174/DeRosaKtorietal_OSF.pdf#page=13)

### Raw EEG and ordinary project processing

The public raw component lists 30 BDF files. The original instructions require manual channel rejection and manual ICA component removal. The reviewed subject datasets, participant-level decisions and fitted ICA matrices were absent from the archived preprocessing code and data listings. The provided `ChanLocsInt.set` is a channel-location template (128 channels, 129 samples, no ICA weights). In a separate source check, raw `01.bdf` matched the OSF SHA-256 and opened with 129 channels, 740,864 samples and a 256 Hz sample rate. Its low-byte Status channel contained five occurrences each of analysis triggers 11, 21, 31 and 41. This verifies raw admission and event presence for that recording. Exact raw-to-FFT replay would require the missing review artifacts. [Preprocessing instructions](https://osf.io/t8vn4/) · [Raw data](https://osf.io/pcvxe/)

For other supported project recordings, **Guided Pipeline Setup → Spectra** offers both **Undoubled magnitude · |FFT|/N** and **De Rosa et al. · trim the pooled minimum and maximum**. The former gives half the amplitude of the Toolbox default on the same waveform. Both published and ordinary analyses use the same native baseline calculation. The original normalization and harmonic list remain separate choices in ordinary projects. The published protocol has fixed ROIs and harmonic lists. Its validation covers the 60-second ROI analysis. Bayes factors, spatial clustering and supplementary 30-second windows were outside this comparison.
