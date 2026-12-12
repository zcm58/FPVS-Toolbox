"""Embedded project waveform controls and worker lifecycle."""

from collections import Counter
from dataclasses import replace
from functools import partial
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QSignalBlocker, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from Main_App.gui.components import SubsectionHeaderLabel
from Main_App.processing.oddball_waveforms import EpochOptions, WEIGHTS
from Main_App.processing.roi_settings import snapshot_rois_from_settings
from .output import figure_pages, publish, stamp, summary
from .project import inventory, prepare, source_matches
from .setup_panel import WaveformSetup


class Signals(QObject):
    progress = Signal(str)
    done = Signal(object, str)


class Job(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = Signals()
        self.cancel = Event()

    def run(self):
        try:
            if self.cancel.is_set():
                raise InterruptedError("Cancelled.")
            value = self.fn(self.cancel, self.signals.progress.emit)
        except Exception as exc:
            self.signals.done.emit(None, str(exc).strip() or type(exc).__name__)
        else:
            self.signals.done.emit(value, "")


def fingerprint(root):
    return tuple(
        stamp(p)
        for p in (
            root / "project.json",
            root / ".fpvs_processing" / "processing_ledger.json",
            root / ".fpvs_processing" / "condition_interpolation_run.json",
        )
    )


def analyze(root, cells, regions, opts, view, cached, revision, records, cancel, progress, *, conditions=None):
    if fingerprint(root) != revision:
        raise ValueError("Project inputs changed. Reload the selection.")
    for record in records:
        source_matches(record)
    covered, stored, skipped = cached or (set(), [], [])
    missing = set(cells) - covered
    if missing:
        more, losses = prepare(root, missing, regions, opts, cancel, progress)
        stored, skipped = stored + more, skipped + losses
    selected = {(c[3], c[4]) for c in cells}
    runs = sorted(
        (r for r in stored if (r.recording, r.condition) in selected),
        key=lambda r: (r.group, r.participant, r.recording, r.condition, r.run, r.roi),
    )
    omitted = [r for r in skipped if (r["recording"], r["condition"]) in selected]
    if not runs and omitted:
        raise ValueError(
            "No available traces. "
            + "; ".join(
                sorted(
                    {
                        f"{r['recording']} {r['condition']} {r.get('region', '')}: {r['reason']} {r.get('channels', '')}"
                        for r in omitted
                    }
                )
            )
        )
    weight, paired, band, pairs = view
    subjects, curves, img = summary(
        runs, weight, paired, conditions or tuple(dict.fromkeys(k[-1] for k in cells)), band, pairs, tuple(regions)
    )
    if fingerprint(root) != revision:
        raise ValueError("Project inputs changed during preparation. Reload the selection.")
    return (runs, omitted, subjects, curves, img), (covered | missing, stored, skipped)


def preview_marker_summary(runs, omitted):
    unique = {(r.recording, r.condition, r.run): r for r in runs}
    observed = {key: r.evidence["observed"] for key, r in unique.items()}
    regions = {r.roi for r in runs}
    for loss in omitted:
        observed[loss["recording"], loss["condition"], loss["run"]] = loss["observed"]
        if "region" in loss:
            regions.add(loss["region"])
    summary = f"{len(unique)} prepared runs · {sum(observed.values())} observed markers"
    if len(regions) > 1:
        return summary + " · See Counts for epochs per region"
    counts = Counter()
    for r in unique.values():
        counts.update(r.evidence["counts"])
        counts["duplicates"] += r.evidence["duplicates"]
    return summary + " · " + ", ".join(f"{n} {reason}" for reason, n in counts.items() if n)


def export_current(root, revision, records, args, pngs, cancel, progress):
    def validate():
        if not args[0].resolve().is_relative_to(root.resolve()):
            raise ValueError("The export destination must be inside the active project.")
        if fingerprint(root) != revision:
            raise ValueError("Project inputs changed. Prepare a fresh preview.")
        for record in records:
            source_matches(record)

    validate()
    publish(*args, cancel, validate_inputs=validate, prepared_pngs=pngs)
    return args[0]


class FigurePreview(QLabel):
    def __init__(self):
        super().__init__()
        self.source = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(1, 1)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def display(self, data):
        self.source = QPixmap()
        self.source.loadFromData(data)
        self.fit_image()

    def clear(self):
        self.source = QPixmap()
        super().clear()

    def fit_image(self):
        if not self.source.isNull():
            self.setPixmap(
                self.source.scaled(
                    self.contentsRect().size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_image()


class WaveformPage(QWidget):
    def __init__(self, root, host):
        super().__init__(host)
        self.root = Path(root)
        self.host = host
        self.state = self.result = self.job = self.cache = None
        self.key = None
        self.viewer = None
        self.s11_selected = False
        self.plot_electrodes = ()
        self.plot_rois = {}
        self.regions = {}
        outer = QVBoxLayout(self)
        heading = QHBoxLayout()
        heading.addWidget(SubsectionHeaderLabel("Oddball-Locked Waveforms", self))
        heading.addStretch()
        for title, slot in (("Open Processing", host.show_home_page), ("Reload", self.reload)):
            button = QPushButton(title)
            button.clicked.connect(slot)
            heading.addWidget(button)
        outer.addLayout(heading)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        self.setup = WaveformSetup()
        self.setup.changed.connect(self.invalidate)
        self.setup.one_cycle.connect(self.cycle)
        self.setup.s11.connect(self.s11)
        self.setup.map_button.clicked.connect(self.edit_regions)
        self.tabs.addTab(self.setup, "Setup")
        preview = QWidget()
        self.tabs.addTab(preview, "Figure preview")
        figure = QVBoxLayout(preview)
        self.figure_context = QLabel()
        self.figure_context.setTextFormat(Qt.TextFormat.PlainText)
        self.figure_context.setWordWrap(True)
        figure.addWidget(self.figure_context)
        self.image = FigurePreview()
        figure.addWidget(self.image, 1)
        self.page_number = QComboBox()
        self.page_number.setAccessibleName("Figure page")
        self.page_number.currentIndexChanged.connect(self.show_figure)
        self.status = QLabel()
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        footer = QHBoxLayout()
        outer.addLayout(footer)
        self.count_button = QPushButton("Counts")
        self.export_button = QPushButton("Export bundle")
        self.viewer_button = QPushButton("Open live viewer")
        self.prepare_button = self.setup.prepare_button
        footer.addWidget(self.page_number)
        footer.addWidget(self.count_button)
        footer.addStretch()
        for button, slot in (
            (self.export_button, self.export),
            (self.viewer_button, self.open_viewer),
        ):
            footer.addWidget(button)
            button.clicked.connect(slot)
        self.count_button.clicked.connect(self.show_counts)
        self.viewer_button.setProperty("variant", "primary")
        self.prepare_button.clicked.connect(self.preview)
        self.tabs.currentChanged.connect(self.update_actions)
        self.invalidate()
        self.reload()

    def update_actions(self):
        preview = self.tabs.currentIndex() == 1 and self.result is not None
        for button in (self.viewer_button, self.count_button, self.export_button):
            button.setVisible(preview)
            button.setEnabled(preview)
        self.page_number.setVisible(preview and self.page_number.count() > 1)
        self.prepare_button.setVisible(not preview)
        self.prepare_button.setText("View preview" if self.result is not None else "Prepare preview")
        self.prepare_button.setEnabled(self.state is not None and all(box.selectedItems() for box in self.setup.lists))

    def invalidate(self):
        if self.viewer is not None:
            self.viewer.close()
            self.viewer.deleteLater()
            self.viewer = None
        self.result = None
        self.tabs.setTabEnabled(1, False)
        self.update_actions()
        self.image.clear()
        self.status.clear()
        if self.state is not None:
            for box in self.setup.lists:
                if not box.selectedItems():
                    self.status.setText(f"Make a selection in {box.accessibleName()}.")
                    break

    def launch(self, task, fn):
        if self.job:
            return
        self.task = task
        self.job = Job(fn)
        cancel_text = "Cancel after recording" if task == "Prepare waveform preview" else "Cancel"
        dlg = QProgressDialog(task, cancel_text, 0, 0, self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.canceled.connect(self.job.cancel.set)
        self.job.signals.progress.connect(dlg.setLabelText)
        self.job.signals.done.connect(self.finished)
        self.progress = dlg
        dlg.show()
        QThreadPool.globalInstance().start(self.job)

    @Slot(object, str)
    def finished(self, value, error):
        # Closing QProgressDialog itself emits canceled. Inspect the user's
        # request first. Only the writer can cancel a publication before commit.
        if not error and self.task != "Export waveform bundle" and self.job.cancel.is_set():
            error = "Cancelled."
        self.progress.close()
        self.progress.deleteLater()
        self.job = None
        if error:
            self.status.setText(error)
            return
        if self.task == "Load waveform inputs":
            self.state = value
            try:
                self.saved_regions = value.saved_regions
                if self.saved_regions is None:
                    rois = snapshot_rois_from_settings(self.host.settings).rois
                    self.saved_regions = {r.name: r.electrodes for r in rois}
                available = set(value.channels)
                reserved = {name.casefold() for name in (*self.saved_regions, *available)}
                dropped = set(self.plot_electrodes) - available
                self.plot_electrodes = tuple(ch for ch in self.plot_electrodes if ch in available)
                retained_rois = {
                    name: members for name, members in self.plot_rois.items()
                    if name.casefold() not in reserved and available.issuperset(members)
                }
                dropped.update(self.plot_rois.keys() - retained_rois.keys())
                self.plot_rois = retained_rois
                for i, values in enumerate(
                    (
                        sorted({c[0] for c in value.cells}),
                        sorted({c[2] for c in value.cells}),
                        sorted({c[4] for c in value.cells}),
                    )
                ):
                    box = self.setup.lists[i]
                    with QSignalBlocker(box):
                        box.clear()
                        for x in values:
                            item = QListWidgetItem(x or ("Ungrouped" if i == 0 else "Single session"))
                            item.setData(Qt.ItemDataRole.UserRole, x)
                            item.setToolTip(item.text())
                            box.addItem(item)
                            item.setSelected(True)
                    box.updateGeometry()
                self.refresh_regions()
                if dropped:
                    self.status.setText("Plot regions unavailable after reload: " + ", ".join(sorted(dropped)))
                elif not self.regions:
                    self.status.setText("Open the scalp map to choose an electrode or create a plot ROI.")
            except ValueError as exc:
                self.state = None
                self.status.setText(str(exc))
            self.setup.setEnabled(self.state is not None)
            self.update_actions()
        elif self.task == "Prepare waveform preview":
            self.result, self.cache = value
            runs, omitted, subjects, curves, images = self.result
            with QSignalBlocker(self.page_number):
                self.page_number.clear()
                weight, _, band, pairs = self.view
                for i, (regions, columns) in enumerate(figure_pages(curves, pairs), 1):
                    groups = [group or "Ungrouped" for group, _ in columns]
                    context = [
                        groups[0] if len(set(groups)) == 1 else f"Left: {groups[0]} · Right: {groups[1]}",
                        weight,
                    ]
                    if band and any(
                        curves[key][1] is not None
                        for group, conditions in columns
                        for roi in regions
                        for condition in conditions
                        if (key := (group, roi, condition)) in curves
                    ):
                        context.append("±1 SEM")
                    self.page_number.addItem(f"Page {i} of {len(images)}", " · ".join(context))
            self.tabs.setTabEnabled(1, True)
            self.tabs.setCurrentIndex(1)
            self.show_figure()
            unavailable = getattr(curves, "unavailable", ())
            self.status.setText(
                (f"No curves for {', '.join(unavailable)} · " if unavailable else "")
                + f"{len(curves)} curves · {len({key[3] for key in subjects})} participants · "
                + preview_marker_summary(runs, omitted)
                + (f" · {len(omitted)} unavailable run/region entries" if omitted else "")
            )
            self.update_actions()
        else:
            self.status.setText(f"Saved {value}")

    def open_viewer(self):
        if self.result is None:
            return
        if self.viewer is None:
            from .viewer import WaveformViewer

            runs, _, _, curves, _ = self.result
            self.viewer = WaveformViewer(self, runs[0].times, curves, self.view[0], self.view[2])
        self.viewer.show()
        self.viewer.raise_()
        self.viewer.activateWindow()

    def edit_regions(self):
        from .region_dialog import WaveformRegionDialog

        dialog = WaveformRegionDialog(self.state.channels, self.saved_regions, self.plot_electrodes, self.plot_rois, self)
        if dialog.exec() and (dialog.singles != self.plot_electrodes or dialog.custom != self.plot_rois):
            self.plot_electrodes, self.plot_rois = dialog.singles, dialog.custom
            self.refresh_regions()
            self.invalidate()
        dialog.deleteLater()

    def refresh_regions(self):
        box = self.setup.lists[3]
        previous = [box.item(i).text() for i in range(box.count())]
        selected = {item.text() for item in box.selectedItems()}
        regions = {**self.saved_regions, **self.plot_rois}
        occupied = {name.casefold() for name in regions}
        electrode_names = {}
        for electrode in self.plot_electrodes:
            label = electrode
            while label.casefold() in occupied:
                label += " (electrode)"
            electrode_names[label] = electrode
            regions[label] = (electrode,)
            occupied.add(label.casefold())
        new = set(regions) - set(previous)
        if previous:
            selected.update(new)
        elif regions:
            selected.add(next(iter(regions)))
            selected.update(self.plot_rois)
            selected.update(electrode_names)
        order = [name for name in previous if name in regions] + [name for name in regions if name in new]
        self.regions = regions
        with QSignalBlocker(box):
            box.clear()
            for name in order:
                item = QListWidgetItem(name)
                item.setData(Qt.ItemDataRole.UserRole, name)
                kind = "Saved ROI" if name in self.saved_regions else "Waveform ROI"
                item.setToolTip(f"Individual electrode: {electrode_names[name]}" if name in electrode_names
                                else f"{kind}: {', '.join(regions[name])}")
                box.addItem(item)
                item.setSelected(name in selected)
        box.updateGeometry()

    def show_counts(self):
        from PySide6.QtWidgets import QDialog, QPlainTextEdit

        runs, omitted, _, curves, _ = self.result
        lines = [
            f"{group} {condition} · {region}: {n} participants, {k} runs, {e} epochs"
            for (group, region, condition), (_, _, n, e, k) in curves.items()
        ]
        lines.extend(f"{name}: No available curves" for name in getattr(curves, "unavailable", ()))
        for r in runs:
            lines.append(
                f"{r.recording} · {r.condition} · {r.run} · {r.roi}: "
                f"{r.evidence['counts']}; interpolated {r.evidence.get('interpolated', [])}"
            )
        for r in omitted:
            lines.append(
                f"{r['recording']} · {r['condition']} · {r.get('region', '')}: {r['reason']} {r.get('channels', '')}"
            )
        dialog = QDialog(self)
        dialog.setWindowTitle("Waveform counts and exclusions")
        layout = QVBoxLayout(dialog)
        details = QPlainTextEdit(dialog)
        details.setReadOnly(True)
        details.setPlainText("\n".join(lines))
        layout.addWidget(details)
        dialog.resize(680, 420)
        dialog.exec()

    def show_figure(self):
        idx = self.page_number.currentIndex()
        if self.result and 0 <= idx < len(self.result[-1]):
            self.figure_context.setText(self.page_number.itemData(idx))
            self.image.display(self.result[-1][idx])

    def reload(self):
        if self.job:
            return
        self.state = self.cache = self.key = None
        self.setup.setEnabled(False)
        self.invalidate()
        self.revision = fingerprint(self.root)
        root = self.root
        self.launch("Load waveform inputs", lambda cancel, progress: inventory(root))

    def cycle(self):
        if self.state:
            self.s11_selected = False
            hz = float(self.state.snapshot["settings"]["frequency_protocol"]["oddball_rate_hz"])
            self.setup.start.setValue(0)
            self.setup.stop.setValue(1000 / hz)
            self.setup.baseline.setChecked(False)

    def s11(self):
        self.invalidate()
        self.setup.start.setValue(-100)
        self.setup.stop.setValue(700)
        self.setup.cutoff.setValue(48)
        self.setup.baseline.setChecked(True)
        self.setup.baseline_start.setValue(-100)
        self.setup.baseline_stop.setValue(0)
        self.setup.weight.setCurrentIndex(2)
        self.setup.pairs.setChecked(True)
        self.s11_selected = True

    def preview(self):
        if self.job or not self.state:
            return
        if self.result is not None:
            self.tabs.setCurrentIndex(1)
            return
        self.invalidate()
        chosen = [
            [box.item(i).data(Qt.ItemDataRole.UserRole) for i in range(box.count()) if box.item(i).isSelected()]
            for box in self.setup.lists
        ]
        cells = tuple(
            sorted(
                (c for c in self.state.cells if c[0] in chosen[0] and c[2] in chosen[1] and c[4] in chosen[2]),
                key=lambda c: (chosen[2].index(c[4]), c),
            )
        )
        regions = {k: self.regions[k] for k in chosen[3]}
        if not cells or not regions:
            self.status.setText("Select a cohort, condition and electrode or ROI.")
            return
        if self.setup.paired.isChecked():
            missing = set(chosen[2]) - {cell[4] for cell in cells}
            if missing:
                self.status.setText(
                    "Cannot pair the selected conditions. No recordings in this cohort for: " + ", ".join(sorted(missing))
                )
                return
        opts = EpochOptions(
            self.setup.start.value(),
            self.setup.stop.value(),
            self.setup.baseline.isChecked(),
            self.setup.cutoff.value(),
        )
        limits = self.setup.baseline_start.value(), self.setup.baseline_stop.value()
        if opts.baseline and limits != (opts.start_ms, 0):
            opts = replace(opts, baseline_limits_ms=limits)
        weight = self.setup.weight.currentText()
        opts = replace(
            opts, s11_short_baseline=self.s11_selected and opts == EpochOptions(-100, 700, True, 48) and weight == WEIGHTS[2]
        )
        view = weight, self.setup.paired.isChecked(), self.setup.band.isChecked(), self.setup.pairs.isChecked()
        key = cells, regions, opts
        cached = self.cache if self.key and self.key[1:] == key[1:] else None
        self.key, self.cache = key, cached
        self.view = view
        records = {c[3]: self.state.cells[c] for c in cells}
        self.launch(
            "Prepare waveform preview",
            partial(
                analyze, self.root, cells, regions, opts, view, cached, self.revision,
                tuple(records.values()), conditions=tuple(chosen[2]),
            ),
        )

    def export(self):
        if not self.result or self.job:
            return
        directory = self.root / "Oddball-Locked Waveforms"
        path = directory / "waveforms.zip"
        expected = stamp(path)
        if expected:
            box = QMessageBox(self)
            box.setWindowTitle("Waveform export exists")
            box.setText("Choose how to save the waveform bundle.")
            rep = box.addButton("Replace", QMessageBox.ButtonRole.AcceptRole)
            keep = box.addButton("Keep both", QMessageBox.ButtonRole.ActionRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() == keep:
                n = 2
                while (directory / f"waveforms-{n}.zip").exists():
                    n += 1
                path, expected = directory / f"waveforms-{n}.zip", None
            elif box.clickedButton() != rep:
                return
        runs, omitted, subjects, curves, pngs = self.result
        cells, _, opts = self.key
        args = (path, expected, runs, omitted, opts, *self.view, subjects, curves)
        records = {c[3]: self.state.cells[c] for c in cells}
        self.launch(
            "Export waveform bundle", partial(export_current, self.root, self.revision, tuple(records.values()), args, pngs)
        )
