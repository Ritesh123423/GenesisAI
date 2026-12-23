"""Streaming workbook and CSV writers for data results (bounded memory, no formula injection).

Used for dataset and analysis exports. Reconciliation workpapers keep using the
existing ``reporter`` / ``bank_reporter`` generators.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any, Iterable

MAX_SHEET_ROWS = 1_000_000
_BAD_SHEET = re.compile(r"[\[\]:*?/\\]")


def _sheet_name(name: str, taken: set[str]) -> str:
    base = _BAD_SHEET.sub("_", name).strip("'") [:28] or "Sheet"
    candidate, n = base, 1
    while candidate.casefold() in taken:
        n += 1
        candidate = f"{base[:25]}_{n}"
    taken.add(candidate.casefold())
    return candidate


def _csv_safe(value: Any) -> Any:
    return "'" + value if isinstance(value, str) and value and value[0] in "=+-@\t\r" and not _is_number(value) else value


def _is_number(text: str) -> bool:
    try:
        float(text.replace(",", ""))
        return True
    except ValueError:
        return False


def _letter(position: int) -> str:
    from openpyxl.utils import get_column_letter
    return get_column_letter(position)


def write_workbook(path: Path, sheets: list[dict[str, Any]], title: str = "GenesisAI export") -> dict[str, Any]:
    """Each sheet: ``{name, columns, rows (iterable), notes (list[str], optional)}``. Returns what was written."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook(write_only=True)
    taken: set[str] = set()
    written: list[dict[str, Any]] = []
    for sheet in sheets:
        ws = wb.create_sheet(_sheet_name(str(sheet["name"]), taken))
        bold = Font(bold=True)
        wrap = Alignment(wrap_text=True, vertical="top")
        side = Side(style="thin", color="8A93A3")
        border = Border(left=side, right=side, top=side, bottom=side)
        fill = PatternFill("solid", fgColor="1F2A44")
        widths = sheet.get("widths") or [max(12, min(42, len(str(c)) + 6)) for c in sheet["columns"]]
        for position, width in enumerate(widths, 1):  # set before any row is written (write-only mode)
            ws.column_dimensions[_letter(position)].width = width
        for note in sheet.get("notes") or []:
            ws.append([WriteOnlyCell(ws, value=str(note))])
        if sheet.get("notes"):
            ws.append([])
        head = []
        for column in sheet["columns"]:
            cell = WriteOnlyCell(ws, value=str(column))
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill, cell.border, cell.alignment = fill, border, wrap
            head.append(cell)
        ws.append(head)
        ws.freeze_panes = None
        count = 0
        for row in sheet["rows"]:
            if count >= MAX_SHEET_ROWS - 5:
                break
            cells = []
            for value in row:
                cell = WriteOnlyCell(ws, value=value)
                if isinstance(value, str):
                    cell.data_type = "s"  # text stays text, even when it starts with "="
                elif isinstance(value, float):
                    cell.number_format = "#,##0.00"
                cell.alignment, cell.border = wrap, border
                cells.append(cell)
            ws.append(cells)
            count += 1
        written.append({"sheet": ws.title, "rows": count, "truncated": count >= MAX_SHEET_ROWS - 5})
    wb.properties.title = title
    wb.save(path)
    return {"sheets": written}


def write_csv(path: Path, columns: list[str], rows: Iterable[Iterable[Any]]) -> int:
    count = 0
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([_csv_safe(c) for c in columns])
        for row in rows:
            writer.writerow([_csv_safe(v) for v in row])
            count += 1
    return count
