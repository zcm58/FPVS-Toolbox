# Check when the stimulus appeared on screen

**Tools → Photodiode Timing** compares the experiment's recorded event markers
with the change in light measured on the screen. Both signals must be present
in the same EEG recording. For example, a delay of **+12 ms** means the sensor
detected the change 12 milliseconds after the recorded marker.

## Set up the sensor

Place the sensor over the screen patch that changes with the event you want to
check. Record a few isolated flashes before collecting data. Confirm that the
sensor channel responds to each flash, note whether its voltage rises or falls
when the patch brightens, and write down the channel name and stimulus marker code.

| Recording system | Where to connect and what to save |
| --- | --- |
| BioSemi ActiveTwo or Active2.5 | Plug the matching BioSemi photo sensor cord into the **Ergo** input on an A/D box equipped with that input. In ActiView, include the sensor's voltage channel and the event markers in the BDF. [BioSemi ActiveTwo accessories](https://www.biosemi.com/accessoires_A2.htm) · [BioSemi trigger and sensor connections](https://www.biosemi.com/faq/trigger_signals.htm) |
| BioSemi ActiveThree | Plug the **A3 photo sensor** into one of the six **AUX** inputs on the A/D box. Check the detected sensor channel in ActiView and confirm that its waveform appears in the saved BDF. [BioSemi ActiveThree accessories](https://www.biosemi.com/accessoires.htm) |
| Brain Products | Plug the **Brain Products Photo Sensor** into a compatible amplifier **AUX** input, such as an AUX input on an actiCHamp Plus. Enable that channel in BrainVision Recorder and record the stimulus markers with it. If you use StimTrak to produce light-trigger events, also save the analogue light signal for this review. [Brain Products timing setup](https://pressrelease.brainproducts.com/timing-verification/) · [actiCHamp Plus recording setup](https://pressrelease.brainproducts.com/eeg-eyetracking-lab/) |

A BioSemi trigger bit or a StimTrak marker on its own provides no light waveform
for Toolbox to measure. To check display timing, choose the marker **sent by the
experiment** as the reference. Comparing the light signal to a marker generated
by the sensor itself measures a different delay.

## Make one report

1. Open **Tools → Photodiode Timing** and choose the recording. For BioSemi,
   select the original closed, classic continuous `.bdf`. For BrainVision,
   select the continuous binary `.vhdr` or `.bvrh` header and keep its
   companion files together.
2. Choose the **light sensor channel** you recorded, the **event marker** for
   the flash, and whether the light channel's voltage rises or falls when the
   screen brightens. Use your recording notes to confirm these choices. If
   your marker code is missing from the suggestions, enter it.
3. Choose **Create report** and a new `.xlsx` filename. The default detection
   settings estimate the light and dark levels from the recording. If the tool
   cannot distinguish them, check that you selected the sensor channel.
   **Detection settings** lets you enter thresholds measured in your test
   recording and adjust the time window around each marker.
4. Choose **Open report** to open the workbook in your spreadsheet application.
   Start with the overview, then inspect the individual markers in the same
   workbook. Save it alongside the recording and the acquisition notes.

## Read the results

| Result | How to interpret it |
| --- | --- |
| **Matched** | One light change matched one marker within the chosen time window. The median delay summarizes only these rows. |
| **Missing** | The sensor did not cross the threshold in that window. Check the sensor placement, chosen marker and direction of the voltage change. |
| **Ambiguous** | Multiple light changes fell in the window, two markers could claim the same change, or a BioSemi trigger was already active at recording start. Check for other flashes and record a short baseline before the first trigger. |

Check how many markers matched before interpreting the median. Blank delays
indicate unresolved occurrences. Delay is measured in whole recording samples.
At 250 Hz, for example, one sample is 4 ms. A negative delay means the sensor
crossed the threshold before the recorded trigger.

## Detection and recording details

- Manual thresholds are in microvolts (µV). For a rising transition the detector
  must first see the low level, then reach the high level. Falling polarity
  reverses the sequence. A sample exactly on a threshold counts. Toolbox uses
  the [BDF calibration](https://www.biosemi.com/faq/file_format.htm) to resolve
  equalities in µV. Pick limits between the observed bright and dark levels
  that leave room for noise. The delay window includes both endpoints. A
  negative lower bound allows a light change before the marker.
- Automatic detection estimates both levels from up to 16 windows of at most
  2,048 samples each. Short recordings that fit this limit are read continuously.
  Gaps between windows cannot establish a transition. The delay calculation
  uses the entire recording.
- BioSemi uses nonzero `Status` changes on the recording's sample grid, including
  an active code at sample zero. That first level can be part of an earlier
  pulse, so it stays in the report without a delay. A BrainVision stimulus
  marker at sample zero has an explicit onset. The 16 BioSemi trigger inputs give codes 1–65535.
  A recorder flag at the start leaves codes intact. A resume after a pause
  stops the review because the gap duration is unknown. This review supports
  classic BDF recordings with a common channel sampling rate. BDF+ and
  mixed-rate channels are outside this workflow.
- **Check trigger inputs** appears when only inputs 9–16 changed while
  the low byte remained nonzero. Toolbox compares all [16 BioSemi inputs](https://www.biosemi.com/faq/trigger_signals.htm).
  Studio's digital timing preset uses inputs 1–8. For example, a change
  from 1079 to 55 clears input 11 while the low byte stays at 55. If
  input 11 carries the detector, that change could make the apparent delay
  zero. Check the preceding Status in **Marker details** against the wiring
  before using the reported median. The CSV includes the same preceding
  word in `previous_status_if_low_byte_held` for affected recordings.
- For BrainVision, choose the stimulus marker number (for example, enter
  `7` for `Stimulus/S 7`). The reader treats response events separately.
  It rejects segmented recordings, duplicate selected events on one sample
  and identical selected events on adjacent samples.
- Toolbox reads the original samples in blocks. Review limits are 100,000
  occurrences of the selected marker, 1,000,000 detected edges, and 8 MiB per
  BrainVision metadata file. The review does not realign epochs or change a
  project QC decision.
