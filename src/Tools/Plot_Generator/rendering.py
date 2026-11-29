"""Line and overlay plot rendering helpers for Plot Generator workers."""

from __future__ import annotations

import time
from typing import Dict, List

import matplotlib
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from Main_App.exports.figure_style import (
    FIGURE_STANDARD_LANDSCAPE_SIZE_IN,
    apply_matplotlib_figure_style,
)
from Tools.Plot_Generator.render_naming import (
    GROUP_OVERLAY_SUFFIX,
    claim_figure_stem,
    condition_overlay_title,
    safe_figure_stem,
)
from Tools.Plot_Generator.export_plan import save_worker_figure_pair
from Tools.Plot_Generator.overlay_legend import add_condition_overlay_legend
from Tools.Plot_Generator.spectrum_style import (
    highlight_base_responses,
    style_spectrum_axis,
)

apply_matplotlib_figure_style()
plt.rcParams.update(
    {
        "lines.linewidth": 1.5,
        "xtick.major.size": 6,
        "ytick.major.size": 6,
    }
)

_DEFAULT_A_PEAKS = "A-Peaks"
_DEFAULT_B_PEAKS = "B-Peaks"
_GROUP_MARKERS = ("o", "^", "s", "D", "P", "X", "v", "<", ">")

# Compatibility re-export for tests and older callers of the private helper.
_safe_figure_stem = safe_figure_stem


def _spectrum_figure(figsize=FIGURE_STANDARD_LANDSCAPE_SIZE_IN) -> Figure:
    """Keep worker figures off the desktop and out of pyplot's open figure list."""
    figure = Figure(figsize=figsize)
    FigureCanvasAgg(figure)
    return figure


def _group_color(
    group_index: int,
    *,
    color_a: str,
    color_b: str,
    palette: List[str],
) -> str:
    if group_index == 0:
        return color_a
    if group_index == 1:
        return color_b
    reserved = {
        matplotlib.colors.to_rgba(color_a),
        matplotlib.colors.to_rgba(color_b),
    }
    automatic: List[str] = []
    seen = set(reserved)
    for color in palette:
        rgba = matplotlib.colors.to_rgba(color)
        if rgba in seen:
            continue
        automatic.append(color)
        seen.add(rgba)
    if not automatic:
        automatic = palette
    return automatic[(group_index - 2) % len(automatic)]


def _group_marker(group_index: int) -> str:
    return _GROUP_MARKERS[group_index % len(_GROUP_MARKERS)]


def _label_with_sample_size(label: str, sample_size: int | None) -> str:
    return f"{label} (n={sample_size})" if sample_size is not None else label


def _closest_frequency_indices(
    frequencies: np.ndarray,
    targets: List[float],
) -> np.ndarray:
    """Resolve marker positions once for every figure in one render batch."""

    if frequencies.size == 0 or not targets:
        return np.asarray([], dtype=int)
    return np.asarray(
        [int(np.abs(frequencies - target).argmin()) for target in targets],
        dtype=int,
    )


class PlotRenderingMixin:
    """Worker-state helpers for PNG/PDF line and overlay plot rendering."""

    def _resolve_legend_label(self, custom: str | None, default: str) -> str:
        if self.legend_custom_enabled and custom is not None and custom.strip():
            return custom.strip()
        return default

    def _plot(
        self,
        freqs: List[float],
        roi_data: Dict[str, List[float]],
        group_curves: Dict[str, Dict[str, List[float]]] | None = None,
    ) -> None:
        if self._cancellation_checkpoint():
            return
        odd_freqs = self._visible_oddball_frequencies(freqs)
        freq_array = np.asarray(freqs, dtype=float)
        oddball_indices = _closest_frequency_indices(freq_array, odd_freqs)

        group_curves = group_curves or {}
        use_group_overlay = bool(group_curves)
        color_cycle = plt.rcParams.get("axes.prop_cycle")
        palette = (
            color_cycle.by_key().get("color", []) if color_cycle else []
        ) or [
            "#1f77b4",
            "#ff7f0e",
            "#2ca02c",
            "#d62728",
            "#9467bd",
            "#8c564b",
        ]

        for roi, amps in roi_data.items():
            if self._cancellation_checkpoint():
                return
            render_started = time.perf_counter()
            fig = _spectrum_figure()
            ax = fig.subplots()
            handles = []

            if use_group_overlay:
                for idx, group_name in enumerate(self.selected_groups or group_curves.keys()):
                    data = group_curves.get(group_name)
                    if not data:
                        continue
                    vals = data.get(roi)
                    if not vals:
                        continue
                    color = _group_color(
                        idx,
                        color_a=self.stem_color,
                        color_b=self.stem_color_b,
                        palette=palette,
                    )
                    base_label = (
                        self._resolve_legend_label(self.legend_condition_a, group_name)
                        if idx == 0
                        else self._resolve_legend_label(self.legend_condition_b, group_name)
                        if idx == 1
                        else group_name
                    )
                    sample_size = self.group_roi_sample_sizes.get(
                        group_name, {}
                    ).get(roi)
                    line, = ax.plot(
                        freqs,
                        vals,
                        label=_label_with_sample_size(
                            base_label,
                            sample_size,
                        ),
                        color=color,
                        linewidth=0.8,
                    )
                    handles.append(line)
                if not handles:
                    self._emit(
                        f"No selected group has usable data for ROI {roi}; "
                        "skipping this group-overlay figure.",
                        0,
                        0,
                    )
                    self._mark_timing("plot_render", render_started)
                    plt.close(fig)
                    continue
            else:
                line, = ax.plot(
                    freqs,
                    amps,
                    color=self.stem_color,
                    linewidth=0.8,
                    label=_label_with_sample_size(
                        self._resolve_legend_label(
                            self.legend_condition_a,
                            self.condition,
                        ),
                        self.roi_sample_sizes.get(roi),
                    ),
                )
                handles.append(line)
                self._emit(
                    f"Plotted {len(amps)} SNR values for ROI {roi}", 0, 0
                )
                highlight_base_responses(ax, freq_array, amps, self)

            if oddball_indices.size:
                marker_frequencies = freq_array[oddball_indices]
                if use_group_overlay and group_curves:
                    for group_idx, group_name in enumerate(self.selected_groups or group_curves.keys()):
                        vals = group_curves.get(group_name, {}).get(roi)
                        if not vals:
                            continue
                        color = _group_color(
                            group_idx,
                            color_a=self.stem_color,
                            color_b=self.stem_color_b,
                            palette=palette,
                        )
                        peak_label = (
                            self._resolve_legend_label(self.legend_a_peaks, _DEFAULT_A_PEAKS)
                            if group_idx == 0
                            else self._resolve_legend_label(self.legend_b_peaks, _DEFAULT_B_PEAKS)
                            if group_idx == 1
                            else "_nolegend_"
                        )
                        values = np.asarray(vals, dtype=float)[oddball_indices]
                        markers = ax.scatter(
                            marker_frequencies,
                            values,
                            marker=_group_marker(group_idx),
                            facecolor=color,
                            edgecolor="black",
                            zorder=4,
                            label=peak_label,
                        )
                        if group_idx < 2:
                            handles.append(markers)
                else:
                    markers = ax.scatter(
                        marker_frequencies,
                        np.asarray(amps, dtype=float)[oddball_indices],
                        marker="|",
                        color=self.stem_color,
                        s=12,
                        linewidths=0.7,
                        zorder=4,
                        label=self._resolve_legend_label(
                            self.legend_a_peaks,
                            _DEFAULT_A_PEAKS,
                        ),
                    )
                    handles.append(markers)
                group_marker_count = (
                    sum(
                        1
                        for group_name in (self.selected_groups or group_curves.keys())
                        if group_curves.get(group_name, {}).get(roi)
                    )
                    if use_group_overlay and group_curves
                    else 1
                )
                self._emit(
                    f"Marked {len(odd_freqs) * group_marker_count} oddball points on ROI {roi}",
                    0,
                    0,
                )

            style_spectrum_axis(ax, self, odd_freqs)
            add_condition_overlay_legend(fig, ax, handles)
            if self._cancellation_checkpoint():
                plt.close(fig)
                return
            figure_stem = claim_figure_stem(
                self,
                base_title=self.title or self.condition,
                roi=roi,
                suffix=GROUP_OVERLAY_SUFFIX if use_group_overlay else "",
            )
            fname = f"{figure_stem}.png"
            out_path = self.out_dir / fname
            pdf_path = out_path.with_suffix(".pdf")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            self._mark_timing("plot_render", render_started)
            save_started = time.perf_counter()
            try:
                if not save_worker_figure_pair(self, fig, out_path, pdf_path):
                    return
            finally:
                self._mark_timing("file_save", save_started)
                plt.close(fig)
            self._record_figure_pair(
                png_path=out_path,
                pdf_path=pdf_path,
            )
            self._emit(f"Saved {fname}")

    def _plot_overlay(
        self,
        freqs: List[float],
        data_a: Dict[str, List[float]],
        data_b: Dict[str, List[float]],
        *,
        extra_data=(),
    ) -> None:
        if self._cancellation_checkpoint():
            return
        odd_freqs = self._visible_oddball_frequencies(freqs)
        freq_array = np.asarray(freqs, dtype=float)
        oddball_indices = _closest_frequency_indices(freq_array, odd_freqs)

        conditions = (self.condition, self.condition_b or "", *getattr(self, "extra_conditions", ()))
        datasets = (data_a, data_b, *extra_data)
        if len(conditions) != len(datasets):
            raise ValueError("Every selected overlay condition requires its own data.")
        extra_count = len(conditions) - 2
        colors = (self.stem_color, self.stem_color_b, *(
            getattr(self, "extra_colors", ()) or ("#009E73", "#CC79A7", "#D5A000")[:extra_count]
        ))
        labels = (self.legend_condition_a, self.legend_condition_b, *(
            getattr(self, "legend_extra_conditions", ()) or (None,) * extra_count
        ))
        peak_labels = (self.legend_a_peaks, self.legend_b_peaks, *(
            getattr(self, "legend_extra_peaks", ()) or (None,) * extra_count
        ))

        for roi in data_a:
            if self._cancellation_checkpoint():
                return
            render_started = time.perf_counter()
            fig = _spectrum_figure()
            ax = fig.subplots()
            handles = []

            for index, (condition, data) in enumerate(zip(conditions, datasets)):
                line, = ax.plot(
                    freqs, data[roi], color=colors[index], linewidth=0.8,
                    label=_label_with_sample_size(
                        self._resolve_legend_label(labels[index], condition),
                        self.overlay_roi_sample_sizes.get(condition, {}).get(roi),
                    ),
                )
                handles.append(line)

            if oddball_indices.size:
                for index, data in enumerate(datasets):
                    markers = ax.scatter(
                        freq_array[oddball_indices],
                        np.asarray(data[roi], dtype=float)[oddball_indices],
                        marker=_group_marker(index), facecolor=colors[index],
                        edgecolor="black", zorder=4,
                        label=self._resolve_legend_label(
                            peak_labels[index], f"{chr(ord('A') + index)}-Peaks",
                        ),
                    )
                    handles.append(markers)

            style_spectrum_axis(ax, self, odd_freqs)
            base = self.title or condition_overlay_title(conditions)
            add_condition_overlay_legend(fig, ax, handles)
            if self._cancellation_checkpoint():
                plt.close(fig)
                return

            figure_stem = claim_figure_stem(
                self,
                base_title=base,
                roi=roi,
            )
            fname = f"{figure_stem}.png"
            out_path = self.out_dir / fname
            pdf_path = out_path.with_suffix(".pdf")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            self._mark_timing("plot_render", render_started)
            save_started = time.perf_counter()
            try:
                if not save_worker_figure_pair(self, fig, out_path, pdf_path):
                    return
            finally:
                self._mark_timing("file_save", save_started)
                plt.close(fig)
            self._record_figure_pair(
                png_path=out_path,
                pdf_path=pdf_path,
            )
            self._emit(f"Saved {fname}")
