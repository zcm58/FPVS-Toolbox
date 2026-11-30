"""Exact-column result reads across native companions and Excel workbooks."""

from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from Main_App.io.companion_schema import CONDITION_DATA_SHEET_NAMES, SPECTRAL_SHEET_NAMES
from Main_App.io.xlsx_worksheet import (
    MissingXlsxColumnsError,
    read_worksheet_header,
    read_worksheet_selected_columns,
    xlsx_read_cache_scope,
)


def read_xlsx_sheet_header(excel_path: str | Path, *, sheet_name: str) -> list[object]:
    """Return the header from the format that owns this sheet."""

    if sheet_name in SPECTRAL_SHEET_NAMES:
        from Main_App.io.spectral_data import read_spectral_sheet_header as read_header
    elif sheet_name in CONDITION_DATA_SHEET_NAMES:
        from Main_App.io.condition_data import read_condition_sheet_header as read_header
    else:
        read_header = read_worksheet_header
    return read_header(excel_path, sheet_name=sheet_name)


def read_xlsx_sheet_selected_columns(
    excel_path: str | Path,
    *,
    sheet_name: str,
    required_columns: Sequence[str],
    require_all: bool = True,
    included_electrodes_upper: set[str] | None = None,
    electrode_column: str = "Electrode",
    timing_details: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Read exact selected columns from an `.xlsx` worksheet.

    Missing requested columns are omitted unless ``require_all`` is true. When
    electrode filtering is requested, the electrode column must be present.
    """

    if sheet_name in SPECTRAL_SHEET_NAMES:
        from Main_App.io.spectral_data import read_spectral_sheet_selected_columns as read_columns
    elif sheet_name in CONDITION_DATA_SHEET_NAMES:
        from Main_App.io.condition_data import read_condition_sheet_selected_columns as read_columns
    else:
        read_columns = read_worksheet_selected_columns
    return read_columns(
        excel_path,
        sheet_name=sheet_name,
        required_columns=required_columns,
        require_all=require_all,
        included_electrodes_upper=included_electrodes_upper,
        electrode_column=electrode_column,
        timing_details=timing_details,
    )


__all__ = [
    "MissingXlsxColumnsError",
    "read_xlsx_sheet_header",
    "read_xlsx_sheet_selected_columns",
    "xlsx_read_cache_scope",
]
