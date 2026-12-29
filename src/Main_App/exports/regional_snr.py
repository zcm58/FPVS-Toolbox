"""Summarize fixed regional frequency responses from ordinary project FullFFT results."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from fractions import Fraction
from hashlib import file_digest
import json
from math import ceil, floor
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

from Main_App.io.condition_data import read_condition_sheet
from Main_App.io.spectral_data import read_full_fft_layout, read_spectral_sheet_selected_columns
from Main_App.io.xlsx_worksheet import xlsx_read_cache_scope
from Main_App.processing.spectral_eligibility import nearest_fft_bin
from Main_App.projects import load_project_dataset_index


@dataclass(frozen=True)
class Region:
    name: str
    electrodes: tuple[str, ...]
    targets: tuple[float, ...]


@dataclass(frozen=True)
class Noise:
    first: int = 2
    last: int = 10
    drop_low: bool = True
    drop_high: bool = True
    rank_radius: int = 10
    rank_metric: str = "snr"
    rank_skip: int = 0
    rank_drop_high: bool = False


BARNES_ARTICLE_NOISE = Noise(
    first=2, last=11, drop_low=False, drop_high=True,
    rank_radius=11, rank_metric="local_z", rank_skip=1, rank_drop_high=True,
)


BARNES_REGIONS = (
    Region("Left", ("P5", "P7", "PO7", "PO3", "O1"), (2., 4., 6.)),
    Region("Right", ("P6", "P8", "PO8", "PO4", "O2"), (2., 4., 6.)),
    Region("Oz", ("Oz",), (10.,)),
)


def _validate(regions, noise):
    if not regions or len({r.name.strip().casefold() for r in regions}) != len(regions):
        raise ValueError("Give each region a unique name.")
    for region in regions:
        labels = [s.strip().casefold() for s in region.electrodes]
        if not region.name.strip() or not labels or not all(labels) or len(set(labels)) != len(labels):
            raise ValueError("Each region needs a name and a list of distinct electrodes.")
        if (not region.targets or any(isinstance(hz, bool) or not isinstance(hz, (int, float)) for hz in region.targets)
                or not np.isfinite(region.targets).all() or min(region.targets) <= 0
                or len(set(region.targets)) != len(region.targets)):
            raise ValueError("Enter distinct positive frequencies for every region.")
    if any(type(n) is not int for n in (noise.first, noise.last, noise.rank_skip, noise.rank_radius)):
        raise ValueError("Use integer bin offsets and an integer ranking radius.")
    if any(type(flag) is not bool for flag in (noise.drop_low, noise.drop_high, noise.rank_drop_high)):
        raise ValueError("Noise and ranking exclusions must be boolean flags.")
    if not 1 <= noise.first <= noise.last or noise.rank_radius < 1:
        raise ValueError("Choose positive, ordered noise offsets and a positive ranking radius.")
    if noise.rank_metric not in {"snr", "local_z"}:
        raise ValueError("Choose SNR or local Z for individual ranking.")
    if not 0 <= noise.rank_skip < noise.rank_radius:
        raise ValueError("The number of adjacent ranking bins to skip must be smaller than the ranking radius.")
    retained = 2 * (noise.last - noise.first + 1) - noise.drop_low - noise.drop_high
    if retained < 1:
        raise ValueError("Noise exclusions leave no comparison bins.")
    if noise.rank_metric == "local_z" and retained < 2:
        raise ValueError("Local Z requires at least two retained noise bins for a sample standard deviation.")


def _check_frequency_support(path, metadata, frequencies, eligibility_cache=None, *, bin_indices=None):
    if path.suffix.lower() != ".fpvs" and not metadata.get("spectral_eligibility_fingerprint"):
        return "Applied passband and notch information unavailable in this historical export"
    from Main_App.processing.spectral_eligibility import spectral_eligibility_from_rows

    table = read_condition_sheet(path, sheet_name="Spectral Eligibility")
    protocol = metadata["frequency_protocol"]
    # Reuse only the last identical native table and protocol in this report.
    # A saved fingerprint alone cannot detect an edited target row.
    key = None
    if eligibility_cache is not None and path.suffix.lower() == ".fpvs":
        key = json.dumps((protocol, table.columns.tolist(), table.to_numpy(dtype=object).tolist()))
    domain = eligibility_cache.get(key) if key is not None else None
    if domain is None:
        domain = spectral_eligibility_from_rows(table.to_dict("records"), protocol=protocol)
        if key is not None:
            eligibility_cache.clear()
            eligibility_cache[key] = domain
    if domain.fingerprint != metadata.get("spectral_eligibility_fingerprint"):
        raise ValueError(f"{path.name} has inconsistent spectral eligibility metadata.")
    if "sampling_frequency_hz" in metadata or "fft_sample_count" in metadata:
        rate = metadata.get("sampling_frequency_hz")
        if (rate is None or metadata.get("fft_sample_count") != domain.analyzed_samples
                or Fraction(str(rate)) != domain.sampling_rate_hz):
            raise ValueError(f"{path.name}: FullFFT sampling rate or sample count conflicts with spectral eligibility.")
    # Native bins have exact frequencies even when rfftfreq lands a float
    # either side of an inclusive filter edge. Historical grids may lack N.
    values = frequencies if bin_indices is None else bin_indices

    def edge(hz, rounding):
        return float(hz) if bin_indices is None else rounding(hz / domain.bin_width_hz)

    low = edge(domain.applied_filter.applied_high_pass_hz, ceil)
    high = edge(domain.applied_filter.applied_low_pass_hz, floor)
    if np.any((values <= 0) | (values >= edge(domain.nyquist_hz, ceil)) | (values < low) | (values > high)):
        raise ValueError(f"{path.name}: a target, noise or ranking bin lies outside the usable passband.")
    width = domain.applied_notch.half_width_hz
    for center in domain.applied_notch.applied_centers_hz:
        if np.any((values > edge(center - width, floor)) & (values < edge(center + width, ceil))):
            raise ValueError(f"{path.name}: a target, noise or ranking bin overlaps an applied notch.")
    return "Verified against the applied filter and notch settings"


def _nearest_reported_bin(frequencies: np.ndarray, target: float) -> int:
    """Resolve ties on decimal workbook labels using the native grid's lower-bin rule."""
    right = int(np.searchsorted(frequencies, target))
    if right == len(frequencies):
        return right - 1
    if right == 0 or frequencies[right] == target:
        return right
    left = Fraction(str(frequencies[right - 1]))
    step = Fraction(str(frequencies[right])) - left
    return right - 1 + nearest_fft_bin(Fraction(str(target)) - left, step)


def _responses(path, regions, noise, eligibility_cache=None):
    columns, metadata = read_full_fft_layout(path)
    if not columns or columns[0] != "Electrode":
        raise ValueError(f"{path.name} lacks FullFFT electrode labels.")
    grid = metadata.get("frequencies_hz")
    freq = np.array(grid if grid is not None else [float(str(s).removesuffix("_Hz")) for s in columns[1:]])
    if freq.shape != (len(columns) - 1,):
        raise ValueError(f"{path.name} has inconsistent FullFFT frequencies and columns.")
    if len(freq) < 2 or not np.isfinite(freq).all() or np.any(np.diff(freq) <= 0):
        raise ValueError(f"{path.name} has an invalid FullFFT frequency axis.")
    targets = {hz for r in regions for hz in r.targets}
    if "sampling_frequency_hz" in metadata and "fft_sample_count" in metadata:
        bin_width = Fraction(str(metadata["sampling_frequency_hz"])) / int(metadata["fft_sample_count"])
        centers = {hz: nearest_fft_bin(Fraction(str(hz)), bin_width) for hz in targets}
    else:
        # A dropped bin shifts every noise offset across the gap. Four-decimal
        # Excel labels may have alternating steps but must admit one bin width.
        bins = np.arange(1, len(freq))
        tolerance = (5e-5 if grid is None else 0.0) + 4 * np.spacing(freq[1:])
        if freq[0] != 0 or (
            np.max((freq[1:] - tolerance) / bins) > np.min((freq[1:] + tolerance) / bins)
        ):
            raise ValueError(f"{path.name} requires a uniform FullFFT grid beginning at 0 Hz.")
        centers = {hz: _nearest_reported_bin(freq, hz) for hz in targets}
    extent = noise.rank_radius + noise.last
    if min(centers.values()) < extent or max(centers.values()) + extent >= len(freq):
        raise ValueError(f"{path.name} does not cover every target and its full noise and ranking window.")
    offsets = np.r_[np.arange(-noise.last, -noise.first + 1), np.arange(noise.first, noise.last + 1)]
    ranking = np.arange(-noise.rank_radius, noise.rank_radius + 1)
    ranking = ranking[(ranking == 0) | (np.abs(ranking) > noise.rank_skip)]
    center = noise.rank_radius - noise.rank_skip
    profile_bins = np.array(list(centers.values()))[:, None] + ranking
    bins = np.union1d(profile_bins.ravel(), (profile_bins[:, :, None] + offsets).ravel())
    support = _check_frequency_support(
        path, metadata, freq[bins], eligibility_cache,
        bin_indices=bins if "sampling_frequency_hz" in metadata and "fft_sample_count" in metadata else None,
    )
    frame = read_spectral_sheet_selected_columns(path, required_columns=["Electrode", *(columns[i+1] for i in bins)],
        included_electrodes_upper={e.strip().upper() for r in regions for e in r.electrodes})
    # The grid was checked above. Avoid copying it into every regional slice.
    frame.attrs.pop("spectral_metadata", None)
    positions = {label.strip().upper(): i for i, label in enumerate(frame.pop("Electrode"))}
    amplitudes = frame.to_numpy(dtype=float)
    measured = []
    for region in regions:
        electrodes = [e.strip().upper() for e in region.electrodes]
        missing = set(electrodes).difference(positions)
        if missing or len(positions) != len(frame):
            raise ValueError(f"{path.name}: missing or duplicate electrodes for {region.name}: {sorted(missing)}")
        indices = [centers[h] for h in region.targets]
        if len(set(indices)) != len(indices):
            raise ValueError(f"{region.name}: two requested frequencies map to the same FFT bin.")
        data = amplitudes[[positions[e] for e in electrodes]]
        if not np.isfinite(data).all() or np.any(data < 0):
            raise ValueError(f"{path.name} contains invalid spectral amplitudes for {region.name}.")
        profile_bins = np.array(indices)[:, None] + ranking
        numerator = data[:, np.searchsorted(bins, profile_bins)]
        flanks = np.sort(data[:, np.searchsorted(bins, profile_bins[:, :, None] + offsets)], axis=-1)
        retained = flanks[..., int(noise.drop_low):flanks.shape[-1] - int(noise.drop_high)]
        # Summing identical bins can shift the mean one ULP and turn a tie
        # against SNR = 1 into a positive Wilcoxon rank.
        flat = retained[..., 0] == retained[..., -1]
        noise_mean = np.where(flat, retained[..., 0], retained.mean(axis=-1))
        if not np.isfinite(numerator).all() or not np.isfinite(noise_mean).all() or (noise_mean <= 0).any():
            raise ValueError(f"{path.name}: incomplete data or zero noise for {region.name}.")
        profile = (numerator / noise_mean).mean(axis=(0, 1))
        target_snr = profile[center]
        if noise.rank_metric == "local_z":
            sd = retained.std(axis=-1, ddof=1)
            if np.any(flat) or not np.isfinite(sd).all() or np.any(sd <= 0):
                raise ValueError(f"{path.name}: local Z requires a positive sample standard deviation for {region.name}.")
            profile = ((numerator - noise_mean) / sd).mean(axis=0).mean(axis=0)
        target = profile[center]
        competitors = np.delete(profile, center)
        cutoff = np.partition(competitors, -2)[-2] if noise.rank_drop_high else competitors.max()
        row = dict(region=region.name, snr=float(target_snr), filter_support=support)
        if noise.rank_metric == "local_z":
            row["local_z"] = float(target)
        row[f"highest_{noise.rank_metric}"] = bool(target > cutoff)
        row["fft_bin_labels_hz"] = ",".join(str(freq[i]) for i in indices)
        measured.append(row)
    return measured, metadata.get("pipeline_preset")


def _check_recording_outputs(index):
    from Main_App.io.result_manifest import result_artifact_identity
    from Main_App.processing.condition_interpolation_state import require_no_pending_condition_interpolation
    from Main_App.processing.ledger_store import load_ledger
    from Main_App.processing.processing_ledger import require_current_preprocessing_qc_settings
    from Main_App.processing.recording_condition_outcomes import (
        CELL_PARTIALLY_RETAINED, CELL_READY, require_indexed_condition_outputs, require_pre_review_readiness,
    )

    root = index.project_root
    ledger = load_ledger(root)
    outcomes = require_indexed_condition_outputs(index, ledger)
    require_no_pending_condition_interpolation(root)
    require_current_preprocessing_qc_settings(
        root, ledger=ledger, required_processing_ids={r.recording_id or r.participant_id for r in index.workbooks},
    )
    if outcomes is None:
        return  # Historical workbook-only project.
    require_pre_review_readiness(outcomes)
    written = {
        (cell.processing_id.casefold(), cell.condition_label): (cell.export_receipt or {}).get("workbook_write")
        for cell in outcomes.cells if cell.status in {CELL_READY, CELL_PARTIALLY_RETAINED}
    }
    for record in index.workbooks:
        write = written.get(((record.recording_id or record.participant_id).casefold(), record.condition))
        if (not isinstance(write, Mapping) or not write.get("artifact")
                or write["artifact"] != result_artifact_identity(record.path)):
            raise ValueError(f"{record.path.name} differs from the processed recording. Refresh Processing.")


def _check_inputs(index):
    from Main_App.processing.pipeline_settings_freshness import (
        RECEIPT_KEY, REASON, pipeline_settings_identity,
    )
    for diagnostic in index.diagnostics:
        if diagnostic.code in {"duplicate_participant_condition_workbook", "duplicate_recording_condition_workbook"}:
            raise ValueError(diagnostic.message)
    roster = (index.manifest or {}).get("tools", {}).get("trial_recordings")
    if roster is None:
        _check_recording_outputs(index)
        return
    receipt_path = index.excel_root / "trial_recording_run.json"
    if not receipt_path.is_file():
        raise ValueError("Finish processing the imported trial recordings before exporting regional SNR.")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if receipt.get(RECEIPT_KEY) != pipeline_settings_identity(index.manifest):
        raise ValueError(REASON)
    outputs = receipt.get("outputs") or []
    expected = {(r["participant"], r["condition"]) for r in roster["rows"]}
    recorded = {(o["participant"], o["condition"]): o for o in outputs}
    if receipt.get("status") != "complete" or expected != recorded.keys() or len(outputs) != len(recorded):
        raise ValueError("The trial processing receipt is incomplete. Run Start Processing again.")
    records = (*index.workbooks, *index.excluded_workbooks)
    if {(r.participant_id, r.condition) for r in records} != expected:
        raise ValueError("The processed spectra differ from the imported trial roster. Check the project results.")
    for record in records:
        entry = recorded[record.participant_id, record.condition]
        if record.path != index.excel_root / entry["path"]:
            raise ValueError(f"Unexpected processed spectrum for {record.participant_id}, {record.condition}.")
        with record.path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != entry.get("sha256"):
                raise ValueError(f"{record.path.name} has changed since processing.")


def _reviewed_workbooks(index):
    state = ((index.manifest or {}).get("tools") or {}).get("frequency_domain_qc", {})
    if not isinstance(state, Mapping):
        raise ValueError("Invalid frequency-domain QC state. Review frequency-domain QC again.")
    # Custom FullFFT windows can be used before a harmonic review exists.
    if not any(key in state for key in (
        "review_complete", "review_decisions", "review_evidence", "last_review",
        "identity_scope", "manual_participant_exclusions", "manual_recording_exclusions",
    )):
        return index.workbooks
    from Main_App.processing.frequency_domain_qc import resolve_frequency_qc_coverage_decisions

    review = resolve_frequency_qc_coverage_decisions(index.project_root)
    if not review.review_complete:
        raise ValueError("Complete frequency-domain QC again before exporting regional SNR.")
    participant_cells = {(p, c.casefold()) for p, c in review.excluded_participant_conditions}
    recording_cells = {(r, c.casefold()) for r, c in review.excluded_recording_conditions}
    kept = []
    for record in index.workbooks:
        participant = record.participant_id.strip().upper()
        recording = (record.recording_id or "").strip().upper()
        condition = record.condition.strip().casefold()
        if (participant in review.excluded_participants or recording in review.excluded_recordings
                or (participant, condition) in participant_cells
                or (recording, condition) in recording_cells):
            continue
        kept.append(record)
    if not kept:
        raise ValueError("No recordings remain for regional SNR after frequency-domain QC exclusions.")
    return kept


def export_regional_snr(project_root, regions, noise):
    """Compute per-person SNR first, then within-group, visit and condition summaries."""
    _validate(regions, noise)
    root = Path(project_root).resolve(strict=True)
    index = load_project_dataset_index(root)
    _check_inputs(index)
    if not index.workbooks:
        raise ValueError("Start Processing to create FullFFT results for this project.")
    rows = []
    source_presets = {}
    eligibility_cache = {}
    for record in _reviewed_workbooks(index):
        source = record.path.relative_to(root).as_posix()
        try:
            with xlsx_read_cache_scope(), np.errstate(over="raise", invalid="raise", divide="raise"):
                measured, preset = _responses(record.path, regions, noise, eligibility_cache)
        except FloatingPointError as exc:
            raise ValueError(f"{record.path.name}: invalid regional response ({exc}).") from exc
        if preset is not None:
            source_presets[source] = preset
        for row in measured:
            rows.append(dict(participant=record.participant_id, condition=record.condition,
                             group=record.group_id or "", session=record.session_id or "",
                             source=source, **row))
    values = pd.DataFrame(rows)
    factors = ["group", "session", "condition", "region"]
    if values.duplicated(["participant", *factors]).any():
        raise ValueError("Multiple results represent the same participant, session, condition and region.")
    groups = []
    rank_column = f"highest_{noise.rank_metric}"
    for key, cell in values.groupby(factors, sort=False):
        diffs = cell.snr.to_numpy() - 1.
        if np.any(diffs):
            test = wilcoxon(diffs, alternative="greater", method="auto")
            statistic, p = float(test.statistic), float(test.pvalue)
        else:
            statistic, p = 0., 1.
        groups.append(dict(zip(factors, key, strict=True), n=len(cell), median=cell.snr.median(),
                           sd=cell.snr.std(), wilcoxon_v=statistic, p_greater=p,
                           **{rank_column: int(cell[rank_column].sum())}))
    parent = root / "Regional SNR"
    if parent.is_symlink() or parent.is_junction():
        raise ValueError("The Regional SNR folder must be inside the active project.")
    parent.mkdir(exist_ok=True)
    destination = parent / f"report-{uuid4().hex[:12]}"
    with TemporaryDirectory(dir=parent) as temp:
        result = Path(temp) / "report"
        result.mkdir()
        values.to_csv(result / "responses.csv", index=False)
        pd.DataFrame(groups).to_csv(result / "group.csv", index=False)
        (result / "method.json").write_text(json.dumps({
            "regions": [asdict(r) for r in regions], "noise": asdict(noise),
            **({"source_pipeline_presets": source_presets} if source_presets else {}),
            "signal": "Nearest FullFFT amplitude bin divided by mean pooled local noise per electrode and target.",
            "aggregation": "Equal weight per target and electrode.",
            "individual_rank": {
                "score": ("SNR" if noise.rank_metric == "snr" else
                          "(Amplitude minus mean pooled local noise) divided by its sample standard deviation (ddof=1)."),
                "comparison": "Target must strictly exceed every retained regional flank score.",
                "first_comparison_offset": noise.rank_skip + 1,
                "last_comparison_offset": noise.rank_radius,
                "discard_highest_flank_score_once": noise.rank_drop_high,
                "retained_flank_scores": 2 * (noise.rank_radius - noise.rank_skip) - int(noise.rank_drop_high),
                "response_flag_and_group_count": rank_column,
            },
            "group_test": "One-sided Wilcoxon signed-rank against SNR=1. Each group and visit is separate.",
        }, indent=2, allow_nan=False), encoding="utf-8")
        result.rename(destination)
    return destination
