# Review recorded photodiode timing

Use **Tools → Photodiode Timing** to measure when a recorded light signal
crosses a threshold relative to a recorded trigger. A positive delay means
the light transition followed the trigger. This measures the combined timing
of the marker and sensor paths at the sensor's screen position.

## What to record

Capture the sensor as a calibrated analogue voltage channel on the same
sample clock as the event markers. Keep the original continuous recording
and its companions. Record which marker code should correspond to which change
on the screen, where the sensor was placed, and whether more light increased
or decreased the recorded voltage. If the sensor observes a flickering patch,
consider how many transitions of the selected polarity to expect per marker.

For a bench check, record repeated isolated light transitions with known
marker codes on your own monitor and acquisition system. Inspect examples of
the unfiltered bright and dark plateaus in the recorder. Pick thresholds
between them, allowing enough separation to reject noise. Display scanout,
pixel response and the sensor circuit can all affect what you measure. A
photodiode threshold crossing is an operational definition of onset.
[Psychtoolbox photodiode measurement](https://psychtoolbox.org/docs/PsychPhotodiode)

## Run the review

1. Select the recording and the actual sensor channel. Select the trigger
   code associated with the transition. A voltage label alone cannot identify
   which input the laboratory wired to the diode.
2. Enter low and high thresholds in **µV**. For a rising edge, the detector
   must first see a sample at or below the low threshold. It then records the
   first sample at or above the high threshold. Falling polarity reverses the
   sequence. Starting on the active plateau does not create an edge.
3. Set the earliest and latest plausible delay in milliseconds relative to
   each marker. A negative lower bound allows light transitions before the
   marker. Both endpoints are inclusive on the original integer sample grid.
4. Review the individual occurrences as well as the summary. **Matched**
   means that one eligible edge and one marker could claim each other.
   **Missing** means no eligible transition was found. **Ambiguous** includes
   multiple transitions in the window or two markers competing for one
   transition. Missing and ambiguous rows have no latency estimate.
5. Use **Save CSV** and choose a new filename to keep the review. The file
   includes each occurrence, the original zero-based sample numbers, sampling
   rate, channel, thresholds, polarity and delay window. Blank edge and delay
   cells indicate an unresolved occurrence. Keep the recording and its
   acquisition notes with the report so the measurements can be reproduced.

## Recording formats on this branch

| Source to select | Timing evidence |
| --- | --- |
| Closed, continuous classic BioSemi `.bdf` | Select a voltage channel recorded on the same sample grid as `Status`. A change to the selected nonzero Status code starts a marker, including at sample zero. Enter the code as decoded by Toolbox's BIDS Status table (low 17 bits). A recorder status flag in bit 16 can therefore change the code. |
| Continuous binary BrainVision `.vhdr` or `.bvrh` | Keep the data and marker companions alongside the header. Select the code of a recorded `Stimulus/S` event. A response with the same number is a different event. Duplicate selected events on one sample or identical events on adjacent samples are rejected by the Toolbox marker reader. |

BDF+, mixed-rate BDF channels, and segmented BrainVision recordings are outside
this review. A Studio trigger log alone contains no sensor samples. The
diagnostic compares only occurrences of the selected code, so confirm that any
other stimulus shown within the window could not have produced the same edge.

The review reads signal samples in blocks. It stops with an error above
100,000 occurrences of the selected marker, 1,000,000 detected edges, or
8 MiB per BrainVision metadata file. In a long recording, a high edge count
may indicate the wrong sensor channel or thresholds inside the noise band.

One sample at 250 Hz spans 4 ms. Additional decimal places in a converted
latency do not improve that resolution. A flat trace, a sensor with reversed
polarity, or an incorrect threshold can all produce missing matches. A wide
window during periodic stimulation can legitimately produce ambiguity. Use
the bench measurement to set the window before interpreting study results.

This experimental review reads the original samples. Epoch alignment, EEG
processing, project QC decisions and saved markers keep their existing rules.
Acquisition and generation of an on-screen optical marker belong to the
stimulus presentation and recording systems.
