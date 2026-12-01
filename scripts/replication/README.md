# Rifon Experiment 2, participant 301

This is a headless replication of the released condition-50 amplitude spectrum. It starts from the published continuous recording, uses the participant's saved decisions, and calls the experimental Toolbox exporter's production `fft_amplitude_v1` method. The study-specific Letswave operations run in the adapter in this directory. Normal interactive processing and marker admission retain their own contracts. [Rifon et al.](https://doi.org/10.1016/j.cortex.2026.01.011) · [Archive](https://osf.io/jxezd/) · [Participant 301 condition-50 processing history](https://osf.io/jxezd/files/osfstorage/68c199c3eeac9d40b35d844e) · [Released amplitudes](https://osf.io/jxezd/files/osfstorage/68c199c3738fb9ab8503554f)

The [Experiment 2 cohort record](RIFON_COHORT.md) covers both conditions in 19 raw recordings, participant 307’s damaged release, and the separate 20-person group comparison.

## Result

OpenFPVS accepts the precision demonstrated below as numerical equivalence for participant 301's tested amplitude spectra. This decision covers the archived amplitude analysis at the specified frequencies and storage precision. [Public precision check and figure](https://openfpvs.com/software/toolbox/validation#rifon-spectrum-validation)

The raw-amplitude comparison covers all 72 retained channels and all 15,360 released frequency bins, from DC to 255.983333 Hz in steps of 1/60 Hz. Letswave omits the 256 Hz Nyquist bin. The output retains that additional Toolbox bin separately. All differences use Toolbox minus archive in µV. No frequency-axis alignment, amplitude fitting or interpolation was applied to the output spectra. The reference was used to identify the undocumented **input filter settings** described below.

| Condition 50 comparison | Result |
| --- | ---: |
| Common channel–frequency values | 1,105,920 |
| Within an absolute tolerance of 0.000001 µV, native double vs published single | 1,105,920 |
| Maximum absolute difference, native double vs published single | 4.7512 × 10⁻⁷ µV at EXG6, 0.1 Hz |
| Exactly identical after saving Toolbox amplitudes at archive precision | 1,026,853 / 1,105,920 |
| Maximum absolute difference at archive precision | 1.4901 × 10⁻⁸ µV |
| RMS difference at archive precision | 6.7107 × 10⁻¹¹ µV |
| Exact at six oddball harmonics and the base rate, all 72 channels | 504 / 504 |

The oddball frequencies are 1.2, 2.4, 3.6, 4.8, 7.2 and 8.4 Hz. The base is 6 Hz. Of the 79,067 unequal rounded amplitudes, 78,090 are at or above 105 Hz. The largest error in that range is 2.33 × 10⁻¹⁰ µV. There are 5,541 frequency bins with exact agreement across every channel. These results apply to this participant's uncorrected amplitudes. The paper's group-level baseline-corrected sums require additional participants and analysis steps.

## Desktop workflow

In the current experimental build, choose **Tools → Reproduce Published Study → Rifon**, enter participant 301 and select condition 50 or 51. The production service reads the original Letswave files, applies the saved participant decisions and computes the spectrum. [Desktop and command-line instructions](../../docs/agent/guides/published-study-replays.md)

The [v3.1.2 installer](https://github.com/zcm58/FPVS-Toolbox/releases/tag/v3.1.2) and experimental checkout `fb188d95` required the [commands below](#reproduce) for this study. Their standard GUI could run the amplitude FFT on eligible projects. Selecting components from a new ICA fit would not restore Rifon's original decomposition.

The [Baker full-cohort report](BAKER.md#can-i-reproduce-this-from-the-desktop) identifies which of its steps use the same desktop processing code and which require the study replay.

## Decisions and filter evidence

1. The raw header reports 2,048 Hz. The initial Letswave 6 import filename identifies a preceding Letswave 5 downsample to 512 Hz, band-pass and notch. Experiment 1 describes 0.1–100 Hz FFT filtering. Experiment 2 section 3.3 gives 6/1.2 Hz stimulation, while the release provides no settings file for its initial filters. The reconstruction uses whole-record FFT filtering after factor-four stride decimation. [Paper, §§2.4 and 3.3](https://research.dial.uclouvain.be/server/api/core/bitstreams/9fe56a91-8b85-47d1-8a48-ad759f65918e/content)
2. Historical GUI transition defaults of 0.25/1/1 Hz (lower edge, upper edge, notch) gave 0.02047 µV RMS error and a 4.54 µV discrepancy at EXG5, 0.05 Hz. We fixed the 0.1/100 Hz band edges and examined five condition-50 channels (EXG5, C1, Fz, O2, AF3). Transition widths of **0.05/5/0.5 Hz**, with 50, 100 and 150 Hz notches, reproduced the spectrum. On this 440-second recording, these correspond to 22, 2,200 and 220 frequency bins. Different nominal widths that quantize to those counts give the same transfer function. Original MATLAB runs compared one through five notches. The three-notch result had the smallest residual. The 67 other channels and condition 51 were checked with these choices fixed. [Historical filter construction](https://github.com/NOCIONS/Letswave5/blob/d56679cf23c9eaca6e33044f8b7d9afb75ffb3c8/LW/LW_buildFFTbandpass.m)
3. Condition 50 has three events at 11.73779296875, 82.73583984375 and 153.85888671875 seconds. The saved segmentation starts 2 seconds before each event and lasts 66 seconds. The replay retains the 72 channels in the original ICA order, removes Status, and applies the saved square mixing and unmixing matrices. The recorded one-based selection removes component 1 and retains 2–72. There is no new ICA fit, component classification or manual selection.
4. The recorded repairs replace PO3 with the arithmetic mean of P3, O1 and PO7, and P10 with the mean of P8, TP8 and PO8. The archived common reference uses all 72 retained channels, including EXG5–8. Each final FFT window spans +2 to +62 seconds relative to its event (stop exclusive). The three 30,720-sample trials are averaged before the FFT. The original file workflow rounds saved intermediate signals to single precision and reloads them into double precision. Both FFTs use a rectangular window and 2/N scaling, including DC. [Historical FFT](https://github.com/NOCIONS/letswave6/blob/f8121bdfe512312647ce46a93f1849272f2d671f/RLW/RLW_FFT.m)

## Independent checks

* Held-out condition 51 used three different trials from the same recording. With all filter settings frozen, its native Toolbox replay matched 936,066/1,105,920 amplitudes bit for bit at archive precision. The maximum difference was 1.49 × 10⁻⁸ µV and the RMS difference was 8.20 × 10⁻¹¹ µV. All 504 oddball-harmonic and base-rate amplitudes matched exactly. This tests generalization to other trials of this participant. [Condition 51 processing history](https://osf.io/jxezd/files/osfstorage/68c19a15a8c16e04b374e826) · [Released condition 51 spectrum](https://osf.io/jxezd/files/osfstorage/68c19a17becd2388eca6bf59)

* MATLAB R2024a Update 3 ran the historical Letswave functions directly on the archived recording. It reproduced 1,085,970 amplitudes bit for bit. Of the remaining values, 19,801 differed by one float32 step and 149 by two. When Toolbox and MATLAB received the **same reconstructed time series**, 1,105,917 of 1,105,920 rounded FFT amplitudes matched, and the maximum difference was 2.91 × 10⁻¹¹ µV. Comparing the two independent reconstructions before the FFT found 38 unequal samples in 2,211,840. A direct sinusoidal projection on the Python waveform also agreed with the native FFT within 3.1 × 10⁻¹³ µV at six checked bins.
* A one-sample shift of all three trial windows raised RMS error to 0.000325 µV. Removing EXG5–8 from the reference raised it to 0.00150 µV. Using only two of the three correct trials raised it to at least 0.0255 µV. Those effects are several orders of magnitude larger than the residual under the documented choices.
* The target file stores only amplitude. Exact phase and the original intermediate waveforms cannot be recovered from that file. The filtered Letswave 5 recording or original filter history would verify the nominal historical settings. Intermediate time-domain files and the original numerical environment would help localize the last float32 differences.

## Reproduce

Start in the experimental Toolbox checkout with its scientific dependencies and the optional research dependency `h5py`. The checked run used Python 3.13.9, NumPy 2.3.1, SciPy 1.16.0 and h5py 3.16.0. The production FFT came from revision `bab0bb73bf1f7b9efbb0bd22889c652f539f007c`. Choose a data directory outside the checkout.

```powershell
$studyRun = 'D:/FPVS-QA/rifon-xp2-301-50'
$env:PYTHONPATH = 'src'
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
python scripts/replication/rifon_301_compare.py $studyRun
python scripts/replication/rifon_301_compare.py $studyRun --gui-defaults
python scripts/replication/rifon_301_compare.py $studyRun --held-out-51
```

The downloader checks the SHA-256 of every file, including inputs reused from disk. `output/spectra.npz` stores exact frequency coordinates, channel names, both amplitudes, and differences at native and archive precision. `by_frequency.csv` and `by_channel.csv` identify the largest discrepancies. `all_signed_differences_uV.csv.gz` contains a spreadsheet-readable matrix with one row per frequency. `metrics.json` records the chosen methods, thresholds, exact counts, source fingerprints and software versions.

For the independent audit, copy the files in `rifon_matlab/` into `$studyRun/audit`. From there run `python fetch_audit_sources.py` and `matlab -noFigureWindows -batch "replay_301"`. The manifest pins the original Letswave sources by commit and SHA-256. Run `python compare_matlab_to_python.py --toolbox <experimental-checkout>` in that directory to compare the two reconstructed waveforms and isolate the FFT using an identical input.
