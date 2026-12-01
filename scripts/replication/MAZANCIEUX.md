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

The replay matches the ordered native visibility and decision markers to the behavioural responses before assigning sequence-onset marker 10 to a block. When the decision marker is missing, the native visibility response must agree with its independently logged timestamp within 5 ms. Confidence comes from the behavioural log. The task uses the visibility response again for the nominal confidence marker. Every logged block receives a disposition in `trial_alignment.csv`. A missing onset or a truncated EEG window leaves that block out of the spectra. Version 2 can upgrade an earlier verified participant result only after proving that every original EEG epoch and behavioural block have the same pairing.

Inclusive MNE epoch limits of 1.667 to 41.667 seconds give 10,001 samples at 250 Hz. Conditions average trial waveforms before Welch power estimation, using one full-length Hann window and constant detrending. The nearest bins to 1.2 and 6 Hz are approximately 1.19988 and 5.99940 Hz. The authors’ M/EEG Kit helper divides each target power by the root mean square of 20 neighboring powers at offsets 3–12. Toolbox computes individual electrode SNRs before averaging within the occipital, left occipitotemporal and right occipitotemporal ROIs. [Released frequency analysis](https://github.com/amazancieux/freq_tag_consciousness/blob/main/EEG_analyses/frequency_analyses.py) · [M/EEG Kit](https://github.com/nbara/python-meegkit)

In the public BDF for participant 17, the recorder stops 18.54 seconds after the onset of block 43. The first 43 of the 50 behavioural blocks have complete matched EEG. Participants 23 and 49 lack the onset for block 0. Participant 41 lacks the onset for block 20, although the recorder captured its responses. The verified mappings preserve 49/50, 59/60 and 59/60 trials respectively. Block numbers start at zero.

Participant 3 completed all 50 trials on both preprocessing variants. The released-code and paper-order variants flagged the same six channels and removed the same one component. High-contrast left occipitotemporal SNR at 1.2 Hz changed from 6.803726 to 5.573091, and high-contrast occipital SNR at 6 Hz changed from 9.855899 to 9.544131. These figures quantify the effect of the processing choice on one participant.

The released-code recipe retained 1,600 of 1,610 logged trials in the 30 participants with EEG and returned 3,060 regional SNR measurements. Mean interpolated channels per person were 6.43 versus 6.59 in the paper. Mean excluded ICA components were 1.37 versus 1.38. The full cohort for the alternative preprocessing order has not been tested.

A reviewer independently reran all 30 original recordings in a fresh project with frozen Toolbox production code. All 30 participant SNR tables were byte-identical to the primary run. The two projects also agreed on every trial’s condition, onset and inclusion, every interpolated channel and every excluded ICA component. For participant 14, direct Fourier sums on the cleaned EEG confirmed 12 spectral values to within 9.24 × 10⁻¹⁴ in SNR. These checks establish that the Toolbox computation repeats. The original study did not deposit individual EEG SNR values for a direct comparison at that level. [Independent study checks](INDEPENDENT.md)

The cohort export fits six REML mixed models with the reported fixed and random effects for accuracy, visibility and confidence. Toolbox estimated all 22 published contrasts, their standard errors, Satterthwaite degrees of freedom and two-sided p-values. **All 22 effect directions and 21 of 22 decisions at α = .05 agree with the paper.** The visibility-by-contrast interaction at the face frequency (1.2 Hz) gave t(293.26) = 1.80219, p = .07254 from the 30 available participants. The paper reported t(291.84) = 1.98, p = .048 for 32 participants. The public materials do not distinguish the effects of the two absent recordings, preprocessing versions and the undocumented PyPREP seed. [All 22 numerical comparisons](validation_results/mazancieux_eeg.csv)

An independent R analysis fit the six models to the same Toolbox-produced regional values, using R 4.6.2, lme4 2.1.0 and lmerTest 3.2.1. All six R fits converged and passed lme4’s default singularity check. The face visibility model was close to its boundary, with a random intercept–slope correlation of −0.99999993. All 22 p-value decisions agreed with Toolbox. Across contrasts the largest absolute differences were 0.0000877 in t, 0.02291 in degrees of freedom and 0.00001237 in p. R returned p = .0725431 for the visibility interaction. Toolbox retains warnings from attempted fits so users can inspect them alongside the final fit and independent comparison. [Independent R comparison](validation_results/mazancieux_lmertest.csv)

When all 32 public behavioural logs are present, `behaviour_paper_comparison.csv` separately compares ten paired contrasts from section 3.1. The archive reproduces the reported count of 22 participants with both correct and incorrect high-contrast responses. The high-contrast confidence comparison yields t(21) = 4.40006, which rounds to the published 4.40. The other nine t ratios differ at the paper’s displayed precision. The largest difference is the low-contrast visibility comparison, 1.61723 versus 1.53. The released materials do not resolve those differences.

The same logs permit an independent check of how well participants discriminated face gender. Toolbox computes type-one d′ from the source response counts with the authors’ half-count correction. The 1% contrast yields mean 0.5110, SD 0.6458 and t(31) = 4.4762, p = .000096. The paper reports mean 0.51, SD 0.66 and t(31) = 1.73, p = .092. Even the rounded paper summaries imply t ≈ 4.37 for a one-sample test against zero. The authors’ public R file constructs a d′ table but the following three tests reference the preceding metacognitive-efficiency table. This offers an explanation for the different conclusions at low contrast. The high-contrast d′ is 2.5845, t(31) = 15.7234, versus 2.57 and 7.92 in the article. Toolbox exports the counts, participant scores and group tests in `participant_d_prime.csv` and `d_prime_paper_comparison.csv`. [Authors' behavioral group analysis](https://github.com/amazancieux/freq_tag_consciousness/blob/main/behaviour_egg_analyses.R#L423-L429) · [Authors' type-one estimator](https://github.com/amazancieux/freq_tag_consciousness/blob/main/Function_metad_indiv.R#L37-L58)
