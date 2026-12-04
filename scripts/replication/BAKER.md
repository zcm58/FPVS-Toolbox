# Baker happy and angry face cohort

Baker, Van der Donck, Boets and Korb tested whether posing a smile changes the neural response to emotional faces in a 6 Hz stream. This validation compares the experimental Toolbox repetition average and amplitude FFT to the authors' MATLAB analysis, starting from the reviewed EEG epochs named in the study's reproduction instructions. [Paper](https://doi.org/10.1037/emo0001514) · [Open-access article](https://repository.essex.ac.uk/40033/1/2025-94988-001.pdf) · [Raw recordings](https://osf.io/z3qf4/) · [Reviewed epochs](https://osf.io/syp3d/) · [Author scripts](https://osf.io/pn245/)

## Can I reproduce this from the desktop?

The current experimental **Tools → Reproduce Published Study** action runs the Baker analysis from reviewed epochs and produces the participant responses and group contrasts. [Desktop and command-line instructions](../../docs/agent/guides/published-study-replays.md)

The table below records the historical [v3.1.2 installer](https://github.com/zcm58/FPVS-Toolbox/releases/tag/v3.1.2) and experimental checkout `fb188d95`. For that version, the full comparison used the [replay commands below](#reproduce-the-two-implementations).

| Step | What a Toolbox user can do |
| --- | --- |
| Open the published data | The authors supply reviewed, epoched EEGLAB `.set` files, including one with a separate `.fdt`. They are outside the desktop project's supported inputs. The [Baker replay](baker_cohort.py) reads those reviewed trials, preserving the researchers' artifact decisions. The later [ANT marker diagnostic](../../src/Main_App/io/verify_ant_ttl.py) reads event codes from the original `.cnt` recordings through a separate command-line workflow. |
| Compute spectra | **Start Processing** runs repetition averaging and the amplitude FFT on eligible Toolbox projects. The Baker replay calls the same functions after reproducing the study's common-average reference and 57-cycle crop. [Released averaging and FFT code](https://github.com/zcm58/FPVS-Toolbox/blob/v3.1.2/src/Main_App/exports/post_process.py#L223-L245) |
| Select harmonics and estimate responses | On eligible projects, **Settings → Harmonic Selection and Summation → Fixed / preregistered harmonic domain → Exact frequency list** can specify Baker's five oddball frequencies. The replay also reproduces Baker's separate base-frequency sum and noise calculation. Applying the desktop's standard baseline instead changed an individual summed response by as much as **0.11505 µV** in this cohort. |
| Obtain the published group tests | Toolbox provides region-of-interest summaries and exports for statistical analysis. The [comparison script](baker_compare.py) calculates the paper's repeated-measures ANOVA, planned paired contrast, and six-comparison Bonferroni adjustment from the study-specific participant values. |

For the corresponding Letswave workflow, see the [participant-level Rifon validation](README.md#desktop-workflow). The [OpenFPVS Toolbox guide](https://openfpvs.com/docs/toolbox#published-study-checks) summarizes both studies.

## Data and measurement

The raw archive contains 53 ANT recordings. We kept the 47 IDs in the authors' analysis and preserved their electrode repairs, component exclusions and trial rejections through their saved EEG. The six exclusions were 003, 015 and 023 for EEG quality and 027, 035 and 040 for task performance. Four conditions crossed an angry or happy oddball with a neutral or smiling pose. All 47 participants contribute to each condition and all three regions. The archive provides the data and scripts needed to regenerate its individual endpoints. The numerical MATLAB arrays used here were regenerated independently. Published values in the comparison come from the article.

* Toolbox's ANT reader recovered 752 trial onsets across the 47 original recordings. All 748 retained epochs had a unique order-preserving alignment by condition code to their original trial sequences. A sequence alignment verifies trial identity and order. It does not establish the post-filter, subtrial epoch boundaries by itself.
* The cleaned 512 Hz EEGLAB files provided 61 channels. We applied the common average reference, then retained 57 complete oddball cycles (24,320 samples or 47.5 seconds). Most deposited epochs have 24,576 samples before this crop. Participant 032's released epochs already have 24,320. Participant 034's signal is in a separate FDT file.
* We ran the registered Toolbox repetition-average and amplitude spectrum stages at the study's exact frequency grid. Baker's study-specific baseline removes the highest noise amplitude on each side of the target after excluding the adjacent bins. We used the final lists in the study's statistics code: five oddball harmonics at 1.2, 2.4, 3.6, 4.8 and 7.2 Hz, and six base harmonics from 6 to 36 Hz. The earlier lists used for exploratory plots differ. Regional amplitudes give the participant-level analysis matrix of 47 rows by 24 columns.

## Full-cohort results

| Quantity | Agreement |
| --- | --- |
| Participant–condition spectra | 188, each with 61 channels and 12,161 frequencies |
| Single-precision MATLAB vs Toolbox | 139,462,231 of 139,462,348 amplitudes within 0.000001 µV, maximum 0.000002919 µV, RMS 0.00000001103 µV |
| Both pipelines using double precision | Maximum absolute difference 1.954 × 10⁻¹⁴ µV |
| 1,128 participant-level region, condition and response endpoints | Maximum difference 5.7941 × 10⁻⁷ µV with original precision and 1.333 × 10⁻¹⁵ µV with double precision |

The largest original-precision difference occurred at P3, 0.08421 Hz, for participant 001 viewing happy oddballs while smiling. Repeating the same MATLAB workflow with double-precision arithmetic isolates precision as the explanation for the difference. Toolbox fits the same numerical result in double precision. This benchmark uses the study-specific baseline and harmonics. Changing only the noise calculation to Toolbox's standard QC-14 rule changed individual summed endpoints by up to 0.11505 µV.

| Paper result | Toolbox | Published |
| --- | ---: | ---: |
| Oddball mean, happy vs angry | 0.55556 vs 0.25303 µV | 0.556 vs 0.253 µV |
| Emotion main effect | F(1, 46) = 89.2121 | 89.21 |
| Emotion × pose × region | F(2, 92) = 3.92028 | 3.92 |
| Left occipitotemporal happy response, neutral vs smiling pose | 0.46359 vs 0.38614 µV | 0.463 vs 0.386 µV |
| Paired test of this pose contrast | t(46) = 3.08148 | 3.08 |
| Two-sided post hoc p, Bonferroni across six pose contrasts | 0.02084 | 0.018 |

The estimated paired reduction while smiling was **0.07745 µV**, with a 95% paired confidence interval of **0.02686 to 0.12804 µV**. Applying the six-comparison Bonferroni adjustment to the full two-sided p-value of 0.0034732 gives 0.02084. Both that result and the published 0.018 are significant at .05. Rounding the unadjusted value to .003 before multiplying by six would give .018. The public materials do not establish whether that happened. In a separate check of 24 article values, 18 agree at the nearest printed digit, five more agree by truncating the final digit, and the adjusted p-value differs under either convention applied at the end of the calculation.

The authors’ methods text gives 47.998 seconds for the analysis interval. Their spectral code takes 57 complete oddball cycles, or 47.500 seconds at 512 Hz. The production replay and independent MATLAB calculation agree on the latter interval.

## Separate raw-waveform check

The original CNT event samples and labels agreed for every one of the 752 onsets across two independent ANT readers. Forty-four participants supplied a usable saved ICA projection or needed no component removal. The original full-channel ICA fits for 002, 032 and 048 could not be recovered from their reviewed files. Those three participants remain in the published spectral comparison.

In the 44-participant raw replay, applying the authors' documented epoch offset (+513 samples) gave 1.116 µV pooled time-domain RMS error across 703 retained trials. In an exploratory timing check, choosing among the documented start and its two adjacent samples against the released waveform improved pooled error to 0.186 µV. The best fit used the documented start for 605 trials, one sample earlier for 12, and one later for 86. These fitted timings do not establish the original event latencies. Five participants had electrode repair before ICA and showed residual waveform differences even after using the recorded operation order. Accordingly, the precision claim above starts with the authors' reviewed epochs. The raw audit files are under `raw_pilot/` in the retained study run.

## Reproduce the two implementations

Run from the experimental Toolbox checkout, with its Python dependencies on the path. The source stage comes from Toolbox revision `acbe96af`, with the same production FFT as `bab0bb73`. The MATLAB audit used R2024a Update 3 and the authors' EEGLAB 2022.0. The run stores all participant amplitude arrays locally. Allow about 12 GB for the downloads and generated comparisons.

```powershell
$studyRun = 'D:/FPVS-QA/baker-emotion'
$env:PYTHONPATH = 'src'
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
python scripts/replication/baker_inputs.py $studyRun
python scripts/replication/baker_cohort.py "$studyRun/clean" "$studyRun/toolbox"
python scripts/replication/baker_ant_markers.py $studyRun
Copy-Item scripts/replication/baker_reference/author_replay.m "$studyRun/reference"
Copy-Item scripts/replication/baker_reference/compat "$studyRun/reference" -Recurse -Force
Copy-Item scripts/replication/baker_reference/*.py "$studyRun/reference"
git clone --branch 2022.0 --depth 1 https://github.com/sccn/eeglab.git "$studyRun/reference/eeglab"
```

Verify the EEGLAB revision is `61f36582b0e7bf6b8056ab7206261a4c985492f8`. With the reference folder as MATLAB's working directory, run `author_replay(pwd,false)` and `author_replay(pwd,true)`. Each emits its participant spectra and analysis rows to a separate folder. The MATLAB audit reads the spectral calculation from the SHA-256-pinned author script and uses its original normalization at the selected bins.

```powershell
python scripts/replication/baker_compare.py $studyRun
python "$studyRun/reference/paper_crosscheck.py"
python "$studyRun/reference/precision_isolation.py"
```

The `comparison` directory contains `spectral_agreement.csv` for all 188 participant–condition spectra, `participant_roi_agreement.csv` for all 1,128 numeric endpoints, `published_effects.csv` and `summary.json`. `reference/published_checks.csv` and `reference/precision_isolation.json` give the independent paper and arithmetic-precision checks. The checksum-pinned source recordings are preserved separately from the generated outputs.
