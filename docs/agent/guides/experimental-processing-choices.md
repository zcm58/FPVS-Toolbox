# Choosing an FPVS processing pipeline

Open **Settings → Processing → Guided setup** in an idle project. Follow the
pages in order or return to a stage from the final review. Saving records the
recipe and identifies results that need reprocessing. Start Processing runs it.
Editing the recipe or reviewing components leaves the source EEG intact.

### Start from a preset

On **Recording setup**, choose a starting pipeline to see its input requirements,
the stages it sets, and the evidence for those stages. **Apply to draft** fills
in those choices. You can also continue with the project's current settings.

| Starting point | What it sets |
| --- | --- |
| Toolbox processing defaults | Standard filter, target sampling rate and spectral measures for the selected hardware. Review the project's channel and timing settings before processing. |
| Barnes · filter and spectrum | The 0.1–100 Hz Letswave filter and undoubled FFT. Use your project's markers, reference and analysis window. |
| Barnes · original trial recordings | The source-specific recipe for the released BioSemi trial files. It includes the archive's one-native-sample timing correction. Import the Barnes trials before choosing this option. |
| Rifon Experiment 2 · standard spectrum | The doubled FFT and standard neighboring-bin measures. The full study replay also uses each participant's saved ICA and electrode-repair decisions. |
| Baker or De Rosa · target-frequency baseline | The named study's noise calculation at the project's target frequencies. Acquisition and epoch settings come from your project. |

Vandenheever's two facial-expression papers appear as a candidate awaiting
validation. See the [published study comparisons](published-study-replays.md) for
the tested inputs and outputs. Applying a preset to a new dataset still requires
checking its hardware, montage, markers, timing and artifact decisions.

After editing a setting, go to **Review** to see what differs from the applied
starting point. **Save pipeline** saves those choices. Newly processed results
record the preset name, version and changes in **FFT Metadata**. The full-audit
Excel workbook lists the settings by source in **Processing Presets** when its
inputs include a recorded preset. Incremental processing keeps the original
attribution for results it reuses. Choose **Reprocess** to generate new results
with the saved preset.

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

**Marker timing.** A run can have every marker and still stimulate at a
different rate from the analysis target. If the estimated base frequency
falls more than half an FFT bin away after allowing for sample rounding,
check the Studio frame schedule and independent timing evidence. Verify the
project frequencies before retaining the window. An alternative window
must match both the duration and number of oddball cycles.
[Timing checks](../architecture/fft-crop-method.md#marker-rate-and-fft-alignment)

**Adjacent triggers.** For Studio imports, a change from 101 to 11 can
mark the end of fixation and the start of a condition even if sampling
missed the low interval. The timing report counts both codes. A held
value counts once. If a code disappears during downsampling, compare
the native recording with the Studio log before accepting the run.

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

**Comparing amplitudes across recording rates.** When Toolbox downsamples
a continuous recording, [MNE applies a frequency-domain window](https://mne.tools/1.9/generated/mne.filter.resample.html).
The [Hann window](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.windows.hann.html)
scales a steady component at frequency `f` by approximately
`cos²(π f / native sampling rate)`. For a 27.6 Hz component downsampled
to 256 Hz, this step alone retains about 92% of the amplitude from 300 Hz
and 98% from 600 Hz. At 1.2 Hz both retain over 99.9%. Check the native
rate and resampling method before pooling amplitudes, especially at higher
harmonics. This estimate excludes other filters and does not apply to
native-rate analysis or onset-relative linear sampling.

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
select **Extended Infomax with ICLabel**. New selections suggest components
with a muscle, eye or heart score of **90% or higher**. Line noise and
channel noise start off. You can enable either class or edit any threshold.
One eye score covers blinks and eye movements. Brain and Other scores are
shown during review. Open the information button beside **ICLabel thresholds**
for the publications. **Use FPVS defaults** restores the preset in the draft.
Existing projects keep their saved choices unless you change and save them.

Ossandón et al. presented images at 6 Hz with faces at 1.2 Hz and removed
components scoring **strictly above 90%** for muscle, eye or heart. Toolbox
includes exactly 90% and asks for human confirmation. The authors fit Infomax
on 0.1–45 Hz data. Toolbox fits extended Infomax on a 1–100 Hz copy.
The study supplies a precedent for the thresholds and did not compare cutoffs
to establish an optimum.
[Ossandón et al. (2025)](https://doi.org/10.1016/j.cortex.2025.04.007) ·
[Read §2.6.1 (PDF)](https://15138e68bf.clvaw-cdnwnd.com/1caef9d353414e8be4f34c4530c14df0/200002036-1983e19840/Ossandon2025.pdf#page=5).

Related frequency-tagging protocols use different criteria. In a spatial
attention task with two simultaneous flickers, Ladouce and Dehais used a
cutoff above 70% for six classes, including Other.
[Ladouce & Dehais (2024), §2.5](https://doi.org/10.1162/imag_a_00223).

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

### Target-frequency baseline

In **Settings → Processing → Guided setup → Spectra & responses**, choose
**Target-frequency baseline → Baker et al. · remove each side’s maximum**
and save the pipeline before processing. The default is **FPVS neighboring-noise
metrics**. The Baker option changes how each electrode's target BCA and SNR
are calculated. Cohort harmonic selection and the FullSNR spectrum have
separate methods. [Study](https://doi.org/10.1037/emo0001514) · [Authors’ analysis scripts](https://osf.io/pn245/)

The Baker method takes bins 2 through 12 on each side, removes all occurrences
of the maximum on each side, and averages the remaining bins together. BCA
subtracts that mean from the target amplitude. SNR divides by the mean when
it is nonzero. The authors’ first three spectrum bins use only the right side,
and the last three use only the left. Elsewhere, the calculation uses the
available finite neighbors. If all candidates tie, the exported metric stays
unavailable at its original frequency. Toolbox also reports its descriptive
local Z using the population standard deviation of these retained bins.
Baker’s separate group harmonic-detection Z uses a different calculation.

For **De Rosa et al.**, choose **Undoubled magnitude · |FFT|/N** and **De Rosa
et al. · trim the pooled minimum and maximum**. Their baseline pools the ten
frequency bins on each side at offsets 2–11 and drops the first minimum and
maximum. On the same waveform, undoubled FFT amplitudes and their BCA are
half the default amplitude scale. The paper's ROI analysis uses the first
four oddball and first four base harmonics. The study replay uses these
fixed lists and the authors’ deposited amplitude spectra. [Study](https://doi.org/10.1016/j.cortex.2022.01.005) · [Archive](https://osf.io/tcrq8/)

Both methods leave local Z unavailable when all retained noise bins are equal.
The noise standard deviation is zero. BCA and SNR keep their usual rules.

Ordinary project processing checks each target and its actual noise bins
against the project protocol, filters and notches. Inspect **Spectral
Eligibility** and **Spectral Metric QC** for the exact candidate and retained
bins, availability and rejection reasons. Rerun recordings with one baseline
before combining their results.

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
