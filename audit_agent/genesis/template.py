"""Roll a previous-year (or firm) working paper forward to the current year, in its own format.

The template's own workbook is the output: its sheets, layout, formats, formulas and references are kept. Only
these change, each recorded in a "Roll-forward notes" sheet with where the new value came from:

* **Figures.** A figure cell (a typed number, not a formula) is read by its row's label and its column's
  heading. A column headed with a period moves one period on. The new current-year figure comes from this
  year's client data, and the new previous-year figure from this year's data where it shows one (else from last
  year's working paper, said so). A figure with no source is left blank and listed, never carried over.
* **Other columns** of a listing (ageing buckets, dates, rates) come from the matching column of this year's
  listing.
* **New items** in this year's data (a new party, a new asset) are inserted as rows inside the listing, with the
  row's formulas and formats, and every formula below or pointing at it is moved so the totals still cover them.
  Items no longer in the data are kept, with no figure, and listed.
* **Data sheets.** A sheet that holds pasted client data (a trial balance under the working) is refilled with
  this year's data, and ranges that pointed at its last row are extended.
* **Headings** move one period on ("As at 31.03.2025" -> "As at 31.03.2026"; "FY 2024-25" -> "FY 2025-26").
* **Last year's judgements** (conclusions, remarks, sign-offs) are not carried forward: the cell is marked for
  the current year and last year's words are kept in a cell comment.
"""

from __future__ import annotations

import datetime as dt
import re
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.comments import Comment
from openpyxl.formula.translate import Translator
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from audit_agent.workpapers.readers import Inputs, match, num, period_of, similarity, words

from .xlformula import extend_range_end, referenced_cells, shift_rows

MISSING = PatternFill("solid", fgColor="FCE4D6")   # no source found: needs the preparer
UPDATE = PatternFill("solid", fgColor="FFF2CC")    # judgement to be redone for this year
NEW = PatternFill("solid", fgColor="E2EFDA")       # inserted for an item new this year

FORMAT_WORDS = re.compile(r"same\s+(?:format|layout|template|working|structure|style)|(?:this|that|the|my|our|given|attached|"
                          r"previous|prior|last)\s+(?:year'?s?\s+)?(?:format|template|layout)|\bin\s+(?:the|this)\s+format\b|"
                          r"(?:previous|prior|last)\s+year'?s?\s+(?:working|workpaper|work\s*paper|wp|file)|"
                          r"\broll\s*-?\s*forward\s+(?:the\s+|this\s+|my\s+|our\s+|last\s+year'?s?\s+)?(?:py\b|previous|"
                          r"prior|working|workpaper|work\s*paper|wp\b|file|template|schedule\s+(?:to|for|into))|"
                          r"\btemplate\b|\bas\s+per\s+(?:the\s+)?(?:format|template|attached)", re.I)
TEMPLATE_NAME = re.compile(r"(?:^|[\W_])(?:py|previous|prior|last|format|template|wp|working|workings|fy\s*\d{2}\W?\d{0,2}|"
                           r"\d{4}\W\d{2})(?:$|[\W_])", re.I)
REMARK_HEADER = re.compile(r"remark|comment|observation|conclusion|explanation|status|reason|auditor'?s?\s+note|"
                           r"management\s+response|follow[\s-]*up", re.I)
JUDGEMENT = re.compile(r"conclu|satisf|no\s+(?:exception|material|issue|discrepanc)|we\s+have|verified|vouched|agreed|"
                       r"found|observ|recommend|fairly|properly|reasonable|in\s+order|nothing\s+(?:came|has)|appears", re.I)
SIGN_OFF = re.compile(r"^\W*(?:prepared|reviewed|checked|approved|signed)\s*(?:by|on|date)?\W*$|^\W*(?:preparer|reviewer|"
                      r"date\s+of\s+(?:preparation|review)|review\s+date|prepared\s+date|initials?)\W*$", re.I)


def _header_tokens(text: str) -> list[str]:
    t = str(text or "").casefold()
    t = re.sub(r"\b(?:above|more\s+than|over|greater\s+than|beyond|exceeding)\b|>\s*=?", " > ", t)
    t = re.sub(r"\b(?:upto|up\s+to|less\s+than|below|within)\b|<\s*=?", " < ", t)
    t = re.sub(r"(\d)\s*(?:-|–|to)\s*(\d)", r"\1-\2", t)
    t = re.sub(r"\bdays?\b|\bdys?\b|\bmonths?\b|\brs\.?|\binr\b|\bamount\b|\bamt\b", " ", t)
    return re.findall(r"\d+-\d+|\d+|[a-z]+|[<>]", t)


def hmatch(a: str, b: str) -> float:
    """How alike two column headings are, reading bands as bands: "0-30 days" = "0 - 30 Days", ">90" = "Above 90 days"."""
    ta, tb = _header_tokens(a), _header_tokens(b)
    na, nb = [x for x in ta if x[0].isdigit()], [x for x in tb if x[0].isdigit()]
    if na or nb:
        if na != nb or ([x for x in ta if x in "<>"] != [x for x in tb if x in "<>"]):
            return 0.0
        rest_a, rest_b = {x for x in ta if x.isalpha()}, {x for x in tb if x.isalpha()}
        return 1.0 if not (rest_a ^ rest_b) else 0.8 if not rest_a or not rest_b or rest_a & rest_b else 0.7
    return max(match(a, b), similarity(a, b) if a and b else 0.0)


def wants_format(request: str) -> bool:
    return bool(FORMAT_WORDS.search(request or ""))


# ----------------------------------------------------------------------------------------- the template
def _formula_count(path: Path) -> int:
    try:
        wb = load_workbook(path, read_only=True)
    except Exception:
        return 0
    count = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            count += sum(1 for v in row if isinstance(v, str) and v.startswith("="))
    wb.close()
    return count


def _latest_year(path: Path) -> int:
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return 0
    years = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(max_row=12, values_only=True):
            for v in row:
                if isinstance(v, (dt.date, dt.datetime)):
                    years.append(v.year)
                elif isinstance(v, str) and (p := period_of(v)):
                    years.append(int(p))
    wb.close()
    return max(years, default=0)


def pick_template(files: list[Path], request: str) -> tuple[Path | None, list[Path], str]:
    """(template, the current-year files, why). The template is the workbook the request or its name points to;
    otherwise the one with the most formulas, then the earliest period. With one file there is nothing to roll
    forward into, which is said."""
    books = [f for f in files if f.suffix.lower() in (".xlsx", ".xlsm")]
    if len(files) < 2 or not books:
        return None, files, ("To prepare this year's working in last year's format I need both last year's working "
                             "paper and this year's data. Please attach the one that is missing.")
    named = [f for f in books if f.name.casefold() in request.casefold() or f.stem.casefold() in request.casefold()]
    scored = []
    for f in books:
        score = 3.0 * bool(TEMPLATE_NAME.search(f.stem)) + min(_formula_count(f), 200) / 40 + 5.0 * (f in named)
        scored.append((score, -_latest_year(f), f))
    scored.sort(key=lambda x: (-x[0], x[1]))
    if len(scored) > 1 and scored[0][:2] == scored[1][:2]:
        return None, files, ("I could not tell which file is last year's working paper and which is this year's data. "
                             "Please say which file is the format to follow.")
    template = scored[0][2]
    why = "named in your request" if template in named else "its name and formulas mark it as the working paper"
    return template, [f for f in files if f != template], why


@dataclass
class Column:
    letter: str
    index: int
    header: str
    period: int | None


@dataclass
class SheetModel:
    name: str
    header_row: int
    label_cols: list[int]
    columns: list[Column]
    body: list[int]                 # rows below the header that hold a label or a figure
    first_value_col: int
    is_data_sheet: bool = False
    serial_col: int | None = None
    main_label: int | None = None


def _text(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v)).strip() if isinstance(v, str) else ""


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _period(text: str) -> int | None:
    if not text:
        return None
    if re.search(r"\b(?:19|20)\d\d\b", text) or re.search(r"(20\d\d)\s*[-–/]\s*(\d\d)\b", text):
        p = period_of(text)
        return int(p) if p else None
    return None


def _group_row(row) -> bool:
    """A row of group headings over the column headings ("Ageing" over "0-30 | 31-90"): two or more short texts,
    no figures, no sign-off, not a title."""
    texts = [_text(v) for v in row if _text(v)]
    return len(texts) >= 2 and not any(_is_number(v) or isinstance(v, (dt.date, dt.datetime)) for v in row) and \
        not any(SIGN_OFF.match(t) for t in texts) and all(len(t) <= 40 for t in texts)


def model_sheet(ws, values) -> SheetModel | None:
    """Where a sheet's headings, labels and figure columns are."""
    rows = list(values.iter_rows(min_row=1, max_row=min(values.max_row, 400), values_only=True))
    forms = list(ws.iter_rows(min_row=1, max_row=min(ws.max_row, 400), values_only=True))
    best, best_score = None, 0
    for r, row in enumerate(rows[:30]):
        texts = [c for c, v in enumerate(row) if _text(v)]
        if len(texts) < 2:
            continue
        below = [x for x in rows[r + 1: r + 14] if any(_is_number(v) for v in x)] + \
                [x for x in forms[r + 1: r + 14] if any(isinstance(v, str) and v.startswith("=") for v in x)]
        if len(below) >= 2 and len(texts) > best_score:
            best, best_score = r, len(texts)
    if best is None:
        return None
    header = best
    width = max(len(r) for r in rows) if rows else 0
    figure_cols, serial_col = [], None
    for c in range(width):
        cells = [(rows[r][c] if c < len(rows[r]) else None, forms[r][c] if c < len(forms[r]) else None)
                 for r in range(header + 1, len(rows))]
        numeric = sum(1 for v, f in cells if _is_number(v) or (isinstance(f, str) and f.startswith("=")))
        ints = [int(v) for v, f in cells if _is_number(v) and float(v).is_integer()]
        serial = len(ints) >= 2 and ints == list(range(ints[0], ints[0] + len(ints))) and ints[0] in (0, 1) \
            and not any(isinstance(f, str) and f.startswith("=") for _, f in cells)
        if serial and serial_col is None:
            serial_col = c
        if numeric >= 2 and not serial:
            figure_cols.append(c)
    if not figure_cols:
        return None
    first = min(figure_cols)
    label_cols = [c for c in range(first) if sum(1 for r in range(header + 1, len(rows))
                                                 if c < len(rows[r]) and _text(rows[r][c])) >= 1]
    columns = []
    for c in range(width):
        if c in label_cols or c == serial_col:
            continue
        heading_rows = [header - 1] if header >= 1 and _group_row(rows[header - 1]) else []
        heading_rows.append(header)
        parts = [_text(rows[r][c]) for r in heading_rows if c < len(rows[r]) and _text(rows[r][c])]
        dates = [rows[r][c] for r in heading_rows if c < len(rows[r]) and isinstance(rows[r][c], (dt.date, dt.datetime))]
        text = " ".join(dict.fromkeys(parts))
        period = _period(text) if text else (dates[-1].year if dates else None)
        if dates and period is None:
            period = dates[-1].year
        if c in figure_cols or text:
            columns.append(Column(get_column_letter(c + 1), c, text, period))
    body = [r + 1 for r in range(header + 1, len(rows))
            if any(_text(rows[r][c]) for c in label_cols if c < len(rows[r])) or
            any(_is_number(v) for v in rows[r]) or any(isinstance(f, str) and f.startswith("=") for f in forms[r])]
    model = SheetModel(ws.title, header + 1, label_cols, columns, body, first, serial_col=serial_col)
    model.main_label = _main_label_col(values, model)
    formulas = sum(1 for r in forms for v in r if isinstance(v, str) and v.startswith("="))
    model.is_data_sheet = formulas == 0 and len(body) >= 3  # confirmed by roll_forward: other sheets must read it
    return model


def _main_label_col(values, model: SheetModel) -> int | None:
    """The column that describes each row: the one whose texts have the most words (not a ref or code column)."""
    best, best_words = None, 0.0
    for c in model.label_cols:
        texts = [_text(values.cell(r, c + 1).value) for r in model.body]
        texts = [t for t in texts if t]
        if not texts:
            continue
        avg = sum(len(words(t)) for t in texts) / len(texts)
        if avg > best_words:
            best, best_words = c, avg
    return best


def row_label(values, model: SheetModel, r: int) -> str:
    main = getattr(model, "main_label", None)
    if main is not None:
        text = _text(values.cell(r, main + 1).value)
        if text:
            return text
    return " ".join(_text(values.cell(r, c + 1).value) for c in model.label_cols if _text(values.cell(r, c + 1).value))


def heading_above(values, model: SheetModel, r: int) -> str:
    for rr in range(r - 1, model.header_row, -1):
        has_figure = any(_is_number(values.cell(rr, col.index + 1).value) for col in model.columns)
        label = row_label(values, model, rr)
        if label and not has_figure:
            return label
    return ""


# ------------------------------------------------------------------------------------- this year's data
@dataclass
class Found:
    value: Any
    source: str
    score: float
    label: str


class Index:
    """This year's figures, findable by label and by period or column heading."""

    def __init__(self, data: Inputs):
        self.data = data
        self.lines = []   # (label, section, period, Fig)
        for s in data.statements:
            for line in s.lines:
                for period, fig in line.values.items():
                    self.lines.append((line.label, line.section, int(period), fig))
        self.tables = data.tables

    def by_period(self, label: str, heading: str, period: int) -> list[Found]:
        out = []
        for lab, section, p, fig in self.lines:
            if p != period:
                continue
            score = match(label, lab)
            if score >= 0.75:
                score += 0.2 * similarity(heading, section.split(" › ")[-1] if section else "") if heading else 0
                out.append(Found(float(fig), fig.src, score, lab))
        for t in self.tables:
            cols = [c for c in t.columns if _period(c) == period and t.kinds.get(c) == "number"]
            if not cols or not t.key:
                continue
            for rec in t.records:
                key = " ".join(_text(rec[c]) for c in t.columns if t.kinds.get(c) == "text" and _text(rec[c]))
                score = max(match(label, _text(rec[t.key])), match(label, key))
                if score >= 0.75:
                    for c in cols[:1]:
                        v = num(rec[c])
                        if v is not None:
                            letter = get_column_letter(t.positions[c] + 1)
                            out.append(Found(v, f"{t.source} › {t.name}!{letter}{rec['_row']}", score, _text(rec[t.key])))
        return sorted(out, key=lambda f: -f.score)

    def table_for(self, labels: list[str], headers: list[str]):
        """The listing of this year that is the same listing as a template sheet: most shared item labels and
        column headings."""
        best, best_score = None, 0.0
        for t in self.tables:
            if not t.key:
                continue
            keys = [_text(r[t.key]) for r in t.records]
            shared = sum(1 for l in labels if any(match(l, k) >= 0.85 for k in keys))
            heads = sum(1 for h in headers if h and any(hmatch(h, c) >= 0.7 for c in t.columns))
            score = shared + 0.5 * heads
            if score > best_score and (shared >= max(1, len(labels) * 0.3) or heads >= max(2, len(headers) * 0.6)):
                best, best_score = t, score
        return best


# ------------------------------------------------------------------------------------------- roll forward
@dataclass
class Report:
    template: str
    old_year: int | None
    new_year: int | None
    filled: list[dict[str, Any]] = field(default_factory=list)       # cell <- source
    carried: list[dict[str, Any]] = field(default_factory=list)      # new PY taken from last year's working paper
    missing: list[dict[str, Any]] = field(default_factory=list)      # no source: left blank
    differs: list[dict[str, Any]] = field(default_factory=list)      # last year's figure differs in this year's data
    inserted: list[dict[str, Any]] = field(default_factory=list)
    not_in_data: list[dict[str, Any]] = field(default_factory=list)
    refreshed: list[dict[str, Any]] = field(default_factory=list)    # data sheets refilled
    headings: list[dict[str, Any]] = field(default_factory=list)
    judgements: list[dict[str, Any]] = field(default_factory=list)
    formulas_before: int = 0
    formulas_after: int = 0
    shifts: dict[str, list[tuple[int, int]]] = field(default_factory=dict)  # sheet -> [(at, by)] row insertions
    notes: list[str] = field(default_factory=list)


def _shift_years(text: str, by: int) -> str:
    """"FY 2024-25" -> "FY 2025-26"; "31/03/2025" -> "31/03/2026"; "2025" -> "2026"."""
    def span(m: re.Match) -> str:
        end = m.group(3)
        moved = f"{(int(end) + by) % 100:02d}" if len(end) == 2 else str(int(end) + by)
        return f"{int(m.group(1)) + by}{m.group(2)}{moved}"
    text = re.sub(r"\b(20\d\d)(\s*[-–/]\s*)(\d{4}|\d{2})\b(?![./-]\d)", span, text)
    return re.sub(r"(?<!\d{4}[-–/])(?<!\d{4} [-–/] )\b(19\d\d|20\d\d)\b(?!\s*[-–/]\s*\d{2})",
                  lambda m: str(int(m.group(1)) + by), text)


def _two_digit_years(text: str, by: int) -> str:
    """Dates written with two-digit years ("31.03.25") move on too."""
    return re.sub(r"\b(\d{1,2}[./-]\d{1,2}[./-])(\d{2})\b(?![./-]?\d)", lambda m: f"{m.group(1)}{(int(m.group(2)) + by) % 100:02d}", text)


def _move(cell_date, by: int):
    try:
        return cell_date.replace(year=cell_date.year + by)
    except ValueError:  # 29 February
        return cell_date.replace(year=cell_date.year + by, day=28)


def roll_forward(template: Path, data: Inputs, out: Path, new_year: int | None = None) -> Report:
    wb = load_workbook(template)                    # formulas and formats, as written
    values = load_workbook(template, data_only=True)  # last year's figures, as Excel last showed them
    index = Index(data)
    models = {ws.title: model_sheet(ws, values[ws.title]) for ws in wb.worksheets}
    read_by_others = {target for ws in wb.worksheets for row in ws.iter_rows() for c in row
                      if isinstance(c.value, str) and c.value.startswith("=")
                      for target, *_ in referenced_cells(c.value, ws.title) if target != ws.title}
    for title, m in models.items():
        if m and m.is_data_sheet and title not in read_by_others:
            m.is_data_sheet = False
    old_years = [c.period for m in models.values() if m for c in m.columns if c.period]
    old_year = max(old_years) if old_years else (_latest_year(template) or None)
    if new_year is None:
        end = data.period_end
        new_year = end.year if end else (old_year + 1 if old_year else None)
    by = (new_year - old_year) if (new_year and old_year) else 0
    report = Report(template.name, old_year, new_year)
    report.formulas_before = sum(1 for ws in wb.worksheets for row in ws.iter_rows() for c in row
                                 if isinstance(c.value, str) and c.value.startswith("="))
    if not by:
        report.notes.append("The template's year could not be told from its headings, so periods were not moved on; "
                            "figures were filled for the columns as headed.")

    # 1. data sheets first: other sheets' formulas read them
    for ws in wb.worksheets:
        m = models[ws.title]
        if m and m.is_data_sheet:
            _refresh_data_sheet(wb, ws, values[ws.title], m, index, report)

    for ws in wb.worksheets:
        m = models[ws.title]
        if not m or m.is_data_sheet:
            _shift_text(ws, values[ws.title], None, by, report)
            continue
        _fill_sheet(wb, ws, values[ws.title], m, index, old_year, by, report)
        _shift_text(ws, values[ws.title], m, by, report)

    report.formulas_after = sum(1 for ws in wb.worksheets for row in ws.iter_rows() for c in row
                                if isinstance(c.value, str) and c.value.startswith("="))
    _notes_sheet(wb, report)
    wb.calculation.fullCalcOnLoad = True  # Excel recalculates every formula when the file is opened
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return report


def _shift_text(ws, values, m: SheetModel | None, by: int, report: Report) -> None:
    """Headings, titles and dates outside the figures move on; last year's judgements and sign-offs are cleared."""
    body = set(m.body) if m else set()
    header = m.header_row if m else 0
    remark_cols = {c.index for c in (m.columns if m else []) if REMARK_HEADER.search(c.header)}
    # a remarks column holding a few repeated one- or two-word entries ("Opening", "Closed", "Yes") is a status
    # field of the data, not last year's view
    categorical = set()
    for c in remark_cols:
        texts = [_text(ws.cell(r, c + 1).value) for r in (m.body if m else [])]
        texts = [t for t in texts if t]
        if len(texts) >= 4 and all(len(words(t)) <= 2 for t in texts) and len(set(texts)) <= max(3, len(texts) // 3):
            categorical.add(c)
    for row in ws.iter_rows():
        for cell in row:
            v = cell.value
            if isinstance(v, str) and v.startswith("="):
                continue
            in_body = cell.row in body and cell.row > header
            if isinstance(v, str):
                text = v.strip()
                left = ws.cell(cell.row, cell.column - 1).value if cell.column > 1 else None
                if isinstance(left, str) and SIGN_OFF.match(left) and text:
                    _judgement(cell, f"To be signed for {report.new_year or 'this year'}", report, "sign-off")
                    continue
                # in a remarks column only words of judgement or explanation are last year's view; short repeated
                # entries ("Opening", "Closed", "Yes") are data and stay
                reads_as_view = cell.column - 1 not in categorical or bool(JUDGEMENT.search(text))
                if (cell.column - 1 in remark_cols and in_body and reads_as_view) or \
                        (len(text) > 50 and JUDGEMENT.search(text) and not in_body):
                    _judgement(cell, f"To be updated for {report.new_year or 'this year'}", report, "judgement")
                    continue
                if by and not in_body:
                    new = _two_digit_years(_shift_years(v, by), by) if re.search(r"\d", v) else v
                    if new != v:
                        report.headings.append({"cell": f"{ws.title}!{cell.coordinate}", "was": v, "now": new})
                        cell.value = new
            elif isinstance(v, (dt.date, dt.datetime)) and by and (not in_body or cell.row <= header):
                if any(isinstance(x.value, str) and SIGN_OFF.match(x.value) for x in ws[cell.row]):
                    _judgement(cell, f"To be dated for {report.new_year or 'this year'}", report, "sign-off")
                    continue
                cell.value = _move(v, by)
                report.headings.append({"cell": f"{ws.title}!{cell.coordinate}", "was": str(v), "now": str(cell.value)})


def _judgement(cell, text: str, report: Report, kind: str) -> None:
    old = cell.value
    report.judgements.append({"cell": f"{cell.parent.title}!{cell.coordinate}", "kind": kind, "last_year": str(old)})
    cell.comment = Comment(f"Last year: {old}", "GenesisAI")
    cell.value = text
    cell.fill = UPDATE


def _period_map(m: SheetModel, old_year: int | None, by: int) -> dict[int, int]:
    """Column -> the period it shows after rolling forward."""
    return {c.index: c.period + by for c in m.columns if c.period}


def _fill_sheet(wb, ws, values, m: SheetModel, index: Index, old_year: int | None, by: int, report: Report) -> None:
    targets = _period_map(m, old_year, by)
    figure_cols = [c for c in m.columns if c.index >= m.first_value_col]
    attr_cols = [c for c in figure_cols if c.period is None and not REMARK_HEADER.search(c.header)]
    item_rows = []
    for r in m.body:
        label = row_label(values, m, r)
        has_constant = any(_is_number(ws.cell(r, c.index + 1).value) for c in figure_cols)
        if label and has_constant:
            item_rows.append((r, label))
    table = index.table_for([l for _, l in item_rows], [c.header for c in attr_cols]) if attr_cols or item_rows else None
    matched_keys: set[int] = set()

    for r, label in item_rows:
        heading = heading_above(values, m, r)
        record = None
        if table is not None:
            scored = [(max(match(label, _text(rec[table.key])), 0), i, rec) for i, rec in enumerate(table.records)]
            scored = [s for s in scored if s[0] >= 0.85]
            if scored:
                top = max(s[0] for s in scored)
                best = [s for s in scored if s[0] == top]
                if len(best) == 1:
                    record = best[0][2]
                    matched_keys.add(best[0][1])
        for col in figure_cols:
            cell = ws.cell(r, col.index + 1)
            if not _is_number(cell.value):
                continue  # formulas and text stay as they are
            where = f"{ws.title}!{cell.coordinate}"
            old = cell.value
            if col.period is not None:
                target = targets[col.index]
                found = index.by_period(label, heading, target)
                found = [f for f in found if f.score >= found[0].score - 1e-9] if found else []
                distinct = {round(f.value, 2) for f in found}
                if found and len(distinct) == 1:
                    cell.value = found[0].value
                    report.filled.append({"cell": where, "label": label, "period": target, "value": found[0].value,
                                          "source": found[0].source})
                    if old_year and target == old_year:
                        last = _old_value(ws, values, r, m, old_year)
                        if last is not None and abs(last - found[0].value) > max(0.06, abs(last) * 0.0005):
                            report.differs.append({"cell": where, "label": label, "last_year_working": last,
                                                   "this_year_data": found[0].value, "source": found[0].source})
                    continue
                if found and len(distinct) > 1:
                    report.notes.append(f"{where} ({label}, {target}): more than one figure fits "
                                        f"({', '.join(f'{v:,.2f}' for v in sorted(distinct))}); left blank.")
                if old_year and target == old_year:
                    last = _old_value(ws, values, r, m, old_year)
                    if last is not None:
                        cell.value = last
                        report.carried.append({"cell": where, "label": label, "period": target, "value": last,
                                               "source": f"{report.template} › {ws.title}!{_old_cell(m, r, old_year)}"})
                        continue
                cell.value = None
                cell.fill = MISSING
                report.missing.append({"cell": where, "label": label, "column": col.header, "period": target,
                                       "last_year": old})
            else:
                value, source = _from_record(table, record, col.header)
                if value is not None:
                    cell.value = value
                    report.filled.append({"cell": where, "label": label, "period": None, "value": value, "source": source,
                                          "column": col.header})
                else:
                    cell.value = None
                    cell.fill = MISSING
                    report.missing.append({"cell": where, "label": label, "column": col.header, "period": None,
                                           "last_year": old})
        if table is not None and record is None:
            report.not_in_data.append({"sheet": ws.title, "row": r, "label": label})
            prefix = f"{ws.title}!"
            report.missing = [x for x in report.missing if not (x["cell"].startswith(prefix) and x["label"] == label)]

    same_listing = len(matched_keys) >= max(2, 0.5 * len(item_rows))
    if table is not None and item_rows and not same_listing:
        report.notes.append(f"{ws.title}: {table.name} shares only {len(matched_keys)} of {len(item_rows)} items, so no "
                            "rows were added from it.")
    if table is not None and item_rows and same_listing:
        new_records = [rec for i, rec in enumerate(table.records) if i not in matched_keys and _text(rec[table.key])]
        if new_records:
            _insert_items(wb, ws, m, item_rows, table, new_records, targets, report)


def _old_cell(m: SheetModel, r: int, old_year: int) -> str:
    col = next((c for c in m.columns if c.period == old_year), None)
    return f"{col.letter}{r}" if col else ""


def _old_value(ws, values, r: int, m: SheetModel, old_year: int) -> float | None:
    col = next((c for c in m.columns if c.period == old_year), None)
    if col is None:
        return None
    v = values[ws.title].cell(r, col.index + 1).value if hasattr(values, "sheetnames") else values.cell(r, col.index + 1).value
    return float(v) if _is_number(v) else None


def _from_record(table, record, header: str) -> tuple[Any, str]:
    if table is None or record is None:
        return None, ""
    cols = sorted(table.columns, key=lambda c: -hmatch(header, c))
    if not cols or hmatch(header, cols[0]) < 0.6:
        return None, ""
    c = cols[0]
    v = record.get(c)
    if v in (None, ""):
        return None, ""
    letter = get_column_letter(table.positions[c] + 1)
    value = num(v) if table.kinds.get(c) == "number" and num(v) is not None else v
    return value, f"{table.source} › {table.name}!{letter}{record['_row']}"


def _insert_items(wb, ws, m: SheetModel, item_rows, table, records, targets, report: Report) -> None:
    """Insert rows for this year's new items inside the listing, before its last item, so every total that runs
    over the listing takes them in; formulas everywhere are moved to match."""
    last_item = max(r for r, _ in item_rows)
    first_item = min(r for r, _ in item_rows)
    at, k = last_item, len(records)
    pattern_row = last_item if last_item > first_item else first_item
    styles = {c: (copy(ws.cell(pattern_row, c)._style), ws.cell(pattern_row, c).value) for c in range(1, ws.max_column + 1)}
    height = ws.row_dimensions[pattern_row].height
    merged = [rng for rng in ws.merged_cells.ranges if rng.min_row >= at]
    for rng in merged:
        ws.unmerge_cells(str(rng))
    ws.insert_rows(at, k)
    for sheet in wb.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.value = shift_rows(cell.value, sheet.title, ws.title, at, k)
    for rng in merged:
        rng.shift(0, k)
        ws.merge_cells(str(rng))
    report.shifts.setdefault(ws.title, []).append((at, k))
    _remap(report, ws.title, at, k)
    pattern_after = pattern_row + k if pattern_row >= at else pattern_row
    for i, rec in enumerate(records):
        r = at + i
        ws.row_dimensions[r].height = height
        if m.serial_col is not None:
            styles.pop(m.serial_col + 1, None)
        for c, (style, _) in styles.items():
            ws.cell(r, c)._style = copy(style)
            source = ws.cell(pattern_after, c).value
            if isinstance(source, str) and source.startswith("="):
                ws.cell(r, c).value = Translator(source, origin=f"{get_column_letter(c)}{pattern_after}").translate_formula(
                    f"{get_column_letter(c)}{r}")
        label_col = (m.main_label + 1) if m.main_label is not None else (m.label_cols[-1] + 1 if m.label_cols else 1)
        ws.cell(r, label_col).value = _text(rec[table.key])
        for col in m.columns:
            if col.index + 1 == label_col or isinstance(ws.cell(r, col.index + 1).value, str) and \
                    str(ws.cell(r, col.index + 1).value).startswith("="):
                continue
            if col.index < m.first_value_col:
                value, source = _from_record(table, rec, col.header)
            elif col.period is not None:
                value, source = _period_value(table, rec, targets[col.index])
            elif REMARK_HEADER.search(col.header):
                value, source = None, ""
            else:
                value, source = _from_record(table, rec, col.header)
            ws.cell(r, col.index + 1).value = value
            if value is not None and source and col.index >= m.first_value_col:
                report.filled.append({"cell": f"{ws.title}!{col.letter}{r}", "label": _text(rec[table.key]),
                                      "period": targets.get(col.index), "value": value, "source": source,
                                      "column": col.header})
        for col in m.columns:
            if REMARK_HEADER.search(col.header):
                ws.cell(r, col.index + 1).value = f"To be updated for {report.new_year or 'this year'}"
        for c in range(1, ws.max_column + 1):
            ws.cell(r, c).fill = NEW
        report.inserted.append({"sheet": ws.title, "row": r, "label": _text(rec[table.key]),
                                "source": f"{table.source} › {table.name}!row {rec['_row']}"})
    _renumber(ws, m, first_item, last_item + k)


def _remap(report: Report, sheet: str, at: int, by: int) -> None:
    """Cells recorded before rows were inserted move with their rows."""
    def moved(ref: str) -> str:
        name, cell = ref.rsplit("!", 1)
        if name != sheet:
            return ref
        col, row = re.match(r"([A-Z]+)(\d+)", cell).groups()
        return f"{name}!{col}{int(row) + by if int(row) >= at else int(row)}"
    for group in (report.filled, report.carried, report.missing, report.differs):
        for x in group:
            x["cell"] = moved(x["cell"])
    for x in report.not_in_data:
        if x["sheet"] == sheet and x["row"] >= at:
            x["row"] += by


def _renumber(ws, m: SheetModel, first: int, last: int) -> None:
    """Serial numbers run on over the listing after rows were added."""
    if m.serial_col is None:
        return
    n = 0
    for r in range(first, last + 1):
        label = " ".join(_text(ws.cell(r, c + 1).value) for c in m.label_cols)
        if label and not re.match(r"^\W*(?:grand\s+|sub[\s-]*)?total", label, re.I):
            n += 1
            ws.cell(r, m.serial_col + 1).value = n


def _period_value(table, rec, period: int) -> tuple[Any, str]:
    cols = [c for c in table.columns if _period(c) == period and table.kinds.get(c) == "number"]
    for c in cols:
        v = num(rec.get(c))
        if v is not None:
            return v, f"{table.source} › {table.name}!{get_column_letter(table.positions[c] + 1)}{rec['_row']}"
    return None, ""


def _refresh_data_sheet(wb, ws, values, m: SheetModel, index: Index, report: Report) -> None:
    """A sheet of pasted client data is refilled with this year's listing of the same shape, column by heading."""
    headers = [_text(ws.cell(m.header_row, c + 1).value) for c in m.label_cols] + \
              [_text(ws.cell(m.header_row, c.index + 1).value) for c in m.columns]
    labels = [row_label(values, m, r) for r in m.body[:40]]
    best, best_score = None, 0.0
    for t in index.tables:
        hits = sum(1 for h in headers if h and any(hmatch(h, c) >= 0.7 for c in t.columns))
        if hits > best_score and hits >= max(2, 0.6 * len([h for h in headers if h])):
            best, best_score = t, hits
    if best is None:
        report.notes.append(f"{ws.title} holds data, but no listing of this year has the same columns; it was left as it "
                            "was. Replace it with this year's data.")
        for r in m.body:
            for c in m.columns:
                ws.cell(r, c.index + 1).fill = MISSING
        return
    all_cols = {c.index: c.header for c in m.columns}
    for lc in m.label_cols:
        all_cols[lc] = _text(ws.cell(m.header_row, lc + 1).value)
    old_last = max(m.body)
    style_row = m.body[0]
    for r in m.body:
        for c in all_cols:
            ws.cell(r, c + 1).value = None
    start = m.header_row + 1
    for i, rec in enumerate(best.records):
        r = start + i
        for c, header in all_cols.items():
            if not header:
                continue
            cols = sorted(best.columns, key=lambda x: -hmatch(header, x))
            if not cols or hmatch(header, cols[0]) < 0.7:
                continue
            v = rec.get(cols[0])
            ws.cell(r, c + 1).value = num(v) if best.kinds.get(cols[0]) == "number" and num(v) is not None else v
            ws.cell(r, c + 1)._style = copy(ws.cell(style_row, c + 1)._style)
    new_last = start + len(best.records) - 1
    if new_last > old_last:
        for sheet in wb.worksheets:
            for row in sheet.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        cell.value = extend_range_end(cell.value, sheet.title, ws.title, old_last, new_last)
    short = []
    for sheet in wb.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                for target, c1, r1, c2, r2 in referenced_cells(cell.value, sheet.title) if isinstance(cell.value, str) \
                        and cell.value.startswith("=") else []:
                    if target == ws.title and r2 < new_last and r2 - r1 > 2 and r2 != old_last:
                        short.append(f"{sheet.title}!{cell.coordinate}")
    report.refreshed.append({"sheet": ws.title, "from": f"{best.source} › {best.name}", "rows": len(best.records),
                             "last_row_was": old_last, "last_row_now": new_last})
    if short:
        report.notes.append(f"Formulas that read only part of {ws.title} and may need widening: {', '.join(short[:10])}.")


def _notes_sheet(wb, report: Report) -> None:
    name = "Roll-forward notes"
    if name in wb.sheetnames:
        del wb[name]
    ws = wb.create_sheet(name)
    bold = Font(bold=True)
    ws["A1"], ws["A1"].font = "Roll-forward notes (prepared by GenesisAI)", Font(bold=True, size=13)
    ws["A2"] = (f"Template: {report.template}. Period moved from {report.old_year} to {report.new_year}. "
                "Every figure below was taken from the source shown; blank cells had no source and need the preparer.")
    r = 4

    def block(title: str, heads: list[str], rows: list[list[Any]]) -> None:
        nonlocal r
        ws.cell(r, 1, f"{title} ({len(rows)})").font = bold
        r += 1
        if not rows:
            ws.cell(r, 1, "None.")
            r += 2
            return
        for c, h in enumerate(heads, 1):
            ws.cell(r, c, h).font = bold
        r += 1
        for row in rows:
            for c, v in enumerate(row, 1):
                ws.cell(r, c, v)
            r += 1
        r += 1

    block("Figures with no source this year — left blank", ["Cell", "Line", "Column", "Last year's figure"],
          [[x["cell"], x["label"], x["column"], x["last_year"]] for x in report.missing])
    block("Items new this year — rows inserted", ["Sheet", "Row", "Item", "Source"],
          [[x["sheet"], x["row"], x["label"], x["source"]] for x in report.inserted])
    block("Items in last year's working but not in this year's data — no figure entered", ["Sheet", "Row", "Item"],
          [[x["sheet"], x["row"], x["label"]] for x in report.not_in_data])
    block("Last year's figure differs in this year's data (restated or corrected?)",
          ["Cell", "Line", "Last year's working", "This year's data", "Source"],
          [[x["cell"], x["label"], x["last_year_working"], x["this_year_data"], x["source"]] for x in report.differs])
    block("Judgements and sign-offs to redo", ["Cell", "Kind", "Last year"],
          [[x["cell"], x["kind"], x["last_year"]] for x in report.judgements])
    block("Data sheets refilled", ["Sheet", "From", "Rows"],
          [[x["sheet"], x["from"], x["rows"]] for x in report.refreshed])
    block("Other notes", ["Note"], [[n] for n in report.notes])
    block("Figures filled", ["Cell", "Line", "Period / column", "Value", "Source"],
          [[x["cell"], x["label"], x.get("period") or x.get("column"), x["value"], x["source"]] for x in report.filled])
    block("Previous-year figures taken from last year's working (not in this year's data)", ["Cell", "Line", "Value", "Source"],
          [[x["cell"], x["label"], x["value"], x["source"]] for x in report.carried])
    block("Headings moved on", ["Cell", "Was", "Now"], [[x["cell"], x["was"], x["now"]] for x in report.headings])
    for col, width in zip("ABCDE", (30, 44, 26, 18, 50)):
        ws.column_dimensions[col].width = width


# ---------------------------------------------------------------------------------------------- agent
from .agents import Agent  # noqa: E402  (agents imports nothing from here)
from .contracts import AgentResult, Finding, Status  # noqa: E402


class TemplateAgent(Agent):
    name = "template_workpaper"
    role = "Prepares this year's working in last year's (or the firm's) format: layout, formats and formulas kept."
    capabilities = ("template understanding", "roll-forward", "formula preservation", "new and removed items",
                    "data sheet refresh", "judgements not carried forward")

    def run(self, contract, context):
        template = Path(contract.inputs["template"])
        out = Path(contract.inputs["path"])
        report = roll_forward(template, context["data"], out)
        context["template_report"] = report
        findings = [Finding(f"No figure for {x['label']}", f"{x['cell']} ({x['column']}) left blank: no source this year.",
                            "medium", x["label"], refs=[x["cell"]], agent=self.name, kind="missing_information")
                    for x in report.missing]
        findings += [Finding(f"{x['label']} differs from last year's working",
                             f"{x['last_year_working']:,.2f} in last year's working; {x['this_year_data']:,.2f} in this "
                             "year's data for the same year.", "medium", x["label"], refs=[x["cell"], x["source"]],
                             agent=self.name, kind="exception") for x in report.differs]
        status = Status.COMPLETED if not report.missing else Status.PARTIAL
        summary = (f"{report.template}: moved from {report.old_year} to {report.new_year}; {len(report.filled)} figures "
                   f"filled from this year's data, {len(report.carried)} previous-year figures from last year's working, "
                   f"{len(report.missing)} left blank, {len(report.inserted)} new item(s) added, "
                   f"{len(report.not_in_data)} item(s) no longer in the data, {len(report.judgements)} judgement(s) to redo, "
                   f"{report.formulas_after} formulas kept.")
        return AgentResult(contract.task_id, self.name, status, summary,
                           {"path": str(out), "template": report.__dict__}, findings)
