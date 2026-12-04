"""Register one source per trial through the ordinary project File menu."""
from pathlib import Path

from PySide6.QtWidgets import QAbstractItemView, QComboBox, QFileDialog, QHeaderView, QLabel, QTableWidget, QTableWidgetItem

from Main_App.gui.components import ActionRow, AppDialog, SurfaceSize, make_action_button, show_error, show_info
from Main_App.gui.project_drafts import confirm_project_draft_exit
from Main_App.gui.source_registration_work import run_dialog_work
from Main_App.gui.toolbox_cache_workflow import _cache_work_is_active


class TrialRecordingsDialog(AppDialog):
    def __init__(self, project, parent=None):
        super().__init__("Import trial recordings", parent, size=SurfaceSize(820, 560, 650, 390))
        self.setObjectName("trial_recordings_import")
        self.project = project
        self.rows = ()
        self.format = QComboBox(self)
        self.format.setObjectName("trial_recordings_format")
        self.format.addItem("Trial table (CSV)", "csv")
        self.format.addItem("Barnes et al. (2021) · extracted BDF archive", "barnes")
        self.root_layout.addWidget(self.format)
        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        self.root_layout.addWidget(self.hint)
        self.browse = make_action_button("Choose trial table…", parent=self)
        self.browse.setObjectName("trial_recordings_browse")
        self.browse.clicked.connect(self._browse)
        self.root_layout.addWidget(self.browse)
        self.table = QTableWidget(0, 6, self)
        self.table.setObjectName("trial_recordings_preview")
        self.table.setHorizontalHeaderLabels(["Participant", "Condition", "Repetition", "Onset code", "Scalp banks", "Recording"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.root_layout.addWidget(self.table, 1)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.root_layout.addWidget(self.status)
        actions = ActionRow(self)
        cancel = make_action_button("Cancel", parent=self)
        cancel.clicked.connect(self.reject)
        self.register = make_action_button("Register trial recordings", variant="primary", parent=self)
        self.register.setObjectName("trial_recordings_register")
        self.register.clicked.connect(self._register)
        for button in (cancel, self.register):
            actions.add_button(button)
        self.root_layout.addWidget(actions)
        self.format.currentIndexChanged.connect(self._reset)
        self._reset()

    def _reset(self, *_):
        self.rows = ()
        self.table.setRowCount(0)
        self.register.setEnabled(False)
        self.status.clear()
        barnes = self.format.currentData() == "barnes"
        self.browse.setText("Choose archive folder…" if barnes else "Choose trial table…")
        self.hint.setText("Select the extracted archive containing the original trial BDF files."
                          if barnes else "Required CSV columns: source_file, participant, condition, repetition, onset_code. "
                          "For a 256-channel header with verified 64-electrode A/B wiring, set the optional scalp_banks column to A+B.")

    def _browse(self):
        from Main_App.projects.trial_recordings import barnes_trial_rows, read_trial_table
        folder = str(self.project.project_root)
        if self.format.currentData() == "barnes":
            source = QFileDialog.getExistingDirectory(self, "Select extracted Barnes BDF archive", folder)
            reader = barnes_trial_rows
        else:
            source, _ = QFileDialog.getOpenFileName(self, "Select trial table", folder, "Trial tables (*.csv)")
            reader = read_trial_table
        if not source:
            return
        self._reset()
        try:
            self.rows = run_dialog_work(self, lambda: reader(Path(source)), "Reading trial assignments…",
                                        title="Import trial recordings")
            self.table.setRowCount(len(self.rows))
            for index, row in enumerate(self.rows):
                for column, value in enumerate((row.participant, row.condition, row.repetition, row.onset_code,
                                                row.scalp_banks or "All cap channels", row.path.name)):
                    item = QTableWidgetItem(str(value))
                    if column == 5:
                        item.setToolTip(str(row.path))
                    self.table.setItem(index, column, item)
            coverage = getattr(self.rows, "coverage_notes", ())
            self.status.setText("\n".join((
                f"{len(self.rows)} trial files · {len({r.participant for r in self.rows})} participants",
                *coverage,
            )))
            self.register.setEnabled(bool(self.rows))
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.setText(str(exc))

    def _register(self):
        from Main_App.projects.trial_recordings import save_trial_recordings
        try:
            run_dialog_work(self, lambda: save_trial_recordings(self.project, self.rows),
                            "Registering trial recordings…", title="Import trial recordings")
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self.accept()


def open_trial_recordings(host):
    project = getattr(host, "currentProject", None)
    if project is None:
        show_info(host, "Project required", "Create or open a project before registering trial recordings.")
        return
    if _cache_work_is_active(host) or not host._start_guard.start():
        show_info(host, "Import unavailable", "Wait for the current operation to finish.")
        return
    try:
        if not confirm_project_draft_exit(host):
            return
        dialog = TrialRecordingsDialog(project, host)
        if dialog.exec() == dialog.DialogCode.Accepted:
            host.loadProject(project)
    except (OSError, RuntimeError, ValueError) as exc:
        show_error(host, "Could not import trial recordings", str(exc))
    finally:
        host._start_guard.end()
