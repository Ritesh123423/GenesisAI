"""The last look at every result, before a reply may call itself completed.

It knows nothing of the engine that made a workbook. Three questions are put to each result:

* ``against_files``: do the totals of the finished workbook stand in the client's files (and in which file and rows), or do they
  at least add up from the lines above them? Is any formula broken?
* ``wishes``: which part of the plan answers each thing the user asked for? What nothing answers goes back to the planner once and
  is reported if it is still open.
* ``kept``: does the finished table do what the plan said (order, number of rows, one row for each, no row of the file forgotten)?

What does not hold becomes a fault, a fault makes the reply Partial, and it stands first in the reply.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from difflib import get_close_matches
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.utils import get_column_letter, range_boundaries

from audit_agent.genesis import amounts, blanks, cash_class, groups, recount, removal, when, wording
from audit_agent.genesis.evidence import Evidence
from audit_agent.genesis.gateway import Call, Gateway, GatewayError
from audit_agent.genesis.xlformula import Evaluator, XLError, referenced_cells

_TOTAL = re.compile(r"^\W*(?:grand\s+|sub[\s-]*)?total\b|^\W*(?:कुल|योग)(?!\w)", re.I)
_COUNTED = re.compile(r"\b(?:no\.?|number|count|lines?|entries|rows?|days?|years?|qty|nos)\b|%|\brate\b|\bratio\b", re.I)
_BROKEN = re.compile(r"#(?:REF|NAME|VALUE|DIV/0|N/A|NUM|NULL)[!?]?")
_OWN = re.compile(r"^(?:checks|revision log|corrections?)\b", re.I)          # sheets that speak about the workbook itself
MOST_CELLS = 150_000
MOST_BYTES = 30_000_000


# ------------------------------------------------------------------------------------------------ the client's figures
def _paise(value: float) -> int:
    return round(abs(float(value)) * 100)


def rows_in_words(rows: Sequence[int]) -> str:
    """"rows 5–24", "rows 5–9, 12–20", with "…" when there are many gaps."""
    spans: list[list[int]] = []
    for r in sorted({int(x) for x in rows}):
        if spans and r == spans[-1][1] + 1:
            spans[-1][1] = r
        else:
            spans.append([r, r])
    words = ", ".join(f"{a}–{b}" if a != b else str(a) for a, b in spans[:3]) + (" …" if len(spans) > 3 else "")
    return ("row " if len(spans) == 1 and spans[0][0] == spans[0][1] else "rows ") + words


class Sources:
    """Where every figure of the client's files stands: totals of whole columns, total lines, single cells, figures in texts."""

    def __init__(self, evidence: Evidence) -> None:
        from audit_agent.genesis.planner import year_end
        self.named_end = year_end(evidence, "")
        self.sums: dict[int, str] = {}
        self.lines: dict[int, str] = {}
        self.cells: dict[int, str] = {}
        for f in evidence.frames.values():
            rows = [int(r) for r in f.df["_row"]] if "_row" in f.df else list(range(1, len(f.df) + 1))
            for c, kind in f.kinds.items():
                if kind != "number":
                    continue
                values = pd.to_numeric(f.df[c], errors="coerce")
                if values.notna().any():
                    self.sums.setdefault(_paise(float(values.sum())), f"“{c}” in {f.source} ({rows_in_words(rows)})")
                for row, v in zip(rows, values):
                    if v == v and v:
                        self.cells.setdefault(_paise(v), f"“{c}” in {f.source} (row {row})")
            for line in f.totals:
                for c, v in line.items():
                    if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and c != "_row":
                        self.lines.setdefault(_paise(v), f"the total line of “{c}” in {f.source}" + (f" (row {int(line['_row'])})" if line.get("_row") else ""))
        for rule in evidence.rules:
            for m in re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w%])", rule.text):
                number = float(m.replace(",", ""))
                if number >= 100:
                    self.cells.setdefault(_paise(number), rule.source)

    def __bool__(self) -> bool:
        return bool(self.sums or self.lines or self.cells)

    def total(self, value: float) -> str:
        return self.sums.get(_paise(value)) or self.lines.get(_paise(value)) or self.cells.get(_paise(value)) or ""

    def figure(self, value: float) -> str:
        return self.cells.get(_paise(value)) or self.lines.get(_paise(value)) or self.sums.get(_paise(value)) or ""


# ----------------------------------------------------------------------------------------------- the finished workbook
@dataclass
class Tie:
    sheet: str
    label: str
    value: float
    place: str                                     # where it stands in the client's files; empty: it adds up in the sheet only
    cell: str = ""


@dataclass
class Proof:
    """What came out when a finished workbook was held against the client's files."""
    workbook: str = ""
    ties: list[Tie] = field(default_factory=list)
    wrong: list[str] = field(default_factory=list)
    figures: int = 0                               # amounts in the workbook
    found: int = 0                                 # of these, how many stand in the files as they are
    charts: int = 0

    def told(self, most: int = 6) -> str:
        """The part of the reply about it; empty when there is nothing to hold against the files."""
        placed = [t for t in self.ties if t.place]
        if not placed:
            others = self.figures - self.found
            return "" if self.found < 5 else f"**Held against your files:** {self.found} of the {self.figures} amounts in the workbook stand in your files as they are." + (
                f" The other {others} are results of the check, such as recalculated amounts and differences." if others else "")
        lines = ["**Held against your files:**", *dict.fromkeys(f"- {t.label}: {t.value:,.2f} agrees with {t.place}" for t in placed[:most])]
        if len(placed) > most:
            lines.append(f"- and {len(placed) - most} more totals")
        return "\n".join(lines)


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None


def _heading(ws: Any, row: int, column: int) -> tuple[str, int]:
    """The heading over a cell and its row: the nearest words above in the same column."""
    for r in range(row - 1, max(0, row - 20_000), -1):
        v = ws.cell(r, column).value
        if isinstance(v, str) and v.strip() and not v.startswith("=") and not re.fullmatch(r"[\d,.\s()/-]+", v):
            return re.sub(r"\s+", " ", v).strip()[:60], r
    return "", 0


def _shade(colour: Any, otherwise: str) -> str:
    """A colour of a cell as RRGGBB; "" when it is one of the workbook's theme, which cannot be told from here."""
    if colour is None:
        return otherwise
    if colour.type == "rgb" and isinstance(colour.rgb, str):
        return colour.rgb[-6:].upper()
    if colour.type == "indexed":
        return "" if colour.indexed not in (64, 65) else otherwise
    return {0: "FFFFFF", 1: "000000"}.get(colour.theme, "") if colour.type == "theme" and not colour.tint else ""


def unreadable(cell: Any) -> bool:
    """Words in the colour of the paper behind them, or as good as that."""
    fill = cell.fill
    paper = _shade(fill.fgColor, "FFFFFF") if fill is not None and fill.fill_type == "solid" else "FFFFFF"
    ink = _shade(cell.font.color if cell.font is not None else None, "000000")
    if not paper or not ink:
        return False

    def light(shade: str) -> float:
        parts = [int(shade[n:n + 2], 16) / 255 for n in (0, 2, 4)]
        parts = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    a, b = sorted((light(paper), light(ink)))
    return (b + 0.05) / (a + 0.05) < 1.25


def _as_at(book: Any) -> Any:
    """The period end a workbook names above its tables ("Period ended 31-03-2026")."""
    from audit_agent.workpapers.readers import period_end_in
    return period_end_in([c.value for ws in book.worksheets for row in ws.iter_rows(max_row=8) for c in row if isinstance(c.value, str) and re.search(r"\b(?:period|year|as (?:at|on))\b", c.value, re.I)])


def against_files(path: str | Path, sources: Sources) -> Proof:
    """Every total of a finished workbook, held against the client's files or added up again from the lines above it."""
    book = load_workbook(path)
    proof = Proof(Path(path).name)
    if sum(ws.max_row * ws.max_column for ws in book) > MOST_CELLS:
        return proof
    sums = Evaluator(book)
    proof.charts = sum(_drawn(chart, sums) for ws in book.worksheets for chart in ws._charts)
    proof.wrong += cash_class.in_workbook(book, sums, _OWN, _as_at(book) or sources.named_end)
    for ws in book:
        if _OWN.match(ws.title):
            continue
        hidden = [c.coordinate for row in ws.iter_rows() for c in row if c.value not in (None, "") and unreadable(c)]
        if hidden:
            proof.wrong.append(f"{len(hidden)} cells of the sheet {ws.title} cannot be read, such as {hidden[0]}: their text has the colour of the cell behind it")
        for row in ws.iter_rows():
            words = next((c for c in row[:4] if isinstance(c.value, str) and c.value.strip()), None)
            total = words is not None and bool(_TOTAL.match(words.value))
            for cell in row:
                raw = cell.value
                if isinstance(raw, str) and _BROKEN.search(raw):
                    proof.wrong.append(f"the cell {ws.title}!{cell.coordinate} holds an error ({_BROKEN.search(raw).group()})")   # type: ignore[union-attr]
                    continue
                live = isinstance(raw, str) and raw.startswith("=")
                worked = sums.safe(ws.title, cell.coordinate) if live and (total or ws.max_row < 2000) else raw
                if isinstance(worked, XLError):
                    proof.wrong.append(f"the formula in {ws.title}!{cell.coordinate} gives an error ({worked.code})")
                    continue
                value = _number(worked)
                if live and total and worked is None and (head := _heading(ws, cell.row, cell.column)[0]) and not _COUNTED.search(head):
                    proof.wrong.append(f"{head}: the formula total in {ws.title}!{cell.coordinate} could not be worked out here, so it is not confirmed")
                    continue
                if value is None or abs(value) < 100 and value == int(value):
                    continue
                proof.figures += 1
                proof.found += bool(sources.figure(value))
                if not total or words is None:
                    continue
                label, top = _heading(ws, cell.row, cell.column)
                if not label or _COUNTED.search(label):
                    continue
                name = f"{words.value.strip()[:60]}, {label}" if len(words.value.split()) > 1 else label
                place = sources.total(value)
                if place or (_is_the_sum(ws, sums, cell, top, value) or _formula_holds(ws, sums, cell, top) if live else _adds_up(ws, sums, cell, top, value)):
                    proof.ties.append(Tie(ws.title, name, value, place, cell.coordinate))
                elif live:
                    proof.wrong.append(f"{name}: the formula total in {ws.title}!{cell.coordinate} does not equal the lines above it")
                else:
                    proof.wrong.append(f"{name}: the total {value:,.2f} in {ws.title}!{cell.coordinate} neither stands in your files nor is the sum of the lines above it")
    return proof


def _drawn(chart: Any, sums: Evaluator) -> bool:
    """A chart counts when there are figures behind it."""
    for series in chart.series:
        at = getattr(getattr(getattr(series, "val", None), "numRef", None), "f", "") or ""
        sheet, _, cells = at.rpartition("!")
        if sheet and any(_number(sums.safe(sheet.strip("'").replace("''", "'"), f"{get_column_letter(c)}{r}")) for left, top, right, bottom in [range_boundaries(cells.replace("$", ""))]
                         for r in range(top, bottom + 1) for c in range(left, right + 1)):
            return True
    return False


def _lines_above(ws: Any, sums: Evaluator, column: int, top: int, below: int) -> tuple[dict[int, float], set[int]]:
    """The figures of a column between its heading and a total, and which of them are totals themselves."""
    lines = {r: v for r in range(top + 1, below) if (v := _number(sums.safe(ws.title, f"{get_column_letter(column)}{r}"))) is not None}
    totals = {r for r in lines if any(isinstance(c.value, str) and _TOTAL.match(c.value) for c in ws[r][:4])
              or any(sheet == ws.title and c1 <= column <= c2 and not r1 <= r <= r2 for sheet, c1, r1, c2, r2 in referenced_cells(ws.cell(r, column).value, ws.title))}
    return lines, totals


def _starts(totals: set[int], top: int) -> list[int]:
    """Where the lines of a total can begin: under the heading, after the last total, or after an earlier one when it joins two or more
    that follow it (equity and liabilities, under the total of the assets)."""
    return [top, *([max(totals)] if totals else []), *(k for k in totals if sum(t > k for t in totals) > 1)]


def _is_the_sum(ws: Any, sums: Evaluator, cell: Any, top: int, value: float) -> bool:
    """The sum of the lines above, each once: what is a total already does not count beside its own lines."""
    lines, totals = _lines_above(ws, sums, cell.column, top, cell.row)
    for start in _starts(totals, top):
        for above in ([v for r, v in lines.items() if r > start and r not in totals], [v for r, v in lines.items() if r > start and r in totals]):
            near = 0.011 * max(1, len(above))
            if above and (abs(sum(above) - value) <= near or abs(sum(map(abs, above)) - abs(value)) <= near):
                return True
    return False


def _adds_up(ws: Any, sums: Evaluator, cell: Any, top: int, value: float) -> bool:
    """A typed total is the sum of the lines above it, or follows from the figures beside it (a difference)."""
    if _is_the_sum(ws, sums, cell, top, value):
        return True
    beside = [v for c in range(1, ws.max_column + 1) if c != cell.column and (v := _number(sums.safe(ws.title, f"{get_column_letter(c)}{cell.row}"))) is not None]
    return any(abs(abs(a - b) - abs(value)) <= 0.011 or abs(a + b - value) <= 0.011 for n, a in enumerate(beside) for b in beside[n + 1:]) or abs(sum(beside) - value) <= 0.011 * max(1, len(beside))


_ADDS_ONLY = re.compile(r"[A-Z]{2,}(?=\()")
_ADDING = {"SUM", "SUBTOTAL", "SUMIF", "SUMIFS", "ROUND", "ABS", "N", "IFERROR"}


def _formula_holds(ws: Any, sums: Evaluator, cell: Any, top: int) -> bool:
    """A formula whose result is not the plain sum of the lines above can still be the right total: it takes in every line since the last
    total once (sub-totals, "opening + drawn - repaid" down a column), or it does to the totals beside it what each line does to its own
    figures ("closing = opening + drawn - repaid", a percentage of two totals)."""
    text, letter = str(cell.value), get_column_letter(cell.column)
    used = referenced_cells(text, ws.title)
    if not used:
        return False
    held, totals = _lines_above(ws, sums, cell.column, top, cell.row)
    lines = [r for r, v in held.items() if v]
    if all(sheet != ws.title for sheet, *_ in used):               # taken over from another sheet
        return not lines
    if not any(sheet == ws.title and c1 <= cell.column <= c2 and r1 != cell.row for sheet, c1, r1, c2, r2 in used) and any(sheet == ws.title and r1 == r2 == cell.row for sheet, _, r1, _, r2 in used):
        def as_in(r: int) -> float | None:
            try:
                return _number(sums.formula(Translator(text, cell.coordinate).translate_formula(f"{letter}{r}"), ws.title))
            except Exception:                                      # noqa: BLE001 - a line the rule cannot be read for does not follow it
                return None
        return all((got := as_in(r)) is not None and abs(got - held[r]) <= 0.011 for r in lines)
    if "*" in text or "/" in text or set(_ADDS_ONLY.findall(text.upper())) - _ADDING or any(sheet != ws.title or not c1 <= cell.column <= c2 for sheet, c1, _, c2, _ in used if "IF" not in text.upper()):
        return False

    def taken(formula: str, seen: tuple[int, ...] = ()) -> Counter[int]:
        """The lines a formula takes in, through the sub-totals it names."""
        out: Counter[int] = Counter()
        for sheet, c1, r1, c2, r2 in referenced_cells(formula, ws.title):
            for r in range(max(r1, 1), min(r2, ws.max_row) + 1) if sheet == ws.title and c1 <= cell.column <= c2 else ():
                inner = ws.cell(r, cell.column).value
                if r in subtotals and r not in seen:
                    if not ("SUBTOTAL" in formula.upper() and "SUBTOTAL" in str(inner).upper()):       # Excel passes over one inside another
                        out += taken(str(inner), (*seen, r))
                elif r in lines:
                    out[r] += 1
        return out
    subtotals = {r for r in lines if isinstance(v := ws.cell(r, cell.column).value, str) and v.startswith("=")
                 and any(sheet == ws.title and c1 <= cell.column <= c2 for sheet, c1, _, c2, _ in referenced_cells(v, ws.title))}
    once = taken(text)
    for start in _starts(totals, top):
        for wanted in ([r for r in lines if r > start and r not in totals], [r for r in lines if r > start and r in totals and r not in subtotals]):       # every line, or every typed sub-total
            if wanted and all(once[r] == 1 for r in wanted) and set(once) == set(wanted):
                return True
    return False


# ----------------------------------------------------------------------------------------- everything the user asked for
_LOOSE = frozenset("""a an the of for in on at to by with from and or as is are was were be been it its this that these those please only also just any all each every some other others my me i we our you your
make made create prepare give need want get help show shown list listed find check calculate compute add added include including put work out separate separately different sheet sheets table tables column columns row rows
workpaper working paper papers report format file files excel data detail details summary summarise summarize total totals per against which who whose what how many much there not no than then so do does did has have having
using use based according wise item items entry entries record records value values amount amounts figure figures number one two three new another same both along required requires request requested whether should will can client audit
highest lowest largest biggest top first last most least greatest order sorted sort descending ascending space blank empty room rupee rupees rs inr money paisa paise rupaya rupaye keep place""".split())
_ALIKE = ({"customer", "debtor", "receivable", "party", "client", "buyer"}, {"supplier", "vendor", "creditor", "payable", "party"}, {"sale", "revenue", "turnover", "invoice", "billing"}, {"purchase", "bill", "invoice", "expense"},
          {"gst", "tax", "cgst", "sgst", "igst", "vat"}, {"ageing", "aging", "age", "overdue", "band", "bucket", "slab", "day", "old", "older"}, {"stock", "inventory", "item", "goods"}, {"difference", "variance", "gap", "mismatch"},
          {"change", "movement", "moved", "variance", "growth", "increase", "decrease"}, {"confirmation", "confirm", "confirmed"}, {"book", "ledger"}, {"nrv", "realisable", "realizable", "selling", "market"}, {"duplicate", "twice", "repeated", "repeat"},
          {"month", "monthly"}, {"quarter", "quarterly"}, {"year", "yearly", "annual"}, {"salary", "wage", "payroll", "pay"}, {"bank", "cash"}, {"percentage", "percent", "share", "proportion", "contribution"}, {"average", "avg", "mean"},
          {"remark", "comment", "note", "observation"}, {"cost", "expense", "expenditure"}, {"slow", "moving", "moved", "issue", "issued", "used", "unused"}, {"state", "region", "location", "place"})
_SIGNS = ((r"%", "percentage"), (r"<", "less below lower under"), (r">", "more above greater over exceeding older"), (r"\b20\d\d\b|\d\d-\d\d\b", "year"), (r"more than once", "duplicate twice repeat double two times same entered recorded booked again"), (r" - |\bless\b|\bminus\b", "difference"),
          (r"/ ?1,?00,?000\b|0\.00001\b", "lakh lakhs lac"), (r"/ ?1,?00,?00,?000\b", "crore crores"), (r"/ ?1000\b", "thousand thousands"), (r"\bblank\b|\bempty\b", "not missing without pending unpaid open"), (r"\bascending\b", "earliest oldest soonest lowest smallest"), (r"\bdescending\b", "latest newest recent highest biggest"))
_COLUMN_FOR = re.compile(r"\bcolumns?\b", re.I)
_TO_FILL = re.compile(r"\b(?:columns?|space|blank|empty|confirmations?|remarks?|comments?|references?|ref|sign\w*|working paper|workpaper)\b", re.I)
_LOOK = re.compile(r"\b(?:colou?r|bold|border|font|width|wide|highlight|shade|align|format|green|blue|red|yellow|grey|gray|orange|sum|total)\w*\b", re.I)
NOTHING = "nothing"


def _stem(word: str) -> str:
    for end, put in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("ed", ""), ("s", "")):
        if word.endswith(end) and len(word) - len(end) >= 4 and not word.endswith("ss"):
            return word[:-len(end)] + put
    return word


_UNITS = {"thousand": 1_000, "hazaar": 1_000, "hazar": 1_000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "crore": 10_000_000, "crores": 10_000_000, "cr": 10_000_000}


def _plain_numbers(text: str) -> str:
    """"2,00,000" and "2 lakh" as 200000, so that one figure is one word."""
    text = re.sub(r"(?<=\d),(?=\d)", "", amounts.in_figures(text).casefold())
    return re.sub(rf"(\d+(?:\.\d+)?)\s*({'|'.join(sorted(_UNITS, key=len, reverse=True))})\b", lambda m: f"{float(m.group(1)) * _UNITS[m.group(2)]:.0f}", text)


def _words(text: str) -> list[str]:
    return [w for w in wording.split(_plain_numbers(text)) if w not in _LOOSE and (len(w) > 2 or w.isdigit())]


def _held(word: str, there: set[str]) -> bool:
    stem = _stem(word)
    if stem in there or any(len(stem) >= 5 and (t.startswith(stem[:5]) or stem.startswith(t) and len(t) >= 4) for t in there) or get_close_matches(stem, there, 1, 0.85):
        return True
    return any(stem in group and group & there for group in _ALIKE)


def places(plan: Any) -> dict[str, str]:
    """Every part of the plan that can answer something, under a short name: name -> the words it is made of."""
    from audit_agent.genesis.planner import PROCEDURES
    from audit_agent.workpapers import looks
    out: dict[str, str] = {}
    for name in plan.procedures:
        out[f"check: {PROCEDURES[name][0]}"] = " ".join((name.replace("_", " "), *PROCEDURES[name]))
    for s in plan.sheets:
        out[f"sheet “{s.name}”"] = f"{s.name} {s.each_row} {' '.join(s.tables)}"
        for c in s.columns:
            empty = " (empty, to be filled in by hand)" if c.how == "leave blank" and not c.rule else ""
            out[f"column “{c.name}”" + (f" of “{s.name}”" if len(plan.sheets) > 1 else "") + empty] = f"{c.name} {c.source} {c.rule}"
        if any(c.how != "leave blank" and re.search(r"\bsum\b|\btotal\b|\bcount\b|\bnumber of\b", c.rule, re.I) for c in s.columns):
            out[f"total row at the foot of “{s.name}”"] = "grand total totals sum row line at the bottom foot end last below under all"
        if s.only:
            out[f"only the rows where {s.only}"] = s.only
        if s.order or s.first:
            out[f"rows in the order: {s.order or 'highest first'}" + (f", the first {s.first}" if s.first else "")] = f"{s.order} {s.first or ''}"
    for chart in plan.charts:
        out[f"{chart.kind} chart of “{chart.sheet}”"] = f"{chart.kind} chart graph diagram picture {chart.sheet} {chart.of}"
    for look in plan.looks:
        out[f"look: {looks.what(look)}, {looks.value(look)}"] = f"{looks.what(look)} {looks.value(look)} {look.part} {look.do} colour color font format cell around line box" + (" thin fine single grid everywhere every all whole" if look.do == "borders" else "")
    return out


def words_of(texts: Iterable[str]) -> set[str]:
    """The words of the texts by their stems, with what the signs in them mean ("<" is below, "/ 100000" is in lakhs)."""
    text = _plain_numbers(" ".join(texts))
    for sign, meant in _SIGNS:
        text += " " + meant if re.search(sign, text) else ""
    if len(re.findall(r"\bwhere [^=]{2,40} = '", text)) > 1:             # a column for every class, a row for each of the others
        text += " across along down side cell grid matrix columns"
    return {_stem(w) for w in wording.split(text)}


def doubtful(plan: Any) -> list[tuple[Any, list[str]]]:
    """The wishes in which some word stands nowhere in the plan, with these words. A wish whose words all stand there is answered."""
    parts = places(plan)
    there = words_of(words for name, words in parts.items() if not name.endswith("by hand)"))       # an empty column answers nothing but the wish for that column
    heads = words_of(f"{c.name} {c.source}" for s in plan.sheets for c in s.columns if c.how != "leave blank" or c.rule)
    out = []
    for a in plan.asks:
        empty = words_of(c.name for s in plan.sheets for c in s.columns if c.how == "leave blank") if _TO_FILL.search(a.means) else set()
        own = bool(heads) and bool(_COLUMN_FOR.search(a.means)) and not _LOOK.search(a.means)      # a column that was asked for has to be there by name
        lost = [w for w in dict.fromkeys(_words(a.means)) if not _held(w, heads | empty if own else there | empty)]
        if lost:
            out.append((a, lost))
    return out


_JUDGE = """You check a plan for an Excel workbook before it is made. For each wish of the user you get the parts of the plan. Name the part that delivers the wish. A wish is delivered only when the finished workbook will really show it: a wish for interest needs a column or a check that works interest out; a wish for a chart needs a chart. When no part delivers it, answer "nothing". Do not be polite: a missed wish is worse than a second look. JSON only."""


def unanswered(plan: Any, gateway: Gateway, engagement_id: str = "") -> list[tuple[Any, str]]:
    """(wish, what of it is missing) for the wishes nothing in the plan delivers. Only wishes the words leave open are put to the model."""
    open_ = doubtful(plan)
    if not open_:
        return []
    parts = places(plan)
    listed = "\n".join(f"- {name}" + (f": {c.rule}" if (c := _column_of(plan, name)) is not None and c.rule else "") for name in parts)
    keys = [f"wish {n}" for n in range(1, len(open_) + 1)]
    one = {"type": "object", "properties": {"looked_for": {"type": "string", "maxLength": 80}, "delivered_by": {"type": "string", "enum": [*parts, NOTHING]}}, "required": ["looked_for", "delivered_by"]}
    form = {"type": "object", "properties": {k: one for k in keys}, "required": keys}
    ask = f"Parts of the plan:\n{listed}\n\n" + "\n".join(f"{k}: {a.means} (in the user's words: {a.words})" for k, (a, _) in zip(keys, open_))
    try:
        reply = gateway.ask(Call("checking", [{"role": "system", "content": _JUDGE}, {"role": "user", "content": ask}], engagement_id=engagement_id, timeout=90, prefer_local=False, avoid_model=plan.model, schema=form, request=plan.request,
                                 instruction=_JUDGE, options={"temperature": 0, "num_predict": 60 * len(keys) + 40, "num_ctx": 8192}))
    except GatewayError:
        return []
    plan.checked_by = reply.model
    said = {k: str((v or {}).get("delivered_by") or "") for k, v in (reply.data or {}).items()}
    plan.answers |= {a.words: said[k] for k, (a, _) in zip(keys, open_) if said.get(k) not in (None, "", NOTHING)}
    return [(a, " ".join(lost)) for k, (a, lost) in zip(keys, open_) if said.get(k) == NOTHING]


def undone(plan: Any, changed: Sequence[tuple[str, str, Any, Any]], gateway: Gateway, engagement_id: str = "") -> list[Any]:
    """The wishes of a follow-up that no change of the plan speaks for. ``changed`` as ``planner.differences`` gives it."""
    asks = [a for a in plan.asks if not (_LOOK.search(a.means) and plan.looks and not _COLUMN_FOR.search(a.means))]
    if not asks or not changed:
        return asks
    lines = {f"{what}, on “{where}”" + (f": {now}" if now else ""): f"{what} {where} {was or ''} {now or ''}" for what, where, was, now in changed}
    open_ = [a for a in asks if any(not _held(w, {_stem(x) for x in wording.split(_plain_numbers(" ".join(lines.values())))}) for w in _words(re.sub(r"\b(?:remov|delet|chang|miss|forg|sort|only|keep|order|new|extra)\w*", " ", a.means)))]
    for a in asks:
        if a not in open_:
            plan.answers[a.words] = next(iter(lines))
    if not open_:
        return []
    keys = [f"wish {n}" for n in range(1, len(open_) + 1)]
    one = {"type": "object", "properties": {"done_by": {"type": "string", "enum": [*lines, NOTHING]}}, "required": ["done_by"]}
    ask = "Changes made to the workbook:\n" + "\n".join(f"- {x}" for x in lines) + "\n\n" + "\n".join(f"{k}: {a.means} (in the user's words: {a.words})" for k, a in zip(keys, open_))
    system = 'You check whether a workbook was changed as the user asked. For each wish name the change that does it, or "nothing" when none does. JSON only.'
    try:
        reply = gateway.ask(Call("checking", [{"role": "system", "content": system}, {"role": "user", "content": ask}], engagement_id=engagement_id, timeout=90, prefer_local=False, avoid_model=plan.model, request=plan.request, instruction=system,
                                 schema={"type": "object", "properties": {k: one for k in keys}, "required": keys}, options={"temperature": 0, "num_predict": 60 * len(keys) + 40, "num_ctx": 8192}))
    except GatewayError:
        return []
    plan.checked_by = reply.model
    said = {k: str((v or {}).get("done_by") or "") for k, v in (reply.data or {}).items()}
    plan.answers |= {a.words: said[k] for k, a in zip(keys, open_) if said.get(k) not in (None, "", NOTHING)}
    return [a for k, a in zip(keys, open_) if said.get(k) == NOTHING]


def why_not(plan: Any, wish: str) -> str:
    """Why a wish is not fulfilled: the files do not hold it (then there is an empty column for it), or nothing answers it."""
    a = next((a for a in plan.asks if a.words == wish), None)
    for c in (c for s in plan.sheets for c in s.columns if c.how == "leave blank" and not c.rule):
        there = {_stem(w) for w in _words(c.name)}
        if a is not None and there and any(_held(w, there) for w in _words(a.means)):
            return f"your files hold no figure for it, so the column “{c.name}” is empty"
    return "nothing in this reply answers it"


def where_answered(plan: Any) -> list[tuple[str, str]]:
    """(the wish in the user's words, the part of the plan that answers it), for the sheet "Checks"."""
    parts = places(plan)
    out = []
    for a in plan.asks:
        if a.words in plan.uncovered:
            out.append((a.words, "not done, see the top of the reply"))
            continue
        said = {_stem(w) for w in _words(f"{a.means} {a.words}")}
        weight = {name: sum(_held(w, {_stem(x) for x in wording.split(words.casefold())}) for w in said) for name, words in parts.items()}
        best = max(weight, key=lambda name: weight[name], default="")
        out.append((a.words, plan.answers.get(a.words) or (best if best and weight[best] else next(iter(parts), ""))))
    return out


def _column_of(plan: Any, name: str) -> Any:
    return next((c for s in plan.sheets for c in s.columns if name.startswith(f"column “{c.name}”")), None)


# ------------------------------------------------------------------------------------- does the table keep to its plan?
def refused(made: Any, plan: Any, ends: Any, frames: Sequence[Any] = (), ties: Sequence[dict[str, Any]] = ()) -> list[str]:
    """Why a finished table may not be called Completed: a condition on days its rows do not keep, rows that were to be taken out, a group left
    empty that the file has rows for, empty cells looked for where the file says "No", figures nobody could work out, and what it does not do
    although the plan says so. No model is asked."""
    if nothing := nothing_left(made, plan, frames):
        return [*nothing, *removal.kept(made, plan, ends, frames), *made.part]
    return [*when.kept(made, plan, ends, frames), *recount.differences(made, ends, frames), *removal.kept(made, plan, ends, frames), *groups.emptied(made, plan, ends, frames), *blanks.looked_past(made, plan), *made.part, *cash_class.missing(made), *kept(made, ties)]


def nothing_left(made: Any, plan: Any, frames: Sequence[Any] = ()) -> list[str]:
    """A table without a row although the file has some is a question and no result: the condition may have been read wrongly, or everything was
    taken out. Only a form, in which no column takes anything from the file, is meant to be empty."""
    sheet, table = made.sheet, made.table
    f = made.main if made.main is not None else next((f for f in [*made.frames, *frames] if f.name in sheet.tables), None)
    if table is None or len(table) or f is None or not len(f.df) or all(c.how == "leave blank" for c in sheet.columns):
        return []
    taken = [words for words, entry in plan.removed.items() if f.name in entry.get("tables", {})]
    if taken:
        return [f"“{sheet.name}” is empty: after {' and '.join(f'“{w}”' for w in taken)} was taken out, none of the {len(f.df)} rows of {f.source} is left. Is that what you want, or which rows should stay?"]
    return [f"“{sheet.name}” is empty: none of the {len(f.df)} rows of {f.source} meets {sheet.only or made.none_found or 'its condition'}. Is that what you expect, or did you mean other rows?"]


def kept(made: Any, ties: Sequence[dict[str, Any]] = ()) -> list[str]:
    """What the finished table does not do although the plan says so."""
    table, sheet = made.table, made.sheet
    if table is None or not len(table):
        return []
    out = []
    if sheet.first and len(table) > sheet.first:
        out.append(f"“{sheet.name}” has {len(table)} rows, but {sheet.first} were asked for")
    if sheet.order and len(table) > 2:
        named = next((c for c in sorted(table.columns, key=lambda c: -len(str(c))) if len(str(c)) > 1 and str(c).casefold() in sheet.order.casefold()), None)
        values = [v for v in table[named] if isinstance(v, (int, float, pd.Timestamp)) and v == v] if named is not None else []
        if len(values) == len(table) and values != sorted(values) and values != sorted(values, reverse=True) and not (all(isinstance(v, (int, float)) for v in values) and [abs(v) for v in values] == sorted(map(abs, values), reverse=True)):
            out.append(f"“{sheet.name}” is not in the order “{sheet.order}”")
    if not sheet.only and not sheet.first and not made.none_found:
        lost = max((t["rows_left_out"] for t in ties if t["sheet"] == sheet.name and not t["cut"]), default=0)
        if lost > 0:
            out.append(f"“{sheet.name}”: {lost} rows of {made.main.source if made.main is not None else 'your file'} are in no row of the table, and nobody asked to leave them out")
    if made.rows.of and any(len(x) > 1 for x in made.rows.of):                    # rows put together: each name stands once
        names = [c.name for c in sheet.columns if c.how == "copy" and not table[c.name].map(lambda v: isinstance(v, (int, float))).any()]
        twice = table[names].astype(str).duplicated().sum() if names else 0
        if twice:
            out.append(f"“{sheet.name}”: {twice} rows stand twice under the same {' and '.join(names[:2])}")
    return out
