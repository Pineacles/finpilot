"""Safe reading of an Excel workbook into rows of plain values (pure).

Only cached cell values are read: formulas are never evaluated (`data_only`, read-only
streaming mode), external links are not loaded, macro-enabled and legacy binary files are
refused, and the archive, the sheet count, the rows and the columns are capped.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from typing import Any

from openpyxl import load_workbook

from app.connectors._common import check_size
from app.connectors.base import ParseError, ParseOptions

MAX_SHEETS = 10
MAX_ROWS = 50_000
MAX_COLS = 40
MAX_CELL_CHARS = 500
MAX_ARCHIVE_MEMBERS = 2_000
MAX_UNPACKED_BYTES = 150 * 1024 * 1024
_OLE_MAGIC = b"\xd0\xcf\x11\xe0"  # legacy .xls, and encrypted workbooks
_MACRO_NAMES = ("vbaproject", "vbadata", "macrosheets/")
_MACRO_EXTENSIONS = (".xlsm", ".xltm", ".xlsb", ".xlam")


def is_xlsx(filename: str, data: bytes) -> bool:
    """Spreadsheet formats, including the ones `read_workbook` refuses with an explanation."""
    return (
        data[:2] == b"PK"
        or data[:4] == _OLE_MAGIC
        or filename.lower().endswith((".xlsx", ".xls", *_MACRO_EXTENSIONS))
    )


def _check_archive(data: bytes) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ParseError("The file is not a valid Excel workbook") from exc
    with archive:
        members = archive.infolist()
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise ParseError("The workbook has too many parts")
        if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
            raise ParseError("The workbook is too large when unpacked")
        names = [m.filename.lower() for m in members]
        if any(marker in name for name in names for marker in _MACRO_NAMES):
            raise ParseError("Macro-enabled workbooks are not accepted: save a plain .xlsx")
        if "xl/workbook.xml" not in names:
            raise ParseError("The file is not an Excel workbook (.xlsx)")
        types = archive.read("[Content_Types].xml") if "[content_types].xml" in names else b""
        if b"macroenabled" in types.lower():
            raise ParseError("Macro-enabled workbooks are not accepted: save a plain .xlsx")


def _cell(value: Any) -> Any:
    if isinstance(value, str):
        return value[:MAX_CELL_CHARS]
    return value


def read_workbook(filename: str, data: bytes, options: ParseOptions) -> Iterator[tuple[str, list[list[Any]]]]:
    """Yield (sheet name, rows) for each sheet, at most MAX_SHEETS, raising ParseError when capped."""
    check_size(data, options)
    if filename.lower().endswith(_MACRO_EXTENSIONS):
        raise ParseError("Macro-enabled workbooks are not accepted: save a plain .xlsx")
    if data[:4] == _OLE_MAGIC:
        raise ParseError("Legacy .xls and password-protected files are not supported: save as .xlsx or CSV")
    _check_archive(data)
    row_cap = min(MAX_ROWS, options.max_rows)
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except Exception as exc:  # openpyxl raises many types for damaged files
        raise ParseError("The Excel file could not be read") from exc
    try:
        if len(wb.worksheets) > MAX_SHEETS:
            raise ParseError(f"The workbook has too many sheets (limit {MAX_SHEETS})")
        for ws in wb.worksheets:
            rows: list[list[Any]] = []
            try:
                for row in ws.iter_rows(values_only=True, max_col=MAX_COLS):
                    if len(rows) >= row_cap:
                        raise ParseError(f"Too many rows (limit {row_cap})")
                    rows.append([_cell(v) for v in row])
            except ParseError:
                raise
            except Exception as exc:
                raise ParseError("The Excel file could not be read") from exc
            yield ws.title[:60], rows
    finally:
        wb.close()
