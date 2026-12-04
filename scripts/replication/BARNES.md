# Barnes word and face detection

## Normal Guided setup

1. Extract the public EEG archive. Create a single-group BioSemi project and select the extracted EEG folder.
2. Choose **File → Import trial recordings → Barnes et al. (2021)**. Review the 87 BDF files, participants, conditions, repetition numbers, onset codes and source banks. Register the trials. The nine P06 headers expose banks A–H. The study uses the first 64 electrodes, A1–B32, in every recording.
3. Open **Settings → Processing → Guided setup** and apply the Barnes trial-file preset on **Recording setup**. Review the 0.1–100 Hz Letswave FFT filter with 0.01 and 1 Hz transition widths, the scalp-average reference, and the onset-relative linear sampling method. The target grid starts two seconds and one native sample after marker 255, with 14,999 samples at 250 Hz. The preset leaves ICA and electrode repair off and selects the undoubled amplitude FFT. The controls remain editable.
4. Save the setup and click **Start Processing** in Batch mode. Each participant-condition result contains the FFT of three averaged repetitions. The completed-run receipt lists the original files and native sample coordinates.
5. Choose **File → Export regional SNR → Use Barnes regions and noise → Export regional SNR**. The archive averages oddball SNR across 2, 4 and 6 Hz in each posterior region. It uses 10 Hz at Oz for the base response. The export includes the participant and group tables and the settings used to generate them.
6. To test the paper's alternate interpretation on the same processed spectra, reopen the regional export and choose **Use article noise and rank**. This uses ten noise bins on each side after skipping the adjacent bin, removes the largest pooled noise value, and ranks regional local Z against the remaining flank competitors. Each export writes a separate folder.

The raw archive SHA-256 is `aececf2012ef2e3d328be46adc68f10ad727fc568e54e84c71a3df449311bf98`. Numerical author spectra and individual numerical response tables were unavailable in the public archive. Two comparisons answer different questions. The first reconstructs the archived method independently from the BDF files in MATLAB R2024a using [Letswave 6 revision 6bcf1b1](https://github.com/NOCIONS/letswave6/tree/6bcf1b19e9f772fe582a8275bb70e7d74cc8a317). The second compares GUI outputs with the numbers in the [published article](https://doi.org/10.3389/fnins.2021.602798) and its [supplement](https://doi.org/10.3389/fnins.2021.602798.s001).

### Replaying the independent check

Run `barnes_letswave_reference(letswave, manifest, output_dir, raw_root)` in MATLAB with this directory on the MATLAB path. Supply the pinned Letswave source, the [reference roster](validation_results/barnes_guided_trials.csv), an empty output directory, and the extracted folder containing `sub02`. Run `barnes_letswave_regional(letswave, output_dir)` to compute independent regional SNR using Letswave's own noise routine. The GUI processing run uses neither reference script.

Run `barnes_guided_compare.py PROJECT GUI_SNR_REPORT MATLAB_OUTPUT AUTHORS_BIOSEMIPREPROCESS_M COMPARISON_DIR` with Toolbox on the Python path. Use `--article-report GUI_ARTICLE_REPORT` for the separate article interpretation. It pairs electrodes using the authors' released channel list and checks every shared bin, the regional responses, individual ranks and both published group tables. The Toolbox FullFFT retains an additional positive bin for an odd sample count. The archived Letswave half-spectrum ends one bin earlier.

For 74 of 87 trials the archived intermediate window from −2 to +64 seconds fits as written. For 13, the raw recording lacks some unused padding. The MATLAB comparison shortens that padding in whole seconds, preserving the phase of the sampling grid, and uses the complete analysis interval in every case. This affects 8 of 29 averaged spectra. The public materials do not establish how the authors handled those trials.

### Results from the ordinary GUI

The comparison covered all 29 available spectra, 64 electrodes and 7,499 shared frequencies from DC through 124.975 Hz. Across 13,918,144 amplitudes the largest absolute difference was **3.264 × 10⁻⁹ µV** and the root-mean-square difference was **4.156 × 10⁻¹² µV**. The largest occurred at CP1, 49.8867 Hz in P02 large words, where the reference amplitude was 2,222.94 µV. The GUI's additional positive bin is at 124.9917 Hz. Across 87 participant-condition-region responses, the maximum absolute SNR difference was **3.667 × 10⁻¹¹**, with **87/87** identical individual rank decisions. [Machine-readable comparison](validation_results/barnes_guided_summary.json) · [Every participant-condition spectrum](validation_results/barnes_guided_cells.csv)

All nine comparisons in Tables 1 and 2 agreed on significance at .05. The public data reproduced four of forty positive individual word tests, distributed 1 left and 0 right for original words, and 2 left and 1 right for large words. The available nine face participants showed bilateral detection. Some numerical findings differ beyond rounding. For left large words the GUI gave median SNR 1.216, V = 43 and p = .06543. The article reported 1.22, V = 41 and p = .19. For right large words the GUI SD was 0.266 and the paper reported 1.59. There is no archived numerical participant table to resolve these discrepancies. [All nine group comparisons with the paper](validation_results/barnes_guided_groups.csv)

The archived instructions select the Letswave FFT defaults. The reference implementation uses undoubled `|FFT|/N`. The dedicated Barnes replay now uses that scale as well. Earlier dedicated Barnes exports used doubled positive-frequency amplitudes. Their SNR ratios and individual ranks are invariant to that factor.

The editable **Barnes · original trial recordings** preset reproduced the independent comparison above. Changing only the FFT normalization in Guided setup doubled all 13,920,000 exported amplitude values exactly across the 29 spectra, including the extra positive bin. All 87 regional rank decisions stayed the same. Each result's FFT metadata identified the original preset version and the single changed setting.

The independent read-only audit also verified the 87 raw files against the archive, the native trigger samples and epoch bounds, the 29 result manifests and their 58 data companions. The verification workstation used Windows 11, Python 3.13.9, MNE 1.9.0, NumPy 2.3.1, SciPy 1.16.0 and PySide6 6.9.1. The visible run created the project, imported the data, saved Guided setup, started Batch processing and exported the regional analysis using ordinary GUI controls. Reopening the project and rerunning it reproduced the comparison.

The **article noise and rank** GUI export changed one of the nine group significance decisions. For left large words the median rose to 1.258, V to 45 and the one-sided p-value fell to .04199. The independent MATLAB calculation with these settings matched all 87 GUI rank decisions, with maximum errors of 3.09 × 10⁻¹¹ in SNR and 7.46 × 10⁻¹¹ in local Z. At the individual level the alternative produced seven positive word tests (2, 1, 3, 1), compared with the published four. For the published large-word V statistics of 41 and 32, the exact no-ties two-sided p-values are .19336 and .69531, which round to the printed .19 and .70. The table states a directional hypothesis. Without individual author outputs, the original ranking and test settings cannot be determined uniquely. [Article-interpretation group results](validation_results/barnes_guided_article_groups.csv)

### Dedicated study tool

Run **Tools → Reproduce Published Study → Barnes** on the extracted `eegdata.zip`. The production workflow reads the original 64-channel BioSemi BDF trials, reconstructs the 14,999-sample analysis period at 250 Hz, averages three repetitions per condition and computes the amplitude spectrum. [Study and methods](https://doi.org/10.3389/fnins.2021.602798) · [Public trial recordings and analysis recipe](https://osf.io/hkz75/) · [Independent supplementary results](https://doi.org/10.3389/fnins.2021.602798.s001)

The published analysis included ten participants. The only public version of the EEG ZIP lacks all three face trials for participant 02. The two word conditions contain all ten participants and the face condition contains nine. The archive has an aborted, one-second recording for participant 07’s second original-size word trial. Its explicitly labelled replacement contains marker 255 and the complete trial. The service checks the SHA-256 of every selected BDF. A complete available-data run reports 87 trials.

## Published and recomputed results

The versioned Letswave 6 source and the authors’ archived instructions agree on offsets 2–10 on each side of a target, pooling the bins and removing one minimum and one maximum. The article describes 19 retained neighbors and removing only the highest bin. The production run exports separate word and face results for that interpretation, using ten bins per side after skipping the immediately adjacent bin. Both analysis versions use the same raw recordings, FFT and ROIs. [Contemporary spectral noise implementation](https://github.com/NOCIONS/letswave6/blob/6bcf1b19e9f772fe582a8275bb70e7d74cc8a317/RLW/RLW_SNR.m)

| Oddball SNR | Participants in Toolbox / paper | Median, Toolbox / paper | One-sided Wilcoxon V, Toolbox / paper |
| --- | ---: | ---: | ---: |
| Faces, left | 9 / 10 | 4.366 / 3.88 | 45 / 55 |
| Faces, right | 9 / 10 | 4.698 / 4.35 | 45 / 55 |
| Original-size words, left | 10 / 10 | 1.033 / 1.05 | 30 / 29 |
| Original-size words, right | 10 / 10 | 1.006 / 1.01 | 28 / 26 |
| Large words, left | 10 / 10 | 1.216 / 1.22 | 43 / 41 |
| Large words, right | 10 / 10 | 1.050 / 1.08 | 29 / 32 |

The archived workflow reproduces the supplement's **four positive word tests out of forty**, including the per-condition and hemisphere counts (1, 0, 2, 1). The archive describes ranking SNR and the article describes ranking z-scores. Ranking z-scores in contiguous 21-bin windows gives three positive tests. The additional `article_rank_z` column applies the exclusions to the regional z-score profiles themselves. Omitting the adjacent bins and removing the largest of the 20 remaining competitors yields seven positive word tests (2, 1, 3, 1). This is a sensitivity check. Under exchangeability, a target beats the second-largest of 20 competitors with probability 2/21. For the archived workflow, the nine available participants all showed face detection bilaterally. The paper reports nine of ten. The identity of the tenth participant's response cannot be determined from those counts.

The standard recipe reproduces the published significance decisions for all four group word tests. Individual numeric group statistics differ beyond printed rounding, including right large-word SD (0.266 versus 1.59). Under the article-noise sensitivity recipe, the large-word left test crosses .05. These checks support the replicated counts and document the sensitivity of the borderline group result. The missing face recordings and absent numerical participant analysis exports limit further reconciliation.

`responses.csv` and `group.csv` contain the archived-workflow results. The `article_noise_` files contain the alternative. Each participant and condition also has an NPZ with bin frequencies, channel identities and amplitudes. `inputs.csv` records the original onset sample and file digest for each trial.
