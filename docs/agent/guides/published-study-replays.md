# Reproduce a published FPVS analysis

Barnes also runs through ordinary **Guided setup → Start Processing**. Users can change the acquisition reference, filter, onset window, linear sampling grid and FFT normalization, then select regions, target frequencies and noise bins in the regional SNR export. [Walkthrough and comparison with independent Letswave and published results](../../../scripts/replication/BARNES.md#normal-guided-setup)

In the experimental Toolbox, open a project, choose **Tools → Reproduce Published Study**, select the extracted study files and run a participant or cohort. **Open results folder** opens that run's spectra, participant responses or group tables. Completed runs have distinct folders under `Study Replications` inside the active project. Both entry points call the installed `Main_App.validation.published_replay.run_published_replay` service.

| Study | Files used to generate the Toolbox result | What can be tested |
| --- | --- | --- |
| [Rifon, Experiment 2](https://osf.io/jxezd/) | Acquisition-level Letswave data and each participant's archived processing history | Compare 38 spectra from 19 continuous recordings. The public raw signal for 307 contains an unreadable chunk. A separate group comparison uses that participant's deposited spectra. [Native and mixed-input results](../../../scripts/replication/RIFON_COHORT.md) |
| [Baker](https://osf.io/syp3d/) | Reviewed EEGLAB epochs for the 47 included participants, with the external FDT for 034 | Apply the recorded analysis crop and reference, average repetitions, compute the FFT, estimate regional oddball and base-rate responses with the study's baseline, and run the published group contrasts. The starting epochs already contain the authors' ICA and trial decisions. |
| [De Rosa](https://osf.io/pcvxe/) | Four condition MATs with the deposited uncorrected amplitudes from 29 participants | Recalculate the baseline at each eligible bin, sum the prespecified harmonics, and run the regional comparisons. The optional electrode and region tables supply external comparisons. The original manual ICA and channel decisions are unavailable. [Spectra and group results](../../../scripts/replication/DEROSA.md) |
| [Barnes](https://osf.io/hkz75/) | Original `eegdata.zip`, extracted with its participant folders | Reconstruct the 59.996-second analysis window from each trial BDF. Both word conditions cover ten participants. The archive lacks participant 02's three face trials. [Results and alternate noise calculation](../../../scripts/replication/BARNES.md) |
| [Mazancieux](https://osf.io/7hkn6/) | `EEG` and `Behaviour` folders | Compute power SNR from raw BDF and frame logs. Choose the released-code recipe or the paper-order sensitivity recipe. The paper includes 32 participants. The archive contains EEG for 30 and omits participants 27 and 32. |

The same workflows run headlessly through `python -m Main_App.validation`. For example, with the Toolbox source environment active:

```console
python -m Main_App.validation rifon_2026 EXTRACTED_ARCHIVE TOOLBOX_PROJECT --participant 301 --condition 50
python -m Main_App.validation rifon_2026 EXTRACTED_ARCHIVE TOOLBOX_PROJECT --participant all --condition both
python -m Main_App.validation baker_2025 REVIEWED_EPOCH_FOLDER TOOLBOX_PROJECT
python -m Main_App.validation derosa_2022 SPECTRA_FOLDER TOOLBOX_PROJECT
python -m Main_App.validation barnes_2021 EXTRACTED_EEG_FOLDER TOOLBOX_PROJECT
python -m Main_App.validation mazancieux_2026 ARCHIVE_FOLDER TOOLBOX_PROJECT --participant 3 --recipe paper_order_100hz
```

## Which ordinary project methods do the studies exercise?

**Reproduce Published Study** uses a fixed study recipe. The active project supplies the results folder. To configure an ordinary recording, open **Settings → Processing → Guided setup**. The table identifies the calculations the two routes share.

| Study | Ordinary Toolbox calculation exercised | What the study recipe supplies |
| --- | --- | --- |
| Baker | The default time-domain repetition mean and doubled amplitude FFT, followed by the registered **Spectra & responses → Target-frequency baseline → Baker et al.** method (`baker_side_max_v1`). The comparison uses baseline-corrected amplitude (BCA). | Author-reviewed epochs, a 61-channel average reference, a 57-cycle crop, fixed oddball and base harmonics, regions and group contrasts. |
| Barnes | The Letswave 6 FFT bandpass, native onset-relative linear sampling, average scalp reference, repetition mean and undoubled amplitude FFT. The regular regional export supports the archive's individual SNR rank. | The dedicated study service also computes the article's alternate noise and Z-rank analyses and trims the final positive FFT bin to the historical Letswave extent. |
| De Rosa | The pooled baseline function (`trimmed_neighbor_mean`) behind **Spectra & responses → Target-frequency baseline → De Rosa et al.**, and the Stats repeated-measures ANOVA. | The archive supplies amplitudes. The replay skips the FFT, preserves the deposited precision, and uses four fixed harmonics per response and the authors’ regions. The **Undoubled magnitude** choice has a separate waveform test. |
| Rifon | The default doubled amplitude FFT and, for the standard baseline variant, the ordinary per-channel BCA calculation (`compute_qc14_standard_metrics`). | Letswave decimation before filtering, reconstructed filter widths, saved ICA matrices and component decisions, named repair donors, trial averaging and fixed response bins. The wider baseline variants are separate calculations. |
| Mazancieux | Both recipes run in the installed study service. Neither calls a registered Guided setup processing method. | Frame-log alignment, PyPREP channel screening, FastICA with frontal-channel correlation, and Hann-windowed Welch **power** SNR at 1.2 and 6 Hz. |

The default mean and FFT above use `float64_repetition_mean_v1` and `fft_amplitude_v1`. Headless tests separately follow saved Baker and De Rosa choices into ordinary condition exports and check the Barnes filter on a recording with a discontinuity. [Baker export test](../../../tests/processing/test_baker_target_metrics.py) · [De Rosa export and normalization tests](../../../tests/processing/test_derosa_replay.py) · [Barnes filter test](../../../tests/processing/test_barnes_published_methods.py)

The Barnes article replay requires finite target and neighboring amplitudes.
If removing the largest neighbor leaves constant noise for any electrode,
local Z is undefined and the replay stops before ranking the response.

The Barnes Guided setup run covers raw recording admission, processing, project spectra and regional SNR. The other four archive comparisons cover the entry points and stages listed above. Guided ICA fitting, automatic cohort harmonic selection and other combinations of settings need their own validation. [Project method definitions](../architecture/pipeline-methods.md)

## Interpreting agreement

Report the starting signal, retained participants and trials, source and Toolbox precision, frequency grid, maximum absolute difference and denominator. Compare the measured differences with the storage precision or the number of printed digits. Assess the effect estimate and statistical conclusion separately. A matching conclusion alone cannot establish matching amplitudes. SNR, F statistics and p-values each have their own scale. No universal microvolt threshold applies to them.

An amplitude-spectrum comparison begins after any repairs already present in the input. A separate raw-waveform comparison is needed to validate ICA, channel interpolation or the treatment of a boundary sample. An unreleased recording or review decision remains missing. Descriptive agreement on the available subset cannot certify a published full-cohort result.

The production desktop and command line generate the scientific outputs. The [independent study comparisons](../../../scripts/replication/INDEPENDENT.md) include downloadable group tables, the available-data denominators and the effects that differed. The historical [Baker MATLAB comparison](../../../scripts/replication/BAKER.md) and [Rifon Letswave comparison](../../../scripts/replication/README.md) document the reference calculations.
