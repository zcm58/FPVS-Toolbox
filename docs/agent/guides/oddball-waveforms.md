# Oddball-locked group waveforms

Open a processed project and choose **Tools → Oddball-Locked Waveforms**. Select groups, visits, conditions, and one or more electrodes or saved ROIs. Set the window in milliseconds and choose **Prepare / preview**. The vertical line marks the recorded digital oddball. The signal retains its sign and the figure reports amplitude in µV.

When a region named Fz includes several electrodes, **Fz (ROI)** identifies its average and **Fz** selects the single electrode. The figure and exported tables use the same labels. The ledger lists each region’s electrodes.

| Weighting | How each curve is calculated |
| --- | --- |
| Participant mean | Average every accepted epoch within a person across selected runs and visits, then weight people equally. |
| All epochs pooled | Weight every accepted epoch equally across people. |
| Equal runs (S11) | Average each run's epochs, average runs within each person, then weight people equally. |

**Paired conditions** includes people contributing to every selected condition for that group and ROI. If a condition is absent from the selected visits, no complete pair remains. Unpaired previews keep the selected panel order and identify conditions with no curves in **Counts** and the exported settings.

**±1 SEM** shows between-participant uncertainty for participant-weighted curves with at least two people. **Counts** shows the contributing people, epochs and runs per curve and run-level exclusions. Check the ledger for original and mapped marker samples, rounding errors, excluded windows, electrode membership and reviewed repairs.

Each [oddball onset](https://pmc.ncbi.nlm.nih.gov/articles/PMC4112211/) maps to the nearest EEG sample, with ties going to even offsets from the recording start. The [FFT crop](../architecture/fft-crop-method.md) follows the resampled trigger channel. If a marker rounds to sample 1,194 and the crop starts at 1,195, an epoch beginning at that marker is counted as an edge exclusion.

**One cycle** uses the exact project period, even when the displayed milliseconds round up. Editing either endpoint selects a custom window. Window and baseline end times are exclusive. Baseline subtraction uses each epoch's selected pre-marker interval. Exact base removal subtracts DC and all base multiples through the selected cutoff, including harmonics shared with the oddball. Both transformations are off by default.

**S11 settings** selects the 6/1.2 Hz study recipe with 120 s runs, 256 Hz EEG, a 0.1–50 Hz passband, base multiples through 48 Hz, a −125 to +700 ms window and a −125 to 0 ms baseline. The last included sample is +699.21875 ms. Matching the paper also requires the same reviewed ocular correction. Select the study's ROIs and conditions for its panel layout.

Drag selected conditions or ROIs in their lists to arrange panels. **Export bundle** writes a ZIP under the active project's `Oddball-Locked Waveforms` folder. It contains matched vector PDF and 600-DPI PNG figures, participant and group CSVs, the run ledger and analysis settings. Large selections span numbered figure pages with shared amplitude limits. Replace or keep both when an export already exists.

## Explore the prepared waveforms

After **Prepare / preview**, choose **Open live viewer**. In **Single ROI**, switch regions with the **Group / ROI** dropdown. Check a condition to show its curve, or click the color swatch after its name to change its line, legend and SEM color throughout the current viewer. Open **Counts** on the main page for participant and epoch totals.

In **Compare ROIs**, choose the first region in **Group / ROI** and the second in **Compare with**. Both regions must have been prepared for the same group. The panels show their shared conditions with linked time and amplitude axes. Each region retains its own contributing participants and epochs. Switches, colors and ERP overlays apply to both panels. Changing the analysis selection on the main page closes the viewer and requires a new preview.

Use the magnifier to drag a zoom rectangle or the hand to pan. Enter a symmetric amplitude limit in µV and choose **Apply scale** to keep the current time range. **Fit view** restores the full epoch and scales to the visible curves and any displayed SEM. Viewer controls affect the inspection window only. **Export bundle** follows the selections on the main page.

### ERP Overlays

Open **ERP Overlays** to shade published timing windows relative to the digital oddball. Each overlay starts switched off and spans only the part of the window covered by the prepared samples. The tab links directly to the papers discussing each component. [N170, P3b and N400 paper](https://doi.org/10.1016/j.neuroimage.2020.117465) · [N300 paper](https://doi.org/10.1093/texcom/tgab030)

The tool uses the project's reviewed processing snapshot, the dataset index and individual oddball markers. **Open Processing** returns to Home if sources, settings or reviews need refreshing. Complete Processing for affected recordings, then choose **Reload**. A cache miss in a current reviewed project invokes canonical preprocessing on demand. Sequence-onset-only inputs lack individual marker times. [Processing contract](../architecture/preprocessing-contract.md)

## Verification

The waveform calculation replayed the archived S11 corrected run inputs for 26 people, 249 runs, 36,603 digital markers and 35,607 accepted epochs. Using the archive's preprocessing environment and Toolbox's equal-run and group reductions, maximum absolute differences from the packaged CSVs were 1.67 × 10⁻¹⁵ µV over 82,680 participant values and 5.56 × 10⁻¹⁶ µV over 3,180 group values. The Windows desktop test follows Tools through export on a generated native BioSemi recording. Cold preparation and a validated cache hit produced identical sums. The ordinary processing path produced byte-identical result, metrics and spectra files against the pre-feature revision on that fixture.

Use the `oddball-waveforms` focused scope for the numerical and project tests. Registered Qt coverage exercises the menu, weighting changes, preview and export. [Numerical tests](../../../tests/processing/test_oddball_waveforms.py) · [Project and cache tests](../../../tests/processing/test_oddball_project.py) · [Desktop tests](../../../tests/gui/test_oddball_waveform_page.py)
