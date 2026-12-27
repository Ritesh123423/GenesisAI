"""Check a working paper against the files it was made from, before anyone sees it.

The checks are general. They read the working paper as a person would: a figure's meaning comes
from the label on its row and the heading of its column. When those name a line in a statement, a
column of a listing or a party in it, the figure must agree with the source. Formulas are worked
out and must not refer to blanks or text, and a total must add the rows it sits under. Nothing
here is written for one account or one client.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from .readers import Inputs, match, num, period_of, words

_DERIVED = re.compile(r"variance|change|differ|diff\b|%|percent|growth|movement|ratio|increase|decrease|remark|ref", re.I)
_FS_WORDS = re.compile(r"financial statement|\bfs\b|balance sheet|audited|as per books|profit and loss|p&l|statement", re.I)
_PREVIOUS = re.compile(r"previous|prior|last year|\bpy\b|preceding|comparative|opening", re.I)
_CURRENT = re.compile(r"current year|this year|\bcy\b|closing|current period", re.I)
_SCALES = [1, 1e3, 1e5, 1e6, 1e7, 1e-3, 1e-5, 1e-6, 1e-7]


class Problem(Exception):
    pass


def close(value: float, expected: float) -> bool:
    """Equal after allowing for a change of units and rounding to two decimals."""
    for k in _SCALES:
        target = expected / k
        allowed = 0.0051 + abs(target) * 1e-6 + (0.51 if float(value).is_integer() else 0)
        if abs(value - target) <= allowed:
            return True
    return False


def both(a: str, b: str) -> float:
    return min(match(a, b), match(b, a))


# ---------------------------------------------------------------- formulas

_TOKEN = re.compile(r"""\s*(?:
    (?P<ref>(?:'[^']+'|[A-Za-z0-9_]+)!\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?|\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)(?![A-Za-z0-9_(])
   |(?P<num>\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)
   |(?P<str>"[^"]*")
   |(?P<name>[A-Za-z_][A-Za-z0-9_.]*)
   |(?P<op><>|<=|>=|[-+*/^(),=<>%&]))""", re.X)


class Sheetbook:
    """The working paper's cells, with formulas worked out."""

    def __init__(self, path: Path):
        self.book = load_workbook(path)
        self.memo: dict[tuple[str, int, int], Any] = {}

    def raw(self, sheet: str, row: int, col: int) -> Any:
        return self.book[sheet].cell(row, col).value

    def value(self, sheet: str, row: int, col: int, stack: tuple = ()) -> Any:
        key = (sheet, row, col)
        if key in self.memo:
            return self.memo[key]
        if key in stack:
            raise Problem(f"{sheet}!{get_column_letter(col)}{row} refers to itself")
        raw = self.raw(sheet, row, col)
        result = Formula(self, sheet, raw[1:], stack + (key,)).run() if isinstance(raw, str) and raw.startswith("=") else raw
        self.memo[key] = result
        return result


class Formula:
    def __init__(self, book: Sheetbook, sheet: str, text: str, stack: tuple):
        self.book, self.sheet, self.text, self.stack = book, sheet, text, stack
        self.tokens, pos = [], 0
        while pos < len(text):
            m = _TOKEN.match(text, pos)
            if not m or m.end() == pos:
                if text[pos:].strip():
                    raise Problem(f"cannot read the formula ={text}")
                break
            kind = m.lastgroup
            self.tokens.append((kind, m.group(kind)))
            pos = m.end()
        self.i = 0

    def run(self) -> Any:
        value = self.compare()
        if self.i != len(self.tokens):
            raise Problem(f"cannot read the formula ={self.text}")
        return value

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else (None, None)

    def take(self):
        token = self.peek()
        self.i += 1
        return token

    def compare(self):
        left = self.add()
        while self.peek()[1] in ("=", "<>", "<", ">", "<=", ">="):
            op = self.take()[1]
            right = self.add()
            unwrap = lambda x: x.single() if isinstance(x, Ref) else x
            left, right = unwrap(left), unwrap(right)
            try:
                left = {"=": left == right, "<>": left != right, "<": left < right, ">": left > right,
                        "<=": left <= right, ">=": left >= right}[op]
            except TypeError:
                left = False
        return left

    def add(self):
        left = self.mul()
        while self.peek()[1] in ("+", "-", "&"):
            op = self.take()[1]
            right = self.mul()
            left = f"{left}{right}" if op == "&" else self.arith(left, right, op)
        return left

    def mul(self):
        left = self.power()
        while self.peek()[1] in ("*", "/"):
            op = self.take()[1]
            left = self.arith(left, self.power(), op)
        return left

    def power(self):
        left = self.unary()
        if self.peek()[1] == "^":
            self.take()
            left = self.arith(left, self.power(), "^")
        return left

    def unary(self):
        if self.peek()[1] == "-":
            self.take()
            return self.arith(0, self.unary(), "-")
        if self.peek()[1] == "+":
            self.take()
            return self.unary()
        value = self.primary()
        if self.peek()[1] == "%":
            self.take()
            value = self.arith(value, 100, "/")
        return value

    def arith(self, a, b, op):
        for side in (a, b):
            if isinstance(side, Ref):
                side.need_number()
        a, b = (x.single() if isinstance(x, Ref) else x for x in (a, b))
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (a, b)):
            raise Problem(f"={self.text} does arithmetic on text")
        if op == "/" and b == 0:
            return float("nan")
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            return a / b
        return float(a) ** float(b)

    def primary(self):
        kind, text = self.take()
        if kind == "num":
            return float(text)
        if kind == "str":
            return text[1:-1]
        if kind == "ref":
            return Ref(self, text)
        if kind == "op" and text == "(":
            value = self.compare()
            self.take()
            return value
        if kind == "name":
            if self.peek()[1] != "(":
                if text.upper() in ("TRUE", "FALSE"):
                    return text.upper() == "TRUE"
                raise Problem(f'=' + self.text + f' contains "{text}", which is not a value (a figure was missing when it was written)')
            self.take()
            args = []
            while self.peek()[1] != ")":
                if self.peek()[0] is None:
                    raise Problem(f"cannot read the formula ={self.text}")
                args.append(self.compare())
                if self.peek()[1] == ",":
                    self.take()
            self.take()
            return self.call(text.upper(), args)
        raise Problem(f"cannot read the formula ={self.text}")

    def call(self, name, args):
        def numbers():
            out = []
            for a in args:
                if isinstance(a, Ref):
                    out += [v for v in a.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
                elif isinstance(a, (int, float)):
                    out.append(a)
            return out
        plain = [a.single() if isinstance(a, Ref) else a for a in args] if name not in ("SUM", "AVERAGE", "MIN", "MAX", "COUNT", "SUMPRODUCT") else args
        if name == "SUM":
            return sum(numbers())
        if name == "AVERAGE":
            values = numbers()
            return sum(values) / len(values) if values else 0
        if name in ("MIN", "MAX"):
            values = numbers()
            return (min if name == "MIN" else max)(values) if values else 0
        if name == "COUNT":
            return len(numbers())
        if name == "ABS":
            return abs(plain[0])
        if name == "ROUND":
            return round(plain[0], int(plain[1]) if len(plain) > 1 else 0)
        if name == "IF":
            return plain[1] if plain[0] else (plain[2] if len(plain) > 2 else False)
        if name == "IFERROR":
            value = plain[0]
            return plain[1] if isinstance(value, float) and value != value else value
        raise Problem(f"=" + self.text + f" uses {name}, which the checker does not work out")


class Ref:
    def __init__(self, formula: Formula, text: str):
        self.formula = formula
        sheet, _, cells = text.rpartition("!")
        self.sheet = sheet.strip("'") or formula.sheet
        parts = cells.replace("$", "").split(":")
        self.cells = []
        (c1, r1), (c2, r2) = [(column_index_from_string(re.match(r"[A-Z]+", p).group()), int(re.search(r"\d+", p).group())) for p in (parts[0], parts[-1])]
        for r in range(min(r1, r2), max(r1, r2) + 1):
            for c in range(min(c1, c2), max(c1, c2) + 1):
                self.cells.append((r, c))
        self.text = text

    def values(self):
        return [self.formula.book.value(self.sheet, r, c, self.formula.stack) for r, c in self.cells]

    def single(self):
        return self.values()[0]

    def need_number(self):
        value = self.single()
        if value is None or value == "":
            raise Problem(f"={self.formula.text} refers to {self.text}, which is empty")
        if isinstance(value, str):
            raise Problem(f'={self.formula.text} refers to {self.text}, which holds the text "{value[:40]}"')


# ---------------------------------------------------------------- reading the working paper

@dataclass
class Block:
    sheet: str
    header_row: int
    headers: dict[int, str]
    rows: list[int]
    title: str = ""


@dataclass
class Result:
    faults: list[str] = field(default_factory=list)
    confirmed: list[str] = field(default_factory=list)

    def add(self, text: str) -> None:
        if text not in self.faults:
            self.faults.append(text)


def blocks(book: Sheetbook) -> list[Block]:
    found = []
    for sheet in book.book:
        rows = range(1, sheet.max_row + 1)
        filled = {r: {c: sheet.cell(r, c).value for c in range(1, sheet.max_column + 1)
                      if sheet.cell(r, c).value not in (None, "")} for r in rows}
        def has_figures(row: dict) -> bool:
            return any(not isinstance(v, str) or v.startswith("=") for v in row.values())

        def figures_follow(r: int) -> bool:
            """Figures on the next row, or after a few one-cell sub-headings ("Not due", "(i) Undisputed …")."""
            for k in range(r + 1, min(r + 6, sheet.max_row) + 1):
                row = filled.get(k, {})
                if not row:
                    return False
                if has_figures(row):
                    return True
                if len(row) > 1:
                    return False
            return False

        r = 1
        while r <= sheet.max_row:
            cells = filled[r]
            texts = {c: v for c, v in cells.items() if isinstance(v, str) and not v.startswith("=")}
            if len(cells) >= 2 and len(texts) == len(cells) and figures_follow(r):
                block = Block(sheet.title, r, {c: re.sub(r"\s+", " ", v).strip() for c, v in texts.items()}, [])
                for back in (r - 1, r - 2):
                    above = filled.get(back, {})
                    if len(above) == 1 and isinstance(next(iter(above.values())), str):
                        block.title = next(iter(above.values()))
                        break
                r += 1
                while r <= sheet.max_row and filled[r]:
                    nxt_cells = filled[r]
                    if all(isinstance(v, str) and not v.startswith("=") for v in nxt_cells.values()) and len(nxt_cells) >= 2 \
                            and figures_follow(r):
                        break
                    block.rows.append(r)
                    r += 1
                found.append(block)
                continue
            r += 1
    return found


# ---------------------------------------------------------------- the checks

# Parts a working paper only carries when they are asked for. Each is (what it is called, words that ask for it).
_EXTRAS = [
    (r"audit\s+procedures?|procedures?\s+performed|audit\s+steps|work\s+done", r"procedure|steps|work\s+done|programme|program"),
    (r"conclusions?", r"conclu"),
    (r"observations?|findings?|review\s+points?|issues?\s+noted|exceptions?", r"observ|finding|review\s+point|issue|exception"),
    (r"recommendations?|suggestions?", r"recommend|suggest"),
    (r"risks?(\s+assessment)?|assertions?", r"risk|assertion|procedure|steps|programme|program"),
    (r"management\s+(response|comments?)", r"management"),
]


def unrequested(path: Path, request: str) -> list[str]:
    """Parts of the working paper the request did not ask for."""
    found = []
    for sheet in load_workbook(path):
        for row in sheet.iter_rows():
            for cell in row:
                text = str(cell.value or "").strip()
                if not text or len(text) > 60:
                    continue
                for name, asks in _EXTRAS:
                    if re.fullmatch(rf"\s*(?:\d+[.)]\s*)?(?:{name})\s*:?\s*", text, re.I) and not re.search(asks, request, re.I):
                        found.append(f'{sheet.title}!{cell.coordinate} starts a "{text}" part, which the request did not ask for. '
                                     "Leave it out.")
    return found


def check(path: Path, data: Inputs, report_path: Path | None = None, request: str | None = None) -> Result:
    result = Result()
    book = Sheetbook(path)
    if request is not None:
        for item in unrequested(path, request):
            result.add(item)
    for sheet in book.book:
        for row in sheet.iter_rows():
            for cell in row:
                where = f"{sheet.title}!{cell.coordinate}"
                if isinstance(cell.value, str) and cell.value.startswith("#"):
                    result.add(f"{where} holds the error {cell.value}.")
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    try:
                        value = book.value(sheet.title, cell.row, cell.column)
                        if isinstance(value, float) and value != value:
                            result.add(f"{where} divides by zero: {cell.value}")
                    except Problem as problem:
                        result.add(f"{where}: {problem}")
                    except Exception:
                        result.add(f"{where}: the formula {cell.value} cannot be worked out")
    placeholder = re.compile(r"^\s*(client(\s+name)?|company(\s+name)?|entity(\s+name)?|audit\s+period|period|year|"
                             r"name\s+of\s+the\s+client|xyz.*|abc.*|\[.*\]|<.*>|tbd|to be filled)\s*:?\s*$", re.I)
    for sheet in book.book:
        for row in sheet.iter_rows(max_row=6):
            for cell in row:
                if isinstance(cell.value, str) and placeholder.match(cell.value):
                    result.add(f'{sheet.title}!{cell.coordinate} says "{cell.value}", a placeholder. Write the real value '
                               f'(data.client is {data.client!r}, data.period is {data.period!r}).')
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and not cell.value.startswith("=") and \
                        re.search(r"\{[A-Za-z_][\w.]*(?:\([^{}]*\))?\}", cell.value):
                    result.add(f'{sheet.title}!{cell.coordinate} says "{cell.value}": a name in braces left unfilled. '
                               'Put f before the quotes (f"…") so the value is written in.')
                if isinstance(cell.value, str) and cell.value.startswith("=") and not _TOKEN_REF.search(cell.value) \
                        and len(re.findall(r"\d+(?:\.\d+)?", cell.value)) >= 2:
                    result.add(f"{sheet.title}!{cell.coordinate} is {cell.value}: a formula of typed numbers. "
                               "Refer to the cells that hold them instead, e.g. =C8-B8.")
    for block in blocks(book):
        _check_block(book, block, data, result)
        _check_empty_totals(book, block, result)
        _check_periods(book, block, data, result)
        _check_breakdown(book, block, data, result)
        _check_parts(book, block, result)
    if request is not None:
        _check_coverage(data, request, result)
    _check_substance(book, data, result, request)
    if report_path and report_path.exists():
        for item in json.loads(report_path.read_text()).get("checks", []):
            if not item.get("ok"):
                result.add(f'The program\'s own tie-out "{item["label"]}" failed: {item.get("a")} against {item.get("b")}.')
    return result


def _number(book: Sheetbook, sheet: str, row: int, col: int):
    try:
        value = book.value(sheet, row, col)
    except Exception:
        return None
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _check_block(book: Sheetbook, block: Block, data: Inputs, result: Result) -> None:
    sheet = block.sheet
    statements, tables = data.statements, data.tables
    anchored_columns: dict[int, list[tuple[Any, str]]] = {}
    for r in block.rows:
        texts = {c: str(book.raw(sheet, r, c)).strip() for c in range(1, book.book[sheet].max_column + 1)
                 if isinstance(book.raw(sheet, r, c), str) and not str(book.raw(sheet, r, c)).startswith("=")}
        for c, header in block.headers.items():
            value = _number(book, sheet, r, c)
            if value is None:
                continue
            label = " ".join(t for cc, t in texts.items() if cc < c)
            where = f"{sheet}!{get_column_letter(c)}{r}"
            if not label or _DERIVED.search(header):
                continue
            # 1. a statement line in a stated period
            period_word = period_of(header) or ("previous" if _PREVIOUS.search(header) else "current" if _CURRENT.search(header) else None)
            generic = re.fullmatch(r"\W*(?:sub[\s-]*|grand\s+)?total\W*|\W*net\W*|\W*balance\W*", label, re.I)
            if (period_word or _FS_WORDS.search(header)) and not generic:  # "Total" alone names no line of its own
                lines = [(s, l) for s in statements for l in s.lines if both(label, l.label) >= 0.7]
                grouping = re.search(r"\s*\(([^()]*[a-z]{3}[^()]*)\)\s*$", label, re.I)
                if grouping:  # "(i) Borrowings (Current liabilities)": the line of that name within that grouping
                    base, part = label[:grouping.start()], grouping.group(1)
                    named = [(s, l) for s in statements for l in s.lines if both(base, l.label) >= 0.7]
                    within = [(s, l) for s, l in named if any(both(part, x) >= 0.99 for x in l.section.split(" › "))]
                    lines = within or lines or named
                if lines:
                    expected = []
                    for s, l in lines:
                        p = {"previous": s.previous, "current": s.current}.get(period_word, period_word)
                        expected += [(l.values[p], p, s, l)] if p in l.values else ([] if p else [(v, k, s, l) for k, v in l.values.items()])
                    if expected:
                        if any(close(value, e) for e, *_ in expected):
                            result.confirmed.append(f"{where} {label} ({header}) agrees with {expected[0][0].src}")
                        else:
                            e, p, s, l = expected[0]
                            result.add(f'{where} ("{label}", column "{header}") is {value:,.2f}, but {s.name} shows {float(e):,.2f} '
                                       f'for "{l.label}" in {p} ({e.src}).')
                    continue
            # 2. the total of a column of a listing, named on the row
            columns = [(t, n) for t in tables for n in t.columns if t.kinds[n] == "number" and both(label, n) >= 0.8]
            if columns and not re.fullmatch(r"\s*total\s*", label, re.I):
                totals = [(t.total(n), t, n) for t, n in columns]
                for t, n in columns:
                    anchored_columns.setdefault(id(block), []).append((t, n))
                if any(close(value, e) for e, *_ in totals):
                    result.confirmed.append(f"{where} {label} agrees with {totals[0][0].src}")
                else:
                    e, t, n = totals[0]
                    result.add(f'{where} ("{label}") is {value:,.2f}, but the column "{n}" of {t.name} adds up to {float(e):,.2f} '
                               f'over its {len(t.records)} records ({e.src}). Use t.total("{n}").')
                continue
            # 3. one party's figure from a listing
            for t in tables:
                hits = [n for n in t.columns if t.kinds[n] == "number" and both(header, n) >= 0.8]
                if not hits:
                    continue
                names = {v.casefold() for v in texts.values()}
                text_columns = [n for n in t.columns if t.kinds[n] == "text"]
                if not t.key:
                    continue
                same = lambda rec, n: rec[n] not in (None, "") and str(rec[n]).strip().casefold() in names
                records = [rec for rec in t.records if same(rec, t.key)]
                if not records:
                    continue
                for n in text_columns:  # narrow down by any other detail on the row, such as the branch
                    narrower = [rec for rec in records if same(rec, n)]
                    if n != t.key and narrower:
                        records = narrower
                expected = sum(num(rec[hits[0]]) or 0 for rec in records)
                singles = [num(rec[hits[0]]) for rec in records if num(rec[hits[0]]) is not None]
                if close(value, expected) or any(close(value, x) for x in singles):  # the party in total, or one of its lines
                    result.confirmed.append(f"{where} {label} {header} agrees with {t.name}")
                else:
                    result.add(f'{where} ("{label}", "{header}") is {value:,.2f}, but {t.name} shows {expected:,.2f} '
                               f'(rows {", ".join(str(rec["_row"]) for rec in records[:5])}).')
                break
    _check_sums(book, block, result)
    _check_top(book, block, data, result)
    _check_family(block, anchored_columns.get(id(block), []), result)


_TOKEN_REF = re.compile(r"(?<![A-Za-z0-9_])\$?[A-Z]{1,3}\$?\d+(?![A-Za-z0-9_(])")


def _header_period(header: str, data: Inputs) -> str | None:
    found = period_of(header)
    if found or not data.statements:
        return found
    fs = data.statements[0]
    return fs.previous if _PREVIOUS.search(header) else fs.current if _CURRENT.search(header) else None


def _check_periods(book: Sheetbook, block: Block, data: Inputs, result: Result) -> None:
    """A figure under a year's heading must come from the source column headed with that year."""
    sheet = book.book[block.sheet]
    for c, header in block.headers.items():
        wanted = _header_period(header, data)
        if not wanted or _DERIVED.search(header):
            continue
        for r in block.rows:
            note = sheet.cell(r, c).comment
            m = re.search(r"Source:\s*(.+?) › (.+)!([A-Z]{1,3})(\d+)\s*$", note.text if note else "")
            if not m:
                continue
            source, name, letter, number = m.group(1), m.group(2).strip(), m.group(3), int(m.group(4))
            key = next((k for k in data.sheets if k[0] == source and k[1].strip() == name), None)
            if not key:
                continue
            rows = data._all_rows(*key)
            index = next((i for i, x in enumerate(rows) if x.number == number), None)
            periods = data._periods_above(rows, index) if index is not None else {}
            if letter in periods and periods[letter] != wanted:
                right = next((col for col, p in periods.items() if p == wanted), None)
                result.add(f'{block.sheet}!{get_column_letter(c)}{r} is under "{header}" but comes from {name}!{letter}{number}, '
                           f"a column headed {periods[letter]}. "
                           + (f'Take it from column "{right}" on that row (row.value("{right}")).' if right else
                              f"That sheet has no column for {wanted}; say so instead of using another year."))


def _check_parts(book: Sheetbook, block: Block, result: Result) -> None:
    """A total stands for the lines above it: a table that is only a total shows nothing of what it is made of."""
    if any(re.fullmatch(r"where|result", h, re.I) for h in block.headers.values()):
        return  # the cross-check table: its rows name places, not parts of a total
    sheet = book.book[block.sheet]
    amounts = [c for c in block.headers if not _DERIVED.search(block.headers[c])]
    for r in block.rows:
        first = next((sheet.cell(r, c).value for c in range(1, sheet.max_column + 1)
                      if isinstance(sheet.cell(r, c).value, str) and not str(sheet.cell(r, c).value).startswith("=")), "")
        if not re.match(r"\s*(grand\s+)?total\b", str(first), re.I):
            continue
        parts = [x for x in block.rows if x < r and any(_number(book, block.sheet, x, c) is not None for c in amounts)]
        if len(parts) < 2:
            result.add(f'"{block.title or block.headers}" ({block.sheet}!A{r}) is a total with {len(parts)} line(s) above it. '
                       "Show the lines it is made of, taken from the source rows (each with row.value on the column of its "
                       "year), and let total=True add the total.")
        return


def _check_breakdown(book: Sheetbook, block: Block, data: Inputs, result: Result) -> None:
    """A table titled after a statement line (an ageing, a breakup) must add up to that line, or to a figure of that
    name in the client's files (such as the gross amount before an allowance), in each year it shows."""
    title = set(words(block.title))
    if not title or not data.statements:
        return
    main = []
    for name in ("balance sheet", "profit and loss"):
        try:
            main.append(data.statement(name))
        except Exception:
            pass
    plain = {"current", "non", "previous", "year", "total", "net", "other", "of", "and", "the", "in", "for"}
    named = [(s, l) for s in dict.fromkeys(main) for l in s.lines if set(words(l.label)) - plain
             and set(words(l.label)) <= title and not re.match(r"\s*total\b", l.label, re.I)]
    if not named:
        return
    longest = max(len(words(l.label)) for _, l in named)
    named = [(s, l) for s, l in named if len(words(l.label)) == longest]
    sheet = book.book[block.sheet]
    last = None
    for r in block.rows:
        first = next((sheet.cell(r, c).value for c in range(1, sheet.max_column + 1)
                      if isinstance(sheet.cell(r, c).value, str) and not str(sheet.cell(r, c).value).startswith("=")), "")
        if re.match(r"\s*(grand\s+)?total\b", str(first), re.I) or any(
                re.match(r"=\s*SUM\(", str(sheet.cell(r, c).value or ""), re.I) for c in block.headers):
            last = r
    if last is None:
        return
    label = named[0][1].label
    same_name = {}  # period -> figures on rows of that name in the client's files, from columns headed with that period
    for key in data.sheets:
        rows = data._all_rows(*key)
        for i, row in enumerate(rows):
            if row.label and set(words(label)) <= set(words(row.label)):
                for col, p in data._periods_above(rows, i).items():
                    if row.value(col) is not None:
                        same_name.setdefault(p, []).append(float(row.value(col)))
    for c, header in block.headers.items():
        wanted = _header_period(header, data)
        value = _number(book, block.sheet, last, c)
        if not wanted or value is None or _DERIVED.search(header):
            continue
        expected = [l.values[wanted] for _, l in named if wanted in l.values]
        if not expected or any(close(value, e) for e in expected):
            continue
        if any(close(value, v) for v in same_name.get(wanted, [])):
            continue  # a figure of that name in the client's files, e.g. the gross amount in the note
        s, l = next((s, l) for s, l in named if wanted in l.values)
        result.add(f'The total of "{block.title}" for {wanted} ({block.sheet}!{get_column_letter(c)}{last}) is {value:,.2f}, '
                   f'but {s.name} shows {float(l.values[wanted]):,.2f} for "{l.label}", and no figure of that name in the files '
                   f"is {value:,.2f}. A breakdown must add up to its balance: check that each figure comes from the column "
                   f"headed {wanted} and from the right table.")


def _check_empty_totals(book: Sheetbook, block: Block, result: Result) -> None:
    sheet = book.book[block.sheet]
    for r in block.rows + [max(block.rows, default=block.header_row) + 1]:
        cells = [sheet.cell(r, c).value for c in range(1, sheet.max_column + 1)]
        filled = [v for v in cells if v not in (None, "")]
        if filled and isinstance(filled[0], str) and re.fullmatch(r"\s*(grand\s+)?total\s*:?\s*", filled[0], re.I) and len(filled) == 1:
            result.add(f'{block.sheet}!A{r} is a "Total" row with no figures. Put a SUM formula under each amount column, '
                       "or leave the row out when one line needs no total.")


def _check_sums(book: Sheetbook, block: Block, result: Result) -> None:
    sheet = book.book[block.sheet]
    for r in block.rows:
        for c in block.headers:
            raw = sheet.cell(r, c).value
            m = re.fullmatch(r"=\s*SUM\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)\s*\)", str(raw or ""), re.I)
            if not m or m.group(1) != m.group(3) or column_index_from_string(m.group(1).upper()) != c:
                continue
            above = [x for x in block.rows if x < r]
            run = []
            for x in reversed(above):
                value = sheet.cell(x, c).value
                if value is None or (isinstance(value, str) and not value.startswith("=")):
                    break
                run.append(x)
            if not run:
                continue
            start, end = min(run), max(run)
            # A total inside the range (a row equal to the rows above it) is counted twice.
            letter = m.group(1).upper()
            inside = [x for x in range(int(m.group(2)), int(m.group(4)) + 1) if x in block.rows]
            for k, x in enumerate(inside[1:], 1):
                value, before = _number(book, block.sheet, x, c), [_number(book, block.sheet, y, c) for y in inside[:k]]
                before = [v for v in before if v is not None]
                if value and len(before) >= 2 and abs(value - sum(before)) <= max(0.011, abs(value) * 0.00005):
                    result.add(f"{block.sheet}!{letter}{r} ({raw}) counts a total twice: row {x} ({value:,.2f}) is itself the "
                               f"total of the rows above it. Leave the source's own total row out of the table; total=True adds one.")
                    break
            lo, hi = int(m.group(2)), int(m.group(4))
            headings_only = lo <= start and hi == end and all(_number(book, block.sheet, x, c) is None for x in range(lo, start))
            if (lo, hi) != (start, end) and not headings_only:  # rows of sub-headings inside the range add nothing
                letter = m.group(1).upper()
                result.add(f"{block.sheet}!{letter}{r} is {raw}, but the figures above it are in {letter}{start}:{letter}{end}. "
                           f"Use =SUM({letter}{start}:{letter}{end}).")


def _check_top(book: Sheetbook, block: Block, data: Inputs, result: Result) -> None:
    wanted = re.search(r"\btop\s*(\d+)|largest\s*(\d+)|(\d+)\s*(?:largest|biggest|highest)", f"{block.title} {' '.join(block.headers.values())}", re.I)
    if not wanted:
        return
    n = int(next(g for g in wanted.groups() if g))
    sheet = book.book[block.sheet]
    for t in data.tables:
        value_cols = [(c, h) for c, h in block.headers.items() if any(t.kinds[x] == "number" and both(h, x) >= 0.8 for x in t.columns)]
        if not value_cols or not t.key:
            continue
        key_values = {str(rec[t.key]).strip().casefold() for rec in t.records if rec[t.key]}
        shown = [str(sheet.cell(r, c).value).strip().casefold() for r in block.rows for c in block.headers
                 if isinstance(sheet.cell(r, c).value, str) and str(sheet.cell(r, c).value).strip().casefold() in key_values]
        if not shown:
            continue
        column = next(x for x in t.columns if t.kinds[x] == "number" and both(value_cols[0][1], x) >= 0.8)
        top = [str(rec[t.key]).strip() for rec in t.largest(column, n)]
        missing = [k for k in top if k.casefold() not in shown]
        if missing:
            result.add(f'"{block.title or block.headers}" should list the {n} largest by "{column}" in {t.name}; it leaves out '
                       + ", ".join(missing[:5]) + ". Use t.largest(...).")
        else:
            result.confirmed.append(f"{block.title or 'Top list'}: the {n} largest by {column} are all there")
        return


def _check_family(block: Block, anchored: list, result: Result) -> None:
    if len(anchored) < 2:
        return
    by_table: dict[int, list] = {}
    for t, n in anchored:
        by_table.setdefault(id(t), [t, set()])[1].add(n)
    for t, names in by_table.values():
        if len(names) < 2:
            continue
        tail = {re.findall(r"[a-z]+", n.casefold())[-1] for n in names if re.findall(r"[a-z]+", n.casefold())}
        family = [n for n in t.columns if t.kinds[n] == "number" and re.search(r"\d", n)
                  and re.findall(r"[a-z]+", n.casefold()) and re.findall(r"[a-z]+", n.casefold())[-1] in tail]
        missing = [n for n in family if n not in names]
        if missing:
            result.add(f'The table under "{block.title or "row " + str(block.header_row)}" shows {len(names)} of the {len(family)} '
                       f'columns of this kind in {t.name}; it leaves out: ' + ", ".join(missing) + ".")


_STATEMENT_WORDS = [(r"balance\s*sheet|\bbs\b|financial\s+position", r"balance|position"),
                    (r"profit\s*(?:and|&)?\s*loss|\bp\s*&\s*l\b|\bpl\b|\bpnl\b|income\s+statement|statement\s+of\s+profit",
                     r"profit|loss|income")]


def _check_substance(book: Sheetbook, data: Inputs, result: Result, request: str | None = None) -> None:
    """A working paper must hold the work: amounts, not only headings, and the procedures that fit the files."""
    amounts = 0
    texts = []
    for sheet in book.book:
        for row in sheet.iter_rows(min_row=6):
            for cell in row:
                if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool) and cell.value:
                    amounts += 1
                elif isinstance(cell.value, str):
                    texts.append(cell.value)
    if amounts < 3:
        result.add(f"The working paper holds {amounts} amount(s): it is empty of work. Show the balances, the splits "
                   "and the procedures performed, from the INPUTS.")
    try:
        from .procedures import relevant
        found = relevant(data.procedures(), data, request)
    except Exception:
        found = []
    joined = "\n".join(texts)
    missing = [p.title for p in found if p.title not in joined]
    if missing:
        result.add("These procedures fit the files but are not in the working paper: " + "; ".join(missing)
                   + ". Write each with b.procedure(p) for p in data.procedures().")


def _check_coverage(data: Inputs, request: str, result: Result) -> None:
    """A statement the request asks to analyse must be analysed, not just quoted for one line."""
    if not re.search(r"analy[sz]|review|trend|compar|scrutin", request, re.I):
        return
    for asked, named in _STATEMENT_WORDS:
        if not re.search(asked, request, re.I):
            continue
        try:  # the one statement the words point to, found the way the program finds it
            chosen = data.statement("balance sheet" if "balance" in named else "profit and loss")
        except KeyError:
            continue
        for statement in [chosen]:
            used = {c.split(" agrees with ")[-1] for c in result.confirmed if f"› {statement.name}!" in c}
            if len(used) < min(5, len(statement.lines)):
                result.add(f'The request asks to analyse the {statement.name}, but the working paper uses only {len(used)} of its '
                           f'{len(statement.lines)} lines. Add a sheet that analyses it: each line ({statement.previous} against '
                           f'{statement.current}) with variance and % change, using fs.lines.')


def figures(path: Path, limit: int = 12000) -> list[str]:
    """The working paper's figures, one line per row: 'part | row | column: value; column: value', formulas worked out.
    ``limit`` caps the characters, so a long working paper still fits the analysing model's window."""
    book = Sheetbook(path)
    out, size = [], 0
    for block in blocks(book):
        sheet = book.book[block.sheet]
        for r in block.rows:
            label = " ".join(str(sheet.cell(r, c).value).strip() for c in range(1, sheet.max_column + 1)
                             if isinstance(sheet.cell(r, c).value, str) and not str(sheet.cell(r, c).value).startswith("="))
            shown = []
            for c, header in block.headers.items():
                value = _number(book, block.sheet, r, c)
                if value is not None:
                    shown.append(f"{header}: " + (f"{value:.2%}" if "%" in header else f"{value:,.2f}"))
            if shown:
                part = f"PART: {block.title or block.sheet}"
                lines = ([part] if part not in out else []) + [f"{label} | " + "; ".join(shown)]
                size += sum(len(x) + 1 for x in lines)
                if size > limit:
                    return out
                out += lines
    return out
