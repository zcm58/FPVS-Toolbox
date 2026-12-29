"""Draw one prepared ROI on the live viewer's single or shared axes."""

import numpy as np


class RegionPlot:
    def __init__(self, ax, times, curves, styles, guides, title, empty_text):
        self.ax = ax
        self.curves = curves
        self.traces = {}
        ax.set_title(title)
        ax.set_xlabel("Time from digital oddball (ms)")
        ax.axvline(0, color=".35", ls=":", lw=1)
        ax.axhline(0, color=".7", lw=0.7)
        for name, (mean, sem, *_) in curves.items():
            color, style = styles[name]
            (line,) = ax.plot(
                times, mean * 1e6, color=color, ls=style, label=name,
                marker="o" if len(times) == 1 else None,
            )
            band = None
            if sem is not None:
                band = ax.fill_between(times, (mean - sem) * 1e6, (mean + sem) * 1e6, color=color, alpha=0.15)
            self.traces[name] = line, band
        self.guide_artists = []
        for i, guide in enumerate(guides):
            left, right = max(guide.start, times[0]), min(guide.stop, times[-1])
            if left >= right:
                self.guide_artists.append(())
                continue
            area = ax.axvspan(left, right, facecolor=guide.color, alpha=0.08, zorder=0)
            label = ax.text(
                (left + right) / 2,
                0.98 - 0.06 * i,
                guide.name,
                color=guide.color,
                ha="center",
                va="top",
                transform=ax.get_xaxis_transform(),
                clip_on=True,
            )
            self.guide_artists.append((area, label))
        self.empty = ax.text(0.5, 0.45, empty_text, ha="center", transform=ax.transAxes, wrap=True)

    def update_visibility(self, hidden, show_band, overlays, legend):
        visible = []
        for name, (line, band) in self.traces.items():
            shown = name not in hidden
            line.set_visible(shown)
            if band is not None:
                band.set_visible(shown and show_band)
            if shown:
                visible.append(line)
        if self.ax.legend_:
            self.ax.legend_.remove()
        if legend and 0 < len(visible) <= 8:
            self.ax.legend(visible, [line.get_label() for line in visible], loc="lower right", fontsize="small")
        self.empty.set_visible(not visible)
        for enabled, artists in zip(overlays, self.guide_artists):
            for artist in artists:
                artist.set_visible(enabled)

    def peak(self):
        peak = 0.0
        for name, (line, band) in self.traces.items():
            if line.get_visible():
                mean, sem, *_ = self.curves[name]
                magnitude = np.abs(mean)
                if band is not None and band.get_visible():
                    magnitude = magnitude + sem
                peak = max(peak, float(np.max(magnitude)) * 1e6)
        return peak
