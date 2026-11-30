# Choosing an FPVS processing pipeline

Open **Settings → Processing → Guided setup** in an idle project. Follow the
pages in order or return to a stage from the final review. Saving records the
recipe and identifies results that need reprocessing. Start Processing runs it.
Editing the recipe or reviewing components leaves the source EEG intact.

| Stage | What to decide for a recording |
| --- | --- |
| Recording and initial screening | Confirm the acquisition profile, channel roles, montage and trigger interpretation. Inspect raw signals and condition spectra where supported. An artifact flag is evidence for review. |
| Reference and channel selection | Use the recorded or an explicitly configured initial reference where supported. Select retained scalp channels and handle reference channels according to the acquisition profile. |
| Independent components | Leave ICA off, or fit Infomax or extended Infomax and review the components for each recording. Choose the iteration limit, initial learning rate (blank selects MNE's automatic value) and annealing multiplier. |
| Temporal and mains filters | Set high- and low-pass cutoffs. The historical method uses Hamming FIR. The experimental Butterworth IIR choices have orders 2, 4 or 6 per edge per pass. Mains removal and 50/60 Hz selection are independent. |
| Resampling | Choose the analysis rate on eligible recordings. A protected native rate stays fixed. Toolbox applies the temporal and mains filters before downsampling and validates the resulting event grid. |
| Channel screening | Enable qualified kurtosis screening, set its threshold and choose the review policy. Acquisition-specific detectors retain their qualification limits. |
| Repair and final reference | Choose spherical spline, MNE minimum-norm interpolation or an equal-weight mean of the three nearest good scalp electrodes. Select individual electrodes for a recording from its 3D layout or list. The same interpolation algorithm applies to authorized condition-local repairs. Final scalp average reference follows global repair. |
| Epochs and timing | Confirm presentation and oddball rates, marker codes and analyzed duration or number of cycles. Studio timing evidence and exact-sample checks govern which intervals can contribute. |
| Spectra and responses | Reviewed repetitions are averaged in time before the FFT. The standard amplitude, neighboring-bin SNR, Z, baseline-corrected amplitude and equal-weight occurrence summaries retain their registered definitions. Project-level harmonic selection has its own **Settings → Harmonics** controls. |

## Interpreting the choices

**Filter slope.** A forward-backward Butterworth filter has zero phase. The
two passes leave approximately half of a sinusoid's amplitude at a nominal
cutoff (−6 dB). For an isolated edge, the asymptotic roll-offs for orders
2, 4 and 6 are about 24, 48 and 72 dB per octave. These figures describe
the asymptotic slope, not the gain at every frequency. Inspect the oddball,
base and highest retained harmonic against both cutoffs. FIR and Butterworth
with the same entered frequencies can produce different amplitudes.
[SciPy Butterworth design](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.butter.html)
and [MNE filter design and phase](https://mne.tools/1.9/auto_tutorials/preprocessing/25_background_filtering.html).

For FIR, enter zero to disable the high-pass or choose at least 0.1 Hz. Leave
0.1 Hz above the low-pass for the transition before the recording's Nyquist
frequency (half its sampling rate). For either family, the low-pass can equal
the target Nyquist when downsampling from a faster recording.

**Interpolation.** The spline and minimum-norm methods use MNE's spherical
head models. The local mean uses the three closest good electrodes in the
recording's head coordinates. Scalp spacing, missing electrodes and clusters
of bad channels affect these estimates. Check the recording, montage and
retained donors before confirming a repair. The picker uses the montage and
retained channels currently entered in Guided setup. Selections are bound to
the recording source and electrode layout. When upgrading an experimental
Windows project with saved manual selections, review those electrodes once
to bind them to the updated recording identity. The eight-channel Unicorn route
prohibits interpolation. [MNE EEG interpolation methods](https://mne.tools/1.9/generated/mne.io.Raw.html#mne.io.Raw.interpolate_bads).

Select known persistently bad electrodes before fitting ICA so the fit excludes
them. A later condition-specific repair replaces the selected channel in the
processed interval. It neither refits the recording-wide ICA nor reverses
earlier mixing of an artifact into other channels.

**ICA.** After setting the initial reference and retaining scalp channels,
Toolbox fits ICA on a separate training copy high-passed to at least 1 Hz.
Channels that are flat within every retained training interval are excluded
from the fit and component removal. At least two varying, independent scalp
channels must remain.
The analysis data retain their own filter settings. Start Processing to prepare
the fit, return to Guided setup to inspect the component weights, time series
and spectra, then confirm the components to remove or explicitly keep them all.
For multiple recordings, reopening the review selects the first current
recording that still needs a decision.
Save and rerun Processing. An exclusion applies only to that recording and fitted
decomposition. Removing a component can attenuate genuine FPVS responses.
Look for the tagged frequencies when inspecting the component evidence.
For long files, the fit samples up to twelve distributed windows inside the
approved intervals. If gaps or bad annotations leave those windows without
enough usable EEG, Toolbox samples the remaining continuous intervals within
the same budget. The cap is the smaller of 160,000 samples and 8 million
values divided by the number of fitted channels. The review shows the training
duration, fitted channel and component counts, and iterations reported. The
random seed is 97. Preserve these details when comparing processing recipes.
[MNE ICA](https://mne.tools/1.9/generated/mne.preprocessing.ICA.html)
and [Infomax parameters](https://mne.tools/1.9/generated/mne.preprocessing.infomax.html).

**ICLabel-assisted review.** In **Artifact components**, enable ICA and
select **Extended Infomax with ICLabel**. Set a percentage for eye blink,
muscle, heart, line noise and channel noise, or uncheck a class to ignore
it. Each class starts at 80%. This is an editable starting value. A
component is suggested for removal when any enabled artifact score meets
or exceeds its own threshold. Brain and Other scores are shown for context.
The classifier provides a single ocular category.

Save the pipeline and run Processing to prepare the fits. Open **Review
fitted components** and select a component to inspect all seven probabilities,
its scalp weights, time trace and spectrum. Use **Always keep** to retain a
flagged component, **Always remove** to exclude an additional component, or
**Follow thresholds** to clear an override. Retain at least one component.
Confirm each recording, save the pipeline and run Processing to apply the
decisions. A threshold edit recalculates the suggestions and requires fresh
confirmation. Overrides follow their specific component on the same fit.

Toolbox runs the bundled MNE-ICALabel model locally. It trains extended
Infomax on a separate copy of the eligible scalp channels using their
common average, a 1–100 Hz bandpass and continuous two-second epochs.
The input needs head-coordinate electrode positions, sufficient EEG rank,
a sampling rate above 200 Hz and recorded bandwidth covering 1–100 Hz.
The analysis retains its own filter settings, reference and sample grid.
A high artifact score is a model estimate. Inspect components carrying the
stimulus frequencies before removing them.
[MNE-ICALabel model and classes](https://mne.tools/mne-icalabel/stable/generated/api/mne_icalabel.iclabel.iclabel_label_components.html)
and [original ICLabel study](https://doi.org/10.1016/j.neuroimage.2019.05.026).

The [MCCTR comparison](../quality/mcctr-guided-processing-sensitivity.md)
measured the effects of filter slope, cutoff and manual ICA exclusions on
exported oddball amplitudes in seven recordings. The
[ICLabel follow-up](../quality/mcctr-iclabel-guided-verification.md) examines
how changing thresholds and overriding individual components affect those
same recordings.

## Where published FPVS methods differ

These are examples of methods used in primary studies. They do not establish
an optimal recipe or the prevalence of a method across FPVS.

| Study | Processing choices and implications |
| --- | --- |
| [Barillon, Schiltz and Lochy (2025), §3.4](https://www.frontiersin.org/journals/human-neuroscience/articles/10.3389/fnhum.2025.1647925/full) | Filtered at 0.1–100 Hz, downsampled to 512 Hz, used ocular ICA on 37.5% of recordings, and replaced visually flagged electrodes with the mean of three neighbors. They averaged trial waveforms before the FFT and used ten neighboring bins per side for spectral normalization. This supports selective artifact review and explicit interpolation choices. |
| [Nador et al. (2025), EEG processing](https://pmc.ncbi.nlm.nih.gov/articles/PMC12394251/) | Used visual channel review, three-neighbor repair, 256 Hz sampling, a fourth-order 0.05–100 Hz Butterworth filter and ocular correction using external electrodes. Their whole-trial analysis transformed each trial before averaging amplitudes. This illustrates why selecting a filter family alone cannot reproduce a paper's endpoint. |
| [Retter and Rossion (2016)](https://doi.org/10.1016/j.neuropsychologia.2016.07.028) | The published FPVS procedure used a wider 0.1–120 Hz passband and mains-harmonic filtering. The Toolbox contract documents the exact width and skipping rules for its own FFT multi-notch implementation. |

Trial-wise amplitude averaging, alternative noise neighborhoods and new cohort
selection rules change the response definition. Adding any as a standard-output
option requires agreement across spectral eligibility, harmonic selection,
FullFFT consumers and exported provenance. The [harmonic selection contract](../architecture/statistics-tools.md)
describes the four current profiles. A named filter or interpolation option
does not imply complete replication of any published pipeline.
