"""Export an editable regional SNR analysis from the current project's FullFFT results."""
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QLabel, QSpinBox, QTableWidget, QTableWidgetItem,
)

from Main_App.exports.regional_snr import BARNES_ARTICLE_NOISE, BARNES_REGIONS, Noise, Region, export_regional_snr
from Main_App.gui.components import AppDialog, SurfaceSize, make_action_button, make_form_layout, show_info
from Main_App.gui.open_paths import open_path_in_file_manager
from Main_App.gui.source_registration_work import run_dialog_work


class RegionalSNRDialog(AppDialog):
    def __init__(self, root, parent=None):
        super().__init__("Regional SNR from processed spectra", parent, size=SurfaceSize(710, 570))
        self.root = root
        self.result = None
        self.regions = QTableWidget(0, 3, self)
        self.regions.setHorizontalHeaderLabels(["Region", "Electrodes", "Target frequencies (Hz)"])
        self.regions.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.root_layout.addWidget(self.regions)
        actions = QHBoxLayout()
        for label, action in (("Add region", self._add), ("Remove selected", self._remove)):
            button = make_action_button(label, parent=self)
            button.clicked.connect(action)
            actions.addWidget(button)
        actions.addStretch()
        self.root_layout.addLayout(actions)
        form = make_form_layout()
        presets = QHBoxLayout()
        for label, action in (("Use Barnes regions and noise", self._barnes),
                              ("Use article noise and rank", self._article)):
            button = make_action_button(label, parent=self)
            button.clicked.connect(action)
            presets.addWidget(button)
        presets.addStretch()
        form.addRow("Presets", presets)
        self.first, self.last, self.radius = (QSpinBox(self) for _ in range(3))
        for field in (self.first, self.last, self.radius):
            field.setRange(1, 1000)
        self.drop_low = QCheckBox("Lowest amplitude")
        self.drop_high = QCheckBox("Highest amplitude")
        self.first.setAccessibleName("First noise offset")
        self.last.setAccessibleName("Last noise offset")
        noise_fields = QHBoxLayout()
        for widget in (self.first, QLabel("through"), self.last, QLabel("bins on each side")):
            noise_fields.addWidget(widget)
        noise_fields.addStretch()
        form.addRow("Noise offsets", noise_fields)
        excludes = QHBoxLayout()
        excludes.addWidget(self.drop_low)
        excludes.addWidget(self.drop_high)
        excludes.addStretch()
        form.addRow("Remove once from pooled noise", excludes)
        self.rank_metric = QComboBox(self)
        self.rank_metric.addItem("SNR", "snr")
        self.rank_metric.addItem("Local Z (sample SD)", "local_z")
        form.addRow("Individual rank metric", self.rank_metric)
        self.rank_skip = QSpinBox(self)
        self.rank_skip.setRange(0, self.radius.maximum() - 1)
        self.radius.valueChanged.connect(lambda radius: self.rank_skip.setMaximum(radius - 1))
        self.radius.setAccessibleName("Ranking radius on each side")
        self.rank_skip.setAccessibleName("Adjacent ranking bins to skip on each side")
        rank_window = QHBoxLayout()
        for widget in (QLabel("Radius"), self.radius, QLabel("Skip adjacent"), self.rank_skip):
            rank_window.addWidget(widget)
        rank_window.addStretch()
        form.addRow("Ranking bins on each side", rank_window)
        self.rank_drop_high = QCheckBox("Discard the highest competing score once")
        form.addRow("Rank comparison", self.rank_drop_high)
        self.root_layout.addLayout(form)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.root_layout.addWidget(self.status)
        footer = QHBoxLayout()
        self.open_folder = make_action_button("Open results folder", parent=self)
        self.open_folder.clicked.connect(self._open)
        self.open_folder.hide()
        footer.addWidget(self.open_folder)
        footer.addStretch()
        close = make_action_button("Close", parent=self)
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        export = make_action_button("Export regional SNR", variant="primary", parent=self)
        export.clicked.connect(self._export)
        footer.addWidget(export)
        self.root_layout.addLayout(footer)
        self._add()
        self._set_noise(Noise())

    def _append(self, values):
        row = self.regions.rowCount()
        self.regions.insertRow(row)
        for col, text in enumerate(values):
            self.regions.setItem(row, col, QTableWidgetItem(text))

    def _add(self):
        self._append(("", "", ""))
        self.regions.setCurrentCell(self.regions.rowCount()-1, 0)

    def _remove(self):
        row = self.regions.currentRow()
        if row >= 0:
            self.regions.removeRow(row)

    def _set_barnes_regions(self):
        self.regions.setRowCount(0)
        for r in BARNES_REGIONS:
            self._append((r.name, ", ".join(r.electrodes), ", ".join(f"{f:g}" for f in r.targets)))

    def _barnes(self):
        self._set_barnes_regions()
        self._set_noise(Noise())

    def _article(self):
        items = (self.regions.item(row, col) for row in range(self.regions.rowCount()) for col in range(3))
        if not any(item is not None and item.text().strip() for item in items):
            self._set_barnes_regions()
        self._set_noise(BARNES_ARTICLE_NOISE)

    def _set_noise(self, noise):
        self.first.setValue(noise.first)
        self.last.setValue(noise.last)
        self.radius.setValue(noise.rank_radius)
        self.drop_low.setChecked(noise.drop_low)
        self.drop_high.setChecked(noise.drop_high)
        self.rank_metric.setCurrentIndex(self.rank_metric.findData(noise.rank_metric))
        self.rank_skip.setValue(noise.rank_skip)
        self.rank_drop_high.setChecked(noise.rank_drop_high)

    def _export(self):
        self.open_folder.hide()
        self.result = None
        try:
            regions = []
            for row in range(self.regions.rowCount()):
                items = [self.regions.item(row, col) for col in range(3)]
                name, electrodes, frequencies = [item.text().strip() if item else "" for item in items]
                regions.append(Region(name, tuple(electrodes.replace(",", " ").split()),
                                      tuple(float(x) for x in frequencies.replace(",", " ").split())))
            noise = Noise(
                first=self.first.value(), last=self.last.value(), drop_low=self.drop_low.isChecked(),
                drop_high=self.drop_high.isChecked(), rank_radius=self.radius.value(),
                rank_metric=self.rank_metric.currentData(), rank_skip=self.rank_skip.value(),
                rank_drop_high=self.rank_drop_high.isChecked(),
            )
            self.result = run_dialog_work(self, lambda: export_regional_snr(self.root, regions, noise),
                                          "Reading processed spectra…", title="Regional SNR")
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self.status.setText(f"Results saved in {self.result}")
        self.open_folder.show()

    def _open(self):
        if self.result and not open_path_in_file_manager(self.result):
            self.status.setText(f"Open this folder to see the results: {self.result}")


def open_regional_snr(host):
    project = getattr(host, "currentProject", None)
    if project is None:
        show_info(host, "Regional SNR", "Open a project with processed spectra.")
        return
    dialog = RegionalSNRDialog(project.project_root, host)
    dialog.exec()
    dialog.deleteLater()
