"""Read one reviewed recording at the canonical post-preprocessing boundary."""

from dataclasses import dataclass

from Main_App.processing.pipeline_plan import pipeline_fingerprint_payload

from Main_App.processing.oddball_waveforms import EpochOptions, RunTrace, epoch_sum


@dataclass(frozen=True)
class RecordingSelection:
    participant: str
    recording: str
    group: str
    session: str
    conditions: tuple
    regions: dict
    options: EpochOptions


def recording_traces(raw, request, settings, protocol, events, source, target):
    if any(a["description"].strip().casefold().startswith("bad_acq_skip") for a in raw.annotations):
        raise ValueError("BAD_ACQ_SKIP indicates missing samples. Use a continuous recording.")
    scalp = set(settings["_fpvs_retained_scalp_channels"]) - set(raw.info["bads"])
    regions = {name: members for name, members in request.regions.items() if members and set(members) <= scalp}
    picks = sorted({ch for members in regions.values() for ch in members})
    occurrences = {
        (o["condition_code"], o["repetition_index"]): o for o in events["marker_integrity_plan"]["occurrences"]
    }
    rate = float(raw.info["sfreq"])
    methods = pipeline_fingerprint_payload(settings)
    traces, omitted = [], []
    accepted_keys = set()
    for span in target["spans"]:
        label = span["condition_label"]
        if label not in request.conditions:
            continue
        key = span["condition_code"], span["repetition_index"]
        accepted_keys.add(key)
        o = occurrences[key]
        markers = o["retained_marker_samples"]
        if not markers:
            raise ValueError(f"{label}: individual oddball markers unavailable.")
        coords = span["target_coordinates"]
        start, stop = coords["start_relative_sample"], coords["stop_relative_sample"]
        for name in request.regions.keys() - regions.keys():
            omitted.append(
                dict(
                    recording=request.recording,
                    condition=label,
                    run=span["occurrence_key"],
                    region=name,
                    observed=len(o["raw_marker_samples"]),
                    reason="missing or unresolved electrodes",
                    channels=sorted(set(request.regions[name]) - scalp),
                )
            )
        if not regions:
            continue
        data = raw.get_data(picks=picks, start=start, stop=stop)
        annotated_gaps = []
        for a in raw.annotations:
            if a["description"].lower().startswith(("bad", "edge")):
                begin, end = (
                    round((v - raw.first_time) * rate) - start for v in (a["onset"], a["onset"] + a["duration"])
                )
                if end > 0 and begin < stop - start:
                    annotated_gaps.append((begin, end, a.get("ch_names", ())))
        for name, electrodes in regions.items():
            gaps = [(begin, end) for begin, end, channels in annotated_gaps
                    if not channels or not set(electrodes).isdisjoint(channels)]
            signal = data[[picks.index(ch) for ch in electrodes]].mean(axis=0)
            times, total, count, evidence = epoch_sum(
                signal,
                markers,
                source_origin=source["source_grid"]["first_samp"],
                source_rate=source["source_grid"]["sfreq_hz"],
                rate=rate,
                target_origin=raw.first_samp,
                target_start=coords["start_sample"],
                base=float(protocol.presentation_rate_hz),
                oddball=float(protocol.oddball_rate_hz),
                lowpass=float(raw.info["lowpass"]),
                highpass=float(raw.info["highpass"]),
                options=request.options,
                gaps=gaps,
            )
            evidence.update(
                channels=list(electrodes),
                observed=len(o["raw_marker_samples"]),
                duplicates=len(o["raw_marker_samples"]) - len(markers),
                marker_code=o["oddball_marker_code"],
                span=span["fingerprint"],
                source_coordinates=span["source_coordinates"],
                target_coordinates=coords,
                marker_plan=span["marker_plan_fingerprint"],
                processed_rate=rate,
                native_rate=source["source_grid"]["sfreq_hz"],
                processing=settings.get("_fpvs_processing_fingerprint"),
                highpass=raw.info["highpass"],
                methods=methods,
                lowpass=raw.info["lowpass"],
                reference=[
                    settings.get("ref_channel1", settings.get("ref_chan1")),
                    settings.get("ref_channel2", settings.get("ref_chan2")),
                ],
                interpolated=settings.get("_fpvs_interpolated_channels", []),
                condition_repair=settings.get("_fpvs_condition_interpolation_provenance", {}),
                ocular_review=settings.get("ica_artifact_review", {}),
                base_hz=float(protocol.presentation_rate_hz),
                oddball_hz=float(protocol.oddball_rate_hz),
            )
            traces.append(
                RunTrace(
                    request.group,
                    request.participant,
                    request.session,
                    request.recording,
                    label,
                    span["occurrence_key"],
                    name,
                    times,
                    total,
                    count,
                    evidence,
                )
            )
    for key, o in occurrences.items():
        if o["condition_label"] in request.conditions and key not in accepted_keys:
            omitted.append(
                dict(
                    recording=request.recording,
                    condition=o["condition_label"],
                    repetition=o["repetition_index"],
                    run=f"{o['condition_code']}:{o['repetition_index']}",
                    observed=len(o["raw_marker_samples"]),
                    reason="excluded occurrence",
                )
            )
    return {"status": "ok", "traces": traces, "omitted": omitted}
