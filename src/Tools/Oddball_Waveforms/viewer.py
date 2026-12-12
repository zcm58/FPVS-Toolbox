"""Interactive display of prepared group curves and optional literature timing guides."""

from dataclasses import dataclass

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.colors import to_hex
from matplotlib.figure import Figure
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTabBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .viewer_controls import ConditionControls
from .viewer_plot import RegionPlot


@dataclass(frozen=True)
class TimingGuide:
    name: str
    start: int
    stop: int
    color: str


GUIDES = (
    TimingGuide("N170", 110, 150, "#00705c"),
    TimingGuide("N300", 250, 350, "#92511a"),
    TimingGuide("P300 (P3b)", 300, 600, "#434c9c"),
    TimingGuide("N400", 300, 500, "#963f72"),
)


class Navigation(NavigationToolbar2QT):
    toolitems = tuple(item for item in NavigationToolbar2QT.toolitems if item[0] in ("Pan", "Zoom"))


class WaveformViewer(QDialog):
    def __init__(self, parent, times, curves, weighting, band):
        super().__init__(parent)
        self.setWindowTitle("Live waveform viewer")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(990, 610)
        self.times = times
        from .output import condition_order

        conditions = condition_order(curves)
        self.styles = {
            name: (to_hex(f"C{i % 10}"), ("-", "--", "-.", ":")[(i // 10) % 4]) for i, name in enumerate(conditions)
        }
        self.hidden_conditions = set()
        self.by_region = {}
        for (group, roi, name), curve in curves.items():
            self.by_region.setdefault((group, roi), {})[name] = curve

        layout = QVBoxLayout(self)
        self.mode = QTabBar()
        self.mode.setAccessibleName("Waveform view")
        self.mode.setExpanding(False)
        self.mode.addTab("Single ROI")
        self.mode.addTab("Compare ROIs")
        layout.addWidget(self.mode)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.panel = QComboBox()
        self.panel.setAccessibleName("Group and electrode or ROI")
        for group, roi in self.by_region:
            self.panel.addItem(f"{group or 'Ungrouped'} · {roi}", (group, roi))
        panel_label = QLabel("Group / ROI")
        panel_label.setBuddy(self.panel)
        controls.addWidget(panel_label)
        controls.addWidget(self.panel, 1)
        self.other_roi = QComboBox()
        self.other_roi.setAccessibleName("Comparison ROI")
        self.other_label = QLabel("Compare with")
        self.other_label.setBuddy(self.other_roi)
        controls.addWidget(self.other_label)
        controls.addWidget(self.other_roi, 1)
        controls.addWidget(QLabel(weighting))
        self.band = QCheckBox("±1 SEM")
        self.band.setChecked(band)
        self.band.toggled.connect(self.update_visibility)
        controls.addWidget(self.band)

        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        layout.addWidget(body, 1)
        sidebar = QTabWidget()
        body.addWidget(sidebar)
        self.conditions = ConditionControls()
        sidebar.addTab(self.conditions, "Conditions")
        guide_page = QWidget()
        sidebar.addTab(guide_page, "ERP Overlays")
        guides = QVBoxLayout(guide_page)
        self.guide_boxes = []
        for guide in GUIDES:
            box = QCheckBox(f"{guide.name}  {guide.start}–{guide.stop} ms")
            available = guide.start < times[-1] and guide.stop > times[0]
            box.setEnabled(bool(available))
            if not available:
                box.setToolTip("Outside the prepared time window.")
            box.toggled.connect(self.update_visibility)
            guides.addWidget(box)
            self.guide_boxes.append(box)
        guides.addStretch(1)
        sources = QLabel(
            '<a href="https://doi.org/10.1016/j.neuroimage.2020.117465">N170, P3b &amp; N400 paper</a><br>'
            '<a href="https://doi.org/10.1093/texcom/tgab030">N300 paper</a>'
        )
        sources.setOpenExternalLinks(True)
        guides.addWidget(sources)

        chart = QWidget()
        plot = QVBoxLayout(chart)
        plot.setContentsMargins(0, 0, 0, 0)
        body.addWidget(chart)
        body.setStretchFactor(1, 1)
        body.setSizes([215, 755])
        self.canvas = FigureCanvasQTAgg(Figure(layout="constrained"))
        plot.addWidget(self.canvas, 1)
        self.nav = Navigation(self.canvas, self, coordinates=False)
        self.nav.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        bar = QHBoxLayout()
        plot.addLayout(bar)
        bar.addWidget(self.nav)
        bar.addStretch()
        self.scale = QDoubleSpinBox()
        self.scale.setDecimals(3)
        self.scale.setRange(0.001, 1e6)
        self.scale.setValue(5)
        self.scale.setPrefix("±")
        self.scale.setSuffix(" µV")
        self.scale.setAccessibleName("Symmetric amplitude limit")
        bar.addWidget(self.scale)
        for label, slot in (("Apply scale", self.apply_scale), ("Fit view", self.fit_view)):
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.clicked.connect(slot)
            bar.addWidget(button)
        self.panel.currentIndexChanged.connect(self.set_panel)
        self.mode.currentChanged.connect(self.set_panel)
        self.other_roi.currentIndexChanged.connect(self.draw_regions)
        self.conditions.visibility_changed.connect(self.condition_changed)
        self.conditions.color_changed.connect(self.change_color)
        self.plots = []
        self.set_panel()

    def set_panel(self):
        group, roi = self.panel.currentData()
        comparing = self.mode.currentIndex() == 1
        self.other_label.setVisible(comparing)
        self.other_roi.setVisible(comparing)
        previous = self.other_roi.currentText()
        choices = [r for g, r in self.by_region if g == group and r != roi]
        with QSignalBlocker(self.other_roi):
            self.other_roi.clear()
            self.other_roi.addItems(choices)
            if previous in choices:
                self.other_roi.setCurrentText(previous)
        self.other_roi.setEnabled(bool(choices))
        self.draw_regions()

    def draw_regions(self):
        old_limits = None
        if self.plots and self.plots[0].traces:
            old_axis = self.plots[0].ax
            old_limits = (old_axis.get_xlim(), old_axis.get_ylim())
            previous_fit = self.fitted_limits
        group, roi = self.panel.currentData()
        comparing = self.mode.currentIndex() == 1
        regions = [roi]
        first = self.by_region[group, roi]
        names = list(first)
        message = "Select a condition to show its waveform."
        if comparing:
            if self.other_roi.count():
                other = self.other_roi.currentText()
                regions.append(other)
                names = [name for name in names if name in self.by_region[group, other]]
                if not names:
                    message = "These ROIs have no prepared conditions in common."
            else:
                names = []
                message = "Prepare at least two ROIs in this group to compare them."
        self.conditions.populate(names, self.styles, self.hidden_conditions)
        fig = self.canvas.figure
        fig.clear()
        axes = fig.subplots(1, len(regions), squeeze=False, sharex=True, sharey=True)[0]
        self.plots = []
        for ax, region in zip(axes, regions):
            curves = {name: self.by_region[group, region][name] for name in names}
            self.plots.append(
                RegionPlot(ax, self.times, curves, self.styles, GUIDES, region if comparing else "", message)
            )
        axes[0].set_ylabel("Amplitude (µV)")
        self.band.setEnabled(any(band is not None for plot in self.plots for _, band in plot.traces.values()))
        self.nav.update()
        self.update_visibility()
        self.fit_view()
        if old_limits and names:
            if old_limits[0] != previous_fit[0]:
                axes[0].set_xlim(old_limits[0])
            if old_limits[1] != previous_fit[1]:
                axes[0].set_ylim(old_limits[1])

    def change_color(self, name, color):
        self.styles[name] = color, self.styles[name][1]
        for plot in self.plots:
            line, band = plot.traces[name]
            line.set_color(color)
            if band is not None:
                band.set_color(color)
        self.update_visibility()

    def condition_changed(self, name, shown):
        if shown:
            self.hidden_conditions.discard(name)
        else:
            self.hidden_conditions.add(name)
        self.update_visibility()

    def update_visibility(self):
        overlays = [box.isChecked() for box in self.guide_boxes]
        for index, plot in enumerate(self.plots):
            plot.update_visibility(self.hidden_conditions, self.band.isChecked(), overlays, legend=index == 0)
        self.canvas.draw_idle()

    def apply_scale(self):
        self.plots[0].ax.set_ylim(-self.scale.value(), self.scale.value())
        self.canvas.draw_idle()

    def fit_view(self):
        left, right = self.times[0], self.times[-1]
        ax = self.plots[0].ax
        ax.set_xlim((left, right) if left < right else (left - 0.5, right + 0.5))
        peak = max(plot.peak() for plot in self.plots)
        limit = peak * 1.08 if peak else 1.0
        ax.set_ylim(-limit, limit)
        self.fitted_limits = ax.get_xlim(), ax.get_ylim()
        self.canvas.draw_idle()
