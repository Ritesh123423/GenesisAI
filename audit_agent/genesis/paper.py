"""The workbook of a plan: written, given the looks that were asked for, read back and held against the client's files.

The tables come from the programs of ``runner.py``; how each column is reached comes from ``tracing.py``. Figures that follow from
the columns beside them are written as live formulas, every row names the rows of the file behind it, and a sheet "Checks" shows
the totals of the paper next to those of the file. ``verify`` then opens the saved workbook again: nothing is believed because the
program that wrote it says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from audit_agent.genesis import checker, rules, tracing
from audit_agent.genesis.evidence import idkey
from audit_agent.genesis.planner import Plan
from audit_agent.genesis.runner import Made
from audit_agent.genesis.tracing import _ADDED, Trace, money, numbers
from audit_agent.genesis.xlformula import Evaluator
from audit_agent import firm
from audit_agent.workpapers import looks

ROWS_COLUMN = "Row in the file"
CHECKS = "Checks"
_THIN = Side(style="thin", color="8A93A3")
_BOX = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_HEAD = PatternFill("solid", fgColor="1F2A44")
_DOUBT = PatternFill("solid", fgColor="FBE3E1")       # a figure nobody could work out a second time


@dataclass
class Placed:
    """Where a table went, so that it can be read back."""
    sheet: str
    header: int
    first: int
    last: int
    total: int = 0
    columns: dict[str, int] = field(default_factory=dict)


@dataclass
class Paper:
    path: Path
    plan: Plan | None = None
    placed: list[tuple[Made, Placed]] = field(default_factory=list)
    ties: list[dict[str, Any]] = field(default_factory=list)
    drawn: list[str] = field(default_factory=list)        # the charts in it, in words
    faults: list[str] = field(default_factory=list)       # what is wrong with the finished workbook


# ------------------------------------------------------------------------------------------------- writing
def _heading(cell: Any) -> None:
    cell.font, cell.fill, cell.border = Font(bold=True, color="FFFFFF"), _HEAD, _BOX
    cell.alignment = Alignment(wrap_text=True, vertical="top")


def _format_of(name: str, trace: Trace | None, values: Sequence[Any]) -> str:
    if any(isinstance(v, pd.Timestamp) for v in values):
        return "DD-MM-YYYY"
    figures = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v]
    if not figures:
        return "General"
    if trace and trace.text.endswith("as a fraction") or trace and trace.kind == "share" and re.search(r"%|per\s*cent|share", name, re.I) and max(map(abs, figures)) <= 1.0001:
        return "0.00%"
    if re.search(r"%|\bper\s*cent|\bpercent", name, re.I):
        return '0.00"%"' if max(map(abs, figures)) > 1.0001 or any(abs(v) not in (0, 1) for v in figures) else "0.00%"
    if all(v.is_integer() for v in figures) and (trace is not None and trace.kind == "count" or (trace is None or trace.kind != "part") and not re.search(r"\d", name) and re.search(r"\b(?:no|number|count|days?|qty|quantity|months?|years?)\b\.?", name, re.I)):
        return "#,##0"
    return "#,##0.00"


def _adds_up(name: str, trace: Trace | None, values: Sequence[Any], rule: str = "") -> bool:
    if trace is not None and (trace.kind == "part" or trace.kind != "not found" and re.match(r"(?:the )?(?:sum|total) of (?!.*\b(?:rate|price|days?)\b(?! *[<>]))", rule, re.I)):
        return True                                      # "0-30 days" holds amounts, whatever its name says
    if trace is None or trace.kind in ("blank", "text", "class", "stat") or _ADDED.search(name) or not looks.number(next((v for v in values if v is not None and v == v), None)):
        return False
    if re.search(r"/\s*[\d,]+\s*(?:[*]\s*[\d.]+\s*)?$", rule) and not re.search(r"/.*/", rule):
        return True                                      # in lakhs, or a rate applied to an amount
    return not re.search(r"percentage|per cent(?! of)|divided by|share of|^(?:days|years|months) from|lower of|higher of", trace.text)


def _row_words(numbers_: Sequence[int], most: int = 12) -> str:
    runs: list[list[int]] = []
    for n in sorted(numbers_):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    said = [f"{a}" if a == b else f"{a}–{b}" for a, b in runs]
    return ", ".join(said[:most]) + (f" and {len(said) - most} more places ({len(numbers_)} rows)" if len(said) > most else "")


def _sources(made: Made) -> list[str]:
    f, rows = made.main, made.rows
    if f is None or not rows.of:
        return []
    many = "_source" in f.df and f.df["_source"].nunique() > 1
    out = []
    for of in rows.of:
        if many:
            by: dict[str, list[int]] = {}
            for n in of:
                by.setdefault(str(f.df["_source"].iloc[n]).split(" › ")[-1], []).append(int(f.df["_row"].iloc[n]))
            out.append("; ".join(f"{s}: {_row_words(r, 4)}" for s, r in list(by.items())[:6]) + (f" and {len(by) - 6} more sheets" if len(by) > 6 else ""))
        else:
            out.append(_row_words([int(f.df["_row"].iloc[n]) for n in of]))
    return out


def _sheet_name(book: Any, wanted: str) -> str:
    name = re.sub(r"\s+", " ", re.sub(r"[\[\]:*?/\\]", " ", wanted)).strip()
    if len(name) > 31:
        for long, short in ((r"^(?:a )?(?:work(?:ing)? ?papers?|list|table|schedule|statement|summary)\s+(?:for|of|on)\s+(?:the )?", ""), (r"\b(?:is )?(?:less|lower) than(?: the)?\b", "below"), (r"\b(?:is )?(?:more|higher|greater) than(?: the)?\b", "above"), (r"\bthe\s+", "")):
            name = re.sub(long, short, name, flags=re.I) or name
        name = name[:1].upper() + name[1:]
    if len(name) > 31:                                   # cut between two words, and not after "less than the"
        name = re.sub(r"(?:\s+(?:the|a|an|of|for|in|on|to|by|with|and|or|than|less|more|from|per|as|at))+$", "", name[:32].rsplit(" ", 1)[0] if " " in name[:32] else name[:31], flags=re.I)
    return looks.sheet_name(name or "Working", book.sheetnames)


def _waiting(made: Made, name: str) -> str:
    """The formula of a column that works itself out once a figure is filled in, with {column} for its cells; else empty."""
    column = next((c for c in made.sheet.columns if c.name == name), None)
    if column is None or column.how != "leave blank" or not column.rule:
        return ""
    code = rules.expression(column.rule, {c.name: "number" for c in made.sheet.columns if c.name != name})
    if not code or ".sum()" in code:
        return ""
    waits = [c.name for c in made.sheet.columns if c.how == "leave blank" and f"df[{c.name!r}]" in code]
    formula = code
    for c in made.sheet.columns:
        formula = formula.replace(f"df[{c.name!r}]", f"{{{c.name}}}")
    return f"=IF({{{waits[0]}}}=\"\",\"\",{formula})" if waits and "df[" not in formula else ""


def _table_sheet(book: Any, made: Made, about: Sequence[str]) -> Placed:
    ws = book.create_sheet(_sheet_name(book, made.sheet.name))
    row = 1
    source = f"Source: {made.main.source}" if made.main is not None else ""
    for n, line in enumerate(x for x in (*about, made.sheet.name, source) if x):
        ws.cell(row, 1, line).font = Font(bold=line != source, size=12 if n == 0 else 11)
        row += 1
    table = made.table
    assert table is not None
    names = [c.name for c in made.sheet.columns]
    where = _sources(made)
    shown = [*names, ROWS_COLUMN] if where else names
    row += 1
    head = row
    for c, name in enumerate(shown, 1):
        _heading(ws.cell(head, c, name))
    place = Placed(ws.title, head, head + 1, head + len(table), 0, {name: c for c, name in enumerate(names, 1)})
    letters = {name: get_column_letter(c) for name, c in place.columns.items()}
    adding = []
    for c, name in enumerate(names, 1):
        values = [None if v is None or v is pd.NaT or v != v else v for v in table[name]]
        got = made.traces.get(name)
        shape = _format_of(name, got, values)
        live = got.template if got is not None and got.kind == "worked out" and got.template else ""
        waits = _waiting(made, name)
        doubtful = got is not None and got.kind == "not found"
        for r, value in enumerate(values, place.first):
            cell = ws.cell(r, c)
            given = (name, r - place.first) in made.typed
            if given:
                pass                                     # the user's own figure stands as it was given
            elif live and value is not None and all(m in letters for m in re.findall(r"\{(.+?)\}", live)):
                value = live
                for m in re.findall(r"\{(.+?)\}", live):
                    value = value.replace(f"{{{m}}}", f"{letters[m]}{r}")
            elif waits:
                value = waits
                for m in re.findall(r"\{(.+?)\}", waits):
                    value = value.replace(f"{{{m}}}", f"{letters[m]}{r}")
            elif isinstance(value, pd.Timestamp):
                value = value.to_pydatetime()
            elif value is None and (name, r - place.first) in made.words:
                value = made.words[name, r - place.first]
            elif isinstance(value, str) and value[:1] in "=+-@" and len(value) > 1:
                cell.data_type = "s"
            cell.value = value
            if isinstance(value, str) and value.startswith("=") and (given or not live and not waits):
                cell.data_type = "s"     # the client's own words, not a formula
            cell.border, cell.alignment = _BOX, Alignment(wrap_text=isinstance(value, str) and len(value) > 40, vertical="top")
            cell.number_format = "#,##0.00" if waits else "General" if isinstance(value, str) and not value.startswith("=") else shape
            if doubtful:
                cell.fill = _DOUBT
        if len(table) > 1 and _adds_up(name, got, values, next((x.rule for x in made.sheet.columns if x.name == name), "")):
            adding.append((c, name, shape))
    for r, text in enumerate(where, place.first):
        cell = ws.cell(r, len(shown), text)
        cell.font, cell.border, cell.alignment = Font(size=9, color="5B6472"), _BOX, Alignment(wrap_text=True, vertical="top")
    if adding:
        place.total = place.last + 1
        cut = bool(made.sheet.first) and made.main is not None and len(made.table if made.table is not None else ()) < len(made.main.df)
        label = next((c for c in range(1, len(names) + 1) if c not in {a for a, _, _ in adding}), 1)
        for c in range(1, len(shown) + 1):
            ws.cell(place.total, c).border = _BOX
            ws.cell(place.total, c).font = Font(bold=True)
        ws.cell(place.total, label, "Total of the rows shown" if cut else "Total")
        for c, name, shape in adding:
            cell = ws.cell(place.total, c, f"=SUM({get_column_letter(c)}{place.first}:{get_column_letter(c)}{place.last})")
            cell.number_format = shape
    if not len(table):
        ws.cell(place.first, 1, f"None found: no row meets the condition “{made.none_found or made.sheet.only}”.")
    row = max(place.total or place.last, place.first) + 2
    for line in _under(made):
        ws.cell(row, 1, line).font = Font(size=10, color="5B6472")
        row += 1
    for c, name in enumerate(shown, 1):
        held = [str(name)] + [_shown(ws.cell(r, c), table[name].iloc[r - place.first] if name in table else None) for r in range(place.first, min(place.last, place.first + 200) + 1)]
        ws.column_dimensions[get_column_letter(c)].width = min(48, max(11, max(len(x) for x in held[1:]) + 3 if len(held) > 1 else 11, min(26, len(held[0]) * 0.75 + 4)))
    ws.freeze_panes = ws.cell(head + 1, 1)
    ws.sheet_view.showGridLines = False
    return place


_ADDS = re.compile(r"\brate\b|\bprice\b|%|\bdays?$|\bper\b(?! (?:books?|ledger|bank|statement))", re.I)


def _draw(book: Any, plan: Plan, placed: Sequence[tuple[Made, Placed]]) -> list[str]:
    """The charts that were asked for, beside the table they show: what was drawn, in words."""
    said = []
    for chart in plan.charts:
        made, place = next(((m, p) for m, p in placed if m.sheet.name == chart.sheet), (None, None))
        if made is None or place is None or made.table is None or not len(made.table):
            continue
        ws = book[place.sheet]
        figures = [n for n in place.columns if tracing.is_figure(list(made.table[n]))]
        bands = [c.name for c in made.sheet.columns if c.name in figures and re.search(r"\bdays\b.*[<>]", c.rule)]
        of = chart.of if chart.of in figures else next((n for n in figures if not _ADDS.search(n) and n not in bands), figures[0] if figures else "")
        if not of:
            continue
        kind = PieChart() if chart.kind == "pie" else LineChart() if chart.kind == "line" else BarChart()
        if len(bands) > 2 and place.total and chart.of not in figures:                  # an ageing: the bands are what there is to see
            row = place.total
            first, last = place.columns[bands[0]], place.columns[bands[-1]]
            kind.add_data(Reference(ws, min_col=first, max_col=last, min_row=row), from_rows=True, titles_from_data=False)
            kind.set_categories(Reference(ws, min_col=first, max_col=last, min_row=place.header))
            what = f"{made.sheet.name}: total of each band"
        else:
            names = next((n for n in place.columns if n not in figures), "")
            kind.add_data(Reference(ws, min_col=place.columns[of], min_row=place.header, max_row=place.last), titles_from_data=True)
            if names:
                kind.set_categories(Reference(ws, min_col=place.columns[names], min_row=place.first, max_row=place.last))
            what = f"{of} by {names}" if names else of
        kind.title, kind.height, kind.width = what, 9, 17
        if chart.kind == "pie":
            kind.dataLabels = DataLabelList()
            kind.dataLabels.showPercent, kind.dataLabels.showVal, kind.dataLabels.showSerName, kind.dataLabels.showCatName, kind.dataLabels.showLegendKey = True, False, False, False, False
        else:
            kind.legend = None
            kind.x_axis.delete = kind.y_axis.delete = False
            kind.y_axis.numFmt = "#,##0"
        ws.add_chart(kind, f"{get_column_letter(ws.max_column + 2)}{place.header}")
        said.append(f"The sheet “{place.sheet}” also has a {chart.kind} chart: {what}.")
    return said


def _shown(cell: Any, value: Any) -> str:
    if isinstance(cell.value, str) and not cell.value.startswith("="):
        return cell.value
    if isinstance(value, (int, float)) and value == value:
        return money(float(value))
    return "dd-mm-yyyy" if cell.is_date else ""


def _under(made: Made) -> list[str]:
    out = []
    empty = [c.name for c in made.sheet.columns if c.how == "leave blank" and (made.table is None or made.table[c.name].isna().any())]
    if empty:
        out.append(f"Left blank, to be filled in: {', '.join(empty)}.")
    planned = {c.name for c in made.sheet.columns if c.how != "leave blank"}
    if undone := dict.fromkeys([*(c for c in made.blank if c in planned and c in made.traces and made.traces[c].kind in ("blank", "not found", "nothing")), *made.unworked]):
        out.append("Not worked out, left blank: " + "; ".join(f"{c}" + (f" ({made.unworked[c]})" if c in made.unworked else "") for c in undone) + ".")
    return out + [f"Note: {n}" for n in made.notes]


def ties(made: Made) -> list[dict[str, Any]]:
    """The totals of the paper next to those of the client's file, with what was left out."""
    main = made.main
    out: list[dict[str, Any]] = []
    if main is None:
        return out
    for name, t in made.traces.items():
        if t.frame is not None and t.rows is not None:
            f, rows = t.frame, t.rows
        else:
            f, rows = main, made.rows
        left = len(f.df) - len(rows.taken)
        moved = [n for column, n in made.typed if column == name]
        if moved and t.paper_total is not None and made.table is not None:      # the user's figure stands in the place of what the file gives
            now = float(np.nansum(numbers(made.table[name])))
            out.append({"sheet": made.sheet.name, "column": name, "how": t.text, "paper": now, "file": t.file_total or 0.0, "of": t.source, "where": f.source, "rows": _row_words([int(x) for x in f.df["_row"]], 3) if "_source" not in f.df else "all sheets",
                        "left_out": 0.0, "rows_left_out": 0, "cut": False, "ties": False, "stated": None, "stated_ok": True, "given": [next((str(v) for v in made.table.iloc[n] if isinstance(v, str)), f"row {n + 1}") for n in moved]})
            continue
        if t.paper_total is None or t.used_total is None or t.kind not in ("copy", "sum", "count") or _ADDED.search(name):
            continue
        cut = bool(made.sheet.first) and len(rows.of) and sum(map(len, rows.of)) < len(rows.taken)
        stated = None
        if t.source and "where" not in t.text:
            totals = [numbers([r.get(t.source)])[0] for r in f.totals]
            stated = next((x for x in reversed(totals) if x == x and abs(x) > 0), None)
        file_total = t.file_total if t.file_total is not None else 0.0
        out.append({"sheet": made.sheet.name, "column": name, "how": t.text, "paper": t.paper_total, "file": file_total, "of": t.source, "where": f.source, "rows": _row_words([int(x) for x in f.df["_row"]], 3) if "_source" not in f.df else "all sheets",
                    "left_out": file_total - t.paper_total, "rows_left_out": len(f.df) - sum(map(len, rows.of)) if cut else left, "cut": cut, "ties": abs(t.paper_total - t.used_total) <= 0.02 * max(1, len(rows.of)) ** 0.5 or cut,
                    "stated": stated, "stated_ok": stated is None or abs(stated - file_total) <= 0.02})
    return out


def _reached(column: Any, got: Any) -> str:
    """How a column was worked out, and in which other way it was seen again."""
    if got.kind in ("worked out", "share", "part") and column.rule and got.text and re.sub(r"\W+", "", column.rule.casefold()) != re.sub(r"\W+", "", got.text.casefold()):
        return f"{column.rule}. Seen again as: {got.text}"
    return got.text or column.rule


def _checks_sheet(book: Any, notes: Sequence[str], made: Sequence[Made], found: Sequence[dict[str, Any]], about: Sequence[str], wishes: Sequence[tuple[str, str]] = ()) -> None:
    ws = book.create_sheet(_sheet_name(book, CHECKS))
    row = 1
    for n, line in enumerate(x for x in (*about, "Totals held against the files, and how each column was reached") if x):
        ws.cell(row, 1, line).font = Font(bold=True, size=12 if n == 0 else 11)
        row += 1
    row += 1
    if found:
        for c, name in enumerate(("Sheet", "Column", "Total in this paper", "Total in the file", "Not taken in", "Rows not taken in", "File and rows", "Result"), 1):
            _heading(ws.cell(row, c, name))
        for t in found:
            row += 1
            result = ("agrees" if abs(t["left_out"]) <= 0.02 else f"agrees after the {t['rows_left_out']} rows not taken in") if t["ties"] else "DOES NOT AGREE"
            if not t["stated_ok"]:
                result += f"; the file's own total line says {money(t['stated'])}"
            for c, v in enumerate((t["sheet"], t["column"], t["paper"], t["file"], t["left_out"], t["rows_left_out"], f"{t['where']}, rows {t['rows']}" + (f", column “{t['of']}”" if t["of"] else ""), result), 1):
                cell = ws.cell(row, c, v)
                cell.border, cell.alignment = _BOX, Alignment(wrap_text=isinstance(v, str), vertical="top")
                if c in (3, 4, 5):
                    cell.number_format = "#,##0.00"
        row += 2
    if wishes:
        for c, name in enumerate(("What you asked for", "Where it is"), 1):
            _heading(ws.cell(row, c, name))
        for wish in wishes:
            row += 1
            for c, v in enumerate(wish, 1):
                cell = ws.cell(row, c, v if not v.startswith(("=", "+", "-", "@")) else f"’{v}")
                cell.border, cell.alignment = _BOX, Alignment(wrap_text=True, vertical="top")
        row += 2
    for c, name in enumerate(("Sheet", "Column", "How it was reached", "Seen again in the file"), 1):
        _heading(ws.cell(row, c, name))
    for one in made:
        for column in one.sheet.columns:
            got = one.traces.get(column.name)
            if got is None:
                continue
            row += 1
            seen = "not worked out" if column.name in one.unworked and got.kind == "blank" else {"not found": "no", "text": "read, not a figure", "class": "read twice", "blank": "left blank"}.get(got.kind, "yes")
            for c, v in enumerate((one.sheet.name, column.name, _reached(column, got), seen), 1):
                cell = ws.cell(row, c, v)
                cell.border, cell.alignment = _BOX, Alignment(wrap_text=True, vertical="top")
    row += 1
    for line in notes:
        row += 1
        ws.cell(row, 1, f"Note: {line}")
    for c, width in enumerate((26, 28, 34, 22, 18, 12, 44, 34), 1):
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.sheet_view.showGridLines = False


def write(path: Path, plan: Plan, made: Sequence[Made], *, client: str = "", period: str = "", book: Any = None) -> Paper:
    """The workbook with every table that could be made. ``book``: a workbook of the procedures the tables are added to."""
    paper = Paper(path, plan=plan)
    into = book or Workbook()
    if book is None:
        into.remove(into.active)
    about = [*firm.heading(), client, period]
    ready = [m for m in made if m.table is not None]
    for one in ready:
        paper.placed.append((one, _table_sheet(into, one, about)))
        paper.ties += ties(one)
    if ready:
        paper.drawn = _draw(into, plan, paper.placed)
        _checks_sheet(into, said_about(paper), ready, paper.ties, about, checker.where_answered(plan))
        into.save(path)
    return paper


# ------------------------------------------------------------------------------------------------- read back
def verify(paper: Paper) -> list[str]:
    """What is wrong with the saved workbook, held against the tables it was made from and the client's totals."""
    book = load_workbook(paper.path)
    sums = Evaluator(book)
    wrong: list[str] = []
    for made, place in paper.placed:
        table = made.table
        if table is None or place.sheet not in book.sheetnames:
            wrong.append(f"the sheet “{made.sheet.name}” is not in the workbook")
            continue
        ws = book[place.sheet]
        for name, c in place.columns.items():
            if str(ws.cell(place.header, c).value) != name:
                wrong.append(f"the column “{name}” is not in the sheet “{place.sheet}”")
                continue
            letter, off = get_column_letter(c), []
            for n, value in enumerate(table[name]):
                if not isinstance(value, (int, float)) or isinstance(value, bool) or value != value or (name, n) not in made.typed and any(k == n for _, k in made.typed) and made.traces[name].template:
                    continue                             # a formula beside a figure of the user follows that figure
                held = sums.safe(place.sheet, f"{letter}{place.first + n}")
                if not isinstance(held, (int, float)) or abs(float(held) - float(value)) > max(0.011, abs(float(value)) * 1e-7):
                    off.append(place.first + n)
            if off:
                wrong.append(f"“{name}” of the sheet “{place.sheet}” differs from what was worked out in row {', '.join(map(str, off[:5]))}")
    for t in paper.ties:
        if t.get("given"):
            wrong.append(f"{t['column']}: the total is now {money(t['paper'])}, but the rows of {t['where']} add up to {money(t['file'])}, because of the figure you gave for {', '.join(t['given'][:3])}. Tell me which entry of the file is wrong, and I correct it there")
        elif not t["ties"]:
            wrong.append(f"{t['column']}: {money(t['paper'])} in the paper, {money(t['file'])} in {t['where']} (rows {t['rows']})")
    paper.faults = wrong
    return wrong


# ------------------------------------------------------------------------------------------------- what to say
def _plainly(fault: str) -> str:
    """A fault as it was told to the model, for the reader."""
    if m := re.match(r"The figures? (.+?) is typed into the program", fault):
        return f"the figure {m.group(1)} was put in by the model and stands neither in your files nor in your words; please do not rely on the columns that use it"
    if m := re.search(r"the figures of “(.+?)” could not be worked out again", fault):
        return f"“{m.group(1)}” could not be worked out a second time from the file, so it is not confirmed (marked in the sheet)"
    return fault[:1].lower() + fault[1:]


def open_points(made: Made) -> list[str]:
    """What is not done or not certain in one table, in plain words."""
    name = made.sheet.name
    if made.table is None:
        return [f"the table “{name}”: it could not be made after {made.tries} {'try' if made.tries == 1 else 'tries'}. The last error was: {made.error.strip().splitlines()[0][:220] if made.error.strip() else 'none was given'}"]
    if not len(made.table):
        return []                                        # nothing was found, and the reply says so
    asked_empty = re.findall(r"([^()&]+?) (?:is|are) (?:blank|empty|missing|not filled)", re.sub(r"\b(?:and|or)\b", "&", made.sheet.only), re.I)      # "Approved By is blank": then it is blank in every row
    planned = [c.name for c in made.sheet.columns if c.how != "leave blank" and not any(idkey(x) in (idkey(c.name), idkey(c.source)) for x in asked_empty)]
    out = [f"“{c}” in “{name}” was not worked out and is left blank: " + (made.unworked.get(c) or "no figure for it could be found in the files") for c in made.blank if c in planned]
    return out + [f"“{name}”: {_plainly(fault)}" for fault in made.faults if not any(f"“{c}”" in fault or f'"{c}"' in fault for c in made.blank)]


def _cell_text(value: Any, shape: str) -> str:
    if value is None or value is pd.NaT or value != value:
        return ""
    if isinstance(value, pd.Timestamp):
        return f"{value:%d-%m-%Y}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:,.0f}" if shape == "#,##0" else f"{value * 100:.2f}%" if shape == "0.00%" else f"{value:,.2f}"
    return str(value).replace("|", "/").replace("\n", " ")[:60]


def _preview(made: Made, most: int = 10, widest: int = 8) -> str:
    """The first rows of a table for the chat; the columns still to be filled in are left to the workbook."""
    table = made.table
    assert table is not None
    names = [c.name for c in made.sheet.columns if c.how != "leave blank" and not table[c.name].isna().all()][:widest]
    if not names or not len(table):
        return ""
    shapes = {n: _format_of(n, made.traces.get(n), list(table[n])) for n in names}
    lines = ["| " + " | ".join(names) + " |", "|" + "|".join("---:" if shapes[n] not in ("General", "DD-MM-YYYY") else "---" for n in names) + "|"]
    lines += ["| " + " | ".join(_cell_text(r[n], shapes[n]) or made.words.get((n, at), "") for n in names) + " |" for at, (_, r) in enumerate(table.head(most).iterrows())]
    if len(table) > most:
        lines.append(f"\n({len(table) - most} more rows are in the workbook.)")
    return "\n".join(lines)


def said_about(paper: Paper) -> list[str]:
    """What the reader has to know about how the request and the files were read."""
    return list(dict.fromkeys([*paper.plan.cautions.values(), *paper.plan.remarks])) if paper.plan else []


def reply(paper: Paper) -> str:
    """What the workbook holds and what its figures were held against."""
    parts = []
    for made, place in paper.placed:
        if made.table is not None and not len(made.table):
            parts.append(f"**{made.sheet.name}**: nothing found. No row of {made.main.source if made.main is not None else 'your file'} meets this condition: {made.none_found or made.sheet.only}." + "".join(f"\n- {n}" for n in made.notes))
            continue
        waiting = {c.name: next((x.name for x in made.sheet.columns if x.how == "leave blank" and x is not c and x.name in c.rule), "") for c in made.sheet.columns if _waiting(made, c.name)}
        blank = [c.name for c in made.sheet.columns if c.how == "leave blank" and c.name not in waiting and (made.table is None or made.table[c.name].isna().any())]
        lines = [f"**{made.sheet.name}** ({len(made.table) if made.table is not None else 0} rows, from {made.main.source if made.main is not None else 'your files'})", "", _preview(made)]
        if blank:
            lines += ["", f"Left blank for you to fill in, because the files do not hold it: {', '.join(blank)}."]
        lines += [f"“{name}” works itself out as soon as “{of}” is filled in." for name, of in waiting.items()]
        lines += [f"- {n}" for n in made.notes]
        parts.append("\n".join(lines))
    if paper.drawn:
        parts.append("\n".join(paper.drawn))
    held = [t for t in paper.ties if t["ties"]]
    if held:
        lines = ["**Held against your file:**"]
        for t in held[:6]:
            lines.append(f"- {t['column']}: {money(t['paper'])} agrees with " + (f"“{t['of']}” " if t["of"] else "the number of rows ") + f"in {t['where']} (rows {t['rows']})"
                         + (f"; {money(t['left_out'])} in the other {t['rows_left_out']} rows is not in this table" if abs(t["left_out"]) > 0.02 else ""))
            if not t["stated_ok"]:
                lines.append(f"  - The total line of the file itself says {money(t['stated'])}, which is not what its rows add up to.")
        parts.append("\n".join(lines))
    if said_about(paper):
        parts.append("**Please note:**\n" + "\n".join(f"- {line}" for line in said_about(paper)))
    parts.append(f"The attached workbook also has a sheet “{CHECKS}” that shows how every column was reached.")
    return "\n\n".join(parts)
