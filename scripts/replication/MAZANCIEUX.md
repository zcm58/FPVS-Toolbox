# Mazancieux, Cleeremans and de Heering’s conscious face perception experiment

The study measured participants’ EEG responses to faces appearing at 1.2 Hz in an image stream presented at 6 Hz. The public data contain EEG for 30 of the 32 participants in the paper and behavioural responses for all 32. Participants 27 and 32 have behavioural logs but no BDF in the release. The linked source repository contains the analysis code. It has no participant-level preprocessed EEG, ICA decisions or ROI SNR reference table. [Paper, sections 2.4–2.5 and 3.2–3.5](https://doi.org/10.1016/j.cortex.2026.03.014) · [Public archive](https://osf.io/7hkn6/) · [Authors’ code](https://github.com/amazancieux/freq_tag_consciousness)

## Run the replay

Open **Tools → Reproduce Published Study…** in the experimental desktop, select **Mazancieux · Conscious face perception**, choose the folder containing the extracted `EEG` and `Behaviour` directories and select the available cohort or one participant. The installed Python entry point uses the same method.

```powershell
python -m Main_App.validation mazancieux_2026 <archive-folder> <project-folder> --participant 3
python -m Main_App.validation mazancieux_2026 <archive-folder> <project-folder> --participant 3 --recipe paper_order_100hz
python -m Main_App.validation mazancieux_2026 <archive-folder> <project-folder>
```

Raw BDF and behavioural CSV inputs are verified against the OSF file hashes. An individual run writes a table matching each behavioural block to its 250 Hz event sample, the interpolated channels and removed ICA components, and an ROI SNR table. A cohort run verifies the raw inputs again and can reuse completed participant outputs in this project's **Study Replications** folder. Checks bind the exact input hashes, preprocessing recipe, algorithm version, installed package versions, seeds and hashes of the three output files. A new run leaves previous results intact.

## Two preprocessing specifications

| Stage | Released code | Paper-order sensitivity |
| --- | --- | --- |
| Channel repair | After resampling to 250 Hz and 0.1–30 Hz FIR filtering | On the native 1024 Hz EEG before filtering |
| Filter and sampling | Resample first, then filter at 0.1–30 Hz | Filter at 0.1–100 Hz, then resample |
| ICA and reference | MNE FastICA with seed 21. Remove components whose absolute correlation with Fp1 or Fp2 exceeds 0.5, then average-reference the EEG. | Same settings |

The paper gives the second order and bandwidth. The first recipe follows the authors’ Python implementation. The published code leaves the PyPREP RANSAC seed unspecified. Toolbox fixes it at 21, uses PyPREP 0.4.3, and records all flagged channels, ICA decisions and runtime versions. The authors’ original runtime versions and decisions are unavailable. Each recipe passes through single-precision FIF storage using MNE, as in the released workflow.

## What is compared

The replay selects sequence-onset marker 10 and checks that every event has one ordered behavioural response. Inclusive MNE epoch limits of 1.667 to 41.667 seconds give 10,001 samples at 250 Hz. Conditions average trial waveforms before Welch power estimation, using one full-length Hann window and constant detrending. The nearest bins to 1.2 and 6 Hz are approximately 1.19988 and 5.99940 Hz. The authors’ M/EEG Kit helper divides each target power by the root mean square of 20 neighboring powers at offsets 3–12. Toolbox computes individual electrode SNRs before averaging within the occipital, left occipitotemporal and right occipitotemporal ROIs. [Released frequency analysis](https://github.com/amazancieux/freq_tag_consciousness/blob/main/EEG_analyses/frequency_analyses.py) · [M/EEG Kit](https://github.com/nbara/python-meegkit)

The cohort export includes six REML mixed models with the fixed and random effects reported for accuracy, visibility and confidence. `eeg_paper_comparison.csv` gives the available participants’ fixed-effect estimates, standard errors and t ratios alongside the paper’s 32-person results. The 30-person EEG sample and the two different preprocessing specifications limit interpretation of exact differences. Toolbox also compares the mean numbers of interpolated channels and removed components with the paper’s 6.59 and 1.38. Full-model p values with the paper's Satterthwaite degrees of freedom require the original cohort.

When all 32 public behavioural logs are present, `behaviour_paper_comparison.csv` separately compares ten paired contrasts from section 3.1. The archive reproduces the reported count of 22 participants with both correct and incorrect high-contrast responses. The high-contrast confidence comparison yields t(21) = 4.40006, which rounds to the published 4.40. The other nine t ratios differ at the paper’s displayed precision. The largest difference is the low-contrast visibility comparison, 1.61723 versus 1.53. The released materials do not resolve those differences.
