"""The workbook of a full review: an index, one sheet for each procedure, and what was not done and why.

Every row with a figure ends with the client's file and the row (or page and line) the figure comes from. Before the workbook is
handed over it is read again: a figure without a source, or a source whose cell holds something else, is reported as a fault.
Text from the client's files is written as text, never as a formula.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .procedures import EXCEPTION_COLUMNS, Procedure
from .readers import num

INDEX, NOT_DONE, LOG = "Index", "Not done and why", "Revision log"
_LINE = Side(style="thin", color="B8C0CC")
_BOX = Border(left=_LINE, right=_LINE, top=_LINE, bottom=_LINE)
_HEAD, _FLAG, _OPEN = PatternFill("solid", fgColor="1F2A44"), PatternFill("solid", fgColor="FFF2CC"), PatternFill("solid", fgColor="FBE5E1")
_MONEY = "#,##0.00;(#,##0.00);-"
_REF = re.compile(r"^(?P<sheet>.*)!(?P<column>[A-Z]{1,3})(?P<row>\d+)$")
_ROWS = re.compile(r"^(?P<sheet>.*), rows? (?P<rows>[\d, ]+(?:to \d+)?)$")


# ------------------------------------------------------------------------------------------ where a figure comes from

class Sources:
    """The references the procedures carry ("ledger.xlsx › March!C12", "ledger.xlsx › March, rows 3 to 9") as a file and a place in it."""

    def __init__(self, review: Any) -> None:
        self.grids = review.data.sheets
        files = sorted({source for source, _ in self.grids} | {p.file for p in getattr(review, "parts", ())}, key=len, reverse=True)
        self.split = re.compile(r";\s+(?=(?:" + "|".join(map(re.escape, files)) + r") › )") if files else re.compile(r"(?!)")

    def _place(self, source: str, sheet: str, row: int) -> str:
        where = getattr(self.grids.get((source, sheet)) or [], "where", None)
        if where and 0 < row <= len(where):
            return where[row - 1]
        return f"row {row}"

    def read(self, src: str) -> tuple[str, str]:
        """(source file, sheet and row) for the last two columns of a line."""
        places: dict[str, list[str]] = {}
        cells: dict[tuple[str, str, int], list[str]] = {}
        order: list[tuple[str, Any]] = []
        for one in filter(None, self.split.split(src)):
            source, _, rest = one.partition(" › ")
            cell = _REF.match(rest)
            if cell:
                key = (source, cell["sheet"], int(cell["row"]))
                if key not in cells:
                    order.append((source, key))
                cells.setdefault(key, []).append(f"{cell['column']}{cell['row']}")
                continue
            order.append((source, rest))
        for source, what in order:
            if isinstance(what, tuple):
                _, sheet, row = what
                place = self._place(source, sheet, row)
                plain = place.startswith("row ")
                text = f"{sheet.strip()}, {place} ({', '.join(sorted(set(cells[what]), key=lambda c: (len(c), c)))})" if plain else place
            else:
                text = self._range(source, what)
            if text not in places.setdefault(source, []):
                places[source].append(text)
        if len(places) == 1:
            source, texts = next(iter(places.items()))
            return source, "; ".join(texts)
        return "; ".join(places), "; ".join(f"{source}: {', '.join(texts)}" for source, texts in places.items())

    def _range(self, source: str, rest: str) -> str:
        found = _ROWS.match(rest)
        where = getattr(self.grids.get((source, found["sheet"])) or [], "where", None) if found else None
        if not found or not where:
            return rest or "whole file"
        rows = [int(n) for n in re.findall(r"\d+", found["rows"])]
        first, last = self._place(source, found["sheet"], rows[0]), self._place(source, found["sheet"], rows[-1])
        return first if first == last else f"{first} to {last}"

    def value(self, one: str) -> tuple[bool, Any]:
        """(whether the reference is a single cell, what that cell holds)."""
        source, _, rest = one.partition(" › ")
        cell = _REF.match(rest)
        grid = self.grids.get((source, cell["sheet"])) if cell else None
        if not cell or grid is None:
            return False, None
        column = 0
        for letter in cell["column"]:
            column = column * 26 + ord(letter) - 64
        row = grid[int(cell["row"]) - 1] if int(cell["row"]) <= len(grid) else []
        return True, row[column - 1] if column <= len(row) else None


# ------------------------------------------------------------------------------------------ writing

class _Page:
    def __init__(self, book: Workbook, name: str, at: int | None = None) -> None:
        self.sheet = book.create_sheet(name, at)
        self.row = 1
        self.sheet.sheet_view.showGridLines = False
        self.widths: dict[int, float] = {}

    def put(self, column: int, value: Any, *, bold: bool = False, colour: str = "000000", size: int = 10, fill: Any = None, box: bool = False, wrap: bool = False,
            number: str | None = None, link: str | None = None, row: int | None = None) -> Any:
        cell = self.sheet.cell(row or self.row, column)
        if isinstance(value, bool):
            value = "Yes" if value else "No"
        elif isinstance(value, (int, float)):
            value = None if value != value or value in (float("inf"), float("-inf")) else round(float(value), 4) if isinstance(value, float) else int(value)
        elif isinstance(value, (dt.date, dt.datetime)):
            value = f"{value:%d/%m/%Y}"
        elif value is not None:
            value = ILLEGAL_CHARACTERS_RE.sub("", str(value))[:32000]
        cell.value = value
        if isinstance(value, str):
            cell.data_type = "s"   # "=2+3" in a client's narration stays the words it is
            cell.quotePrefix = value[:1] in "=+-@"
        elif value is not None:
            cell.number_format = number or (_MONEY if isinstance(value, float) else "0")
        cell.font = Font(bold=bold, color="0563C1" if link else colour, size=size, underline="single" if link else None)
        if link:
            cell.hyperlink = f"#'{link}'!A1"
        if fill:
            cell.fill = fill
        if box:
            cell.border = _BOX
        cell.alignment = Alignment(wrap_text=wrap, vertical="top", horizontal=None if isinstance(value, str) or value is None else "right")
        return cell

    def line(self, text: str, *, bold: bool = False, size: int = 10, colour: str = "000000", across: int = 8) -> None:
        self.put(1, text, bold=bold, size=size, colour=colour, wrap=True)
        if len(text) > 60:
            self.sheet.merge_cells(start_row=self.row, start_column=1, end_row=self.row, end_column=across)
            self.sheet.row_dimensions[self.row].height = 13.5 * (1 + sum(len(x) // 135 for x in text.split("\n")) + text.count("\n"))
        self.row += 1

    def table(self, columns: list[str], rows: list[list[Any]], fills: dict[int, Any] | None = None, links: dict[int, str] | None = None, counts: tuple[int, ...] = ()) -> tuple[int, int]:
        """The rows under their headings; returns the first and last row. ``counts``: columns (from 1) that are numbers of things, not money."""
        for c, name in enumerate(columns, 1):
            self.put(c, name, bold=True, colour="FFFFFF", fill=_HEAD, box=True, wrap=True)
            self.widths[c] = max(self.widths.get(c, 0), min(max(len(name) * 0.9, 11), 30))
        self.row += 1
        first = self.row
        for n, values in enumerate(rows):
            for c in range(1, len(columns) + 1):
                value = values[c - 1] if c <= len(values) else None
                heading = len([v for v in values if v not in (None, "")]) == 1 and c == 1 and len(columns) > 3
                cell = self.put(c, value, box=True, wrap=isinstance(value, str) and len(value) > 24, fill=(fills or {}).get(n), bold=heading,
                                number="0" if c in counts else None, link=(links or {}).get(n) if c == 1 else None)
                shown = f"{value:,.2f}" if isinstance(value, float) else str(value if value is not None else "")
                self.widths[c] = max(self.widths.get(c, 0), min(len(shown) + 2 if cell.value is not None else 0, 62 if c == 1 else 48))
            self.row += 1
        return first, self.row - 1

    def finish(self) -> None:
        for c, width in self.widths.items():
            self.sheet.column_dimensions[get_column_letter(c)].width = max(width, 10)
        self.sheet.page_setup.orientation, self.sheet.page_setup.fitToWidth, self.sheet.page_setup.fitToHeight = "landscape", 1, 0
        self.sheet.sheet_properties.pageSetUpPr.fitToPage = True


_SPELT_OUT = 40   # findings written out in words; a table holds every one of them
SOURCE_COLUMNS = ["Source file", "Sheet and row"]


def _with_sources(rows: list[list[Any]], width: int, sources: Sources) -> list[list[Any]]:
    out = []
    for row in rows:
        values = [None if isinstance(v, float) and v != v else float(v) if isinstance(v, float) else v for v in row]
        out.append([*values, *[None] * (width - len(values)), *(sources.read(getattr(row, "src", "")) if getattr(row, "src", "") else ("", ""))])
    return out


Placed = dict[tuple[str, int], tuple[Procedure, Any, list[str]]]


def _procedure(page: _Page, p: Procedure, sources: Sources, placed: Placed) -> None:
    page.line(p.title, bold=True, size=12)
    held = p.table if isinstance(p.table, tuple) else (p.table,)
    names = [f"{t.source} › {t.name.strip()}" for t in held if t is not None and hasattr(t, "source")]
    if names and not all(n in p.title or n.split(" › ")[0] in p.title for n in names):
        page.line("; ".join(names), colour="5B6470")
    matters = [f for f in p.findings if is_matter(f)]
    fine = [str(f) for f in p.findings if not is_matter(f)]
    if p.answer:
        page.line(re.sub(r"\*\*", "", p.answer))
    for text in fine:
        page.line(text)
    if matters:
        page.line(f"Matters to follow up: {len(matters)}", bold=True, colour="9C2A10")
        for n, f in enumerate(matters[:_SPELT_OUT], 1):
            page.line(f"{n}. {f}")
        if len(matters) > _SPELT_OUT:
            page.line(f"… and {len(matters) - _SPELT_OUT} more, each on its own line in the tables below.")
    elif p.clear or not p.answer and not fine and p.covers:
        page.line(p.clear or "Nothing wrong was found.")
    for why in dict.fromkeys(map(str, p.unable.values())):
        page.line(f"Not done: {why}.", colour="9C2A10")
    if p.basis:
        page.line(f"How it was worked out: {p.basis}", colour="5B6470")
    for text in p.limits:
        page.line(f"Limitation: {text}", colour="9C2A10")
    width = len(p.columns)
    if p.rows:
        flag = p.columns.index("Flag") if "Flag" in p.columns else None
        rows = _with_sources(p.rows, width, sources)
        fills = {n: _FLAG for n, r in enumerate(rows) if flag is not None and str(r[flag] or "").startswith("Above")}
        first, _ = page.table([*p.columns, *SOURCE_COLUMNS], rows, fills)
        placed.update({(page.sheet.title, first + n): (p, row, p.columns) for n, row in enumerate(p.rows)})
    if p.exceptions:
        page.row += 1
        page.line(f"Every exception ({len(p.exceptions)})", bold=True)
        first, _ = page.table([*EXCEPTION_COLUMNS, *SOURCE_COLUMNS], _with_sources(p.exceptions, len(EXCEPTION_COLUMNS), sources))
        placed.update({(page.sheet.title, first + n): (p, row, EXCEPTION_COLUMNS) for n, row in enumerate(p.exceptions)})
    page.row += 2


def is_matter(finding: str) -> bool:
    """Some checks also say among their findings what is in order ("The tax matches the rate on all 24 invoices")."""
    return not re.match(r"^(?:Every invoice is\b|The tax matches the rate on all\b)", str(finding))


def write(review: Any, path: Path, missing: Callable[[], list[str]]) -> list[str]:
    """Write the pack to ``path`` and read it again. Returns what is wrong with it: nothing, when all is well."""
    book = Workbook()
    book.remove(book.active)
    review.placed.clear()
    write_sheets(book, review, review.groups, missing)
    book.active = 0
    book.save(path)
    review.sheets, review.sections = book.sheetnames, []
    return check(path, review, Sources(review))


def write_sheets(book: Workbook, review: Any, keys: Iterable[str], missing: Callable[[], list[str]] | None) -> list[str]:
    """Write the sheets of these checks into the workbook, each in the place of the sheet it replaces or in the order of the catalogue. With
    ``missing`` the index and the sheet of what was not done are written as well. Returns the names of the sheets written."""
    from .full_review import SHEET, WHAT
    order, sources, written = [INDEX, *SHEET.values()], Sources(review), []

    def place(name: str) -> _Page:
        at = len(book.sheetnames)
        if name in book.sheetnames:
            at = book.sheetnames.index(name)
            book.remove(book[name])
        elif name == INDEX:
            at = 0
        elif name in order:
            before = [book.sheetnames.index(n) for n in order[:order.index(name)] if n in book.sheetnames]
            at = max(before) + 1 if before else at
        written.append(name)
        return _Page(book, name, at)
    for key in keys:
        page = place(SHEET[key])
        for spot in [s for s in review.placed if s[0] == SHEET[key]]:
            del review.placed[spot]
        page.line(SHEET[key], bold=True, size=14)
        page.line(" · ".join(x for x in (review.client, review.period) if x) or "Client files", colour="5B6470")
        if missing or INDEX in book.sheetnames:
            page.put(1, "Back to the index", link=INDEX)
        page.row += 2
        for p in review.groups[key]:
            _procedure(page, p, sources, review.placed)
        page.finish()
    if missing:
        _not_done(place(NOT_DONE), review)
        _index(place(INDEX), review, missing(), SHEET, WHAT)
    return written


LOG_COLUMNS = ["No.", "By", "When", "What you said", "Why", "Evidence", "What changed", "Where", "Old value", "New value"]
_ONCE_CALLED = {"Date": "When"}      # a workbook changed before the log named who and why


def read_log(book: Workbook, name: str = LOG) -> list[list[Any]]:
    """The lines of the revision log as they stand in the workbook, in the order of LOG_COLUMNS; what an older log does not tell is None."""
    if name not in book.sheetnames:
        return []
    rows = list(book[name].iter_rows(values_only=True))
    for n, row in enumerate(rows):
        heads = [_ONCE_CALLED.get(v, v) if isinstance(v, str) else v for v in row]
        if heads[0] == "No." and "What changed" in heads:
            return [[r[heads.index(c)] if c in heads else None for c in LOG_COLUMNS] for r in rows[n + 1:] if any(v not in (None, "") for v in r)]
    return []


def write_log(book: Workbook, lines: Sequence[Sequence[Any]]) -> None:
    """The revision log, always the last sheet: every line there was, and the new ones. A line that was written is never changed."""
    held = [*read_log(book), *map(list, lines)]
    if LOG in book.sheetnames:
        book.remove(book[LOG])
    page = _Page(book, LOG)
    page.line(LOG, bold=True, size=14)
    page.line("Every change made to this workbook after it was first written: by whom, when and why. The client's own files are never changed.", colour="5B6470")
    if INDEX in book.sheetnames:
        page.put(1, "Back to the index", link=INDEX)
        page.row += 1
    page.row += 1
    page.table(LOG_COLUMNS, [[n, *line[1:]] for n, line in enumerate(held, 1)], counts=(1,))
    page.finish()
    page.sheet.freeze_panes = f"A{page.row - len(held)}"
    if INDEX in book.sheetnames:
        index = book[INDEX]
        last = next((c.row for c in index["A"] if c.value == NOT_DONE and c.hyperlink), None)
        if last and index.cell(last + 1, 1).value in (None, "", LOG):
            home = _Page.__new__(_Page)
            home.sheet, home.row, home.widths = index, last + 1, {}
            home.put(1, LOG, link=LOG)
            home.put(2, f"{len(held)} line(s)")


def _index(page: _Page, review: Any, left: list[str], sheet: dict[str, str], what: dict[str, str]) -> None:
    page.line("Audit working papers: index", bold=True, size=16)
    for label, value in (("Client", review.client or "Not named in the files"), ("Period", review.period or "Not named in the files"), ("What was asked", review.asked_for.strip()[:300]),
                         ("Large change means", str(review.limits) + ("" if review.limits.stated else " (the usual limits)")),
                         ("Status", "Completed: every check that applies to these files was made." if not left else f"Not finished: {len(left)} point{'s' if len(left) != 1 else ''} still open, listed below.")):
        page.put(1, label, bold=True)
        page.put(2, value, wrap=True, fill=None if label != "Status" or not left else _OPEN)
        page.sheet.merge_cells(start_row=page.row, start_column=2, end_row=page.row, end_column=5)
        if len(str(value)) > 110:
            page.sheet.row_dimensions[page.row].height = 13.5 * (1 + len(str(value)) // 110)
        page.row += 1
    page.row += 1
    if left:
        page.line("Still open", bold=True, size=12, across=5)
        for n, text in enumerate(left, 1):
            page.line(f"{n}. {text}", across=5)
        page.row += 1
    page.line("Checks made", bold=True, size=12)
    rows, links = [], {}
    for n, (key, found) in enumerate(review.groups.items()):
        files = list(dict.fromkeys(f for p in found for f in _files_of(p, review)))
        matters = sum(is_matter(f) for p in found for f in p.findings)
        rows.append([sheet[key], what[key], ", ".join(files), matters, "Partly: see the sheet" if any(not _is_absent(w) for p in found for w in p.unable.values()) else "Done"])
        links[n] = sheet[key]
    page.table(["Sheet", "What was done", "On which files", "Matters", "Result"], rows, links=links, counts=(4,))
    page.row += 1
    page.line("The files", bold=True, size=12)
    rows = [[p.called, (p.kind[:1].upper() + p.kind[1:]) if p.kind else "Not recognised", ", ".join(sheet[k] for k in review.groups if k in p.done) or "None: see Not done and why"] for p in review.parts]
    rows += [[name, f"Second copy of {first}", "Tested once"] for name, first in review.copies.items()]
    page.table(["File and sheet", "What it is", "Checks made on it"], rows)
    page.row += 1
    page.put(1, NOT_DONE, link=NOT_DONE)
    page.put(2, f"{len(review.gaps)} line(s)")
    page.row += 3   # the line between is for the revision log
    for c, role in enumerate(("Prepared by", "Reviewed by"), 1):
        page.put(c, role, bold=True)
        page.put(c, "Name:", row=page.row + 1)
        page.put(c, "Date:", row=page.row + 2)
    page.finish()
    page.sheet.column_dimensions["A"].width = max(page.widths.get(1, 0), 26)
    page.sheet.column_dimensions["B"].width = 58
    page.sheet.freeze_panes = "A2"


def _is_absent(why: Any) -> bool:
    from .procedures import Absent
    return isinstance(why, Absent)


def _files_of(p: Procedure, review: Any) -> list[str]:
    held = p.table if isinstance(p.table, tuple) else (p.table,)
    return [x for x in (getattr(t, "source", None) or getattr(t, "file", None) for t in held if t is not None) if x]


def _not_done(page: _Page, review: Any) -> None:
    page.line(NOT_DONE, bold=True, size=14)
    page.line("“Still open” applies to these files and has to be settled before the review is finished. “Does not apply” is listed so that nothing is left out in silence.", colour="5B6470")
    page.put(1, "Back to the index", link=INDEX)
    page.row += 2
    rows = [[g.what, g.file, g.why[:1].upper() + g.why[1:], "Still open" if g.applies else "Does not apply"] for g in review.gaps]
    if rows:
        page.table(["What", "File", "Why", "Status"], rows, fills={n: _OPEN for n, g in enumerate(review.gaps) if g.applies})
    else:
        page.line("Everything was done.")
    page.finish()


# ------------------------------------------------------------------------------------------ reading it again

def check(path: Path, review: Any, sources: Sources) -> list[str]:
    """Faults of the finished workbook: a line with a figure and no source, a source cell that holds another figure, a sheet that is missing."""
    from .full_review import SHEET
    faults: list[str] = []
    for key, found in review.groups.items():
        unsourced = wrong = 0
        example = ""
        for p in found:
            for row in [*p.rows, *p.exceptions]:
                figures = [float(v) for v in row if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v]
                src = getattr(row, "src", "")
                if figures and not src:
                    unsourced += 1
                    example = example or f"{p.title}: {row[0]}"
                for one in filter(None, sources.split.split(src)):
                    single, held = sources.value(one)
                    held = num(held) if single else None
                    if held is not None and figures and not any(abs(abs(held) - abs(f)) <= max(0.011, abs(held) * 1e-6) for f in figures) and p.kind not in ("ratios",):
                        wrong += 1
                        example = example or f"{p.title}: {row[0]}"
        if unsourced:
            faults.append(f"{unsourced} line(s) of {SHEET[key]} show a figure without its source (first: {example})")
        if wrong:
            faults.append(f"{wrong} source reference(s) of {SHEET[key]} point to a cell with another figure (first: {example})")
    book = load_workbook(path, read_only=True)
    lacking = [SHEET[k] for k in review.groups if SHEET[k] not in book.sheetnames] + [s for s in (INDEX, NOT_DONE) if s not in book.sheetnames]
    book.close()
    return faults + [f"the sheet {name} is missing" for name in lacking]
