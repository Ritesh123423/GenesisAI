"""A full review of whatever the client sent, without a model.

"Analyse these financial statements and client data and prepare the audit workpapers" names no single check, so every check
there is gets its turn: each file is recognised for what it is, every procedure that fits it is performed, and all results go
into one workbook (see pack.py). What applied to a file and could not be done is written down with the reason, and the reply is
finished only when that list is empty. What does not apply is listed too, so nobody has to guess whether it was forgotten.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import tempfile
import zipfile
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from . import analytical, asked, documents, pack
from .maker import Outcome
from .pack import is_matter
from .procedures import Absent, Procedure, _date, _date_columns, _is_amounts, _is_credit, _is_debit, _money, _name, _seen_in, _traced, run_all
from .readers import Inputs, Statement, Table, num

# Every procedure there is, in the order of the workbook: (key, sheet, what it does, what it needs)
CATALOGUE = (
    ("analytical", "Analytical review", "Each line of the balance sheet and the profit and loss account against last year, with large changes flagged", "a balance sheet or a profit and loss account"),
    ("casting", "Statement totals", "Totals of the financial statements added up again", "financial statements"),
    ("ratios", "Ratios", "Seven ratios for both years", "a balance sheet and a profit and loss account"),
    ("notes", "Notes tracing", "Each line of the statements traced to the note it cites", "financial statements with their notes"),
    ("trial balance", "Trial balance", "Debits against credits, and accounts on the wrong side", "a trial balance"),
    ("ledger", "Ledger review", "Opening, entries and closing; the running balance; cut-off; entries without narration or entered twice", "a ledger, bank book or bank statement"),
    ("bank", "Bank reconciliation", "Books matched with the bank statement entry by entry, and the difference explained", "a bank statement and the ledger or bank book of that account"),
    ("payments", "Bills paid twice", "The same bill paid more than once", "a list of payments"),
    ("cash", "Cash payments", "Cash paid to one person in a day over the limit of section 40A(3)", "a ledger or cash book with cash payments"),
    ("tds", "TDS", "Tax deducted from each party against the rate and limit of sections 194A, 194C, 194H, 194I, 194J (directors under 194J(1)(ba)) and 194Q", "a list of payments or expenses, or a ledger, with the party, the amount and the TDS deducted"),
    ("payroll", "Payroll", "PF, ESI, professional tax and net pay worked out again", "a salary register"),
    ("depreciation", "Depreciation", "The year's depreciation worked out again", "a fixed asset register"),
    ("gst", "GST credit", "Input tax credit available and not available; tax against the rate", "a GSTR-2B or a purchase register with tax columns"),
    ("gst_2b", "GSTR-2B and purchases", "Purchase register matched with GSTR-2B invoice by invoice", "a GSTR-2B and a purchase register"),
    ("gst_returns", "GSTR-1 and 3B", "GSTR-1 against GSTR-3B month by month", "a GSTR-1 and a GSTR-3B summary"),
    ("suppliers", "Suppliers and payments", "Purchases against payments, supplier by supplier", "a bank reconciliation with a purchase register or a vendor list"),
    ("schedule", "Balances over time", "Prepaid, deferred and similar balances worked out again by days", "a listing with start and end dates"),
    ("leases", "Leases", "Right-of-use asset and lease liability (Ind AS 116)", "a lease register with start date, rent, rate and payment timing"),
    ("listing", "Listing review", "Total, negative balances, age bands and the largest items of a listing", "a listing of balances"),
    ("reconciliation", "Matching of listings", "Two listings of the same documents matched with each other", "two listings that share a reference"),
    ("agreement", "Balances across files", "The same balance in two files compared", "a ledger and the listing behind it"),
    ("invoice", "Invoices", "Supplier, number, date, tax and total of an invoice worked out again", "an invoice"),
    ("loan", "Loan agreement", "Terms, covenants, events of default, arithmetic and contradictions", "a loan agreement"),
    ("clauses", "Agreement clauses", "Every clause with its amounts and dates", "an agreement"),
    ("consistency", "Arithmetic checks", "Column arithmetic, total lines, numbering, duplicates and negative amounts", "a table"),
    ("unusual", "Unusual entries", "Very large, round, negative and weekend entries, and first digits", "a listing of dated entries"),
    ("sample", "Audit sample", "Entries picked by amount for vouching", "a listing of dated entries"),
    ("control", "Control totals", "Rows read and the total of each amount column", "a table"),
)
SHEET = {key: sheet for key, sheet, _, _ in CATALOGUE}
WHAT = {key: what for key, _, what, _ in CATALOGUE}

# What a file of each kind is expected to go through. When none of these came out, something applied and was not done.
_EXPECTED = {
    "salary register": ("payroll",), "fixed asset register": ("depreciation",), "trial balance": ("trial balance",), "GSTR-2B": ("gst", "gst_2b"),
    "bank statement": ("ledger", "bank"), "general ledger": ("ledger",), "bank or cash book": ("ledger", "bank"), "invoice": ("invoice",),
    "loan agreement": ("loan",), "agreement": ("clauses",), "lease register": ("leases",), "GST return": ("gst_returns",),
}
_FROM_RESULT = {"payroll": "salary register", "depreciation": "fixed asset register", "trial balance": "trial balance", "invoice": "invoice", "loan": "loan agreement",
                "clauses": "agreement", "leases": "lease register", "gst_returns": "GST return"}
_BY_COLUMNS = (  # what a table is when its name does not say: words that must all be among its headings
    ("salary register", (r"\bbasic\b|\bgross\b", r"\bnet\b.*\bpay\b|take\s*-?\s*home|\bp\.?f\b|\besi\b", r"\bemp|\bname\b")),
    ("fixed asset register", (r"\bcost\b|gross\s+block", r"useful\s+life|depreciation|\bwdv\b|residual", r"asset|description|particular")),
    ("GSTR-2B", (r"\bgstin\b", r"itc\s+avail|place\s+of\s+supply", r"taxable")),
    ("lease register", (r"\brent\b|lease\s+payment", r"\bibr\b|borrowing\s+rate|discount\s+rate|lease\s+(?:start|term)",)),
    ("purchase register", (r"\bgstin\b|supplier|vendor", r"\b(?:invoice|bill|inv)\b", r"taxable|\b[csi]gst\b|amount|value")),
    ("trial balance", (r"\bdebits?\b|\bdr\b", r"\bcredits?\b|\bcr\b", r"particular|account|ledger|\bhead\b")),
)
PIECES = {"pf": "PF", "esi": "ESI", "prof_tax": "Professional tax", "net_pay": "Net pay"}


@dataclass
class Gap:
    """Something that was not done. ``applies``: the files call for it, so the review is not finished without it."""
    what: str
    file: str
    why: str
    applies: bool = True

    def __str__(self) -> str:
        return f"{self.what} ({self.file}): {self.why}" if self.file and self.file not in self.why and self.file not in self.what else f"{self.what}: {self.why}"


@dataclass
class Part:
    """One sheet, page or document of the client's, and what became of it."""
    file: str
    name: str = ""
    kind: str = ""
    item: Any = None
    done: list[str] = field(default_factory=list)     # keys of CATALOGUE

    @property
    def called(self) -> str:
        return f"{self.file} › {self.name}" if self.name and self.name != Path(self.file).stem else self.file


@dataclass
class Review(Outcome):
    parts: list[Part] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)
    groups: dict[str, list[Procedure]] = field(default_factory=dict)   # key of CATALOGUE -> results
    limits: Any = None
    asked_for: str = ""
    client: str = ""
    period: str = ""
    copies: dict[str, str] = field(default_factory=dict)               # a file sent twice -> the one that was tested
    files: list[str] = field(default_factory=list)                     # every file that was looked at

    @property
    def open(self) -> list[Gap]:
        return [g for g in self.gaps if g.applies]

    @property
    def matters(self) -> int:
        return sum(is_matter(f) for p in self.procedures for f in p.findings)


# ------------------------------------------------------------------------------------------ reading

_FORMULA_ONLY = re.compile(rb"<c\b(?![^>]*\bt=\"str\")[^>]*>\s*<f\b[^>]*(?:/>|>[^<]*</f>)\s*(?:<v\s*/>|<v>\s*</v>)?\s*</c>")


def _uncalculated(path: Path) -> int:
    """Formulas saved without their result (a file written by a program and never opened in Excel): their cells read as empty."""
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        return 0
    with zipfile.ZipFile(path) as book:
        return sum(len(_FORMULA_ONLY.findall(book.read(n))) for n in book.namelist() if re.match(r"xl/worksheets/[^/]+\.xml$", n))


def _figures(grid: Iterable[Any]) -> int:
    return sum(any(num(v) is not None and not isinstance(v, bool) for v in row) for row in grid)


def _unique(name: str, taken: set[str]) -> str:
    name = re.sub(r"[›\r\n\t]+", " ", name).strip() or "file"
    stem, suffix, n, out = Path(name).stem, Path(name).suffix, 2, name
    while out.casefold() in taken:
        out, n = f"{stem} ({n}){suffix}", n + 1
    taken.add(out.casefold())
    return out


def _payload_key(payload: dict[str, Any]) -> str:
    body = [[s.get("text") for s in payload.get("sections") or []], [[t.get("headers"), [[c.get("raw_value") for c in r.get("cells") or []] for r in t.get("rows") or []]] for t in payload.get("tables") or []]]
    return hashlib.sha256(json.dumps(body, default=str, ensure_ascii=False).encode()).hexdigest()


class _Reader:
    """The client's files among the inputs under the names the client gave them; what cannot be read becomes a gap."""

    def __init__(self, review: Review, data: Inputs) -> None:
        self.review, self.data, self.taken = review, data, set[str]()
        self.seen: dict[str, str] = {}
        self.papers: list[tuple[str, dict[str, Any]]] = []       # documents that are not spreadsheets
        self.doubtful: dict[str, list[str]] = {}

    def _copy_of(self, key: str, name: str) -> bool:
        if key in self.seen:
            self.review.copies[name] = self.seen[key]
            return True
        self.seen[key] = name
        return False

    def spreadsheet(self, path: Path, called: str) -> None:
        name = _unique(called, self.taken)
        self.review.files.append(name)
        try:
            if self._copy_of(hashlib.sha256(path.read_bytes()).hexdigest(), name):
                return
            before = len(self.data.statements) + len(self.data.tables) + len(self.data.unread)
            self.data.read(path, name)
            if len(self.data.statements) + len(self.data.tables) + len(self.data.unread) == before:
                self.review.gaps.append(Gap("Reading the file", name, "it has no visible sheet"))
            empty = _uncalculated(path)
        except Exception as problem:
            self.review.gaps.append(Gap("Reading the file", name, f"it could not be opened ({_plainly(problem)})"))
            self.review.parts.append(Part(name, kind="could not be read"))
            return
        if empty:
            self.review.gaps.append(Gap("Cells with formulas", name, f"{empty} formula(s) were saved without a result, so those cells read as empty. Open the file in Excel, save it and attach it again"))
        for _, sheet, rows in [h for h in self.data.hidden if h[0] == name and h[2] >= 3]:
            self.review.gaps.append(Gap("Hidden sheet", f"{name} › {sheet}", f"it holds {rows} rows with figures and was not tested, because it is hidden. Unhide it to have it tested"))

    def document(self, paper: dict[str, Any]) -> None:
        name, payload = _unique(paper["name"], self.taken), paper.get("payload") or {}
        self.review.files.append(name)
        if not payload.get("sections") and not payload.get("tables"):
            self.review.gaps.append(Gap("Reading the file", name, str(paper.get("problem") or "no text could be read in it").rstrip(".")))
            self.review.parts.append(Part(name, kind="could not be read"))
            return
        if self._copy_of(_payload_key(payload), name):
            return
        payload = documents.put_right(name, payload, self.data.corrected)
        self.review.gaps += [Gap("Reading the whole file", name, why) for why in documents.not_read(payload)]
        self.papers.append((name, {**payload, "_type": str((payload.get("metadata") or {}).get("document_type") or paper.get("type") or "")}))


def _plainly(problem: Exception) -> str:
    text = f"{type(problem).__name__}: {problem}"
    return "it is protected with a password or damaged" if re.search(r"BadZip|not a zip|encrypt|password", text, re.I) else text[:160]


# ------------------------------------------------------------------------------------------ what each file is

def _kind_named(text: str) -> str:
    from audit_agent.agent.task_router import document_kinds
    found = [k for k in document_kinds(re.sub(r"[_\-.]+", " ", text)) if k != "agreement" or not re.search(r"\bloan\b", text, re.I)]
    return found[0] if len(found) == 1 else ""


def classify(part: Part, data: Inputs) -> str:
    """What a sheet or table is: by its own title and name, then the file's name, then its columns."""
    item = part.item
    if isinstance(item, Statement):
        from audit_agent.genesis import fs_intel
        return {"balance_sheet": "balance sheet", "profit_and_loss": "profit and loss account", "cash_flow": "cash flow statement",
                "changes_in_equity": "statement of changes in equity", "notes": "notes to the accounts"}.get(fs_intel.statement_kind(item), "statement with two periods")
    headings = " | ".join(str(c) for c in item.columns)
    if re.search(r"\blease\b", f"{part.file} {part.name}", re.I) and re.search(_BY_COLUMNS[3][1][0], headings, re.I):
        return "lease register"
    by_columns = next((kind for kind, words in _BY_COLUMNS if all(re.search(w, headings, re.I) for w in words)), "")
    first = item.records[0]["_row"] if item.records else 1
    title = " ".join(str(v) for row in (data.sheets.get((item.source, item.name)) or [])[:max(first - 2, 0)][:6] for v in row if isinstance(v, str))
    stem = Path(part.file).stem
    for words in (part.name, title, stem):
        named = _kind_named(words)
        if named and named not in ("financial statements", "invoice", "agreement", "loan agreement"):  # a table can list invoices, it is not one
            same_columns = named == "GSTR-2B" and by_columns == "purchase register" and words is not stem  # the sheet itself says which of the two it is
            if named in ("salary register", "fixed asset register", "GSTR-2B") and by_columns and by_columns != named and not same_columns:
                return by_columns  # "March payroll bank transfer" with other columns: the columns decide
            return "general ledger" if named == "bank or cash book" and _many_accounts(item) else named
    if re.search(r"\b(?:vendor|supplier)s?\s+(?:master|list)\b", f"{part.file} {part.name} {title}", re.I):
        return "vendor list"
    if by_columns in ("purchase register", "") and re.search(r"\b(?:payments?|disbursements?|paid)\b", f"{part.file} {part.name} {title}".replace("_", " "), re.I) and not re.search(r"\btaxable\b|\b[csi]gst\b", headings, re.I):
        return "list of payments"
    return by_columns or "listing"


_NEEDED = {  # the columns a check cannot do without, in an auditor's words
    "fixed asset register": (("cost", r"\bcost\b|gross\s+(?:block|value)"), ("date put to use", r"\bdate\b|put\s*to\s*use|purchased?\s+on|capitali[sz]ed\s+on"),
                             ("the year's depreciation", r"\bdep(?:reciation|n|r)?\b")),
    "salary register": (("basic pay", r"\bbasic\b"), ("PF, ESI or professional tax", r"\bp\.?f\b|\bepf\b|provident|\besic?\b|prof\w*\.?\s*tax|\bp\.?\s?tax\b"), ("net pay", r"\bnet\b|take\s*-?\s*home")),
    "trial balance": (("debit", r"\bdebits?\b|\bdr\b|closing|balance"), ("credit", r"\bcredits?\b|\bcr\b|closing|balance")),
    "GSTR-2B": (("taxable value", r"taxable"), ("IGST, CGST or SGST", r"[cisu]t?gst|(?:integrated|central|state)\s*(?:/ut\s*)?tax")),
    "bank statement": (("date", r"\bdate\b|\bdt\b"), ("withdrawals and deposits", r"withdraw|deposit|debit|credit|\bdr\b|\bcr\b|amount")),
    "general ledger": (("date", r"\bdate\b|\bdt\b"), ("debit and credit", r"debit|credit|\bdr\b|\bcr\b|amount")),
    "bank or cash book": (("date", r"\bdate\b|\bdt\b"), ("receipts and payments", r"receipt|payment|debit|credit|\bdr\b|\bcr\b|amount")),
}


def _what_it_lacks(part: Part) -> str:
    """Why the check a file calls for could not be made on it: the columns it does not have, by name."""
    article = "an" if part.kind[0] in "aeiou" else "a"
    headings = [str(c) for c in getattr(part.item, "columns", [])]
    lacking = [name for name, words in _NEEDED.get(part.kind, ()) if headings and not any(re.search(words, h, re.I) for h in headings)]
    if lacking:
        return f"it is {article} {part.kind} without a column for {asked_and(lacking)}, which this check needs"
    return f"it looks like {article} {part.kind}, but the columns this check needs could not be recognised"


def _many_accounts(t: Table) -> bool:
    from audit_agent.tools import bank_books
    return bool(bank_books.account_column([{k: v for k, v in r.items() if k != "_row"} for r in t.records]))


# ------------------------------------------------------------------------------------------ procedures on the statements

def _narrowed(data: Inputs, statements: list[Statement], tables: list[Table] | None = None) -> Inputs:
    """The same inputs with only these statements, and the other sheets of their files (the notes)."""
    part = copy.copy(data)
    files = {fs.source for fs in statements}
    part.statements, part.tables = statements, [t for t in data.tables if t.source in files] if tables is None else tables
    part.sheets = {k: v for k, v in data.sheets.items() if k[0] in files}
    return part


def _sets(faces: list[tuple[Statement, str]]) -> tuple[list[list[Statement]], list[str]]:
    """The statements that belong together (one balance sheet with one profit and loss account), and what could not be paired."""
    def scope(fs: Statement) -> str:
        return "consolidated" if re.search(r"consol", f"{fs.name} {fs.caption} {fs.source}", re.I) else "own"
    groups: list[list[Statement]] = []
    single: list[tuple[Statement, str]] = []
    unsure: list[str] = []
    for key in dict.fromkeys((fs.source, scope(fs)) for fs, _ in faces):
        own = [(fs, kind) for fs, kind in faces if (fs.source, scope(fs)) == key]
        kinds = [kind for _, kind in own]
        if len(own) == 2 and len(set(kinds)) == 2:
            groups.append([fs for fs, _ in own])
        elif len(own) == 1:
            single += own
        else:
            unsure.append(key[0])
            groups += [[fs] for fs, _ in own]
    sheets, accounts = [fs for fs, k in single if k == "balance_sheet"], [fs for fs, k in single if k == "profit_and_loss"]
    if len(sheets) == len(accounts) == 1:
        groups.append(sheets + accounts)
    else:
        if sheets and accounts:
            unsure += [fs.source for fs, _ in single]
        groups += [[fs] for fs, _ in single]
    return groups, list(dict.fromkeys(unsure))


def _statements(review: Review, data: Inputs, doubtful: dict[str, list[str]]) -> list[tuple[str, Procedure]]:
    from audit_agent.genesis import fs_intel
    out: list[tuple[str, Procedure]] = []
    faces = analytical.comparable(data)
    for p in analytical.analytical_review(_narrowed(data, data.statements), review.limits, [x for lines in doubtful.values() for x in lines]):
        out.append(("analytical", p))
    groups, unsure = _sets(faces)
    ratios = [f"ratio:{name}" for name in asked.RATIOS]
    main = {id(fs) for g in groups for fs in g}
    others = [[fs] for fs in data.statements if id(fs) not in main]
    for group in groups + others:
        part = _narrowed(data, group)
        lines = [x for source in {fs.source for fs in group} for x in doubtful.get(source, []) if any(x.startswith(f"{fs.name.split(' (')[0]}:") for fs in group)]
        # an older statement of one year only has no second column to hold a ratio or a comparison against
        wanted = ["totals"] + (ratios if id(group[0]) in main else [])
        for p in documents.statement_checks(part, wanted, lines):
            p.table = group[0]
            if p.kind == "casting":
                p.title = "Totals added up again: " + ", ".join(dict.fromkeys(f"{fs.source} › {fs.name.strip()}" for fs in group))
            else:
                p.title = "Ratios: " + " and ".join(dict.fromkeys(f"{fs.source} › {fs.name.strip()}" for fs in group))
            if p.kind == "ratios" and len(group) == 1 and group[0].source not in unsure:
                lacking = "a profit and loss account" if fs_intel.statement_kind(group[0]) == "balance_sheet" else "a balance sheet"
                p.unable = {k: Absent(f"it needs {lacking} as well, and none is among the files") for k in p.unable}
            elif p.kind == "ratios" and len(group) == 1:
                p.unable = {k: "there is more than one balance sheet or profit and loss account, and which belong together could not be told" for k in p.unable}
            out.append((p.kind, p))
        if id(group[0]) in main:
            notes = _notes(part, group)
            if notes:
                out.append(("notes", notes))
            elif any(line.note for fs in group for line in fs.lines):
                review.gaps.append(Gap(SHEET["notes"], ", ".join(dict.fromkeys(fs.source for fs in group)), "the statements cite notes, but no notes to the accounts are among the files", applies=False))
    return out


def _notes(part: Inputs, group: list[Statement]) -> Procedure | None:
    """Each line of the face with a note number, traced to the figure in that note."""
    from audit_agent.genesis import fs_intel
    primary = [(fs, fs_intel.statement_kind(fs)) for fs in group]
    faces = {(fs.name, fl.label, fl.section): (fs, fl) for fs, kind in primary for fl in fs_intel.face(fs, kind)}
    entries = [e for e in fs_intel.note_map(part, primary) if e["note"]]
    if not any(e["note_sheets"] or e["supported_at"] for e in entries):
        return None
    rows, findings, missing = [], [], []
    for e in entries:
        fs, line = faces[(e["statement"], e["line"], e["section"])]
        found = next((x for x in e["supported_at"] if x["period"] in (fs.current, "current", None)), None)
        differs = next((x for x in e["discrepancies"] if x["period"] in (fs.current, "current")), None)
        said = {"traced": "Agrees with the note", "note_not_found": "Note not among the files", "nil": "Nil"}.get(e["status"], "Not found in the note")
        shown = found["found"] if found else differs["found"] if differs else None
        rows.append(_traced([e["line"], e["note"], line.current, shown, said], line.ref_current, (found or differs or {}).get("where", "")))
        if differs and not found:
            findings.append(f"{e['line']}: {_money(line.current or 0)} on the face, {_money(differs['found'])} in note {e['note']} (difference {_money((line.current or 0) - differs['found'])}).")
        elif e["status"] in ("not_traced", "note_not_found") and line.current:
            missing.append(f"{e['line']} (note {e['note']})")
    if missing:
        findings.append(f"{len(missing)} line(s) could not be traced to a note: " + "; ".join(missing[:15]) + ("; …" if len(missing) > 15 else "") + ".")
    where = " and ".join(dict.fromkeys(f"{fs.source} › {fs.name.strip()}" for fs in group))
    return Procedure("notes", f"Lines traced to the notes: {where}", group[0].name, ["Line", "Note", "On the statement", "In the note", "Result"], rows, findings, {}, [3, 4], table=group[0],
                     agent="Notes agent", clear=f"All {len(rows)} lines with a note agree with it.", basis="Current year's figure of each line looked up in the note it cites.")


# ------------------------------------------------------------------------------------------ bank

def _records(t: Table) -> list[dict[str, Any]]:
    return [{**{k: v for k, v in r.items() if k != "_row"}, "__source_row__": r["_row"]} for r in t.records]


def _layout_of(t: Table, paths: dict[str, Path], data: Inputs) -> list[dict[str, Any]]:
    """A listing's entries as the bank reconciliation reads them (its own reader knows amounts with a Dr/Cr mark); the plain table otherwise."""
    from audit_agent.tools import bank_books
    path = paths.get(t.source)
    if path is not None:
        try:
            if path.suffix.lower() in (".xlsx", ".xlsm"):
                read = bank_books.read_any_layout(path, grids=[(t.name, data.sheets[(t.source, t.name)])])
            else:
                read = bank_books.read_any_layout(path, None, partial(data.put_right, t.source, t.name))
        except Exception:
            read = None
        if read and read.get("records"):
            return read["records"]
    return _records(t)


def _bank(review: Review, data: Inputs, parts: list[Part], paths: dict[str, Path]) -> tuple[list[tuple[str, Procedure]], list[tuple[Any, Any]]]:
    """Every bank statement matched with the books of its account. Returns the results and the pairs they cover."""
    from audit_agent.tools import bank_books
    from audit_agent.tools.analyzer import multi_pass_reconcile
    held = []
    for part in parts:
        if not isinstance(part.item, Table) or part.kind not in ("bank statement", "general ledger", "bank or cash book", "listing"):
            continue
        records = _layout_of(part.item, paths, data)
        top = " ".join(str(v) for row in (data.sheets.get((part.file, part.name)) or [])[:8] for v in row if v not in (None, ""))
        side = {"bank statement": "bank_statement", "general ledger": "book"}.get(part.kind) or bank_books.role_of(f"{part.file} {part.name}", records) or bank_books.side_named(top)
        if part.kind == "listing" and not (side and bank_books.fields_look_usable(records)):
            continue
        if part.kind == "bank or cash book" and re.search(r"\b(?:petty\s+)?cash\b", f"{part.file} {part.name} {top[:200]}", re.I) and not re.search(r"\bbank\b", f"{part.file} {part.name} {top[:200]}", re.I):
            continue  # a cash book has no bank statement
        held.append((part, records, side, top))
    statements = [x for x in held if x[2] == "bank_statement"]
    books = [x for x in held if x[2] == "book"]
    out: list[tuple[str, Procedure]] = []
    pairs: list[tuple[Any, Any]] = []
    for part, records, _, top in statements:
        tried: list[tuple[int, Any, list[dict[str, Any]], Any, list[str]]] = []
        about = f"{part.file} {top}"
        bank = bank_books.prepare(records, "bank_statement")
        for other, entries, _, _ in books:
            limited, account, choices = bank_books.bank_account_only(entries, about)
            if choices:
                tried.append((-1, other, [], account, choices))
                continue
            prepared = bank_books.prepare(limited, "book")
            shared = bank_books.shared_reference(prepared, bank)
            common = 0
            if shared:
                def key(v: Any) -> str:
                    return re.sub(r"[^a-z0-9]", "", re.sub(r"\.0$", "", str(v)).casefold())
                common = len({key(r[shared[0]]) for r in prepared if r.get(shared[0]) not in (None, "")} & {key(r[shared[1]]) for r in bank if r.get(shared[1]) not in (None, "")})
            tried.append((common, other, prepared, account, []))
        tried.sort(key=lambda x: -x[0])
        if not tried:
            review.gaps.append(Gap(SHEET["bank"], part.called, "no ledger or bank book of this account is among the files", applies=False))
            continue
        common, other, prepared, account, choices = tried[0]
        if choices:
            review.gaps.append(Gap(SHEET["bank"], part.called, f"{other.called} holds several accounts and which is this bank account could not be told ({'; '.join(choices[:6])})"))
            continue
        if not common and len(books) > 1:
            review.gaps.append(Gap(SHEET["bank"], part.called, "no book among the files shares a reference with this statement, so which one belongs to it could not be told"))
            continue
        if not bank_books.fields_look_usable(prepared) or not bank_books.fields_look_usable(bank):
            review.gaps.append(Gap(SHEET["bank"], part.called, "a date and an amount could not both be recognised in the two files"))
            continue
        shared = bank_books.shared_reference(prepared, bank)
        result = multi_pass_reconcile(prepared, bank, left_ref_field=shared[0] if shared else None, right_ref_field=shared[1] if shared else None)
        if result.get("error"):
            review.gaps.append(Gap(SHEET["bank"], part.called, str(result["error"])[:200]))
            continue
        p = _bank_result(review, result, prepared, bank, other, part, account)
        out.append(("bank", p))
        pairs.append((other.item, part.item))
        out += [("suppliers", x) for x in _suppliers(review, result, prepared, bank, other, part, parts)]
    return out, pairs


def _bank_result(review: Review, result: dict[str, Any], book: list[dict[str, Any]], bank: list[dict[str, Any]], books: Part, statement: Part, account: str) -> Procedure:
    from audit_agent.tools import bank_books
    used = result.get("columns_used") or {}
    left_out = [(books, r) for r in bank_books.undated(book, used.get("left") or {})] + [(statement, r) for r in bank_books.undated(bank, used.get("right") or {})]
    items = bank_books.open_items(result)
    proof = bank_books.proof(result, items)
    whole = {"book": _seen_in(books.item, [{"_row": r["__source_row__"]} for r in book]), "bank": _seen_in(statement.item)}

    def at(item: dict[str, Any]) -> list[str]:
        return [f"{p.file} › {p.item.name}, row {item[k]}" for p, k in ((books, "book_row"), (statement, "bank_row")) if item.get(k)]
    word = "Balance" if proof["balances"] else "Net movement"
    rows = [_traced([f"{word} per books" + (f" ({account})" if account else ""), proof["book"]], whole["book"])]
    if proof["opening_difference"]:
        rows.append(_traced(["Opening balances already differ by", proof["opening_difference"]], whole["book"], whole["bank"]))
    findings, singles = [], []
    for key, group in items.items():
        if not group:
            continue
        rows.append(_traced([bank_books.HEADINGS[key], None]))
        for i in group:
            both = f" ({_money(i['book'])} in the books, {_money(i['bank'])} at the bank)" if key == "amounts" else ""
            rows.append(_traced([f"  {i['text']}{both}", i["effect"]], *at(i)))
        total = sum(i["amount"] for i in group)
        findings.append(f"{bank_books.HEADINGS[key]}: {len(group)}, " + ("differing by " if key == "amounts" else "together ") + f"{_money(total)}: " + "; ".join(
            i["text"] + (f" {_money(i['book'])} in the books, {_money(i['bank'])} at the bank" if key == "amounts" else f" {_money(i['amount'])}") for i in group[:6]) + ("; …" if len(group) > 6 else "") + ".")
    grouped = result.get("grouped_matches") or []
    if grouped and abs(proof["explained"] - proof["opening_difference"] - sum(i["effect"] for g in items.values() for i in g)) >= 0.01:
        rows.append(_traced(["Differences inside grouped matches", round(proof["explained"] - proof["opening_difference"] - sum(i["effect"] for g in items.values() for i in g), 2)], *whole.values()))
    rows += [_traced([f"{word} per bank worked out", round(proof["book"] + proof["explained"], 2)], *whole.values()), _traced([f"{word} per bank as shown", proof["bank"]], whole["bank"]),
             _traced(["Unexplained difference", proof["unexplained"]], *whole.values())]
    called = f"{books.called} and {statement.called}"
    if abs(proof["unexplained"]) >= 0.01:
        findings.insert(0, f"{_money(proof['unexplained'])} of the difference between the books and the bank is not explained by the items that do not match.")
        review.gaps.append(Gap(SHEET["bank"], called, f"{_money(proof['unexplained'])} of the difference is not explained by the open items"))
    if left_out:
        review.gaps.append(Gap(SHEET["bank"], called, f"{len(left_out)} row(s) with an amount but no readable date were not compared"))
        singles += [_traced(["No readable date, so not compared", bank_books._show(r, used.get("left" if p is books else "right") or {}), None, None, None], f"{p.file} › {p.item.name}, row {r.get('__source_row__')}") for p, r in left_out]
    s = result.get("summary") or {}
    later = len(result.get("date_mismatches") or [])
    matched = sum(int(s.get(k) or 0) for k in ("matched_by_reference", "matched_by_date_and_amount", "matched_by_amount_only", "grouped_date_total_matches"))
    broken = int(s.get("bank_balance_failures") or 0)
    if broken:
        findings.append(f"The running balance of the bank statement does not follow from its entries on {broken} row(s).")
    maybe = max(0, int(s.get("review_candidate_pairs") or 0) - later - len(items["amounts"]))
    return Procedure("bank", f"{books.called} with {statement.called}", books.name, ["Particulars", "Amount"], rows, findings, {"unexplained": proof["unexplained"]}, [2],
                     covers=("bank_reconciliation", "unmatched"), agent="Bank reconciliation agent", exceptions=singles, table=(books.item, statement.item),
                     answer=f"{matched} entries match" + (f", {later} of them on different dates" if later else "") + (f"; {maybe} pair(s) look alike and need a look" if maybe else "") + ".",
                     clear="Every entry is on both sides.", basis="Matched on the reference, then on date and amount. An amount adds to or takes from the balance per books to reach the balance per bank.")


def _suppliers(review: Review, result: dict[str, Any], book: list[dict[str, Any]], bank: list[dict[str, Any]], books: Part, statement: Part, parts: list[Part]) -> list[Procedure]:
    from audit_agent.tools.party_reconciliation import analyze_vendor_purchase_sources
    register = next((p for p in parts if p.kind == "purchase register" and isinstance(p.item, Table)), None)
    master = next((p for p in parts if p.kind == "vendor list" and isinstance(p.item, Table)), None)
    if not register and not master:
        return []
    found = analyze_vendor_purchase_sources(book_rows=book, bank_rows=bank, vendor_master_rows=_records(master.item) if master else None,
                                            purchase_register_rows=_records(register.item) if register else None, result=result)
    rows, findings = [], []
    lookup = {(r["vendor_code"], r["party"]): r for r in found["vendor_rows"]}
    for x in found["purchase_comparison"]:
        line = lookup.get((x["vendor_code"], x["party"]), {})
        where = [_seen_in(p.item, [{"_row": int(n)} for n in line.get(key) or [] if str(n).isdigit()]) for p, key in ((statement, "bank_rows"), (books, "book_rows"), (register, "purchase_rows")) if p and line.get(key)]
        rows.append(_traced([x["party"], x["purchase_net"] if register else None, x["bank_payment"], x["book_payment"], x["variance_bank_less_purchase"], x["status"] if register else line.get("book_master_status")], *where))
        if x["priority"] == "High":
            findings.append(f"{x['party']}: {x['status'][:1].lower()}{x['status'][1:]} (bank {_money(x['bank_payment'])}, net purchases {_money(x['purchase_net'])}).")
    findings += [str(q["query"]) for q in found["queries"] if q.get("source") in ("Vendor master", "Purchase register") and not q.get("party")][:10]
    if not rows:
        return []
    sources, used = " and ".join(p.called for p in (register, master) if p), register or master
    assert used is not None
    return [Procedure("suppliers", f"{statement.called} against {sources}", statement.name, ["Party", "Net purchases", "Paid per bank", "Paid per books", "Bank less purchases", "Result"], rows, findings, {}, [2, 3, 4, 5],
                      agent="Supplier agent", table=used.item, clear="Payments agree with purchases for every supplier.",
                      basis="Parties are linked by vendor code, then by name. A difference may be an opening balance, an advance or an unpaid bill.")]


# ------------------------------------------------------------------------------------------ GST returns, leases

class _Rows:
    """One table in the shape the finance engines read."""
    def __init__(self, t: Table) -> None:
        self.t = t
        self.dataset = {"id": id(t), "name": t.source, "sheet": t.name, "columns": [{"name": c} for c in t.columns]}

    def iter_rows(self, _id: Any) -> Iterable[tuple[int, list[Any]]]:
        return ((r["_row"], [r[c] for c in self.t.columns]) for r in self.t.records)


def _finance(review: Review, data: Inputs, parts: list[Part]) -> list[tuple[str, Procedure]]:
    from audit_agent.finance import gst, inputs as finance
    out: list[tuple[str, Procedure]] = []
    tables = [p for p in parts if isinstance(p.item, Table)]

    def read(part: Part, how: Callable[..., Any], *args: Any) -> tuple[Any, str]:
        rows = _Rows(part.item)
        try:
            return how(rows, rows.dataset, *args)[0], ""
        except finance.MissingColumns as problem:
            return None, f"{part.called} has no column for {', '.join(problem.args[1] if len(problem.args) > 1 and isinstance(problem.args[1], (list, tuple)) else getattr(problem, 'missing', []) or [str(problem)])}"

    def role(part: Part, roles: dict[str, str]) -> str | None:
        return finance.role_of(part.name, roles) or finance.role_of(part.file, roles)

    # GSTR-1 against GSTR-3B
    returns: dict[str, list[tuple[Part, Any]]] = {"3b": [], "1": []}
    for part in tables:
        side = role(part, {"3b": r"\b3 ?b\b|gstr ?3", "1": r"\bgstr ?1\b"})
        if side:
            got, why = read(part, finance.returns_from_dataset, side)
            if got:
                returns[side].append((part, got))
                part.kind = "GST return"
            elif part.kind == "GST return":
                review.gaps.append(Gap(SHEET["gst_returns"], part.called, why or "no return could be read in it"))
    if returns["3b"] and returns["1"]:
        rows, findings = [], []
        for x in gst.reconcile_1_vs_3b([r for _, got in returns["3b"] for r in got], [r for _, got in returns["1"] for r in got]):
            where = [_seen_in(part.item, [{"_row": n} for n in x[key]]) for side, key in (("3b", "rows_3b"), ("1", "rows_g1")) for part, got in returns[side]
                     if x[key] and any(r.gstin == x["gstin"] and r.period == x["period"] for r in got)]
            tax = {side: float(sum(x[side][k] for k in ("igst", "cgst", "sgst"))) if x[side] else None for side in ("b3", "g1")}
            rows.append(_traced([f"{x['gstin']} {x['month']}", float(x["b3"]["taxable"]), float(x["g1"]["taxable"]) if x["g1"] else None, tax["b3"], tax["g1"],
                                 float(x["d_tax"]) if x["d_tax"] is not None else None, x["status"]], *where))
            if x["status"] != "Matched":
                findings.append(f"{x['month']} ({x['gstin']}): {x['status']}" + (f"; GSTR-1 less GSTR-3B is {_money(float(x['d_taxable']))} in taxable value and {_money(float(x['d_tax']))} in tax." if x["g1"] else "."))
        out.append(("gst_returns", Procedure("gst_returns", " with ".join(p.called for side in ("1", "3b") for p, _ in returns[side]), returns["3b"][0][0].name,
                                             ["Return", "Taxable, 3B", "Taxable, GSTR-1", "Tax, 3B", "Tax, GSTR-1", "Tax difference", "Result"], rows, findings, {}, [2, 3, 4, 5, 6], agent="GST return agent",
                                             table=tuple(p.item for side in returns.values() for p, _ in side), clear=f"All {len(rows)} returns agree.", basis="GSTR-1 less GSTR-3B for each registration and month.")))
    elif returns["3b"] or returns["1"]:
        there, lacking = ("3b", "GSTR-1") if returns["3b"] else ("1", "GSTR-3B")
        review.gaps.append(Gap(SHEET["gst_returns"], returns[there][0][0].called, f"no {lacking} summary is among the files", applies=False))

    # GSTR-2B against the purchase register
    portal, register = [p for p in tables if p.kind == "GSTR-2B"], [p for p in tables if p.kind == "purchase register"]
    if portal and register:
        sides: dict[str, list[Any]] = {"g2b": [], "books": []}
        home: dict[int, Part] = {}
        for side, group in (("g2b", portal), ("books", register)):
            for part in group:
                got, why = read(part, finance.invoices_from_dataset, side, len(sides[side]) + 1)
                if got is None:
                    review.gaps.append(Gap(SHEET["gst_2b"], part.called, why))
                for invoice in got or []:
                    home[id(invoice)] = part
                    sides[side].append(invoice)
        if sides["g2b"] and sides["books"]:
            out.append(("gst_2b", _gst_2b(gst.reconcile_invoices(sides["books"], sides["g2b"]), home, portal, register)))

    # leases
    for part in tables:
        if part.kind != "lease register":
            continue
        leases, why = read(part, finance.leases_from_dataset)
        end = data.end_for(part.item)
        if not leases or not end:
            review.gaps.append(Gap(SHEET["leases"], part.called, why or ("no lease could be read in it" if not leases else "the reporting date is not given. Say it in the message, for example “as at 31 March 2026”")))
            continue
        out.append(("leases", _leases(review, part, leases, end)))
    return out


def _gst_2b(result: dict[str, Any], home: dict[int, Part], portal: list[Part], register: list[Part]) -> Procedure:
    def at(*invoices: Any) -> list[str]:
        return [_seen_in(home[id(i)].item, {"_row": i.source_row}) for i in invoices]

    def tax(i: Any) -> float:
        return float(i.igst + i.cgst + i.sgst + i.cess)
    rows, findings = [], []
    for p in result["pairs"]:
        rows.append(_traced([f"{p['g'].name or p['b'].name} {p['b'].number}", tax(p["b"]), tax(p["g"]), tax(p["b"]) - tax(p["g"]), p["label"], p["reason"] if p["label"] != "Absolute Match" else None], *at(p["b"], p["g"])))
    for side, items, words in (("books", result["books_only"], "In the purchase register only"), ("g2b", result["g2b_only"], "In GSTR-2B only")):
        for i in items:
            rows.append(_traced([f"{i.name} {i.number}", tax(i) if side == "books" else None, tax(i) if side == "g2b" else None, tax(i) if side == "books" else -tax(i), words, None], *at(i)))
        if items:
            findings.append(f"{words}: {len(items)} invoice(s), tax {_money(sum(tax(i) for i in items))}: " + "; ".join(f"{i.name} {i.number} {_money(tax(i))}" for i in items[:10]) + ("; …" if len(items) > 10 else "") + ".")
    wrong = [p for p in result["pairs"] if p["label"] == "Mismatch"]
    if wrong:
        findings.append(f"{len(wrong)} matched invoice(s) differ: " + "; ".join(f"{p['b'].number}: {p['reason']}" for p in wrong[:10]) + ("; …" if len(wrong) > 10 else "") + ".")
    c = result["counts"]
    return Procedure("gst_2b", " with ".join(p.called for p in register + portal), register[0].name, ["Invoice", "Tax, purchase register", "Tax, GSTR-2B", "Difference", "Result", "Why"], rows, findings, {}, [2, 3, 4],
                     agent="GSTR-2B agent", table=tuple(p.item for p in register + portal), answer=f"{c['Absolute Match']} invoices match fully and {c['Potential Match']} match with a small difference in number or date.",
                     clear="Every invoice is on both sides with the same tax.", basis="Matched on the supplier's GSTIN and the invoice number.")


def _leases(review: Review, part: Part, leases: list[dict[str, Any]], end: Any) -> Procedure:
    from audit_agent.finance import rou
    rows, broken = [], []
    for lease in leases:
        problems = rou.validate(lease)
        position = None if problems else rou.position_at(lease, end)
        if not position:
            broken.append(f"{lease['name']} (missing: {', '.join(problems) or 'a schedule could not be worked out'})")
            continue
        rows.append(_traced([lease["name"], position["closing_rou"], position["closing_liab"], *(position["split"].get(k) if isinstance(position["split"], dict) else None for k in ("current", "non_current")),
                             position["dep"], position["interest"], position["payments"]], _seen_in(part.item, {"_row": lease["source_row"]})))
    unable = {"leases": f"{len(broken)} lease(s) could not be worked out: {'; '.join(broken[:6])}"} if broken else {}
    return Procedure("leases", f"{part.called}, as at {end:%d/%m/%Y}", part.name, ["Lease", "Right-of-use asset", "Lease liability", "Current part", "Non-current part", "Depreciation for the year", "Interest for the year", "Rent paid in the year"],
                     rows, [], {}, [2, 3, 4, 5, 6, 7, 8], agent="Lease agent", table=part.item, unable=unable, clear=f"{len(rows)} lease(s) worked out. The figures are for comparing with the books.",
                     basis="Future rent discounted at each lease's own rate, by month (Ind AS 116).")


# ------------------------------------------------------------------------------------------ documents

class _Places:
    """Where a figure or a text stands in a document: "Page 2, line 14", "Paragraph 6", "Table 1, row 3"."""

    def __init__(self, name: str, payload: dict[str, Any]) -> None:
        self.name = name
        self.has_dates = any(sum(any(_date(c.get("raw_value")) for c in r.get("cells") or []) for r in t.get("rows") or []) >= 3 for t in payload.get("tables") or [])
        self.lines = [(text, place) for text, place, _ in documents.places(payload)]

    def find(self, *values: Any, most: int = 2) -> str:
        """The first places that hold one of these, as a source reference; the document as a whole when none does."""
        found: list[str] = []
        for value in values:
            if value in (None, ""):
                continue
            n = num(value) if not isinstance(value, str) or re.fullmatch(r"[\s₹Rs.,\d()%/-]+", value) else None
            for text, place in self.lines:
                if (any(abs((num(x) or 0) - abs(n)) < 0.005 for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text)) if n else str(value).casefold() in text.casefold()):
                    if place not in found:
                        found.append(place)
                    break
        return "; ".join(f"{self.name} › {p}" for p in found[:most]) or f"{self.name} › whole document"


def _documents(review: Review, papers: list[tuple[str, dict[str, Any]]], data: Inputs, doubtful: dict[str, list[str]]) -> list[tuple[str, Procedure]]:
    """Invoices and agreements; a statement or table in a document joins the other listings."""
    from audit_agent.tools import clause_register, loan_review
    out: list[tuple[str, Procedure]] = []
    for name, payload in papers:
        part = Part(name)
        places = _Places(name, payload)
        kind = payload["_type"]
        if documents.is_invoice(payload):
            part.kind = "invoice"
            for p in documents.invoice_checks(name, payload, ["supplier", "document_number", "document_date", "document_total", "invoice_arithmetic"]):
                p.rows = [_traced(r, places.find(r[1], str(r[0]).strip("“”"), most=1)) for r in p.rows]
                p.title = f"{p.title}: {name}" if name not in p.title else p.title
                p.table = part
                out.append(("invoice", p))
        elif loan_review.is_loan(payload):
            part.kind = "loan agreement"
            out.append(("loan", _loan(name, loan_review.review(payload), places, part)))
        elif kind.endswith("_agreement") or kind == "nda":
            part.kind = "agreement"
            result = clause_register.register(payload)
            keep = [i for i, c in enumerate(result["columns"]) if c not in ("Reviewer remarks", "Source")]
            source = result["columns"].index("Source")
            rows = [_traced([r[i] for i in keep], f"{name} › {r[source] or 'whole document'}") for r in result["rows"]]
            if rows:
                out.append(("clauses", Procedure("clauses", name, name, [result["columns"][i] for i in keep], rows, [], {}, [], agent="Clause agent", table=part, clear=f"{len(rows)} clauses listed with their amounts and dates.")))
        else:
            before = len(data.statements) + len(data.tables)
            lines = documents.add(data, name, payload)
            if lines:
                doubtful[name] = lines
            if len(data.statements) + len(data.tables) > before:
                continue  # its statements and tables are parts of their own
            data.unread = [u for u in data.unread if not u.startswith(f"{name} › ")]
            label = {"unknown": "", "unidentified": ""}.get(kind, kind.replace("_", " "))
            part.kind = label or "document"
            if kind == "email":   # the covering message: its attachments are files of their own
                review.parts.append(part)
                review.gaps.append(Gap("Review of the email's own text", name, "it holds no statement, table, invoice or agreement to test", applies=False))
                continue
            review.gaps.append(Gap("Review of the document", name, f"there is no check for {('a document of this kind (' + label + ')') if label else 'this document: it holds no statement, table, invoice or agreement that could be recognised'}"))
        review.parts.append(part)
    return out


def _loan(name: str, result: dict[str, Any], places: _Places, part: Part) -> Procedure:
    from audit_agent.tools import loan_review
    rows = [_traced(["Term", str(term), value, None, None], f"{name} › {ref}" if ref else "") for term, value, ref in result["terms"] if value != "Not found"]
    rows += [_traced(["Check", str(c[0]), c[2], c[1], c[3]], places.find(c[1], c[2])) for c in result["checks"]]
    rows += [_traced(["Term", str(q[0]), str(q[1])[:900], None, None], f"{name} › {q[2] or 'whole document'}") for q in result["quoted"]]
    rows += [_traced([word, None, text[:900], None, None], f"{name} › {ref or 'whole document'}")
             for word, group in (("Covenant", result["covenants"]), ("Event of default", result["default"]["events"]), ("On default", result["default"]["consequences"])) for text, ref in group]
    rows += [_traced(["Interest", f"{r[1]} to {r[2]} ({r[3]} days)", r[5], None, f"on {_money(float(r[4]))}"], places.find(r[2])) for r in result["interest"]]
    findings = [f"{x['about']}: {x['where_one']} says {x['one']}, {x['where_other']} says {x['other']}." for x in result["conflicts"]]
    findings += [f"{c[0]}: expected {c[1]}, found {c[2]}." for c in result["checks"] if c[3] == "DOES NOT AGREE"]
    covers, unable = loan_review.performed(result)
    untested = [f"{c[0]} ({str(c[2])[:1].lower()}{str(c[2])[1:]})" for c in result["checks"] if c[3] == "Not checked"]
    lacking = {k: (Absent(v) if "no clause" in v else v) for k, v in unable.items()}
    if untested:
        why = "not tested, because the document does not give what it needs: " + "; ".join(untested)
        lacking["arithmetic"] = why if places.has_dates else Absent(why)   # a table of dates is a schedule that could not be read
    missing = [t[0] for t in result["terms"] if t[1] == "Not found"]
    return Procedure("loan", name, name, ["Part", "Particulars", "In the document", "Expected", "Result"], rows, findings, {}, [], covers=tuple(covers), unable=lacking, agent="Loan agent", table=part,
                     answer=f"{len(result['terms']) - len(missing)} terms read" + (f"; not found in it: {', '.join(missing[:8])}" if missing else "") + ".", clear="No contradiction was found, and the figures that can be tested agree.",
                     basis=loan_review.INTEREST_NOTE if result["interest"] else "")


# ------------------------------------------------------------------------------------------ every listing: unusual entries, sample, control totals

def _entries(t: Table) -> list[dict[str, Any]]:
    """Dated entries with one amount each: the debit or the credit, or the largest amount column of the listing."""
    dates = _date_columns(t)
    amounts = [c for c in t.columns if t.kinds.get(c) == "number" and _is_amounts(t, c)]
    debit, credit = next((c for c in amounts if _is_debit(c)), None), next((c for c in amounts if _is_credit(c)), None)
    if not dates:
        return []
    if debit and credit:
        sides = [debit, credit]
    else:
        ranked = [c for c in amounts if not re.search(r"balance|rate|%|per\s*cent|life|year|days?\b|\bqty\b|quantity|\bno\b|number|code", c, re.I)]
        best = max(ranked, key=lambda c: sum(abs(num(r[c]) or 0) for r in t.records), default=None)
        if not best:
            return []
        sides = [best]

    def amount(r: dict) -> float:
        return float(next((v for v in (num(r[c]) for c in sides) if v), 0.0))
    return [{"_row": r["_row"], "date": f"{_date(r[dates[0]]):%Y-%m-%d}" if _date(r[dates[0]]) else None, "amount": amount(r), "record": r} for r in t.records if amount(r)]


# Columns whose sum says nothing: a running balance, a rate, a life in years.
_NOT_ADDED = re.compile(r"\b(?:running|closing|opening)?\s*balance\b(?!\s+(?:as|due|amount))|\brate\b|%|per\s*cent|\blife\b|\byears?\b(?!.*(?:rs|₹|amount))|\bcode\b|\bs\.?\s*no\b", re.I)


def _on_listings(tables: list[Part], sample_size: int | None) -> list[tuple[str, Procedure]]:
    from audit_agent.tools.analyzer import audit_sample, detect_anomalies, profile_dataset
    from .procedures import _label
    out: list[tuple[str, Procedure]] = []
    for part in tables:
        t = part.item
        amounts = [c for c in t.columns if t.kinds.get(c) == "number" and _is_amounts(t, c)]
        if amounts:
            amounts = [c for c in amounts if not _NOT_ADDED.search(c)]
        if amounts:
            facts = profile_dataset([{c: num(r[c]) for c in amounts} for r in t.records])["columns"]
            rows = [_traced([c, f["non_null_count"], f["sum"], f["min"], f["max"]], _seen_in(t)) for c, f in facts.items() if f.get("type") == "numeric"]
            if rows:
                out.append(("control", Procedure("control", _name(t) if part.name in _name(t) else f"{_name(t)} ({part.called})", t.name, ["Column", "Rows with a figure", "Total", "Smallest", "Largest"], rows, [], {"rows": len(t.records)}, [3, 4, 5],
                                                 agent="Control totals agent", table=t, clear=f"{len(t.records)} rows read. Agree these totals with the client's system.")))
        entries = _entries(t)
        if len(entries) < 10 or part.kind in ("fixed asset register", "salary register", "trial balance", "lease register"):
            continue
        found = detect_anomalies(entries, "amount", "date")
        rows, counts = [], []
        for key, word in (("outliers", "Much larger than the rest"), ("round_thousand_amounts", "Round thousands"), ("negative_amounts", "Negative"), ("weekend_postings", "Dated on a weekend")):
            hits = found.get(key) or []
            if hits:
                counts.append(f"{len(hits)} {word[:1].lower()}{word[1:]}")
            for hit in hits:
                r = entries[hit["row_index"]]
                rows.append(_traced([word, f"{r['date'] or 'no date'} {_label(t, r['record'])}", r["amount"]], _seen_in(t, r["record"])))
        digits = found.get("benford_analysis") or {}
        first = " First digits " + ("differ from the usual pattern; this alone proves nothing." if digits.get("significant_deviation") else "follow the usual pattern.") if digits.get("applicable") else " Too few entries for a first-digit test."
        out.append(("unusual", Procedure("unusual", _name(t), t.name, ["Why it stands out", "Entry", "Amount"], rows, [], {}, [3], agent="Unusual entries agent", table=t,
                                         answer=(f"Of {len(entries)} entries: {', '.join(counts)}." if counts else f"None of the {len(entries)} entries stands out.") + first,
                                         basis="These are entries to look at, not errors. Much larger: more than two standard deviations from the average.")))
        size = sample_size or 5
        picked = audit_sample(entries, "monetary_unit", size, "amount")["sample"]
        rows = [_traced([n, f"{r['date'] or 'no date'} {_label(t, r['record'])}", r["amount"], None], _seen_in(t, r["record"])) for n, r in enumerate(sorted(picked, key=lambda r: r["_row"]), 1)]
        out.append(("sample", Procedure("sample", _name(t), t.name, ["No.", "Entry", "Amount", "Vouched to"], rows, [], {}, [3], agent="Sampling agent", table=t,
                                        answer=f"{len(rows)} of {len(entries)} entries picked, larger amounts being more likely." + ("" if sample_size else " Five is only the usual size here: say for example “sample of 25” for more."),
                                        basis="Monetary unit sampling with a fixed seed (42), so the same file gives the same sample. The vouching itself is still to be done.")))
    return out


# ------------------------------------------------------------------------------------------ all together

_SAMPLE = re.compile(r"\bsample\s+(?:size\s+)?(?:of\s+)?(\d{1,4})\b|\b(\d{1,4})\s+samples?\b", re.I)
_METHOD = re.compile(r"\bwdv\b|written\s+down\s+value|\bslm\b|straight\s+line", re.I)


class Stopped(Exception):
    """The user pressed Stop; nothing is written."""


def _attempt(review: Review, what: str, step: Callable[..., Any], *args: Any, default: Any) -> Any:
    """One part of the review. When it fails, the others still run and the failure is a gap, so the review does not end as completed."""
    try:
        return step(*args)
    except Stopped:
        raise
    except Exception as problem:  # noqa: BLE001 - reported to the user as not done
        logging.getLogger(__name__).exception("%s could not be done", what)
        review.gaps.append(Gap(what, "", f"it stopped with an error ({type(problem).__name__}: {str(problem)[:120]})"))
        return default


def perform(ask: Any, files: Sequence[tuple[Path, str]], papers: Sequence[dict[str, Any]] = (), left_out: Sequence[dict[str, str]] = (),
            log: Callable[[str], None] = lambda _: None, missing: Callable[[Review], list[str]] | None = None, corrected: Sequence[dict[str, Any]] = ()) -> Review | None:
    """Everything that can be tested in these files, tested; None when they hold nothing any check is for (a memo, a photo).

    ``ask`` is task_router.FullReview; ``files`` the spreadsheets; ``papers`` every attached file as the document reader gave it;
    ``left_out`` what an archive held that cannot be used; ``missing`` gives the last word on what the reply will call missing, so that
    the workbook and the chat say the same; ``corrected`` the figures the auditor put right in the working paper."""
    review = Review(limits=ask.limits or analytical.Limits(), asked_for=ask.own)
    data = review.data = Inputs(None, corrected)
    data.by_file, data.period_given, data.start_given = True, ask.period_end, ask.period_start
    data.request = " ".join(_METHOD.findall(ask.own))   # the only words of the message that change how a check is done
    reader = _Reader(review, data)
    log("Reading your files…")
    paths: dict[str, Path] = {}
    names = {name for _, name in files}
    for path, name in files:
        before = set(reader.taken)
        reader.spreadsheet(Path(path), name)
        for added in reader.taken - before:
            paths[added] = Path(path)
    for paper in papers:
        if paper["name"] not in names:
            reader.document(paper)
    paths = {source: paths[source.casefold()] for source, _ in data.sheets if source.casefold() in paths}
    results = _attempt(review, "Reading the documents", _documents, review, reader.papers, data, reader.doubtful, default=[])
    for x in left_out:
        review.gaps.append(Gap(f"File in the {x.get('in') or 'zip'}", x["name"], x["reason"]))
    items: list[Any] = [*data.statements, *data.tables]
    for item in items:
        part = Part(item.source, item.name, item=item)
        part.kind = classify(part, data)
        review.parts.append(part)
    if ask.kinds:
        _only_named(review, data, ask.kinds, results)
    if not results and not data.statements and not data.tables:
        return None
    log("Testing every listing…")
    failed: list[Any] = []
    team = [(p.kind, p) for p in run_all(data, everything=True, failed=failed)]
    for agent, on, why in failed:
        review.gaps.append(Gap(agent.name, f"{on.source} › {on.name}" if isinstance(on, Table) else "", f"it stopped with an error ({why})"))
    if data.statements:
        log("Comparing the financial statements with last year…")
        results += _attempt(review, "Review of the financial statements", _statements, review, data, reader.doubtful, default=[])
    log("Matching the books with the bank…")
    bank, pairs = _attempt(review, SHEET["bank"], _bank, review, data, review.parts, paths, default=([], []))
    covered = {frozenset(map(id, pair)) for pair in pairs}
    team = [(k, p) for k, p in team if not (k == "reconciliation" and isinstance(p.table, tuple) and frozenset(map(id, p.table)) in covered)]
    finance = _attempt(review, "GST returns and leases", _finance, review, data, review.parts, default=[])
    if any(k == "gst_2b" for k, _ in finance):  # the plain matching of the same two listings adds nothing
        both = {frozenset((id(a.item), id(b.item))) for a in review.parts for b in review.parts if a.kind == "GSTR-2B" and b.kind == "purchase register"}
        team = [(k, p) for k, p in team if not (k == "reconciliation" and isinstance(p.table, tuple) and frozenset(map(id, p.table)) in both)]
    wages = {id(p.item) for p in review.parts if p.kind == "salary register"}
    team = [(k, p) for k, p in team if not (k == "listing" and id(p.table) in wages)]  # the largest salaries are no balances to follow up
    size = next(iter([*_SAMPLE.finditer(ask.own)][::-1]), None)   # the size said last
    results += team + bank + finance + _attempt(
        review, "Unusual entries, sample and control totals", _on_listings, [p for p in review.parts if isinstance(p.item, Table)], int(size.group(1) or size.group(2)) if size else None, default=[])
    for key, _, _, _ in CATALOGUE:
        for k, p in results:
            if k == key and k == "tds" and not p.covers:        # a check that could not be made at all has no sheet; its reason is on the list of what was not done
                where = ", ".join(x.called for x in review.parts if any(x.item is i for i in _on(p)))
                review.gaps += [Gap(SHEET[key], where or p.source, str(why), not isinstance(why, Absent)) for why in p.unable.values()]
            elif k == key:
                review.groups.setdefault(key, []).append(p)
                review.procedures.append(p)
    _settle(review, data)
    review.client = _client(data)
    review.period = data.period if not ask.period_end else f"Period ended {ask.period_end:%d/%m/%Y}"
    log(f"Writing the working papers: {len(review.procedures)} checks…")
    folder = Path(tempfile.mkdtemp(prefix="workpaper_"))
    review.path = folder / "workpaper.xlsx"
    faults = pack.write(review, review.path, lambda: missing(review) if missing else [str(g) for g in review.open])
    review.faults += faults
    if faults:  # the workbook says so as well
        review.gaps += [Gap("Check of the workbook", "", f) for f in faults]
        pack.write(review, review.path, lambda: missing(review) if missing else [str(g) for g in review.open])
    return review


def _client(data: Inputs) -> str:
    items: list[Any] = [*data.statements, *data.tables]
    names = [str(item.title).strip() for item in items if item.title]
    company = [n for n in names if re.search(r"\b(?:ltd|limited|llp|pvt|inc|corp|company|co\.|industries|enterprises|traders|associates|& sons)\b", n, re.I) and not re.search(r"\bbank\b", n, re.I)]
    pool = company or [n for n in names[:1] if not re.search(r"\d|register|ledger|book|list|payment|statement|schedule|report|balance|summary|details|sheet|stock|salary|wages|payroll|expense", n, re.I)]
    return max(dict.fromkeys(pool), key=pool.count) if pool else ""


def _only_named(review: Review, data: Inputs, kinds: list[str], results: list[tuple[str, Procedure]]) -> None:
    """When the message names kinds of document, the others stay out, and it is said which. A named kind that is not there is a gap."""
    same = {"balance sheet": "financial statements", "profit and loss account": "financial statements", "cash flow statement": "financial statements", "notes to the accounts": "financial statements",
            "statement of changes in equity": "financial statements", "statement with two periods": "financial statements", "agreement": "agreement", "loan agreement": "loan agreement"}

    def is_one(part: Part) -> bool:
        kind = same.get(part.kind, part.kind)
        return kind in kinds or kind == "loan agreement" and "agreement" in kinds or kind == "general ledger" and "bank or cash book" in kinds or kind == "bank or cash book" and "general ledger" in kinds
    chosen = [p for p in review.parts if is_one(p)]
    lacking = [k for k in kinds if not any(is_one(p) and (same.get(p.kind, p.kind) == k or {same.get(p.kind, p.kind), k} <= {"agreement", "loan agreement", "general ledger", "bank or cash book"}) for p in review.parts)]
    for kind in lacking:
        review.gaps.append(Gap(f"Review of the {kind}", "", f"no file here was recognised as {'' if kind == 'financial statements' else 'an ' if kind[0] in 'aeiou' else 'a '}{kind}"))
    if not chosen:
        return  # nothing fits the words, so everything is looked at rather than nothing
    dropped = [p for p in review.parts if p not in chosen and p.kind != "could not be read"]
    for part in dropped:
        review.gaps.append(Gap("Review of the file", part.called, f"not looked at, because the message names only {asked_and(kinds)}", applies=False))
    items = {id(p.item) for p in dropped if p.item is not None}
    data.statements = [s for s in data.statements if id(s) not in items]
    data.tables = [t for t in data.tables if id(t) not in items]
    away = {p.file for p in dropped} - {p.file for p in chosen}
    review.gaps = [g for g in review.gaps if not (g.applies and g.what == "Review of the document" and g.file in away)]
    data.unread = [u for u in data.unread if not any(u == f or u.startswith(f"{f} › ") for f in away)]
    results[:] = [(k, p) for k, p in results if not (isinstance(p.table, Part) and p.table in dropped)]
    review.parts = [p for p in review.parts if p not in dropped]


def asked_and(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}" if items else ""


def _on(p: Procedure) -> list[Any]:
    """The listings, statements or documents a result was performed on."""
    return list(p.table) if isinstance(p.table, tuple) else [p.table] if p.table is not None else []


def _settle(review: Review, data: Inputs) -> None:
    """Which procedure was done on which file, and everything that was not done with its reason."""
    by_item = {id(p.item if p.item is not None else p): p for p in review.parts}
    for key, found in review.groups.items():
        for p in found:
            holders = _on(p)
            if key in ("casting", "ratios", "notes"):  # performed on every statement the title names
                holders = [x.item for x in review.parts if isinstance(x.item, Statement) and f"{x.file} › {x.name.strip()}" in p.title]
            for part in filter(None, (by_item.get(id(x)) for x in holders)):
                if (p.rows or p.covers) and key not in part.done:
                    part.done.append(key)
                if key in _FROM_RESULT and p.rows and part.kind in ("listing", ""):
                    part.kind = _FROM_RESULT[key]
                if key == "ledger" and part.kind == "listing":
                    part.kind = "ledger"
    done = {k for found in review.groups.values() for p in found for k in p.covers}
    for key, found in review.groups.items():
        for p in found:
            where = ", ".join(dict.fromkeys(x.called for x in (by_item.get(id(i)) for i in _on(p)) if x)) or p.source
            if key in ("ratios", "casting"):
                where = p.title.split(": ", 1)[-1]
            grouped: dict[tuple[str, bool], list[str]] = {}
            for piece, why in p.unable.items():
                # a purchase register that does not mark credit is no gap; a GSTR-2B that does not is
                applies = not isinstance(why, Absent) and not (key == "consistency" and piece in done)
                grouped.setdefault((str(why), applies), []).append(PIECES.get(piece) or asked.label(piece))
            for (why, applies), pieces in grouped.items():
                named = asked_and(list(dict.fromkeys(pieces)))
                same = named.casefold() in SHEET[key].casefold() or key in ("leases", "analytical", "casting")
                review.gaps.append(Gap(SHEET[key] if same else f"{SHEET[key]}, {named[:1].lower() + named[1:] if not named[:2].isupper() else named}", where, why, applies))
    for part in review.parts:
        if part.kind in ("could not be read", "email"):
            continue
        expected = _EXPECTED.get(part.kind, ())
        if expected and not set(expected) & set(part.done) and not any(g.applies and part.file in g.file for g in review.gaps):
            review.gaps.append(Gap(SHEET[expected[0]], part.called, _what_it_lacks(part)))
        elif not part.done and not any(g.applies and part.file in g.file for g in review.gaps):
            review.gaps.append(Gap("Review of the sheet", part.called, "no check could be made on it"))
    for sheet in data.unread:
        source, _, name = sheet.partition(" › ")
        rows = _figures(data.sheets.get((source, name or Path(source).stem)) or [])
        applies = rows >= 3
        review.gaps.append(Gap("Reading the sheet", sheet, f"no table or statement could be recognised in it, though {rows} rows hold figures" if applies else "it holds text or too few figures to test", applies))
    for source, sheet, rows in data.hidden:
        if rows < 3:
            review.gaps.append(Gap("Hidden sheet", f"{source} › {sheet}", "hidden, with hardly any figures", applies=False))
    for name, first in review.copies.items():
        review.gaps.append(Gap("Second copy", name, f"its content is the same as {first}, which was tested", applies=False))
    said = {g.what.split(",")[0] for g in review.gaps}
    for key, sheet, _, needs in CATALOGUE:
        if key not in review.groups and sheet not in said:
            review.gaps.append(Gap(sheet, "", f"it needs {needs}, and none is among the files", applies=False))
    review.gaps = list({(g.what, g.file, g.why): g for g in sorted(review.gaps, key=lambda g: not g.applies)}.values())


def reply(review: Review, most: int = 3) -> str:
    """What was found, for the chat: the counts, the main matters of each check, and the limits used."""
    count = len(review.files)
    lines = [f"**Full review of {count} file{'s' if count != 1 else ''}: {len(review.procedures)} check{'s' if len(review.procedures) != 1 else ''} made, {review.matters} matter{'s' if review.matters != 1 else ''} to follow up.**"]
    for key in review.groups:
        lines += matters_of(review, key, most)
    clean = [SHEET[key] for key, found in review.groups.items() if key not in ("control", "sample", "unusual") and not any(is_matter(f) for p in found for f in p.findings) and not any(not isinstance(w, Absent) for p in found for w in p.unable.values())]
    if clean:
        lines.append(f"\n**Nothing wrong found in:** {', '.join(clean)}.")
    notes = []
    if "analytical" in review.groups:
        notes.append(f"Changes against last year are flagged above {str(review.limits).removeprefix('more than ')}." + ("" if review.limits.stated else " For other limits, say for example “flag above 5% and Rs 50,000”."))
    if "sample" in review.groups:
        notes.append("The audit sample lists entries to vouch; the vouching is still to be done.")
    barren = [f for f in review.files if f not in {p.file for p in review.parts} | set(review.copies)]
    if barren:
        notes.append(f"Nothing to test was found in {asked_and(barren[:5]) + (f' and {len(barren) - 5} more files' if len(barren) > 5 else '')}.")
    if review.copies:
        notes.append("; ".join(f"{a} is a second copy of {b}" for a, b in list(review.copies.items())[:4]) + ", so it was tested once.")
    if notes:
        lines.append("\n" + " ".join(notes))
    return "\n".join(lines)


def matters_of(review: Review, key: str, most: int = 3) -> list[str]:
    """The heading and the first matters of one check, for the chat; nothing when it found none."""
    found = review.groups[key]
    matters = [f for p in found for f in p.findings if is_matter(f)]
    if not matters:
        return []
    units = {str(p.figures["unit"]) for p in found if p.figures.get("unit")}
    lines = [f"\n**{SHEET[key]}** ({len(matters)}{', ' + units.pop() if len(units) == 1 else ''})", *(f"- {_short(f)}" for f in matters[:most])]
    return lines + ([f"- … and {len(matters) - most} more in the workbook."] if len(matters) > most else [])


def _short(text: str, most: int = 600) -> str:
    text = str(text)
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + " …"
