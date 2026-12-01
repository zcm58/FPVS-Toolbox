# Reproduce a published FPVS analysis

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

## Interpreting agreement

Report the starting signal, retained participants and trials, source and Toolbox precision, frequency grid, maximum absolute difference and denominator. Compare the measured differences with the storage precision or the number of printed digits. Assess the effect estimate and statistical conclusion separately. A matching conclusion alone cannot establish matching amplitudes. SNR, F statistics and p-values each have their own scale. No universal microvolt threshold applies to them.

An amplitude-spectrum comparison begins after any repairs already present in the input. A separate raw-waveform comparison is needed to validate ICA, channel interpolation or the treatment of a boundary sample. An unreleased recording or review decision remains missing. Descriptive agreement on the available subset cannot certify a published full-cohort result.

The production desktop and command line generate the scientific outputs. The historical [Baker MATLAB comparison](../../../scripts/replication/BAKER.md) and [Rifon Letswave comparison](../../../scripts/replication/README.md) describe independent reference audits.
