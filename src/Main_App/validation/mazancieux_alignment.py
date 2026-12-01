"""Pair native sequence starts with independently recorded behavioural responses."""
import mne
import numpy as np
import pandas as pd


class AlignmentError(ValueError):
    """The raw recording cannot identify its behavioural trials."""


def match_blocks(events, source_length, sfreq, trials, frame_ms, pas_off_ms):
    codes = events[:, 2]
    starts = np.flatnonzero(codes == 10)
    samples = events[starts, 0]
    stops = np.r_[samples[1:], source_length]
    complete = stops - samples > 41.667 * sfreq if len(samples) else []
    if not any(complete) or len(trials) != len(frame_ms) or len(trials) != len(pas_off_ms):
        raise AlignmentError("No complete recorded sequences or incomplete behavioural timestamps.")
    # A missing onset can split an otherwise intact series of observed responses.
    # Match the independent PAS/accuracy series first, then attach real EEG onsets.
    pas = np.flatnonzero((31 <= codes) & (codes <= 34))
    expected_pas = 30 + trials.PAS.to_numpy()
    expected_accuracy = np.where(trials.accuracy == "Correct", 40, 41)
    observed_accuracy = np.zeros(len(pas), dtype=int)
    for k, pos in enumerate(pas):
        if pos + 1 < len(codes) and codes[pos + 1] in (40, 41):
            observed_accuracy[k] = codes[pos + 1]
    # The task sent the PAS value again on its nominal confidence TTL. Only
    # the behavioural log identifies confidence, so that TTL is not a cross-check.
    offsets = []
    for offset in range(len(trials) - len(pas) + 1):
        block = np.arange(len(pas)) + offset
        if (np.array_equal(codes[pas], expected_pas[block])
                and np.all((observed_accuracy == 0) | (observed_accuracy == expected_accuracy[block]))):
            offsets.append(offset)
    if not len(pas) or len(offsets) != 1:
        raise AlignmentError(f"Recorded PAS and accuracy markers admit {len(offsets)} contiguous response alignments.")
    offset = offsets[0]
    rows = trials.assign(behaviour_first_frame_ms=frame_ms, disposition="no_eeg_start").copy()
    for column in ("source_start_index", "source_start_sample", "recorded_pas_code", "recorded_accuracy_code"):
        rows[column] = pd.array([None] * len(rows), dtype="Int64")
    rows["pas_time_difference_seconds"] = np.nan
    for k, pos in enumerate(pas):
        rows.loc[offset + k, "recorded_pas_code"] = codes[pos]
        if observed_accuracy[k]:
            rows.loc[offset + k, "recorded_accuracy_code"] = observed_accuracy[k]

    kept, paired, unpaired = [], {}, []
    # Behavioural timestamps resolve to milliseconds and Status to native samples.
    # Require independent clock agreement if one of the two response TTLs is missing.
    tolerance_seconds = 0.005
    for i, pos in enumerate(starts):
        k = int(np.searchsorted(pas, pos))
        end = starts[i + 1] if i + 1 < len(starts) else len(codes)
        if k < len(pas) and pas[k] < end:
            block = offset + k
            delta = (events[pas[k], 0] - samples[i]) / sfreq - (pas_off_ms[block] - frame_ms[block]) / 1000
            rows.loc[block, "pas_time_difference_seconds"] = delta
            disposition = "incomplete_eeg_epoch"
            if complete[i]:
                if observed_accuracy[k] or abs(delta) <= tolerance_seconds:
                    disposition = "included"
                    kept.append(i)
                else:
                    disposition = "unconfirmed_missing_accuracy_marker"
        else:
            # A cutoff before the response can still identify a logged onset
            # when its interval from the preceding paired onset matches both clocks.
            prior = paired.get(i - 1)
            if complete[i] or prior is None or prior + 1 >= len(trials):
                unpaired.append(i)
                continue
            block = prior + 1
            delta = (frame_ms[block] - frame_ms[prior]) / 1000 - (samples[i] - samples[i - 1]) / sfreq
            if abs(delta) > tolerance_seconds or pd.notna(rows.loc[block, "recorded_pas_code"]):
                unpaired.append(i)
                continue
            disposition = "incomplete_eeg_epoch"
        paired[i] = block
        rows.loc[block, ["source_start_index", "source_start_sample", "disposition"]] = [i, samples[i], disposition]
    if not kept:
        raise AlignmentError("No complete EEG sequences have independently confirmed behavioural identities.")
    blocks = np.asarray([paired[i] for i in kept])
    interval_delta = np.diff(frame_ms[blocks]) / 1000 - np.diff(samples[kept]) / sfreq
    audit = {"source_code_10_samples": samples.tolist(), "retained_start_indices": kept,
             "retained_behavioural_blocks": blocks.tolist(), "behaviour_blocks": len(rows),
             "native_pas_to_behaviour_offset": offset,
             "missing_or_incomplete_blocks": rows.loc[rows.disposition != "included", "block"].tolist(),
             "unpaired_source_start_indices": unpaired, "successive_interval_difference_seconds": interval_delta.tolist(),
             "missing_accuracy_clock_tolerance_seconds": tolerance_seconds,
             "method": "Unique ordered sequence of native PAS and accuracy responses. An absent accuracy TTL needs independent agreement with the behavioural PAS clock."}
    return rows, audit


def read_alignment(bdf, behaviour_csv, trials):
    with mne.io.read_raw_bdf(bdf, include=["Status"], stim_channel="Status", verbose=False) as markers:
        events = mne.find_events(markers, shortest_event=1, verbose=False)
        frames = pd.read_csv(behaviour_csv, usecols=["block_num", "t_on_frame", "t_pas_off"])
        grouped = frames.groupby("block_num", sort=False)
        first, pas_off = grouped.t_on_frame.first(), grouped.t_pas_off.first()
        if (not np.array_equal(first.index, trials.block) or not np.isfinite(first).all()
                or not np.isfinite(pas_off).all()):
            raise AlignmentError("Behavioural block times do not agree with the response log.")
        return match_blocks(events, markers.n_times, markers.info["sfreq"], trials, first.to_numpy(), pas_off.to_numpy())
