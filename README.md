# FPVS Toolbox

FPVS Toolbox is a Windows desktop application for processing and analyzing EEG
data from Fast Periodic Visual Stimulation (FPVS) oddball experiments.

The toolbox implements published FPVS processing methods in an approachable
graphical interface. Its workflow covers project setup, preprocessing,
frequency-domain measures, statistical analysis, and publication-oriented
visualization.

FPVS Toolbox is currently beta software, and features are subject to change.
It is under active development and is used and tested daily.

FPVS Toolbox is open-source software under the MIT License. This repository
contains its application source and development history, with Windows
installers and release notes on its
[Releases page](https://github.com/zcm58/FPVS-Toolbox/releases).
Version 3 update checks use this public repository without requiring a GitHub
account. Version 2.1.2 still checks the previous repository, so the first upgrade
to v3 requires a manual full-installer download. That installation establishes
the separate Update & Repair application and its file inventory.
Previously published assets in
[FPVS-Toolbox-Releases](https://github.com/zcm58/FPVS-Toolbox-Releases/releases)
remain available as historical downloads.

## Features

- The source supports project-selected cap templates for BioSemi ActiveTwo 64,
  BioSemi ActiveThree 128 radial ABC, Unicorn Hybrid Black 8, and Brain Products
  actiCAP slim/snap GACS 64 and 128. Select the matching cap in **Settings >
  Processing > Electrode montage**. [Supported recording routes and cap layouts](docs/agent/architecture/eeg-loading-contract.md#built-in-cap-templates)
- Parallel workflows for processing large FPVS-oddball datasets
- Automated batch preprocessing: referencing, filtering, resampling,
  reviewed kurtosis-based channel screening, and authorized channel interpolation
- Epoch extraction and frequency-domain metrics, including FFT amplitude,
  signal-to-noise ratio (SNR), baseline-corrected amplitude (BCA), and z-scores
- Structured long- and wide-format outputs for statistical analysis
- Built-in tools for SNR plots, scalp maps, sequence diagrams, and other
  publication-oriented figures
- Experimental source visualization in the separate LORETA Visualizer beta tool

## Reviewing removed electrodes

In **Confirm Removed Electrodes**, check the suggestions against your recording
notes. Clear incorrect entries under **Accepted Auto flags**. Add any missing
removals under **Reviewer flagged**. **Confirmed removals** combines both lists.

Toolbox interpolates confirmed removals from the remaining EEG channels.
With Auto enabled, low variance can still trigger interpolation after you
dismiss a suggestion. Check **Successfully Interpolated Electrodes** in
`Quality Check/Processing_QC_Summary.xlsx` for recording-wide repairs. Review
condition-specific repairs separately in the frequency QC results.
[Review decisions and earlier workbook headings](docs/agent/architecture/preprocessing-contract.md#electrode-review-and-interpolation)

## License

FPVS Toolbox is released under the MIT License. See [LICENSE](LICENSE) for the
full terms.
