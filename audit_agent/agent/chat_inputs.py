"""Facts and tables a user gives in chat, turned into the typed inputs of the engines GenesisAI already has.

Nothing here calculates anything. It reads what the user wrote, keeps where each input came from (``user_stated`` in a message,
``pasted_table`` in a message, ``uploaded_evidence`` attached to the engagement), checks that it is complete enough for the engine
that will use it, and says what is missing. A value that was not written is never filled in: a pasted row with an unreadable date
or amount refuses the whole table; summary totals are never accepted where source rows are needed.

The state kept between turns (``Inputs``) is plain JSON stored in the session's pending state, so it exists only inside the
authorized session that created it.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from audit_agent.finance import gst, inputs as finance_inputs

USER = "user_stated"
PASTED = "pasted_table"
EVIDENCE = "uploaded_evidence"
ORIGIN_WORDS = {USER: "stated in your message", PASTED: "pasted in your message as a table", EVIDENCE: "uploaded evidence"}
MAX_PASTED_ROWS = 300  # a longer table is a file, not a chat message

# ------------------------------------------------------------------ amounts

_SCALE = {"lakh": Decimal(100000), "lakhs": Decimal(100000), "lac": Decimal(100000), "lacs": Decimal(100000), "crore": Decimal(10000000),
          "crores": Decimal(10000000), "cr": Decimal(10000000), "k": Decimal(1000)}
_AMOUNT = re.compile(r"(?:₹|rs\.?|inr)?\s*(\(?-?[\d,]+(?:\.\d+)?\)?)\s*(lakhs?|lacs?|crores?|k)?", re.I)


def parse_amount(text: Any) -> Decimal | None:
    """A written amount ("₹1,00,000", "(500.00)", "2.5 lakh") as a Decimal, or None. Never a guess: unreadable text is None."""
    if isinstance(text, (int, float, Decimal)) and not isinstance(text, bool):
        return Decimal(str(text))
    raw = str(text or "").strip()
    if not raw:
        return None
    m = _AMOUNT.fullmatch(raw.strip(" .;:,"))
    if not m:
        return None
    digits = m.group(1)
    negative = digits.startswith("(") or digits.startswith("-")
    digits = digits.strip("()-").replace(",", "")
    try:
        value = Decimal(digits)
    except InvalidOperation:
        return None
    value *= _SCALE.get((m.group(2) or "").lower(), Decimal(1))
    return -value if negative else value


# ------------------------------------------------------------------ pasted tables

@dataclass
class PastedTable:
    columns: list[str]
    rows: list[list[str]]
    label: str | None = None
    line: int = 0
    end_line: int = 0
    origin: str = PASTED

    def to_json(self) -> dict[str, Any]:
        return {"columns": self.columns, "rows": self.rows, "label": self.label, "line": self.line, "end_line": self.end_line, "origin": self.origin}

    @staticmethod
    def from_json(data: dict[str, Any]) -> "PastedTable":
        return PastedTable(list(data["columns"]), [list(r) for r in data["rows"]], data.get("label"), data.get("line", 0), data.get("end_line", 0), data.get("origin", PASTED))

    def fingerprint(self) -> str:
        return hashlib.sha256("\n".join([self.label or "", "|".join(self.columns)] + ["|".join(r) for r in self.rows]).encode()).hexdigest()[:16]

    def records(self) -> list[dict[str, str]]:
        return [{c: (r[i] if i < len(r) else "") for i, c in enumerate(self.columns)} for r in self.rows]


_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _split(line: str, delimiter: str) -> list[str]:
    if delimiter == "|":
        parts = line.strip().strip("|").split("|")
    elif delimiter == "\t":
        parts = line.rstrip("\n").split("\t")
    else:
        import csv
        parts = next(csv.reader([line], delimiter=delimiter, skipinitialspace=True), [])
    return [p.strip() for p in parts]


def _header_ok(cells: list[str]) -> bool:
    words = [c for c in cells if c and not re.fullmatch(r"[\d,.\-()₹%/ ]+", c)]
    return len(words) * 2 >= len(cells) and len(set(c.casefold() for c in cells)) == len(cells) and all(c for c in cells)


_INSTRUCTION = re.compile(r"\b(?:reconcile|show|give|find|prepare|create|make|calculate|compare|analy[sz]e|list|tell|please|can you|could you|total|check)\b", re.I)


def _is_label(line: str) -> bool:
    """A line naming the table below it ("Bank statement:", "GSTR-3B"), not a sentence asking for something."""
    text = line.strip()
    if not text or len(text) > 90 or _INSTRUCTION.search(text) and not text.endswith(":"):
        return False
    return text.endswith(":") and len(text) <= 70 or len(text) <= 40


def find_tables(text: str) -> list[PastedTable]:
    """Tables pasted into a message: markdown pipes, tab-separated, or comma and semicolon separated lines with a header row."""
    lines = (text or "").split("\n")
    found: list[PastedTable] = []
    i = 0
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        run_end = i
        while run_end + 1 < len(lines) and lines[run_end + 1].strip():
            run_end += 1
        block = [(n, l) for n, l in enumerate(lines[i:run_end + 1], i) if not _SEPARATOR.match(l)]
        made = False
        for offset in range(len(block) - 1):  # leading lines of the run may be words ("Bank book:") rather than the header row
            sub = block[offset:]
            for delimiter, minimum in (("|", 2), ("\t", 2), (",", 3), (";", 3)):
                parsed = [(n, _split(l, delimiter)) for n, l in sub if delimiter in l]
                if len(parsed) == len(sub) and len(sub) >= 2:
                    width = len(parsed[0][1])
                    if width >= minimum and all(len(cells) == width for _, cells in parsed) and _header_ok(parsed[0][1]):
                        label = None
                        candidate = block[offset - 1][1] if offset > 0 else (lines[i - 1] if i > 0 and lines[i - 1].strip() else "")
                        if candidate and _is_label(candidate):
                            label = candidate.strip().rstrip(":").strip()
                        found.append(PastedTable(parsed[0][1], [cells for _, cells in parsed[1:]], label[:90] if label else None, sub[0][0] + 1, sub[-1][0] + 1))
                        made = True
                        break
            if made:
                break
        i = run_end + 1
    return found


def remove_tables(text: str, tables: list[PastedTable] | None = None) -> str:
    """The user's own words, without the pasted rows (so a party name in a row can never steer the routing)."""
    tables = find_tables(text) if tables is None else tables
    drop = {n for t in tables for n in range(t.line - 1, t.end_line)}
    # a separator line inside a table block is part of the table
    lines = text.split("\n")
    for t in tables:
        for n in range(t.line - 1, t.end_line):
            drop.add(n)
    return "\n".join(l for n, l in enumerate(lines) if n not in drop).strip()


# ------------------------------------------------------------------ the state kept between turns

@dataclass
class Inputs:
    facts: dict[str, dict[str, Any]] = field(default_factory=dict)
    tables: list[PastedTable] = field(default_factory=list)
    conflicts: dict[str, list[Any]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {"facts": self.facts, "tables": [t.to_json() for t in self.tables], "conflicts": self.conflicts, "notes": self.notes}

    @staticmethod
    def from_json(data: dict[str, Any] | None) -> "Inputs":
        data = data or {}
        return Inputs(dict(data.get("facts") or {}), [PastedTable.from_json(t) for t in data.get("tables") or []], dict(data.get("conflicts") or {}), list(data.get("notes") or []))

    def state(self, name: str, value: Any, source: str, origin: str = USER) -> None:
        """Record a stated value. A different value stated earlier is a conflict to ask about, never silently replaced."""
        old = self.facts.get(name)
        if old and old["value"] != value:
            self.conflicts[name] = [old["value"], value]
            return
        self.facts[name] = {"value": value, "origin": origin, "source": source}

    def value(self, name: str, default: Any = None) -> Any:
        return self.facts.get(name, {}).get("value", default)

    def add_tables(self, tables: list[PastedTable]) -> None:
        known = {t.fingerprint() for t in self.tables}
        self.tables += [t for t in tables if t.fingerprint() not in known]


def describe_origin(inputs: Inputs, used_tables: list[PastedTable] | None = None, uploaded: list[str] | None = None, fact_names: list[str] | None = None) -> str:
    """One sentence saying where the inputs of a result came from."""
    parts = []
    if uploaded:
        parts.append(f"uploaded evidence ({', '.join(uploaded)})")
    for t in used_tables or []:
        parts.append(f"{'figures you wrote in chat' if t.origin == USER else 'a table pasted in chat'} ({t.label or 'unlabelled'}, {len(t.rows)} row(s))")
    stated = [n for n in (fact_names if fact_names is not None else inputs.facts) if inputs.facts.get(n, {}).get("origin") == USER]
    if stated:
        parts.append("details you stated in chat (" + ", ".join(n.replace("_", " ") for n in stated) + ")")
    return "Inputs came from " + "; ".join(parts) + "." if parts else ""


def public_origins(inputs: Inputs, used_tables: list[PastedTable] | None = None, uploaded: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    out = [{"origin": EVIDENCE, "source": u.get("filename"), "evidence_id": u.get("evidence_id"), "rows": u.get("rows")} for u in uploaded or []]
    out += [{"origin": t.origin, "source": t.label or "unlabelled table", "rows": len(t.rows), "fingerprint": t.fingerprint()} for t in used_tables or []]
    out += [{"origin": USER, "field": n, "value": f["value"], "source": f["source"]} for n, f in inputs.facts.items() if f.get("origin") == USER]
    return out


# ------------------------------------------------------------------ pasted tables as engine inputs

class PastedStore:
    """The slice of the dataset store the finance loaders read from, over tables pasted in chat."""

    def __init__(self, real: Any, tables: dict[str, PastedTable]) -> None:
        self.real, self.tables = real, tables

    def iter_rows(self, dataset_id: str, *args: Any, **kwargs: Any):
        table = self.tables.get(dataset_id)
        if table is None:
            return self.real.iter_rows(dataset_id, *args, **kwargs)
        return ((n, list(r) + [""] * (len(table.columns) - len(r))) for n, r in enumerate(table.rows, 1))


def dataset_like(table: PastedTable, number: int, name: str | None = None) -> dict[str, Any]:
    """A dataset description for a pasted table that the finance loaders accept (no evidence file behind it)."""
    return {"id": f"pasted:{number}", "name": name or f"Pasted table {number} (chat)", "columns": [{"index": i, "name": c} for i, c in enumerate(table.columns)],
            "row_count": len(table.rows), "evidence_id": f"pasted:{number}", "sheet": None, "origin": PASTED, "sha256": table.fingerprint(),
            "status": "PASTED IN CHAT (not uploaded evidence)", "meta": {"origin": PASTED, "header": {"confidence": 1.0}}}


def _cells(table: PastedTable, header_words: list[str]) -> list[int]:
    return [i for i, c in enumerate(table.columns) if any(re.search(w, c, re.I) for w in header_words)]


def _problems(rows: list[tuple[int, str]]) -> str:
    shown = "; ".join(f"row {n}: {why}" for n, why in rows[:5])
    return shown + (f"; and {len(rows) - 5} more" if len(rows) > 5 else "")


def validate_transactions(table: PastedTable, side: str) -> list[str]:
    """Bank or book rows: a readable date and a readable amount (or debit / credit) on every row, and a column that identifies the line."""
    from audit_agent.tools.cleaner import parse_date_iso
    problems: list[str] = []
    if len(table.rows) > MAX_PASTED_ROWS:
        return [f"the {side} table has {len(table.rows)} rows; more than {MAX_PASTED_ROWS} rows should be attached as a file"]
    date_cols = _cells(table, [r"\bdate\b"])
    amount_cols = _cells(table, [r"amount", r"debit", r"credit", r"withdraw", r"deposit", r"\bpaid\b", r"received", r"\bdr\b", r"\bcr\b"])
    if not date_cols:
        problems.append(f"the {side} table has no date column (columns: {', '.join(table.columns)})")
    if not amount_cols:
        problems.append(f"the {side} table has no amount, debit or credit column (columns: {', '.join(table.columns)})")
    if problems:
        return problems
    bad: list[tuple[int, str]] = []
    for n, row in enumerate(table.rows, 1):
        cells = {c: (row[i] if i < len(row) else "") for i, c in enumerate(table.columns)}
        texts = [cells[table.columns[i]].strip() for i in amount_cols]
        if not any(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(parse_date_iso(cells[table.columns[i]]) or "")) for i in date_cols):  # the cleaner hands unreadable text back unchanged
            bad.append((n, "no readable date"))
        elif any(t and parse_amount(t) is None for t in texts):
            unreadable = [t for t in texts if t and parse_amount(t) is None]
            bad.append((n, "an amount has text beside the number (Dr or Cr?), so its sign cannot be read" if any(re.search(r"\d", t) for t in unreadable) else "no readable amount"))
        elif not any(parse_amount(t) is not None for t in texts):
            bad.append((n, "no readable amount"))
    if bad:
        problems.append(f"the {side} table has incomplete rows ({_problems(bad)})")
    if not _cells(table, [r"ref", r"narrat", r"descr", r"particular", r"voucher", r"cheque", r"utr", r"details", r"party", r"payee", r"remark"]):
        problems.append(f"the {side} table has no reference or description column, so lines could only be matched on date and amount")
    return problems


def validate_returns(table: PastedTable, role: str) -> tuple[list[str], dict[str, int]]:
    cols = finance_inputs.match_columns(table.columns, finance_inputs.RETURN_SPEC)
    missing = [finance_inputs.LABELS[f] for f in finance_inputs.RETURN_REQUIRED if f not in cols]
    if missing:
        return [f"the GSTR-{'3B' if role == '3b' else '1'} table has no column for {', '.join(missing)} (columns: {', '.join(table.columns)})"], cols
    bad: list[tuple[int, str]] = []
    for n, row in enumerate(table.rows, 1):
        if not re.fullmatch(r"[0-9]{2}[A-Za-z0-9]{13}", (row[cols["gstin"]] if cols["gstin"] < len(row) else "").strip()):
            bad.append((n, "GSTIN is not 15 characters"))
        elif gst.parse_period(row[cols["period"]]) is None:
            bad.append((n, "return period not readable"))
        else:
            for f in ("taxable", "igst", "cgst", "sgst"):
                if parse_amount(row[cols[f]] if cols[f] < len(row) else "") is None:
                    bad.append((n, f"{finance_inputs.LABELS[f]} is not a number"))
                    break
    return ([f"the GSTR-{'3B' if role == '3b' else '1'} table has incomplete rows ({_problems(bad)})"] if bad else []), cols


def validate_invoices(table: PastedTable, side: str) -> list[str]:
    name = "GSTR-2B" if side == "g2b" else "purchase register"
    cols = finance_inputs.match_columns(table.columns, finance_inputs.INVOICE_SPEC)
    missing = [finance_inputs.LABELS.get(f, f) for f in (["number", "date", "taxable"] + (["gstin"] if side == "g2b" else [])) if f not in cols]
    if not any(f in cols for f in ("igst", "cgst", "sgst")):
        missing.append("tax columns (IGST, CGST, SGST)")
    if len(table.rows) > MAX_PASTED_ROWS:
        return [f"the {name} table has {len(table.rows)} rows; more than {MAX_PASTED_ROWS} rows should be attached as a file"]
    if missing:
        return [f"the {name} table has no column for {', '.join(missing)} (columns: {', '.join(table.columns)})"]
    bad: list[tuple[int, str]] = []
    for n, row in enumerate(table.rows, 1):
        get = lambda f: (row[cols[f]] if f in cols and cols[f] < len(row) else "")  # noqa: E731
        if not get("number").strip():
            bad.append((n, "no invoice number"))
        elif finance_inputs.parse_date(get("date")) is None:
            bad.append((n, "invoice date not readable"))
        elif parse_amount(get("taxable")) is None:
            bad.append((n, "taxable value is not a number"))
        elif side == "g2b" and not re.fullmatch(r"[0-9]{2}[A-Za-z0-9]{13}", get("gstin").strip()):
            bad.append((n, "supplier GSTIN is not 15 characters"))
        else:
            heads = [parse_amount(get(f)) for f in ("igst", "cgst", "sgst") if f in cols]
            if any(h is None for h in heads):
                bad.append((n, "a tax value is not a number"))
    return [f"the {name} table has incomplete rows ({_problems(bad)})"] if bad else []


def validate_leases(table: PastedTable) -> list[str]:
    cols = finance_inputs.match_columns(table.columns, finance_inputs.LEASE_SPEC)
    missing = [finance_inputs.LABELS[f] for f in finance_inputs.LEASE_REQUIRED if f not in cols]
    if "end" not in cols and "tenure" not in cols:
        missing.append("lease end date or term in months")
    if missing:
        return [f"the lease table has no column for {', '.join(missing)} (columns: {', '.join(table.columns)})"]
    bad: list[tuple[int, str]] = []
    for n, row in enumerate(table.rows, 1):
        get = lambda f: (row[cols[f]] if f in cols and cols[f] < len(row) else "")  # noqa: E731
        if finance_inputs.parse_date(get("start")) is None:
            bad.append((n, "start date not readable"))
        elif parse_amount(get("rent")) is None or parse_amount(get("rent")) <= 0:
            bad.append((n, "rent is not a positive number"))
        elif parse_amount(get("ibr")) is None or parse_amount(get("ibr")) <= 0:
            bad.append((n, "IBR is not a positive number"))
        elif finance_inputs._lease_timing(get("timing")) is None:
            bad.append((n, "payment timing is not advance or arrears"))
        elif "end" in cols and finance_inputs.parse_date(get("end")) is None and not ("tenure" in cols and parse_amount(get("tenure"))):
            bad.append((n, "end date not readable"))
    return [f"the lease table has incomplete rows ({_problems(bad)})"] if bad else []


# ------------------------------------------------------------------ which table is which

ROLE_WORDS = {
    "gst_1_3b": {"3b": r"\b3\s*-?\s*b\b|gstr\s*-?\s*3", "1": r"gstr\s*-?\s*1\b|\bgstr1\b|outward|sales|\bg1\b"},
    "gst_2b": {"2b": r"\b2\s*-?\s*b\b|gstr\s*-?\s*2", "books": r"book|purchase|register|ledger|vendor|\bpr\b"},
    "bank": {"book": r"\bbooks?\b|ledger|cash\s*book|our\s+records|company", "bank_statement": r"statement|stmt|passbook|\bbank\b"},
}


def table_role(kind: str, table: PastedTable, text_before: str = "") -> str | None:
    """The role of a pasted table from its label (the line above it), else from its columns; None when it cannot be told."""
    words = ROLE_WORDS[kind]
    label = (table.label or "").casefold()
    hits = [r for r, p in words.items() if re.search(p, label)]
    if kind == "bank" and len(hits) == 2:
        hits = [r for r in hits if r == "book"] if re.search(r"\bbooks?\b|ledger", label) else hits
    if len(hits) == 1:
        return hits[0]
    heads = " ".join(table.columns).casefold()
    if kind == "bank":
        book = len(re.findall(r"voucher|party|ledger|cheque|payment_reference|vch", heads))
        stmt = len(re.findall(r"withdraw|deposit|balance|description|value date|utr|narration", heads))
        if book != stmt:
            return "book" if book > stmt else "bank_statement"
    if kind == "gst_2b":
        if re.search(r"supply attract|itc availab|gstr-1/iff|gstr1/iff|trade/legal", heads):
            return "2b"
    return None


def assign_roles(kind: str, tables: list[PastedTable], hints: dict[str, str] | None = None) -> tuple[dict[str, PastedTable], str | None]:
    """{role: table} for the pasted tables, and a question when roles cannot be told. ``hints`` maps a table fingerprint to a role (the user's answer)."""
    hints = hints or {}
    found: dict[str, PastedTable] = {}
    unknown: list[PastedTable] = []
    for t in tables:
        role = hints.get(t.fingerprint()) or table_role(kind, t)
        if role and role not in found:
            found[role] = t
        else:
            unknown.append(t)
    wanted = list(ROLE_WORDS[kind])
    left = [r for r in wanted if r not in found]
    if len(unknown) == 1 and len(left) == 1 and not found.get(left[0]) and len(tables) == 2 and found:
        found[left[0]] = unknown.pop()  # one table identified and one left over: the other role
    if unknown:
        names = {"3b": "GSTR-3B", "1": "GSTR-1", "2b": "GSTR-2B", "books": "purchase register", "book": "bank book", "bank_statement": "bank statement"}
        return found, ("I could not tell which pasted table is which. Reply for example: \"the first table is the "
                       f"{names[wanted[0]]} and the second is the {names[wanted[1]]}\".")
    return found, None


def resolve_table_roles(kind: str, tables: list[PastedTable], reply: str) -> dict[str, str] | None:
    """The user's answer to "which table is which": "the first is the bank book", "table 2 is the GSTR-1"."""
    words = ROLE_WORDS[kind]
    text = reply.casefold()
    ordinals = (("first|1st|table 1|top|upper", 0), ("second|2nd|table 2|bottom|lower", 1))
    out: dict[str, str] = {}
    for pattern, index in ordinals:
        if index >= len(tables):
            continue
        for m in re.finditer(rf"(?:the\s+)?(?:{pattern})(?:\s+(?:one|table))?\s*(?:is|=|:|as)?\s*(?:the\s+)?([^,.;]*)", text):
            tail = m.group(1)
            hit = [r for r, p in words.items() if re.search(p, tail)]
            if len(hit) == 1:
                out[tables[index].fingerprint()] = hit[0]
                break
    if len(tables) == 2 and len(out) == 1:
        (fp, role), = out.items()
        other = [r for r in words if r != role]
        out[next(t.fingerprint() for t in tables if t.fingerprint() != fp)] = other[0]
    return out if len(out) == len(tables) and len(set(out.values())) == len(out) else None


# ------------------------------------------------------------------ summary figures given where rows are needed

_MONEY_WORD = r"(?:₹|rs\.?|inr)?\s*[\d,]{4,}(?:\.\d+)?\s*(?:lakhs?|lacs?|crores?)?"
_NUMBER = r"(?:₹|rs\.?|inr)?\s*[\d,]+(?:\.\d+)?\s*(?:lakhs?|lacs?|crores?)?"


def totals_only(text: str, kind: str) -> str | None:
    """An explanation when the message gives only totals for a reconciliation that needs transactions; None otherwise."""
    amounts = re.findall(_MONEY_WORD, text, re.I)
    if len(amounts) < 2:
        return None
    if kind == "bank" and re.search(r"balance|total|closing|opening|per\s+(?:books?|bank)|difference", text, re.I):
        figures = [parse_amount(a) for a in amounts[:2]]
        note = ""
        if all(f is not None for f in figures):
            note = f" The difference between the two figures you gave is {abs(figures[0] - figures[1]):,.2f}; that is arithmetic on your two numbers, not a reconciliation."
        return ("Two balances or totals cannot be reconciled: a bank reconciliation matches individual transactions of the bank book against the bank statement, "
                "and totals do not show which entries explain the difference." + note + " Attach the bank book and the bank statement (Excel or CSV), or paste both as tables "
                "with a date, a reference or description, and an amount on every row. No file has been created.")
    if kind == "gst_2b" and re.search(r"itc|total|2b|books|register", text, re.I):
        return ("A purchase register and GSTR-2B are reconciled invoice by invoice, so totals of ITC or tax cannot be reconciled: they would not show which invoices differ. "
                "Attach the GSTR-2B download and the purchase register (Excel or CSV), or paste both as tables with the supplier GSTIN, invoice number, invoice date, "
                "taxable value and tax on every row. No file has been created.")
    return None


# ------------------------------------------------------------------ GST returns stated in the sentence

_GSTIN = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d])\b", re.I)
_RETURN_TAG = re.compile(r"gstr\s*-?\s*(3\s*-?\s*b|1)\b|\b(3\s*-?\s*b)\b", re.I)
_PERIOD = re.compile(r"\b(?:for\s+|of\s+|period\s*)?((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,'-]*(?:\d{4}|\d{2})|\d{1,2}[-/]\d{4}|\d{4}-\d{2})\b", re.I)


def stated_returns(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """GSTR-1 / GSTR-3B figures written in a sentence: ({role, gstin, period, taxable, igst, cgst, sgst} rows, what is missing in each)."""
    rows: list[dict[str, Any]] = []
    gaps: list[str] = []
    marks = [(m.start(), "3b" if re.sub(r"[\s-]", "", (m.group(1) or m.group(2)).lower()) == "3b" else "1") for m in _RETURN_TAG.finditer(text)]
    shared_gstin = {g.upper() for g in _GSTIN.findall(text)}  # one GSTIN and one month stated once in the message apply to both returns
    shared_period = {gst.parse_period(m.group(1)) for m in _PERIOD.finditer(text)} - {None}
    for n, (start, role) in enumerate(marks):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(text)
        segment = text[start:end]
        gstin = _GSTIN.search(segment) or (_GSTIN.search(text) if len(shared_gstin) == 1 else None)
        period = _PERIOD.search(segment) or (next(_PERIOD.finditer(text), None) if len(shared_period) == 1 else None)
        values = {}
        for name, pattern in (("taxable", r"taxable(?:\s+value)?"), ("igst", r"igst"), ("cgst", r"cgst"), ("sgst", r"sgst|utgst")):
            m = re.search("(?:" + pattern + r")\D{0,20}?(" + _NUMBER + r")\b", segment, re.I)
            values[name] = parse_amount(m.group(1)) if m else None
        missing = [label for label, ok in (("GSTIN", gstin), ("return month", period)) if not ok] + [finance_inputs.LABELS[k] for k, v in values.items() if v is None]
        label = f"GSTR-{'3B' if role == '3b' else '1'}"
        if all(v is None for v in values.values()):
            continue  # the words GSTR-3B in a sentence that gives no figures
        if missing:
            gaps.append(f"{label}: {', '.join(missing)}")
            continue
        rows.append({"role": role, "gstin": gstin.group(1).upper(), "period": gst.parse_period(period.group(1)), **values})
    return rows, gaps


def stated_returns_table(rows: list[dict[str, Any]], role: str) -> PastedTable:
    """Return figures from a sentence as a one-table-per-role input (origin stays 'stated in your message')."""
    cols = ["GSTIN", "Return period", "Taxable value", "IGST", "CGST", "SGST"]
    return PastedTable(cols, [[r["gstin"], r["period"], str(r["taxable"]), str(r["igst"]), str(r["cgst"]), str(r["sgst"])] for r in rows if r["role"] == role],
                       label=f"GSTR-{'3B' if role == '3b' else '1'} figures stated in your message", origin=USER)


# ------------------------------------------------------------------ lease facts

LEASE_FIELDS = ("start", "end_or_term", "rent", "ibr", "timing")
_FIELD_QUESTION = {"start": "the lease start date (for example 1 April 2025)", "end_or_term": "the lease end date, or the term (for example 36 months)",
                   "rent": "the monthly rent", "ibr": "the incremental borrowing rate (IBR, % a year)", "timing": "whether rent is paid in advance or in arrears"}
_PERIOD_WORDS = (("month", r"per\s+month|a\s+month|each\s+month|every\s+month|monthly|\bp\.?\s?m\b|/\s*month"),
                 ("year", r"per\s+(?:year|annum)|a\s+year|annual(?:ly)?|yearly|\bp\.?\s?a\b|/\s*year"),
                 ("quarter", r"per\s+quarter|a\s+quarter|quarterly|each\s+quarter"))


def rent_period(text: str) -> str | None | list[str]:
    hits = [name for name, pattern in _PERIOD_WORDS if re.search(pattern, text, re.I)]
    return hits[0] if len(hits) == 1 else (hits or None)


def lease_facts(text: str, inputs: Inputs, source: str, asked: list[str] | None = None) -> tuple[list[str], list[str]]:
    """Read lease details from ``text`` into ``inputs`` and return (assumptions, ambiguities). Only what is written is recorded."""
    lease, _, assumed = finance_inputs.lease_from_text(text)
    lowered = text.casefold()
    notes: list[str] = []
    ambiguities: list[str] = []
    if lease.get("startDate"):
        inputs.state("start", lease["startDate"], source)
    if lease.get("endDate"):
        inputs.state("end_or_term", {"endDate": lease["endDate"], **({"tenureMonths": lease["tenureMonths"]} if lease.get("tenureMonths") else {})}, source)
        notes += [a for a in assumed if "months from the start date" in a]
    ibrs = {float(m) for m in re.findall(r"(?:ibr|incremental borrowing rate|discount(?:ing)? rate|borrowing rate)[^.\d]{0,20}(\d+(?:\.\d+)?)", lowered)}
    if len(ibrs) > 1:
        ambiguities.append("IBR: you gave " + " and ".join(f"{v:g}%" for v in sorted(ibrs)))
    elif lease.get("ibr") is not None:
        inputs.state("ibr", lease["ibr"], source)
    rents = {parse_amount(m) for m in re.findall(r"\b(?:rent|payment|rental)\b[^.\d₹]{0,25}(?:of|is|at|:)?\s*((?:₹|rs\.?|inr)?\s*[\d,]+(?:\.\d+)?\s*(?:lakhs?|lacs?|crores?|k)?)", lowered)}
    rents.discard(None)
    if len(rents) > 1 and not re.search(r"escalat|increase|step|hike", lowered):
        ambiguities.append("rent: you gave " + " and ".join(f"{v:,.2f}" for v in sorted(rents)))
    elif lease.get("baseRent") is not None:
        period = rent_period(text)
        amount = Decimal(str(lease["baseRent"]))
        if period == "month":
            inputs.state("rent", float(amount), source)
        elif period == "year":
            inputs.state("rent", float(round(amount / 12, 2)), source + "; yearly amount divided by 12")
            notes.append(f"The rent you gave is yearly ({amount:,.2f}); it was divided by 12 to a monthly {amount / 12:,.2f}.")
        elif period == "quarter":
            inputs.state("rent", float(round(amount / 3, 2)), source + "; quarterly amount divided by 3")
            notes.append(f"The rent you gave is quarterly ({amount:,.2f}); it was divided by 3 to a monthly {amount / 3:,.2f}.")
        elif isinstance(period, list):
            ambiguities.append("rent: you used more than one period (" + ", ".join(period) + ")")
        else:
            inputs.facts.setdefault("rent_unqualified", {"value": float(amount), "origin": USER, "source": source})
    advance, arrears = re.search(r"\badvance\b", lowered), re.search(r"\barrears?\b", lowered)
    if advance and arrears:
        ambiguities.append("payment timing: you mentioned both advance and arrears")
    elif advance or arrears or lease.get("paymentTiming"):
        inputs.state("timing", "advance" if advance else "arrears" if arrears else lease["paymentTiming"], source)
    if lease.get("escalationType") == "fixed":
        inputs.state("escalation", {"pct": lease["escalationPct"], "every": lease["escalationFreqMonths"]}, source)
    if lease.get("interestAfterPayment"):
        inputs.state("corrected_interest", True, source)
    for key, pattern in (("idc", r"initial direct costs?\D{0,15}(" + _MONEY_WORD + ")"), ("incentive", r"(?:lease )?incentives?\D{0,15}(" + _MONEY_WORD + ")")):
        m = re.search(pattern, text, re.I)
        if m and parse_amount(m.group(1)) is not None:
            inputs.state(key, float(parse_amount(m.group(1))), source)
    if "rent" not in inputs.facts and "rent_unqualified" in inputs.facts:  # "per month" / "yearly" answering "is 100,000 monthly, quarterly or yearly?"
        period = rent_period(text)
        amount = Decimal(str(inputs.facts["rent_unqualified"]["value"]))
        if period == "month":
            inputs.state("rent", float(amount), source + "; confirmed as monthly")
        elif period == "year":
            inputs.state("rent", float(round(amount / 12, 2)), source + "; yearly amount divided by 12")
            notes.append(f"The rent you gave is yearly ({amount:,.2f}); it was divided by 12 to a monthly {amount / 12:,.2f}.")
        elif period == "quarter":
            inputs.state("rent", float(round(amount / 3, 2)), source + "; quarterly amount divided by 3")
            notes.append(f"The rent you gave is quarterly ({amount:,.2f}); it was divided by 3 to a monthly {amount / 3:,.2f}.")
        if "rent" in inputs.facts:
            inputs.facts.pop("rent_unqualified", None)
    if asked and len(asked) == 1:  # a bare answer to a single question: "9", "9%", "advance", "36 months", "1 April 2025"
        bare = text.strip().strip(".")
        name = asked[0]
        if name == "ibr" and re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%?\s*(?:a year|p\.?a\.?|per annum)?\s*", bare, re.I):
            inputs.state("ibr", float(re.match(r"\s*(\d+(?:\.\d+)?)", bare).group(1)), source)
        elif name in ("rent", "rent_unqualified") and parse_amount(bare):
            inputs.state("rent", float(parse_amount(bare)), source + "; answered as a monthly rent")
            inputs.facts.pop("rent_unqualified", None)
        elif name == "timing" and re.fullmatch(r"(?i)\s*(?:paid\s+)?(?:in\s+)?(advance|arrears)\s*", bare):
            inputs.state("timing", "advance" if "adv" in bare.lower() else "arrears", source)
        elif name == "start":
            found = finance_inputs.parse_text_date(bare)
            if found:
                inputs.state("start", found.isoformat(), source)
        elif name == "end_or_term":
            m = re.fullmatch(r"(?i)\s*(\d+)\s*(years?|yrs?|months?)\s*", bare)
            if m:
                inputs.state("end_or_term", {"tenureMonths": int(m.group(1)) * (12 if m.group(2).lower().startswith("y") else 1)}, source)
            else:
                found = finance_inputs.parse_text_date(bare)
                if found:
                    inputs.state("end_or_term", {"endDate": found.isoformat()}, source)
    inputs.notes += [n for n in notes if n not in inputs.notes]
    return notes, ambiguities


def lease_missing(inputs: Inputs) -> list[str]:
    missing = [f for f in LEASE_FIELDS if f not in inputs.facts]
    if "rent" in missing and "rent_unqualified" in inputs.facts:
        missing = [("rent_unqualified" if f == "rent" else f) for f in missing]
    return missing


def question_for(missing: list[str], inputs: Inputs) -> str:
    """A short question: what is already recorded and what is still needed."""
    names = {"start": "start date", "end_or_term": "end or term", "rent": "monthly rent", "ibr": "IBR", "timing": "payment timing"}
    def show(field: str) -> str:
        value = inputs.value(field)
        if field == "end_or_term":
            return f"ends {value['endDate']}" if value.get("endDate") and not value.get("tenureMonths") else f"{value.get('tenureMonths')} months" if value.get("tenureMonths") else str(value)
        if field == "start":
            return f"starts {value}"
        if field == "rent":
            how = inputs.facts["rent"].get("source", "")
            return f"rent {value:,.2f} a month" + (" (your yearly amount ÷ 12)" if "divided by 12" in how else " (your quarterly amount ÷ 3)" if "divided by 3" in how else "")
        if field == "ibr":
            return f"IBR {value:g}%"
        return f"paid in {value}"
    have = [show(f) for f in LEASE_FIELDS if f in inputs.facts]
    asks: list[str] = []
    for f in missing:
        if f == "rent_unqualified":
            amount = inputs.value("rent_unqualified")
            asks.append(f"whether {amount:,.2f} is the rent per month, per quarter or per year")
        else:
            asks.append(_FIELD_QUESTION[f])
    head = ("So far, from your messages: " + "; ".join(have) + ". ") if have else ""
    return head + "I still need " + "; ".join(asks) + "."


def lease_from_inputs(inputs: Inputs) -> dict[str, Any]:
    """The typed lease for the ROU engine, from recorded facts only."""
    lease: dict[str, Any] = {"name": "Lease stated in chat", "startDate": inputs.value("start"), "baseRent": inputs.value("rent"), "ibr": inputs.value("ibr"),
                             "paymentTiming": inputs.value("timing"), "escalationType": "none"}
    term = inputs.value("end_or_term") or {}
    lease.update({k: v for k, v in term.items()})
    if inputs.value("escalation"):
        lease.update(escalationType="fixed", escalationPct=inputs.value("escalation")["pct"], escalationFreqMonths=inputs.value("escalation")["every"])
    if inputs.value("corrected_interest"):
        lease["interestAfterPayment"] = True
    if inputs.value("idc") is not None:
        lease["initialDirectCosts"] = inputs.value("idc")
    if inputs.value("incentive") is not None:
        lease["leaseIncentives"] = inputs.value("incentive")
    return lease


# ------------------------------------------------------------------ does a reply answer the question that was asked

def reply_answers(pending: dict[str, Any], reply: str) -> bool:
    """True when the message supplies something the pending question needs; False means it is a new request."""
    kind = pending.get("finance_kind") or pending.get("kind")
    if find_tables(reply):
        return True
    text = reply.strip()
    if not text:
        return False
    field_name = pending.get("field")
    if field_name == "table_roles":
        tables = [PastedTable.from_json(t) for t in (pending.get("hints") or {}).get("inputs", {}).get("tables", [])]
        return resolve_table_roles(pending.get("roles_for", kind), tables, text) is not None
    if kind == "rou":
        scratch = Inputs.from_json((pending.get("hints") or {}).get("inputs"))
        before = (dict(scratch.facts), dict(scratch.conflicts))
        asked = pending.get("asked") or []
        lease_facts(text, scratch, "reply", asked)
        if (scratch.facts, scratch.conflicts) != before:
            return True
        return field_name == "reporting_date" and finance_inputs.parse_text_date(text) is not None
    if kind in {"gst_1_3b"} and stated_returns(text)[0]:
        return True
    return False
