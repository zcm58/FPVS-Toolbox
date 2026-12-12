# Oddball-locked group waveforms

Open a processed project and choose **Tools → Oddball-Locked Waveforms**. Select groups, visits, conditions, and one or more electrodes or saved ROIs. Set the epoch window in **Setup** and choose **Prepare preview**. The tool opens **Figure preview** when the waveforms are ready. Return to **Setup** to inspect the selection or adjust it before preparing another preview. The vertical line marks the recorded digital oddball. The signal retains its sign and the figure reports amplitude in µV.

| Weighting | How each curve is calculated |
| --- | --- |
| Participant mean | Average every accepted epoch within a person across selected runs and visits, then weight people equally. |
| All epochs pooled | Weight every accepted epoch equally across people. |
| Equal runs (S11) | Average each run's epochs, average runs within each person, then weight people equally. |

**Plot regions** starts with the ROI definitions captured during project processing. Projects without a captured ROI definition use the current **Settings → ROIs** definitions.

Open **Scalp map… → Individual electrodes** and click each electrode you want to plot separately. Under **Custom ROIs**, name a region and select its electrodes on the same BioSemi map used in Settings. Each named region produces one waveform averaged across its members. Channels absent from every reviewed recording are disabled. Recorded channels without a BioSemi map position appear under **Other recorded electrodes**.

Choose **Apply to waveforms** to add the selections to Setup. Reopen the map to revise or remove them. These additions belong to the open project's waveform workspace and survive Reload while their inputs are available. The export ledger records the electrodes used in each run. To save a reusable Toolbox definition, use **Settings → ROIs**.

The preview identifies the group and weighting above the artwork. The manuscript figures use condition names in the legend and **Time (ms)** on the x-axis. For figures with two different groups, the preview identifies the left and right columns and the bundle records their order in `settings.json`.

**Paired conditions** includes people contributing to every selected condition for that group and ROI. **±1 SEM** shows between-participant uncertainty for participant-weighted curves with at least two people. **Counts** shows the contributing people, epochs and runs per curve and run-level exclusions. Check the ledger for original and mapped marker samples, rounding errors, excluded windows, electrode membership and reviewed repairs.

Setup opens with a −50 to +600 ms epoch. Start can range from −100 to 0 ms and stop can extend to +830 ms. Stop times are exclusive. **Presets → One cycle (830 ms maximum)** starts at zero and ends at the shorter of the project's oddball period and 830 ms.

**Subtract pre-marker mean** reveals the baseline interval and subtracts that interval's average from every sample in the same epoch. Exact base removal subtracts DC and the specified base multiples over each full run, including harmonics shared with the oddball. The cutoff includes exact decimal multiples, so 19.2 Hz includes the third harmonic of 6.4 Hz. Both transformations are off by default.

**S11 (100 ms baseline)** adapts the archived −125 to +700 ms recipe to the Setup limits. It uses a −100 to +700 ms epoch and a −100 to 0 ms baseline, equal-run weighting and two conditions per panel. The preset checks for 120 s runs, 256 Hz EEG, 6/1.2 Hz stimulation, a 0.1–50 Hz passband and base removal through 48 Hz. The shorter baseline can change the waveform level relative to the published analysis.

Drag selected conditions or ROIs in their lists to arrange panels. **Export bundle** writes a ZIP under the active project's `Oddball-Locked Waveforms` folder. It contains matched vector PDF and 600-DPI PNG figures, participant and group CSVs, the run ledger and analysis settings. Large selections span numbered figure pages with shared amplitude limits. A missing curve leaves its place and color in the selected panel. A one-sample interval appears as a point. Replace or keep both when an export already exists.

## Explore the prepared waveforms

From **Figure preview**, choose **Open live viewer**. In **Single ROI**, switch regions with the **Group / ROI** dropdown. Check a condition to show its curve, or click the color swatch after its name to change its line, legend and SEM color throughout the current viewer. Open **Counts** on the main page for participant and epoch totals.

In **Compare ROIs**, choose the first region in **Group / ROI** and the second in **Compare with**. Both regions must have been prepared for the same group. The panels show their shared conditions with linked time and amplitude axes. Each region retains its own contributing participants and epochs. Switches, colors and ERP overlays apply to both panels. Changing the analysis selection on the main page closes the viewer and requires a new preview.

Use **Zoom** to drag a rectangle or **Pan** to move through the traces. Switching between prepared ROIs preserves a manually adjusted time or amplitude range. Drag the divider beside the condition list to give long names or the plots more space. Enter a symmetric amplitude limit in µV and choose **Apply scale** to keep the current time range. **Fit view** restores the full epoch and scales to the visible curves and any displayed SEM. Viewer controls affect the inspection window only. **Export bundle** follows the selections on the main page.

### ERP Overlays

Open **ERP Overlays** to shade published timing windows relative to the digital oddball. Each overlay starts switched off and spans only the part of the window covered by the prepared samples. The tab links directly to the papers discussing each component. [N170, P3b and N400 paper](https://doi.org/10.1016/j.neuroimage.2020.117465) · [N300 paper](https://doi.org/10.1093/texcom/tgab030)

The tool uses the project's reviewed processing snapshot, the dataset index and individual oddball markers. **Open Processing** returns to Home if sources, settings or reviews need refreshing. Complete Processing for affected recordings, then choose **Reload**. A cache miss in a current reviewed project invokes canonical preprocessing on demand. Sequence-onset-only inputs lack individual marker times. [Processing contract](../architecture/preprocessing-contract.md)

If the requested FIR cannot run, Toolbox stops before generating a waveform.
Check the reported source and target rates and the approved processing settings.
The acquisition header alone cannot establish that Toolbox filtering succeeded.
For older results with a 512 Hz target, check the processing log for filter
failures and reprocess affected recordings before using their exports. A
replacement recording requires a fresh review. Older waveform caches rebuild
on demand.

## Verification

The waveform calculation replayed the archived S11 corrected run inputs for 26 people, 249 runs, 36,603 digital markers and 35,607 accepted epochs. Using the archive's preprocessing environment and Toolbox's equal-run and group reductions, maximum absolute differences from the packaged CSVs were 1.67 × 10⁻¹⁵ µV over 82,680 participant values and 5.56 × 10⁻¹⁶ µV over 3,180 group values. The Windows desktop test follows Tools through export on a generated native BioSemi recording. Cold preparation and a validated cache hit produced identical sums. The ordinary processing path produced byte-identical result, metrics and spectra files against the pre-feature revision on that fixture.

Use the `oddball-waveforms` focused scope for the numerical and project tests. Registered Qt coverage exercises the menu, weighting changes, preview and export. [Numerical tests](../../../tests/processing/test_oddball_waveforms.py) · [Project and cache tests](../../../tests/processing/test_oddball_project.py) · [Desktop tests](../../../tests/gui/test_oddball_waveform_page.py)
