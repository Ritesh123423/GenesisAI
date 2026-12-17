"""Small openpyxl helpers: the reference tools' palette and number format, and cheap cell styling.

Styles are built once and copied onto cells. Building a Font and Alignment for every cell made large workpapers take
minutes, because openpyxl hashes every style object it is given.
"""

from __future__ import annotations

from copy import copy
from typing import Any

from openpyxl.cell.cell import Cell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.cell_style import StyleArray

# The GST Audit Suite palette (ARGB) and money format.
BRAND, BRAND_D, HEAD, BOOKS_HEAD = "FF0F766E", "FF0B5D56", "FF134E4A", "FF1D4ED8"
BAND = {1: "FF2563EB", 2: "FF0D9488", 3: "FF7C3AED", 4: "FFD97706"}
WHITE, INK, DIM, ROW_ALT, LINE, TOTAL = "FFFFFFFF", "FF1E293B", "FF516074", "FFF3F6FA", "FFE2E8F0", "FFE8EEF5"
OK_BG, OK_TX, WARN_BG, WARN_TX, ERR_BG, ERR_TX = "FFE6F4EE", "FF059669", "FFFCF1E2", "FFB45309", "FFFBEAEA", "FFB91C1C"
MONEY = "#,##0.00;[Red]-#,##0.00"
THIN = Side(border_style="thin", color=LINE[2:])
ALL_BORDERS = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def fill(argb: str) -> PatternFill:
    return PatternFill("solid", fgColor=argb)


class Styler:
    """Apply (font, alignment, fill, border) combinations by copying a prebuilt style onto the cell."""

    def __init__(self, ws: Any) -> None:
        self.ws = ws
        self._cache: dict[tuple, Any] = {}

    def apply(self, cell: Any, *, font: Font | None = None, alignment: Alignment | None = None, fill_: PatternFill | None = None,
              border: Border | None = None, number_format: str | None = None, key: tuple | None = None) -> Any:
        key = key or (repr(font), repr(alignment), repr(fill_), repr(border))
        if key not in self._cache:
            proto = Cell(self.ws)
            for name, value in (("font", font), ("alignment", alignment), ("fill", fill_), ("border", border)):
                if value is not None:
                    setattr(proto, name, value)
            self._cache[key] = (proto._style, font is not None, alignment is not None, fill_ is not None, border is not None)
        proto, has_font, has_align, has_fill, has_border = self._cache[key]
        current = copy(cell._style) if cell._style is not None else StyleArray()
        if has_font:
            current.fontId = proto.fontId
        if has_align:
            current.alignmentId = proto.alignmentId
        if has_fill:
            current.fillId = proto.fillId
        if has_border:
            current.borderId = proto.borderId
        cell._style = current
        if number_format:
            cell.number_format = number_format
        return cell


def header_cell(styler: Styler, cell: Any, argb: str = HEAD) -> None:
    styler.apply(cell, font=Font(name="Calibri", size=10, bold=True, color=WHITE), fill_=fill(argb),
                 alignment=Alignment(horizontal="center", vertical="center", wrap_text=True), border=ALL_BORDERS)


def title(ws: Any, text: str, subtitle: str = "") -> None:
    ws["A1"] = text
    ws["A1"].font = Font(name="Calibri", size=15, bold=True, color=BRAND[2:])
    if subtitle:
        ws["A2"] = subtitle
        ws["A2"].font = Font(name="Calibri", size=10, italic=True, color=DIM[2:])
        ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")


def widths(ws: Any, sizes: list[float]) -> None:
    from openpyxl.utils import get_column_letter
    for i, size in enumerate(sizes, 1):
        ws.column_dimensions[get_column_letter(i)].width = size


def notes_sheet(wb: Any, name: str, heading: str, rows: list[tuple[str, str]], *, tab: str | None = None) -> Any:
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    styler = Styler(ws)
    title(ws, heading)
    widths(ws, [34, 120])
    for i, (label, text) in enumerate(rows, 3):
        a, b = ws.cell(i, 1, label), ws.cell(i, 2, text)
        styler.apply(a, font=Font(name="Calibri", size=10, bold=True, color=INK[2:]), alignment=Alignment(vertical="top", wrap_text=True))
        styler.apply(b, font=Font(name="Calibri", size=10, color=INK[2:]), alignment=Alignment(vertical="top", wrap_text=True))
    return ws
