"""Recording-specific visual evidence and explicit ICA exclusion decisions."""
from __future__ import annotations

from functools import partial

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import QSignalBlocker, Qt, QThread, QTimer, Slot
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QVBoxLayout

from Main_App.gui.components import AppDialog, SurfaceSize, make_action_button
from Main_App.gui.iclabel_thresholds import CLASS_LABELS
from Main_App.processing.ica_review_store import available_project_reviews, load_evidence
from Main_App.processing.ica_settings import (
    ICLABEL_CLASSES, ICLABEL_METHOD, ica_fit_settings, iclabel_review_current, iclabel_suggestions, make_iclabel_review,
    normalize_ica_settings, review_for_recording,
)


class _ComponentCanvas(FigureCanvasQTAgg):
    """Cancel a queued plot redraw if its enclosing dialog is destroyed."""

    def draw_idle(self):
        if not getattr(self, "_draw_pending", False) and not getattr(self, "_is_drawing", False):
            self._draw_pending = True
            QTimer.singleShot(0, self, self._draw_idle)


class _ReadWorker(QThread):
    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.value = None
        self.error = ""

    def run(self):
        try:
            self.value = self.operation()
        except Exception as exc:  # Files can disappear while another worker rebuilds the cache.
            self.error = f"Could not read ICA evidence. {exc}"


class IcaReviewDialog(AppDialog):
    def __init__(self, parent, project, settings):
        super().__init__("Review ICA components", parent, size=SurfaceSize(920, 630, 720, 480))
        config = normalize_ica_settings(settings)
        self.reviews = config.pop("reviews")
        self._thresholds = config["thresholds"] if config["method"] == ICLABEL_METHOD else None
        self._overrides = {}
        self._suggested = set()
        self.recording = QComboBox(self)
        self.recording.setAccessibleName("Recording and fitted ICA solution")
        self.root_layout.addWidget(self.recording)
        self.status = QLabel("Loading fitted recordings…", self)
        self.status.setWordWrap(True)
        self.root_layout.addWidget(self.status)
        body = QHBoxLayout()
        column = QVBoxLayout()
        column.addWidget(QLabel("Components to remove", self))
        self.components = QListWidget(self)
        self.components.setAccessibleName("Components to remove")
        self.components.setMaximumWidth(230 if self._thresholds is not None else 190)
        column.addWidget(self.components)
        self.override_choice = QComboBox(self)
        self.override_choice.setAccessibleName("Decision for selected component")
        for choice, label in (("auto", "Follow thresholds"), ("keep", "Always keep"), ("remove", "Always remove")):
            self.override_choice.addItem(label, choice)
        self.override_choice.setVisible(self._thresholds is not None)
        self.override_choice.setEnabled(False)
        self.override_choice.currentIndexChanged.connect(self._override_changed)
        column.addWidget(self.override_choice)
        body.addLayout(column)
        self.figure = Figure(figsize=(6, 4), layout="constrained")
        self.canvas = _ComponentCanvas(self.figure)
        body.addWidget(self.canvas, 1)
        self.root_layout.addLayout(body, 1)
        self.scores = QLabel(self)
        self.scores.setWordWrap(True)
        self.scores.setAccessibleName("ICLabel scores for selected component")
        self.scores.setVisible(self._thresholds is not None)
        self.root_layout.addWidget(self.scores)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = make_action_button("Cancel", parent=self)
        cancel.clicked.connect(self.reject)
        self.save = make_action_button("Keep all components", parent=self, variant="primary")
        self.save.clicked.connect(self._save_selection)
        self.save.setEnabled(False)
        actions.addWidget(cancel)
        actions.addWidget(self.save)
        self.root_layout.addLayout(actions)
        self._rows = []
        self._index = None
        self._arrays = None
        self._worker = None
        self._closing = False
        self.components.currentRowChanged.connect(self._plot)
        self.components.itemChanged.connect(self._checked)
        self.recording.currentIndexChanged.connect(self._choose)
        self._read(partial(available_project_reviews, project, ica_fit_settings(config)), self._show_recordings)

    def _read(self, operation, callback):
        worker = _ReadWorker(operation, self)
        self._worker = worker
        self._after_read = callback
        self.recording.setEnabled(False)
        self.save.setEnabled(False)
        worker.finished.connect(self._finish_read, Qt.QueuedConnection)
        worker.start()

    @Slot()
    def _finish_read(self):
        worker, self._worker = self._worker, None
        callback, self._after_read = self._after_read, None
        # A worker's finished signal may precede native thread-local destructors.
        worker.wait()
        worker.deleteLater()
        if self._closing:
            super().reject()
            return
        self.recording.setEnabled(True)
        if worker.error:
            self.status.setText(worker.error)
        else:
            callback(worker.value)

    def _show_recordings(self, rows):
        self._rows = rows
        if not rows:
            self.status.setText("Run Processing with ICA enabled to prepare recording-specific components for review.")
            return
        self.recording.blockSignals(True)
        first_pending = None
        for row, (_, index) in enumerate(rows):
            label = f"{index['recording_id']} · {index['label']} · {index['fit_id'][:8]}"
            decision = review_for_recording(self.reviews, index["recording_id"])
            if first_pending is None and not self._approved(decision, index["fit_id"]):
                first_pending = row
            self.recording.addItem(label)
        selected = first_pending if first_pending is not None else 0
        self.recording.setCurrentIndex(selected)
        self.recording.blockSignals(False)
        self._choose(selected)

    def _approved(self, decision, fit_id):
        if not decision or decision["fit_id"] != fit_id:
            return False
        return self._thresholds is None or iclabel_review_current(decision, fit_id, self._thresholds)

    def _choose(self, row):
        if row < 0:
            return
        self._arrays = None
        self.components.clear()
        self.override_choice.setEnabled(False)
        self.scores.clear()
        self.figure.clear()
        self.canvas.draw_idle()
        folder, self._index = self._rows[row]
        self.status.setText("Loading component evidence…")
        self._read(partial(load_evidence, folder, self._index), self._show_components)

    def _show_components(self, arrays):
        index = self._index
        decision = review_for_recording(self.reviews, index["recording_id"]) or {}
        approved = self._approved(decision, index["fit_id"])
        self._initial = set(decision["exclude"]) if approved else set()
        state = "Previously reviewed." if approved else "Awaiting review."
        if self._thresholds is not None:
            try:
                probabilities = arrays["iclabel_probabilities"]
                if len(probabilities) != index["n_components"]:
                    raise ValueError("The score count differs from the fitted component count.")
                self._suggested = set(iclabel_suggestions(probabilities, self._thresholds))
            except (ValueError, KeyError) as exc:
                self.status.setText(f"ICLabel scores are unavailable. Prepare this fit again in Processing. {exc}")
                return
            self._overrides = {}
            if decision.get("fit_id") == index["fit_id"]:
                self._overrides.update((i, "keep") for i in decision["manual_keep"] if i < len(probabilities))
                self._overrides.update((i, "remove") for i in decision["manual_remove"] if i < len(probabilities))
                if not approved:
                    state = "Thresholds changed. Confirm the updated selection."
            self._initial_overrides = self._overrides.copy()
            self._initial = {i for i in range(index["n_components"]) if self._should_remove(i)}
            self.override_choice.setEnabled(True)
        self._arrays = arrays
        duration = index["fit_samples"] / index["sfreq"]
        iterations = f"{index['n_iter']} of {index['settings']['max_iter']} solver iterations reported"
        warning = (" MNE reported the iteration limit. Inspect the fit or rerun with more iterations to assess stability."
                   if index["n_iter"] >= index["settings"]["max_iter"] else "")
        self.status.setText(f"{state} {duration:.1f} s of training EEG · {len(index['channels'])} channels · "
                            f"{index['n_components']} components · {iterations}.{warning}")
        self.components.blockSignals(True)
        for component in range(index["n_components"]):
            item = QListWidgetItem(f"IC {component + 1}", self.components)
            if self._thresholds is not None:
                scores = arrays["iclabel_probabilities"][component]
                highest = int(np.argmax(scores))
                item.setText(f"IC {component + 1} · {CLASS_LABELS[ICLABEL_CLASSES[highest]]} {scores[highest]:.0%}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if component in self._initial else Qt.Unchecked)
        self.components.blockSignals(False)
        self.components.setCurrentRow(0)
        self._update_action()

    def _excluded(self):
        return [i for i in range(self.components.count()) if self.components.item(i).checkState() == Qt.Checked]

    def _should_remove(self, row):
        override = self._overrides.get(row)
        return override == "remove" if override else row in self._suggested

    def _checked(self, item):
        if self._thresholds is not None:
            row = self.components.row(item)
            self._overrides[row] = "remove" if item.checkState() == Qt.Checked else "keep"
            self._show_scores(self.components.currentRow())
        self._update_action()

    def _override_changed(self):
        row = self.components.currentRow()
        if row < 0 or self._arrays is None:
            return
        choice = self.override_choice.currentData()
        if choice == "auto":
            self._overrides.pop(row, None)
        else:
            self._overrides[row] = choice
        with QSignalBlocker(self.components):
            self.components.item(row).setCheckState(Qt.Checked if self._should_remove(row) else Qt.Unchecked)
        self._show_scores(row)
        self._update_action()

    def _show_scores(self, row):
        if row < 0 or self._arrays is None or self._thresholds is None:
            return
        with QSignalBlocker(self.override_choice):
            self.override_choice.setCurrentIndex(self.override_choice.findData(self._overrides.get(row, "auto")))
        scores = self._arrays["iclabel_probabilities"][row]
        values = " · ".join(f"{CLASS_LABELS[key]} {value:.1%}" for key, value in zip(ICLABEL_CLASSES, scores))
        suggestion = "remove" if row in self._suggested else "keep"
        self.scores.setText(f"IC {row + 1} · Thresholds suggest {suggestion}\n{values}")

    def _update_action(self, *_):
        if self._arrays is None:
            return
        excluded = self._excluded()
        unchanged = set(excluded) == self._initial
        self.recording.setEnabled(unchanged and (self._thresholds is None or self._overrides == self._initial_overrides))
        self.save.setEnabled(len(excluded) < self.components.count())
        if not excluded:
            self.save.setText("Keep all components")
        elif len(excluded) == self.components.count():
            self.save.setText("Retain at least one component")
        else:
            self.save.setText(f"Remove {len(excluded)} selected")

    def _plot(self, row):
        if row < 0 or self._arrays is None:
            return
        self._show_scores(row)
        a = self._arrays
        self.figure.clear()
        grid = self.figure.add_gridspec(2, 2)
        scalp = self.figure.add_subplot(grid[:, 0])
        trace = self.figure.add_subplot(grid[0, 1])
        spectrum = self.figure.add_subplot(grid[1, 1])
        xy, weights = a["xy"], a["weights"][row]
        if np.isfinite(xy).all() and len(np.unique(xy, axis=0)) == len(xy):
            limit = max(float(np.max(np.abs(weights))), np.finfo(float).eps)
            scalp.scatter(*xy.T, c=weights, cmap="RdBu_r", vmin=-limit, vmax=limit, s=32)
            scalp.set_aspect("equal")
            scalp.set_title("Scalp weights · nose up")
            scalp.axis("off")
        else:
            strongest = np.argsort(np.abs(weights))[-12:]
            scalp.barh(range(len(strongest)), weights[strongest])
            scalp.set_yticks(range(len(strongest)), [self._index["channels"][i] for i in strongest])
            scalp.set_title("Largest channel weights")
        trace.plot(a["times"], a["trace"][row], linewidth=0.9)
        trace.set(xlabel="Recording time (s)", ylabel="Activation (a.u.)", title="Training excerpt")
        positive = np.maximum(a["psd"][row], np.finfo(float).tiny)
        spectrum.plot(a["freq"], 10 * np.log10(positive), linewidth=0.9)
        spectrum.set(xlabel="Frequency (Hz)", ylabel="Power (dB, a.u.)", title="Training spectrum")
        self.canvas.draw_idle()

    def _save_selection(self):
        owner = self._index["recording_id"]
        fit_id = self._index["fit_id"]
        if self._thresholds is None:
            decision = {"fit_id": fit_id, "exclude": self._excluded()}
        else:
            decision = make_iclabel_review(
                fit_id, self._arrays["iclabel_probabilities"], self._thresholds,
                manual_keep=[i for i, choice in self._overrides.items() if choice == "keep"],
                manual_remove=[i for i, choice in self._overrides.items() if choice == "remove"],
            )
        self.reviews = {k: v for k, v in self.reviews.items() if k.casefold() != owner.casefold()}
        self.reviews[owner] = decision
        self.accept()

    def reject(self):
        if self._worker is None:
            super().reject()
        else:
            self._closing = True

    def closeEvent(self, event):
        if self._worker is not None:
            self._closing = True
            event.ignore()
        else:
            super().closeEvent(event)


def edit_ica_reviews(parent, project, settings):
    dialog = IcaReviewDialog(parent, project, settings)
    return dialog.reviews if dialog.exec() == QDialog.Accepted else None
