"""Stable workbook location and sheet names shared by full-audit producers and readers."""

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

def default_analysis_ready_workbook_path(project_root: str | Path) -> Path:
    """Return the canonical full-audit workbook path for a project."""

    return (
        Path(project_root).expanduser().resolve(strict=False)
        / ANALYSIS_READY_RELATIVE_PATH
    )
