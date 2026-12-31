"""Helpers the model's programs may use (copied into the sandbox next to readers.py), so it spends its effort on the audit, not on openpyxl details.

They only read and lay out; what goes in the working paper is decided by the program the model writes.
"""

from __future__ import annotations

import re
from typing import Any

import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

try:  # inside the sandbox this file sits next to readers.py; inside the app it is part of the package
    from readers import Fig, inputs, num  # noqa: F401  (re-exported for the programs)
except ImportError:
    from .readers import Fig, inputs, num  # noqa: F401

_THIN = Side(style="thin", color="8A93A3")
_BOX = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_HEAD = PatternFill("solid", fgColor="1F2A44")


_REPORT = {"figures": [], "checks": []}


def _dump() -> None:
    Path("output").mkdir(exist_ok=True)
    Path("output/report.json").write_text(json.dumps(_REPORT, indent=1, default=str), encoding="utf-8")


def report(label: str, value: Any) -> None:
    """Record a key figure the working paper relies on, e.g. report("Listing total", t.total("NET"))."""
    _REPORT["figures"].append({"label": label, "value": float(value) if num(value) is not None else str(value),
                               "source": getattr(value, "src", "")})
    print(f"{label}: {value:,.2f}" if num(value) is not None else f"{label}: {value}")
    _dump()


def check(label: str, a: Any, b: Any, tolerance: float = 1.0) -> bool:
    """Record a tie-out, e.g. check("Ageing equals listing", sum_of_buckets, t.total("NET"))."""
    ok = num(a) is not None and num(b) is not None and abs(num(a) - num(b)) <= tolerance
    _REPORT["checks"].append({"label": label, "a": num(a), "b": num(b), "ok": ok})
    _dump()
    return ok


class Book:
    """A workbook built sheet by sheet. Formulas are written as text starting with "=", e.g. "=C5-B5"."""

    def __init__(self) -> None:
        self.book = Workbook()
        self.book.remove(self.book.active)
        self.sheet = None
        self.row = 1

    @classmethod
    def open(cls, path: str) -> "Book":
        """An existing workbook, to add sheets to."""
        from openpyxl import load_workbook
        b = cls()
        b.book = load_workbook(path)
        return b

    def new_sheet(self, title: str, heading_lines: list[str] = (), first: bool = False) -> None:
        name, n = title[:31], 2
        while name in self.book.sheetnames:
            name, n = f"{title[:28]} ({n})", n + 1
        self.sheet = self.book.create_sheet(name, 0 if first else None)
        self.row = 1
        for number, line in enumerate(heading_lines):
            self.sheet.cell(self.row, 1, line).font = Font(bold=True, size=12 if number == 0 else 11)
            self.row += 1
        self.row += bool(heading_lines)

    def text(self, line: str, bold: bool = False) -> int:
        """Write a line of text in column A. Returns its row number."""
        self.sheet.cell(self.row, 1, line).font = Font(bold=bold)
        self.sheet.cell(self.row, 1).alignment = Alignment(wrap_text=False)
        self.row += 1
        return self.row - 1

    def table(self, columns: list[str], data: list[list[Any]], widths: list[int] | None = None,
              money_columns: list[int] = (), total: bool = False) -> tuple[int, int]:
        """A bordered table with a header row. ``money_columns`` are 1-based column numbers shown as #,##0.00.
        total=True adds a "Total" row with a SUM formula under each money column.
        Returns (first data row, last data row) so later formulas can refer to the rows, e.g. f"=SUM(C{first}:C{last})"."""
        data = [list(r.values()) if isinstance(r, dict) else list(r) for r in data]
        # the columns that hold amounts, with any the program named (it sometimes names the label column instead)
        money_columns = sorted(set(money_columns) | {c for c in range(2, len(columns) + 1)
                             if any(isinstance(r[c - 1], (int, float)) and not isinstance(r[c - 1], bool)
                                    for r in data if c - 1 < len(r))
                             and "%" not in str(columns[c - 1]) and "rate" not in str(columns[c - 1]).lower()})
        if total and data:
            start, end = self.row + 1, self.row + len(data)
            data.append(["Total"] + [f"=SUM({get_column_letter(c)}{start}:{get_column_letter(c)}{end})" if c in money_columns else None
                                     for c in range(2, len(columns) + 1)])
        for c, name in enumerate(columns, 1):
            cell = self.sheet.cell(self.row, c, name)
            cell.font, cell.fill, cell.border = Font(bold=True, color="FFFFFF"), _HEAD, _BOX
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        first = self.row + 1
        for r, values in enumerate(data, first):
            for c in range(1, len(columns) + 1):
                value = values[c - 1] if c - 1 < len(values) else None
                if isinstance(value, str) and value.startswith("=") and "{r}" in value:
                    value = value.replace("{r}", str(r))  # "=C{r}-B{r}" refers to the row it is written on
                cell = self.sheet.cell(r, c, value)
                cell.border = _BOX
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if c in money_columns:
                    cell.number_format = "#,##0.00"
                if "%" in str(columns[c - 1]) or "percent" in str(columns[c - 1]).lower():
                    cell.number_format = "0.00%"
                if isinstance(value, float):
                    if getattr(value, "src", ""):  # where the figure was taken from, as an auditor's source reference
                        cell.comment = Comment(f"Source: {value.src}", "GenesisAI", width=320, height=60)
                    value = float(value)
                    cell.value = value
                if isinstance(value, str) and value.startswith("=SUM"):
                    cell.font = Font(bold=True)
        last = first + len(data) - 1
        for c, width in enumerate(widths or [max(12, min(45, len(str(n)) + 6)) for n in columns], 1):
            if (self.sheet.column_dimensions[get_column_letter(c)].width or 0) < width:
                self.sheet.column_dimensions[get_column_letter(c)].width = width
        self.row = last + 2
        return first, last

    def statement_analysis(self, fs, title: str = "") -> tuple[int, int]:
        """One row per line of a statement: previous year, current year, variance and % change as live formulas.
        Lines with no figure in either year are left out. Returns (first data row, last data row)."""
        if getattr(fs, "kind", "") != "statement":
            raise TypeError(f"b.statement_analysis needs a statement from data.statement(...); {getattr(fs, 'name', fs)!r} "
                            "is a listing. Use b.table(...) with t.total / t.largest / t.group for a listing.")
        unit = re.sub(r"^\(?\s*all amounts\s*", "", fs.unit or "", flags=re.I).strip(" ()") or "as shown"
        self.text(title or f"{fs.name.strip()}: current year against previous year ({unit})", bold=True)
        first, rows = self.row + 1, []
        seen: dict[str, int] = {}
        for line in fs.lines:
            seen[line.label.casefold()] = seen.get(line.label.casefold(), 0) + 1
        for line in fs.lines:
            cy, py = line.values.get(fs.current), line.values.get(fs.previous)
            if cy is None and py is None:
                continue
            n = first + len(rows)
            label = line.label
            if seen[label.casefold()] > 1 and line.section:  # "(i) Borrowings" twice: say which grouping each is
                parts = line.section.split(" › ")
                label += f" ({next((x for x in parts if re.search(r'current', x, re.I)), parts[-1])})"
            rows.append([label, py or 0, cy or 0, f"=C{n}-B{n}", f"=IF(B{n}=0,0,D{n}/B{n})"])
        return self.table(["Particulars", f"Previous year {fs.previous}", f"Current year {fs.current}", "Variance", "% Change"],
                          rows, widths=[60, 18, 18, 18, 12], money_columns=[2, 3, 4])

    def crosschecks(self, results: list[dict]) -> tuple[int, int]:
        """A table of data.crosscheck(...) or data.casting(...) results, each row with where it was found."""
        rows = []
        for x in results:
            if "where" in x and not x["agrees"] and not x.get("discrepancy", True):
                continue  # the same name with another figure: a part of the balance (e.g. related parties), not a difference
            if "where" in x:
                rows.append([x["label"], x["where"], x["period"], float(x["statement"]), float(x["found"]),
                             "Agrees" + (f" ({x['note']})" if x.get("note") else "") if x["agrees"] else "Differs"])
            else:
                rows.append([x["line"], f"{x['lines']} lines added", x["period"], float(x["stated"]), float(x["added"]),
                             "Agrees" if x["agrees"] else "Differs"])
        if not rows:
            self.text("No other place in the files shows this figure, so there was nothing to agree it with.")
            return self.row, self.row
        return self.table(["Particulars", "Where", "Period", "Per statement", "Found / re-added", "Result"], rows,
                          widths=[45, 40, 10, 16, 16, 22], money_columns=[4, 5])

    def procedure(self, p) -> tuple[int, int]:
        """One result of data.procedures(): its title, what it worked out, and what it shows."""
        self.text(p.title, bold=True)
        if getattr(p, "basis", ""):
            self.text(f"Basis: {p.basis}")
        for text in getattr(p, "limits", ()):
            self.text(f"Limitation: {text}")
        rows = [[None if isinstance(v, float) and v != v else v for v in r] for r in p.rows]
        first, last = self.table(p.columns, rows, money_columns=p.money_columns,
                                 widths=[60] + [18] * (len(p.columns) - 1))
        self.text("Result: " + ("nothing to follow up." if not p.findings else f"{len(p.findings)} matter(s) to follow up."),
                  bold=True)
        for n, line in enumerate(p.findings, 1):
            self.text(f"{n}. {line}")
        self.row += 1
        return first, last

    def sign_off(self, roles: list[str] = ("Prepared By", "Reviewed By", "Reviewed By", "Partner", "EQCR Partner")) -> None:
        """The sign-off block at the end of a sheet: each role with a blank name and date."""
        self.row += 1
        for c, role in enumerate(roles, 1):
            self.sheet.cell(self.row, c, role).font = Font(bold=True)
            self.sheet.cell(self.row + 1, c, "Name:")
            self.sheet.cell(self.row + 2, c, "Date:")
        self.row += 4

    def save(self, path: str = "output/workpaper.xlsx") -> None:
        for sheet in self.book:  # amounts without a format of their own get thousands separators and two decimals
            for row in sheet.iter_rows():
                for cell in row:
                    if isinstance(cell.value, float) and cell.number_format == "General":
                        cell.number_format = "#,##0.00"
        self.book.save(path)


GUIDE = '''Helpers available: `from wp import inputs, num, Book, report, check`. Only these exist; call nothing else.
The client's files can be laid out in any way. Find what you need by name with the helpers; never guess a sheet,
column or line name: use the exact names shown in INPUTS and ROWS below.
READING
- data = inputs()                            # every sheet of every input file
  data.client, data.period                    # the entity's name and the period, for headings
- fs = data.statement("Balance Sheet")        # a statement, by sheet name or by what it is ("Profit and Loss", "BS")
  fs.get(label), fs.get(label, "previous")    # a line's figure; section=... when a label appears twice
  fs.current, fs.previous, fs.lines           # period names ("2026"); lines have .label, .section, .values {period: number}
- t = data.table(name)                        # a listing (one record per row), when INPUTS shows one
  t.columns, t.records, t.key, t.total(column), t.largest(column, n), t.group(by, column)
- rows = data.search(words, follow=0)         # rows of ANY sheet (notes, schedules, trial balance) matching the words;
                                              # follow=n also returns the n rows under each match (a heading's table)
  rows = data.rows(sheet, start, end)         # the rows of a sheet, numbered as in Excel
  row.label, row.number, row.sheet, row.heading, row.value("B")  # value by column letter, as shown in ROWS
- bd = data.breakdown(words, fs.name, of=line) # a note's table (an ageing, a breakup) under a heading with those words:
                                              # bd.rows are its lines without its own total; bd.current and
                                              # bd.previous are the letters of the columns for the two years
- data.crosscheck(label, statement)           # where else that line's figures appear and whether they agree
- data.casting(statement)                     # every "Total" line of a statement added up again
- num(value) turns a cell value into a float, or None.
WRITING
- b = Book(); b.new_sheet(title, ["{firm}", "{what_it_is}", data.client, data.period])
- b.text(part title, bold=True) before each table.
- first, last = b.table(columns, rows, money_columns=[2, 3], total=False)   # rows are lists; a cell may be a formula.
  In a formula, {r} stands for the row the cell is on: "=C{r}-B{r}" (a plain string, not an f-string) is the
  difference of that row. Use it rather than counting rows. total=True adds a Total row.
- Show the current and the previous year only, unless the request asks for more years.
- b.statement_analysis(fs)                    # a whole statement line by line, with variance and % change
- b.crosschecks(results)                      # a table of data.crosscheck(...) or data.casting(...) results
- b.sign_off() at the end of each sheet; report(label, value) for key figures; check(label, a, b) for tie-outs; b.save().

{example}'''


EXAMPLE_STATEMENTS = 'EXAMPLE (the pattern only. Every name in <angle brackets> must be replaced by a name shown in INPUTS or ROWS.)\n```python\nfrom wp import inputs, num, Book, report, check\n\ndata = inputs()\nfs = data.statement("Balance Sheet")\narea = "<the line of the account named in the request>"\nb = Book()\nb.new_sheet("<account>", ["{firm}", "{what_it_is}", data.client, data.period])\n\nb.text(f"Trend analysis ({fs.unit})", bold=True)\nb.table(["Particulars", f"Previous year {fs.previous}", f"Current year {fs.current}", "Variance", "% Change"],\n        [[area, fs.get(area, "previous"), fs.get(area), "=C{r}-B{r}", "=IF(B{r}=0,0,D{r}/B{r})"]], money_columns=[2, 3, 4])\n\n# A breakdown kept in a note or schedule: data.breakdown finds the table, its columns for the two years, and leaves\n# out its own total (total=True adds one).\nbd = data.breakdown("<breakdown named in the request> <account>", fs.name, of=area)\nb.text(f"<breakdown> (as per {bd.heading.sheet})", bold=True)\nfirst, last = b.table(["Particulars", f"Current year {fs.current}", f"Previous year {fs.previous}"],\n                      [[x.label, x.value(bd.current), x.value(bd.previous)] for x in bd.rows],\n                      money_columns=[2, 3], total=True)\ncheck("<breakdown> adds up to the balance sheet", sum(x.value(bd.current) or 0 for x in bd.rows), fs.get(area))\n\nb.text("Agreement with the rest of the file", bold=True)\nb.crosschecks(data.crosscheck(area, fs.name))\nb.sign_off()\n\npl = data.statement("Profit and Loss")       # when the request asks to analyse a statement: a sheet of its own\nb.new_sheet("P&L analysis", ["{firm}", "{what_it_is}", data.client, data.period])\nb.statement_analysis(pl)\nb.sign_off()\n\nreport(area, fs.get(area))\nb.save()\n```'
EXAMPLE_LISTINGS = 'EXAMPLE (the pattern only. Every name in <angle brackets> must be replaced by a name shown in INPUTS or ROWS.)\n```python\nfrom wp import inputs, num, Book, report, check\n\ndata = inputs()                              # these files are listings: no balance sheet or P&L is given\nb = Book()\nb.new_sheet("<account>", ["{firm}", "{what_it_is}", data.client, data.period])\n# The engine adds the audit procedures (ALREADY DONE) on a sheet of their own; write what else is asked, e.g.:\nt = data.table("<the listing that holds the balances, per INPUTS>")\namount = "<its column of balances>"\n\n# The balance in total, and split by the bands or categories the listing gives as columns (an ageing, for one).\nbands = ["<band column>", "<band column>", "<band column>"]   # every such column INPUTS shows, in order\nb.text(f"<account> as per {t.name}: split of the balance", bold=True)\nb.table(["Particulars", "Amount"], [[c, t.total(c)] for c in bands], money_columns=[2], total=True)\ncheck("the bands add up to the balance", sum(t.total(c) for c in bands), t.total(amount))\n\nb.text("<n> largest balances", bold=True)\nb.table([t.key, amount], [[r[t.key], num(r[amount])] for r in t.largest(amount, 10)], money_columns=[2])\n\nb.text("Balance by <grouping column>", bold=True)   # only when the listing has such a column\nb.table(["<grouping column>", amount], [[k, v] for k, v in t.group("<grouping column>", amount).items()],\n        money_columns=[2], total=True)\n\nother = data.table("<another listing of the same balance, e.g. the detail of a summary>")\ncheck("<summary> agrees with <detail>", t.total(amount), other.total("<its column of balances>"))\nb.sign_off()\n\nreport("<account>", t.total(amount))\nb.save()\n```'


def guide(has_statements: bool, firm: tuple[str, str] = ("Audit firm", "Chartered Accountants")) -> str:
    """The guide, with the example that fits the files: statements and notes, or listings only."""
    return GUIDE.replace("{example}", EXAMPLE_STATEMENTS if has_statements else EXAMPLE_LISTINGS).replace("{firm}", firm[0].replace('"', "'")).replace("{what_it_is}", firm[1].replace('"', "'"))
