"""Render and publish the exact group traces shown in the waveform preview."""

from dataclasses import asdict
import csv
import io
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from matplotlib import rc_context
from matplotlib.figure import Figure

from Main_App.exports.figure_style import FIGURE_EXPORT_DPI, matplotlib_figure_rcparams
from Main_App.processing.oddball_waveforms import summarize
from Main_App.projects.manifest_store import project_manifest_transaction


class PreparedCurves(dict):
    """Keep the selected panel slots even when a region has missing curves."""

    def __init__(self, curves, conditions, regions):
        region_index = {name: i for i, name in enumerate(regions)}
        condition_index = {name: i for i, name in enumerate(conditions)}
        self.condition_order = tuple(condition_index)
        available = {key[2] for key in curves}
        self.unavailable = tuple(name for name in condition_index if name not in available)
        keys = sorted(curves, key=lambda k: (region_index[k[1]], condition_index[k[2]], k[0]))
        super().__init__((key, curves[key]) for key in keys)


def condition_order(curves):
    if isinstance(curves, PreparedCurves):
        return list(curves.condition_order)
    return list(dict.fromkeys(c for _, _, c in curves))


def figure_pages(curves, pairs):
    groups = sorted({g for g, _, _ in curves})
    regions = list(dict.fromkeys(r for _, r, _ in curves))
    conditions = condition_order(curves)
    per_panel = 2 if pairs else 6
    panels = [conditions[i : i + per_panel] for i in range(0, len(conditions), per_panel)]
    columns = [(group, subset) for group in groups for subset in panels]
    pages = []
    for r in range(0, len(regions), 3):
        rows = regions[r : r + 3]
        for c in range(0, len(columns), 2):
            panel_columns = columns[c : c + 2]
            if any(
                (group, roi, condition) in curves
                for group, subset in panel_columns for roi in rows for condition in subset
            ):
                pages.append((rows, panel_columns))
    return pages


def figure_bytes(runs, curves, band, page, fmt):
    regions, columns = page
    with rc_context(matplotlib_figure_rcparams()):
        fig = Figure(figsize=(max(5, 3.2 * len(columns)), max(3, 2.1 * len(regions))), layout="constrained")
        axes = fig.subplots(len(regions), len(columns), squeeze=False, sharex=True, sharey=True)
        limit = (
            max(float((abs(v[0]) + (v[1] if band and v[1] is not None else 0)).max()) for v in curves.values()) * 1e6
        )
        if limit:
            axes.flat[0].set_ylim(-1.08 * limit, 1.08 * limit)
        times = runs[0].times
        for row, region in enumerate(regions):
            for col, (group, subset) in enumerate(columns):
                ax = axes[row, col]
                ax.axvline(0, color=".35", ls=":", lw=0.8)
                ax.axhline(0, color=".7", lw=0.5)
                handles = []
                for idx, condition in enumerate(subset):
                    curve = curves.get((group, region, condition))
                    if curve is None:
                        continue
                    mean, sem, *_ = curve
                    (line,) = ax.plot(
                        times,
                        mean * 1e6,
                        ls=("-", "--", "-.", ":")[idx % 4],
                        label=condition,
                        color=f"C{idx}",
                        marker="o" if len(times) == 1 else None,
                    )
                    handles.append(line)
                    if band and sem is not None:
                        ax.fill_between(
                            times, (mean - sem) * 1e6, (mean + sem) * 1e6, alpha=0.16, color=line.get_color()
                        )
                if handles:
                    ax.legend(handles, [line.get_label() for line in handles], fontsize=7)
                if col == 0:
                    ax.set_ylabel(f"{region} (µV)")
        fig.supxlabel("Time (ms)")
        buf = io.BytesIO()
        fig.savefig(buf, format=fmt, dpi=FIGURE_EXPORT_DPI)
        return buf.getvalue()


def summary(runs, weighting, paired, conditions, band, pairs, regions):
    subjects, curves = summarize(runs, weighting, paired, conditions)
    curves = PreparedCurves(curves, conditions, regions)
    images = [figure_bytes(runs, curves, band, page, "png") for page in figure_pages(curves, pairs)]
    return subjects, curves, images


def write_table(archive, name, header, rows):
    with archive.open(name, "w") as binary, io.TextIOWrapper(binary, encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(header)
        writer.writerows(rows)


def stamp(path):
    if path.exists():
        s = path.stat()
        return s.st_dev, s.st_ino, s.st_mtime_ns, s.st_size
    return None


def publish(
    path,
    expected,
    runs,
    omitted,
    options,
    weighting,
    paired,
    band,
    pairs,
    subjects,
    curves,
    cancelled,
    validate_inputs=None,
    *,
    prepared_pngs=None,
):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        times = runs[0].times
        with ZipFile(staging, "w", ZIP_DEFLATED) as archive:
            pages = figure_pages(curves, pairs)
            for i, page in enumerate(pages, 1):
                stem = "waveforms" if len(pages) == 1 else f"waveforms-{i:02}"
                for fmt in ("pdf", "png"):
                    if cancelled.is_set():
                        raise InterruptedError("Export cancelled.")
                    image = (
                        prepared_pngs[i - 1] if fmt == "png" and prepared_pngs is not None
                        else figure_bytes(runs, curves, band, page, fmt)
                    )
                    archive.writestr(f"{stem}.{fmt}", image)
            common = ["group", "region", "condition"]
            write_table(
                archive,
                "participants.csv",
                common + ["participant", "time_ms", "amplitude_uV", "epochs", "runs"],
                ((*key, t, x * 1e6, n, k) for key, (trace, n, k) in subjects.items() for t, x in zip(times, trace)),
            )
            write_table(
                archive,
                "groups.csv",
                common + ["time_ms", "amplitude_uV", "sem_uV", "participants", "epochs", "runs"],
                (
                    (*key, t, x * 1e6, "" if sem is None else sem[i] * 1e6, n, e, k)
                    for key, (trace, sem, n, e, k) in curves.items()
                    for i, (t, x) in enumerate(zip(times, trace))
                ),
            )
            ledger = [
                dict(
                    recording=r.recording,
                    participant=r.participant,
                    group=r.group,
                    session=r.session,
                    condition=r.condition,
                    run=r.run,
                    region=r.roi,
                    contributes=(r.group, r.roi, r.condition, r.participant) in subjects and r.count > 0,
                    **r.evidence,
                )
                for r in runs
            ]
            archive.writestr("ledger.json", json.dumps({"runs": ledger, "excluded": omitted}, allow_nan=False))
            archive.writestr(
                "settings.json",
                json.dumps(
                    {
                        "version": 1,
                        "weighting": weighting,
                        "paired": paired,
                        "sem": band,
                        "paired_columns": pairs,
                        "figure_pages": pages,
                        "selected_conditions": condition_order(curves),
                        "conditions_without_curves": getattr(curves, "unavailable", ()),
                        "epoch": asdict(options),
                        "event_fields": ["native_sample", "target_sample", "rounding_error_ms", "disposition"],
                    },
                    indent=2,
                ),
            )
        with project_manifest_transaction(path):
            if validate_inputs:
                validate_inputs()
            if cancelled.is_set():
                raise InterruptedError("Export cancelled.")
            if stamp(path) != expected:
                raise FileExistsError("Destination changed during export. Choose the destination again.")
            if expected is None and os.name == "nt":
                os.rename(staging, path)
            elif expected is None:
                os.link(staging, path)
            else:
                os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)
