"""The look of a workpaper, changed in the workbook itself.

The header rows, titles, totals and tables are found by how the sheet is built, so this works on every workbook the program
delivers and not only on its own packs. No figure is touched: "no decimals" and "Indian commas" change how a figure is shown.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Iterable, Sequence

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, PatternFill, Side
from openpyxl.utils import column_index_from_string, get_column_letter

from .corrections import COLOURS, DARK, LIGHT, Look

_TOTAL = re.compile(r"^\W*(?:grand\s+|sub\s*-?\s*|net\s+)?totals?\b|\btotals?\W*$", re.I)
_LINE = Side(style="thin", color="B8C0CC")
_BOX = Border(left=_LINE, right=_LINE, top=_LINE, bottom=_LINE)


def number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) or isinstance(value, str) and value.startswith("=")


def _filled(cell: Any) -> str:
    """The colour a cell is filled with, "" for none."""
    if cell.fill is None or cell.fill.fill_type != "solid":
        return ""
    code = str(cell.fill.fgColor.rgb or "")[-6:].upper()
    return "" if code == "FFFFFF" else code


def _ink(cell: Any) -> str:
    return (str(cell.font.color.rgb)[-6:] if cell.font and cell.font.color is not None and isinstance(cell.font.color.rgb, str) else "000000").upper()


# ------------------------------------------------------------------------------------------ how a sheet is built

def roles(ws: Any) -> dict[str, Any]:
    """The header rows, titles, total rows, flagged rows and tables of a sheet, by row and column numbers."""
    rows: dict[int, list[Any]] = {}
    for row in ws.iter_rows():
        held = [c for c in row if c.value not in (None, "")]
        if held:
            rows[row[0].row] = held

    def heads(filled: bool) -> list[int]:
        out = []
        for n, held in rows.items():
            words = [c for c in held if isinstance(c.value, str) and not c.value.startswith("=")]
            if len(held) < 2 or len(words) != len(held) or n + 1 not in rows:
                continue
            if all(c.font.b for c in held) and (all(_filled(c) for c in held) if filled else len(rows[n + 1]) > 1):
                out.append(n)
        return out
    header = heads(True) or heads(False)
    tables = []
    for n in header:
        first, last = rows[n][0].column, rows[n][-1].column
        end = n
        while end + 1 in rows and end + 1 not in header and any(first <= c.column <= last for c in rows[end + 1]):
            end += 1
        tables.append([n, first, last, end])
    inside = {r for head, _, _, end in tables for r in range(head, end + 1)}
    body = [r for head, _, _, end in tables for r in range(head + 1, end + 1)]
    named = {r: next((c.value for c in rows[r] if isinstance(c.value, str) and not c.value.startswith("=")), "") for r in body}
    alone = [n for n, held in rows.items() if n not in inside and isinstance(held[0].value, str) and held[0].font.b and held[0].column == 1]
    titles = [n for n in alone if (rows[n][0].font.sz or 11) >= 12] or alone[:1]
    return {"header": header, "titles": titles, "totals": [r for r in body if _TOTAL.search(named[r]) and any(number(c.value) for c in rows[r])],
            "flagged": [r for r in body if any(_filled(c) for c in rows[r]) or any(isinstance(c.value, str) and re.match(r"above\b|still open\b", c.value, re.I) for c in rows[r])], "tables": tables}


def headings(ws: Any, found: dict[str, Any]) -> Iterable[tuple[Any, list[int]]]:
    """Every heading cell with the table it heads."""
    for table in found["tables"]:
        for c in range(table[1], table[2] + 1):
            cell = ws.cell(table[0], c)
            if cell.value not in (None, ""):
                yield cell, table


def _stems(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9%]+", str(text).casefold())}


def columns_called(ws: Any, found: dict[str, Any], words: str) -> list[tuple[int, list[int]]]:
    """(column number, table) of the headings that hold all the words; failing that, of those that hold most of them."""
    wanted = _stems(words)
    scored = [(len(wanted & _stems(cell.value)), cell.column, table) for cell, table in headings(ws, found)]
    best = max((s for s, _, _ in scored), default=0)
    return [(c, table) for s, c, table in scored if s == best] if best and best * 2 >= len(wanted) else []


def _cells(ws: Any, look: Look, found: dict[str, Any]) -> list[Any]:
    def held(rows: Iterable[int]) -> list[Any]:
        return [c for r in rows for c in ws[r] if c.value not in (None, "") or c.has_style and (c.border.left.style or _filled(c))]
    part = look.part
    if part == "header":
        return [ws.cell(t[0], c) for t in found["tables"] for c in range(t[1], t[2] + 1)]
    if part == "title":
        return [ws.cell(r, 1) for r in found["titles"]]
    if part in ("totals", "flagged"):
        return held(found[part])
    if part == "row":
        return held(int(r) for r in look.at.split(",") if int(r) <= ws.max_row)
    if part == "cell":
        return [ws[one] for one in look.at.split(",")]
    if part == "column":
        if re.fullmatch(r"[A-Z]{1,2}(?:,[A-Z]{1,2})*", look.at):
            letters = [column_index_from_string(x) for x in look.at.split(",")]
            return [ws.cell(r, c) for t in found["tables"] for c in letters if t[1] <= c <= t[2] for r in range(t[0] + 1, t[3] + 1)] or [cell for c in letters if c <= ws.max_column for cell in ws[get_column_letter(c)] if cell.value not in (None, "")]
        return [ws.cell(r, c) for c, t in columns_called(ws, found, look.at) for r in range(t[0] + 1, t[3] + 1)]
    if part == "table":
        return [ws.cell(r, c) for t in found["tables"] for r in range(t[0], t[3] + 1) for c in range(t[1], t[2] + 1)]
    every = [c for row in ws.iter_rows() for c in row if c.value not in (None, "")]
    return [c for c in every if number(c.value)] if part == "figures" else every


# ------------------------------------------------------------------------------------------ how a figure is shown

def _format(cell: Any, wish: dict[str, Any]) -> str | None:
    """The number format of a cell with the wish carried out; None where the figure is a count, a year or a date and stays as it is."""
    now = str(cell.number_format or "General")
    if cell.is_date or re.search(r"[dmyh]{2}", re.sub(r"\[[^\]]*\]|\"[^\"]*\"", "", now), re.I):
        return None
    value = cell.value
    if "%" in now:
        return f"0{'.' + '0' * wish['decimals'] if wish['decimals'] else ''}%" if "decimals" in wish else None
    if now in ("0", "General") and (not isinstance(value, float) and not (isinstance(value, int) and abs(value) >= 100000) and not isinstance(value, str) or isinstance(value, (int, float)) and value == int(value) and 1900 <= value <= 2100):
        return None
    first = now.split(";")[0]
    held = re.search(r"0\.(0+)", first)
    decimals = wish.get("decimals", len(held.group(1)) if held else 0 if now != "General" or value == round(value if isinstance(value, float) else 0) else 2)
    grouping = wish.get("grouping", "indian" if "\\," in now else "western" if "#,##0" in now else "none" if now != "General" else "western")
    symbol = wish.get("symbol", "₹" if "₹" in now else "")
    negative = wish.get("negative", "brackets" if "(" in now else "minus")
    tail = "0" + ("." + "0" * decimals if decimals else "")
    mark = f'"{symbol}" ' if symbol else ""

    def around(body: str, sign: bool) -> str:
        return f"({mark}{body})" if sign and negative == "brackets" else f"-{mark}{body}" if sign else f"{mark}{body}"
    if grouping == "indian":
        def body(size: float) -> str:
            return "##\\,##\\,##\\,##" + tail if size >= 1e7 else "##\\,##\\,##" + tail if size >= 1e5 else "#,##" + tail
        if isinstance(value, str):   # a formula: Excel chooses by the size of what comes out
            return f"[>=10000000]{mark}{body(1e7)};[>=100000]{mark}{body(1e5)};{mark}{body(1)}"
        size = abs(round(float(value), decimals))
        return f"{around(body(size), False)};{around(body(size), True)};{'-' if now.count(';') > 1 else around(tail, False)}"
    core = ("#,##" if grouping == "western" else "") + tail
    return f"{around(core, False)};{around(core, True)}" + (";-" if now.count(";") > 1 else "")


# ------------------------------------------------------------------------------------------ carrying a wish out

NAMES = {"header": "Header rows", "title": "Titles", "totals": "Total rows", "flagged": "Flagged rows", "figures": "Figures", "text": "Text", "row": "Row", "cell": "Cell", "column": "Column", "tab": "Sheet tabs", "sheet": "Sheet", "table": "Tables", "": "Text"}
_WHAT = {"fill": "fill colour", "colour": "text colour", "bold": "bold", "italic": "italics", "underline": "underline", "size": "text size", "font": "font", "width": "width", "wrap": "wrapped text", "align": "alignment", "number": "number format", "borders": "borders",
         "gridlines": "gridlines", "freeze": "frozen top rows", "filter": "filter", "page": "page direction", "hide": "hidden", "rename": "name", "add column": "added"}


def called(code: str) -> str:
    """The name of a colour by its code, "#1F2A44" when it has none."""
    code = code.upper()
    return next((f"{shade}{name}" for shade, table in (("", COLOURS), ("light ", LIGHT), ("dark ", DARK)) for name, c in table.items() if c == code), f"#{code}") if code else "none"


def subject(look: Look) -> str:
    if look.part == "column" and not look.at:
        return "Columns"
    where = f" {look.at.replace(',', ', ')}" if look.at else ""
    return (NAMES[look.part] + "s" if "," in look.at else NAMES[look.part]) + where


def what(look: Look) -> str:
    """"Header rows, fill colour", for the log."""
    if look.do == "add column":
        return "Column added"
    if look.do == "hide":
        return f"{subject(look)} {'hidden' if look.value else 'shown again'}"
    return f"{subject(look)}: {_WHAT[look.do]}"


def value(look: Look) -> str:
    """What a look was set to, in words."""
    v = look.value
    if look.do in ("fill", "colour"):
        return v[1] if v else "none"
    if look.do == "number":
        said = []
        if "decimals" in v:
            said.append(f"{v['decimals'] or 'no'} decimal{'' if v['decimals'] == 1 else 's'}")
        if "grouping" in v:
            said.append({"indian": "Indian commas (4,52,000)", "western": "commas by thousands (452,000)", "none": "no commas"}[v["grouping"]])
        if "symbol" in v:
            said.append("₹ sign" if v["symbol"] else "no ₹ sign")
        if "negative" in v:
            said.append(f"negative figures {'in brackets' if v['negative'] == 'brackets' else 'with a minus sign'}")
        return ", ".join(said)
    if isinstance(v, bool):
        return "yes" if v else "no"
    if look.do == "width":
        return {"wider": "wider", "narrower": "narrower", "fit": "fitted to the text"}.get(str(v), f"{v:g}" if isinstance(v, (int, float)) else str(v))
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


def boxed(cell: Any) -> bool:
    """Whether a cell has a line on its left side; a side that was never set is None."""
    return bool(cell.border.left is not None and cell.border.left.style)


def _light(code: str) -> bool:
    r, g, b = (int(code[i:i + 2], 16) for i in (0, 2, 4))
    return 0.299 * r + 0.587 * g + 0.114 * b > 150


def _repaint(cell: Any, **changes: Any) -> None:
    font = copy.copy(cell.font)
    for name, v in changes.items():
        setattr(font, name, v)
    cell.font = font


def apply(ws: Any, look: Look, found: dict[str, Any]) -> tuple[int, str]:
    """Carry the wish out on one sheet: (how many cells, columns or settings it changed, what was there before in words)."""
    do, v = look.do, look.value
    view = ws.sheet_view
    if look.part == "tab" and do in ("fill", "colour"):
        old = ws.sheet_properties.tabColor
        ws.sheet_properties.tabColor = v[0] if v else None
        return 1, called(str(old.rgb)[-6:]) if old is not None and isinstance(old.rgb, str) else "none"
    if do == "gridlines":
        old, view.showGridLines = view.showGridLines, v
        return 1, "no" if old is False else "yes"
    if do == "freeze":
        old, head = ws.freeze_panes, next((r for r in found["header"] if r <= 12), 1)
        ws.freeze_panes = f"A{head + 1}" if v else None
        return 1, f"above row {re.sub('[^0-9]', '', old)}" if old else "no"
    if do == "filter":
        old = ws.auto_filter.ref
        table = max(found["tables"], key=lambda t: t[3] - t[0], default=None)
        if table is None:
            return 0, ""
        ws.auto_filter.ref = f"{get_column_letter(table[1])}{table[0]}:{get_column_letter(table[2])}{table[3]}" if v else None
        return 1, "yes" if old else "no"
    if do == "page":
        old, ws.page_setup.orientation = ws.page_setup.orientation, v
        return 1, str(old or "portrait")
    if do == "add column":
        return _add_column(ws, str(v), found), ""
    if do in ("width", "hide"):
        if look.at and not re.fullmatch(r"[A-Z]{1,2}(?:,[A-Z]{1,2})*", look.at):
            letters = sorted({get_column_letter(c) for c, _ in columns_called(ws, found, look.at)})
        elif look.at:
            letters = [x for x in look.at.split(",") if column_index_from_string(x) <= ws.max_column]
        else:
            letters = [get_column_letter(c) for c in range(1, ws.max_column + 1) if any(cell.value not in (None, "") for cell in ws[get_column_letter(c)])]
        old = ""
        for letter in letters:
            column = ws.column_dimensions[letter]
            width = column.width or 13.0
            if do == "hide":
                old = old or ("hidden" if column.hidden else "shown")
                column.hidden = bool(v)
                continue
            old = old or f"{width:.0f}"
            column.width = min(120.0, max(4.0, _longest(ws, letter, found) if v == "fit" else width * 1.3 if v == "wider" else width * 0.75 if v == "narrower" else float(v)))
        return len(letters), old
    cells = _cells(ws, look, found)
    cells = [c for c in cells if c.__class__.__name__ != "MergedCell"]
    if do == "number":
        cells = [c for c in cells if number(c.value)]
    old, count = "", 0
    for cell in cells:
        if do == "fill":
            old = old or called(_filled(cell))
            cell.fill = PatternFill("solid", fgColor=v[0]) if v else PatternFill(fill_type=None)
            if not cell.hyperlink and _light(v[0] if v else "FFFFFF") == _light(_ink(cell)):
                _repaint(cell, color=("000000" if _light(v[0] if v else "FFFFFF") else "FFFFFF"))
        elif do == "colour":
            old = old or called(_ink(cell))
            _repaint(cell, color=v[0] if v else "000000")
        elif do in ("bold", "italic"):
            attribute = do[0]
            old = old or ("yes" if getattr(cell.font, attribute) else "no")
            _repaint(cell, **{attribute: bool(v)})
        elif do == "underline":
            old = old or ("yes" if cell.font.u else "no")
            _repaint(cell, u="single" if v else None)
        elif do == "size":
            size = float(cell.font.sz or 11)
            new = max(6.0, size + 2 if v == "bigger" else size - 1 if v == "smaller" else float(v))
            old = old or f"{size:g}"
            _repaint(cell, sz=new)
            height = ws.row_dimensions[cell.row].height
            if height and cell.column == 1 and new > size:
                ws.row_dimensions[cell.row].height = height * new / size
        elif do == "font":
            old = old or str(cell.font.name or "")
            _repaint(cell, name=v, scheme=None)
        elif do in ("wrap", "align"):
            place = copy.copy(cell.alignment) if cell.alignment else Alignment()
            old = old or (("yes" if place.wrap_text else "no") if do == "wrap" else str(place.horizontal or "by content"))
            setattr(place, "wrap_text" if do == "wrap" else "horizontal", v)
            cell.alignment = place
        elif do == "borders":
            old = old or ("yes" if boxed(cell) else "no")
            cell.border = _BOX if v else Border()
        elif do == "number":
            new_format = _format(cell, v)
            if new_format is None:
                continue
            old = old or str(cell.number_format)
            cell.number_format = new_format
        count += 1
    return count, old


def _longest(ws: Any, letter: str, found: dict[str, Any]) -> float:
    inside = {r for head, _, _, end in found["tables"] for r in range(head, end + 1)}
    lengths = [len(f"{c.value:,.2f}" if isinstance(c.value, float) else str(c.value)) for c in ws[letter] if c.value not in (None, "") and c.row in inside]
    return min(max(lengths, default=10) + 2, 80)


def _add_column(ws: Any, name: str, found: dict[str, Any]) -> int:
    """An empty column with this heading at the right of every table, in the style of its neighbour."""
    for table in found["tables"]:
        head, _, last, end = table
        for r in range(head, end + 1):
            beside, cell = ws.cell(r, last), ws.cell(r, last + 1)
            cell._style = copy.copy(beside._style)
            cell.value = name if r == head else None
        letter = get_column_letter(last + 1)
        ws.column_dimensions[letter].width = max(ws.column_dimensions[letter].width or 0, len(name) + 4, 24)
        table[2] = last + 1
    return len(found["tables"])


def relink(book: Any, old: str, new: str) -> None:
    """Links to a sheet follow it when it gets another name."""
    for ws in book:
        for row in ws.iter_rows():
            for cell in row:
                link = cell.hyperlink
                for part in ("target", "location"):
                    held = getattr(link, part, None) if link else None
                    if held and f"'{old}'!" in held:
                        setattr(link, part, held.replace(f"'{old}'!", f"'{new}'!"))


def sheet_name(wanted: str, taken: Sequence[str]) -> str:
    """A name Excel accepts, that no other sheet has."""
    name = re.sub(r"[\[\]:*?/\\]", " ", wanted).strip(" '")[:31].strip() or "Sheet"
    free, n = name, 2
    while free.casefold() in {t.casefold() for t in taken}:
        free, n = f"{name[:27]} ({n})", n + 1
    return free


def _snapshot(ws: Any) -> tuple[Any, ...]:
    """How a sheet looks, to tell whether carrying a look out once more would still change it."""
    cells = tuple((c.coordinate, str(c.fill.fgColor.rgb) if c.fill.fill_type else "", str(c.font.color.rgb) if c.font.color is not None else "", c.font.b, c.font.i, c.font.u, c.font.sz, c.font.name, c.number_format,
                   c.border.left.style, c.alignment.wrap_text, c.alignment.horizontal) for row in ws.iter_rows() for c in row if c.value is not None)
    widths = tuple(sorted((k, d.width, d.hidden) for k, d in ws.column_dimensions.items()))
    return cells, widths, ws.freeze_panes, ws.auto_filter.ref, ws.sheet_view.showGridLines, ws.page_setup.orientation, str(ws.sheet_properties.tabColor)


def dress(path: Any, wished: Sequence[Look]) -> tuple[list[str], list[str]]:
    """Carry looks out on a saved workbook and read it back: (what was done and is there, what is not)."""
    if not wished:
        return [], []
    book = load_workbook(path)
    changed = [0] * len(wished)
    for ws in book:
        for n, look in enumerate(wished):
            if not look.sheets or ws.title in look.sheets:
                changed[n] += apply(ws, look, roles(ws))[0]
    book.save(path)
    again = load_workbook(path)
    done: list[str] = []
    not_done: list[str] = []
    for n, look in enumerate(wished):
        holds = changed[n] > 0
        if holds and not (look.do in ("size", "width") and isinstance(look.value, str)):   # "bigger" would grow once more
            for ws in again:
                if look.sheets and ws.title not in look.sheets:
                    continue
                before = _snapshot(ws)
                apply(ws, look, roles(ws))
                holds = holds and _snapshot(ws) == before   # a look that is there already changes nothing
        (done if holds else not_done).append(f"{what(look)}: {value(look)}")
    return done, not_done
