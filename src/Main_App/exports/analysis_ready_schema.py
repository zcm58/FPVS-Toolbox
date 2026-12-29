"""Shared workbook location, sheet names and literal full-audit input."""

from pathlib import Path

from Main_App.projects import STATS_SUBFOLDER_NAME

ANALYSIS_READY_WORKBOOK_NAME = "Analysis_Ready_Summed_BCA_Full_Audit.xlsx"
ANALYSIS_READY_RELATIVE_PATH = Path(STATS_SUBFOLDER_NAME) / ANALYSIS_READY_WORKBOOK_NAME

ROI_LONG_SHEET = "ROI Long"
RAW_WIDE_SHEET = "Raw BCA Wide"
RMS_WIDE_SHEET = "RMS Normalized Wide"
SIGNED_MEAN_WIDE_SHEET = "Signed Mean Normalized Wide"
ELECTRODE_LONG_SHEET = "Electrode Long"
WHOLE_SCALP_SHEET = "Whole Scalp Values"
RMS_HARMONIC_SCALES_SHEET = "RMS Harmonic Scales"
QC_FLAGS_SHEET = "QC Flags"
ROI_DEFINITIONS_SHEET = "ROI Definitions"
ROI_COVERAGE_SHEET = "ROI Coverage"
SELECTION_SUMMARY_SHEET = "Selection Summary"
HARMONIC_SELECTION_SHEET = "Harmonic Selection"
ANALYSIS_NOTES_SHEET = "Analysis Notes"


def read_roi_long(source):
    """Keep Excel cell types, including flags after a numeric zero or one."""
    import pandas as pd
    from openpyxl import load_workbook

    # read_excel can reuse the first equal value in a column even with
    # dtype=object. In Python True == 1 and False == 0.
    workbook = load_workbook(source, read_only=True, data_only=True, keep_links=False)
    try:
        if ROI_LONG_SHEET not in workbook.sheetnames:
            raise ValueError("The full-audit workbook is missing ROI Long.")
        rows = workbook[ROI_LONG_SHEET].values
        header = next(rows, ())
        if not header or len(set(header)) != len(header):
            raise ValueError("ROI Long requires a header with distinct columns.")
        return pd.DataFrame(rows, columns=header, dtype=object)
    finally:
        workbook.close()


def default_analysis_ready_workbook_path(project_root: str | Path) -> Path:
    """Return the canonical full-audit workbook path for a project."""

    return (
        Path(project_root).expanduser().resolve(strict=False)
        / ANALYSIS_READY_RELATIVE_PATH
    )
