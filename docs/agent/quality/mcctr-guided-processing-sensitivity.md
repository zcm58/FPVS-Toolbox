# MCCTR guided processing sensitivity

On 2026-11-30, seven real MCCTR recordings were processed with settings saved
through Guided setup on Toolbox commit `56845e1b`. The seven were the first
recordings in participant-number order with all six conditions in the archived
benchmark. Each recipe produced 42 participant-condition exports. This
within-recording comparison measures how the controls affect the exported
signals in this sample.

## Repeating the comparison

1. In separate project copies, reproduce the study FIR recipe with the
   original reviewed channel decisions. Use its 0.1–50 Hz Hamming FIR,
   60 Hz mains setting, 64-channel BioSemi montage and 256 Hz analysis grid.
   Each condition contributes one retained 120-second interval.
2. Freeze the realized electrode repairs for each recording, disable fresh
   kurtosis selection in the comparison copies, and repeat the FIR run as a
   control. Keep the same reference, markers, event windows and repair method
   across recipes.
3. In Guided setup, compare order-2 and order-6 forward–backward Butterworth
   filters with the same cutoffs and ICA off. Then raise only the order-6
   high-pass cutoff to 1.2 Hz. Orders are per pass.
4. For the 0.1–50 Hz order-6 recipe, fit extended Infomax with seed 97 and
   a 200-iteration limit. Use the same fitted model for each recording in
   both ICA comparisons. In component review, first keep all components,
   then in the paired copy exclude only the first displayed component.
   Save each decision and rerun processing. This prespecified exclusion
   tests whether a manual decision reaches the exports.
5. Compare the native FFT amplitudes across matched electrodes, frequencies
   and event windows. Compute summed baseline-corrected amplitude (BCA) at
   1.2, 2.4, 3.6, 4.8 and 7.2 Hz. Average across the scalp and the six
   conditions within each participant, then give each participant equal weight.

Every project requested seven workers. The five ICA-off runs reached seven
concurrent workers. The native scheduler processed ICA recordings one at a time.

## Measured effects

| Setting change | 1.2 Hz oddball amplitude | 6 Hz base amplitude | 42 Hz harmonic amplitude |
| --- | ---: | ---: | ---: |
| Butterworth order 2 to order 6 | −0.08% | +0.02% | +33.23% |
| Order 6 high-pass from 0.1 to 1.2 Hz | −50.55% | −0.03% | +1.11% |
| ICA off to keep all components | 0% | 0% | 0% |
| Keep all to exclude the first component | −29.13% | −4.90% | +0.91% |

The percentages compare seven-participant means. At the 1.2 Hz high-pass
cutoff the FFT still reported the fundamental, but the BCA noise window
extended below the cutoff. All 42 exports marked the fundamental BCA
unavailable, so that recipe has no complete five-harmonic sum. Empty cells
in the [aggregate measurements in µV](data/mcctr-guided-processing-sensitivity.csv)
denote unavailable values. The CSV also reports the sum over the four
harmonics eligible in every recipe.

Both controls reproduced their references bit for bit. The original FIR
outputs matched the archived spectra. Freezing the electrode repairs
preserved those outputs, and keeping every ICA component preserved the
order-6 ICA-off outputs. For each of the latter two checks, all 41,290,368
full-spectrum amplitudes matched across the 42 exports. Continuous EEG,
retained epochs and target FFT, SNR, Z and BCA outputs also matched.
Source recording hashes and the original project manifest were verified
after processing.

Excluding the first component lowered mean summed oddball BCA from 0.24167
to 0.22537 µV. Component identity can differ between recordings. Six of
seven fits reached the iteration limit, and the selected components had
no adjudicated artifact labels. These results verify manual exclusion and
leave its value for physiological artifact removal open.
