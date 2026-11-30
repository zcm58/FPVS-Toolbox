"""Recording-scoped, source-bound manual electrode interpolation editor."""
from __future__ import annotations

from functools import partial
import logging
from types import SimpleNamespace

from PySide6.QtCore import QSignalBlocker, QThread, Qt, Slot
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem

from Main_App.gui.components import ActionRow, AppDialog, SurfaceSize, make_action_button
from Main_App.gui.electrode_picker_3d import ElectrodePicker3D
from Main_App.processing.interpolation_methods import (
    MANUAL_INTERPOLATION_KEY, electrode_positions, normalize_manual_interpolation, selection_receipt, source_revision,
)

logger = logging.getLogger(__name__)


def _recordings(project):
    from Main_App.processing.recording_discovery import prepare_batch_file_infos

    files = {}
    identities = set()
    for info in prepare_batch_file_infos(project):
        identity = info.recording_id or info.subject_id
        if not identity or identity.casefold() in identities:
            raise ValueError("Assign a unique recording ID to each visit before choosing electrodes.")
        files[identity] = info.path
        identities.add(identity.casefold())
    return files


def _load_positions(path, settings):
    from Main_App.io.acquisition_metadata import resolve_recording_contract, source_load_kwargs
    from Main_App.io.load_utils import open_preflight_eeg_file

    before = source_revision(path)
    policy = resolve_recording_contract(settings)
    if not policy.interpolation_allowed:
        raise ValueError("This recording configuration does not support EEG interpolation.")
    with open_preflight_eeg_file(SimpleNamespace(log=logger.debug), str(path), **source_load_kwargs(settings),
                                 acquisition_settings=settings) as raw:
        if raw is None:
            raise ValueError("The recording could not be opened with this project's acquisition settings.")
        positions = electrode_positions(raw, policy)
    if before != source_revision(path):
        raise ValueError("The recording changed while reading electrode positions. Open the recording again.")
    return positions, before


class _ReadWorker(QThread):
    def __init__(self, read, parent):
        super().__init__(parent)
        self.read = read
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.read()
        except Exception as exc:
            logger.exception("Manual interpolation recording review failed")
            self.error = str(exc) or "Could not read the registered recording."


class ManualInterpolationDialog(AppDialog):
    def __init__(self, parent, project, settings):
        super().__init__("Select electrodes for interpolation", parent, size=SurfaceSize(720, 520, 570, 410))
        from Main_App.projects.studio_recording_identity import STUDIO_SOURCE_APPROVALS_KEY, studio_source_approvals

        self.settings = dict(settings)
        self.settings["project_root"] = str(project.project_root)
        self.settings[STUDIO_SOURCE_APPROVALS_KEY] = studio_source_approvals(project.manifest)
        self.decisions = normalize_manual_interpolation(settings.get(MANUAL_INTERPOLATION_KEY))
        self._initial_decisions = self.decisions.copy()
        self.files = {}
        self.positions = {}
        self.revision = None
        self.worker = None
        self._closing = False
        self._discovery_error = ""
        self.recording = QComboBox(self)
        self.recording.setAccessibleName("Recording")
        self.root_layout.addWidget(self.recording)
        self.root_layout.addWidget(QLabel("Click electrodes to repair across this recording. Drag the map to rotate it.", self))
        row = QHBoxLayout()
        self.map = ElectrodePicker3D(self)
        self.channels = QListWidget(self)
        self.channels.setAccessibleName("Electrodes selected for interpolation")
        row.addWidget(self.map, 2)
        row.addWidget(self.channels, 1)
        self.root_layout.addLayout(row, 1)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.root_layout.addWidget(self.status)
        actions = ActionRow(self)
        self.cancel = actions.add_button(make_action_button("Cancel", variant="secondary", parent=actions))
        self.clear = actions.add_button(make_action_button("Clear selection", variant="secondary", parent=actions))
        self.apply = actions.add_button(make_action_button("Use selection", variant="primary", parent=actions))
        self.root_layout.addWidget(actions)
        self.recording.currentIndexChanged.connect(self._load_current)
        self.channels.itemChanged.connect(self._sync)
        self.map.toggled.connect(self._toggle)
        self.cancel.clicked.connect(self.reject)
        self.clear.clicked.connect(self._clear)
        self.apply.clicked.connect(self.accept)
        self._read(partial(_recordings, project), self._set_files, "Finding recordings…")

    def _read(self, call, receive, status):
        self.apply.setEnabled(False)
        self.clear.setEnabled(False)
        self.recording.setEnabled(False)
        self.status.setText(status)
        self.worker = _ReadWorker(call, self)
        self._receive = receive
        self.worker.finished.connect(self._finished, Qt.QueuedConnection)
        self.worker.start()

    @Slot()
    def _finished(self):
        worker = self.worker
        worker.wait()
        self.worker = None
        worker.deleteLater()
        if self._closing:
            super().reject()
            return
        self.recording.setEnabled(True)
        if worker.error:
            if self._receive == self._set_files and self.decisions:
                self._discovery_error = worker.error
                self._set_files({})
            else:
                self.status.setText(worker.error)
                self.clear.setEnabled(self._stored_key() is not None)
        else:
            self._receive(worker.result)

    def _set_files(self, files):
        self.files = files
        ids = {key.casefold() for key in files}
        with QSignalBlocker(self.recording):
            for identity, path in files.items():
                self.recording.addItem(f"{identity} · {path.name}", identity)
            for key in self.decisions:
                if key.casefold() not in ids:
                    self.recording.addItem(f"{key} · recording unavailable", key)
        if self.recording.count():
            self._load_current()
        else:
            self.status.setText("Add a recording to this project to select electrodes.")

    def _stored_key(self):
        identity = self.recording.currentData()
        return next((key for key in self.decisions if identity and identity.casefold() == key.casefold()), None)

    def _load_current(self):
        self.positions = {}
        self.revision = None
        self.map.set_positions({}, ())
        self.channels.clear()
        self.apply.setEnabled(False)
        identity = self.recording.currentData()
        if identity not in self.files:
            saved = self._stored_key() is not None
            message = ("Clear the saved selection to remove it from this project." if saved
                       else "No electrodes selected for this recording.")
            self.status.setText((self._discovery_error + "\n" if self._discovery_error else "")
                                + message)
            self.clear.setEnabled(saved)
            self.apply.setEnabled(not saved and self.decisions != self._initial_decisions)
            return
        self._read(partial(_load_positions, self.files[identity], self.settings), self._set_positions,
                   "Reading electrode coordinates…")

    def _set_positions(self, result):
        self.positions, self.revision = result
        old = self.decisions.get(self._stored_key(), {})
        checked = set(old.get("channels", ()))
        stale = False
        if checked:
            try:
                stale = selection_receipt(checked, self.positions, self.revision) != old
            except ValueError:
                stale = True
        if stale:
            checked.clear()
        with QSignalBlocker(self.channels):
            for name in self.positions:
                item = QListWidgetItem(name, self.channels)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if name in checked else Qt.Unchecked)
        self.map.set_positions(self.positions, checked)
        self._sync(edited=False)
        if stale:
            self.apply.setEnabled(False)
            self.status.setText("The recording or layout changed. Select electrodes again or clear the saved review.")

    def _toggle(self, name):
        for item in self.channels.findItems(name, Qt.MatchExactly):
            item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)

    def _sync(self, *_args, edited=True):
        selected = {self.channels.item(i).text() for i in range(self.channels.count())
                    if self.channels.item(i).checkState() == Qt.Checked}
        self.map.selected = selected
        self.map.update()
        enough = len(self.positions) - len(selected) >= 3
        self.status.setText(f"{len(selected)} selected · {len(self.positions) - len(selected)} other electrodes"
                            if enough else "Leave at least three other electrodes for interpolation.")
        self.apply.setEnabled(enough and bool(self.positions))
        self.recording.setEnabled(enough or not selected)
        if edited and enough:
            self._store_selection()
        self.clear.setEnabled(bool(selected) or self._stored_key() is not None)

    def _clear(self):
        with QSignalBlocker(self.channels):
            for i in range(self.channels.count()):
                self.channels.item(i).setCheckState(Qt.Unchecked)
        self._sync(edited=False)
        self._store_selection()
        if not self.positions:
            self.status.setText("No electrodes selected for this recording.")
        self.clear.setEnabled(False)
        self.apply.setEnabled(True)

    def _store_selection(self):
        key = self._stored_key()
        if key:
            self.decisions.pop(key)
        if self.map.selected:
            self.decisions[self.recording.currentData()] = selection_receipt(
                self.map.selected, self.positions, self.revision)

    def reject(self):
        if self.worker is not None:
            self._closing = True
            self.status.setText("Closing after the recording reader finishes…")
            self.cancel.setEnabled(False)
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


def edit_manual_interpolation(parent, project, settings):
    dialog = ManualInterpolationDialog(parent, project, settings)
    return dialog.decisions if dialog.exec() == QDialog.Accepted else None
