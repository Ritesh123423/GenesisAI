"""Carrying out corrections (corrections.py) on a workpaper that is already made, in the same workbook.

A wrong figure is put right where it comes from: in the copy of the client's cell the checks read, never in the client's file.
The checks then run twice, as the workbook stands and with the new figure, and only the sheets whose results differ are written
again, so whatever rests on the figure follows it. A check that was left out is really performed, or listed as still open when
the program has none or a file is missing. Changes of the look are made in the workbook itself and made again on a sheet that is
rewritten later. Every change goes on the sheet "Revision log": who asked for it, when, in which words, why, on what evidence, and
the old and the new value. A figure of the client is changed only with a reason and evidence (grounds.py), and a changed workbook
loses its sign-off.
"""

from __future__ import annotations

import copy
import datetime as dt
import re
import shutil
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from openpyxl import load_workbook
from openpyxl.comments import Comment
from openpyxl.utils import column_index_from_string, get_column_letter

from . import corrections, documents, full_review, grounds, looks, pack, procedures
from .corrections import Change, Check, Figure, Known, Look, Setting, Unclear, Wording, shown
from .full_review import CATALOGUE, SHEET, Gap, Review
from .maker import Outcome, write_procedures
from .readers import num

PROCEDURES = "Procedures"       # the one sheet of a working paper made by checks.py
_MOST = 200                     # figures worked out again that are logged one by one


def fresh(engine: str, request: str, evidence: Sequence[str], partly: bool = False) -> dict[str, Any]:
    """What has to be remembered of a workbook to change it later. ``engine``: "review", "checks" or "other"."""
    return {"engine": engine, "request": request, "evidence": list(evidence), "partly": partly, "also": [], "corrected": [], "looks": [], "names": {}, "extra": [], "open": [], "renamed": {}}


class NotPossible(Exception):
    """The checks could not be performed again; the workbook is left as it was."""


@dataclass
class Result:
    said: list[str] = field(default_factory=list)      # what was done, for the chat
    open: list[str] = field(default_factory=list)      # asked for and not done, with the reason
    question: Unclear | None = None
    rest: list[Any] = field(default_factory=list)      # wishes that wait behind the question
    changed: bool = False
    kinds: list[str] = field(default_factory=list)     # format change, figure correction, missing procedure …
    again: list[str] = field(default_factory=list)     # sheets of the checks that ran again and came out differently


@dataclass
class Spot:
    """One figure of the workbook, or of a client's file (``sheet`` empty)."""
    sheet: str
    row: int
    column: int
    heading: str
    label: str
    value: float
    about: str = ""
    src: str = ""
    values: Any = None              # the whole row it stands in
    sources: Any = None             # pack.Sources, to read ``src`` with
    homes: list[dict[str, Any]] | None = None
    empty: bool = False             # nothing stands there yet


@dataclass
class Fix:
    words: str
    home: dict[str, Any]
    spot: Spot
    old: float
    new: float
    raw: Any                        # what is put into the cell: "4,52,000.00 Dr" where the client's cell is written so
    wish: Any = None                # the corrections.Figure it came from, with its reason and its evidence


def _same(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(abs(a) - abs(b)) <= max(0.011, abs(b) * 1e-6)


def _figure(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def _digits(value: float) -> str:
    return f"{abs(value):.2f}".rstrip("0").rstrip(".").replace(".", "")


def _slip(new: float, held: float) -> int:
    """How likely ``held`` is a slip for ``new``: 1 when the same digits stand in another order, 2 when one digit differs, is missing or
    is too many, 0 when neither."""
    a, b = _digits(new), _digits(held)
    if a == b or min(len(a), len(b)) < 3:
        return 0
    if sorted(a) == sorted(b):
        return 1
    if len(a) == len(b):
        return 2 if sum(x != y for x, y in zip(a, b)) == 1 else 0
    short, long = sorted((a, b), key=len)
    return 2 if len(long) - len(short) == 1 and any(long[:n] + long[n + 1:] == short for n in range(len(long))) else 0


_OTHER_NAMES = {   # what a user calls a line, and what the accounts may call it
    "debtor": ("receivable", "customer"), "receivable": ("debtor",), "creditor": ("payable", "supplier", "vendor"), "payable": ("creditor",), "stock": ("inventorie", "inventory"), "inventory": ("stock", "inventorie"), "inventorie": ("stock", "inventory"),
    "turnover": ("revenue", "sale"), "sale": ("revenue", "turnover"), "revenue": ("sale", "turnover"), "wip": ("progres",), "cwip": ("progres",), "ppe": ("equipment",), "salarie": ("employee", "salary", "wage"), "salary": ("employee", "salarie", "wage"),
    "wage": ("salary", "salarie", "employee"), "loan": ("borrowing", "facility"), "borrowing": ("loan",), "opening": ("previou",), "narration": ("particular",), "vendor": ("supplier",), "supplier": ("vendor", "party"), "qty": ("quantity",), "bill": ("invoice",), "invoice": ("bill",),
}


def _stems(text: Any) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", str(text or "").casefold())}


def _above(grid: Sequence[Sequence[Any]], row: int, column: int) -> str:
    """The heading over a cell of a client's sheet (row and column from 1)."""
    for r in range(row - 2, -1, -1):
        held = grid[r][column - 1] if column <= len(grid[r]) else None
        if isinstance(held, str) and held.strip() and num(held) is None:
            return " ".join(held.split())
    return ""


def _key(home: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(home.get(k) for k in ("kind", "file", "sheet", "row", "col", "place"))


# ------------------------------------------------------------------------------------------ the results behind the workbook

class Standing:
    """The results a workbook shows: those it was made of, and checks added to it later."""

    def __init__(self, main: Outcome | None, extra: Review | None) -> None:
        self.main, self.extra = main, extra
        self.review = main if isinstance(main, Review) else None
        self.groups: dict[str, list[Any]] = {}
        if self.review is not None:
            self.groups.update(self.review.groups)
        elif main is not None:
            self.groups[PROCEDURES] = [p for p in main.procedures if p.kind not in ("contents", "invoice")]
        if extra is not None:
            self.groups.update(extra.groups)

    def each(self) -> Iterator[Outcome]:
        yield from (o for o in (self.main, self.extra) if o is not None)

    def places(self) -> dict[int, tuple[str, int]]:
        """Where each row of a result stands: id of the row -> (sheet, row)."""
        return {id(values): spot for o in self.each() for spot, (_, values, _) in o.placed.items()}


def _printed(found: list[Any]) -> str:
    """A result as the workbook shows it, to tell whether it changed."""
    def value(v: Any) -> Any:
        return round(float(v), 4) if _figure(v) else None if isinstance(v, float) else str(v) if v is not None else None
    return repr([(p.title, p.columns, [[*map(value, r), getattr(r, "src", "")] for r in p.rows], [[*map(value, r)] for r in p.exceptions], [str(f) for f in p.findings],
                  p.answer, p.clear, p.basis, p.limits, sorted((k, str(w)) for k, w in p.unable.items())) for p in found])


def sheet_of(key: str) -> str:
    return SHEET.get(key, key)


# ------------------------------------------------------------------------------------------ the work

class Revision:
    """One message of corrections, carried out on a copy of the workbook at ``path``.

    ``perform(state, everything)`` runs the checks again on the client's files (None when they are gone): those of the request the
    workbook was made for, or every check there is. ``missing(review)`` says what a review leaves open. ``papers`` are the documents
    as the reader gave them ({"name", "payload"})."""

    def __init__(self, path: Path, state: dict[str, Any], perform: Callable[[dict[str, Any], bool], Outcome | None], missing: Callable[[Any], list[str]],
                 papers: Sequence[dict[str, Any]] = (), now: dt.datetime | None = None, log: Callable[[str], None] = lambda _: None, attached: Sequence[str] = ()) -> None:
        self.path, self.state, self.perform, self.missing, self.papers, self.log = path, copy.deepcopy(state), perform, missing, papers, log
        self.book = load_workbook(path)
        self.now = now or dt.datetime.now()
        self.attached = list(attached)      # files that came with this message, for a check that needed one
        self.result = Result()
        self.lines: list[list[Any]] = []
        self.by = self.user = ""            # who asks for the change, as the trail names them, and their name alone
        self.ground = ("", "")              # the reason and the evidence of what is being changed
        self.expected: list[tuple[str, Callable[[Any], bool]]] = []
        self.painted: dict[tuple[Any, str, str], tuple[str, Any]] = {}
        self._standing: Standing | None = None
        self._all: list[Spot] | None = None

    @property
    def known(self) -> Known:
        cells = [c.value for ws in self.book for row in ws.iter_rows() for c in row if c.value is not None]
        texts = [v for v in cells if isinstance(v, str)]
        return Known(list(self.book.sheetnames), corrections.words_of(texts), [p["name"] for p in self.papers], corrections.numbered_names(texts),
                     {abs(float(v)) for v in cells if _figure(v)}, grounds.headed(texts))

    # -------------------------------------------------------------------------------- running the checks

    def _run(self, state: dict[str, Any]) -> Standing:
        main = self.perform(state, False) if state["engine"] != "other" else None
        if main is None and state["engine"] != "other":
            raise NotPossible("the client's files it was made from could not be read again")
        lacking = [k for k in state["extra"] if not (isinstance(main, Review) and k in main.groups)]
        extra: Any = self.perform(state, True) if lacking else None
        for outcome in (main, extra):
            if outcome is not None and outcome.path is not None:
                shutil.rmtree(outcome.path.parent, ignore_errors=True)
        if isinstance(main, Review):
            if extra is not None:
                self._merge(main, extra, lacking)
            for one in state["open"]:
                main.gaps = [g for g in main.gaps if g.what != one["what"]]
                main.gaps.append(Gap(one["what"], "", one["why"]))
            main.client = state["names"].get("client", main.client)
            main.period = state["names"].get("period", main.period)
            return Standing(main, None)
        if extra is not None:
            extra.groups = {k: v for k, v in extra.groups.items() if k in lacking}
            extra.placed = {spot: held for spot, held in extra.placed.items() if spot[0] in {SHEET[k] for k in extra.groups}}
        return Standing(main, extra)

    @staticmethod
    def _merge(review: Review, whole: Review, keys: list[str]) -> None:
        """Take the results of these checks from a review of everything into one that was asked for part of the files only."""
        for key in keys:
            if key not in whole.groups:
                continue
            found = whole.groups[key]
            review.groups[key] = found
            review.procedures += found
            review.placed.update({spot: held for spot, held in whole.placed.items() if spot[0] == SHEET[key]})
            for part in whole.parts:
                if key in part.done:
                    mine = next((p for p in review.parts if p.called == part.called), None)
                    if mine is None:
                        review.parts.append(full_review.Part(part.file, part.name, part.kind, part.item, [key]))
                    elif key not in mine.done:
                        mine.done.append(key)
                    review.gaps = [g for g in review.gaps if not (g.what == "Review of the file" and g.file == part.called)]
            review.gaps = [g for g in review.gaps if g.what != SHEET[key]] + [g for g in whole.gaps if g.applies and g.what.split(",")[0] == SHEET[key]]
        review.groups = {key: review.groups[key] for key, _, _, _ in CATALOGUE if key in review.groups}

    @property
    def standing(self) -> Standing:
        if self._standing is None:
            self.log("Reading the workpaper and the files behind it…")
            self._standing = self._run(self.state)
        return self._standing

    # -------------------------------------------------------------------------------- finding a figure

    def _now_called(self, sheet: str) -> str:
        return self.state["renamed"].get(sheet, sheet)

    def _spots(self) -> list[Spot]:
        """Every figure of the workbook."""
        if self._all is not None:
            return self._all
        out: list[Spot] = []
        taken = set()
        for outcome in self.standing.each():
            sources = pack.Sources(outcome)
            for (sheet, row), (p, values, columns) in outcome.placed.items():
                taken.add(self._now_called(sheet))
                label = " ".join(" ".join(v.split()) for v in values if isinstance(v, str))
                out += [Spot(self._now_called(sheet), row, n, columns[n - 1] if n <= len(columns) else "", label, float(v), p.title, getattr(values, "src", ""), values, sources)
                        for n, v in enumerate(values, 1) if _figure(v)]
        if self.state["engine"] == "other":
            for ws in self.book:
                if ws.title in taken or ws.title == pack.LOG:
                    continue
                heads = {(r, cell.column): str(cell.value) for cell, table in looks.headings(ws, looks.roles(ws)) for r in range(table[0] + 1, table[3] + 1)}
                for cells in ws.iter_rows():
                    label = " ".join(c.value for c in cells if isinstance(c.value, str) and not c.value.startswith("="))
                    out += [Spot(ws.title, c.row, c.column, heads.get((c.row, c.column), ""), label, float(c.value), homes=[{"kind": "own", "sheet": ws.title, "row": c.row, "col": c.column}])
                            for c in cells if _figure(c.value)]
        self._all = out
        return out

    def _client_spots(self, file: str = "") -> list[Spot]:
        """Every figure of the client's sheets, for one that no sheet of the workbook shows."""
        out: list[Spot] = []
        for outcome in self.standing.each():
            for (source, name), grid in outcome.data.sheets.items():
                if file and source != file:
                    continue
                heads: dict[int, str] = {}      # the last words above each column
                for r, row in enumerate(grid, 1):
                    words = {c: " ".join(v.split()) for c, v in enumerate(row, 1) if isinstance(v, str) and v.strip() and num(v) is None}
                    out += [Spot("", r, c, heads.get(c, ""), " ".join(words.values()), float(num(v) or 0), f"{source} {name}", homes=[{"kind": "cell", "file": source, "sheet": name, "row": r, "col": c}])
                            for c, v in enumerate(row, 1) if v not in (None, "") and not isinstance(v, bool) and num(v) is not None]
                    heads.update(words)
            break
        return out

    def _grid(self, home: dict[str, Any]) -> Any:
        return next((o.data.sheets[(home["file"], home["sheet"])] for o in self.standing.each() if (home["file"], home["sheet"]) in o.data.sheets), [])

    def _document(self, name: str) -> dict[str, Any]:
        payload = next((p.get("payload") or {} for p in self.papers if p["name"] == name), {})
        return documents.put_right(name, payload, self.state["corrected"])

    def _homes(self, spot: Spot) -> list[dict[str, Any]]:
        """The cells of the client's files a figure is taken from; none when the program worked it out."""
        if spot.homes is not None:
            return spot.homes
        cells: list[dict[str, Any]] = []
        out: list[dict[str, Any]] = []
        for one in filter(None, spot.sources.split.split(spot.src)):
            file, _, rest = one.partition(" › ")
            cell, rows = pack._REF.match(rest), pack._ROWS.match(rest)
            if cell:
                home = {"kind": "cell", "file": file, "sheet": cell["sheet"], "row": int(cell["row"]), "col": column_index_from_string(cell["column"])}
                if _same(num(spot.sources.value(one)[1]), spot.value):
                    cells.append(home)
            elif rows and (file, rows["sheet"]) in spot.sources.grids:
                grid, listed = spot.sources.grids[(file, rows["sheet"])], [int(n) for n in re.findall(r"\d+", rows["rows"])]
                for r in range(listed[0], listed[-1] + 1) if " to " in rows["rows"] else listed:
                    held = grid[r - 1] if r <= len(grid) else []
                    alike = _stems(spot.heading)
                    fits = [(len(alike & _stems(_above(grid, r, c))), -c) for c, v in enumerate(held, 1) if not isinstance(v, bool) and (_same(num(v), spot.value) or spot.value == 0 and v in (None, ""))]   # an empty cell reads as nothing
                    if spot.value == 0:   # a nil difference is not the nil ESI beside it
                        fits = [x for x in fits if x[0]]
                    if fits:
                        out.append({"kind": "cell", "file": file, "sheet": rows["sheet"], "row": r, "col": -max(fits)[1]})
            else:
                lines = [(t, place) for t, place, _ in documents.places(self._document(file))]
                holding = [place for t, place in lines if any(_same(num(m.group()), spot.value) for m in documents.NUMBER.finditer(t))]
                if rest not in holding:   # "Clause 3": the lines from its heading to the next one
                    clause = re.search(r"\b(\d+)", rest)
                    start = next((n for n, (t, _) in enumerate(lines) if clause and re.match(rf"(?:clause\s+)?{clause.group(1)}\s*[.):]", t, re.I)), None) if rest.startswith("Clause") else None
                    end = next((n for n, (t, _) in enumerate(lines) if start is not None and n > start and re.match(r"(?:clause\s+)?\d+\s*[.):]\s*\D|schedule\b", t, re.I)), len(lines))
                    inside = {place for _, place in lines[start:end]} if start is not None else set()
                    holding = [p for p in holding if p in inside] or (holding if len(holding) == 1 else [])
                    rest = holding[0] if holding else ""
                if rest:
                    out.append({"kind": "place", "file": file, "place": rest, "old": spot.value})
        if len(cells) > 1:   # last year and this year hold the same amount: the first column goes with the first reference
            equal = [n for n, v in enumerate(spot.values, 1) if _figure(v) and _same(v, spot.value)]
            cells = [cells[min(equal.index(spot.column), len(cells) - 1)]]
        spot.homes = cells + [h for h in out if h not in cells]
        return spot.homes

    def _say(self, spot: Spot, place: bool = True) -> str:
        """"Anita Menon, Net pay shown 19,580 (Payroll, row 5)"."""
        label = self._label(spot)
        text = f"{label}{', ' if label and spot.heading else ''}{spot.heading} {'(empty)' if spot.empty else shown(spot.value)}".strip()
        return f"{text} ({self._where(spot)})" if place else text

    def _label(self, spot: Spot) -> str:
        return _first(spot.values) if spot.values is not None else _cut(spot.label)

    def _where(self, spot: Spot) -> str:
        return f"{spot.sheet}, row {spot.row}" if spot.sheet else self._origin((spot.homes or [{}])[0])

    @staticmethod
    def _origin(home: dict[str, Any]) -> str:
        if home.get("kind") == "place":
            return f"{home['file']}, {home['place']}"
        if home.get("kind") == "own":
            return f"{home['sheet']}, {get_column_letter(home['col'])}{home['row']}"
        same = Path(home["file"]).stem == home["sheet"]
        return f"{home['file']}{'' if same else ', ' + home['sheet'].strip()}, {get_column_letter(home['col'])}{home['row']}"

    def _known_clues(self, clues: Sequence[str], pool: Sequence[Spot]) -> tuple[list[str], list[str]]:
        """(clues that stand beside these figures, those that do not). A slip of one letter in a name is read as the name."""
        from audit_agent.agent.request_reader import _distance
        words = {w for s in pool for w in _stems(f"{s.label} {s.heading} {s.sheet} {s.about}")}
        found: list[str] = []
        lost: list[str] = []
        for clue in dict.fromkeys(part for c in clues for part in (re.findall(r"[a-z0-9]+", c) if re.search(r"\d", c) else [c])):   # "fa-002"
            stem = clue.rstrip("s")
            if stem in words:
                found.append(stem)
                continue
            near = [w for w in words if len(stem) > 4 and abs(len(w) - len(stem)) <= 1 and _distance(stem, w, 1) <= 1] or [w for w in _OTHER_NAMES.get(stem, ()) if w in words][:1]
            (found if len(near) == 1 else lost).append(near[0] if len(near) == 1 else clue)
        return found, lost

    def _narrowed(self, f: Figure, pool: list[Spot]) -> tuple[list[Spot], str, bool]:
        """(the figures all clues point to, why there are none, whether a name in the message was not found beside them)."""
        if f.sheets:
            pool = [s for s in pool if s.sheet in f.sheets] or pool
        if f.heading:
            pool = [s for s in pool if s.heading.strip().casefold() == f.heading.strip().casefold()] or pool
        if f.percent:
            rate = re.compile(r"%|\brates?\b|\bper\s*cent", re.I)
            pool = [s for s in pool if rate.search(s.heading) or rate.search(s.label) and abs(s.value) <= 100]
            if not pool:
                return [], "There is no percentage like that in the workbook", False
        if f.cell:
            letters, row = re.match(r"([A-Z]+)(\d+)", f.cell).groups()  # type: ignore[union-attr]
            column = column_index_from_string(letters)
            pool = [s for s in pool if (s.row, s.column) == (int(row), column)] or [s for s in pool if any((h.get("row"), h.get("col")) == (int(row), column) for h in self._homes(s))]
            if not pool:
                return [], f"There is no figure in cell {f.cell}", False
        elif f.row:
            pool = [s for s in pool if s.row == f.row] or [s for s in pool if any(h.get("row") == f.row for h in self._homes(s))]
            if not pool:
                return [], f"There is no figure in row {f.row}{' of ' + f.sheets[0] if f.sheets else ''}", False
        if f.column:
            pool = [s for s in pool if get_column_letter(s.column) == f.column] or pool
        if f.old is not None:
            same = [s for s in pool if _same(s.value, f.old)] or [s for s in pool if any(_same(s.value * u, f.old) for u in (self._unit(h) for h in self._homes(s)) if u > 1)] if f.old >= 1000 or f.old != int(f.old) else [s for s in pool if _same(s.value, f.old)]
            if not same:
                return [], f"I cannot find {shown(f.old)}{' in ' + f.sheets[0] if f.sheets else ''}", False
            pool = same
        found, lost = self._known_clues(f.clues, pool)
        if found:
            sought = set(found)
            hits = [(sum(3 if c in heading else 2 if c in label else c in sheet for c in sought), s) for s in pool
                    for heading, label, sheet in [(_stems(s.heading), _stems(s.label), _stems(f"{s.sheet} {s.about}"))]]   # the name over or beside a figure tells more than the sheet's
            best = max(n for n, _ in hits)
            pool = [s for n, s in hits if n == best]
            lost += [c for c in found if not any(c in _stems(f"{s.label} {s.heading} {s.sheet} {s.about}") for s in pool)]
        elif f.clues and not (f.row or f.cell or f.old is not None or f.column):
            return [], f"I cannot find “{' '.join(f.clues)}”", True
        amounts = [s for s in pool if not (procedures._ID.search(s.heading) and not procedures._NOT_ID.search(s.heading))]   # an account code is no amount
        return amounts or pool, "", bool(lost)

    def _unit(self, home: dict[str, Any]) -> float:
        """How many rupees one unit of the client's statement is: 100000 for "₹ in lakhs"."""
        if home.get("kind") != "cell":
            return 1.0
        return next((float(s.scale or 1) for o in self.standing.each() for s in o.data.statements if (s.source, s.name) == (home["file"], home["sheet"])), 1.0)

    def _ask(self, f: Figure, question: str, lacks: str, options: list[str] | None = None, choices: list[Any] | None = None) -> Unclear:
        return Unclear(f.words, question, options or [], lacks, f, choices or [])

    def _resolve(self, f: Figure) -> Fix | Unclear:
        """The one cell a message means, or the short question that settles it."""
        should = f"should be {shown(f.new)}{'%' if f.percent else ''}" if f.new is not None else "is wrong"
        if f.home:
            spot = next((s for s in self._spots() if any(_key(h) == _key(f.home) for h in self._homes(s))), None) or \
                next((s for s in self._client_spots() if _key(s.homes[0]) == _key(f.home)), None)  # type: ignore[index]
            return self._settled(f, f.home, spot) if spot else self._ask(f, "I cannot find that figure any more. In which sheet and row is it?", "target")
        everything = self._client_spots(f.file) if f.file else self._spots()
        given = bool(f.row or f.cell or f.column or f.old is not None or f.clues or f.sheets)
        pool, why, unsure = self._narrowed(f, everything)
        if (not pool or unsure and f.clues) and not f.file and self.state["engine"] != "other" and (f.clues or f.old is not None):   # a figure of the client's no sheet shows, or shows under another name
            theirs, other, less = self._narrowed(f, self._client_spots())
            if theirs and (not pool or not less):
                shown_here = {_key(h): s for s in pool for h in self._homes(s)}
                pool, unsure = [shown_here.get(_key(s.homes[0]), s) for s in theirs], less  # type: ignore[index]
            elif not pool:
                why = why if "no percentage" in other else other or why
        if not pool or not given and f.new is None:
            return self._ask(f, f"{why}. In which sheet and row is it?" if why else "Which figure is it? Tell me its sheet and row, or the name beside it.", "target")
        targets: dict[tuple[Any, ...], tuple[dict[str, Any], Spot]] = {}
        for spot in pool:
            for home in self._homes(spot):
                targets.setdefault(_key(home), (home, spot))
        if not targets:
            return self._worked_out(f, pool)
        chosen = list(targets.values())
        if len(chosen) > 1 and f.new is not None:
            for grade in (1, 2):
                alike = [t for t in chosen if _slip(f.new, t[1].value) == grade]
                if alike:
                    chosen = alike if len(alike) == 1 else chosen
                    break
        if len(chosen) == 1:
            home, spot = chosen[0]
            if given and not unsure and not f.unsure:
                return self._settled(f, home, spot)
            f = copy.copy(f)
            f.unsure = False   # the answer settles it
            return self._ask(f, f"Which figure {should}: is it this one?", "target", [f"Yes, {self._say(spot)}", "No, another one"], [{"home": home}, None])
        sheets = list(dict.fromkeys(spot.sheet for _, spot in chosen))
        if len(chosen) > 6 and 1 < len(sheets) <= 12 and all(sheets):
            return self._ask(f, f"On which sheet is {'row ' + str(f.row) if f.row else 'the figure'} that {should}?", "target", sheets, [{"sheets": [s]} for s in sheets])
        if len(chosen) > 6 and f.new is not None and len({(s.sheet, s.row) for _, s in chosen}) == 1:
            chosen = sorted(chosen, key=lambda t: abs(t[1].value - f.new))[:5]       # type: ignore[operator]  # one row: the figures nearest to the one given
        if len(chosen) > 6:
            return self._ask(f, f"More than one figure fits. Which one {should}? Tell me the row or the name beside it.", "target")
        same_row = len({(s.sheet, s.row) for _, s in chosen}) == 1 and all(s.heading for _, s in chosen)
        of = f" of {self._label(chosen[0][1])} ({self._where(chosen[0][1])})" if same_row and self._label(chosen[0][1]) else f" of {self._where(chosen[0][1])}" if same_row else ""
        return self._ask(f, f"Which figure{of} {should}?", "target",
                         [self._say(s, not same_row) if not same_row else f"{s.heading} {shown(s.value)}" for _, s in chosen], [{"home": h} for h, _ in chosen])

    def _worked_out(self, f: Figure, pool: list[Spot]) -> Unclear:
        """A figure the program worked out cannot be typed over; what it rests on can be wrong."""
        spot = next((s for grade in (1, 2) for s in pool if f.new is not None and _slip(f.new, s.value) == grade), pool[0])
        text = f"{self._say(spot)} is worked out by the program from the client's file"
        parts: list[tuple[str, dict[str, Any]]] = []
        for one in filter(None, spot.sources.split.split(spot.src)) if spot.sources else ():
            file, _, rest = one.partition(" › ")
            cell, rows = pack._REF.match(rest), pack._ROWS.match(rest)
            if cell:
                value = num(spot.sources.value(one)[1])
                home = {"kind": "cell", "file": file, "sheet": cell["sheet"], "row": int(cell["row"]), "col": column_index_from_string(cell["column"])}
                if value is not None:
                    parts.append((f"{self._beside(home)} {shown(value)}", home))
            elif rows and (file, rows["sheet"]) in spot.sources.grids and re.fullmatch(r"\d+", rows["rows"]):
                grid, r = spot.sources.grids[(file, rows["sheet"])], int(rows["rows"])
                parts += [(f"{_above(grid, r, c)} {shown(num(v) or 0)}".strip(), {"kind": "cell", "file": file, "sheet": rows["sheet"], "row": r, "col": c})
                          for c, v in enumerate(grid[r - 1], 1) if v not in (None, "") and not isinstance(v, bool) and num(v) is not None]
            elif rows:
                return Unclear(f.words, f"{text}, rows {rows['rows']} of {file}. Which of those rows is wrong, and what should it be?", [], "target", Figure(f.words, file=file))
        parts = [(name, home) for name, home in parts if name]
        if not parts:
            return Unclear(f.words, f"{text}. Which figure of the file is wrong, and what should it be?", [], "target", Figure(f.words))
        return Unclear(f.words, f"{text}. Which of these is wrong?", [name for name, _ in parts[:8]], "target", Figure(f.words), [{"home": home} for _, home in parts[:8]])

    def _beside(self, home: dict[str, Any]) -> str:
        grid = self._grid(home)
        words = " ".join(str(v) for v in (grid[home["row"] - 1] if home["row"] <= len(grid) else []) if isinstance(v, str) and num(v) is None)
        return ", ".join(x for x in (" ".join(words.split())[:60], _above(grid, home["row"], home["col"])) if x)

    def _settled(self, f: Figure, home: dict[str, Any], spot: Spot) -> Fix | Unclear:
        """The cell is known; what is to stand in it, in the client's unit and with the client's sign."""
        raw: Any
        if home["kind"] in ("cell", "own"):
            raw = self._raw(home, spot)
            held = num(raw) or 0.0
        else:
            raw, held = home["old"], float(home["old"])
        name = ", ".join(x for x in (self._label(spot), spot.heading) if x) or self._origin(home)
        known = copy.copy(f)
        known.home = home
        if f.new is None:
            at = self._where(spot)
            return self._ask(known, f"What should {name}{'' if f.row or f.sheets and not f.cell else f' ({at})'} be, instead of {shown(held)}?", "new")
        new, unit = float(f.new), self._unit(home)
        if f.percent:
            new, unit = (new / 100 if 0 < abs(held) <= 1 < abs(new) else new), 1.0
        if unit > 1 and f.scale > 0:
            new /= unit
        elif unit > 1 and not f.scale and abs(new) >= 1000 * max(abs(held), 1) and new != 0:
            small = round(new / unit, 4)
            return self._ask(known, f"{name} is {shown(held)} in a statement in {self._unit_name(unit)}. Should it be {shown(small)}?", "target",
                             [f"Yes, {shown(small)}", f"No, {shown(new)}"], [{"new": small, "scale": -1.0}, {"new": new, "scale": -1.0}])
        if held < 0 < new and not f.signed:
            new = -new
        text = documents.renumbered(raw, held, new) if isinstance(raw, str) and held else None
        put: Any = text if text and _same(num(text), new) else int(new) if new == int(new) and not isinstance(raw, float) else new
        return Fix(f.words, home, spot, held, new, put, f)

    def _raw(self, home: dict[str, Any], spot: Spot) -> Any:
        """What stands in a cell of the client's file, or of this workbook."""
        if home["kind"] == "own":
            return self.book[home["sheet"]].cell(home["row"], home["col"]).value
        grid = self._grid(home)
        return grid[home["row"] - 1][home["col"] - 1] if home["row"] <= len(grid) and home["col"] <= len(grid[home["row"] - 1]) else None

    @staticmethod
    def _unit_name(unit: float) -> str:
        return {1e3: "thousands", 1e5: "lakhs", 1e6: "millions", 1e7: "crores"}.get(unit, f"units of {shown(unit)}")

    # -------------------------------------------------------------------------------- carrying the wishes out

    def carry_out(self, wishes: Sequence[Any]) -> Result:
        """Do what the wishes ask, write the log, save the workbook and read it back."""
        kinds = {Look: "format change", Figure: "figure correction", Check: "missing procedure", Wording: "wording", Setting: "new limit", Change: "change of the table"}
        self.result.kinds = list(dict.fromkeys(kinds[type(w)] for w in wishes if type(w) in kinds))
        before = copy.deepcopy(self.state)
        signed = [] if any(isinstance(w, Wording) and w.what == "reviewed" for w in wishes) else unsigned(self.book, self.state)
        if changes := [w for w in wishes if isinstance(w, Change)]:
            self._changes(changes)
        self._figures([w for w in wishes if isinstance(w, Figure) and not w.text])
        self._settings([w for w in wishes if isinstance(w, Setting)])
        self._checks([w for w in wishes if isinstance(w, Check)])
        for wish in wishes:
            if isinstance(wish, Figure) and wish.text:
                self._words(wish)
            elif isinstance(wish, Look):
                self._look(wish)
            elif isinstance(wish, Wording):
                self._wording(wish)
            elif isinstance(wish, Unclear):
                self._wonder(wish)
        if self.lines and signed:                        # what was signed is no longer what stands here
            self._line(self.lines[-1][3], "Sign-off taken back, to be reviewed again", "Sign-off block", "; ".join(signed), None)
            self.result.said.append(f"**Back for review:** {'; '.join(signed)} is taken out, because the workbook has changed since. It has to be reviewed again.")
        if self.lines:
            self._write_log()
            self.book.active = 0 if self.book.worksheets[0].sheet_state == "visible" else next(n for n, ws in enumerate(self.book.worksheets) if ws.sheet_state == "visible")
            self.book.save(self.path)
            self.result.changed = True
            self.state["before"] = before
            self.state["before"].pop("before", None)
            self.state["last"] = next(line[3] for line in self.lines)
            self.result.open += self._read_back()
        return self.result

    def _changes(self, wishes: list[Change]) -> None:
        """Only a workbook made from a plan can be put together in another way (genesis/amend.py)."""
        self.result.open += [f"“{w.part or w.words}”: the tables of this workbook were made by a ready-made check and cannot be put together in another way" for w in wishes]

    def _words(self, wish: Figure) -> None:
        """Words the user gives for one cell ("remarks of SBI: letter received")."""
        hits = []
        for ws in self.book:
            if ws.title == pack.LOG or wish.sheets and ws.title not in wish.sheets:
                continue
            for top, left, right, last in (t[:4] for t in looks.roles(ws)["tables"]):
                column = next((c for c in range(left, right + 1) if str(ws.cell(top, c).value or "").strip().casefold() == wish.heading.strip().casefold()), None)
                for r in range(top + 1, last + 1) if column else ():
                    label = " ".join(str(v) for c in range(left, right + 1) if c != column and isinstance(v := ws.cell(r, c).value, str) and not v.startswith("="))
                    if (wish.row in (None, r)) and {c.rstrip("s") for c in wish.clues} <= {w.rstrip("s") for w in re.findall(r"[^\W_]+", label.casefold())}:
                        hits.append((ws, r, column, label))
        if len(hits) != 1:
            self._wonder(self._ask(wish, f"Where should “{wish.text}” stand? Tell me the sheet, the row and the column.", "target"))
            return
        ws, r, column, label = hits[0]
        cell = ws.cell(r, column)
        old, cell.value = cell.value, wish.text
        cell.data_type = "s"
        kept = {"type": "put", "sheets": [ws.title], "label": label, "heading": wish.heading, "text": wish.text}
        self.state["looks"] = [o for o in self.state["looks"] if not (o["type"] == "put" and (o["sheets"], o["label"], o["heading"]) == (kept["sheets"], label, wish.heading))] + [kept]
        name = f"{_cut(label, 50)}, {wish.heading}"
        self._line(wish.words, f"Text put in: {name}", f"{ws.title}, {get_column_letter(column)}{r}", _shown_value(old), wish.text)
        self.result.said.append(f"**{name}** ({ws.title}, row {r}): “{wish.text}”.")
        self.expected.append((name, lambda book: str(book[ws.title].cell(r, column).value) == wish.text))

    def _put_words(self, ws: Any, one: dict[str, Any]) -> None:
        """Words the user gave for a cell, on a sheet that was written again."""
        for top, left, right, last in (t[:4] for t in looks.roles(ws)["tables"]):
            column = next((c for c in range(left, right + 1) if str(ws.cell(top, c).value or "").strip() == one["heading"]), None)
            for r in range(top + 1, last + 1) if column else ():
                if " ".join(str(v) for c in range(left, right + 1) if c != column and isinstance(v := ws.cell(r, c).value, str) and not v.startswith("=")) == one["label"]:
                    ws.cell(r, column).value = one["text"]

    def _wonder(self, question: Unclear) -> None:
        if self.result.question is None:
            self.result.question = question
        else:
            self.result.rest.append(question.held if question.held is not None else question)

    def _line(self, words: str, what: str, where: str, old: Any = None, new: Any = None) -> None:
        why, proof = self.ground
        self.lines.append([None, self.by or None, f"{self.now:%d/%m/%Y %H:%M}", words, why or grounds.NO_REASON, proof or None, what, where, old, new])

    def _borne_out(self, fixes: list[Fix]) -> list[Fix]:
        """The corrections that may be made. A figure of the client gives way only to a reason and the evidence for it (SA 230): the others
        stay as they are, and what is missing is asked once for all of them."""
        bare: list[Figure] = []
        sure = []
        for fix in fixes:
            shown_by = self._shown_by(fix)
            if self._users_own(fix) or fix.wish.why and shown_by:
                sure.append(fix)
                continue
            name = ", ".join(x for x in (self._label(fix.spot), fix.spot.heading) if x) or self._origin(fix.home)
            self.result.open.append(f"{name}{f' ({self._where(fix.spot)})' if fix.spot.sheet else ''}: it stays at {shown(fix.old)}. {shown(fix.new)} is not put in yet, because a figure of the client is changed only with a reason and the evidence for it")
            wish = replace(fix.wish, home=dict(fix.home))
            if wish.proof and not shown_by:
                self.result.open.append(f"{wish.proof_file}: the figure was taken from it and {shown(fix.new)} does not stand in it, so it is no evidence for the change")
                wish.proof = wish.proof_file = ""
            bare.append(wish)
        if bare:
            self._wonder(self._ask(bare[0], grounds.question(bare[0].why, bool(bare[0].proof)), "grounds"))
            self.result.rest += bare[1:]
        return sure

    def _shown_by(self, fix: Fix) -> bool:
        """Whether something is named that could show the figure. The file the wrong figure was taken from shows it only when it stands there too."""
        wish = fix.wish
        if wish.proof and wish.proof_file and wish.proof_file == fix.home.get("file") and not any(_same(s.value, fix.new) for s in self._client_spots(wish.proof_file)):
            return grounds.beside(wish.proof, wish.proof_file, self.known)
        return bool(wish.proof)

    def _users_own(self, fix: Fix) -> bool:
        """A cell that is empty, or that the user filled in: no figure of the client stands there."""
        return fix.spot.empty

    def _because(self, wish: Any) -> None:
        self.ground = (wish.why, grounds.evidence(wish.proof, wish.proof_file))

    def _figures(self, wishes: list[Figure]) -> None:
        fixes: list[Fix] = []
        for wish in wishes:
            try:
                found = self._resolve(wish)
            except NotPossible as problem:
                self.result.open.append(f"the correction “{wish.words}”: {problem}")
                continue
            if isinstance(found, Unclear):
                self._wonder(found)
            elif _same(found.old, found.new) and (found.old < 0) == (found.new < 0):
                self.result.said.append(f"{self._say(found.spot)}: it already shows that figure, so nothing was changed.")
            else:
                fixes.append(found)
        fixes = self._borne_out(fixes)
        ground = self.ground
        try:
            self._put_in(fixes)
        finally:
            self.ground = ground

    def _put_in(self, fixes: list[Fix]) -> None:
        for fix in [f for f in fixes if f.home["kind"] == "own"]:
            self._because(fix.wish)
            self._own(fix)
        fixes = [f for f in fixes if f.home["kind"] != "own"]
        if not fixes:
            return
        state = copy.deepcopy(self.state)
        for fix in fixes:
            home = {k: v for k, v in fix.home.items() if k not in ("kind", "old")}
            earlier = next((c for c in state["corrected"] if all(c.get(k) == v for k, v in home.items()) and ("place" not in home or _same(float(c["new"]), fix.old))), None)
            if earlier is not None:
                earlier["new"] = fix.raw if fix.home["kind"] == "cell" else fix.new
            elif fix.home["kind"] == "cell":
                state["corrected"].append({**home, "new": fix.raw, "was": fix.old})
            else:
                state["corrected"].append({**home, "old": fix.old, "new": fix.new, "was": fix.old})
        self.log("Running the checks again with the corrected figure…")
        try:
            before, after = self.standing, self._run(state)
        except NotPossible as problem:
            self.result.open.append(f"the corrected figure: {problem}")
            return
        self.state = state
        changed = self._take_over(before, after)
        for fix in fixes:
            spot = fix.spot
            now = [s for s in self._spots() if s.sheet == spot.sheet and s.column == spot.column and any(_key(h) == _key(fix.home) for h in self._homes(s))] if spot.sheet else []
            name, was = ", ".join(x for x in (self._label(spot), spot.heading) if x), spot.row
            if now:   # a matter more or less above the table moves its rows
                spot.row = min((s.row for s in now), key=lambda r: abs(r - was))
            moved = f" (row {was} before)" if spot.row != was else ""
            self._because(fix.wish)
            self._line(fix.words, f"Figure corrected: {name}", f"{self._where(spot)} (from {self._origin(fix.home)})" if spot.sheet else self._origin(fix.home), fix.old, fix.new)
            self.result.said.append(f"**Corrected:** {name}, {self._where(spot)}{moved}: {shown(fix.old)} → **{shown(fix.new)}**. The client's file {fix.home['file']} is unchanged and still shows {self._client_says(fix)}.")
        self._effects(before, after, changed, fixes)
        self._notes(after)

    def _client_says(self, fix: Fix) -> str:
        home = {k: v for k, v in fix.home.items() if k not in ("kind", "old")}
        first = next((c for c in self.state["corrected"] if all(c.get(k) == v for k, v in home.items())), None)
        return shown(float(first["was"])) if first else shown(fix.old)

    def _own(self, fix: Fix) -> None:
        """A workbook the program's checks did not make: the figure is changed where it stands, with the totals of its column."""
        ws, home = self.book[fix.home["sheet"]], fix.home
        where = f"{home['sheet']}, {get_column_letter(home['col'])}{home['row']}"
        name = ", ".join(x for x in (self._label(fix.spot), fix.spot.heading) if x) or where
        followed = []
        table = next((t for t in looks.roles(ws)["tables"] if t[0] < home["row"] <= t[3]), None)
        running, start = 0.0, home["row"]
        for r in range((table[0] if table else home["row"] - 1) + 1, (table[3] if table else home["row"]) + 1):
            value = ws.cell(r, home["col"]).value
            if not _figure(value):
                continue
            if r > home["row"] and _same(running, float(value)) and looks._TOTAL.search(str(ws.cell(r, table[1]).value or "") if table else ""):
                followed.append((r, float(value)))
            else:
                running += float(value)
        ws.cell(home["row"], home["col"]).value = fix.raw
        self._comment(ws.cell(home["row"], home["col"]), f"Corrected on {self.now:%d/%m/%Y}. It showed {shown(fix.old)} before.")
        self._line(fix.words, f"Figure corrected: {name}", where, fix.old, fix.new)
        self._expect(f"{name} {shown(fix.new)}", home["sheet"], start, home["col"], fix.new)
        for r, old in followed:
            new = old + fix.new - fix.old
            ws.cell(r, home["col"]).value = new
            self._line(fix.words, f"Total worked out again: {ws.cell(r, table[1]).value if table else ''}", f"{home['sheet']}, {get_column_letter(home['col'])}{r}", old, new)
            self._expect(f"the total in row {r}", home["sheet"], r, home["col"], new)
        said = f" The total in row {followed[0][0]} followed: {shown(followed[0][1])} → {shown(followed[0][1] + fix.new - fix.old)}." if followed else ""
        self.result.said.append(f"**Corrected:** {name}, {where}: {shown(fix.old)} → **{shown(fix.new)}**.{said}")
        formulas = any(isinstance(c.value, str) and c.value.startswith("=") for sheet in self.book for row in sheet.iter_rows() for c in row)
        self.result.open.append("a new run of the checks: this workbook was not made by the program's own checks, so any other figure or remark that rests on the corrected one has to be looked at by you"
                                + (" (formulas in it follow by themselves in Excel)" if formulas else ""))

    # -------------------------------------------------------------------------------- the workbook after new results

    def _take_over(self, before: Standing, after: Standing, index: bool = False) -> list[str]:
        """Write the sheets whose results differ again, in their place, and the index with them (always when ``index``). Returns the checks that changed."""
        changed = [k for k in after.groups if k not in before.groups or _printed(before.groups[k]) != _printed(after.groups[k])]
        gone = [k for k in before.groups if k not in after.groups]
        for old, new in self.state["renamed"].items():
            self.book[new].title = old
        for key in gone:
            if sheet_of(key) in self.book.sheetnames:
                self.book.remove(self.book[sheet_of(key)])
        written: list[str] = []
        if PROCEDURES in changed and after.main is not None:
            from .wp import Book
            b = Book()
            b.book = self.book
            if PROCEDURES in self.book.sheetnames:
                self.book.remove(self.book[PROCEDURES])
            after.main.placed.clear()
            write_procedures(b, after.groups[PROCEDURES], after.main.data, after.main.placed)
            written.append(PROCEDURES)
        review = after.review
        if review is not None and (index or changed or gone or before.review is None or [str(g) for g in before.review.gaps] != [str(g) for g in review.gaps] or str(before.review.limits) != str(review.limits) or before.review.period != review.period):
            written += pack.write_sheets(self.book, review, [k for k in changed if k in review.groups], lambda: self.missing(review))
        elif after.extra is not None:
            written += pack.write_sheets(self.book, after.extra, [k for k in changed if k in after.extra.groups], None)
        for old, new in self.state["renamed"].items():
            self.book[old].title = new
            looks.relink(self.book, old, new)
        self._standing, self._all = after, None
        self.result.again += [sheet_of(k) for k in changed]
        if review is not None:
            self.result.open += [f"check of the workbook: {f}" for f in review.faults]
        self._replay([self._now_called(s) for s in written])
        return changed

    def _replay(self, sheets: list[str]) -> None:
        """The changes of the look and of names asked for earlier, made again on sheets that were rewritten."""
        for name in sheets:
            ws = self.book[name]
            self._names(ws)
            found = looks.roles(ws)
            for one in self.state["looks"]:
                if one["type"] == "text":
                    self._replace(ws, one["old"], one["new"])
                elif one["type"] == "put":
                    if name in one["sheets"]:
                        self._put_words(ws, one)
                elif not one["sheets"] or name in one["sheets"]:
                    look = Look(**{k: v for k, v in one.items() if k != "type"})
                    if look.at and look.part in ("row", "cell"):
                        continue   # the row may hold something else now
                    looks.apply(ws, look, found)

    def _effects(self, before: Standing, after: Standing, changed: list[str], fixes: Sequence[Fix] = ()) -> None:
        """Log every figure that came out differently and every matter that is new or gone, and say it in the chat."""
        homes = {_key(f.home) for f in fixes}
        at = after.places()
        words = fixes[0].words if fixes else self.lines[-1][3] if self.lines else ""
        said, listed = [], 0
        for key in changed:
            old, new = before.groups.get(key, []), after.groups[key]
            cells = matters = 0
            told: list[str] = []
            earlier = {p.title: p for p in old}
            for n, p in enumerate(new):
                was = earlier.get(p.title) or (old[n] if n < len(old) and len(old) == len(new) else None)
                if was is None:
                    continue
                for rows_before, rows_after, columns in ((was.rows, p.rows, p.columns), (was.exceptions, p.exceptions, pack.EXCEPTION_COLUMNS)):
                    for a, b in _pairs(rows_before, rows_after):
                        sheet, row = at.get(id(b), (sheet_of(key), 0))
                        for c, value in enumerate(b):
                            held = a[c] if c < len(a) else None
                            if (_figure(held) or _figure(value)) and _same_or_empty(held, value) or not _figure(held) and not _figure(value) and str(held or "") == str(value or ""):
                                continue
                            heading = columns[c] if c < len(columns) else ""
                            if c == 0 or any(_figure(value) and _same(f.new, num(value)) and _figure(held) and _same(f.old, num(held)) and any(_key(h) in homes for h in self._homes_at(after, b, c, heading)) for f in fixes):
                                continue   # the corrected figure itself, already in the log
                            cells += 1
                            if listed < _MOST:
                                listed += 1
                                self._line(words, f"{'Worked out again' if _figure(held) or _figure(value) else 'Changed'}: {_first(b)}, {heading}", f"{self._now_called(sheet)}, row {row}", _shown_value(held), _shown_value(value))
                fresh_ones, lost_ones, reworded = _matters(was.findings, p.findings)
                matters += len(fresh_ones) + len(lost_ones)
                for text in fresh_ones:
                    self._line(words, "New matter to follow up", self._now_called(sheet_of(key)), None, text)
                    told.append(f"new matter: {full_review._short(text)}")
                for text in lost_ones:
                    self._line(words, "No longer a matter to follow up", self._now_called(sheet_of(key)), text, None)
                    told.append(f"no longer a matter: {full_review._short(text)}")
                for a, b in reworded:
                    self._line(words, "Matter with new figures", self._now_called(sheet_of(key)), a, b)
                    told.append(f"now reads: {full_review._short(b)}")
            if key in before.groups:
                count = f"{cells} figure{'s' if cells != 1 else ''} worked out again" if cells else "the same result apart from the corrected figure" if not told else ""
                said.append(f"- {self._now_called(sheet_of(key))}: " + "; ".join(x for x in (count, *told[:4], f"and {len(told) - 4} more" if len(told) > 4 else "") if x))
        if listed >= _MOST:
            self._line(words, f"More figures were worked out again than the {_MOST} listed here", ", ".join(self._now_called(sheet_of(k)) for k in changed))
        same = len([k for k in after.groups if k not in changed])
        if not fixes:
            return
        if said:
            rest = f"\nThe other {same} check{'s' if same != 1 else ''} came out as before." if same else ""
            self.result.said.append("**Checks run again.** These changed:\n" + "\n".join(said) + rest)
        else:
            self.result.said.append(f"**Checks run again:** all {len(after.groups)} came out as before, because none of them rests on this figure.")

    def _homes_at(self, standing: Standing, values: Any, column: int, heading: str) -> list[dict[str, Any]]:
        outcome = next(iter(standing.each()))
        if standing.extra is not None and any(held[1] is values for held in standing.extra.placed.values()):
            outcome = standing.extra
        return self._homes(Spot("", 0, column + 1, heading, "", float(values[column]), src=getattr(values, "src", ""), values=values, sources=pack.Sources(outcome)))

    def _notes(self, after: Standing) -> None:
        """A note on every cell that shows a corrected figure, with what the client's file says."""
        corrected = {(c["file"], c.get("sheet"), c.get("row"), c.get("col")): c for c in self.state["corrected"] if "place" not in c}
        named = {(c["file"], c["place"]): c for c in self.state["corrected"] if "place" in c}
        rows = {c["row"] for c in corrected.values()}
        for spot in self._spots():
            if named or any(int(n) in rows for n in re.findall(r"\d+", spot.src.rsplit("›", 1)[-1])) or ";" in spot.src or " to " in spot.src:
                for home in self._homes(spot):
                    one = corrected.get((home["file"], home.get("sheet"), home.get("row"), home.get("col"))) or named.get((home["file"], home.get("place")))
                    if one is None or not _same(spot.value, num(one["new"])):
                        continue
                    cell = self.book[spot.sheet].cell(spot.row, spot.column)
                    self._comment(cell, f"Corrected on {self.now:%d/%m/%Y} at your request. The client's file shows {shown(float(one['was']))} ({self._origin(home)}).")
                    self._expect(f"{self._say(spot)}", spot.sheet, spot.row, spot.column, spot.value)

    @staticmethod
    def _comment(cell: Any, text: str) -> None:
        cell.comment = Comment(text, "GenesisAI", width=320, height=80)

    def _expect(self, name: str, sheet: str, row: int, column: int, value: float) -> None:
        self.expected.append((name, lambda book: _same(num(book[sheet].cell(row, column).value), value)))

    # -------------------------------------------------------------------------------- limits and checks

    def _settings(self, wishes: list[Setting]) -> None:
        for wish in wishes:
            state = copy.deepcopy(self.state)
            state["also"].append(wish.said or wish.words)
            try:
                before, after = self.standing, self._run(state)
            except NotPossible as problem:
                self.result.open.append(f"“{wish.words}”: {problem}")
                continue
            if before.review is None or after.review is None:
                self.result.open.append(f"“{wish.words}”: this workbook holds no comparison that uses a limit")
                continue
            self.state = state
            old, new = str(before.review.limits), str(after.review.limits)
            self._line(wish.words, "Audit sample made anew" if wish.what == "sample" else "Large change means", SHEET["sample"] if wish.what == "sample" else pack.INDEX,
                       None if wish.what == "sample" else old, wish.said if wish.what == "sample" else new)
            changed = self._take_over(before, after)
            self._effects(before, after, changed)
            self._notes(after)
            if wish.what == "sample":
                rows = sum(len(p.rows) for p in after.groups.get("sample", []))
                self.result.said.append(f"**The audit sample was drawn again:** {rows} entries, on the sheet {self._now_called(SHEET['sample'])}." if "sample" in changed else "The audit sample came out the same, because the listing holds no more entries to pick.")
            else:
                self.result.said.append(f"**A large change now means {new}** (before: {old}). Changes against last year are flagged above {new.removeprefix('more than ')}.")
                self.result.said += ["\n".join(full_review.matters_of(after.review, key, 5)).strip() or f"{SHEET[key]}: nothing is above these limits." for key in ("analytical",) if key in after.groups]
                if "analytical" not in after.groups:
                    self.result.said.append("There is no comparison with last year in this workbook, so no result changed.")

    def _checks(self, wishes: list[Check]) -> None:
        wanted = [(w, k) for w in wishes for k in w.keys]
        for wish in [w for w in wishes if not w.keys]:
            name = _titled(wish.name)
            what = name if re.search(r"\b(?:check|test|review|procedure)\b", name, re.I) else f"{name} check"
            self._left_open(wish.words, what, f"the program has no check for {name}, so it was not done")
        if not wanted:
            if wishes and self.state["engine"] == "review":
                self._refresh()
            return
        try:
            before = self.standing
            lacking = [(w, k) for w, k in wanted if k not in before.groups or self.attached]
            for wish, key in wanted:
                if key in before.groups and not self.attached:
                    self._already(before, key)
            if not lacking:
                return
            state = copy.deepcopy(self.state)
            state["extra"] = list(dict.fromkeys([*state["extra"], *(k for _, k in lacking)]))
            state["evidence"] += self.attached
            self.log("Performing the check that was left out…")
            after = self._run(state)
        except NotPossible as problem:
            self.result.open.append(f"the check: {problem}")
            return
        needs = {key: text for key, _, _, text in CATALOGUE}
        added = [k for _, k in lacking if k in after.groups and (k not in before.groups or _printed(before.groups[k]) != _printed(after.groups[k]))]
        for key in dict.fromkeys(k for _, k in lacking if k in after.groups and k not in added):
            self._already(after, key)
        lacking = [(w, k) for w, k in lacking if k in added or k not in after.groups]
        if not added:   # the new file did not help, so it stays out
            state["evidence"] = list(self.state["evidence"])
        for wish, key in lacking:
            if key in added:
                found = after.groups[key]
                matters = sum(pack.is_matter(f) for p in found for f in p.findings)
                self._line(wish.words, f"Check {'made again with the new file' if key in before.groups else 'added'}: {SHEET[key]}", self._now_called(SHEET[key]), None, f"Done, {matters} matter{'s' if matters != 1 else ''} to follow up")
            else:
                self._left_open(wish.words, SHEET[key], f"it needs {needs[key]}, and none is among the files; attach it and ask again")
        state["extra"] = [k for k in state["extra"] if k in after.groups]
        state["open"] = [o for o in self.state["open"] if o["what"] not in {SHEET[k] for k in added}]
        self.state = state
        if self.state["open"] and after.review is not None:
            after = self._run(self.state)
        changed = self._take_over(before, after)
        self._effects(before, after, [k for k in changed if k not in added and k in before.groups])
        for key in [k for k in changed if k not in added and k not in before.groups]:
            self._line(lacking[0][0].words, f"Check added with the new file: {SHEET[key]}", self._now_called(SHEET[key]), None, "Done")
        self._notes(after)
        for key in dict.fromkeys(added):
            outcome = after.review or after.extra
            told = "\n".join(full_review.matters_of(outcome, key, 5)).strip() if outcome is not None else ""
            self.result.said.append(f"**Check {'made again with the new file' if key in before.groups else 'added'}: {SHEET[key]}** ({_lower(full_review.WHAT[key])}), on a sheet of its own." + (f"\n{told}" if told else " Nothing wrong was found."))
            self.result.open += [str(g) for g in (outcome.open if outcome is not None else []) if g.what.split(",")[0] == SHEET[key]]
            self._expect_sheet(self._now_called(SHEET[key]))

    def _expect_sheet(self, name: str, hidden: bool = False) -> None:
        self.expected.append((f"the sheet {name}", lambda book: name in book.sheetnames and (book[name].sheet_state != "visible") == hidden))

    def _already(self, standing: Standing, key: str) -> None:
        review = standing.review or standing.extra
        told = "\n".join(full_review.matters_of(review, key, 5)).strip() if review is not None else ""
        self.result.said.append(f"**{SHEET[key]}** is already in the workbook, on the sheet {self._now_called(SHEET[key])}." + (f" It found:\n{told}" if told else " It found nothing wrong."))
        self.result.open += [str(g) for g in (review.open if review is not None else []) if g.what.split(",")[0] == SHEET[key]]

    def _left_open(self, words: str, what: str, why: str) -> None:
        """Asked for and not done: said in the reply, in the log, and in the workbook under what is still open."""
        if what not in {o["what"] for o in self.state["open"]}:
            self.state["open"].append({"what": what, "why": why})
        self._line(words, f"Asked for, not done: {what}", pack.NOT_DONE if self.state["engine"] == "review" else "", None, why[:1].upper() + why[1:])
        self.result.open.append(f"{what}: {why}")

    def _refresh(self) -> None:
        """The index and the list of what was not done, after something was added to that list."""
        try:
            before, after = self.standing, self._run(self.state)
        except NotPossible:
            return   # the reply and the log say it all the same
        self._take_over(before, after, index=True)

    # -------------------------------------------------------------------------------- look and names

    def _look(self, look: Look) -> None:
        names = [n for n in look.sheets if n in self.book.sheetnames]
        what = looks.what(look)
        if look.do == "rename":
            old, new = names[0], looks.sheet_name(str(look.value), [n for n in self.book.sheetnames if n != names[0]])
            self.book[old].title = new
            looks.relink(self.book, old, new)
            first = next((a for a, b in self.state["renamed"].items() if b == old), old)
            self.state["renamed"] = {**{a: b for a, b in self.state["renamed"].items() if a != first}, **({first: new} if first != new else {})}
            for one in self.state["looks"]:
                one["sheets"] = [new if s == old else s for s in one.get("sheets", [])]
            self._all = None
            self._line(look.words, "Sheet renamed", new, old, new)
            self.result.said.append(f"**Renamed:** the sheet {old} is now called {new}.")
            self._expect_sheet(new)
            return
        if look.do == "hide" and look.part == "sheet":
            for name in names:
                ws = self.book[name]
                if look.value and sum(w.sheet_state == "visible" for w in self.book) < 2:
                    self.result.open.append(f"hiding {name}: a workbook needs one sheet that can be seen")
                    continue
                old = "shown" if ws.sheet_state == "visible" else "hidden"
                ws.sheet_state = "hidden" if look.value else "visible"
                self._line(look.words, what, name, old, "hidden" if look.value else "shown")
                self.result.said.append(f"**{'Hidden' if look.value else 'Shown again'}:** the sheet {name}." + (" It is hidden rather than deleted, so no work is lost." if look.value else ""))
                self._expect_sheet(name, hidden=bool(look.value))
            return
        if look.do == "add column" and not names:
            names = [ws.title for ws in self.book if ws.title not in (pack.INDEX, pack.NOT_DONE, pack.LOG)]
        if look.part in ("row", "cell") and not names:
            names = [ws.title for ws in self.book if ws.title not in (pack.INDEX, pack.NOT_DONE, pack.LOG)]
            if len(names) > 1:
                self._wonder(Unclear(look.words, f"On which sheet is {look.part} {look.at}?", names[:12], "target", look, [{"sheets": [n]} for n in names[:12]]))
                return
        done, old = [], ""
        for ws in self.book:
            if (names and ws.title not in names) or ws.sheet_state != "visible" and not names:
                continue
            count, was = looks.apply(ws, look, looks.roles(ws))
            if count:
                done.append((ws.title, count))
                old = old or was
                self._watch(ws, look)
        if not done:
            self.result.open.append(f"“{look.words}”: there is nothing like that in {'the sheet ' + names[0] if len(names) == 1 else 'the workbook'}")
            return
        kept = {"type": "look", **asdict(look)}
        self.state["looks"] = [o for o in self.state["looks"] if not (o["type"] == "look" and (o["part"], o["do"], o["at"], o["sheets"]) == (look.part, look.do, look.at, look.sheets) and o["value"] not in ("bigger", "smaller", "wider", "narrower"))]
        self.state["looks"].append(kept)
        where = "All sheets" if not look.sheets and len(done) > 1 else ", ".join(n for n, _ in done)
        new = looks.value(look)
        self._line(look.words, what, where, old or None, new)
        about = f" It has the heading “{new}” and is empty, for you to fill in." if look.do == "add column" else " Hidden rather than deleted, so no work is lost." if look.do == "hide" and look.value else ""
        self.result.said.append(f"**{what}** {'' if look.do in ('hide', 'add column') else '→ ' + new + ' '}on {'all ' + str(len(done)) + ' sheets' if len(done) > 1 else 'the sheet ' + done[0][0]}.{about}".replace("** on", "** on"))

    def _watch(self, ws: Any, look: Look) -> None:
        """Remember how one changed cell looks now, to compare it with the saved file."""
        found = looks.roles(ws)
        if look.do in ("fill", "colour", "bold", "italic", "underline", "size", "font", "wrap", "align", "borders", "number") and look.part != "tab":
            for (sheet, at, do), (what, _) in list(self.painted.items()):        # a wider wish has just gone over the cells of an earlier one
                if sheet is ws and do == look.do:
                    self.painted[(ws, at, do)] = (what, _look_of(ws[at], do))
            cell = next((c for c in looks._cells(ws, look, found) if c.__class__.__name__ != "MergedCell"), None)
            if cell is not None:
                self.painted[(ws, cell.coordinate, look.do)] = (looks.what(look), _look_of(cell, look.do))   # a later wish for the same thing takes its place

    def _wording(self, wish: Wording) -> None:
        if wish.what == "text":
            count = sum(self._replace(ws, wish.old, wish.new) for ws in self.book if ws.title != pack.LOG)
            if not count:
                self.result.open.append(f"“{wish.old}”: it does not stand anywhere in the workbook, so nothing was replaced")
                return
            self.state["looks"].append({"type": "text", "old": wish.old, "new": wish.new, "sheets": []})
            self._line(wish.words, f"Wording changed in {count} cell{'s' if count != 1 else ''}", "Wherever it stood", wish.old, wish.new)
            self.result.said.append(f"**Wording changed** in {count} cell{'s' if count != 1 else ''}: “{wish.old}” → “{wish.new}”.")
            return
        label = {"client": "Client's name", "period": "Period", "prepared": "Prepared by", "reviewed": "Reviewed by"}[wish.what]
        if wish.what in ("prepared", "reviewed"):
            names = self.state["names"]
            others = [names.get("prepared", ""), self.user] if wish.what == "reviewed" else [names.get("reviewed", "")]
            if any(x and " ".join(x.casefold().split()) == " ".join(wish.new.casefold().split()) for x in others):
                self.result.open.append(f"{label} {wish.new}: nobody reviews a workpaper they prepared, so the reviewer has to be somebody else")
                return
        if wish.what == "period" and self.state["engine"] == "review":
            state = copy.deepcopy(self.state)
            state["also"].append(f"The period is {wish.new}")
            state["names"]["period"] = wish.new
            try:
                before, after = self.standing, self._run(state)
                old, self.state = before.review.period if before.review else "", state
                self._line(wish.words, label, pack.INDEX, old or None, wish.new)
                changed = self._take_over(before, after)
                self._effects(before, after, changed)
                for ws in self.book:
                    self._names(ws)
                self.result.said.append(f"**{label}:** {old or 'not named before'} → {wish.new}. The checks were run again with it; {'these changed: ' + ', '.join(self._now_called(sheet_of(k)) for k in changed) if changed else 'none of the results changed'}.")
            except NotPossible as problem:
                self.result.open.append(f"the period: {problem}")
            return
        if self.state["engine"] == "review" and wish.what == "client":
            try:
                old = (self.standing.review.client if self.standing.review else "") or ""
            except NotPossible:
                old = ""
            old = self.state["names"].get("client", old)
        else:
            old = self.state["names"].get(wish.what, "")
        self.state["names"][wish.what] = wish.new
        if self._standing is not None and self._standing.review is not None and wish.what == "client":
            self._standing.review.client = wish.new
        done = sum(self._names(ws, old) for ws in self.book if ws.title != pack.LOG)
        if not done:
            self.state["names"].pop(wish.what)
            self.result.open.append(f"{label}: the workbook has no place for it that I can recognise")
            return
        self._line(wish.words, label, pack.INDEX if pack.INDEX in self.book.sheetnames else "All sheets", old or None, wish.new)
        self.result.said.append(f"**{label}:** {old + ' → ' if old else ''}{wish.new}." + (" This writes the name only: the review counts once they sign it off under their own account." if wish.what == "reviewed" else ""))

    def _names(self, ws: Any, old: str = "") -> int:
        """Put the names the user gave where they belong on a sheet. ``old``: the client's name until now."""
        names, done = self.state["names"], 0
        renamed = {b: a for a, b in self.state["renamed"].items()}
        own = renamed.get(ws.title, ws.title)
        for row in ws.iter_rows(max_row=min(ws.max_row, 400)):
            for cell in row:
                text = cell.value
                if not isinstance(text, str):
                    continue
                for what, roles in (("prepared", "prepared by"), ("reviewed", "reviewed by")):
                    if what in names and text.strip(" :").casefold() == roles:
                        below = ws.cell(cell.row + 1, cell.column)
                        target = below if below.value in (None, "") or str(below.value).startswith("Name:") else ws.cell(cell.row, cell.column + 1)
                        target.value = f"Name: {names[what]}"
                        done += 1
                if "client" in names and cell.column <= 2 and cell.row <= 12:
                    if own == pack.INDEX and ws.cell(cell.row, 1).value == "Client" and cell.column == 2:
                        cell.value, done = names["client"], done + 1
                    elif old and old in text and names["client"] not in text:
                        cell.value, done = text.replace(old, names["client"]), done + 1
                    elif own in SHEET.values() and cell.row == 2 and cell.column == 1 and names["client"] not in text and not old:
                        cell.value, done = f"{names['client']} · {text}" if text != "Client files" else names["client"], done + 1
                if "period" in names and own == pack.INDEX and cell.column == 2 and ws.cell(cell.row, 1).value == "Period":
                    cell.value, done = names["period"], done + 1
        return done

    @staticmethod
    def _replace(ws: Any, old: str, new: str) -> int:
        done = 0
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and not cell.value.startswith("=") and old.casefold() in cell.value.casefold():
                    cell.value = re.sub(re.escape(old), lambda _: new, cell.value, flags=re.I)
                    done += 1
        return done

    # -------------------------------------------------------------------------------- the log, and reading the file back

    def _write_log(self) -> None:
        for old, new in self.state["renamed"].items():
            self.book[new].title = old
        pack.write_log(self.book, self.lines)
        for old, new in self.state["renamed"].items():
            self.book[old].title = new
            looks.relink(self.book, old, new)
        ws = self.book[self._now_called(pack.LOG)]
        found = looks.roles(ws)
        for one in self.state["looks"]:
            if one["type"] == "look" and not one["sheets"] and one["part"] not in ("row", "cell") and one["do"] not in ("add column", "hide", "rename"):
                looks.apply(ws, Look(**{k: v for k, v in one.items() if k != "type"}), found)
        count, name = len(self.lines), self._now_called(pack.LOG)
        self.expected.append(("the revision log", lambda book: name in book.sheetnames and len(pack.read_log(book, name)) >= count))

    def _read_back(self) -> list[str]:
        """What the saved workbook does not show although it should."""
        book = load_workbook(self.path)
        out = []
        painted = [(f"{what} on {ws.title}", lambda book, ws=ws, at=at, do=do, now=now: _look_of(book[ws.title][at], do) == now) for (ws, at, do), (what, now) in self.painted.items()]
        for name, holds in [*self.expected, *painted]:
            try:
                fine = holds(book)
            except (KeyError, ValueError):
                fine = False
            if not fine:
                out.append(f"{name}: the saved workbook does not show it")
        return list(dict.fromkeys(out))


def unsigned(book: Any, state: dict[str, Any]) -> list[str]:
    """Take the names and dates out of every sign-off of the workbook but the preparer's; returns what stood there."""
    state["names"].pop("reviewed", None)
    gone: list[str] = []
    for ws in book:
        if ws.title == state["renamed"].get(pack.LOG, pack.LOG):
            continue
        for row in ws.iter_rows(max_row=min(ws.max_row, 400)):
            for cell in row:
                for name, date in ((ws.cell(cell.row + 1, cell.column), ws.cell(cell.row + 2, cell.column)), (ws.cell(cell.row, cell.column + 1), None)):
                    if not isinstance(cell.value, str) or not isinstance(name.value, str) or not name.value.startswith("Name:") or cell.value.startswith(("Name:", "Date:")) or "prepared" in cell.value.casefold():
                        continue
                    dated = date is not None and isinstance(date.value, str) and date.value.startswith("Date:")
                    if name.value[5:].strip() or dated and date.value[5:].strip():   # type: ignore[union-attr]
                        gone.append(f"{cell.value.strip(' :')} {name.value[5:].strip()}".strip())
                        name.value = "Name:"
                        if dated:
                            date.value = "Date:"                    # type: ignore[union-attr]
    return list(dict.fromkeys(gone))


def undo(path: Path, earlier: Path, state: dict[str, Any], words: str, now: dt.datetime | None = None, by: str = "", why: str = "") -> tuple[dict[str, Any], str]:
    """Put the version before the last change back at ``path``; the log keeps every line and says so. Returns the state that goes with it and
    what was undone. A sign-off that version had is not given back: nobody has signed what stands there now."""
    now = now or dt.datetime.now()
    name = state["renamed"].get(pack.LOG, pack.LOG)
    lines = pack.read_log(load_workbook(path), name)
    shutil.copyfile(earlier, path)
    book = load_workbook(path)
    back = copy.deepcopy(state["before"])
    held = back["renamed"].get(pack.LOG, pack.LOG)
    new = lines[len(pack.read_log(book, held)):]
    for old, called in back["renamed"].items():
        book[called].title = old
    unsigned(book, back)
    pack.write_log(book, [*new, [None, by or None, f"{now:%d/%m/%Y %H:%M}", words, why or grounds.NO_REASON, None, f"Undone: “{state.get('last', 'the last change')}”", "Whole workbook, as it was before", None, None]])
    for old, called in back["renamed"].items():
        book[old].title = called
        looks.relink(book, old, called)
    ws = book[held]
    found = looks.roles(ws)
    for one in back["looks"]:
        if one["type"] == "look" and not one["sheets"] and one["part"] not in ("row", "cell") and one["do"] not in ("add column", "hide", "rename"):
            looks.apply(ws, Look(**{k: v for k, v in one.items() if k != "type"}), found)
    book.save(path)
    undone = str(state.get("last", "the last change"))
    back["before"] = {k: v for k, v in state.items() if k != "before"}
    back["last"] = words
    return back, undone


# ------------------------------------------------------------------------------------------ comparing two results

def _pairs(before: Sequence[Any], after: Sequence[Any]) -> Iterator[tuple[Any, Any]]:
    """Rows of two results that are about the same thing, by their first cell and how often it came before."""
    def named(rows: Sequence[Any]) -> dict[tuple[str, int], Any]:
        out: dict[tuple[str, int], Any] = {}
        seen: dict[str, int] = {}
        for row in rows:
            first = " | ".join(str(v) for v in row[:2] if isinstance(v, str)) or str(row[0] if row else "")
            seen[first] = seen.get(first, 0) + 1
            out[(first, seen[first])] = row
        return out
    old = named(before)
    for key, row in named(after).items():
        if key in old:
            yield old[key], row


def _same_or_empty(a: Any, b: Any) -> bool:
    if _figure(a) and _figure(b):
        return abs(float(a) - float(b)) <= 0.00005
    return (a in (None, "") or a != a) and (b in (None, "") or b != b)


def _shown_value(value: Any) -> Any:
    return (float(value) if isinstance(value, float) else int(value)) if _figure(value) else None if value is None or isinstance(value, float) else str(value)


def _cut(text: str, most: int = 70) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + " …"


def _first(row: Any) -> str:
    """What a row of a result is about: its first words, with the next ones where the first only name the file or a date."""
    held = [" ".join(v.split()) for v in row if isinstance(v, str) and v.strip()]
    if len(held) > 1 and held[0] in ("Term", "Check", "Covenant", "Event of default", "On default"):   # the kind of line on the sheet of a loan agreement
        held = held[1:]
    if len(held) > 1 and (re.search(r"\.\w{3,4}\b", held[0]) or re.fullmatch(r"[\d/. -]+", held[0])):
        held[0] = f"{held[1]} ({held[0]})" if len(held[0]) > 12 else f"{held[0]} {held[1]}"
    return _cut(held[0]) if held else str(row[0] if row else "")


def _matters(before: Sequence[Any], after: Sequence[Any]) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """(matters that are new, matters that are gone, matters that only show other figures)."""
    old, new = [str(f) for f in before if pack.is_matter(f)], [str(f) for f in after if pack.is_matter(f)]
    lost, fresh_ones = [t for t in old if t not in new], [t for t in new if t not in old]
    reworded = []
    for shape in (lambda t: re.sub(r"[\d.,]+", "#", t), lambda t: re.sub(r"[\d.,]+", "#", t.split(": ")[0])):   # the same words with other figures; the same matter on more or fewer rows
        for text in list(lost):
            twins = [t for t in fresh_ones if shape(t) == shape(text)]
            if len(twins) == 1 and sum(shape(t) == shape(text) for t in lost) == 1:
                reworded.append((text, twins[0]))
                lost.remove(text)
                fresh_ones.remove(twins[0])
    return fresh_ones, lost, reworded


def _look_of(cell: Any, do: str) -> Any:
    font, place = cell.font, cell.alignment
    return {"fill": looks._filled(cell), "colour": looks._ink(cell), "bold": bool(font.b), "italic": bool(font.i), "underline": font.u, "size": float(font.sz or 11), "font": font.name,
            "wrap": bool(place.wrap_text), "align": place.horizontal, "borders": looks.boxed(cell), "number": cell.number_format}[do]


def _lower(text: str) -> str:
    """A sentence put inside another one: "The total" -> "the total", but "PF and ESI" as it is."""
    return text if text[1:2].isupper() else text[:1].lower() + text[1:]


_CAPITALS = frozenset("tds tcs gst itc pf esi epf caro msme rcm hsn gstr nsdl epfo sa ind as ifrs roc kyc pan tan emi fd csr eps ebitda".split())


def _titled(name: str) -> str:
    """"tds" -> "TDS", "related party" -> "Related party"."""
    words = [w.upper() if w in _CAPITALS else w for w in name.split()]
    text = " ".join(words) or "that"
    return text[:1].upper() + text[1:]
