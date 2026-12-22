"""Reading uploaded CSV and XLSX files as (header, rows of text)."""

import csv
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook

XLSX_SIGNATURE = b"PK\x03\x04"
ALLOWED_EXTENSIONS = {".csv", ".xlsx"}


def file_kind(filename: str) -> str | None:
    suffix = Path(filename).suffix.lower()
    return suffix.lstrip(".") if suffix in ALLOWED_EXTENSIONS else None


def _cell_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _csv_rows(path: Path) -> Iterator[list[str | None]]:
    # utf-8-sig strips a leading byte-order mark if the file has one.
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.reader(handle):
            yield [value if value != "" else None for value in row]


def _xlsx_rows(path: Path) -> Iterator[list[str | None]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        for row in sheet.iter_rows(values_only=True):
            values = [_cell_text(v) for v in row]
            yield [v if v != "" else None for v in values]
    finally:
        workbook.close()


def iter_rows(path: Path, kind: str) -> Iterator[list[str | None]]:
    """All rows including the header row; empty cells become None."""
    if kind == "csv":
        return _csv_rows(path)
    if kind == "xlsx":
        return _xlsx_rows(path)
    raise ValueError(f"unsupported file kind {kind!r}")


def read_header(path: Path, kind: str) -> list[str]:
    rows = iter_rows(path, kind)
    try:
        header = next(rows, None)
    finally:
        rows.close()
    return [(h or "").strip() for h in header or []]
