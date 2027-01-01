"""Companion-aware spectral workbook sessions and frequency-window reads."""

from __future__ import annotations

from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
import time
from typing import BinaryIO, List, Mapping, Sequence
from xml.etree import ElementTree
import zipfile

import pandas as pd

from Main_App.io.xlsx_xml import (
    _SPREADSHEET_NS as _SPREADSHEET_NS,
    _OFFICE_REL_NS as _OFFICE_REL_NS,
    _PACKAGE_REL_NS as _PACKAGE_REL_NS,
    _CELL_TAG as _CELL_TAG,
    _ROW_TAG as _ROW_TAG,
    _SHEET_TAG as _SHEET_TAG,
    _SHARED_STRING_TAG as _SHARED_STRING_TAG,
    _TEXT_TAG as _TEXT_TAG,
    _VALUE_TAG as _VALUE_TAG,
    _RELATIONSHIP_TAG as _RELATIONSHIP_TAG,
    _xlsx_member_path as _xlsx_member_path,
    _load_shared_strings as _load_shared_strings,
    _row_values_by_column as _row_values_by_column,
    _cell_column_index as _cell_column_index,
    _cell_text as _cell_text,
    _cell_number as _cell_number,
)

_FULLSNR_SHEET = "FullSNR"
_MISSING_FULLSNR_MESSAGE = "Worksheet named 'FullSNR' not found"


def _add_timing_detail(
    timing_details: dict[str, float] | None,
    phase: str,
    started: float,
) -> None:
    if timing_details is None:
        return
    timing_details[phase] = timing_details.get(phase, 0.0) + (
        time.perf_counter() - started
    )


def _worksheet_members(archive: zipfile.ZipFile) -> dict[str, str]:
    workbook_root = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    rels_root = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    rel_targets = {
        rel.attrib.get("Id"): rel.attrib.get("Target")
        for rel in rels_root.iter(_RELATIONSHIP_TAG)
    }
    members: dict[str, str] = {}
    for sheet in workbook_root.iter(_SHEET_TAG):
        name = sheet.attrib.get("name")
        rel_id = sheet.attrib.get(f"{{{_OFFICE_REL_NS}}}id")
        target = rel_targets.get(rel_id)
        if name and target:
            members[name] = _xlsx_member_path("xl/workbook.xml", target)
    return members


class XlsxWorkbookReadSession:
    """One lazily opened XLSX archive with shared workbook metadata."""

    def __init__(
        self,
        source: str | Path | bytes,
        *,
        spectral_sheets: Mapping[str, pd.DataFrame] | None = None,
    ) -> None:
        self._source = source
        self._spectral_sheets = spectral_sheets
        self._stream: BinaryIO | None = None
        self._archive: zipfile.ZipFile | None = None
        self._shared_strings: list[str] | None = None
        self._sheet_members: dict[str, str] | None = None

    def __enter__(self) -> XlsxWorkbookReadSession:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    @property
    def archive(self) -> zipfile.ZipFile:
        if self._archive is None:
            source: str | Path | BinaryIO
            if isinstance(self._source, bytes):
                self._stream = BytesIO(self._source)
                source = self._stream
            else:
                source = self._source
            self._archive = zipfile.ZipFile(source)
        return self._archive

    @property
    def shared_strings(self) -> list[str]:
        if self._shared_strings is None:
            self._shared_strings = _load_shared_strings(self.archive)
        return self._shared_strings

    def worksheet_member(self, sheet_name: str) -> str:
        if self._sheet_members is None:
            self._sheet_members = _worksheet_members(self.archive)
        try:
            return self._sheet_members[sheet_name]
        except KeyError as exc:
            raise ValueError(f"Worksheet named '{sheet_name}' not found") from exc

    def spectral_sheet(self, sheet_name: str) -> pd.DataFrame | None:
        """Return captured companion values; never substitute an Excel notice."""

        if self._spectral_sheets is not None:
            if not self._spectral_sheets:
                return None
            if sheet_name not in self._spectral_sheets:
                raise ValueError(f"Spectral companion is missing '{sheet_name}'.")
            return self._spectral_sheets[sheet_name]
        if isinstance(self._source, bytes):
            if "Spectral Data" in _worksheet_members(self.archive):
                raise ValueError("Spectral workbook bytes require a captured companion.")
            return None
        from Main_App.io.spectral_data import (
            read_spectral_sheet,
            spectral_companion_identity,
        )

        if spectral_companion_identity(self._source) is None:
            return None
        return read_spectral_sheet(self._source, sheet_name=sheet_name)

    def close(self) -> None:
        if self._archive is not None:
            self._archive.close()
            self._archive = None
        if self._stream is not None:
            self._stream.close()
            self._stream = None


def _row_electrode_value(row, shared_strings: Sequence[str], electrode_index: int):
    for fallback, cell in enumerate(row.iter(_CELL_TAG)):
        index = _cell_column_index(cell, fallback)
        if index == electrode_index:
            return _cell_text(cell, shared_strings)
        if index > electrode_index:
            break
    return None


def _selected_row_values(
    row,
    shared_strings: Sequence[str],
    *,
    required_positions: dict[int, int],
    electrode_index: int,
    max_required_index: int,
) -> list[object | None]:
    values: list[object | None] = [None] * len(required_positions)
    for fallback, cell in enumerate(row.iter(_CELL_TAG)):
        index = _cell_column_index(cell, fallback)
        if index > max_required_index:
            break
        position = required_positions.get(index)
        if position is None:
            continue
        if index == electrode_index:
            values[position] = _cell_text(cell, shared_strings)
        else:
            values[position] = _cell_number(cell, shared_strings)
    return values


def read_full_snr_sheet(
    excel_path: Path,
    *,
    x_min: float,
    x_max: float,
    timing_details: dict[str, float] | None = None,
    included_electrodes_upper: set[str] | None = None,
    workbook_session: XlsxWorkbookReadSession | None = None,
) -> tuple[pd.DataFrame, List[float], List[str]]:
    return read_spectral_window(
        excel_path, sheet_name=_FULLSNR_SHEET, x_min=x_min, x_max=x_max,
        timing_details=timing_details, included_electrodes_upper=included_electrodes_upper,
        workbook_session=workbook_session,
    )


def _frequency_columns(
    header: Sequence[object | None],
    *,
    x_min: float,
    x_max: float,
) -> tuple[int, list[tuple[float, str, int]]]:
    electrode_index = -1
    freq_pairs: list[tuple[float, str, int]] = []
    for index, column in enumerate(header):
        if column == "Electrode":
            electrode_index = index
        if not isinstance(column, str) or not column.endswith("_Hz"):
            continue
        try:
            freq = float(column.split("_")[0])
        except ValueError:
            continue
        freq_pairs.append((freq, column, index))
    if electrode_index < 0:
        raise KeyError("Electrode")

    tolerance = 1e-3
    selected = [
        item
        for item in sorted(freq_pairs, key=lambda value: value[0])
        if (x_min - tolerance) <= item[0] <= (x_max + tolerance)
    ]
    return electrode_index, selected


def read_spectral_window(
    excel_path: Path,
    *,
    sheet_name: str,
    x_min: float,
    x_max: float,
    timing_details: dict[str, float] | None = None,
    included_electrodes_upper: set[str] | None = None,
    workbook_session: XlsxWorkbookReadSession | None = None,
) -> tuple[pd.DataFrame, List[float], List[str]]:
    """Read the selected SNR or FFT bins without loading other columns."""
    snr = sheet_name == _FULLSNR_SHEET
    phase = "fullsnr" if snr else "fullfft"
    started = time.perf_counter()
    session = workbook_session or XlsxWorkbookReadSession(excel_path)
    context = session if workbook_session is None else nullcontext(session)
    with context:
        companion = _read_companion_selection(
            session, sheet_name, x_min=x_min, x_max=x_max,
            included_electrodes_upper=included_electrodes_upper,
        )
        if companion is not None:
            _add_timing_detail(timing_details, f"{phase}_companion_read", started)
            return companion
        archive = session.archive
        sheet_member = session.worksheet_member(sheet_name)
        _add_timing_detail(timing_details, f"{phase}_workbook_open", started)

        started = time.perf_counter()
        shared_strings = session.shared_strings
        _add_timing_detail(timing_details, f"{phase}_shared_strings", started)

        started = time.perf_counter()
        with archive.open(sheet_member) as stream:
            rows = (row for _, row in ElementTree.iterparse(stream, events=("end",)) if row.tag == _ROW_TAG)
            header_row = next(rows, None)
            header = _row_values_by_column(header_row, shared_strings) if header_row is not None else []
            selected = []
            if header:
                electrode_index, selected = _frequency_columns(header, x_min=x_min, x_max=x_max)
            _add_timing_detail(timing_details, f"{phase}_header_scan", started)
            if not selected:
                started = time.perf_counter()
                frame = pd.DataFrame(columns=["Electrode"]) if header else pd.DataFrame()
                if snr:
                    _add_timing_detail(timing_details, "fullsnr_dataframe_build", started)
                return frame, [], []

            header_row.clear()
            frequencies = [freq for freq, _, _ in selected]
            columns = [label for _, label, _ in selected]
            indexes = [electrode_index, *(index for _, _, index in selected)]
            positions = {index: position for position, index in enumerate(indexes)}
            last_index = max(indexes)
            values = []
            started = time.perf_counter()
            for row in rows:
                if snr and included_electrodes_upper is not None:
                    # FullSNR workbooks can be very wide. Skip excluded rows
                    # before decoding their numeric cells.
                    electrode = _row_electrode_value(row, shared_strings, electrode_index)
                    if str(electrode).strip().upper() not in included_electrodes_upper:
                        row.clear()
                        continue
                record = _selected_row_values(
                    row, shared_strings, required_positions=positions,
                    electrode_index=electrode_index, max_required_index=last_index,
                )
                if snr or included_electrodes_upper is None or str(record[0]).strip().upper() in included_electrodes_upper:
                    values.append(record)
                row.clear()

            _add_timing_detail(timing_details, f"{phase}_row_stream", started)
            started = time.perf_counter()
            frame = pd.DataFrame(values, columns=["Electrode", *columns])
            _add_timing_detail(timing_details, f"{phase}_dataframe_build", started)
            return frame, frequencies, columns


def _read_companion_selection(
    session: XlsxWorkbookReadSession,
    sheet_name: str,
    *,
    x_min: float,
    x_max: float,
    included_electrodes_upper: set[str] | None,
) -> tuple[pd.DataFrame, List[float], List[str]] | None:
    if session._spectral_sheets is None and not isinstance(session._source, bytes):
        from Main_App.io.spectral_data import (
            _checked_companion_path,
            _declared_sheet,
            _select_sheet_columns,
        )

        # Select and read against the same verified grid, even during publication.
        source = Path(session._source)
        payload = _declared_sheet(source, sheet_name)
        if payload is None:
            return None
        frequencies, columns = _companion_columns(payload.columns[sheet_name], x_min, x_max)
        if not columns:
            _checked_companion_path(source, payload)
            return pd.DataFrame(columns=["Electrode"]), [], []
        selected = _select_sheet_columns(
            source, payload, sheet_name, ["Electrode", *columns],
            included_electrodes_upper=included_electrodes_upper,
        )
        return selected, frequencies, columns

    frame = session.spectral_sheet(sheet_name)
    if frame is None:
        return None
    frequencies, columns = _companion_columns(frame.columns, x_min, x_max)
    if not columns:
        return pd.DataFrame(columns=["Electrode"]), [], []
    selected = frame.loc[:, ["Electrode", *columns]]
    if included_electrodes_upper is not None:
        selected = selected.loc[
            selected["Electrode"].map(lambda value: str(value).strip().upper()).isin(
                included_electrodes_upper
            )
        ]
    return selected.reset_index(drop=True).copy(), frequencies, columns


def _companion_columns(header, x_min: float, x_max: float) -> tuple[list[float], list[str]]:
    if "Electrode" not in header:
        raise KeyError("Electrode")
    pairs = []
    for column in header:
        if not isinstance(column, str) or not column.endswith("_Hz"):
            continue
        try:
            frequency = float(column.split("_")[0])
        except ValueError:
            continue
        if x_min - 1e-3 <= frequency <= x_max + 1e-3:
            pairs.append((frequency, column))
    pairs.sort(key=lambda item: item[0])
    frequencies = [frequency for frequency, _column in pairs]
    columns = [column for _frequency, column in pairs]
    return frequencies, columns


# Historical import seam retained for external and test callers.
_read_full_snr_sheet_read_only = read_full_snr_sheet

__all__ = ["XlsxWorkbookReadSession", "read_full_snr_sheet", "read_spectral_window"]
