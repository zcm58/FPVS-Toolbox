"""Read FullFFT and FullSNR workbook data and construct a participant's scalp and SNR values."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from Main_App.io.xlsx_selected_reader import (
    read_xlsx_sheet_header, read_xlsx_sheet_selected_columns, xlsx_read_cache_scope,
)
from .conditions import DetectabilitySettings
from .harmonics import (
    ELECTRODE_COL, SHEET_FULLFFT, SHEET_FULLSNR, FullFftHarmonicPlan,
    _FREQ_COL_RE, _bh_fdr_reject, _normalize_electrode_name, build_fullfft_harmonic_plan,
    electrode_summed_z_from_fullfft_frame, require_complete_harmonic_noise_support,
)
from .project_coverage import ManagedWorkbookCoverage, validate_managed_fullfft_rows

_MONTAGE_NAME = "biosemi64"
_CACHED_INFO = None
_CACHED_NAME_TO_IDX = None


def montage_info():
    """
    Create/cache MNE Info with montage and normalized channel-name -> index map.

    This avoids passing XYZ position arrays into plot_topomap (which caused your
    (n_channels, 3) error). We always call plot_topomap(data, info, ...).
    """
    global _CACHED_INFO, _CACHED_NAME_TO_IDX
    if _CACHED_INFO is not None and _CACHED_NAME_TO_IDX is not None:
        return _CACHED_INFO, _CACHED_NAME_TO_IDX

    import mne

    montage = mne.channels.make_standard_montage(_MONTAGE_NAME)
    info = mne.create_info(ch_names=montage.ch_names, sfreq=100.0, ch_types="eeg")
    info.set_montage(montage)
    name_to_idx = {_normalize_electrode_name(nm): i for i, nm in enumerate(info.ch_names)}

    _CACHED_INFO = info
    _CACHED_NAME_TO_IDX = name_to_idx
    return info, name_to_idx


def _ensure_no_nan(values) -> None:
    import numpy as np

    arr = np.asarray(values, dtype=float)
    if np.isnan(arr).any():
        raise ValueError("Topomap values contain NaNs; cannot render.")


def read_workbook_spectra(excel_path: Path, settings: DetectabilitySettings):
    """
    Returns:
      df_z (Electrode + required harmonic cols)
      df_snr (Electrode + freq cols within ±half_window around each harmonic)
    """
    with xlsx_read_cache_scope():
        return _read_spectral_inputs(excel_path, settings)


def _read_spectral_inputs(excel_path: Path, settings: DetectabilitySettings):
    fft_columns = read_xlsx_sheet_header(excel_path, sheet_name=SHEET_FULLFFT)
    if ELECTRODE_COL not in fft_columns:
        raise ValueError(f"Missing column '{ELECTRODE_COL}' in '{SHEET_FULLFFT}'.")
    plan = build_fullfft_harmonic_plan(fft_columns, settings.oddball_harmonics_hz)
    df_fft = read_xlsx_sheet_selected_columns(
        excel_path, sheet_name=SHEET_FULLFFT, required_columns=list(plan.usecols),
    )

    snr_columns = read_xlsx_sheet_header(excel_path, sheet_name=SHEET_FULLSNR)
    if ELECTRODE_COL not in snr_columns:
        raise ValueError(f"Missing column '{ELECTRODE_COL}' in '{SHEET_FULLSNR}'.")

    keep = [ELECTRODE_COL]
    half = float(settings.half_window_hz)
    harmonics = [float(h) for h in settings.oddball_harmonics_hz]
    for col in snr_columns:
        if col == ELECTRODE_COL:
            continue
        if not isinstance(col, str):
            continue
        m = _FREQ_COL_RE.match(col)
        if not m:
            continue
        f = float(m.group(1))
        for h in harmonics:
            if (h - half - 1e-12) <= f <= (h + half + 1e-12):
                keep.append(col)
                break

    seen = set()
    keep2 = []
    for c in keep:
        if c in seen:
            continue
        seen.add(c)
        keep2.append(c)

    df_snr = read_xlsx_sheet_selected_columns(
        excel_path, sheet_name=SHEET_FULLSNR, required_columns=keep2,
    )
    return df_fft, df_snr, plan


def require_managed_noise_support(
    excel_path: Path,
    settings: DetectabilitySettings,
    coverage: ManagedWorkbookCoverage,
) -> None:
    """Validate the managed FullFFT grid and frozen source rows before cache reuse."""

    fft_columns = read_xlsx_sheet_header(excel_path, sheet_name=SHEET_FULLFFT)
    if ELECTRODE_COL not in fft_columns:
        raise ValueError(f"Missing column '{ELECTRODE_COL}' in '{SHEET_FULLFFT}'.")
    plan = build_fullfft_harmonic_plan(
        fft_columns,
        settings.oddball_harmonics_hz,
    )
    require_complete_harmonic_noise_support(plan)
    df_fft = read_xlsx_sheet_selected_columns(
        excel_path, sheet_name=SHEET_FULLFFT, required_columns=list(plan.usecols),
    )
    validate_managed_fullfft_rows(
        df_fft,
        coverage=coverage,
        required_columns=plan.usecols[1:],
        electrode_column=ELECTRODE_COL,
    )


def participant_summed_z(df, plan: FullFftHarmonicPlan, settings: DetectabilitySettings):
    """
    Returns:
      electrodes_raw: list[str]
      z_sum: np.ndarray (per electrode)
      sig_mask: np.ndarray (bool per electrode)
    """
    if ELECTRODE_COL not in df.columns:
        raise ValueError(f"Missing column '{ELECTRODE_COL}' in '{SHEET_FULLFFT}'.")
    electrodes_raw = df[ELECTRODE_COL].astype(str).tolist()

    summed = electrode_summed_z_from_fullfft_frame(df, plan)
    z_sum = summed["z_sum"].to_numpy(dtype=float)
    sig = z_sum >= float(settings.z_threshold)

    if settings.use_bh_fdr:
        p_one = summed["p_one_tailed"].to_numpy(dtype=float)
        reject = _bh_fdr_reject(p_one, alpha=float(settings.fdr_alpha))
        sig = sig & reject.astype(bool)

    return electrodes_raw, z_sum.astype(float), sig.astype(bool)


def topomap_vector(
    electrodes_raw: Sequence[str],
    z_comb,
    sig_mask,
    *,
    z_threshold: float,
):
    """
    Build montage-aligned vector with NO NaNs:
      - significant: summed-harmonic Z
      - non-significant: Z_THRESHOLD (renders white)

    Managed-project callers validate the exact frozen scalp rows before this
    function. Projectless compatibility callers retain the historical behavior
    of placing absent montage rows at the threshold.
    """
    import numpy as np

    info, name_to_idx = montage_info()
    n_channels = len(info.ch_names)

    vec = np.full((n_channels,), float(z_threshold), dtype=float)

    for el, zc, ok in zip(electrodes_raw, z_comb, sig_mask):
        idx = name_to_idx.get(_normalize_electrode_name(el))
        if idx is None:
            continue
        vec[idx] = float(zc) if bool(ok) else float(z_threshold)

    _ensure_no_nan(vec)
    return vec


def _snr_freq_columns(df):
    import numpy as np

    freq_cols: list[str] = []
    freqs: list[float] = []
    for col in df.columns:
        if col == ELECTRODE_COL:
            continue
        if not isinstance(col, str):
            raise ValueError(f"Invalid frequency column '{col}'.")
        m = _FREQ_COL_RE.match(col)
        if not m:
            raise ValueError(f"Invalid frequency column '{col}'. Expected '*_Hz'.")
        freqs.append(float(m.group(1)))
        freq_cols.append(col)

    if not freq_cols:
        raise ValueError("No frequency columns found in FullSNR sheet.")
    return freq_cols, np.asarray(freqs, dtype=float)


def participant_snr_spectrum(
    df,
    settings: DetectabilitySettings,
    sig_mask,
    electrodes_raw: Sequence[str],
):
    """
    Returns:
      rel_freqs, snr_avg
    If n_sig == 0, returns (None, None) to match original behavior (blank SNR panel).
    """
    import numpy as np

    if ELECTRODE_COL not in df.columns:
        raise ValueError(f"Missing column '{ELECTRODE_COL}' in '{SHEET_FULLSNR}'.")

    df_electrodes = df[ELECTRODE_COL].astype(str).tolist()
    if [str(e).strip() for e in electrodes_raw] != [str(e).strip() for e in df_electrodes]:
        raise ValueError("Electrode ordering mismatch between FullFFT and FullSNR sheets.")

    sig_indices = np.where(np.asarray(sig_mask, dtype=bool))[0]
    if sig_indices.size == 0:
        return None, None

    freq_cols, freqs = _snr_freq_columns(df)
    snr_data = df[freq_cols].to_numpy(dtype=float)

    base_rel = None
    harmonic_curves: list[np.ndarray] = []

    for harmonic in settings.oddball_harmonics_hz:
        lo = float(harmonic) - float(settings.half_window_hz)
        hi = float(harmonic) + float(settings.half_window_hz)
        mask = (freqs >= (lo - 1e-12)) & (freqs <= (hi + 1e-12))
        if not mask.any():
            raise ValueError(f"No SNR points within ±{settings.half_window_hz} Hz of {harmonic} Hz.")

        rel = freqs[mask] - float(harmonic)
        rel = np.round(rel, 4)
        mean_snr = snr_data[sig_indices][:, mask].mean(axis=0)

        if base_rel is None:
            base_rel = rel
            harmonic_curves.append(mean_snr)
        else:
            if rel.shape != base_rel.shape or not np.allclose(rel, base_rel):
                mean_snr = np.interp(base_rel, rel, mean_snr)
            harmonic_curves.append(mean_snr)

    if base_rel is None:
        return None, None

    snr_avg = np.mean(np.vstack(harmonic_curves), axis=0)
    return base_rel.astype(float), snr_avg.astype(float)
