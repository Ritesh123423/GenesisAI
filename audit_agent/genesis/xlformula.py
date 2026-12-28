"""Small, safe Excel formula tools, for working papers this computer has no spreadsheet program to recalculate.

* ``shift_rows``: rewrite a formula's references after rows were inserted into a sheet.
* ``Evaluator``: compute the common formulas of working papers (arithmetic, SUM, SUMIF(S), COUNTIF(S), ROUND, ABS, N, MIN, MAX,
  AVERAGE, IF, IFERROR and the plain text functions) from the cells of a workbook. A formula it cannot read returns ``None`` (unverified), never
  a guess.
* ``with_results``: store the results beside the formulas, for phones and previews that do not calculate.
"""

from __future__ import annotations

import html
import re
import time
import zipfile
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

SHEET = r"(?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)"
REF = re.compile(rf"(?P<sheet>{SHEET}!)?(?P<c1>\$?[A-Z]{{1,3}})(?P<r1>\$?\d+)(?::(?P<c2>\$?[A-Z]{{1,3}})(?P<r2>\$?\d+))?(?![\w(])")
STRING = re.compile(r'"(?:[^"]|"")*"')


def _sheet_name(prefix: str | None) -> str | None:
    if not prefix:
        return None
    name = prefix[:-1]
    return name[1:-1].replace("''", "'") if name.startswith("'") else name


def shift_rows(formula: str, own_sheet: str, target_sheet: str, at: int, by: int) -> str:
    """References to rows >= ``at`` of ``target_sheet`` move down ``by`` rows. ``own_sheet`` is the sheet the formula
    is in (its unqualified references point there)."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return formula
    out, last = [], 0
    for s in STRING.finditer(formula):  # leave text in quotes alone
        out.append(_shift_part(formula[last:s.start()], own_sheet, target_sheet, at, by))
        out.append(s.group(0))
        last = s.end()
    out.append(_shift_part(formula[last:], own_sheet, target_sheet, at, by))
    return "".join(out)


def _shift_part(text: str, own: str, target: str, at: int, by: int) -> str:
    def fix(m: re.Match) -> str:
        sheet = _sheet_name(m["sheet"]) or own
        if sheet != target:
            return m.group(0)

        def row(r: str) -> str:
            absolute = r.startswith("$")
            n = int(r.lstrip("$"))
            return ("$" if absolute else "") + str(n + by if n >= at else n)
        text = (m["sheet"] or "") + m["c1"] + row(m["r1"])
        if m["c2"]:
            text += ":" + m["c2"] + row(m["r2"])
        return text
    return REF.sub(fix, text)


def extend_range_end(formula: str, own_sheet: str, target_sheet: str, old_end: int, new_end: int) -> str:
    """Ranges into ``target_sheet`` that end on ``old_end`` end on ``new_end`` instead (a data sheet grew)."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return formula

    def fix(m: re.Match) -> str:
        sheet = _sheet_name(m["sheet"]) or own_sheet
        if sheet != target_sheet or not m["c2"] or int(m["r2"].lstrip("$")) != old_end:
            return m.group(0)
        r2 = ("$" if m["r2"].startswith("$") else "") + str(new_end)
        return (m["sheet"] or "") + m["c1"] + m["r1"] + ":" + m["c2"] + r2
    return REF.sub(fix, formula)


def referenced_cells(formula: str, own_sheet: str) -> list[tuple[str, int, int, int, int]]:
    """(sheet, first column, first row, last column, last row) of every reference."""
    out = []
    if not isinstance(formula, str):
        return out
    body = STRING.sub('""', formula)
    for m in REF.finditer(body):
        sheet = _sheet_name(m["sheet"]) or own_sheet
        c1, r1 = column_index_from_string(m["c1"].lstrip("$")), int(m["r1"].lstrip("$"))
        c2 = column_index_from_string(m["c2"].lstrip("$")) if m["c2"] else c1
        r2 = int(m["r2"].lstrip("$")) if m["r2"] else r1
        out.append((sheet, c1, r1, c2, r2))
    return out


class Unknown(Exception):
    pass


class XLError:
    """An Excel error value (#DIV/0!), carried through a formula as Excel does, not raised."""

    def __init__(self, code: str):
        self.code = code

    def __repr__(self) -> str:
        return self.code


def _err(*xs: Any) -> XLError | None:
    return next((x for x in xs if isinstance(x, XLError)), None)


def _as_text(x: Any) -> str:
    if x is None:
        return ""
    if isinstance(x, bool):
        return "TRUE" if x else "FALSE"
    if isinstance(x, (int, float)):
        return f"{x:.15g}"
    if isinstance(x, str):
        return x
    raise Unknown("a date as text")


def _meets(criterion: Any) -> Any:
    """The test a criterion of SUMIF or COUNTIF stands for: "Bank", 5, ">100", "<>"."""
    if isinstance(criterion, (int, float)) and not isinstance(criterion, bool):
        return lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and float(x) == float(criterion) or isinstance(x, str) and x.strip() == f"{criterion:.15g}"
    text = _as_text(criterion)
    if re.search(r"(?<!~)[*?]", text):
        raise Unknown("a criterion with a wildcard")
    sign, rest = re.match(r"(<>|<=|>=|=|<|>)?(.*)", text, re.S).groups()     # type: ignore[union-attr]
    try:
        figure = float(rest.replace(",", ""))
    except ValueError:
        if sign in ("<", ">", "<=", ">="):
            raise Unknown("a text that is compared by size") from None
        same = lambda x: _as_text(x).strip().casefold() == rest.strip().casefold() if x is None or isinstance(x, (str, int, float)) else False  # noqa: E731
        return (lambda x: not same(x)) if sign == "<>" else same
    if sign in (None, "="):
        return lambda x: isinstance(x, (int, float)) and float(x) == figure or isinstance(x, str) and x.strip() == rest.strip()
    if sign == "<>":
        return lambda x: not (isinstance(x, (int, float)) and float(x) == figure)
    return lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and {"<": x < figure, ">": x > figure, "<=": x <= figure, ">=": x >= figure}[sign]


class Evaluator:
    FUNCTIONS = {"SUM", "ROUND", "ABS", "N", "MIN", "MAX", "AVERAGE", "IF", "IFERROR", "SUMIF", "SUMIFS", "COUNTIF", "COUNTIFS", "COUNTA", "COUNT",
                 "AND", "OR", "NOT", "LEN", "TRIM", "UPPER", "LOWER", "SUBSTITUTE", "SEARCH", "ISNUMBER"}
    _HOLDS = {"SEARCH", "ISNUMBER", "COUNTA", "COUNT", "COUNTIF", "COUNTIFS"}        # an error among their figures does not make them one

    def __init__(self, workbook):
        self.wb, self.memo, self.stack = workbook, {}, set()

    def value(self, sheet: str, cell: str) -> Any:
        key = (sheet, cell)
        if key in self.memo:
            return self.memo[key]
        if key in self.stack:
            raise Unknown("circular")
        self.stack.add(key)
        try:
            raw = self.wb[sheet][cell].value
            result = self.formula(raw, sheet) if isinstance(raw, str) and raw.startswith("=") else raw
        finally:
            self.stack.discard(key)
        self.memo[key] = result
        return result

    def safe(self, sheet: str, cell: str) -> Any:
        try:
            return self.value(sheet, cell)
        except (Unknown, KeyError, ValueError, TypeError, RecursionError, AttributeError):
            return None

    # --------------------------------------------------------------------- parsing
    def formula(self, text: str, sheet: str) -> Any:
        saved = (getattr(self, "tokens", None), getattr(self, "i", 0), getattr(self, "sheet", None))
        try:
            self.tokens = self._tokens(text[1:])
            self.i, self.sheet = 0, sheet
            result = self._compare()
            if self.i != len(self.tokens):
                raise Unknown("trailing")
            return result
        finally:
            self.tokens, self.i, self.sheet = saved

    def _tokens(self, text: str) -> list[tuple[str, Any]]:
        pattern = re.compile(rf'\s*(?:(?P<str>"(?:[^"]|"")*")|(?P<ref>{SHEET}!\$?[A-Z]{{1,3}}\$?\d+(?::\$?[A-Z]{{1,3}}\$?\d+)?|'
                             rf'\$?[A-Z]{{1,3}}\$?\d+(?::\$?[A-Z]{{1,3}}\$?\d+)?|(?:{SHEET}!)?\$?[A-Z]{{1,3}}:\$?[A-Z]{{1,3}})(?![\w(])|(?P<fn>[A-Z][A-Z0-9.]*)\(|'
                             rf'(?P<num>\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?)|(?P<op><>|<=|>=|[-+*/^(),=<>&]))')
        out, pos = [], 0
        while pos < len(text):
            if text[pos:].strip() == "":
                break
            m = pattern.match(text, pos)
            if not m or m.end() == pos:
                raise Unknown(f"cannot read {text[pos:pos + 12]!r}")
            pos = m.end()
            kind = m.lastgroup
            out.append((kind, m.group(kind)))
        return out

    def _peek(self) -> tuple[str, Any] | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def _take(self, op: str | None = None) -> tuple[str, Any]:
        tok = self._peek()
        if tok is None or (op is not None and tok != ("op", op)):
            raise Unknown("syntax")
        self.i += 1
        return tok

    def _compare(self):
        left = self._concat()
        tok = self._peek()
        if tok and tok[0] == "op" and tok[1] in ("=", "<>", "<", ">", "<=", ">="):
            self.i += 1
            right = self._concat()
            if _err(left, right):
                return _err(left, right)
            if isinstance(left, list) or isinstance(right, list):
                raise Unknown("a range where one cell is meant")
            if (isinstance(left, str) and isinstance(right, (int, float)) or isinstance(right, str) and isinstance(left, (int, float))) and tok[1] in ("=", "<>"):
                return tok[1] == "<>"                    # a text, also an empty one, is never equal to a number, not even to 0
            l, r = self._n(left, soft=True), self._n(right, soft=True)
            return {"=": l == r, "<>": l != r, "<": l < r, ">": l > r, "<=": l <= r, ">=": l >= r}[tok[1]]
        return left

    def _concat(self):
        left = self._add()
        while self._peek() == ("op", "&"):
            self.i += 1
            left = f"{left if left is not None else ''}{self._add() or ''}"
        return left

    def _add(self):
        left = self._mul()
        while self._peek() in (("op", "+"), ("op", "-")):
            op = self._take()[1]
            right = self._mul()
            left = _err(left, right) or (self._n(left) + self._n(right) if op == "+" else self._n(left) - self._n(right))
        return left

    def _mul(self):
        left = self._pow()
        while self._peek() in (("op", "*"), ("op", "/")):
            op = self._take()[1]
            right = self._pow()
            if _err(left, right):
                left = _err(left, right)
            elif op == "/" and self._n(right) == 0:
                left = XLError("#DIV/0!")
            else:
                left = self._n(left) * self._n(right) if op == "*" else self._n(left) / self._n(right)
        return left

    def _pow(self):
        left = self._unary()
        while self._peek() == ("op", "^"):
            self.i += 1
            right = self._unary()
            left = _err(left, right) or self._n(left) ** self._n(right)
        return left

    def _unary(self):
        tok = self._peek()
        if tok == ("op", "-"):
            self.i += 1
            x = self._unary()
            return x if isinstance(x, XLError) else -self._n(x)
        if tok == ("op", "+"):
            self.i += 1
            return self._n(self._unary())
        return self._atom()

    def _atom(self):
        kind, value = self._take()
        if kind == "num":
            return float(value[:-1]) / 100 if value.endswith("%") else float(value)
        if kind == "str":
            return value[1:-1].replace('""', '"')
        if kind == "ref":
            cells = self._cells(value)
            if len(cells) == 1:
                return self.value(*cells[0])
            return [self.value(*c) for c in cells]
        if kind == "fn":
            return self._call(value)
        if (kind, value) == ("op", "("):
            inner = self._compare()
            self._take(")")
            return inner
        raise Unknown("syntax")

    def _args(self) -> list[Any]:
        args = []
        if self._peek() == ("op", ")"):
            self.i += 1
            return args
        while True:
            args.append(self._compare())
            if self._peek() == ("op", ","):
                self.i += 1
                continue
            self._take(")")
            return args

    def _call(self, name: str):
        if name not in self.FUNCTIONS:
            raise Unknown(f"function {name}")
        if name in ("IF", "IFERROR"):
            return self._lazy(name)
        args = self._args()
        flat = [x for a in args for x in (a if isinstance(a, list) else [a])]
        if _err(*flat) and name not in self._HOLDS:
            return _err(*flat)
        nums = [float(x) for x in flat if isinstance(x, (int, float)) and not isinstance(x, bool)]
        if name == "SUM":
            return sum(nums)
        if name == "N":
            return nums[0] if nums else 0.0
        if name == "ABS":
            return abs(self._n(args[0]))
        if name == "ROUND":
            return round(self._n(args[0]), int(self._n(args[1])) if len(args) > 1 else 0)
        if name == "MIN":
            return min(nums) if nums else 0.0
        if name == "MAX":
            return max(nums) if nums else 0.0
        if name == "AVERAGE":
            return sum(nums) / len(nums) if nums else 0.0
        if name == "COUNT":
            return float(len(nums))
        if name == "COUNTA":
            return float(sum(x is not None for x in flat))
        if name in ("SUMIF", "SUMIFS", "COUNTIF", "COUNTIFS"):
            lists = [a if isinstance(a, list) else [a] for a in args]
            pairs = lists[1:] if name == "SUMIFS" else lists[:2] if name == "SUMIF" else lists
            summed = lists[0] if name == "SUMIFS" else lists[2] if name == "SUMIF" and len(lists) > 2 else lists[0]
            if any(len(r) != len(summed) for r in pairs[::2]) or len(pairs) % 2:
                raise Unknown("ranges of different length")
            tests = [_meets(c[0]) for c in pairs[1::2]]
            held = [n for n in range(len(summed)) if all(test(r[n]) for test, r in zip(tests, pairs[::2]))]
            return float(len(held)) if name.startswith("COUNT") else sum(float(summed[n]) for n in held if isinstance(summed[n], (int, float)) and not isinstance(summed[n], bool))
        if name in ("AND", "OR"):
            held_ = [self._n(x) != 0 for x in flat if x is not None and x != ""]
            return all(held_) if name == "AND" else any(held_)
        if name == "NOT":
            return self._n(args[0]) == 0
        if name == "ISNUMBER":
            return isinstance(args[0], (int, float)) and not isinstance(args[0], bool)
        if any(isinstance(a, list) for a in args):
            raise Unknown(f"{name} of a range")
        words = [_as_text(a) for a in args]
        if name == "LEN":
            return float(len(words[0]))
        if name == "TRIM":
            return re.sub(r" +", " ", words[0]).strip(" ")
        if name in ("UPPER", "LOWER"):
            return words[0].upper() if name == "UPPER" else words[0].lower()
        if name == "SUBSTITUTE" and len(words) == 3:
            return words[0].replace(words[1], words[2]) if words[1] else words[0]
        if name == "SEARCH" and len(words) == 2 and not re.search(r"[*?~]", words[0]):
            at = words[1].casefold().find(words[0].casefold())
            return float(at + 1) if at >= 0 else XLError("#VALUE!")
        raise Unknown(name)

    def _lazy(self, name: str):
        # both branches are parsed; only the chosen one's value is used
        args = self._args()
        if name == "IF":
            cond = args[0]
            if isinstance(cond, XLError):
                return cond
            return (args[1] if len(args) > 1 else True) if cond not in (False, 0, 0.0, None, "") else (args[2] if len(args) > 2 else False)
        return (args[1] if len(args) > 1 else "") if isinstance(args[0], XLError) else args[0]

    def _cells(self, ref: str) -> list[tuple[str, str]]:
        sheet = self.sheet
        if "!" in ref:
            prefix, ref = ref.rsplit("!", 1)
            sheet = _sheet_name(prefix + "!")
        if sheet not in self.wb.sheetnames:
            raise Unknown(f"sheet {sheet}")
        ref = ref.replace("$", "")
        if ":" not in ref:
            return [(sheet, ref)]
        if not re.search(r"\d", ref):                    # whole columns, down to the last row in use
            ref = "{}1:{}{}".format(*ref.split(":"), max(1, self.wb[sheet].max_row))
        a, b = ref.split(":")
        ca, ra = re.match(r"([A-Z]+)(\d+)", a).groups()
        cb, rb = re.match(r"([A-Z]+)(\d+)", b).groups()
        c1, c2 = sorted((column_index_from_string(ca), column_index_from_string(cb)))
        r1, r2 = sorted((int(ra), int(rb)))
        if (c2 - c1 + 1) * (r2 - r1 + 1) > 20000:
            raise Unknown("range too large")
        return [(sheet, f"{get_column_letter(c)}{r}") for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]

    @staticmethod
    def _n(x: Any, soft: bool = False) -> Any:
        if x is None or x == "":
            return 0.0
        if isinstance(x, bool):
            return float(x)
        if isinstance(x, (int, float)):
            return float(x)
        if soft:
            return str(x).casefold()
        try:
            return float(str(x).replace(",", ""))
        except ValueError:
            raise Unknown("text in arithmetic")


# ---------------------------------------------------------------------------------------------- results next to the formulas
_CELL = re.compile(r'<c r="([A-Z]+\d+)"([^>]*)><f>([^<]*)</f><v\s*(?:/>|></v>)</c>')
MOST_FORMULAS, MOST_SECONDS = 40_000, 6.0


def with_results(path: str | Path) -> int:
    """Store the result of every formula this module can work out in the saved workbook, and return how many. A phone, a mail program and
    a preview show stored results only: without them a total reads 0. Excel works everything out again when it opens the file."""
    path = Path(path)
    book = load_workbook(path)
    sums, started, done = Evaluator(book), time.monotonic(), 0
    with zipfile.ZipFile(path) as old:
        parts = {name: old.read(name) for name in old.namelist()}
        infos = {i.filename: i for i in old.infolist()}
    places = dict(re.findall(r'<Relationship\b(?=[^>]*\bTarget="([^"]+)")(?=[^>]*\bId="([^"]+)")', parts["xl/_rels/workbook.xml.rels"].decode()))
    by_id = {rid: target.lstrip("/") if target.startswith("/") else f"xl/{target}" for target, rid in places.items()}
    for tag in re.findall(r"<sheet\b[^>]*>", parts["xl/workbook.xml"].decode()):
        name, rid = (html.unescape(m.group(1)) if (m := re.search(rf'\b{key}="([^"]*)"', tag)) else "" for key in ("name", "r:id"))
        part = by_id.get(rid, "")
        if name not in book.sheetnames or part not in parts:
            continue
        text = parts[part].decode()
        if text.count("<f>") > MOST_FORMULAS:
            continue

        def put(m: re.Match[str], name: str = name) -> str:
            nonlocal done
            value = sums.safe(name, m.group(1)) if time.monotonic() - started < MOST_SECONDS else None
            if not isinstance(value, (bool, int, float, str)) or isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
                return m.group()
            done += 1
            more = re.sub(r'\s+t="[^"]*"', "", m.group(2))
            if isinstance(value, bool):
                return f'<c r="{m.group(1)}"{more} t="b"><f>{m.group(3)}</f><v>{int(value)}</v></c>'
            if isinstance(value, (int, float)):
                return f'<c r="{m.group(1)}"{more}><f>{m.group(3)}</f><v>{value!r}</v></c>'
            return f'<c r="{m.group(1)}"{more} t="str"><f>{m.group(3)}</f><v>{html.escape(value, quote=False)}</v></c>'
        parts[part] = _CELL.sub(put, text).encode()
    if done:
        fresh = path.with_name(f".{path.name}.new")
        with zipfile.ZipFile(fresh, "w", zipfile.ZIP_DEFLATED) as new:
            for name, data in parts.items():
                new.writestr(infos[name], data, zipfile.ZIP_DEFLATED)
        fresh.replace(path)
    return done
