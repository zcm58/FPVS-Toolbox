"""Shared table and actions for the two manual recording QC editors."""

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView, QLabel,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)


def create_qc_table(
    dialog: QDialog, *, name: str, prompt: str, value_header: str,
    participant_count: int, recording_count: int, width: int, recording_width: int,
) -> QTableWidget:
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(12, 12, 12, 12)
    layout.setSpacing(10)
    label = QLabel(prompt, dialog)
    label.setWordWrap(True)
    layout.addWidget(label)

    headers = ["Participant"]
    if recording_count:
        dialog.resize(recording_width, 560)
        headers.extend(("Recording", "Session / phase-at-visit", "Visit", "Group", "Scope"))
    else:
        dialog.resize(width, 420)
    headers.append(value_header)
    table = QTableWidget(participant_count + recording_count, len(headers), dialog)
    table.setObjectName(name)
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    header = table.horizontalHeader()
    for column in range(len(headers)):
        mode = QHeaderView.Stretch if column == len(headers) - 1 else QHeaderView.ResizeToContents
        header.setSectionResizeMode(column, mode)
    return table


def finish_qc_table(
    dialog: QDialog, table: QTableWidget, *, actions_name: str, accept_label: str | None = None,
) -> None:
    table.resizeRowsToContents()
    layout = dialog.layout()
    layout.addWidget(table, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel, parent=dialog)
    buttons.setObjectName(actions_name)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    if accept_label:
        buttons.button(QDialogButtonBox.Save).setText(accept_label)
    layout.addWidget(buttons)


def set_read_only_values(
    table: QTableWidget, row: int, values: Sequence[object], *, start_column: int = 0,
) -> None:
    for column, value in enumerate(values, start_column):
        item = QTableWidgetItem(str(value))
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        table.setItem(row, column, item)
