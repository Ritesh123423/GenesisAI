"""The evidence map: everything the files hold, in a form that can be reasoned about.

Whatever the user sends is read into three things, without knowing what kind of assignment it is:

- ``tables``: every sheet, CSV and statement as a clean table (numbers are numbers, dates are dates), each row keeping the
  Excel row it came from, with the client's own total rows kept apart;
- ``rules``: the sentences of the documents, titles and notes, each with the file, page or paragraph it is in;
- ``links`` and ``leads``: what the engine sees by itself: columns of two files that identify the same things, who is in one
  file and not in the other, figures that should agree and do not, dates in the wrong order. They are facts about the data,
  not conclusions.

``describe()`` puts the map into words for a model; nothing in it is invented, and nothing is sent anywhere by this module.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl.utils import get_column_letter

from audit_agent.tools import formats
from audit_agent.workpapers.procedures import _date
from audit_agent.workpapers.readers import Inputs, Table, num, read_sheet, similarity

SHEETS = (".xlsx", ".xlsm", ".csv", ".tsv", ".xls", ".xlsb")
DOCUMENTS = tuple(sorted(formats.UPLOAD - formats.of("archive") - set(SHEETS)))   # everything else that can be read
ID_WORD = re.compile(r"\b(?:no|nos|number|code|id|ref|reference|gstin|pan|voucher|invoice|bill|docket|serial|roll|folio)\b\.?", re.I)
MOST_COMPARED = 25      # with more tables than this (one sheet for every bank account) they are not all compared with each other
MONEY_WORD = re.compile(r"\b(?:amount|amt|total|value|balance|price|rate|cost|paid|received|due|outstanding|tax|net|gross|rs|inr|qty|quantity)\b\.?", re.I)


def idkey(value: Any) -> str:
    """An identifier in one form however it is written: "emp-001 ", "EMP 001" and "Emp001" are the same thing."""
    if value is None or (isinstance(value, float) and value != value):
        return ""
    text = str(value).strip()
    text = re.sub(r"\.0$", "", text)
    return re.sub(r"[^0-9a-z]+", "", text.casefold())


_MONTH = (r"(jan(?=\b|uary)|feb(?=\b|ruary)|mar(?=\b|ch)|apr(?=\b|il)|may(?=\b)|jun(?=\b|e\b)|jul(?=\b|y\b)|aug(?=\b|ust)|"
          r"sep(?=\b|t\b|tember)|oct(?=\b|ober)|nov(?=\b|ember)|dec(?=\b|ember))[a-z]*")
_DAY = rf"(?:\d{{1,2}}(?:st|nd|rd|th)?[-/. ]+(?:\d{{1,2}}|{_MONTH.replace('(', '(?:', 1)})[-/., ]+\d{{2,4}}|\d{{4}}-\d{{2}}-\d{{2}})"


def period_covered(*texts: str) -> tuple[pd.Timestamp, pd.Timestamp, str] | None:
    """The period a sheet says it covers in its name or headings: "Mar-26", "from 01/04/2025 to 31/03/2026", "year ended
    31 March 2026", "FY 2025-26". A single date ("as at") is a point in time, not a period."""
    def day(text: str) -> pd.Timestamp | None:
        found = pd.to_datetime(re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|,", "", text), dayfirst=not re.match(r"\d{4}", text), errors="coerce")
        return None if pd.isna(found) else found

    def told(a: pd.Timestamp, b: pd.Timestamp) -> tuple[pd.Timestamp, pd.Timestamp, str]:
        month = a.day == 1 and b == a + pd.offsets.MonthEnd(0)
        return a, b, f"{a:%B %Y}" if month else f"{a:%d %B %Y} to {b:%d %B %Y}"
    for text in texts:
        text = re.sub(r"\s+", " ", str(text or ""))
        if m := re.search(rf"({_DAY})\s*(?:to|till|until|upto|up to|-|–|—)\s*({_DAY})", text, re.I):
            a, b = day(m.group(1)), day(m.group(m.lastindex if m.lastindex == 2 else 2))
            if a is not None and b is not None and a < b:
                return told(a, b)
        if m := re.search(rf"\b(year|half[- ]year|quarter|month|period)\s+end(?:ed|ing)\s+(?:on\s+)?({_DAY})", text, re.I):
            months = {"year": 12, "quarter": 3, "month": 1}.get(m.group(1).casefold(), 6 if m.group(1).casefold().startswith("half") else 0)
            if months and (b := day(m.group(2))) is not None:
                return told((b + pd.Timedelta(days=1)) - pd.DateOffset(months=months), b)
        plain = re.sub(_DAY, " ", text, flags=re.I)
        if m := re.search(r"(?<!\d)(20\d\d)\s*[-–/]\s*(?:20)?(\d\d)(?!\d)", plain):
            if int(m.group(2)) == (int(m.group(1)) + 1) % 100:
                return told(pd.Timestamp(int(m.group(1)), 4, 1), pd.Timestamp(int(m.group(1)) + 1, 3, 31))
        months = [pd.Timestamp(int(y) if len(y) == 4 else 2000 + int(y), "jan feb mar apr may jun jul aug sep oct nov dec".split().index(n.casefold()) + 1, 1)
                  for n, y in re.findall(rf"\b{_MONTH}[-', ]{{1,3}}(20\d\d|\d\d)(?!\d)", plain, re.I)]
        if months:
            return told(min(months), max(months) + pd.offsets.MonthEnd(0))
    return None


def _slug(text: str, limit: int = 34) -> str:
    out = re.sub(r"[^0-9a-z]+", "_", text.casefold()).strip("_")
    if len(out) > limit:
        out = out[:limit].rsplit("_", 1)[0] or out[:limit]
    return f"t_{out}" if not out or out[0].isdigit() else out


@dataclass
class Frame:
    name: str                          # the name programs and plans use for it
    source: str                        # "file › sheet"
    df: pd.DataFrame                   # clean records; "_row" is the Excel row
    kinds: dict[str, str]              # column -> number | date | text
    letters: dict[str, str]            # column -> Excel column letter
    titles: list[str] = field(default_factory=list)
    totals: list[dict[str, Any]] = field(default_factory=list)   # the client's own total rows
    notes: list[str] = field(default_factory=list)
    hidden: bool = False
    linked: dict[str, str] = field(default_factory=dict)   # columns brought in from linked tables -> number | date | text | found
    linked_on: list[str] = field(default_factory=list)     # in words: which column matched which table
    period: tuple[pd.Timestamp, pd.Timestamp, str] | None = None   # first day, last day, in words: what the table covers by its title

    def where(self, row: int, column: str | None = None) -> str:
        return f"{self.source}!{self.letters.get(column, '') if column else 'row '}{row}"


@dataclass
class Rule:
    id: str
    text: str
    source: str


@dataclass
class Fact:
    """Something the engine worked out about named rows. Whether it matters in an assignment is for the planner to judge."""
    id: str
    text: str
    table: str = ""
    item: str = ""                     # the column that names the rows
    question: str = ""
    found: list[dict[str, Any]] = field(default_factory=list)   # {"item", "why", "amount", "record"}
    looked_at: int = 0
    column: str = ""                   # the date column it turns on, when it is about dates outside a period


@dataclass
class Link:
    id: str
    left: str
    left_on: str
    right: str
    right_on: str
    common: int
    only_left: list[str]
    only_right: list[str]
    respelt: bool = False              # the same values, written differently in the two files
    lists: bool = False                # one side holds lists of values in a cell, so rows cannot be joined one to one
    score: float = 0.0
    differs: list[dict[str, Any]] = field(default_factory=list)  # {"columns": (a, b), "items": [(id, a, b)], "of": n}

    def text(self) -> str:
        def some(items: list[str]) -> str:
            return "none" if not items else f"{len(items)} others" if len(items) > 12 else ", ".join(items)
        out = (f'{self.left}["{self.left_on}"] matches {self.right}["{self.right_on}"] ({self.common} in common). '
               f"Only in {self.left}: {some(self.only_left)}. Only in {self.right}: {some(self.only_right)}.")
        if self.respelt:
            out += " (The codes are written differently in the two; the engine matched them all the same.)"
        for d in self.differs:
            shown = "; ".join(f"{i}: {a:,.2f} against {b:,.2f}" for i, a, b in d["items"][:6])
            out += (f' "{d["columns"][0]}" and "{d["columns"][1]}" agree on {d["of"] - len(d["items"])} of {d["of"]}'
                    + (f"; not on {shown}" if d["items"] else "") + ".")
        return out


# ------------------------------------------------------------------------------------------- reading
WORDS = "_words:"                      # before the name of a column of dates or figures: what stands there in words ("No", "Nil", "-")
_NOTHING = frozenset("no nil none na n/a nahi nahin pending - -- --- – — नहीं शून्य".split()) | {"not yet", "not done", "not applicable", "not available", "to be done", "yet to be done", "n.a.", "n.a"}


def says_no(value: Any) -> bool:
    """Whether a cell says in so many words that something is not there: "No", "Nil", "-". It is filled all the same."""
    return isinstance(value, str) and value.strip().casefold() in _NOTHING


def words_in(f: Frame, column: str) -> list[Any]:
    """What stands in a column in words, row by row; None where there is a date, a figure or nothing."""
    if f.kinds.get(column) in ("text", "id"):
        return [v if isinstance(v, str) and v.strip() else None for v in f.df[column]]
    held = f.df.get(WORDS + column)
    return [None] * len(f.df) if held is None else [v if isinstance(v, str) else None for v in held]


def _frame_from_table(t: Any, name: str, hidden: bool = False) -> Frame:
    data, kinds, notes = {}, {}, []
    rows = t.records

    def words(raw: list[Any], read: list[Any]) -> None:
        """What is neither a date nor a figure stays as it was written: a cell that says "No" is not an empty one."""
        said = [re.sub(r"\s+", " ", v).strip() if isinstance(v, str) and v.strip() and (x is None or says_no(v)) else None for v, x in zip(raw, read)]
        if any(v is not None for v in said):
            data[WORDS + column] = pd.Series(said, dtype="object")
    for column in t.columns:
        raw = [r[column] for r in rows]
        filled = [v for v in raw if v not in (None, "") and not (isinstance(v, str) and not v.strip())]
        dates = [_date(v) for v in raw]
        dated = sum(d is not None for d in dates)
        plain = [v for v in filled if not says_no(v)]        # a register that says "No" or "-" where nothing has happened yet is still one of dates
        if filled and dated and dated >= 0.6 * len(plain):
            data[column], kinds[column] = pd.to_datetime(pd.Series(dates, dtype="object"), errors="coerce"), "date"
            words(raw, dates)
            odd = [str(v) for v, d in zip(raw, dates) if d is None and v not in (None, "")]
            if odd:
                notes.append(f'"{column}" holds {len(odd)} entries that are not dates: {", ".join(odd[:4])}')
        elif t.kinds.get(column) == "number" or t.kinds.get(column) == "text" and 2 <= sum(isinstance(v, (int, float)) and not isinstance(v, bool) for v in plain) and len(plain) < len(filled) and all(num(v) is not None for v in plain):
            values = [num(v) for v in raw]
            whole = all(v is None or float(v).is_integer() for v in values)
            distinct = {v for v in values if v is not None}
            if ID_WORD.search(column) and not MONEY_WORD.search(column) and whole and len(distinct) >= 0.9 * max(1, len(filled)) and min(distinct, default=0) > 99:
                data[column], kinds[column] = pd.Series([None if v is None else str(int(v)) for v in values], dtype="object"), "text"
            else:
                data[column], kinds[column] = pd.Series([float("nan") if v is None else float(v) for v in values], dtype="float64"), "number"
                words(raw, values)
                odd = [str(v) for v, n in zip(raw, values) if n is None and v not in (None, "")]
                if odd:
                    notes.append(f'"{column}" holds {len(odd)} entries that are not numbers: {", ".join(odd[:4])}')
        else:
            data[column] = pd.Series([None if v in (None, "") or not str(v).strip() else
                                      (f"{v:%d-%m-%Y}" if isinstance(v, (dt.date, dt.datetime)) else re.sub(r"\s+", " ", str(v)).strip())
                                      for v in raw], dtype="object")
            kinds[column] = "text"
    df = pd.DataFrame(data)
    df["_row"] = pd.Series([r["_row"] for r in rows], dtype="int64")
    letters = {c: get_column_letter(t.positions[c] + 1) for c in t.columns}
    totals = [{c: v for c, v in r.items() if v not in (None, "")} for r in t.total_rows]
    return Frame(name, f"{t.source} › {t.name}", df, kinds, letters, t.titles[:4], totals, notes, hidden)


def _frame_from_statement(s: Any, name: str) -> Frame:
    periods = list(dict.fromkeys(p for line in s.lines for p in line.values))
    records = [{"Particulars": line.label, "Section": line.section or None, "Note": None if line.note in (None, "") else str(line.note),
                **{str(p): float(line.values[p]) if line.values.get(p) is not None else float("nan") for p in periods}, "_row": line.row}
               for line in s.lines]
    df = pd.DataFrame(records)
    kinds = {c: ("number" if c in map(str, periods) else "text") for c in df.columns if c != "_row"}
    return Frame(name, f"{s.source} › {s.name}", df, kinds, {}, [t for t in (s.title, s.unit) if t])


def _own_columns(s: Any) -> bool:
    """Whether a sheet read as a statement has columns of its own beside the lines, their notes and the periods (a "Group" for
    every ledger). It is a listing over two years then, and every column of it is wanted."""
    grid, head = getattr(s, "grid", None), getattr(s, "header", None)
    if not grid or head is None:
        return False
    first, body = s.columns[0][0], [r for r in grid[head + 1:] if any(v not in (None, "") for v in r)]
    taken = {c for c, _ in s.columns}
    for c, title in enumerate(grid[head]):
        if c in taken or not isinstance(title, str) or not title.strip() or re.search(r"particular|description|\bnotes?\b|^\W*(?:s|sr|sl)\.?\s*no", title, re.I):
            continue
        filled = sum(c < len(r) and r[c] not in (None, "") for r in body)
        if filled >= 0.6 * len(body) and any(k != c and k < first and k < len(grid[head]) and grid[head][k] for k in range(len(grid[head]))):
            return True
    return False


def _plain_table(name: str, grid: list[list[Any]], source: str) -> Table | None:
    """A table the statement reader does not take: words only (a user list, a list of conflicts) or very short (a rate card).
    The headings are the first row of two or more short, different texts that the rows under it line up with."""
    filled = lambda row: [c for c, v in enumerate(row) if v not in (None, "") and str(v).strip()]
    for h, row in enumerate(grid[:25]):
        cols = filled(row)
        texts = [str(row[c]).strip() for c in cols]
        if len(cols) < 2 or any(num(row[c]) is not None or _date(row[c]) for c in cols) or len(set(texts)) < len(texts) \
                or max(map(len, texts)) > 60 or any(t.endswith((":", ".")) and len(t) > 25 for t in texts):
            continue
        body = [r for r in grid[h + 1:] if filled(r)]
        lined = [r for r in body if set(filled(r)) <= set(cols) and (cols[0] in filled(r) or len(filled(r)) >= 2)]
        if len(body) >= 2 and len(lined) >= 0.8 * len(body) and sum(len(filled(r)) >= 2 for r in lined) >= 0.6 * len(lined):
            return Table(name, grid, h, source)
    return None


def _sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.;])\s+(?=[A-Z(0-9\"“])", text)
    out: list[str] = []
    for p in parts:  # "Rs." and "No." end no sentence, and a clause number belongs to its clause
        if out and (re.search(r"\b(?:Rs|No|Nos|Mr|Ms|Mrs|Dr|vs|viz|i\.e|e\.g|approx|Ltd|Pvt|Cl|Art|Sec)\.$", out[-1]) or
                    re.fullmatch(r"\(?[\dA-Za-z]{1,3}(?:\.\d+)*[.)]?", out[-1])):
            out[-1] += " " + p
        else:
            out.append(p)
    return [p for p in out if len(p) > 3]


_BINDING = re.compile(r"\d|\b(?:shall|must|only|not|never|no|limit|maximum|minimum|rate|payable|entitled|eligible|within|exceed|"
                      r"subject\s+to|provided|required|should|means|includes?|excludes?|except|unless|every|each|all)\b", re.I)


def binding(rule: Rule) -> bool:
    """A sentence that says something the work must follow, as against a heading or an address."""
    text = re.sub(r"^\W*[\d.()]+\s", "", rule.text)
    if "›" in rule.source:  # a line above a table that only says of which date or year it is, is its heading
        text = re.sub(rf"{_DAY}|\b20\d\d(?:\s*[-–/]\s*\d\d(?:\d\d)?)?\b", " ", text, flags=re.I)
    return len(rule.text) > 24 and bool(_BINDING.search(text)) and not rule.text.isupper()


class Evidence:
    """Everything in a folder of client files."""

    def __init__(self, folder: str | Path, quick: bool = False):
        """``quick``: the tables and the documents only, without comparing every table with every other one."""
        self.folder = Path(folder)
        self.frames: dict[str, Frame] = {}
        self.rules: list[Rule] = []
        self.unread: list[str] = []
        self.partly: dict[str, list[str]] = {}      # document -> what of it was never read
        self.files = sorted(p for p in self.folder.iterdir() if p.is_file() and not p.name.startswith((".", "~$")))
        self.inputs = Inputs(self.folder)
        per_file: dict[str, int] = {}
        for source, _ in self.inputs.sheets:
            per_file[source] = per_file.get(source, 0) + 1
        for item in list(self.inputs.tables) + list(self.inputs.statements):
            self._add(item, per_file.get(item.source, 1))
        self._other_sheets(per_file)
        self._documents()
        quick = quick or len(self.frames) > MOST_COMPARED
        self.links: list[Link] = [] if quick else _links(self.frames)
        link_columns(self.frames, self.links)
        for f in self.frames.values():
            f.period = period_covered(f.source.rsplit("›", 1)[-1], *f.titles, Path(f.source.split("›")[0].strip()).stem.replace("_", " "))
        self.facts: list[Fact] = [] if quick else facts(self.frames, self.links)
        self.leads: list[str] = [] if quick else self._procedure_leads()   # what the engine's own procedures found, in words

    # ------------------------------------------------------------------ building
    def _name(self, source: str, sheet: str, alone: bool) -> str:
        stem = Path(source).stem
        base = _slug(stem if alone else (sheet if len(idkey(sheet)) > 6 and not re.match(r"sheet\s*\d", sheet, re.I) else f"{stem} {sheet}"))
        name, n = base, 2
        while name in self.frames:
            name, n = f"{base}_{n}", n + 1
        return name

    def _add(self, item: Any, sheets_in_file: int, hidden: bool = False) -> None:
        name = self._name(item.source, item.name, sheets_in_file == 1)
        if item.kind == "statement" and _own_columns(item):
            item = Table(item.name, item.grid, item.header, item.source)
        frame = _frame_from_statement(item, name) if item.kind == "statement" else _frame_from_table(item, name, hidden)
        frame.hidden = hidden
        if len(frame.df):
            self.frames[name] = frame
            self._notes_around(item, frame)

    def _notes_around(self, item: Any, frame: Frame) -> None:
        """Lines of text above and below a table that say how it is to be read ("Rates are per tonne")."""
        for t in frame.titles[1:]:
            if len(t) > 45 or re.search(r"\d+\s*%|\bnote\b|\bonly\b|\bmust\b", t, re.I):
                self._rule(t, frame.source)
        grid = getattr(item, "grid", None)
        if not grid or frame.df.empty:
            return
        last = int(frame.df["_row"].max())
        for r, row in enumerate(grid[last:last + 25], last + 1):
            texts = [str(v).strip() for v in row if isinstance(v, str) and v.strip()]
            if len(texts) == 1 and len(texts[0]) > 25:
                self._rule(texts[0], f"{frame.source} row {r}")

    def _rule(self, text: str, source: str) -> None:
        for sentence in _sentences(text):
            if not any(sentence == r.text for r in self.rules):
                self.rules.append(Rule(f"R{len(self.rules) + 1}", sentence, source))

    def _grid_rules(self, source: str, sheet: str, grid: list[list[Any]]) -> None:
        """A sheet that is neither a table nor a statement (settings, a memo typed in Excel): its rows as sentences."""
        for r, row in enumerate(grid[:60], 1):
            cells = [f"{v:%d-%m-%Y}" if isinstance(v, (dt.date, dt.datetime)) else str(v).strip() for v in row if v not in (None, "")]
            if cells:
                self._rule(": ".join(cells) if len(cells) <= 2 else " | ".join(cells), f"{source} › {sheet} row {r}")

    def _other_sheets(self, per_file: dict[str, int]) -> None:
        unread = set(self.inputs.unread)
        for (source, sheet), grid in self.inputs.sheets.items():
            if f"{source} › {sheet}" in unread or source in unread:
                self._grid(source, sheet, grid, per_file.get(source, 1))
        from audit_agent.tools import office_file
        for path in self.files:
            suffix = path.suffix.lower()
            if not any(file == path.name for file, _, _ in self.inputs.hidden):
                continue                                     # only its hidden sheets are still to be read; a large workbook takes seconds to open
            if suffix in (".xlsx", ".xlsm"):
                book = office_file.book(path, data_only=True)
                for ws in book:
                    if ws.sheet_state == "visible":
                        continue
                    grid = [list(r) for r in ws.iter_rows(values_only=True)]
                    self._grid(path.name, ws.title, grid, per_file.get(path.name, 1) + 1, hidden=True)
            elif suffix in (".xls", ".xlsb"):   # their visible sheets are among the inputs already
                from audit_agent.tools import parser
                old: Any = (parser._load_xls_workbook if suffix == ".xls" else parser._load_xlsb_workbook)(str(path))
                for ws in [] if isinstance(old, dict) else old.worksheets:
                    if getattr(ws, "sheet_state", "visible") != "visible":
                        self._grid(path.name, ws.title, [list(r) for r in ws.iter_rows(values_only=True)], per_file.get(path.name, 1) + 1, hidden=True)

    def _grid(self, source: str, sheet: str, grid: list[list[Any]], sheets: int, hidden: bool = False) -> None:
        found = (read_sheet(sheet, grid, source) or _plain_table(sheet, grid, source)) \
            if any(any(v not in (None, "") for v in r) for r in grid) else None
        if found is None:
            self._grid_rules(source, sheet, grid)
        else:
            self._add(found, sheets, hidden)

    def _documents(self) -> None:
        from audit_agent.agent import retrieval
        from audit_agent.tools.document_intelligence import read_document_intelligence
        from audit_agent.workpapers.documents import not_read
        for path in self.files:
            suffix = path.suffix.lower()
            if suffix in SHEETS:
                continue
            try:
                if suffix in (".txt", ".md"):
                    raw = path.read_bytes()
                    text = next((raw.decode(e) for e in ("utf-8-sig", "cp1252") if _decodes(raw, e)), raw.decode("latin-1"))
                    for n, block in enumerate((b for b in re.split(r"\n\s*\n", text) if b.strip()), 1):
                        self._rule(block, f"{path.name} paragraph {n}")
                    continue
                document = read_document_intelligence(path).to_dict()
                self.partly[path.name] = not_read(document)
                passages = retrieval.passages_from({**document, "tables": []})
                for p in passages:
                    self._rule(p.text, f"{path.name}" + (f" page {p.page}" if p.page else f" paragraph {p.paragraph}" if p.paragraph else ""))
                if not self._document_tables(path.name, document) and not passages:
                    self.unread.append(f"{path.name} (no text could be read)")
            except Exception as exc:
                self.unread.append(f"{path.name} ({type(exc).__name__})")

    def _document_tables(self, source: str, document: dict[str, Any]) -> int:
        made = 0
        for table in document.get("tables") or []:
            headers = [str(h or "") for h in table.get("headers") or []]
            grid = [headers] + [[c.get("raw_value") for c in row.get("cells") or []] for row in table.get("rows") or []]
            if len(grid) < 3 or len(headers) < 2:
                continue
            label = str(table.get("name") or f"table {made + 1}")
            found = read_sheet(label, grid, source) or _plain_table(label, grid, source)
            if found is None:
                self._grid_rules(source, str(table.get("name") or "table"), grid)
            else:
                self._add(found, 2)
                made += 1
        return made

    def _procedure_leads(self) -> list[str]:
        out = []
        for p in self.inputs.procedures():
            if p.agent == "Reconciliation agent" and self.links:
                continue  # what is in one file and not the other is in the links
            name = next((n for n, f in self.frames.items() if f.source.endswith(f"› {p.source}")), p.source)
            for f in p.findings[:5]:
                said = [x for x in _sentences(f) if not re.match(r"(?:obtain|ask|confirm|check|agree|verify|review|get|see|trace)\b", x, re.I)]
                if said:
                    out.append(f"{name}: {' '.join(said)[:260]}")
        return out[:12]

    # ------------------------------------------------------------------ in words
    def describe_frame(self, f: Frame, rows: int = 2) -> str:
        out = [f"TABLE {f.name}  ({len(f.df)} rows; from {f.source}{'; a hidden sheet' if f.hidden else ''}"
               + (f"; titled: {' / '.join(f.titles)[:160]}" if f.titles else "")
               + (f"; it covers {f.period[2]}, {f.period[0]:%Y-%m-%d} to {f.period[1]:%Y-%m-%d}" if f.period else "") + ")"]
        for c, kind in f.kinds.items():
            s = f.df[c]
            blank = int(s.isna().sum())
            tail = f"; blank in {blank}" if blank else ""
            if kind == "number":
                filled = s.dropna()
                out.append(f'  "{c}": number, {filled.min():,.2f} to {filled.max():,.2f}, adds up to {filled.sum():,.2f}{tail}'
                           if len(filled) else f'  "{c}": number{tail}')
            elif kind == "date":
                filled = s.dropna()
                out.append(f'  "{c}": date, {filled.min():%Y-%m-%d} to {filled.max():%Y-%m-%d}{tail}' if len(filled) else f'  "{c}": date{tail}')
            else:
                counts, lists = s.dropna().value_counts(), cell_list(s)
                if lists and kind == "text":
                    out.append(f'  "{c}": text; each cell is a list separated by "{lists[0]}" of: '
                               + ", ".join(f"{v!r} ({n})" for v, n in list(lists[1].items())[:20]) + tail)
                elif 0 < len(counts) <= 10:
                    out.append(f'  "{c}": text, one of: ' + ", ".join(f"{v!r} ({n})" for v, n in counts.items())[:330] + tail)
                else:
                    twice = [str(v) for v, n in counts.items() if n > 1]
                    out.append(f'  "{c}": text, {len(counts)} different, e.g. ' + ", ".join(repr(str(v)[:40]) for v in counts.index[:3])
                               + ("; no value repeats" if not twice else f"; {len(twice)} values repeat") + tail)
        whole = len(f.df) <= 12  # a rate card or a list of heads: every row is needed to use it
        if f.linked:
            by_table: dict[str, list[str]] = {}
            for c, k in f.linked.items():
                label, _, column = c.partition(": ")
                by_table.setdefault(label, []).append(f'"{c}"' + (" (True or False)" if k == "found" else f" ({k})"))
            out.append("  Columns the engine has brought in from the linked tables (" + "; ".join(f.linked_on) + "): "
                       + ", ".join(c for columns in by_table.values() for c in columns))
        for _, r in f.df.head(12 if whole else rows).iterrows():
            out.append(("  row: " if whole else "  e.g. ") + " | ".join(f"{c}={_show(r[c])}" for c in f.kinds)[:420])
        for t in f.totals[:2]:
            out.append(f"  the client's own total row {t.get('_row')}: " + ", ".join(
                f"{c} {num(v):,.2f}" for c, v in t.items() if c != "_row" and num(v) is not None and f.kinds.get(c) == "number")[:300])
        out += [f"  note: {n}" for n in f.notes[:4]]
        return "\n".join(out)

    def describe(self, about: str = "", limit: int = 13000) -> str:
        """The map in words. When it is too long, rules that share no word with the request or the tables go first."""
        parts = [self.describe_frame(f, rows=2 if len(self.frames) <= 5 else 1) for f in self.frames.values()]
        rules = self.rules_text(about, max(2500, limit - sum(map(len, parts)) - 2500))
        out = "\n".join(parts)
        if rules:
            out += "\n\nRULES AND STATEMENTS IN THE DOCUMENTS (quoted, with where each is written)\n" + rules
        if self.links:
            out += "\n\nHOW THE TABLES LINK (worked out by the engine from the values)\n" + "\n".join(f"{x.id}: {x.text()}" for x in self.links)
        if self.facts or self.leads:
            out += "\n\nSEEN BY THE ENGINE IN THE DATA (facts, not conclusions)\n" + "\n".join(
                [f"{x.id}: {x.text}" for x in self.facts] + [f"- {x}" for x in self.leads])
        if self.unread:
            out += "\n\nCOULD NOT BE READ: " + ", ".join(self.unread)
        return out[:limit + 4000]

    def rules_text(self, about: str = "", limit: int = 5000) -> str:
        return "\n".join(f'{r.id} [{r.source}]: "{plain_numbers(r.text)}"' for r in self.relevant_rules(about, limit))

    def relevant_rules(self, about: str = "", limit: int = 5000) -> list[Rule]:
        if sum(len(r.text) + len(r.source) + 10 for r in self.rules) <= limit:
            return self.rules
        wanted = set(re.findall(r"[a-z]{4,}", (about + " " + " ".join(c for f in self.frames.values() for c in f.kinds)).casefold()))
        def weight(r: Rule) -> float:
            said = set(re.findall(r"[a-z]{4,}", r.text.casefold()))
            return len(said & wanted) + 2 * bool(re.search(r"\d", r.text)) + 2 * bool(
                re.search(r"\b(?:shall|must|only|not|limit|maximum|minimum|rate|payable|entitled|within|exceed|subject to|provided)\b", r.text, re.I))
        kept, size = set(), 0
        for r in sorted(self.rules, key=weight, reverse=True):
            size += len(r.text) + len(r.source) + 10
            if size > limit:
                break
            kept.add(r.id)
        return [r for r in self.rules if r.id in kept]

    def corpus(self) -> str:
        """The rules, titles, headings and short tables (a rate card): what a program's constants are checked against. The ranges
        and totals of the data are left out on purpose: a program has to work those out, not copy them."""
        small = [_show(v) for f in self.frames.values() if len(f.df) <= 12 for c in f.kinds for v in f.df[c]]
        return "\n".join([r.text for r in self.rules] + [t for f in self.frames.values() for t in f.titles + list(f.kinds)] + small)


_SCALES = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7, "million": 1e6, "mn": 1e6, "billion": 1e9}


def plain_numbers(text: str) -> str:
    """Grouped numbers with the plain number after them: "Rs 20,00,000 [2000000]", "5.5 lakh [550000]". Lakh and crore grouping
    is easily misread by a model trained mostly on thousands and millions."""
    def told(m: re.Match) -> str:
        value = float(m.group(1).replace(",", ""))
        word = (m.group(2) or "").casefold()
        if "," not in m.group(1) and not word:
            return m.group(0)
        value *= _SCALES.get(word, 1)
        return f"{m.group(0)} [{value:.10g}]" if value < 1e10 else f"{m.group(0)} [{value:.0f}]"
    return re.sub(r"(?<![\w.,])(\d(?:[\d,]*\d)?(?:\.\d+)?)(?:\s*(lakhs?|lacs?|crores?|cr|million|mn|billion)\b)?(?![\d,]*\d)", told, text, flags=re.I)


def _decodes(raw: bytes, encoding: str) -> bool:
    try:
        raw.decode(encoding)
        return True
    except UnicodeDecodeError:
        return False


def cell_list(series: pd.Series) -> tuple[str, dict[str, int]] | None:
    """(separator, {item: count}) when the cells of a column hold lists, such as "Create PO; Receive Goods"."""
    values = [str(v) for v in series.dropna()]
    for sep in (";", "|", ",", "/"):
        many = [v for v in values if sep in v]
        if len(many) < max(2, 0.15 * len(values)):
            continue
        items: dict[str, int] = {}
        for v in values:
            for x in v.split(sep):
                if x.strip():
                    items[x.strip()] = items.get(x.strip(), 0) + 1
        if 2 <= len(items) <= 40 and len(items) <= 0.6 * sum(items.values()):  # the same few items come back again and again
            return sep, items
    return None


def _show(v: Any) -> str:
    if v is None or v is pd.NaT or (isinstance(v, float) and v != v):
        return "(blank)"
    if isinstance(v, pd.Timestamp):
        return f"{v:%Y-%m-%d}"
    return f"{v:,.2f}".removesuffix(".00") if isinstance(v, float) else str(v)[:40]


# --------------------------------------------------------------------------- what the engine sees
def _links(frames: dict[str, Frame]) -> list[Link]:
    """Pairs of columns in different tables that name the same things, found from their values, not their headings."""
    names, found = list(frames), []
    keyed: dict[tuple[str, str], dict[str, str]] = {}
    for n in names:
        for c, kind in frames[n].kinds.items():
            if kind == "text":
                lists = cell_list(frames[n].df[c])
                values = {idkey(v): str(v) for v in (lists[1] if lists else frames[n].df[c].dropna()) if idkey(v)}
                if len(values) >= 2:
                    keyed[(n, c)] = values
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            options = []
            for (ta, ca), va in keyed.items():
                if ta != a:
                    continue
                for (tb, cb), vb in keyed.items():
                    if tb != b:
                        continue
                    common = va.keys() & vb.keys()
                    share = len(common) / min(len(va), len(vb))
                    if len(common) < 2 or share < 0.5 or (len(common) < 3 and share < 1):
                        continue
                    lone = max(len(va) / max(1, frames[a].df[ca].notna().sum()), len(vb) / max(1, frames[b].df[cb].notna().sum()))
                    if lone < 0.8:  # neither side lists each thing once: two columns that merely share categories
                        continue
                    coded = bool(ID_WORD.search(ca) or ID_WORD.search(cb))  # a code identifies better than a name
                    options.append((share * lone * (1 + 0.1 * len(common) ** 0.5) + 0.2 * similarity(ca, cb) + 0.3 * coded, ca, cb, common))
            options.sort(key=lambda x: -x[0])
            used: list[tuple[str, str]] = []
            for score, ca, cb, common in options:
                va, vb = keyed[(a, ca)], keyed[(b, cb)]
                # a person or a code may stand in two columns of one table (raised by, approved by): the side that lists each
                # thing once may be used again, any other column only once
                once_a = len(va) == frames[a].df[ca].notna().sum()
                once_b = len(vb) == frames[b].df[cb].notna().sum()
                share = len(common) / min(len(va), len(vb))
                if len(used) >= 4 or any((ca == x and not (once_a and cb != y and share >= 0.7)) or
                                         (cb == y and not (once_b and ca != x and share >= 0.7)) for x, y in used):
                    continue
                used.append((ca, cb))
                link = Link(f"L{len(found) + 1}", a, ca, b, cb, len(common), sorted(v for k, v in va.items() if k not in common),
                            sorted(v for k, v in vb.items() if k not in common), any(va[k] != vb[k] for k in common))
                link.lists = bool(cell_list(frames[a].df[ca]) or cell_list(frames[b].df[cb]))
                link.score = score
                link.differs = [] if link.lists else _disagreements(frames[a], ca, frames[b], cb)
                found.append(link)
    return found[:12]


def _disagreements(a: Frame, ca: str, b: Frame, cb: str) -> list[dict[str, Any]]:
    """Number columns of two linked tables that agree for most things and not for some (after adding up repeats)."""
    sums_a = a.df.assign(_k=a.df[ca].map(idkey)).groupby("_k")
    sums_b = b.df.assign(_k=b.df[cb].map(idkey)).groupby("_k")
    shown = {idkey(v): str(v) for v in a.df[ca].dropna()}
    out = []
    for x in (c for c, k in a.kinds.items() if k == "number"):
        best = None
        for y in (c for c, k in b.kinds.items() if k == "number"):
            left, right = sums_a[x].sum(min_count=1), sums_b[y].sum(min_count=1)
            both = pd.concat([left, right], axis=1, join="inner").dropna()
            both = both[(both.index != "") & ((both.iloc[:, 0] != 0) | (both.iloc[:, 1] != 0))]
            if len(both) < 3 or both.iloc[:, 0].nunique() < 3:
                continue
            same = (both.iloc[:, 0] - both.iloc[:, 1]).abs() <= both.iloc[:, 0].abs().clip(lower=1) * 0.0005 + 0.01
            if same.mean() >= 0.5 and (best is None or same.mean() > best[0]):
                best = (same.mean(), y, both, same)
        if best:
            _, y, both, same = best
            out.append({"columns": (x, y), "of": len(both),
                        "items": [(shown.get(k, k), float(r.iloc[0]), float(r.iloc[1])) for k, r in both[~same].iterrows()]})
    return out[:4]


def _joined(target: Frame, on: str, other: Frame, other_on: str) -> tuple[pd.DataFrame, dict[str, str]]:
    """The columns of ``other`` for every row of ``target``. Where ``other`` has one row per key its values are brought in as they
    are; where it has several, their number, the totals of the amounts, and what is the same on all of them."""
    keys = target.df[on].map(idkey)
    source = other.df.assign(_k=other.df[other_on].map(idkey))
    source = source[source["_k"] != ""]
    single = source["_k"].is_unique
    out, kinds = {"found": keys.isin(set(source["_k"]))}, {"found": "found"}
    grouped = source.groupby("_k", sort=False)
    if not single:
        out["number of rows"], kinds["number of rows"] = keys.map(grouped.size()).fillna(0).astype(float), "number"
    for c, kind in other.kinds.items():
        if c == other_on and not single:
            continue
        if single:
            out[c], kinds[c] = keys.map(source.set_index("_k")[c]), kind
        elif kind == "number":
            if re.search(r"\brate\b|%|\bper\b|/|\bprice\b|percent|ratio|\bage\b", c, re.I):
                continue  # adding up rates means nothing
            out[f"total of {c}"], kinds[f"total of {c}"] = keys.map(grouped[c].sum(min_count=1)), "number"
        elif (grouped[c].nunique(dropna=False) <= 1).mean() >= 0.95:
            out[c], kinds[c] = keys.map(grouped[c].first()), kind
        elif kind == "date":
            out[f"first {c}"], out[f"last {c}"] = keys.map(grouped[c].min()), keys.map(grouped[c].max())
            kinds[f"first {c}"] = kinds[f"last {c}"] = "date"
    return pd.DataFrame(out, index=target.df.index), kinds


def link_columns(frames: dict[str, Frame], links: list[Link]) -> None:
    """Give every table the columns of the tables it links to, named "other table: Column", so that a test never has to join
    anything. A table reached through another one (invoice -> customer -> region) is brought in too, one step further."""
    ways: dict[str, list[tuple[str, str, str]]] = {n: [] for n in frames}   # table -> (own column, other table, its column)
    for name in frames:
        best: dict[str, Link] = {}
        mine = [x for x in links if name in (x.left, x.right) and not x.lists]
        for x in sorted(mine, key=lambda x: -x.score):
            best.setdefault(x.right if x.left == name else x.left, x)
        for x in mine:
            other = x.right if x.left == name else x.left
            own, theirs = (x.left_on, x.right_on) if x.left == name else (x.right_on, x.left_on)
            first = best[other]
            chosen = first.right_on if first.left == name else first.left_on
            if theirs == chosen and (own, other, theirs) not in ways[name]:
                ways[name].append((own, other, theirs))
    added: dict[str, pd.DataFrame] = {}
    for name, frame in frames.items():
        parts: list[pd.DataFrame] = []
        for own, other, theirs in ways[name]:
            several = sum(o == other for _, o, _ in ways[name]) > 1
            label = f"{other} by {own}" if several else other
            columns, kinds = _joined(frame, own, frames[other], theirs)
            parts.append(columns.rename(columns=lambda c, l=label: f"{l}: {c}"))
            frame.linked |= {f"{label}: {c}": k for c, k in kinds.items()}
            frame.linked_on.append(f'"{own}" matched with {other} "{theirs}"')
            if not frames[other].df[theirs].map(idkey).replace("", None).dropna().is_unique:
                continue
            for own2, far, theirs2 in ways[other]:  # one step further, unless this table reaches it by itself
                if far == name or any(o == far for _, o, _ in ways[name]) or own2 == theirs or f"{far}: found" in frame.linked:
                    continue
                bridge = Frame(name, "", pd.DataFrame({own2: frame.df[own].map(idkey).map(
                    frames[other].df.assign(_k=frames[other].df[theirs].map(idkey)).drop_duplicates("_k").set_index("_k")[own2])},
                    index=frame.df.index), {own2: "text"}, {})
                columns, kinds = _joined(bridge, own2, frames[far], theirs2)
                parts.append(columns.rename(columns=lambda c, l=far: f"{l}: {c}"))
                frame.linked |= {f"{far}: {c}": k for c, k in kinds.items()}
                frame.linked_on.append(f'through {other} "{own2}" matched with {far} "{theirs2}"')
        if parts:
            added[name] = pd.concat([frame.df, *parts], axis=1)
    for name, df in added.items():
        frames[name].df = df


def _record(row: pd.Series) -> dict[str, Any]:
    return {str(k): (None if v is None or v is pd.NaT or (isinstance(v, float) and v != v) else f"{v:%Y-%m-%d}" if isinstance(v, pd.Timestamp)
                     else v.item() if hasattr(v, "item") else v) for k, v in row.items()}


def naming_column(frame: Frame) -> str:
    """The column that names a row: the text column with the most different values, earlier ones first."""
    best, name = 0.0, ""
    for c, kind in frame.kinds.items():
        if kind == "text" and len(frame.df):
            share = frame.df[c].nunique() / len(frame.df)
            if share > best + 0.02:
                best, name = share, c
    return name


def pairs_held(frames: dict[str, Frame]) -> list[tuple[str, str, str, str, str, str, pd.DataFrame]]:
    """Tables of pairs (roles that conflict, items that go together, parties that are related) held against tables where one
    record has several of those values, in one cell or over several rows.
    Gives (table, column, naming column, pair table, its first column, its second column, the rows with "_why")."""
    out = []
    for pair, p in frames.items():
        words = [c for c, k in p.kinds.items() if k == "text"]
        if not 1 <= len(p.df) <= 200 or len(words) < 2:
            continue
        for name, f in frames.items():
            if name == pair:
                continue
            found = None
            for c in (c for c, k in f.kinds.items() if k == "text"):
                lists = cell_list(f.df[c])
                vocabulary = {idkey(v) for v in (lists[1] if lists else f.df[c].dropna())} - {""}
                if len(vocabulary) < 2 or (not lists and len(vocabulary) > 0.6 * len(f.df)):
                    continue
                inside = [x for x in words if (keys := p.df[x].map(idkey))[lambda k: k != ""].isin(vocabulary).mean() >= 0.7 and keys.nunique() >= 1]
                if len(inside) < 2:
                    continue
                a, b = inside[:2]
                notes = [x for x in p.kinds if x not in (a, b) and p.kinds[x] == "text"]
                couples = [(idkey(r[a]), idkey(r[b]), f"has both {r[a]} and {r[b]}" + (f" ({r[notes[0]]})" if notes and isinstance(r[notes[0]], str) else ""))
                           for _, r in p.df.iterrows() if idkey(r[a]) and idkey(r[b]) and idkey(r[a]) != idkey(r[b])]
                item = naming_column(f)
                if lists:
                    held = f.df[c].map(lambda v, sep=lists[0]: {idkey(x) for x in str(v).split(sep)} if isinstance(v, str) else set())
                    rows = f.df
                else:  # one value on each row: the record is whoever the rows belong to
                    owners = [k for k, kind in f.kinds.items() if kind == "text" and k != c and 3 <= f.df[k].nunique() < 0.95 * len(f.df)]
                    if not owners:
                        continue
                    item = max(owners, key=lambda k: f.df[k].nunique())
                    whose = f.df[item].map(idkey)
                    sets = f.df[c].map(idkey).groupby(whose).agg(set)
                    rows = f.df[(whose != "") & ~whose.duplicated()]
                    held = rows[item].map(idkey).map(sets)
                why = held.map(lambda have: "; ".join(w for x, y, w in couples if x in have and y in have))
                hit = rows[why != ""].assign(_why=why[why != ""])
                if 0 < len(hit) <= 0.5 * len(rows):
                    found = (name, c, item, pair, a, b, hit)
                    break
            if found:
                out.append(found)
    return out


def f_linked(frame: Frame, there: str) -> list[tuple[str, str]]:
    """The columns a table got from another one, with their kinds."""
    return [(c, k) for c, k in frame.linked.items() if c.startswith(f"{there}: ") and c in frame.df]


def marks_that_do_not_fit(frames: dict[str, Frame]) -> list[tuple[str, str, str, str, str, pd.DataFrame, bool]]:
    """A mark (a status, a yes/no, a type) that goes with being in another list, and the few records where the two contradict each
    other: a user who is in the list of leavers and not disabled like the others, a paid invoice that is not in the payments.
    Gives (table, column, naming column, other list, the value of the mark, the records, whether they are in the other list)."""
    out = []
    for name, f in frames.items():
        item = naming_column(f)
        if not item or len(f.df) < 10:
            continue
        for there in [c[: -len(": found")] for c, k in f.linked.items() if k == "found" and c in f.df]:
            inside = f.df[f"{there}: found"].fillna(False).astype(bool)
            n, listed = len(f.df), int(inside.sum())
            if listed < 3 or n - listed < 3:
                continue
            best = None
            for c in (c for c, k in f.kinds.items() if k in ("text", "yes/no") and 2 <= f.df[c].map(idkey).nunique() <= 5):
                keys = f.df[c].map(idkey)
                for key in keys[inside].unique():
                    has = keys == key
                    a, total = int((has & inside).sum()), int(has.sum())
                    if not key or a < 2 or total == n:
                        continue
                    # how likely so many of them would stand in the other list by chance alone
                    chance = sum(math.comb(listed, i) * math.comb(n - listed, total - i) for i in range(a, min(listed, total) + 1)
                                 if total - i <= n - listed) / math.comb(n, total)
                    odd_in, odd_out = f.df[inside & ~has], f.df[~inside & has]
                    if chance <= 0.02 and (best is None or chance < best[0]) and len(odd_out) <= 0.1 * a + 0.5 and len(odd_in) <= max(2, a):
                        best = (chance, c, str(f.df[c][has].iloc[0]), odd_in, odd_out)
            if best:
                _, c, value, odd_in, odd_out = best
                out += [(name, c, item, there, value, rows, side) for rows, side in ((odd_in, True), (odd_out, False)) if 0 < len(rows) <= 0.2 * n + 1]
    return out


def facts(frames: dict[str, Frame], links: list[Link]) -> list[Fact]:
    """What the engine can say about single rows without knowing the assignment: who is in one table and not in the other,
    amounts of linked records that differ where the rest agree, repeated numbers, records entered twice, dates out of order."""
    out: list[Fact] = []

    def add(text: str, table: str, item: str, question: str, rows: pd.DataFrame, why: Any, amount: str | None = None) -> None:
        shown = [str(v) for v in rows[item]] if item in rows else []
        out.append(Fact(f"S{len(out) + 1}", f"{text}: {', '.join(shown[:12])}" + (f" and {len(shown) - 12} more" if len(shown) > 12 else ""),
                        table, item, question, [{"item": str(r[item]), "why": why(r) if callable(why) else why,
                                                 "amount": _record(r).get(amount) if amount else None, "record": _record(r)}
                                                for _, r in rows.iterrows()], len(frames[table].df)))

    pairs: set[tuple[str, str]] = set()
    for x in sorted((x for x in links if not x.lists), key=lambda x: -x.score):
        for here, on, there, there_on, differing in ((x.left, x.left_on, x.right, x.right_on, 0), (x.right, x.right_on, x.left, x.left_on, 1)):
            f, item = frames[here], naming_column(frames[here])
            if (here, there) in pairs and on not in {m.split('"')[1] for m in f.linked_on}:
                continue
            keys = f.df[on].map(idkey)
            missing = f.df[(keys != "") & ~keys.isin(set(frames[there].df[there_on].map(idkey)))]
            if 0 < len(missing) <= 0.5 * len(f.df):
                add(f'In {here} ("{on}") but not in {there} ("{there_on}")', here, item, f"Is every {on} of {here} also in {there}?", missing,
                    f"not in {there}")
        for d in x.differs if (x.left, x.right) not in pairs else []:
            if 0 < len(d["items"]) <= 0.5 * d["of"]:
                a, b = d["columns"]
                odd = {idkey(i): (p, q) for i, p, q in d["items"]}
                f = frames[x.left]
                rows = f.df[f.df[x.left_on].map(idkey).isin(odd)]
                add(f'"{a}" in {x.left} differs from "{b}" in {x.right}, although the two agree for {d["of"] - len(odd)} others', x.left,
                    naming_column(f), f"Does {a} in {x.left} agree with {b} in {x.right}?", rows,
                    lambda r, odd=odd, a=a, b=b, x=x: "{0} is {2:,.2f} in {4} and {1} is {3:,.2f} in {5}".format(a, b, *odd[idkey(r[x.left_on])], x.left, x.right))
        pairs |= {(x.left, x.right), (x.right, x.left)}
    for name, f in frames.items():
        item = naming_column(f)
        if not f.period or not item or len(f.df) < 6:
            continue
        first, last, words = f.period
        for c in [c for c, k in {**f.kinds, **f.linked}.items() if k == "date" and c in f.df]:
            filled = f.df[f.df[c].notna()]
            seldom = len(filled) < 0.5 * len(f.df)   # leaving, closing, cancelling: an event most records do not have
            for side, rows in (("before", filled[filled[c] < first]), ("after", filled[filled[c] > last + pd.Timedelta(hours=24)])):
                if 0 < len(rows) <= 0.2 * len(f.df) and not (seldom and side == "after"):
                    add(f'{name} covers {words}, but "{c}" is {side} that period', name, item, f'Does "{c}" of every {item} in {name} fit {words}?', rows,
                        lambda r, c=c, side=side, words=words: f"{c.split(': ')[-1]} is {r[c]:%d %B %Y}, {side} {words}")
                    out[-1].column = c.split(": ")[-1]
    for name, c, item, there, value, rows, listed in marks_that_do_not_fit(frames):
        text = (f'In {name} "{c}" is {value} only for records that are also in {there}, but for these, which are in {there} too, it is not' if listed else
                f'In {name} "{c}" is {value} for these, although they are not in {there} and nearly every other {value} one is')
        dates = [x for x, k in f_linked(frames[name], there) if k == "date"]
        add(text, name, item, f'Does "{c}" in {name} fit with who is in {there}?', rows, lambda r, c=c, there=there, listed=listed, dates=dates: (
            f"{'in' if listed else 'not in'} {there}" + "".join(f", {x.split(': ')[-1]} {r[x]:%d %B %Y}" for x in dates[:1] if listed and r[x] == r[x] and r[x])
            + f", but {c} is {r[c] if isinstance(r[c], str) else 'blank'}"))
    for name, c, item, pair, a, b, rows in pairs_held(frames):
        add(f'In {name} one {item} has in "{c}" both values of a row of {pair} ("{a}" and "{b}")', name, item,
            f"Does no {item} of {name} have both sides of a row of {pair}?", rows, lambda r: str(r["_why"]))
    for name, f in frames.items():
        item = naming_column(f)
        if not item or len(f.df) < 6:
            continue
        for c, kind in f.kinds.items():
            if kind != "text" or not ID_WORD.search(c):
                continue
            keys = f.df[c].map(idkey)
            again = f.df[(keys != "") & keys.duplicated(keep=False)]
            if 0 < len(again) <= 0.1 * len(f.df) + 2 and keys.nunique() >= 0.85 * (keys != "").sum():
                add(f'The same "{c}" stands more than once in {name}', name, c, f"Is every {c} in {name} used only once?",
                    again.assign(_k=keys).sort_values("_k").drop(columns="_k"), f"{c} is used more than once")
        numbered = [c for c, k in f.kinds.items() if k == "text" and f.df[c].nunique() >= 0.85 * len(f.df)]
        numbered = [c for c in numbered if ID_WORD.search(c)] or numbered
        rest = [c for c in f.kinds if c not in numbered and f.df[c].nunique() > 1]
        if len(rest) >= 3 and any(f.kinds[c] == "number" for c in rest) and any(f.kinds[c] != "number" for c in rest):
            twin = f.df[f.df.duplicated(rest, keep=False) & f.df[rest].notna().sum(axis=1).ge(3)]
            if 0 < len(twin) <= 0.1 * len(f.df) + 2:
                add(f"Entries in {name} that are the same in everything but their number ({', '.join(rest[:5])})", name, item,
                    f"Is any entry in {name} recorded twice?", twin.sort_values(rest, key=lambda s: s.astype(str)), "the same as another entry in everything but its number")
        dates = [c for c, k in f.kinds.items() if k == "date"]
        for i, a in enumerate(dates):
            for b in dates[i + 1:]:
                both = f.df[f.df[a].notna() & f.df[b].notna()]
                if len(both) < 8:
                    continue
                first, second = (a, b) if (both[a] <= both[b]).mean() >= 0.5 else (b, a)
                odd = both[both[first] > both[second]]
                if 0 < len(odd) <= 0.12 * len(both):
                    add(f'In {name} "{first}" is after "{second}", the other way round than in the other {len(both) - len(odd)} rows', name, item,
                        f"Is {first} on or before {second} in {name}?", odd, f"{first} is after {second}")
    return out[:14]
