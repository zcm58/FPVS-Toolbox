"""Keep the desktop responsive while the ledger owner checks processing inputs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from threading import Event
from typing import Any

from PySide6.QtCore import QEventLoop, Qt, QThread, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget
from shiboken6 import isValid

from Main_App.gui.components import apply_font_role, make_action_button
from Main_App.gui.shell_status import _set_processing_navigation_locked
from Main_App.processing.recording_discovery import RawFileInfo
from Main_App.processing.processing_ledger import (
    ProcessingPlan, carry_forward_pre_qc_completed_states, classify_processing_inputs,
)


def _checked_plan(project, files, settings, event_map, pre_qc_plan, cancel_event=None):
    plan = classify_processing_inputs(project, files, settings, event_map, cancel_event=cancel_event)
    return carry_forward_pre_qc_completed_states(project, pre_qc_plan, plan, cancel_event=cancel_event)


class _InputCheck(QThread):
    def __init__(self, project, files, settings, event_map, pre_qc_plan):
        super().__init__()
        # Only the GUI thread reads the active project's mutable in-memory model.
        # RawFileInfo is frozen. No widgets or callbacks go to the classifier.
        self.project = deepcopy(project)
        self.files = tuple(files)
        self.settings = deepcopy(settings)
        self.event_map = dict(event_map)
        self.pre_qc_plan = deepcopy(pre_qc_plan)
        self.cancel_event = Event()
        self.plan: ProcessingPlan | None = None
        self.error: Exception | None = None

    def run(self) -> None:
        try:
            self.plan = _checked_plan(
                self.project, self.files, self.settings, self.event_map, self.pre_qc_plan, self.cancel_event,
            )
        except Exception as exc:
            self.error = exc


class _InputCheckPage(QWidget):
    def __init__(self, host: QWidget, cancel_event: Event):
        super().__init__(host.workspace_stack)
        self.cancel_event = cancel_event
        self.setObjectName("processing_input_check_page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        title = QLabel("Checking processing inputs", self)
        apply_font_role(title, "project_title")
        header.addWidget(title, 1)
        self.cancel_button = make_action_button("Cancel check", parent=self)
        self.cancel_button.clicked.connect(self.reject)
        header.addWidget(self.cancel_button)
        layout.addLayout(header)
        self.status = QLabel("Checking recordings and previously saved results.", self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        progress = QProgressBar(self)
        progress.setRange(0, 0)
        progress.setAccessibleName(title.text())
        layout.addWidget(progress)
        layout.addStretch()

    def reject(self) -> None:
        self.cancel_event.set()
        self.cancel_button.setEnabled(False)
        self.status.setText("Cancelling the input check…")

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            event.accept()
        else:
            super().keyPressEvent(event)


def check_processing_inputs(
    host: Any,
    files: Sequence[RawFileInfo],
    settings: Mapping[str, Any],
    event_map: Mapping[str, int],
    *,
    pre_qc_plan: ProcessingPlan | None = None,
) -> ProcessingPlan | None:
    """Finish this check before the next prompt, while Qt continues handling events."""
    project = host.currentProject
    if not isinstance(host, QWidget):
        # Non-widget workflow callers have no Qt window or running GUI event loop.
        return _checked_plan(project, files, settings, event_map, pre_qc_plan)
    if getattr(host, "_processing_input_check", None) is not None:
        return None
    thread = _InputCheck(project, files, settings, event_map, pre_qc_plan)
    stack = host.workspace_stack
    page = _InputCheckPage(host, thread.cancel_event)
    host._processing_input_check = page
    loop = QEventLoop()
    delay = QTimer()
    delay.setSingleShot(True)
    delay.timeout.connect(loop.quit)
    page.destroyed.connect(loop.quit)
    thread.finished.connect(loop.quit, Qt.ConnectionType.QueuedConnection)
    previous = None
    owns_navigation = False
    try:
        thread.start()
        # A fast check leaves the current page undisturbed. During a longer
        # check only project navigation is locked; the window remains usable.
        delay.start(200)
        loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        if not delay.isActive() and isValid(page) and not thread.isFinished():
            previous = stack.currentWidget()
            owns_navigation = not getattr(host, "_processing_navigation_states", [])
            if owns_navigation:
                _set_processing_navigation_locked(host, True)
            stack.addWidget(page)
            stack.setCurrentWidget(page)
            page.cancel_button.setFocus()
            loop.exec()
    finally:
        delay.stop()
        if not isValid(page) or not thread.isFinished():
            thread.cancel_event.set()
        thread.wait()
        host._processing_input_check = None
        if isValid(stack) and previous is not None and isValid(previous):
            if not isValid(page) or stack.currentWidget() is page:
                stack.setCurrentWidget(previous)
        if owns_navigation and isValid(host):
            _set_processing_navigation_locked(host, False)
        if isValid(page):
            if stack.indexOf(page) >= 0:
                stack.removeWidget(page)
            page.deleteLater()
    if thread.cancel_event.is_set() or host.currentProject is not project:
        return None
    if thread.error is not None:
        raise thread.error
    return thread.plan
