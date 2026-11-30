"""Render detectability grids and retain the established public tool imports."""

from __future__ import annotations

from pathlib import Path
import math
from typing import Callable, Mapping

from Main_App.exports.figure_style import (
    FIGURE_EXPORT_DPI, FIGURE_FONT_FAMILY, FIGURE_SMALL_TEXT_MIN_SIZE_PT, FIGURE_TEXT_SIZE_PT,
    apply_matplotlib_figure_style, figure_text_kwargs,
)
from .conditions import (
    ConditionInfo,
    DetectabilitySettings,
    discover_conditions as discover_conditions,
    parse_participant_id as parse_participant_id,
    participant_sort_key as participant_sort_key,
    sanitize_filename_stem,
)
from .harmonics import (
    ELECTRODE_COL as ELECTRODE_COL,
    SHEET_FULLFFT as SHEET_FULLFFT,
    SHEET_FULLSNR as SHEET_FULLSNR,
    SHEET_Z as SHEET_Z,
    FullFftHarmonicPlan as FullFftHarmonicPlan,
    SummedHarmonicZResult as SummedHarmonicZResult,
    build_fullfft_harmonic_plan as build_fullfft_harmonic_plan,
    electrode_summed_z_from_fullfft_frame as electrode_summed_z_from_fullfft_frame,
    require_complete_harmonic_noise_support as require_complete_harmonic_noise_support,
    roi_summed_z_from_fullfft_frame as roi_summed_z_from_fullfft_frame,
    summed_harmonic_z_from_bin_amplitudes as summed_harmonic_z_from_bin_amplitudes,
)
from .participants import (
    ManagedDetectabilityInputError as ManagedDetectabilityInputError,
    _CACHE_DIRNAME as _CACHE_DIRNAME,
    _ParticipantResult as _ParticipantResult,
    _cache_path_for as _cache_path_for,
    _load_cache_npz as _load_cache_npz,
    _managed_workbook_coverage_or_input_error as _managed_workbook_coverage_or_input_error,
    _process_one_participant as _process_one_participant,
    _save_cache_npz as _save_cache_npz,
    _settings_fingerprint as _settings_fingerprint,
    _source_fingerprint as _source_fingerprint,
    prepare_participant_records,
    prevalidate_managed_conditions as prevalidate_managed_conditions,
)
from .project_coverage import ManagedWorkbookCoverage
from .workbook_signals import montage_info as _get_montage_info
from .workbook_signals import read_workbook_spectra as _excel_minimal_read  # noqa: F401

# Plot layout constants (tuned to improve alignment + reduce wasted vertical space)
# -----------------------------------------------------------------------------
LETTER_W_IN = 8.5
LETTER_H_IN = 11.0

# Move content up and reduce unused whitespace
PAGE_MARGIN_IN = 0.25

# Less reserved space at top (you are not using a big figure title currently)
TITLE_BAND_IN = 0.20

# More reserved space at bottom so x-labels never collide with the legend/colorbar
COLORBAR_BAND_IN = 1.15

COLORBAR_WIDTH_FRAC = 0.55
COLORBAR_HEIGHT_FRAC = 0.018

WSPACE = 0.25

# Reduce vertical spacing between topo/snr rows
HSPACE = 0.42

FIG_DPI = FIGURE_EXPORT_DPI

# Colorbar placement tuning within the reserved bottom band
# (place it lower so it cannot overlap x-axis labels on the last row)
_CBAR_Y_FRAC_IN_BAND = 0.30  # 0..1, where 0 is band_bottom

# Text below colorbar (white/max) spacing
_CBAR_TEXT_PAD_FRAC = 0.020  # in figure fraction units (small downward offset)

# X-label pad (negative pulls label upward away from colorbar band)
_XLABEL_PAD = -1

# -----------------------------------------------------------------------------
# Plot policy / UX constraints
# -----------------------------------------------------------------------------
_MAX_GRID_NCOLS = 10  # 11+ forbidden

_LEGEND_LABEL_FONTSIZE = FIGURE_TEXT_SIZE_PT
_LEGEND_SIDE_TEXT_FONTSIZE = FIGURE_TEXT_SIZE_PT
_PARTICIPANT_SECONDARY_FONTSIZE = FIGURE_SMALL_TEXT_MIN_SIZE_PT


def _make_thresholded_cmap(base_name: str = "YlOrRd", white_frac: float = 0.08):
    """
    Colormap with a white floor at the minimum, so vmin==Z_THRESHOLD renders white.
    """
    import matplotlib as mpl
    import numpy as np

    base = mpl.colormaps[base_name]
    n = 256
    n_white = max(1, int(round(n * float(white_frac))))
    cols = base(np.linspace(0, 1, n))
    cols[:n_white, :3] = 1.0
    return mpl.colors.ListedColormap(cols)


def _plot_topomap_compat(
    data,
    info,
    ax,
    cmap,
    vmin: float,
    vmax: float,
) -> None:
    """
    Call mne.viz.plot_topomap across MNE versions.

    Uses the Info signature (NOT pos arrays) to avoid the (n,3) XYZ error.
    """
    import mne

    sensor_kwargs = {
        "marker": ".",
        "markersize": 2,
        "markerfacecolor": "0.0",
        "markeredgecolor": "0.0",
    }

    # Newer MNE: vlim=(vmin, vmax)
    try:
        mne.viz.plot_topomap(
            data,
            info,
            axes=ax,
            show=False,
            contours=0,
            sensors=True,
            sensor_kwargs=sensor_kwargs,
            cmap=cmap,
            vlim=(vmin, vmax),
            outlines="head",
        )
        return
    except TypeError:
        pass

    # Some versions: vlim exists but sensor_kwargs not accepted
    try:
        mne.viz.plot_topomap(
            data,
            info,
            axes=ax,
            show=False,
            contours=0,
            sensors=True,
            cmap=cmap,
            vlim=(vmin, vmax),
            outlines="head",
        )
        return
    except TypeError:
        pass

    # Older MNE: vmin/vmax
    try:
        mne.viz.plot_topomap(
            data,
            info,
            axes=ax,
            show=False,
            contours=0,
            sensors=True,
            sensor_kwargs=sensor_kwargs,
            cmap=cmap,
            vmin=vmin,
            vmax=vmax,
            outlines="head",
        )
        return
    except TypeError:
        pass

    mne.viz.plot_topomap(
        data,
        info,
        axes=ax,
        show=False,
        contours=0,
        sensors=True,
        cmap=cmap,
        vmin=vmin,
        vmax=vmax,
        outlines="head",
    )


# -----------------------------------------------------------------------------
# Caching helpers


def _figure_size(ncols: int, nrows: int, use_letter: bool) -> tuple[float, float]:
    if use_letter:
        return (LETTER_W_IN, LETTER_H_IN)
    width = max(6.0, ncols * 3.0)
    height = max(4.5, nrows * 3.0)
    return (width, height)


def generate_condition_figure(
    condition: ConditionInfo,
    output_dir: Path,
    output_stem: str,
    excluded: set[str],
    settings: DetectabilitySettings,
    export_png: bool,
    log: Callable[[str], None],
    managed_coverage_by_workbook: Mapping[
        Path, ManagedWorkbookCoverage
    ] | None = None,
) -> tuple[int, int]:
    """
    Generates the grid figure for a condition, matching the original output style:
      - PID numeric ordering (P7 before P10)
      - Thresholded YlOrRd colormap (white below z_threshold)
      - Shared colorbar legend at bottom
      - Each topo shows "n=<sig electrodes>"
      - SNR panel is hidden when n=0 (blank)
      - Fixed SNR y-axis [0, 2], ref lines at x=0 and y=1
      - Y-label only once per row; X-label only on last row

    Performance:
      - Per-file processing runs in a 3-process pool
      - Disk cache avoids re-reading Excel on reruns
      - Excel reads are minimized via usecols on both sheets
    """
    import numpy as np
    import matplotlib as mpl
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    apply_matplotlib_figure_style()

    # Enforce the "max 10 columns" rule here (GUI should also enforce upstream)
    try:
        requested_cols = int(settings.grid_ncols)
    except Exception:
        requested_cols = 8
    if requested_cols > _MAX_GRID_NCOLS:
        raise ValueError(
            f"grid_ncols={requested_cols} is not allowed. "
            f"Maximum supported columns is {_MAX_GRID_NCOLS}."
        )
    if requested_cols < 1:
        requested_cols = 1

    output_dir.mkdir(parents=True, exist_ok=True)
    total = len(condition.files)

    records = prepare_participant_records(
        condition, output_dir, excluded, settings, log, managed_coverage_by_workbook,
    )
    if not records:
        log(f"No participants to plot for {condition.name}.")
        return 0, total

    n = len(records)
    ncols = requested_cols
    nrows = int(math.ceil(n / ncols))

    fig_w, fig_h = _figure_size(ncols, nrows, settings.use_letter_portrait)
    fig = Figure(figsize=(fig_w, fig_h))
    FigureCanvasAgg(fig)

    if settings.use_letter_portrait:
        left = float(PAGE_MARGIN_IN) / fig_w
        right = 1.0 - (float(PAGE_MARGIN_IN) / fig_w)

        bottom = (float(PAGE_MARGIN_IN) + float(COLORBAR_BAND_IN)) / fig_h
        top = 1.0 - ((float(PAGE_MARGIN_IN) + float(TITLE_BAND_IN)) / fig_h)

        gs = fig.add_gridspec(
            nrows=2 * nrows,
            ncols=ncols,
            left=left,
            right=right,
            bottom=bottom,
            top=top,
            hspace=HSPACE,
            wspace=WSPACE,
        )
    else:
        gs = fig.add_gridspec(
            nrows=2 * nrows,
            ncols=ncols,
            hspace=HSPACE,
            wspace=WSPACE,
        )

    cmap = _make_thresholded_cmap("YlOrRd", white_frac=0.08)
    vmin = float(settings.z_threshold)
    vmax = float(max(np.max(r[2]) for r in records))
    if not np.isfinite(vmax) or vmax <= vmin:
        vmax = vmin + 1.0

    info, _ = _get_montage_info()

    row_ylabel_set = [False for _ in range(nrows)]

    for i in range(nrows * ncols):
        rr = i // ncols
        cc = i % ncols

        ax_topo = fig.add_subplot(gs[2 * rr, cc])
        ax_snr = fig.add_subplot(gs[2 * rr + 1, cc])

        if i >= n:
            ax_topo.axis("off")
            ax_snr.axis("off")
            continue

        pid, n_sig, z_topo, snr_x, snr_y = records[i]

        _plot_topomap_compat(z_topo, info, ax_topo, cmap, vmin=vmin, vmax=vmax)
        ax_topo.set_title(pid, pad=1, parse_math=False, **figure_text_kwargs("annotation"))
        ax_topo.text(
            0.5,
            -0.10,
            f"n={n_sig}",
            transform=ax_topo.transAxes,
            ha="center",
            va="top",
            **figure_text_kwargs("small"),
        )

        if n_sig <= 0 or snr_x is None or snr_y is None:
            ax_snr.axis("off")
            continue

        ax_snr.axvline(0.0, linewidth=0.9, color="0.55")
        ax_snr.axhline(1.0, linewidth=0.9, linestyle="--", color="0.70")
        ax_snr.plot(snr_x, snr_y, linewidth=0.9, color="0.35")

        ax_snr.set_xlim(-float(settings.half_window_hz), float(settings.half_window_hz))
        ax_snr.set_ylim(float(settings.snr_ymin_fixed), float(settings.snr_ymax_fixed))

        if settings.snr_show_mid_xtick:
            ax_snr.set_xticks(
                [
                    -float(settings.half_window_hz),
                    -float(settings.half_window_hz) / 2.0,
                    0.0,
                    float(settings.half_window_hz) / 2.0,
                    float(settings.half_window_hz),
                ]
            )
        else:
            half_window = float(settings.half_window_hz)
            endpoint = str(half_window)
            ax_snr.set_xticks([-half_window, 0.0, half_window], labels=[f"-{endpoint}", "0", endpoint])

        ax_snr.tick_params(labelsize=FIGURE_TEXT_SIZE_PT)
        for tick_label in [*ax_snr.get_xticklabels(), *ax_snr.get_yticklabels()]:
            tick_label.set_fontfamily(FIGURE_FONT_FAMILY)
        for spine in ["top", "right"]:
            ax_snr.spines[spine].set_visible(False)

        if not row_ylabel_set[rr]:
            ax_snr.set_ylabel("SNR", **figure_text_kwargs("axis_label"))
            row_ylabel_set[rr] = True
        else:
            ax_snr.set_ylabel("")
            ax_snr.set_yticklabels([])

        if rr == nrows - 1:
            ax_snr.set_xlabel("Rel. freq (Hz)", labelpad=_XLABEL_PAD, **figure_text_kwargs("axis_label"))
        else:
            ax_snr.set_xlabel("")
            ax_snr.set_xticklabels([])

    cbar_w = float(COLORBAR_WIDTH_FRAC)
    cbar_h = float(COLORBAR_HEIGHT_FRAC)
    cbar_left = (1.0 - cbar_w) / 2.0

    if settings.use_letter_portrait:
        band_bottom = float(PAGE_MARGIN_IN) / float(LETTER_H_IN)
        band_top = (float(PAGE_MARGIN_IN) + float(COLORBAR_BAND_IN)) / float(LETTER_H_IN)
        band_h = max(1e-6, (band_top - band_bottom))
        cbar_bottom = band_bottom + _CBAR_Y_FRAC_IN_BAND * (band_h - cbar_h)
    else:
        cbar_bottom = 0.06

    cax = fig.add_axes([cbar_left, cbar_bottom, cbar_w, cbar_h])
    sm = mpl.cm.ScalarMappable(cmap=cmap, norm=mpl.colors.Normalize(vmin=vmin, vmax=vmax))
    sm.set_array([])
    cb = fig.colorbar(sm, cax=cax, orientation="horizontal")
    cb.set_ticks([])
    cb.ax.tick_params(length=0)
    cb.set_label("Summed-harmonic Z", labelpad=3, **figure_text_kwargs("legend"))

    y_text = max(0.0, cbar_bottom - _CBAR_TEXT_PAD_FRAC)
    fig.text(
        cbar_left,
        y_text,
        f"White = not significant at z >= {settings.z_threshold:g}",
        ha="left",
        va="top",
        **figure_text_kwargs("annotation"),
    )
    fig.text(
        cbar_left + cbar_w,
        y_text,
        "Max",
        ha="right",
        va="top",
        **figure_text_kwargs("annotation"),
    )

    pdf_path = output_dir / f"{sanitize_filename_stem(output_stem)}.pdf"
    fig.savefig(pdf_path, format="pdf", dpi=FIG_DPI)

    if export_png:
        png_path = output_dir / f"{sanitize_filename_stem(output_stem)}.png"
        fig.savefig(png_path, format="png", dpi=FIG_DPI)

    fig.clear()
    return n, total
