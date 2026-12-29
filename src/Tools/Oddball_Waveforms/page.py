"""Embedded project waveform controls and worker lifecycle."""

from collections import Counter
from dataclasses import replace
from fractions import Fraction
from functools import partial
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from Main_App.gui.components import SubsectionHeaderLabel
from Main_App.processing.oddball_waveforms import EpochOptions, WEIGHTS
from Main_App.processing.roi_settings import snapshot_rois_from_settings
from .output import publish, stamp, summary
from .project import inventory, prepare, source_matches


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


def analyze(root, cells, regions, opts, view, cached, revision, records, cancel, progress, *, conditions):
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
    subjects, curves, img = summary(runs, weight, paired, conditions, band, pairs, tuple(regions))
    if fingerprint(root) != revision:
        raise ValueError("Project inputs changed during preparation. Reload the selection.")
    return (runs, omitted, subjects, curves, img), (covered | missing, stored, skipped)


def export_current(root, revision, records, args, cancel, progress):
    def validate():
        if not args[0].resolve().is_relative_to(root.resolve()):
            raise ValueError("The export destination must be inside the active project.")
        if fingerprint(root) != revision:
            raise ValueError("Project inputs changed. Prepare a fresh preview.")
        for record in records:
            source_matches(record)

    validate()
    publish(*args, cancel, validate_inputs=validate)
    return args[0]


def number(value, minimum, maximum):
    box = QDoubleSpinBox()
    box.setDecimals(4)
    box.setRange(minimum, maximum)
    box.setValue(value)
    return box


class WaveformPage(QWidget):
    def __init__(self, root, host):
        super().__init__(host)
        self.root = Path(root)
        self.host = host
        self.state = self.result = self.job = self.cache = None
        self.key = None
        self.viewer = None
        self.s11_selected = False
        outer = QVBoxLayout(self)
        outer.addWidget(SubsectionHeaderLabel("Oddball-Locked Waveforms", self))
        grid = QGridLayout()
        outer.addLayout(grid)
        self.lists = []
        for col, title in enumerate(("Groups", "Sessions", "Conditions", "Electrodes / ROIs")):
            box = QListWidget()
            box.setAccessibleName(title)
            box.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
            box.setMaximumHeight(100)
            if col >= 2:
                box.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
                box.setToolTip("Drag items to set their order in the figure.")
                box.model().rowsMoved.connect(self.invalidate)
            box.itemSelectionChanged.connect(self.invalidate)
            grid.addWidget(QLabel(title), 0, col)
            grid.addWidget(box, 1, col)
            self.lists.append(box)
        self.start = number(-125, -10000, 0)
        self.stop = number(700, 0.001, 10000)
        self.cutoff = number(0, 0, 1000)
        self.cutoff.setSpecialValueText("Off")
        self.weight = QComboBox()
        self.weight.addItems(WEIGHTS)
        for col, (title, w) in enumerate(
            (
                ("Start (ms)", self.start),
                ("Stop, exclusive (ms)", self.stop),
                ("Remove base multiples through (Hz)", self.cutoff),
                ("Weighting", self.weight),
            )
        ):
            label = QLabel(title)
            label.setBuddy(w)
            grid.addWidget(label, 2, col)
            grid.addWidget(w, 3, col)
        self.baseline = QCheckBox("Subtract pre-marker mean")
        self.paired = QCheckBox("Paired conditions")
        self.band = QCheckBox("±1 SEM")
        self.pairs = QCheckBox("Two conditions per panel")
        for col, w in enumerate((self.baseline, self.paired, self.band, self.pairs)):
            grid.addWidget(w, 4, col)
            w.toggled.connect(self.invalidate)
        self.baseline_start = number(-125, -10000, 0)
        self.baseline_stop = number(0, -10000, 0)
        for col, (label, w) in enumerate(
            (("Baseline start (ms)", self.baseline_start), ("Baseline stop, exclusive (ms)", self.baseline_stop))
        ):
            grid.addWidget(QLabel(label), 5, col * 2)
            grid.addWidget(w, 5, col * 2 + 1)
            w.setEnabled(False)
            self.baseline.toggled.connect(w.setEnabled)
            w.valueChanged.connect(self.invalidate)
        for box in (self.start, self.stop):
            box.valueChanged.connect(self.custom_window)
        self.cutoff.valueChanged.connect(self.invalidate)
        self.weight.currentIndexChanged.connect(self.invalidate)
        actions = QHBoxLayout()
        outer.addLayout(actions)
        for label, fn in (
            ("Reload", self.reload),
            ("Open Processing", host.show_home_page),
            ("One cycle", self.cycle),
            ("S11 settings", self.s11),
            ("Prepare / preview", self.preview),
            ("Counts", self.show_counts),
            ("Export bundle", self.export),
        ):
            button = QPushButton(label)
            button.clicked.connect(fn)
            actions.addWidget(button)
            if label == "Export bundle":
                self.export_button = button
            if label == "Counts":
                self.count_button = button
        self.image = QLabel()
        self.page_number = QComboBox()
        self.page_number.setAccessibleName("Figure page")
        actions.addWidget(self.page_number)
        self.page_number.currentIndexChanged.connect(self.show_figure)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumSize(1, 1)
        self.image.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        outer.addWidget(self.image, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        footer = QHBoxLayout()
        self.viewer_button = QPushButton("Open live viewer")
        self.viewer_button.clicked.connect(self.open_viewer)
        footer.addWidget(self.viewer_button)
        footer.addWidget(self.status, 1)
        outer.addLayout(footer)
        self.invalidate()
        self.reload()

    def invalidate(self):
        if self.viewer is not None:
            self.viewer.close()
            self.viewer.deleteLater()
            self.viewer = None
        self.viewer_button.setEnabled(False)
        self.result = None
        self.page_number.hide()
        self.image.clear()
        self.export_button.setEnabled(False)
        self.count_button.setEnabled(False)
        self.status.clear()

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
                rois = snapshot_rois_from_settings(self.host.settings).rois
                self.regions = {r.name: r.electrodes for r in rois}
                for ch in value.channels:
                    self.regions.setdefault(ch, (ch,))
                for i, values in enumerate(
                    (
                        sorted({c[0] for c in value.cells}),
                        sorted({c[2] for c in value.cells}),
                        sorted({c[4] for c in value.cells}),
                        self.regions,
                    )
                ):
                    box = self.lists[i]
                    box.clear()
                    for j, x in enumerate(values):
                        item = QListWidgetItem(x or ("Ungrouped" if i == 0 else "Single session"))
                        item.setData(Qt.ItemDataRole.UserRole, x)
                        box.addItem(item)
                        item.setSelected(i < 3 or j == 0)
            except ValueError as exc:
                self.state = None
                self.status.setText(str(exc))
        elif self.task == "Prepare waveform preview":
            self.result, self.cache = value
            runs, omitted, subjects, curves, images = self.result
            self.page_number.clear()
            self.page_number.addItems([f"Page {i + 1} of {len(images)}" for i in range(len(images))])
            self.page_number.setVisible(len(images) > 1)
            self.show_figure()
            unique = {(r.recording, r.condition, r.run): r for r in runs}
            observed = {k: r.evidence["observed"] for k, r in unique.items()}
            for loss in omitted:
                observed[loss["recording"], loss["condition"], loss["run"]] = loss["observed"]
            counts = Counter()
            for r in unique.values():
                counts.update(r.evidence["counts"])
                counts["duplicates"] += r.evidence["duplicates"]
            self.status.setText(
                (f"No curves for {', '.join(curves.unavailable)} · " if curves.unavailable else "")
                + f"{len(curves)} curves · {len({key[3] for key in subjects})} participants · "
                f"{len(unique)} prepared runs · {sum(observed.values())} observed markers · "
                + ", ".join(f"{v} {k}" for k, v in counts.items())
                + f" · {len(omitted)} unavailable run/region entries"
            )
            self.export_button.setEnabled(True)
            self.count_button.setEnabled(True)
            self.viewer_button.setEnabled(True)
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

    def show_counts(self):
        from PySide6.QtWidgets import QDialog, QPlainTextEdit

        runs, omitted, _, curves, _ = self.result
        lines = [
            f"{group} {condition} · {region}: {n} participants, {k} runs, {e} epochs"
            for (group, region, condition), (_, _, n, e, k) in curves.items()
        ]
        lines.extend(f"No available curves for {name}" for name in curves.unavailable)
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
            pix = QPixmap()
            pix.loadFromData(self.result[-1][idx])
            self.image.setPixmap(
                pix.scaled(
                    self.image.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.result:
            self.show_figure()

    def reload(self):
        if self.job:
            return
        self.custom_window()
        self.state = self.cache = self.key = None
        self.revision = fingerprint(self.root)
        root = self.root
        self.launch("Load waveform inputs", lambda cancel, progress: inventory(root))

    def custom_window(self):
        self.one_cycle = False
        self.invalidate()

    def cycle(self):
        if self.state:
            hz = self.state.snapshot["settings"]["frequency_protocol"]["oddball_rate_hz"]
            duration = float(1000 / Fraction(str(hz)))
            if not self.stop.minimum() <= duration <= self.stop.maximum():
                self.status.setText("One oddball cycle is outside the supported epoch window.")
                return
            self.s11_selected = False
            self.start.setValue(0)
            self.stop.setValue(duration)
            self.baseline.setChecked(False)
            self.one_cycle = True
            self.invalidate()

    def s11(self):
        self.start.setValue(-125)
        self.stop.setValue(700)
        self.cutoff.setValue(48)
        self.baseline.setChecked(True)
        self.baseline_start.setValue(-125)
        self.baseline_stop.setValue(0)
        self.weight.setCurrentIndex(2)
        self.pairs.setChecked(True)
        self.s11_selected = True

    def preview(self):
        if self.job or not self.state:
            return
        self.invalidate()
        chosen = [
            [box.item(i).data(Qt.ItemDataRole.UserRole) for i in range(box.count()) if box.item(i).isSelected()]
            for box in self.lists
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
        opts = EpochOptions(self.start.value(), self.stop.value(), self.baseline.isChecked(), self.cutoff.value(),
                            one_cycle=self.one_cycle)
        limits = self.baseline_start.value(), self.baseline_stop.value()
        if opts.baseline and limits != (opts.start_ms, 0):
            opts = replace(opts, baseline_limits_ms=limits)
        weight = self.weight.currentText()
        opts = replace(
            opts, s11=self.s11_selected and opts == EpochOptions(-125, 700, True, 48) and weight == WEIGHTS[2]
        )
        view = weight, self.paired.isChecked(), self.band.isChecked(), self.pairs.isChecked()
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
        runs, omitted, subjects, curves, _ = self.result
        cells, _, opts = self.key
        args = (path, expected, runs, omitted, opts, *self.view, subjects, curves)
        records = {c[3]: self.state.cells[c] for c in cells}
        self.launch(
            "Export waveform bundle", partial(export_current, self.root, self.revision, tuple(records.values()), args)
        )
