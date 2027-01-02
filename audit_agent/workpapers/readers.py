"""Read any client workbook as statements and tables, so a program can ask for figures by name.

Nothing here knows about a particular client, account or working paper. A sheet is read as a
*statement* when one row holds two or more period headings ("As at March 31, 2026", "FY 2024-25"),
and as a *table* when a row of column headings is followed by rows of data. Total rows, blank rows
and rows with amounts but no description are kept out of a table's records and listed in its notes.
Every figure keeps the cell it came from, so it can be checked later.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from openpyxl.utils import get_column_letter

_STOP = {"the", "of", "and", "a", "an", "in", "for", "on", "to", "as", "at", "per", "than"}
_UNITS = [("crore", 1e7), ("lakh", 1e5), ("lac", 1e5), ("million", 1e6), ("thousand", 1e3), ("'000", 1e3)]


class Fig(float):
    """A number that remembers where it came from."""

    def __new__(cls, value: float, src: str = "", label: str = "") -> "Fig":
        fig = float.__new__(cls, value)
        fig.src, fig.label = src, label
        return fig

    def __repr__(self) -> str:
        return f"{float(self):,.2f}"


def num(value: Any) -> float | None:
    """A number from 10612177, "10,612,177.50", "(1,200)" or "-"; None for text, blanks and errors."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if re.fullmatch(r"[-–—]+|nil|NIL|Nil", text):
        return 0.0  # a dash or "Nil" in an amount column means nothing, as accountants write it
    negative = text.startswith("(") and text.endswith(")")
    side = re.fullmatch(r"(.*?)\s*(dr|cr)\.?", text, re.I)  # a ledger balance: "17970460.05 Dr", "1,200 Cr"
    if side:
        text, negative = side.group(1), side.group(2).lower() == "cr"
    text = text.strip("()₹ ")
    try:
        return -float(text) if negative else float(text)
    except ValueError:
        return None


def words(text: Any) -> list[str]:
    text = re.sub(r"\(([ivxlc]+|[a-z]|\d+)\)|^\s*([ivxlc]+|[a-z]|\d+)[).]\s", " ", str(text).casefold())
    found = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)?", text)
    return [w[:-3] + "y" if len(w) > 4 and w.endswith("ies") else w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in found if w not in _STOP]


def similarity(a: Any, b: Any) -> float:
    """How well two labels match: 1.0 when they hold the same words, ignoring numbering such as "(ii)"."""
    x, y = words(a), words(b)
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    common = len(set(x) & set(y))
    return common / max(len(set(x)), len(set(y)))


def match(query: Any, label: Any) -> float:
    """How well a short query names a longer label: every query word present scores at least 0.8."""
    q, l = set(words(query)), set(words(label))
    if not q or not l:
        return 0.0
    common = len(q & l)
    return 0.8 * common / len(q) + 0.2 * common / len(l)


def period_of(text: Any) -> str | None:
    """The year a heading refers to: "As at March 31, 2026" -> "2026", "FY 2024-25" -> "2025"."""
    text = str(text)
    span = re.search(r"(20\d\d)\s*[-–/]\s*(\d\d)\b", text)
    if span:
        return span.group(1)[:2] + span.group(2)
    years = re.findall(r"\b(19\d\d|20\d\d)\b", text)
    return years[-1] if years else None


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_ENDS = r"(?:\bto|till|until|upto|up\s+to|as\s+(?:at|on|of)|ended|ending)"
_END_DAY = re.compile(_ENDS + r"\s*[:\-]?\s*(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})|"
                      r"(?:as\s+(?:at|on|of)|ended|ending)\s+(?:(\w+)\s+(\d{1,2}),?\s+(\d{4})|(\d{1,2})(?:st|nd|rd|th)?\s+(\w+),?\s+(\d{4}))", re.I)
_END_RANGE = re.compile(r"\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})\s*[-–—]\s*(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?!\d)")
_END_NAMED = re.compile(_ENDS + r"\s*[:\-]?\s*(\d{1,2})(?:st|nd|rd|th)?[\s./-]+([a-z]{3,9})[\s.,/'-]+(\d{2,4})\b", re.I)
_END_MONTH = re.compile(r"\bfor\s+(?:the\s+month\s+of\s+)?([a-z]{3,9})[\s,'-]+(20\d\d)\b", re.I)
_END_YEAR = re.compile(r"(?:f\.?y\.?|financial\s+year|year)\s*[:\-]?\s*(?:(20\d\d)\s*[-–/]\s*(\d{2,4})|'?(\d\d)\s*[-–/]\s*'?\d\d(?!\s*[-–/.]\s*\d))\b", re.I)


_MONTH_NAME = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_END_MONTHS = re.compile(rf"\b{_MONTH_NAME}\b[\s.,/'’-]*(?:\d{{4}}|\d{{2}})?\s*(?:to|till|until|upto|up\s+to|-|–|—)\s*({_MONTH_NAME})\b(?:[\s.,/'’-]*(?=\d{{4}})|\s*[-'’/.]\s*)(\d{{4}}|\d{{2}})(?!\d)", re.I)


def period_end_in(texts) -> Any:
    """The latest date on which a period ends among these titles or words; None when none names one."""
    import calendar
    import datetime as _dt
    texts = [t for t in texts if re.search(r"\d", t)]

    def day(y: str, m: Any, d: Any) -> Any:
        try:
            year = int(y) + (2000 if int(y) < 100 else 0)
            return _dt.date(year, int(m) if str(m).isdigit() else _MONTHS[str(m)[:3].lower()], int(d))
        except (ValueError, KeyError):
            return None

    found = []
    for t in texts:
        for m in _END_DAY.finditer(t):
            g = m.groups()
            found.append(day(g[2], g[1], g[0]) if g[0] else day(g[5], g[3], g[4]) if g[3] else day(g[8], g[7], g[6]))
    if not any(found):  # "01.04.25 - 31.03.26"
        found = [day(y, m, d) for t in texts for d, m, y in _END_RANGE.findall(t)]
    if not any(found):  # "1-Apr-2025 to 31-Mar-2026", "upto 31 March 2026", "ended 31-Mar-26"
        found = [day(m.group(3), m.group(2), m.group(1)) for t in texts for m in _END_NAMED.finditer(t)]
    if not any(found):  # "for March 2026", "for the month of March 2026": the last day of that month
        for t in texts:
            named = _END_MONTH.search(t)
            if named and named.group(1)[:3].lower() in _MONTHS:
                y, mo = int(named.group(2)), _MONTHS[named.group(1)[:3].lower()]
                found.append(_dt.date(y, mo, calendar.monthrange(y, mo)[1]))
    if not any(found):  # "April 2025 to March 2026", "Apr-25 to Mar-26", "from April to June 2025": the last day of the second month
        for t in texts:
            for m in _END_MONTHS.finditer(t):
                last = day(m.group(2), m.group(1), 1)
                found.append(last and last.replace(day=calendar.monthrange(last.year, last.month)[1]))
    if not any(found):  # "FY 2025-26", "Financial year 2025-2026": the Indian financial year ends on 31 March
        found = [_dt.date(int(m.group(1) or "20" + m.group(3)) + 1, 3, 31) for t in texts for m in [_END_YEAR.search(t)] if m]
    return max((d for d in found if d), default=None)


_TO = r"\s*(?:to|till|until|upto|up\s+to|and|-|–|—)\s*(?::\s*)?(?=\d)"
_START_DAY = re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?!\d)" + _TO, re.I)
_START_NAMED = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?[\s./-]*([a-z]{3,9})[\s.,/'-]*(\d{4}|\d{2})(?!\d)" + _TO, re.I)
_LENGTHS = ((r"\bnine\s+months?\b|\b9\s+months?\b", 9), (r"\bhalf\s*-?\s*year", 6), (r"\bquarter", 3), (r"\byear\b|\bf\.?\s?y\b\.?|\bannual\b", 12))


def period_start_in(texts, end: Any) -> Any:
    """The first day of the period that ends on ``end``: as a range names it ("01-04-2025 to 31-03-2026"), else from what the period is called
    ("for the month of March 2026", "quarter ended", "FY 2025-26"); None when nothing says."""
    import datetime as _dt
    if not end:
        return None
    texts = [t for t in texts if re.search(r"\d", t)]
    found = []
    for pattern in (_START_DAY, _START_NAMED):
        for t in texts:
            for d, m, y in pattern.findall(t):
                month = int(m) if m.isdigit() else _MONTHS.get(m[:3].lower())
                try:
                    found.append(_dt.date(int(y) + (2000 if int(y) < 100 else 0), month or 0, int(d)))
                except ValueError:
                    continue
    before = [d for d in found if d < end and (end - d).days <= 731]
    if before:
        return min(before)
    for t in texts:
        named = _END_MONTH.search(t)
        if named and _MONTHS.get(named.group(1)[:3].lower()) == end.month and int(named.group(2)) == end.year:
            return end.replace(day=1)
        length = next((n for pattern, n in _LENGTHS if re.search(pattern, t, re.I)), None)
        if length and period_end_in([t]) == end:
            after = end + _dt.timedelta(days=1)
            months = after.year * 12 + after.month - 1 - length
            return _dt.date(months // 12, months % 12 + 1, min(after.day, 28) if after.day > 28 else after.day)
    return None


def _said(grid: list[list[Any]]) -> list[str]:
    """The first rows of a sheet, each as one line: a period whose words and dates stand in cells of their own ("From" | 01/04/2025 | "To" | 31/03/2026)."""
    return [" ".join(f"{v:%d/%m/%Y}" if hasattr(v, "strftime") else str(v) for v in row if v not in (None, "")) for row in grid[:6]]


def _clean(text: Any) -> str:
    """A heading without spreadsheet errors and unit notes ("INR in lakhs #REF!" -> "")."""
    text = re.sub(r"#\w+[!?/0]*|\bINR in \w+|\(?all amounts[^)]*\)?", " ", str(text or ""), flags=re.I)
    return re.sub(r"\s+", " ", text).strip(" -:")


def _close(a: Any, b: Any) -> bool:
    """Equal to the shown decimals, in the same unit or one a thousand, lakh, million or crore apart."""
    a, b = float(a), float(b)
    for scale in (1, 1e3, 1e5, 1e6, 1e7, 1e-3, 1e-5, 1e-6, 1e-7):
        if abs(a * scale - b) <= max(0.011, abs(b) * 0.00005):
            return True
    return False


def _numbering(label: str) -> str | None:
    """The numbering style of a heading: "II. Expenses" -> roman, "B. Items …" -> letter."""
    if re.match(r"\s*[IVX]+\.\s", label):
        return "roman"
    if re.match(r"\s*[A-H]\.\s", label):
        return "letter"
    return None


def _alike(a: str, b: str) -> float:
    """Similarity of two headings with "non-current" read as "current", so "Current assets" takes the place of
    "Non-current assets" and "Total non current liability" closes "Non-current liabilities"."""
    plain = lambda x: re.sub(r"\bnon[\s-]*(?=current)", "", str(x), flags=re.I)
    return similarity(plain(a), plain(b))


def _is_period_heading(value: Any) -> bool:
    if not isinstance(value, str) or not period_of(value):
        return False
    return bool(re.search(r"as at|as on|year|ended|march|april|june|sept|dec|fy|period|31|30", value, re.I)) or bool(
        re.fullmatch(r"\s*(fy\s*)?(19|20)\d\d(\s*[-–/]\s*\d\d)?\s*", value, re.I))


def _cell(column: int, row: int) -> str:
    return f"{get_column_letter(column + 1)}{row + 1}"


class Line:
    def __init__(self, label: str, section: str, note: Any, row: int):
        self.label, self.section, self.note, self.row = label, section, note, row
        self.values: dict[str, Fig] = {}

    def __repr__(self) -> str:
        figures = ", ".join(f"{p}: {v!r}" for p, v in self.values.items())
        return f"{self.label} [{figures}]"


class Statement:
    """A sheet of line items against periods, such as a balance sheet or a statement of profit and loss."""

    kind = "statement"

    def __init__(self, name: str, grid: list[list[Any]], header: int, source: str):
        self.name, self.source, self.grid, self.header = name, source, grid, header
        headings = [(c, period_of(v)) for c, v in enumerate(grid[header]) if _is_period_heading(v)]
        seen, self.columns = set(), []
        for column, period in headings:
            if period not in seen:
                seen.add(period)
                self.columns.append((column, period))
        self.periods = [p for _, p in self.columns]
        self.headings = {period: grid[header][column] for column, period in self.columns}
        widths = [b[0] - a[0] for a, b in zip(self.columns, self.columns[1:])] or [1]
        width = sorted(widths)[len(widths) // 2]
        spans = []
        for i, (column, period) in enumerate(self.columns):
            end = self.columns[i + 1][0] if i + 1 < len(self.columns) else column + width
            spans.append((period, column, min(end, column + width)))
        first = self.columns[0][0]
        note_column = next((c for c, v in enumerate(grid[header][:first]) if re.search(r"\bnote", str(v or ""), re.I)), None)
        self.unit, self.scale = "", 1.0
        for row in grid[: header + 1]:
            for value in row[:first]:
                found = next(((u, s) for u, s in _UNITS if u in str(value or "").casefold()), None)
                if found and not self.unit:
                    self.unit, self.scale = str(value).strip(), found[1]
        self.title = next((str(v).strip() for row in grid[:header] for v in row[:first] if isinstance(v, str) and v.strip()
                           and not re.search(r"amount|balance sheet|statement|profit|loss|particulars|in lakhs|in millions", v, re.I)), "")
        # The statement's own words above its columns ("Balance Sheet as at …"), so it can be found by what it is
        # as well as by its sheet name ("BS").
        self.caption = " ".join(str(v).strip() for row in grid[: header + 1] for v in row[:first] if isinstance(v, str))
        heading = re.sub(r"\s+", " ", str(grid[header][self.columns[0][0]])).strip()
        self.period_text = ("Year ended " if re.search(r"year|profit|loss", heading + name, re.I) else "As at ") + \
            re.sub(r"^(as at|as on|for the year ended|for the year|year ended)\s*", "", heading, flags=re.I)
        self.lines: list[Line] = []
        # Headings form a path such as "ASSETS › Non-current assets › Financial assets". A heading that resembles one
        # already open ("Current assets" after "Non-current assets") takes its place; a "Total …" line closes its group.
        stack: list[str] = []
        heading_above = False
        for r in range(header + 1, len(grid)):
            row = grid[r]
            texts = [str(v).strip() for c, v in enumerate(row[:first]) if c != note_column and isinstance(v, str) and v.strip()]
            label = " ".join(texts)
            if not label or not words(label):
                continue
            line = Line(label, " › ".join(stack), row[note_column] if note_column is not None and note_column < len(row) else None, r + 1)
            for period, start, end in spans:
                for c in range(start, min(end, len(row))):
                    value = num(row[c])
                    if value is not None:
                        line.values[period] = Fig(value, f"{source} › {name}!{_cell(c, r)}", label)
                        break
            style = _numbering(label)
            same_style = next((i for i, h in enumerate(stack) if style and _numbering(h) == style), None)
            if line.values:
                self.lines.append(line)
                heading_above = False
                if same_style is not None:  # "III. Profit before tax" ends the group "II. Expenses"
                    del stack[same_style:]
                closed = re.sub(r"^\W*total\s*", "", label, flags=re.I)
                if closed != label and stack:
                    level = max(range(len(stack)), key=lambda i: _alike(closed, stack[i]))
                    if _alike(closed, stack[level]) >= 0.6:
                        del stack[level:]
            else:
                if same_style is not None:
                    del stack[same_style:]
                elif not heading_above and stack:
                    level = max(range(len(stack)), key=lambda i: _alike(label, stack[i]))
                    if _alike(label, stack[level]) > 0.5:
                        del stack[level:]
                stack.append(label)
                heading_above = True

    @property
    def current(self) -> str:
        return self.periods[0]

    @property
    def previous(self) -> str:
        return self.periods[1] if len(self.periods) > 1 else self.periods[0]

    def find(self, label: str, section: str | None = None) -> list[Line]:
        under = re.search(r"\s*[\(\[]under\s+(.+?)[\)\]]\s*$", label, re.I)  # "Trade receivables (under …)", as INPUTS shows
        if under:
            label, section = label[:under.start()], section or under.group(1)
        scored = [(match(label, line.label), line) for line in self.lines]
        exact = [(s, l) for s, l in scored if l.label.strip().casefold() == label.strip().casefold()]
        if exact:  # the label exactly as written ("ii) Other Financial Liabilities", not "(iii) Other …")
            scored = exact
        if section and any(l.section.casefold() == section.strip().casefold() for _, l in scored):
            scored = [(s, l) for s, l in scored if l.section.casefold() == section.strip().casefold()]
        elif section:
            fit = {id(l): similarity(section, l.section.split(" › ")[-1]) * 2 + similarity(section, l.section) for _, l in scored}
            top = max(fit.values(), default=0)
            scored = [(s, l) for s, l in scored if fit[id(l)] == top and top > 0] or scored
        best = max((s for s, _ in scored), default=0)
        return [l for s, l in scored if s == best and s >= 0.6]

    def line(self, label: str, section: str | None = None) -> Line:
        found = self.find(label, section)
        if not found:
            close = sorted(self.lines, key=lambda l: -match(label, l.label))[:6]
            raise KeyError(f'No line like "{label}" in {self.name}. Closest: ' + "; ".join(l.label for l in close))
        if len({id(l) for l in found}) > 1:
            options = "; ".join(f'"{l.label}"' + (f' under "{l.section}"' if l.section else "") for l in found)
            raise KeyError(f'"{label}" could mean more than one line in {self.name}: {options}. '
                           "Give the full label, or section=... for lines with the same label.")
        return found[0]

    def get(self, label: str, period: str | int | None = None, section: str | None = None) -> Fig:
        """The figure for a line in a period ("2025", 2025, "current" or "previous"; default current)."""
        line = self.line(label, section)
        wanted = {None: self.current, "current": self.current, "previous": self.previous}.get(period, str(period))
        if wanted not in line.values:
            raise KeyError(f'"{line.label}" has no figure for {wanted}. It has: {list(line.values)}')
        return line.values[wanted]

    def describe(self, periods: int = 2) -> str:
        shown = self.periods[:periods]
        out = [f'STATEMENT "{self.name}" ({self.source}) units: {self.unit or "as shown"}; periods: {", ".join(self.periods)}',
               "  line | " + " | ".join(shown)]
        for line in self.lines:
            figures = " | ".join(f"{line.values[p]:,.2f}" if p in line.values else "-" for p in shown)
            where = f" (under {line.section})" if line.section else ""
            out.append(f"  {line.label}{where} | {figures}")
        return "\n".join(out)


# A column that identifies something (a ledger code, a cheque number) is never added up, however numeric it looks.
_IDENTIFIER = re.compile(r"\bcodes?\b|\b(?:no|nos|number|num|id|ref|reference|cheque|chq|voucher|vch|folio|serial|sr|utr|hsn|sac|pin|"
                         r"pincode|phone|mobile|account|a/c|gstin|pan|uan|ifsc)\b", re.I)
_QUANTIFIED = re.compile(r"\b(?:no|nos|number)\.?\s+of\b|amount|value|\bamt\b|total|qty|quantity|shares|units|₹|\brs\b|\binr\b|tax|balance|"
                         r"debit|credit|\bdr\b|\bcr\b|days|months|years", re.I)
# Rates, lives and prices: numbers that mean something on their own row but not when added together.
_NOT_ADDED = re.compile(r"%|\brates?\b|percent|per\s+(?:unit|share|month|day|annum)|\bnav\b|\blife\b|\bratio\b|\b(?:in\s+)?years?\)?\s*$|\bprice\b", re.I)
_PAGE_LINE = re.compile(r"^\W*(?:(?:balance\s+)?(?:carried|brought)\s+(?:forward|over)|c/?f(?:wd)?|b/?f(?:wd)?|(?:sub[\s-]*)?total\s+c/?f|page\s+totals?|"
                        r"totals?\s+(?:of|for)\s+(?:this\s+)?page|continued(?:\s+on\s+next\s+page)?)\W*$", re.I)
_PRINT_LINE = re.compile(r"\bprinted\s+(?:on|by)\b|^\W*page\s*(?:no\.?)?\s*\d+(?:\s*(?:of|/)\s*\d+)?\W*$|\bcontinued\s+(?:on|from)\b", re.I)
_DATE_TEXT = re.compile(r"\s*(?:\d{1,4}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ,]+\d{2,4}|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4})(?:[ T]\d{1,2}:\d{2}.*)?\s*")


def is_date(value: Any) -> bool:
    return hasattr(value, "year") or isinstance(value, str) and bool(_DATE_TEXT.fullmatch(value))


def is_code_column(name: str, values: list[Any]) -> bool:
    """Whether a column of numbers identifies things rather than measures them: its heading names a code or a number,
    and its values are whole numbers without a sign, not amounts."""
    if not _IDENTIFIER.search(name) or _QUANTIFIED.search(name):
        return False
    numbers = [n for v in values if (n := num(v)) is not None]
    return bool(numbers) and all(n >= 0 and float(n).is_integer() for n in numbers)


def second_heading_row(grid: list[list[Any]], header: int) -> bool:
    """Whether the row under the headings completes them ("Amount (Rs.)" over "Dr.", "Invoice Details" over "Invoice
    number"): only short words, over columns that hold figures or dates further down, or under a heading that repeats."""
    if header + 1 >= len(grid):
        return False
    top, low = grid[header], grid[header + 1]
    filled = [(c, v) for c, v in enumerate(low) if v not in (None, "")]
    if len(filled) < 2 or any(not isinstance(v, str) or num(v) is not None or is_date(v) or len(v.strip()) > 40 for _, v in filled):
        return False
    heading = lambda c: str(top[c] or "").strip().casefold() if c < len(top) else ""
    body = [row for row in grid[header + 2: header + 26] if any(v not in (None, "") for v in row)]
    typed = under = 0
    for c, _ in filled:
        cells = [row[c] for row in body if c < len(row) and row[c] not in (None, "")]
        typed += bool(cells) and sum(num(v) is not None or is_date(v) for v in cells) >= 0.6 * len(cells)
        under += not heading(c) or sum(heading(k) == heading(c) for k in range(len(top))) > 1
    return typed >= 1 and typed + under >= 2


def _joined_heading(top: Any, low: Any, lows: list[str]) -> Any:
    """One heading from two lines. A second line that says it all by itself ("Invoice number") stands alone."""
    if not isinstance(low, str) or not low.strip():
        return top
    if not isinstance(top, str) or not top.strip() or top.strip().casefold() == low.strip().casefold():
        return low
    if len(re.findall(r"[A-Za-z/]{2,}", low)) >= 2 and lows.count(low.strip().casefold()) == 1:
        return low
    return f"{top.strip()} {low.strip()}"


class Table:
    """Rows of records under a row of column headings, such as a debtor listing or a fixed asset register."""

    kind = "table"
    corrected_rows: frozenset = frozenset()   # rows with a figure the auditor put right: tested like any other, but no evidence of how the client works

    def __init__(self, name: str, grid: list[list[Any]], header: int, source: str):
        self.name, self.source, self.header_row = name, source, header + 1
        self.title = next((str(v).strip() for row in grid[:header] for v in row if isinstance(v, str) and v.strip()), "")
        self.titles = [str(v).strip() for row in grid[:header] for v in row if isinstance(v, str) and v.strip()]
        self.grid = grid
        raw = list(grid[header])
        above = _group_headings(grid, header)
        if above is not None:  # headings written over two rows ("Gross Block" over "Opening", "Additions" ...)
            raw = [(f"{a} {b}" if isinstance(a, str) and isinstance(b, str) and a.strip().casefold() != b.strip().casefold()
                    else b if isinstance(b, str) and b.strip() else a)
                   for a, b in zip(list(above) + [None] * (len(raw) - len(above)), raw + [None] * max(0, len(above) - len(raw)))]
            self.titles = [str(v).strip() for row in grid[:header - 1] for v in row if isinstance(v, str) and v.strip()]
            self.title = self.titles[0] if self.titles else ""
        first = header + 1
        if above is None and second_heading_row(grid, header):
            low = list(grid[header + 1]) + [None] * max(0, len(raw) - len(grid[header + 1]))
            lows = [str(v).strip().casefold() for v in low if isinstance(v, str)]
            raw = [_joined_heading(a, b, lows) for a, b in zip(raw + [None] * max(0, len(low) - len(raw)), low)]
            first += 1
        self.header_rows = (header + 1, first)  # the first and last row of the headings, as numbered in Excel
        body = [row for row in grid[first:]]
        width = max((len(r) for r in [raw] + body), default=0)
        names, used = [], {}
        for c in range(width):
            value = raw[c] if c < len(raw) else None
            text = re.sub(r"\s+", " ", str(value)).strip() if isinstance(value, str) and value.strip() else ""
            has_data = any(c < len(r) and r[c] not in (None, "", 0) for r in body)
            if not text and not has_data:
                names.append(None)
                continue
            text = text or f"Column {get_column_letter(c + 1)}"
            used[text] = used.get(text, 0) + 1
            names.append(text if used[text] == 1 else f"{text} ({used[text]})")
        self.positions = {n: c for c, n in enumerate(names) if n}
        self.columns = [n for n in names if n]
        kinds = {}
        for name, c in self.positions.items():
            values = [r[c] for r in body if c < len(r) and r[c] not in (None, "")]
            counted = sum(num(v) is not None for v in values)
            kinds[name] = "number" if values and counted >= 0.6 * len(values) else "text"
            if kinds[name] == "number" and is_code_column(name, values):
                kinds[name] = "code"
        if kinds and not {"text", "code"} & set(kinds.values()):       # nothing but figures: the first column names the rows when its whole numbers are all different
            first_name = self.columns[0]
            at = self.positions[first_name]
            held = [float(num(r[at]) or 0) for r in body if at < len(r) and num(r[at]) is not None]
            if len(held) > 2 and len(set(held)) == len(held) and all(v >= 0 and v.is_integer() for v in held) and not _QUANTIFIED.search(first_name):
                kinds[first_name] = "code"
        self.kinds = kinds
        text_columns = [n for n in self.columns if kinds[n] == "text"]
        number_columns = [n for n in self.columns if kinds[n] == "number"]
        code_columns = [n for n in self.columns if kinds[n] == "code"]
        wordless = not any(isinstance(r[self.positions[n]], str) and num(r[self.positions[n]]) is None for n in text_columns for r in body if self.positions[n] < len(r))
        self.records: list[dict[str, Any]] = []
        self.notes: list[str] = []
        self.total_rows: list[dict[str, Any]] = []  # the table's own total and closing rows, as found
        self.unlabelled: list[dict[str, Any]] = []  # rows with amounts but no description (net lines, workings)
        self.page_rows: list[int] = []              # totals at the foot or head of a printed page
        running = {n: 0.0 for n in number_columns}

        def plain(row: list[Any]) -> list[str]:
            return [str(v).strip().casefold() for v in row if v not in (None, "")]
        headings = [plain(grid[n]) for n in range(header, first)]
        for offset, row in enumerate(body):
            r = first + offset
            if plain(row) in headings:
                continue  # the headings printed again at the top of a page
            get = lambda n: row[self.positions[n]] if self.positions[n] < len(row) else None
            texts = [str(get(n)).strip() for n in text_columns if isinstance(get(n), str) and str(get(n)).strip()]
            numbers = {n: num(get(n)) for n in number_columns if num(get(n)) is not None}
            if not texts and not any(numbers.values()):
                continue
            if not any(numbers.values()) and len(texts) == 1 and _PRINT_LINE.search(texts[0]):
                continue  # "Printed on ... Page 2"
            page_line = next((t for t in texts if _PAGE_LINE.match(t)), "")
            if page_line and re.search(r"brought|b/?f", page_line, re.I) and not (self.page_rows and r + 1 - self.page_rows[-1] <= 8):
                page_line = ""  # an opening balance, not the head of a new page
            if self.records and page_line and not any(is_date(v) for v in row):
                self.page_rows.append(r + 1)  # the entries above added up at a page break: not an entry
                self.notes.append(f"Row {r + 1} is a page total ({page_line}), left out of the records")
                continue
            sums_above = [n for n, v in numbers.items() if v and abs(v - running[n]) <= max(1.0, abs(v) * 1e-6)]
            # A total row is labelled as one ("Total", "Grand total", "Sub-total …"); a narration that merely
            # mentions a total is an ordinary entry.
            labelled = any(re.match(r"\s*((grand\s+|sub[\s-]*)?totals?|closing(?!\s+(?:stock|inventor|work|wip|raw|finished|goods|material|entr))(\s+balance)?)\b", t, re.I) and len(t) <= 50
                           for t in texts)
            # a bill number or a date names an entry too, in a list without any words ("Bill No | Date | Quantity | Rate | Value")
            named = bool(texts) or wordless and (any(get(n) not in (None, "") for n in code_columns) or any(is_date(v) for v in row))
            if labelled or (not named and len(sums_above) >= 1):
                self.total_rows.append({**{n: get(n) for n in self.columns}, "_row": r + 1})
                self.notes.append(f"Row {r + 1} is a total row, left out of the records" +
                                  (f" (its {sums_above[0]} {numbers[sums_above[0]]:,.2f} equals the sum of the rows above)" if sums_above else ""))
                continue
            if not named:
                self.unlabelled.append({**{n: get(n) for n in self.columns}, "_row": r + 1})
                shown = ", ".join(f"{n} {v:,.2f}" for n, v in list(numbers.items())[:3] if v)
                self.notes.append(f"Row {r + 1} has amounts but no description, left out of the records: {shown}")
                continue
            record = {n: get(n) for n in self.columns}
            record["_row"] = r + 1
            self.records.append(record)
            for n, v in numbers.items():
                running[n] += v
        if self.total_rows:  # a few rows under the last total are notes to the table (a tie to the ledger, a difference)
            last = self.total_rows[-1]["_row"]
            below = [rec for rec in self.records if rec["_row"] > last]
            if below and len(below) <= max(5, len(self.records) // 7):
                self.records = [rec for rec in self.records if rec["_row"] <= last]
                self.notes.append(f"Rows {below[0]['_row']}–{below[-1]['_row']} are below the table's total "
                                  f"(row {last}) and were left out of the records")
        distinct = sorted(text_columns, key=lambda n: -len({str(rec[n]) for rec in self.records if rec[n]}))
        self.key = distinct[0] if distinct else None

    def col(self, name: str) -> str:
        """The real column name for a rough one: col("0-30 days") -> " 0-30 Days " as stored."""
        if name in self.positions:
            return name
        best = max(self.columns, key=lambda c: (match(name, c), -len(c)), default=None)
        if best is None or match(name, best) < 0.6:
            raise KeyError(f'No column like "{name}" in {self.name}. Columns: {self.columns}')
        return best

    def values(self, column: str) -> list[Fig]:
        name = self.col(column)
        letter = get_column_letter(self.positions[name] + 1)
        return [Fig(num(r[name]), f"{self.source} › {self.name}!{letter}{r['_row']}", name)
                for r in self.records if num(r[name]) is not None]

    def total(self, column: str) -> Fig:
        """The sum of a column over the records (total rows and undescribed rows are not included)."""
        name = self.col(column)
        self._must_be_amounts(name)
        letter = get_column_letter(self.positions[name] + 1)
        rows = [r["_row"] for r in self.records]
        span = f"{letter}{min(rows)}:{letter}{max(rows)}" if rows else letter
        return Fig(sum(self.values(name)), f"{self.source} › {self.name}!SUM({span}) over {len(rows)} records", name)

    def _must_be_amounts(self, name: str) -> None:
        if self.kinds.get(name) == "code":
            raise ValueError(f'"{name}" in {self.name} is a code, not an amount, so it is not added up. Amount columns: '
                             f'{[c for c in self.columns if self.added_up(c)]}')

    def added_up(self, name: str) -> bool:
        """Whether adding this column up means something: amounts and quantities, not codes, rates or lives."""
        return self.kinds.get(name) == "number" and not _NOT_ADDED.search(re.sub(r"\(₹\)|\(rs\.?\)", "", name, flags=re.I))

    def largest(self, column: str, n: int = 10) -> list[dict[str, Any]]:
        name = self.col(column)
        return sorted((r for r in self.records if num(r[name]) is not None), key=lambda r: -num(r[name]))[:n]

    def group(self, by: str, column: str) -> dict[str, float]:
        """Sum of ``column`` for each distinct value of ``by``."""
        key, name = self.col(by), self.col(column)
        self._must_be_amounts(name)
        out: dict[str, float] = {}
        for r in self.records:
            if num(r[name]) is not None:
                label = str(r[key]).strip() if r[key] not in (None, "") else "(blank)"
                out[label] = out.get(label, 0.0) + num(r[name])
        return out

    def describe(self, sample: int = 5) -> str:
        out = [f'TABLE "{self.name}" ({self.source}) headings in row {self.header_row}; {len(self.records)} records; '
               f'key column: {self.key!r}', "  columns (type, total over records):"]
        for name in self.columns:
            total = f", total {self.total(name):,.2f}" if self.added_up(name) else ", not to be added up" if self.kinds[name] != "text" else ""
            out.append(f"    {name!r} ({self.kinds[name]}{total})")
        out += [f"  note: {n}" for n in self.notes[:8]]
        for r in self.records[:sample]:
            out.append("  record: " + "; ".join(f"{k}={v!r}" for k, v in r.items() if v not in (None, "") and k != "_row"))
        return "\n".join(out)


_TITLE_WORDS = re.compile(r"\b(?:limited|ltd|llp|pvt|private|company|as\s+(?:at|on)|for\s+the|year\s+ended|period|"
                          r"schedule|statement|register|ledger|report|rs\.?|inr|rupees|lakhs?|crores?|amount\s+in|from|to)\b", re.I)


def _group_headings(grid: list[list[Any]], header: int) -> list[Any] | None:
    """The row just above the headings when it is the first of two heading rows, not a title.

    It holds two or more short labels and nothing else (no amounts, no dates), sits over the heading columns, and
    does not read like a title ("ACME Ltd", "Schedule of ... as at ...").
    """
    if header < 1:
        return None
    above, below = grid[header - 1], grid[header]
    filled = [(c, v) for c, v in enumerate(above) if v not in (None, "")]
    texts = [(c, v) for c, v in filled if isinstance(v, str) and v.strip() and num(v) is None]
    if len(texts) < 2 or len(texts) != len(filled):
        return None
    if any(len(v.strip()) > 30 or _TITLE_WORDS.search(v) for _, v in texts):
        return None
    heading_columns = {c for c, v in enumerate(below) if isinstance(v, str) and v.strip()}
    if not heading_columns or sum(c in heading_columns or c + 1 in heading_columns for c, _ in texts) < len(texts) / 2:
        return None
    return list(above)


def _fill_merged(sheet, grid: list[list[Any]]) -> None:
    """Merged cells hold their value in the first cell only. A heading merged across columns ("Gross Block" over four
    columns) or down rows ("Particulars" over two heading rows) is copied into every cell it covers, so each column
    has its full heading. A title merged across an otherwise empty row is left alone."""
    for merged in getattr(sheet, "merged_cells", None) and sheet.merged_cells.ranges or []:
        r0, c0, r1, c1 = merged.min_row - 1, merged.min_col - 1, merged.max_row - 1, merged.max_col - 1
        if r0 >= len(grid) or c0 >= len(grid[r0]):
            continue
        value = grid[r0][c0]
        if not isinstance(value, str) or not value.strip():
            continue
        others = [v for c, v in enumerate(grid[r0]) if not c0 <= c <= c1 and v not in (None, "")]
        if c1 > c0 and not others:
            continue  # a title across the page
        for r in range(r0, min(r1, len(grid) - 1) + 1):
            for c in range(c0, min(c1, len(grid[r]) - 1) + 1):
                if grid[r][c] in (None, ""):
                    grid[r][c] = value


def _csv_grid(path: Path) -> list[list[Any]]:
    import csv
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    # the separator that splits the most lines into the same number of columns (a bank's file starts with lines of its own)
    lines = [x for x in text.splitlines()[:200] if x.strip()]
    def consistent(mark: str) -> tuple[int, int]:
        widths = [len(row) for row in csv.reader(lines, delimiter=mark)]
        common = max(set(widths), key=lambda w: (widths.count(w) if w > 1 else 0, w), default=1)
        return (widths.count(common) if common > 1 else 0, common)
    delimiter = max(",;\t|", key=consistent)
    return [[(v.strip() if v.strip() else None) for v in row] for row in csv.reader(text.splitlines(), delimiter=delimiter)]


def _grid(sheet) -> list[list[Any]]:
    cells = getattr(sheet, "_cells", None)
    if cells is not None:  # only the cells that hold something, so sheets formatted to a million rows stay quick
        filled = [(r, c, cell.value) for (r, c), cell in cells.items() if cell.value not in (None, "")]
        if not filled:
            return []
        rows, cols = max(r for r, _, _ in filled), max(c for _, c, _ in filled)
        grid = [[None] * cols for _ in range(rows)]
        for r, c, value in filled:
            grid[r - 1][c - 1] = value
        return grid
    return [list(row) for row in sheet.iter_rows(values_only=True)]


def read_sheet(name: str, grid: list[list[Any]], source: str) -> Statement | Table | None:
    top = grid[:30]
    for r, row in enumerate(top):
        # A statement's column headings name two periods; a row of data whose descriptions mention years is not one.
        headings = [v for v in row if _is_period_heading(v) and len(str(v)) <= 60]
        # A stray figure to the right of the last period heading (a working note) does not make it a data row.
        last = max((c for c, v in enumerate(row) if v in headings), default=-1) if len(headings) >= 2 else len(row)
        if any(num(v) is not None or hasattr(v, "year") for v in row[:last + 1] if v not in (None, "")):
            continue
        # A register whose columns carry dates ("Cost as on 01.04.2025 | Additions | Deletions | Cost as on
        # 31.03.2026 | Rate") is a roll-forward listing, not a statement: it has amount columns that are not periods.
        movements = [v for v in row if isinstance(v, str) and v.strip() and not _is_period_heading(v)
                     and num(v) is None and not re.search(r"particulars|description|notes?\b|note\s+no|sch|^\W*s\.?\s*no", v, re.I)
                     and re.search(r"additions?|deletions?|disposals?|sold|purchases?|sales?|transfers?|capitali[sz]|"
                                   r"provided|utili[sz]|reversed|written|depreciation|amorti|impair|rate|units|qty|"
                                   r"quantity|nav|interest|repaid|received|paid|charge|movement|increase|decrease", v, re.I)]
        if len({period_of(v) for v in headings}) >= 2 and len(movements) < 2:
            statement = Statement(name, grid, r, source)
            if len(statement.lines) >= 3:
                return statement
    best, best_count = None, 0
    for r, row in enumerate(top):
        texts = [v for v in row if isinstance(v, str) and v.strip() and num(v) is None]
        if len(texts) < 3 or len(texts) <= best_count:
            continue
        following = [x for x in grid[r + 1: r + 12] if any(num(v) is not None for v in x)]
        if len(following) >= 2:
            best, best_count = r, len(texts)
    if best is None:
        return None
    table = Table(name, grid, best, source)
    return table if table.records else None


class Breakdown:
    """What data.breakdown() finds: .rows (the lines), .current and .previous (column letters), .total, .heading."""

    def __init__(self, heading: "Row", rows: list["Row"], current: str, previous: str, total: dict):
        self.heading, self.rows, self.current, self.previous, self.total = heading, rows, current, previous, total

    def __repr__(self) -> str:
        return (f"Breakdown under [{self.heading.sheet}!{self.heading.number}] {self.heading.label}: {len(self.rows)} lines, "
                f"current year in column {self.current}, previous in {self.previous}, its own total {self.total}")


class Row:
    """One row of any sheet: its words, its numbers (each with its cell) and the heading it sits under."""

    def __init__(self, source: str, sheet: str, number: int, cells: list[Any], heading: str):
        # The sheet's name without stray spaces ("Note 9 ONCA N 10 Invest  " -> "Note 9 ONCA N 10 Invest"), as shown.
        self.source, self.sheet, self.number, self.heading = source, sheet.strip(), number, heading
        self.label = " ".join(str(v).strip() for v in cells if isinstance(v, str) and v.strip() and num(v) is None)
        self.numbers = [Fig(num(v), f"{source} › {sheet}!{_cell(c, number - 1)}", self.label)
                        for c, v in enumerate(cells) if num(v) is not None and not isinstance(v, bool)]
        self.cells = {get_column_letter(c + 1): v for c, v in enumerate(cells) if v not in (None, "")}

    def value(self, column: str) -> Fig | None:
        """The number in a column of this row, by letter as in Excel ("D")."""
        found = num(self.cells.get(column.upper()))
        return None if found is None else Fig(found, f"{self.source} › {self.sheet}!{column.upper()}{self.number}", self.label)

    @property
    def where(self) -> str:
        return f"{self.source} › {self.sheet}!row {self.number}"

    def __repr__(self) -> str:
        shown = []
        for column, v in list(self.cells.items())[:12]:
            n = num(v)
            text = f"{n:,.2f}" if n is not None and not isinstance(v, bool) else re.sub(r"\s+", " ", str(v)).strip()[:70]
            shown.append(f"{column}: {text}")
        return f"[{self.sheet}!{self.number}] " + " | ".join(shown)


class Inputs:
    """Every statement and table found in the input files, and every row of every sheet for searching."""

    def __init__(self, folder: str | Path | None = "inputs", corrected: Any = ()):
        self.corrected = list(corrected)   # figures the auditor put right in the working paper; the client's file stays as it is
        self.statements: list[Statement] = []
        self.tables: list[Table] = []
        self.unread: list[str] = []
        self.sheets: dict[tuple[str, str], list[list[Any]]] = {}
        self.request = ""   # what the user asked for, so that a check can show only that
        self._dates: dict[tuple[Any, ...], tuple[list[Any], Any]] = {}
        self.period_given: Any = None   # the period end the user states; it goes before what the files say
        self.start_given: Any = None    # and the first day, when the message names it
        self.everything = False         # a full review: also keep checks that found nothing to say
        self.by_file = False            # files of different kinds together: each is held to the period it names itself
        self.hidden: list[tuple[str, str, int]] = []   # (file, hidden sheet, rows with figures on it): not read, so it can be said
        for path in sorted(Path(folder).iterdir()) if folder else ():
            try:
                self.read(path)
            except Exception:                                # one that cannot be opened does not keep the others from being read
                self.unread.append(path.name)

    def read(self, path: Path, called: str = "") -> None:
        """Every visible sheet of one file among the inputs. ``called``: the client's own name for a file kept under another one."""
        source = called or path.name
        if path.suffix.lower() in (".csv", ".tsv"):
            try:
                grid = _csv_grid(path)
            except Exception:
                self.unread.append(source)
                return
            self.add(source, Path(source).stem, grid, source)
        elif path.suffix.lower() in (".xlsx", ".xlsm"):
            from audit_agent.tools import office_file
            for sheet in office_file.book(path, data_only=True).worksheets:
                grid = _grid(sheet)
                if sheet.sheet_state != "visible":
                    self.hidden.append((source, sheet.title, sum(any(num(v) is not None for v in row) for row in grid)))
                    continue
                _fill_merged(sheet, grid)
                self.add(source, sheet.title, grid, f"{source} › {sheet.title}")
        elif path.suffix.lower() in (".xls", ".xlsb"):
            from audit_agent.tools import parser
            book: Any = (parser._load_xls_workbook if path.suffix.lower() == ".xls" else parser._load_xlsb_workbook)(str(path))
            if isinstance(book, dict):
                self.unread.append(source)
                return
            for sheet in book.worksheets:
                grid = [list(row) for row in sheet.iter_rows(values_only=True)]
                if getattr(sheet, "sheet_state", "visible") != "visible":
                    self.hidden.append((source, sheet.title, sum(any(num(v) is not None for v in row) for row in grid)))
                    continue
                self.add(source, sheet.title, grid, f"{source} › {sheet.title}")

    def add(self, source: str, name: str, grid: list[list[Any]], called: str = "") -> Any:
        """One sheet (or one table of a document) among the inputs: read as a statement, as a table, or listed as unread."""
        self.put_right(source, name, grid)
        self.sheets[(source, name)] = grid
        found = read_sheet(name, grid, source)
        if found is None:
            self.unread.append(called or f"{source} › {name}")
        elif isinstance(found, Statement):
            self.statements.append(found)
        else:
            found.corrected_rows = frozenset(int(c["row"]) for c in self.corrected if c["file"] == source and c.get("sheet") == name)
            self.tables.append(found)
        return found

    def put_right(self, source: str, name: str, grid: list[list[Any]]) -> None:
        """The auditor's own figures in place of the client's, in the copy that is read here."""
        for one in self.corrected:
            row, col = int(one.get("row") or 0), int(one.get("col") or 0)
            if one["file"] == source and one.get("sheet") == name and 0 < row <= len(grid) and 0 < col <= len(grid[row - 1]):
                grid[row - 1][col - 1] = one["new"]

    @property
    def client(self) -> str:
        """The entity's name, from the top of the first statement (or the first table's title)."""
        for item in self.statements + self.tables:
            if item.title:
                return item.title
        return ""

    @property
    def period(self) -> str:
        """The period of the statements, e.g. "Year ended March 31, 2026"; else the latest period a title names
        ("Dated: 01/04/2025 to 31/03/2026" -> "Period ended 31/03/2026")."""
        for statement in self.statements:
            if statement.period_text:
                return statement.period_text
        end = self.period_end
        return f"Period ended {end:%d/%m/%Y}" if end else ""

    @property
    def period_end(self):
        """The date the period ends: as the user gives it, else from the statements' headings or the titles of the sheets; None if none says."""
        return self.period_given or self._ends(list(self.sheets.values()))

    def _once(self, what: str, grids: list[Any], find: Callable[[], Any]) -> Any:
        """A date these sheets name. It is asked for every table, so for the same sheets it is looked up once: a workbook can have hundreds of both."""
        key = (what, *map(id, grids))
        if key not in self._dates:
            self._dates[key] = (grids, find())               # the sheets are kept with it, so that their ids stay theirs
        return self._dates[key][1]

    def _ends(self, grids: list[Any]) -> Any:
        return self._once("end", grids, lambda: period_end_in(str(v or "") for grid in grids for row in grid[:6] for v in row) or period_end_in(
            line for grid in grids for line in _said(grid) if re.search(r"\bperiod\b|\bfrom\b|\bdated?\b", line, re.I)))

    def _starts(self, grids: list[Any], end: Any) -> Any:
        return self._once(f"start before {end}", grids, lambda: period_start_in([line for grid in grids for line in _said(grid)], end))

    def end_for(self, item) -> Any:
        """The period end for one listing. With ``by_file`` a file that names its own period is held to that, not to the latest of all the files
        (this year's ledger next to next month's bank statement)."""
        if self.period_given or not self.by_file:
            return self.period_end
        for grids in ([self.sheets.get((item.source, item.name)) or []], [g for (source, _), g in self.sheets.items() if source == item.source]):
            own = self._ends(grids)
            if own:
                return own
        return self.period_end

    def start_for(self, item) -> Any:
        """The first day of a listing's period, when its own file (or the user) says it."""
        if self.period_given:
            return self.start_given
        end = self.end_for(item)
        for grids in ([self.sheets.get((item.source, item.name)) or []], [g for (source, _), g in self.sheets.items() if source == item.source]):
            own = self._starts(grids, end)
            if own:
                return own
        return None

    def _pick(self, items, name, kind):
        if not items:
            others = ([f"listings {[t.name for t in self.tables][:12]}"] if self.tables else []) + \
                     ([f"statements {[t.name for t in self.statements][:12]}"] if self.statements else [])
            raise KeyError(f"No {kind} was found in the inputs" + (f"; they hold {' and '.join(others)}" if others else "")
                           + (". Use data.table(name) for a listing." if kind == "statement" and self.tables else "."))
        aliases = {"p&l": "profit and loss", "pl": "profit and loss", "pnl": "profit and loss", "p & l": "profit and loss",
                   "bs": "balance sheet", "cfs": "cash flow", "socie": "changes in equity"}
        expand = lambda text: aliases.get(re.sub(r"\s*\(\d+\)$", "", str(text)).strip().casefold(), str(text))
        wanted = expand(name)

        def score(item) -> float:
            if str(item.name).strip().casefold() == name.strip().casefold():
                return 2.0  # the exact sheet name
            names = [item.name, expand(item.name), f"{Path(item.source).stem} {item.name}", getattr(item, "caption", "")]
            return max(match(q, n) for q in {name, wanted} for n in names if n)

        best = max(items, key=score)
        if score(best) < 0.4 and len(items) > 1:
            raise KeyError(f'No {kind} like "{name}". Found: {[i.name for i in items]}')
        return best

    def statement(self, name: str) -> Statement:
        return self._pick(self.statements, name, "statement")

    def table(self, name: str) -> Table:
        return self._pick(self.tables, name, "table")

    def rows(self, sheet: str, start: int = 1, end: int | None = None) -> list[Row]:
        """The rows of a sheet (found by name, as statements are), numbered as in Excel; blank rows left out."""
        key = max(self.sheets, key=lambda k: 2.0 if k[1].strip().casefold() == sheet.strip().casefold()
                  else max(match(sheet, k[1]), match(sheet, f"{Path(k[0]).stem} {k[1]}")))
        grid, out, heading = self.sheets[key], [], ""
        for n, cells in enumerate(grid[: end or len(grid)], 1):
            row = Row(key[0], key[1], n, cells, heading)
            if row.label and not row.numbers:
                heading = row.label
            if n >= start and (row.label or row.numbers):
                out.append(row)
        return out

    def search(self, text: str, limit: int = 30, follow: int = 0) -> list[Row]:
        """Rows anywhere in the inputs whose words match ``text`` (e.g. "ageing", "trade receivables"), best first.
        ``follow`` also returns that many rows under each match, so a heading brings its table with it."""
        wanted = set(words(text))
        if not wanted:
            return []
        found = []
        for (source, sheet) in self.sheets:
            all_rows = self._all_rows(source, sheet)
            for i, row in enumerate(all_rows):
                own, above = set(words(row.label)), set(words(row.heading))
                score = len(wanted & own) + 0.5 * len(wanted & above - own)
                if wanted <= own | above and score >= max(1, len(wanted) * 0.75):
                    # rows that are headings or hold figures first; long sentences (accounting policies) last
                    score += 0.5 * bool(row.numbers or len(row.label) < 60) - 0.5 * (len(row.label) > 120)
                    found.append((score, len(row.label), row, all_rows[i + 1: i + 1 + follow]))
        found.sort(key=lambda x: (-x[0], x[1]))
        out, seen = [], set()
        for _, _, row, after in found:
            for r in [row] + after:
                if (r.source, r.sheet, r.number) not in seen:
                    seen.add((r.source, r.sheet, r.number))
                    out.append(r)
            if len(out) >= limit:
                break
        return out[:limit]

    def _all_rows(self, source: str, sheet: str) -> list[Row]:
        cache = self.__dict__.setdefault("_row_cache", {})
        if (source, sheet) not in cache:
            heading, out = "", []
            for n, cells in enumerate(self.sheets[(source, sheet)], 1):
                row = Row(source, sheet, n, cells, heading)
                if row.label and not row.numbers:
                    heading = row.label
                if row.label or row.numbers:
                    out.append(row)
            cache[(source, sheet)] = out
        return cache[(source, sheet)]

    @staticmethod
    def _periods_above(rows: list[Row], index: int) -> dict[str, str]:
        """Column letter -> period, from the nearest header row above (one naming two or more periods)."""
        for row in reversed(rows[max(0, index - 40): index]):
            found = {c: period_of(v) for c, v in row.cells.items() if _is_period_heading(v)}
            if len(set(found.values())) >= 2:
                return found
        return {}

    def breakdown(self, text: str, statement: str | None = None, of: str | None = None) -> "Breakdown":
        """The lines of a table kept in a note or schedule (an ageing, a breakup), found by the words of its heading.
        Its columns are the ones headed with the statement's current and previous year; the table's own total and
        sub-totals (rows that add up the rows above them) are left out, so a Total row added to them counts once.
        ``of`` names the statement line it breaks down; a table that adds up to that line is preferred."""
        fs = self.statement(statement) if statement else self.statements[0]
        balance = fs.get(of) if of else None
        found_any: list[Breakdown] = []
        for heading in self.search(text, limit=15):
            key = next(k for k in self.sheets if k[0] == heading.source and k[1].strip() == heading.sheet)
            rows = self._all_rows(*key)
            start = next(i for i, r in enumerate(rows) if r.number == heading.number)
            columns: dict[str, str] = {}
            items: list[Row] = []
            total: dict[str, Fig] = {}
            since: list[float] = []
            for j in range(start + 1, min(start + 40, len(rows))):
                row = rows[j]
                periods = self._periods_above(rows, j)
                found = {p: c for c, p in periods.items() if p in (fs.current, fs.previous)}
                if len(found) < 2:
                    if items:
                        break
                    continue
                columns = found
                current = row.value(columns[fs.current])
                if current is None and row.value(columns[fs.previous]) is None:
                    if items and row.label and row.label[:4] != heading.label[:4] and len(row.cells) == 1 \
                            and re.match(r"\s*\(?[ivx]+\)|\s*[a-z]\)|\s*\d+[.)]", row.label, re.I) and total:
                        break  # the next numbered table under the same note
                    continue
                if len(since) >= 2 and current is not None and _close(current, sum(since)) or \
                        (row.label and re.match(r"\s*(sub[\s-]*|grand\s+)?total\b", row.label, re.I)):
                    total = {p: row.value(c) for p, c in columns.items() if row.value(c) is not None}
                    since = []
                    if not row.label or re.match(r"\s*(grand\s+)?total\b", row.label or "", re.I):
                        break  # the table's own total ends it
                    continue
                if not row.label:
                    continue
                items.append(row)
                since.append(float(current or 0))
            if len(items) >= 2:
                bd = Breakdown(heading, items, columns[fs.current], columns[fs.previous], total)
                if balance is None:
                    return bd
                if _close(sum(float(r.value(bd.current) or 0) for r in items), balance):
                    return bd
                found_any.append(bd)
        if found_any:
            return found_any[0]
        raise KeyError(f'No table of figures under a heading like "{text}" with columns for {fs.current} and {fs.previous}.')

    def procedures(self) -> list:
        """The audit procedures that fit the listings in these files, worked out (see procedures.py)."""
        if not hasattr(self, "_procedures"):
            try:
                from .procedures import run_all
            except ImportError:
                from procedures import run_all
            self._procedures = run_all(self)
        return self._procedures

    def crosscheck(self, label: "str | Line", statement: str | None = None, section: str | None = None) -> list[dict]:
        """Where else a statement line's figures appear (notes, schedules, trial balance, listings), and whether they agree.
        Each result: where, label, period, statement figure, figure found there, agrees, discrepancy, note."""
        fs = self.statement(statement) if statement else next(
            s for s in self.statements if (label in s.lines if isinstance(label, Line) else s.find(label)))
        line = label if isinstance(label, Line) else fs.line(label, section) if section else fs.line(label)
        out = []
        for (source, sheet) in self.sheets:
            if sheet == fs.name and source == fs.source:
                continue
            rows = self._all_rows(source, sheet)
            for i, row in enumerate(rows):
                named = row.label and max(similarity(line.label, row.label),
                                          similarity(f"total {line.label}", row.label)) >= 0.8
                periods = self._periods_above(rows, i)
                values = {periods[c]: row.value(c) for c in periods if row.value(c) is not None}
                shared = [p for p in (fs.current, fs.previous) if p in values and p in line.values]
                holds_both = len(shared) == 2 and all(_close(values[p], line.values[p]) for p in shared)
                if not (named or holds_both) or not shared:
                    continue
                for p in shared:
                    same = _close(values[p], line.values[p])
                    flipped = not same and float(line.values[p]) != 0 and _close(-float(values[p]), line.values[p])
                    out.append({"where": f"{source} › {sheet.strip()}!{values[p].src.rsplit('!', 1)[-1]}",
                                "label": row.label or ("Total of the table" + (f' under "{_clean(row.heading)[:60]}"'
                                                                                if _clean(row.heading) else "")), "period": p,
                                "statement": line.values[p], "found": values[p], "agrees": same or flipped,
                                "note": "shown with the opposite sign" if flipped else ""})
        # A discrepancy is a figure of the line that no matching place supports, or a row that agrees for one period
        # and not the other (the same row should hold both). Other rows of the same name with other figures are
        # usually parts of the balance (related parties, a branch) and are not raised.
        supported = {p for x in out if x["agrees"] for p in [x["period"]]}
        rows_ok = {x["where"].rsplit("!", 1)[0] + str(x["found"].src.rsplit("!", 1)[-1][1:]) for x in out if x["agrees"]}
        for x in out:
            same_row = x["where"].rsplit("!", 1)[0] + str(x["found"].src.rsplit("!", 1)[-1][1:])
            x["discrepancy"] = not x["agrees"] and (x["period"] not in supported or same_row in rows_ok)
        return out

    def casting(self, statement: "str | Statement") -> list[dict]:
        """Every "Total …" line of a statement added up again from the lines of its group."""
        fs = statement if isinstance(statement, Statement) else self.statement(statement)
        out = []
        for i, line in enumerate(fs.lines):
            closed = re.sub(r"^\W*total\s*", "", line.label, flags=re.I)
            if closed == line.label or not line.section:
                continue
            parts = line.section.split(" › ")
            level = max(range(len(parts)), key=lambda k: _alike(closed, parts[k]))
            if _alike(closed, parts[level]) < 0.6:
                continue
            group = " › ".join(parts[: level + 1])
            members = [l for l in fs.lines[:i] if (l.section == group or l.section.startswith(group + " › "))
                       and not re.match(r"^\W*total\b", l.label, re.I)]
            for p in (fs.current, fs.previous):
                if p in line.values and members:
                    added = sum(float(l.values.get(p, 0) or 0) for l in members)
                    out.append({"line": line.label, "period": p, "stated": line.values[p], "added": round(added, 2),
                                "agrees": abs(added - float(line.values[p])) <= max(0.06, abs(added) * 0.0005),
                                "lines": len(members)})
        return out

    def describe(self, limit: int = 16000) -> str:
        parts = [f"data.client = {self.client!r}; data.period = {self.period!r}"]
        parts += [s.describe() for s in self.statements] + [t.describe() for t in self.tables]
        if self.unread:
            parts.append("Sheets not read as a statement or table: " + "; ".join(self.unread[:20]))
        text = "\n\n".join(parts)
        return text if len(text) <= limit else text[:limit] + "\n… (cut short)"


def inputs(folder: str | Path = "inputs") -> Inputs:
    return Inputs(folder)
