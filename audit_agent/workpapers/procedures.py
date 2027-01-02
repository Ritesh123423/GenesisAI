"""Audit procedures that apply to a kind of data, whatever the account.

Each procedure recognises a kind of data by its column headings and values, never by the name of an account:

- a ledger (dated entries with debit and credit, often a running balance),
- a schedule of items spread over time (an amount with a start and an end date: prepaid expenses, deferred
  income, amortisation, insurance, advance subscriptions),
- a listing of balances (one line per party or item, perhaps split into age bands),

and returns a ``Procedure``: a title, a table of what it worked out, and the findings an auditor would raise.
The figures are computed here, in Python, so they do not depend on the model getting arithmetic right.
"""

from __future__ import annotations

import datetime as dt
import importlib
import re
from dataclasses import dataclass, field, replace
from typing import Any

try:
    from . import asked
    from .readers import Fig, Inputs, Table, num, words as _words, _is_period_heading
except ImportError:  # inside the sandbox, next to readers.py
    import asked  # type: ignore[no-redef]
    from readers import Fig, Inputs, Table, num, words as _words, _is_period_heading

_DEBIT = re.compile(r"^\W*(debit|dr\.?|debit amount|withdrawals?|payments?|paid|outflow)\W*(amount|\(.*\))?\W*$", re.I)
_CREDIT = re.compile(r"^\W*(credit|cr\.?|credit amount|deposits?|receipts?|received|inflow)\W*(amount|\(.*\))?\W*$", re.I)
_BALANCE = re.compile(r"balance|\bbal\b|closing|unearned|deferred|unexpired|outstanding\s+as\s+(?:on|at)|carried\s+forward|c/f", re.I)
_START = re.compile(r"start|from|commenc|begin|effective|period\s+from|valid\s+from|date\s+of\s+(?:deposit|investment|placement|payment|advance|disbursement|booking|issue)|(?:deposit|investment|placement|disbursement|booking|issue|policy)\s+date|inception", re.I)
_END = re.compile(r"\bend\b|end\s*date|expir|till|upto|up\s*to|valid\s+(?:till|to)|matur(?:ity|es|ing)|due\s+date|to\s+date|period\s+to|^\W*to\W*$|\bto\W*$|renewal\s+date", re.I)
_AMOUNT = re.compile(r"amount|gross|cost|value|premium|paid|invoice|bill", re.I)
_MONTHLY = re.compile(r"monthly|per\s+month|p\.?m\.?\b", re.I)
_BAND = re.compile(r"\d+\s*(?:-|to|–)\s*\d+\s*(?:days?|months?|years?|yrs?)|(?:more|less|over|above|under|beyond)\s+th[ae]n\s+\d+|"
                   r"\bnot\s+due\b|>\s*\d+|<\s*\d+|^\W*\d{1,3}\s*(?:-|to|–)\s*\d{1,4}\W*$|^\W*(?:above|over|beyond)\s+\d{1,4}\W*$", re.I)
_MONEY_WORDS = re.compile(r"\b(?:amounts?|amt|inr|rs|rupees)\b\.?|₹|[().:/]", re.I)
_TEXTY = re.compile(r"narration|particular|description|details|remarks?|party|name|account|ledger", re.I)


def _bare(name: str) -> str:
    """A heading without its unit and the word amount: "Withdrawal Amt" -> "Withdrawal", "Amount (Rs.) Dr." -> "Dr"."""
    return re.sub(r"\s+", " ", _MONEY_WORDS.sub(" ", name)).strip()


def _is_debit(name: str) -> bool:
    return bool(_DEBIT.search(name) or _DEBIT.search(_bare(name)))


def _is_credit(name: str) -> bool:
    return bool(_CREDIT.search(name) or _CREDIT.search(_bare(name)))


# What the general reviews carry out, by kind (pieces of work as asked.TOPICS names them).
# A review whose tests depend on what the listing holds says for itself which it made.
_COVERS = {"listing": ("negative_balances",), "matching": ("bank_reconciliation", "unmatched"), "reconciliation": ("unmatched",), "trial balance": ("tally",)}


class Finding(str):
    """A finding that belongs to one piece of work: left out when a request asks for other pieces only."""
    about = ""


class Absent(str):
    """A reason in ``Procedure.unable`` that means the file holds nothing this check is about (a register without an ESI column),
    as against something that is there and could not be tested."""


def _on(piece: str, text: str) -> Finding:
    found = Finding(text)
    found.about = piece
    return found


class Traced(list):
    """A row of a result that remembers which rows of the client's file its figures come from."""
    src = ""


def _seen_in(t: Any, records: Any = None) -> str:
    """"ledger.xlsx › March, row 12", or the range when it is many rows; every record of the listing when none is given."""
    numbers = sorted({r["_row"] for r in (t.records if records is None else [records] if isinstance(records, dict) else records)})
    if not numbers:
        return f"{t.source} › {t.name}"
    if len(numbers) == 1:
        return f"{t.source} › {t.name}, row {numbers[0]}"
    listed = ", ".join(map(str, numbers)) if len(numbers) <= 6 and numbers[-1] - numbers[0] >= len(numbers) else f"{numbers[0]} to {numbers[-1]}"
    return f"{t.source} › {t.name}, rows {listed}"


def _traced(values: list[Any], *where: str) -> Traced:
    out = Traced(values)
    out.src = "; ".join(dict.fromkeys(w for w in where if w))
    return out


def _row(values: list[Any], t: Any, records: Any = None) -> Traced:
    return _traced(values, _seen_in(t, records))


EXCEPTION_COLUMNS = ["What is wrong", "Item", "Shown", "Worked out", "Difference"]


@dataclass
class Procedure:
    """What one audit procedure found: shown in a working paper by ``b.procedure(p)``."""
    kind: str                      # "ledger", "schedule", "listing", "agreement"
    title: str
    source: str                    # the listing it was performed on
    columns: list[str]
    rows: list[Any]             # each row is a list; Traced ones also know their source
    findings: list[str] = field(default_factory=list)
    figures: dict[str, Any] = field(default_factory=dict)   # key results, e.g. {"closing": Fig}
    money_columns: list[int] = field(default_factory=list)
    agent: str = ""                # the audit agent that performed it (see TEAM)
    covers: tuple = ()             # the pieces of work (asked.TOPICS) this really carries out
    unable: dict[str, str] = field(default_factory=dict)    # pieces it could not carry out on this listing, and why
    basis: str = ""                # the rule, law or method the figures rest on
    limits: list[str] = field(default_factory=list)   # what of that rule or law is not confirmed: shown on the paper as a limitation
    only_if_asked: bool = False    # a check of its own subject, left out of a working paper that does not ask for it
    clear: str = ""                # what to say when it found nothing wrong
    answer: str = ""               # a result that is not a matter to follow up ("the debits and credits agree")
    exceptions: list[Any] = field(default_factory=list)   # every single exception (EXCEPTION_COLUMNS), where the findings name only the first few
    table: Any = field(default=None, repr=False, compare=False)  # the listing or statement it was performed on

    def __post_init__(self) -> None:
        self.covers = tuple(self.covers) or _COVERS.get(self.kind, ())

    @property
    def about(self) -> str:
        """The words that name what this was performed on: its listing, and what the rows of the result stand for."""
        at = self.columns.index("What for") if "What for" in self.columns else None
        return " ".join([self.title, self.source, *dict.fromkeys(str(r[at]) for r in self.rows if at is not None and len(r) > at)])

    def __repr__(self) -> str:
        return f"Procedure({self.kind}: {self.title}; {len(self.rows)} rows; {len(self.findings)} findings)"


# ------------------------------------------------------------------ recognising columns

_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _year(text: str) -> int:
    return int(text) + (2000 if len(text) == 2 else 0)


def _date(value: Any) -> dt.date | None:
    """A date however the client wrote it: a real date, 05/03/2026, 05-03-26, 05.03.2026, 2026-03-05, 05-Mar-26,
    5 March 2026, March 5, 2026, with or without a time after it."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str) or not 6 <= len(value.strip()) <= 40:
        return None
    text = re.sub(r"(?:\s+|T)\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\s*[ap]m|Z|[+-]\d{2}:?\d{2})?\s*$", "", value.strip(), flags=re.I)
    try:
        m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2}|\d{4})", text)
        if m:
            return dt.date(_year(m.group(3)), int(m.group(2)), int(m.group(1)))
        m = re.fullmatch(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})", text)
        if m:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?[\s./-]*([a-z]{3})[a-z]*\.?[\s./,-]*(\d{2}|\d{4})", text, re.I)
        if m and m.group(2).casefold() in _MONTHS:
            return dt.date(_year(m.group(3)), _MONTHS[m.group(2).casefold()], int(m.group(1)))
        m = re.fullmatch(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", text, re.I)
        if m and m.group(1).casefold() in _MONTHS:
            return dt.date(int(m.group(3)), _MONTHS[m.group(1).casefold()], int(m.group(2)))
    except ValueError:
        return None
    return None


def _date_columns(t: Table) -> list[str]:
    out = []
    for name in t.columns:
        values = [r[name] for r in t.records if r[name] not in (None, "")]
        if values and sum(_date(v) is not None for v in values) >= 0.6 * len(values):
            out.append(name)
    return out


def _numbers(t: Table, name: str) -> list[float]:
    return [num(r[name]) for r in t.records if num(r[name]) is not None]


def _is_amounts(t: Table, name: str) -> bool:
    values = [r[name] for r in t.records if r[name] not in (None, "")]
    return bool(values) and sum(num(v) is not None for v in values) >= 0.6 * len(values)


def _first(t: Table, pattern: re.Pattern, among: list[str] | None = None, last: bool = False) -> str | None:
    names = [n for n in (among if among is not None else t.columns) if pattern.search(n)]
    return (names[-1] if last else names[0]) if names else None


_CODE = re.compile(r"[A-Za-z]{0,6}[-/_.]?\d[\w/.-]{0,18}")


def _label(t: Table, record: dict) -> str:
    """How an auditor names a row: its description, with its code or number in front when the listing has one."""
    cells = [(n, str(record[n]).strip()) for n in t.columns if t.kinds.get(n) == "text" and isinstance(record[n], str)
             and record[n].strip() and _date(record[n]) is None]
    if not cells:
        return f"row {record['_row']}"
    codes = [(n, x) for n, x in cells if _CODE.fullmatch(x) and " " not in x]
    names = [(n, x) for n, x in cells if (n, x) not in codes and re.search(r"[A-Za-z]", x)]
    names.sort(key=lambda c: (not _TEXTY.search(c[0]), not " " in c[1], -len(c[1])))
    if not names:
        return cells[0][1][:90]
    name = names[0][1]
    code = next((x for _, x in codes if x.casefold() not in name.casefold()), "")
    return f"{code} {name}"[:90] if code else name[:90]


def _fig(t: Table, record: dict, name: str) -> Fig | None:
    value = num(record[name])
    if value is None:
        return None
    from openpyxl.utils import get_column_letter
    return Fig(value, f"{t.source} › {t.name}!{get_column_letter(t.positions[name] + 1)}{record['_row']}", name)


# A title cell that only names the cell beside it ("Statement Period" | 01/03/2026 to 31/03/2026).
_LABEL_ONLY = re.compile(r"^\W*(?:a/?c|account|statement|report|customer|print(?:ed)?|branch|currency|ifsc\w*|period|from|to|date|page)?\s*(?:name|no|number|period|id|code|date|on|from|to|type)?\W*$", re.I)


def _name(t: Table) -> str:
    """What the listing is, from its title lines: the line that says what it is rather than whose it is."""
    lines = [x for x in getattr(t, "titles", [t.title]) if x and len(x) <= 120 and not _LABEL_ONLY.match(x)]
    telling = [x for x in lines if re.search(r"register|ledger|listing|schedule|statement|ageing|aging|book|balance|"
                                             r"salary|payroll|stock|inventory|sales|purchase|summary|details|report", x, re.I)]
    return (telling or lines[1:] or [t.name.strip()])[0]


def _close(a: float, b: float, tolerance: float = 1.0) -> bool:
    return abs(a - b) <= tolerance


def _money(x: float) -> str:
    return f"{x:,.2f}"


# ------------------------------------------------------------------ ledger

def ledger_review(t: Table, period_end: dt.date | None = None, period_start: dt.date | None = None) -> Procedure | None:
    """Opening, debits, credits and closing of a ledger account; its running balance worked out again; entries
    outside the period, without narration, or entered twice; the largest entries."""
    debit = next((n for n in t.columns if _is_debit(n) and _is_amounts(t, n)), None)
    credit = next((n for n in t.columns if _is_credit(n) and _is_amounts(t, n)), None)
    if not debit or not credit:
        return None
    dates = _date_columns(t)
    date = dates[0] if dates else None
    if not date:
        return None  # debits and credits without dates: a trial balance, not a ledger
    def follows(column, up, down):
        """How many rows move ``column`` by exactly ``up`` − ``down``: the mark of a running balance."""
        hits, previous = 0, None
        for r in t.records:
            value = num(r[column])
            if value is None:
                continue
            if previous is not None and _close(value, previous + (num(r[up]) or 0) - (num(r[down]) or 0)):
                hits += 1
            previous = value
        return hits

    filled = lambda n: sum(num(r[n]) is not None for r in t.records) >= 0.5 * max(1, len(t.records))
    balance = next((n for n in t.columns if _BALANCE.search(n) and n not in (debit, credit) and filled(n)), None)
    if balance is None:  # the running balance under a heading of its own: found by how it moves, not by its name
        moving = [(max(follows(n, debit, credit), follows(n, credit, debit)), n) for n in t.columns
                  if n not in (debit, credit) and t.kinds.get(n) == "number" and filled(n)]
        best = max(moving, default=(0, None))
        if best[1] and best[0] >= max(2, 0.6 * (len(t.records) - 1)):
            balance = best[1]
    if balance:  # which column adds to the balance: in a cash book receipts do, in a bank statement deposits do
        if follows(balance, credit, debit) > follows(balance, debit, credit):
            debit, credit = credit, debit
    if period_start is None:
        title = " ".join(str(v) for v in [t.title] if v)
        m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})\s*(?:to|-|–)", title)
        if m:
            period_start = dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    is_opening = lambda r: bool(re.search(r"\bopening\b|\bb/?f\b|brought\s+forward", " ".join(
        str(v) for k, v in r.items() if k != "_row" and isinstance(v, str)), re.I))
    openings = [r for r in t.records if is_opening(r)]
    entries = [r for r in t.records if not is_opening(r)]
    opening = sum((num(r[debit]) or 0) - (num(r[credit]) or 0) for r in openings)
    if openings and balance and not opening and num(openings[0][balance]) is not None:
        opening = num(openings[0][balance])  # an opening line that shows only the balance
    if not openings and balance and t.records:
        first = t.records[0]
        opening = (num(first[balance]) or 0) - (num(first[debit]) or 0) + (num(first[credit]) or 0)
    total_dr = sum(num(r[debit]) or 0 for r in entries)
    total_cr = sum(num(r[credit]) or 0 for r in entries)
    closing = opening + total_dr - total_cr
    findings: list[str] = []
    singles: list[list[Any]] = []
    entered = lambda r: (num(r[debit]) or 0) or -(num(r[credit]) or 0)
    rows: list[list[Any]] = [_row(["Opening balance", opening], t, openings or t.records[:1]), _row([f"Add: {debit} during the period", total_dr], t, entries),
                             _row([f"Less: {credit} during the period", -total_cr], t, entries), _row(["Closing balance worked out", closing], t)]
    figures: dict[str, Any] = {"opening": opening, "debits": total_dr, "credits": total_cr, "closing": closing,
                               "debit": debit, "credit": credit, "date": date, "balance": balance}
    if balance:
        stated = [num(r[balance]) for r in t.records if num(r[balance]) is not None]
        if stated:
            rows.append(_row(["Closing balance shown in the ledger", stated[-1]], t, [r for r in t.records if num(r[balance]) is not None][-1]))
            figures["closing_shown"] = stated[-1]
            if not _close(stated[-1], closing):
                findings.append(f"The ledger's last balance is {_money(stated[-1])}, but opening {_money(opening)} plus debits "
                                f"{_money(total_dr)} less credits {_money(total_cr)} is {_money(closing)} "
                                f"(difference {_money(stated[-1] - closing)}).")
        previous, broken = None, []
        for r in t.records:
            value = num(r[balance])
            if value is None:
                continue
            if previous is not None:
                expected = previous + (num(r[debit]) or 0) - (num(r[credit]) or 0)
                if not _close(value, expected):
                    broken.append((r["_row"], value, expected))
                    singles.append(_row(["The running balance does not follow from the entry", _label(t, r), value, expected, value - expected], t, r))
            previous = value
        if broken:
            findings.append(f"The running balance does not follow from the entries on {len(broken)} row(s), first at row "
                            f"{broken[0][0]}: shown {_money(broken[0][1])}, worked out {_money(broken[0][2])}.")
    for total in t.total_rows:  # the ledger's own closing or total line
        shown_dr, shown_cr = num(total.get(debit)), num(total.get(credit))
        if shown_dr is not None and shown_cr is not None:
            with_opening = (total_dr + max(opening, 0), total_cr + max(-opening, 0))
            if not ((_close(shown_dr, total_dr) or _close(shown_dr, with_opening[0])) and
                    (_close(shown_cr, total_cr) or _close(shown_cr, with_opening[1]))):
                singles += [_row([f"Total line: {c}", _label(t, total), shown, added, shown - added], t, total) for c, shown, added in ((debit, shown_dr, total_dr), (credit, shown_cr, total_cr))]
                findings.append(f"The ledger's total line (row {total['_row']}) shows debits {_money(shown_dr)} and credits "
                                f"{_money(shown_cr)}; the entries add up to {_money(total_dr)} and {_money(total_cr)}.")
    for note in t.notes:
        if "no description" in note:
            findings.append(f"{note}. Check what this amount is (a balance carried down, perhaps) and that it agrees.")
    if date:
        outside = [r for r in entries if _date(r[date]) and ((period_end and _date(r[date]) > period_end) or
                                                            (period_start and _date(r[date]) < period_start))]
        if outside:
            listed = ", ".join(f"row {r['_row']} {_date(r[date]):%d/%m/%Y}" for r in outside[:5])
            singles += [_row([f"Dated {_date(r[date]):%d/%m/%Y}, outside the period", _label(t, r), entered(r), None, None], t, r) for r in outside]
            findings.append(_on("cut_off", f"{len(outside)} entr{'y is' if len(outside) == 1 else 'ies are'} dated outside the period "
                                           f"({listed}): check cut-off."))
    unnarrated = [r for r in entries if _label(t, r).startswith("row ") and ((num(r[debit]) or 0) or (num(r[credit]) or 0))]
    if unnarrated:
        listed = ", ".join(f"row {r['_row']}: {_money((num(r[debit]) or 0) or (num(r[credit]) or 0))}" for r in unnarrated[:5])
        singles += [_row(["No party or narration", _label(t, r), entered(r), None, None], t, r) for r in unnarrated]
        findings.append(f"{len(unnarrated)} entr{'y has' if len(unnarrated) == 1 else 'ies have'} no party or narration ({listed}).")
    seen: dict[tuple, list[int]] = {}
    for r in entries:
        amount = (num(r[debit]) or 0) or -(num(r[credit]) or 0)
        if amount:
            seen.setdefault((_date(r[date]) if date else None, round(amount, 2), _label(t, r)), []).append(r["_row"])
    twice = [(k, v) for k, v in seen.items() if len(v) > 1]
    if twice:
        singles += [_traced(["The same date, amount and narration more than once", k[2], k[1], None, None], _seen_in(t, [{"_row": n} for n in v])) for k, v in twice]
        findings.append(f"{len(twice)} entr{'y appears' if len(twice) == 1 else 'ies appear'} more than once with the same date, "
                        f"amount and narration (rows {', '.join('/'.join(map(str, v)) for _, v in twice[:5])}).")
    largest = sorted(entries, key=lambda r: -max(abs(num(r[debit]) or 0), abs(num(r[credit]) or 0)))[:10]
    rows.append(["", None])
    rows.append(["Largest entries", None])
    for r in largest:
        amount = (num(r[debit]) or 0) or -(num(r[credit]) or 0)
        when = f"{_date(r[date]):%d/%m/%Y} " if date and _date(r[date]) else ""
        rows.append(_row([f"{when}{_label(t, r)}", amount], t, r))
    period = f"{period_start:%d/%m/%Y} to {period_end:%d/%m/%Y}" if period_start and period_end else ""
    return Procedure("ledger", f"Ledger review: {_name(t)}", t.name, ["Particulars", "Amount"], rows, findings,
                     figures, [2], exceptions=singles, covers=("cut_off",) if period else (), clear=f"Every entry is dated within {period}." if period else "",
                     unable={} if period else {"cut_off": "the file does not say which period it covers"})


# ------------------------------------------------------------------ schedule spread over time

def _days(a: dt.date, b: dt.date) -> int:
    return (b - a).days + 1


def schedule_review(t: Table, as_at: dt.date | None) -> Procedure | None:
    """Each item spread from a start to an end date, its balance at the period end worked out straight-line and
    compared with the schedule; items past their end date still carrying a balance; items not yet started."""
    dates = _date_columns(t)
    start = next((n for n in dates if _START.search(n)), None)
    end = next((n for n in dates if _END.search(n) and n != start), None)
    if not start or not end or not as_at:
        return None
    amounts = [n for n in t.columns if _is_amounts(t, n)]
    candidates = [n for n in amounts if _AMOUNT.search(n) and not _BALANCE.search(n) and not _MONTHLY.search(n)
                  and not re.search(r"revers|amorti|written|charged|opening|short|long", n, re.I)]
    # the amount being spread is the column filled in for the most items (a "gross" column is often left blank)
    amount = max(candidates, key=lambda n: (sum(1 for r in t.records if num(r[n])), -t.positions[n]), default=None)
    if not amount:
        return None
    monthly = next((n for n in amounts if _MONTHLY.search(n)), None)
    balances = [n for n in amounts if _BALANCE.search(n)]
    balance = balances[-1] if balances else None   # the right-most balance column is the latest period
    rows, findings = [], []
    expected_total = shown_total = 0.0
    expired, future, differ, rate, monthly_basis = [], [], [], [], []
    singles: list[list[Any]] = []
    month_total = 0.0
    period_start = None
    order = sorted(candidates, key=lambda n: (-sum(1 for r in t.records if num(r[n])), t.positions[n]))
    for r in t.records:
        s, e = _date(r[start]), _date(r[end])
        if not s or not e or e < s:
            continue
        total_days = _days(s, e)
        filled = [n for n in order if num(r[n])]
        if not filled:
            continue
        months = max(1, round(total_days / 30.4375))
        pace = num(r[monthly]) if monthly else None   # the amount this item is spread from: the one its monthly charge fits
        used = min(filled, key=lambda n: abs(num(r[n]) - pace * months)) if pace else filled[0]
        a = num(r[used])
        left = 0 if as_at >= e else total_days if as_at < s else (e - as_at).days
        expected = a * left / total_days
        # The same, charging a whole month in the month the item starts (as many schedules do)
        charged = min(months, max(0, (as_at.year - s.year) * 12 + as_at.month - s.month + 1))
        by_month = a * (months - charged) / months
        shown = num(r[balance]) if balance else None
        expected_total += expected
        month_total += by_month
        shown_total += shown or 0
        label = _label(t, r)
        rows.append(_row([label, f"{s:%d/%m/%Y}", f"{e:%d/%m/%Y}", *[_fig(t, r, n) for n in order],
                          used if len(order) > 1 else None, expected, by_month,
                          _fig(t, r, balance) if balance else None,
                          (shown - expected) if shown is not None else None], t, r))
        tolerance = max(1.0, float(months), abs(a) * 0.001)  # rounding of a monthly charge, not a difference
        if shown is not None and not _close(shown, expected, tolerance):
            if _close(shown, by_month, tolerance):
                monthly_basis.append((r["_row"], label, shown, expected))
            else:
                differ.append((r["_row"], label, shown, expected, by_month))
                singles.append(_row(["The balance fits neither a day basis nor whole months", label, shown, expected, shown - expected], t, r))
        if e < as_at and shown and abs(shown) > 1:
            expired.append((r["_row"], label, e, shown))
            singles.append(_row([f"Ended on {e:%d/%m/%Y} but still carries a balance", label, shown, 0.0, shown], t, r))
        if s > as_at:
            future.append((r["_row"], label, s))
            singles.append(_row([f"Starts on {s:%d/%m/%Y}, after the period", label, shown, None, None], t, r))
        if pace and e >= (period_start or as_at.replace(year=as_at.year - 1)):  # items still running in the period
            if not _close(pace * months, a, max(1.0, abs(a) * 0.02)):
                rate.append((r["_row"], label, pace, a / months))
                singles.append(_row(["The monthly charge does not spread the amount over the period", label, pace, (a or 0) / months, pace - (a or 0) / months], t, r))
    if not rows:
        return None
    if differ:
        findings.append(f"{len(differ)} item(s) carry a balance that neither a day basis nor a whole-month basis gives at "
                        f"{as_at:%d/%m/%Y} (together {_money(sum(x[2] - x[3] for x in differ))} against the day basis): "
                        + "; ".join(f"row {x[0]} {x[1][:50]}: shown {_money(x[2])}, worked out {_money(x[3])} "
                                    f"(whole months {_money(x[4])})" for x in sorted(differ, key=lambda x: -abs(x[2] - x[3]))[:6])
                        + ". Obtain the invoice or policy and correct the balance.")
    if monthly_basis:
        findings.append(f"{len(monthly_basis)} item(s) are charged a whole month in the month they start; on a day basis "
                        f"their balance would be {_money(sum(x[3] - x[2] for x in monthly_basis))} higher. A method "
                        "difference, not an error, if the policy is applied consistently.")
    if expired:
        findings.append(f"{len(expired)} item(s) ended before {as_at:%d/%m/%Y} but still carry a balance: "
                        + "; ".join(f"row {x[0]} {x[1][:50]} (ended {x[2]:%d/%m/%Y}, balance {_money(x[3])})" for x in expired[:5])
                        + ". These should have been charged off.")
    if future:
        findings.append(f"{len(future)} item(s) start after {as_at:%d/%m/%Y}: "
                        + "; ".join(f"row {x[0]} {x[1][:50]} (from {x[2]:%d/%m/%Y})" for x in future[:5]) + ".")
    if rate:
        findings.append(f"{len(rate)} item(s) are charged at a monthly rate that does not spread the amount over its period: "
                        + "; ".join(f"row {x[0]} {x[1][:50]}: {_money(x[2])} a month, the amount over the period gives "
                                    f"{_money(x[3])}" for x in rate[:5]) + ".")
    rows.append(_row(["Total", None, None, *[None] * len(order), None, expected_total, month_total, shown_total if balance else None,
                      (shown_total - expected_total) if balance else None], t))
    if len(order) == 1:
        rows = [_traced(r[:4] + r[5:], r.src) for r in rows]
    columns = ["Particulars", f"From ({start})", f"To ({end})", *order, *(["Spread from"] if len(order) > 1 else []), f"Balance worked out at {as_at:%d/%m/%Y} (days)", "Worked out (whole months)",
               f"{balance} (per schedule)" if balance else "Per schedule", "Difference"]
    openings = [n for n in amounts if re.search(r"opening", n, re.I)]
    figures = {"worked_out": expected_total, "by_month": month_total, "balance_column": balance,
               "shown": float(t.total(balance)) if balance else None,        # the whole column, dated items or not
               "opening": float(t.total(openings[-1])) if openings else None, "opening_column": openings[-1] if openings else None}
    first_money = 4 + len(order) + (len(order) > 1)
    return Procedure("schedule", f"Recalculation of {_name(t)} to {as_at:%d/%m/%Y}", t.name, columns, rows, findings,
                     figures, list(range(4, 4 + len(order))) + [first_money + i for i in range(4)], exceptions=singles)


# ------------------------------------------------------------------ listing of balances

def _band_start(name: str) -> float | None:
    """Where an age band starts, in days: "Not due" -1, "0-30 days" 0, "31-60" 31, ">365" or "More than 365" 365,
    "1-2 years" 365."""
    text = name.casefold()
    if re.search(r"not\s+(?:yet\s+)?due", text):
        return -1
    scale = 365 if re.search(r"years?|yrs?", text) else 30 if re.search(r"months?", text) else 1
    m = re.search(r"(?:more|over|above|beyond|greater)\s+(?:th[ae]n\s+)?(\d+)|>\s*=?\s*(\d+)", text)
    if m:
        return float(m.group(1) or m.group(2)) * scale
    m = re.search(r"<\s*=?\s*(\d+)|(?:less|under|below|upto|up\s+to|within)\s+(?:th[ae]n\s+)?(\d+)", text)
    if m:
        return 0.0
    m = re.search(r"(\d+)\s*(?:-|to|–)\s*\d+", text)
    return float(m.group(1)) * scale if m else None


def listing_review(t: Table) -> Procedure | None:
    """The balance of a listing in total and by its bands (an ageing), the largest items, and items on the wrong side."""
    numbers = [n for n in t.columns if t.kinds.get(n) == "number"]
    bands = [n for n in numbers if _BAND.search(n)]
    balance = next((n for n in numbers if n not in bands and re.search(r"net|balance|total|outstanding|due|amount", n, re.I)),
                   None)
    if not balance or len(t.records) < 3 or _date_columns(t) and not bands:
        return None
    total = t.total(balance)
    rows: list[list[Any]] = [_row([f"Balance ({balance})", total], t)]
    findings: list[str] = []
    singles: list[list[Any]] = []
    if bands:
        split = sum(float(t.total(b)) for b in bands)
        for b in bands:
            rows.append(_row([f"  {b}", t.total(b)], t))
        rows.append(_row(["  Total of the bands", split], t))
        if not _close(split, float(total)):
            findings.append(f"The bands add up to {_money(split)}, but the balance is {_money(total)} (difference "
                            f"{_money(split - float(total))}).")
        old = [b for b in bands if re.search(r"(?:more|over|above|beyond)\s+th[ae]n|\b(?:1[89]\d|[2-9]\d\d)\b", b, re.I)]
        if old and float(total):
            share = sum(float(t.total(b)) for b in old) / float(total)
            rows.append(_row(["  Share in the oldest bands", f"{share:.2%}"], t))
        start = {b: _band_start(b) for b in bands}
        oldest = [b for b in bands if start[b] is not None and start[b] >= max(180, max(v for v in start.values() if v is not None))]
        if oldest:  # parties whose balance is all, or nearly all, in the oldest band: recoverability and provision
            stuck = [r for r in t.records if (num(r[balance]) or 0) > 0
                     and sum(num(r[b]) or 0 for b in oldest) >= 0.9 * num(r[balance])]
            singles += [_row([f"All or nearly all of the balance is in {', '.join(oldest)}", _label(t, r), num(r[balance]), None, None], t, r) for r in stuck]
            if stuck:
                findings.append(f"{len(stuck)} part{'y has' if len(stuck) == 1 else 'ies have'} all or nearly all of the balance "
                                f"in {', '.join(oldest)}, together {_money(sum(num(r[balance]) for r in stuck))}: " + "; ".join(
                                    f"{_label(t, r)[:50]} {_money(num(r[balance]))}" for r in sorted(stuck, key=lambda r: -num(r[balance]))[:8])
                                + ". Consider recoverability and the provision for doubtful debts.")
    negative = [r for r in t.records if (num(r[balance]) or 0) < 0 and not _DEDUCTION.search(_label(t, r))]
    singles += [_row(["The balance is on the other side", _label(t, r), num(r[balance]), None, None], t, r) for r in negative]
    if negative:
        findings.append(f"{len(negative)} item(s) have a balance on the other side, together {_money(sum(num(r[balance]) for r in negative))}; "
                        "largest: " + "; ".join(f"{_label(t, r)[:50]} {_money(num(r[balance]))}"
                                                for r in sorted(negative, key=lambda r: num(r[balance]))[:5]) + ".")
    rows.append(["", None])
    rows.append(["Largest balances", None])
    for r in t.largest(balance, 10):
        rows.append(_row([f"  {_label(t, r)}", _fig(t, r, balance)], t, r))
    return Procedure("listing", f"Review of {_name(t)}", t.name, ["Particulars", "Amount"], rows, findings,
                     {"balance": total}, [2], exceptions=singles)


# ------------------------------------------------------------------ arithmetic and consistency of any listing

_ID = re.compile(r"\b(no\.?|number|code|id|ref|reference|invoice|bill|voucher|serial|sr|s\.?\s*no)\b", re.I)
# "No. of shares", "Bill amount", "Invoice value": a count or an amount, not an identifier
_NOT_ID = re.compile(r"\b(?:no\.?|number)\s+of\b|amount|value|amt|total|qty|quantity|shares|units|rs\.?|inr|tax", re.I)
_NOT_SIGNED = re.compile(r"difference|variance|diff\b|change|net\s+movement|gain|loss|profit|adjust", re.I)
_AGE_DATE = re.compile(r"last|movement|receipt|due|invoice|bill|grn|issue|advance|since|outstanding\s+from|date\s+of\s+advance", re.I)


def _number_of(row: dict[str, Any]) -> Any:
    """The row of the client's sheet a line of the matrix below was read from."""
    return row["_record"].get("_row")


def _matrix(t: Table, columns: list[str]) -> list[dict[str, float]]:
    out = []
    for r in t.records:
        row = {c: (num(r[c]) or 0.0) for c in columns}
        row["_record"] = r
        out.append(row)
    return out


def _relations(t: Table, columns: list[str]) -> list[dict]:
    """Relations that hold between the amount columns in most rows: c = a ± b (± …), c = a × b, c = a × b / 100,
    c = k × a. Found from the data itself; the rows where a relation fails are the exceptions."""
    from itertools import combinations, product
    rows = _matrix(t, columns)
    columns = [c for c in columns if any(r[c] for r in rows)]  # a column that is always empty relates to nothing
    kept, twins = [], []
    for c in columns:  # a column that repeats another (a copy, or this period's opening = last period's closing)
        active = lambda k: [r for r in rows if r[c] or r[k]]
        twin = next((k for k in kept if sum(_close(r[c], r[k]) for r in active(k)) >= 0.95 * max(1, len(active(k)))), None)
        if twin is None:
            kept.append(c)
        elif not all(_close(r[c], r[twin]) for r in active(twin)):
            twins.append((c, twin))  # equal nearly everywhere (CGST and SGST): where they differ is a finding
            kept.append(c)
    columns = kept
    if len(rows) < 4 or len(columns) < 2:
        return []
    sample = rows[:60]  # enough rows to see a relation; every row is tested once it is found
    import time as _time
    deadline = _time.time() + 4.0
    place = {c: t.positions[c] for c in columns}
    basis: list[dict[str, float]] = []  # the linear relations accepted so far, reduced, to drop ones they imply

    def reduce(vector: dict[str, float]) -> dict[str, float]:
        v = dict(vector)
        for pivot_row in basis:
            pivot = next(iter(pivot_row))
            if abs(v.get(pivot, 0)) > 1e-12:
                factor = v[pivot] / pivot_row[pivot]
                for c, x in pivot_row.items():
                    v[c] = v.get(c, 0) - factor * x
        return {c: x for c, x in v.items() if abs(x) > 1e-6 * max(1.0, max(abs(y) for y in vector.values()))}

    def holds(target, fn, sources):
        good = bad = 0
        for r in sample:
            if not r[target] and not any(r[x] for x in sources):
                continue
            expected = fn(r)
            if _close(r[target], expected, max(1.0, abs(r[target]) * 1e-6)):
                good += 1
            else:
                bad += 1
                if bad > 15 and bad > good:
                    break  # clearly not this relation
        return good, bad

    # 1. Candidates for every column, scored on a sample of rows.
    pool = []
    for target in reversed(columns):
        if _time.time() > deadline:
            break
        # the columns a figure is worked out from sit near it (a wide schedule repeats its pattern period by period)
        others = sorted((c for c in columns if c != target and abs(place[c] - place[target]) <= 8),
                        key=lambda c: place[c])
        if sum(1 for r in sample if r[target]) < 3:
            continue
        candidates = []
        for a, b in combinations(others, 2):
            candidates.append(((a, b), f"{a} × {b}", lambda r, a=a, b=b: r[a] * r[b], None))
            candidates.append(((a, b), f"{a} × {b} / 100", lambda r, a=a, b=b: r[a] * r[b] / 100, None))
        for size in (2, 3):
            for group in combinations(others, size):
                for signs in product((1, -1), repeat=size - 1):
                    signs = (1,) + signs
                    text = " ".join(("+ " if sg > 0 else "− ") + c for sg, c in zip(signs, group))[2:]
                    candidates.append((group, text, lambda r, g=group, sg=signs: sum(x * r[c] for x, c in zip(sg, g)),
                                       {target: 1.0, **{c: -x for x, c in zip(signs, group)}}))
        for size in range(4, min(6, len(others)) + 1):  # a roll-forward: opening + provided − utilised − reversed
            for begin in range(0, len(others) - size + 1):
                group = tuple(others[begin:begin + size])
                for signs in product((1, -1), repeat=size - 1):
                    signs = (1,) + signs
                    if all(x > 0 for x in signs):
                        continue  # an all-plus run is tried below
                    text = " ".join(("+ " if sg > 0 else "− ") + c for sg, c in zip(signs, group))[2:]
                    candidates.append((group, text, lambda r, g=group, sg=signs: sum(x * r[c] for x, c in zip(sg, g)),
                                       {target: 1.0, **{c: -x for x, c in zip(signs, group)}}))
        for c, twin in twins:  # tested only where both carry a figure: a nil one is "not yet", not a difference
            if target == c:
                candidates.append(((twin,), twin, lambda r, k=twin, c=c: r[k] if r[k] and r[c] else r[c],
                                   {target: 1.0, twin: -1.0}))
        row_of = [c for c in columns if c != target]  # side-by-side columns anywhere in the listing (age bands)
        for size in range(4, min(10, len(row_of)) + 1):
            for begin in range(0, len(row_of) - size + 1):
                group = tuple(row_of[begin:begin + size])
                candidates.append((group, " + ".join(group), lambda r, g=group: sum(r[c] for c in g),
                                   {target: 1.0, **{c: -1.0 for c in group}}))
        for a in others:  # a fixed share of another column (PF at 12% of basic)
            ratios = sorted(r[target] / r[a] for r in sample if r[a] and r[target])
            if len(ratios) >= 4:
                k = ratios[len(ratios) // 2]
                if k and not _close(k, 1.0, 1e-9) and abs(k) < 1e6:
                    candidates.append(((a,), f"{k:.4g} × {a}", lambda r, a=a, k=k: k * r[a], {target: 1.0, a: -k}))
        for order_, (group, text, fn, vector) in enumerate(candidates):
            good, bad = holds(target, fn, group)
            if good >= 3 and good >= 0.75 * (good + bad):
                pool.append((good, -order_, target, group, text, fn, vector))

    # 2. Each candidate tested on every row; the strongest accepted first, and one is kept only if it adds something
    #    and does not fail where the relations already accepted hold (a coincidence of empty cells would).
    def test(target, group, fn):
        good, bad = 0, []
        for r in rows:
            if not r[target] and not any(r[x] for x in group):
                continue
            expected = fn(r)
            if _close(r[target], expected, max(1.0, abs(r[target]) * 1e-6)):
                good += 1
            else:
                bad.append(r)
        return good, bad, {id(r): expected for r in bad for expected in [fn(r)]}

    share = 0.75 if len(rows) <= 12 else 0.9
    found: list[dict] = []

    def accept(target, group, text, fn, vector) -> None:
        cols = frozenset((target,) + tuple(group))
        if vector is None and any(cols == x["columns"] for x in found):
            return
        if vector is not None and not reduce(vector):
            return  # implied by the relations already found
        good, bad, expected = test(target, group, fn)
        counted = [r for r in bad if _number_of(r) not in t.corrected_rows]   # one corrected figure must not make a rule of the listing disappear
        active = good + len(counted)  # rows that carry figures: a nil line neither keeps nor breaks a relation
        share = 0.75 if active <= 20 else 0.85 if active <= 40 else 0.9
        if good < 3 or good < share * active:
            return
        failed = {id(r) for r in bad}
        # every term must carry the relation where it matters: on the rows where it is a real amount, the relation
        # holds (a sum that "holds" only because a column is empty, or within rounding, is a coincidence)
        material = lambda r, c: abs(r[c]) > 1.0 + 1e-6 * abs(r[target])
        terms = [list(group)] if vector is None else [[c] for c in group]
        for term in terms + [[target]]:
            where = [r for r in rows if all(material(r, c) for c in term) and _number_of(r) not in t.corrected_rows]
            if len(where) < 2 or sum(id(r) not in failed for r in where) < share * len(where):
                return
        if vector is not None:
            if len(group) > 1 and any(x["linear"] and cols < x["columns"] for x in found):
                return  # the same sum with a term left out
            coefficient = {c: -vector[c] for c in group}
            held = [r for r in rows if id(r) not in failed and (r[target] or any(r[x] for x in group))]
            from itertools import combinations as _comb
            drops = [d for k in range(1, len(group)) for d in _comb(group, k)] if len(group) <= 3 else [(c,) for c in group]
            for drop in drops:  # every term must be needed: without it the relation must stop holding somewhere
                still = sum(1 for r in held if _close(r[target], fn(r) - sum(coefficient[c] * r[c] for c in drop),
                                                      max(1.0, abs(r[target]) * 1e-6)))
                if still >= len(held) - 1:
                    return
        related = [x for x in found if x["columns"] & cols]
        if related:
            fine = [r for r in counted if all(id(r) not in x["failed"] for x in related)]
            if len(fine) > max(2, 0.01 * len(rows)):
                return  # fails on rows that every related relation explains: a coincidence
        if vector is not None:
            basis.append(reduce(vector))
        found.append({"target": target, "formula": text, "columns": cols, "good": good, "failed": {id(r) for r in bad},
                      "linear": vector is not None,
                      "exceptions": [(r["_record"], r[target], expected[id(r)]) for r in bad]})

    deferred = []
    for item in sorted(pool, key=lambda x: (-x[0], -x[1])):
        if len(found) >= 10 or _time.time() > deadline + 4:
            break
        _, _, target, group, text, fn, vector = item
        if any(x["target"] == target for x in found):
            deferred.append(item)  # a column already explained waits until every other has had its turn
            continue
        accept(target, group, text, fn, vector)
    for _, _, target, group, text, fn, vector in deferred:
        if len(found) >= 10 or _time.time() > deadline + 4:
            break
        accept(target, group, text, fn, vector)
    # a sum that leaves a term out gives way to the full sum that holds on more rows
    return [x for x in found if not any(y is not x and y["linear"] and x["linear"] and x["columns"] < y["columns"]
                                        and len(y["exceptions"]) < len(x["exceptions"]) for y in found)]


def _explain(t: Table, column: str, difference: float, below: int) -> str:
    """What a total's difference is made of: figures in the same column that are not records (above the headings,
    rows without a description), alone or together."""
    from itertools import combinations
    grid = getattr(t, "grid", None)
    if grid is None:
        return ""
    c = t.positions[column]
    records = {r["_row"] for r in t.records} | {x["_row"] for x in t.total_rows}
    outside = [(n + 1, num(row[c])) for n, row in enumerate(grid[:below - 1])
               if c < len(row) and num(row[c]) and n + 1 not in records and n + 1 != t.header_row]
    for k in (1, 2, 3):
        for group in combinations(outside[:12], k):
            if _close(sum(v for _, v in group), difference):
                where = "; ".join(f"row {n} ({_money(v)}" + (", above the headings)" if n < t.header_row else ", a row with "
                                                            "no description)") for n, v in group)
                return f"the total also takes in {where}"
    left = [(r["_row"], num(r[column])) for r in t.records if num(r[column]) and r["_row"] < below]
    for k in (1, 2):
        if k == 2 and len(left) > 80:
            break
        for group in combinations(left, k):
            if _close(sum(v for _, v in group), -difference):
                return "the total leaves out " + " and ".join(f"row {n} ({_money(v)})" for n, v in group)
    for i in range(len(left)):  # a SUM range that stops short, or starts late
        for j in range(i + 1, len(left) + 1):
            if (i == 0 or j == len(left)) and j - i > 2 and _close(sum(v for _, v in left[i:j]), -difference):
                return f"the total leaves out rows {left[i][0]} to {left[j - 1][0]} (its range stops short or starts late)"
    return ""


_LESS = re.compile(r"^\s*(?:less\b|\(-\)|-\s|minus\b|deduct)", re.I)
_UNHEADED = re.compile(r"Column [A-Z]{1,3}(?: \(\d+\))?")
# Lines that are deductions by nature, so a negative amount on them is expected
_DEDUCTION = re.compile(r"^\W*(?:less\b|\(-\)|-\s|minus\b)|disposal|deletion|written\s+off|write[- ]off|impairment|allowance|"
                        r"depreciation|amorti[sz]ation|current\s+maturit|net\s+exposure|reversal|"
                        r"credit\s+note|excess|refund|return|discount|adjust", re.I)


def _ways_to_total(t: Table, c: str, section: list[dict], above: list[dict], subtotals: list[dict]) -> list[float]:
    """The sums a total line may rightly be: its section, everything above, the subtotals above, each of these with
    the "Less:" lines taken off rather than added, and the block under the last sub-heading (a row with no amount in
    this column), which is how notes stacked on one sheet are totalled."""
    value = lambda r: num(r[c]) or 0
    signed = lambda r: -abs(value(r)) if _LESS.search(_label(t, r)) else value(r)
    ways = [sum(map(value, section)), sum(map(value, above)), sum(num(x.get(c)) or 0 for x in subtotals),
            sum(map(signed, section)), sum(map(signed, above))]
    for rows in (section, above):
        breaks = [i for i, r in enumerate(rows) if num(r[c]) is None]
        for i in breaks[-6:]:
            block = rows[i + 1:]
            if block:
                ways += [sum(map(value, block)), sum(map(signed, block))]
    if section:  # the net lines without a description under each item ("cost, less impairment, net")
        first, last = section[0]["_row"], section[-1]["_row"] + 1
        start = max((x["_row"] for x in subtotals), default=0)
        lead = next((n for n in t.columns if t.kinds.get(n) == "text"), None)  # the description column
        blank = [r for r in section if lead and r.get(lead) in (None, "") or (isinstance(r.get(lead), str) and not r[lead].strip())]
        nets = [num(x.get(c)) for x in getattr(t, "unlabelled", []) + blank if start < x["_row"] <= last and num(x.get(c))]
        ways += _subset_sums(nets)  # some net lines are steps on the way to another (cost, net, less, net again)
    ways += _subset_sums([num(x.get(c)) for x in subtotals[-8:] if num(x.get(c))])  # a total of the totals of its parts
    return ways


def _subset_sums(values: list[float], most: int = 8) -> list[float]:
    """Every sum of some of these amounts (at most ``most`` of them, so it stays quick and does not agree by chance)."""
    if not values or len(values) > most:
        return [sum(values)] if values else []
    sums = {0.0}
    for v in values:
        sums |= {x + v for x in sums}
    return sorted(sums - {0.0})


def _numbering(t: Table, rows: list, findings: list, twice: list | None = None, numeric: bool = False,
               tested: list | None = None, singles: list | None = None) -> list:
    """Reference numbers (invoice, voucher, folio): one used twice, and gaps in a series with one prefix. Returns the
    rows that share a reference."""
    twice = list(twice or [])
    found = []
    ids = [c for c in t.columns if _ID.search(c) and not _NOT_ID.search(c)
           and (t.kinds.get(c) == "text" or numeric and t.kinds.get(c) in ("number", "code"))]
    for c in ids:
        values = [str(int(num(r[c])) if t.kinds.get(c) in ("number", "code") and num(r[c]) is not None else r[c]).strip()
                  for r in t.records if r[c] not in (None, "")]
        if len(set(values)) >= 0.9 * len(values) >= 3:
            counts: dict[str, list[int]] = {}
            for r in t.records:
                if r[c] not in (None, ""):
                    counts.setdefault(str(r[c]).strip(), []).append(r["_row"])
            found += [v for v in counts.values() if len(v) > 1 and v not in twice and v not in found]
            numbered = [(m.group(1), int(m.group(2))) for v in values for m in [re.fullmatch(r"(.*?)(\d+)", v)] if m]
            if len(numbered) >= 0.9 * len(values) and len({p for p, _ in numbered}) == 1:
                series = sorted(n for _, n in numbered)
                missing = [n for n in range(series[0], series[-1] + 1) if n not in set(series)]
                if tested is not None and len(missing) <= max(10, len(series) // 5):
                    tested.append(c)
                if missing and len(missing) <= max(10, len(series) // 5):
                    prefix = numbered[0][0]
                    rows.append(_row([f"Numbered series in {c}: {prefix}{series[0]} to {prefix}{series[-1]}", len(series), len(missing)], t))
                    if singles is not None:
                        singles += [_row([f"Missing from the series in {c}", f"{prefix}{n}", None, None, None], t) for n in missing]
                    findings.append(_on("missing_numbers", f"{len(missing)} number(s) are missing from the series in {c}: "
                                        + ", ".join(f"{prefix}{n}" for n in missing[:15]) + ". Obtain the cancelled or "
                                        "missing documents."))
    return found


def _value_below_cost(t: Table, amounts: list[str], rows: list, findings: list, singles: list) -> None:
    """A carrying cost with a market, fair, realisable or recoverable value beside it: items whose value is well below
    cost (investments, inventory at the lower of cost and net realisable value, assets for impairment)."""
    costs = [c for c in amounts if re.search(r"\bcost\b|book\s+value|carrying", c, re.I) and not re.search(r"opening|rate|unit", c, re.I)]
    values = [c for c in amounts if re.search(r"market|fair|\bnav\b|realis|realiz|recoverable|quoted", c, re.I)
              and not re.search(r"rate|per\s+unit|unit\s+price|\bnav\b\s*(?:per|\(|$)", c, re.I)]
    for cost in costs[-1:]:
        for value in values[-1:]:
            below = [r for r in t.records if (num(r[cost]) or 0) > 0 and num(r[value]) is not None
                     and num(r[value]) < 0.8 * num(r[cost])]
            rows.append(_row([f"{value} against {cost}", len(t.records) - len(below), len(below)], t))
            singles += [_row([f"{value} more than 20% below {cost}", _label(t, r), num(r[value]), num(r[cost]), (num(r[value]) or 0) - (num(r[cost]) or 0)], t, r) for r in below]
            if below:
                findings.append(f"{len(below)} item(s) have {value} more than 20% below {cost}, together "
                                f"{_money(sum(num(r[cost]) - num(r[value]) for r in below))}: " + "; ".join(
                                    f"{_label(t, r)[:40]} cost {_money(num(r[cost]))}, value {_money(num(r[value]))}"
                                    for r in below[:6]) + ". Consider a provision for diminution or a write-down.")


_FORMATS = [  # identifiers with a published structure
    (re.compile(r"\bgstin\b|\bgst\s*(?:no|number|regn)", re.I), "GSTIN",
     re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]")),
    (re.compile(r"\bpan\b", re.I), "PAN", re.compile(r"[A-Z]{5}\d{4}[A-Z]")),
    (re.compile(r"\bifsc\b", re.I), "IFSC", re.compile(r"[A-Z]{4}0[A-Z0-9]{6}")),
]


def _identifier_formats(t: Table, rows: list, findings: list, singles: list) -> None:
    """GSTIN, PAN and IFSC values that do not have the published structure, or are missing."""
    for c in t.columns:
        for heading, name, shape in _FORMATS:
            if not heading.search(c) or t.kinds.get(c) != "text":
                continue
            given = [(r, re.sub(r"\s+", "", str(r[c] or "")).upper()) for r in t.records]
            wrong = [(r, v) for r, v in given if v and not shape.fullmatch(v)]
            blank = [r for r, v in given if not v]
            if len(wrong) + len(blank) >= len(given) / 2:
                break  # a column of something else that happens to share the name
            rows.append(_row([f"{name} format in {c}", len(given) - len(wrong) - len(blank), len(wrong) + len(blank)], t))
            singles += [_row([f"{name} not in the valid format: {str(r[c]).strip()}", _label(t, r), None, None, None], t, r) for r, _ in wrong]
            singles += [_row([f"No {name}", _label(t, r), None, None, None], t, r) for r in blank]
            if wrong:
                findings.append(f"{len(wrong)} {name}(s) in {c} are not in the valid format: " + "; ".join(
                    f"{_label(t, r)[:40]} ({str(r[c]).strip()})" for r, _ in wrong[:6]) + ".")
            if blank:
                findings.append(f"{len(blank)} row(s) have no {name} in {c}: " + "; ".join(
                    _label(t, r)[:40] for r in blank[:6]) + ".")
            break


def _accrual_by_days(t: Table, amounts: list[str], as_at: dt.date | None,
                     period_start: dt.date | None) -> tuple[str, int, list] | None:
    """Interest (or any charge at a rate) that accrues by the days held: amount × rate% × days / 365, the days running
    from the start (or the period's first day) to the end (or the period end, whichever is first). Found only when it
    holds on most rows; the rows where it fails are the exceptions."""
    if not as_at:
        return None
    starts = [c for c in _date_columns(t) if _START.search(c) and not _date(c)]
    ends = [c for c in _date_columns(t) if _END.search(c) and not _date(c)]
    rates = [c for c in amounts if re.search(r"rate|%|roi|interest\s+p\.?a", c, re.I) and not re.search(r"amount|accru", c, re.I)]
    accrued = [c for c in amounts if re.search(r"interest|accru|income|charge", c, re.I) and c not in rates]
    bases = [c for c in amounts if c not in rates and c not in accrued]
    if not (starts and rates and accrued and bases):
        return None
    begin = period_start or as_at.replace(year=as_at.year - 1) + dt.timedelta(days=1)
    best = None
    for start, rate, target, base in [(a, b, c, d) for a in starts for b in rates for c in accrued for d in bases]:
        for from_period in (True, False):
            good, bad = 0, []
            for r in t.records:
                d0, amount, pct, shown = _date(r[start]), num(r[base]), num(r[rate]), num(r[target])
                if not (d0 and amount and pct) or shown is None:
                    continue
                d1 = min((_date(r[e]) for e in ends if _date(r[e])), default=as_at)
                d1 = min(d1, as_at)
                first = max(d0, begin) if from_period else d0
                days = max(0, (d1 - first).days)
                expected = amount * pct / 100 * days / 365
                if _close(shown, expected, max(2.0, abs(expected) * 0.005)):
                    good += 1
                else:
                    bad.append((r, shown, expected))
            if good >= 3 and good >= 0.6 * (good + len(bad)) and (best is None or good > best[1]):
                text = f"{base} × {rate} × days from {'the later of ' + start + ' and ' + f'{begin:%d/%m/%Y}' if from_period else start}" \
                       f" to {('the earlier of ' + ' / '.join(ends) + ' and ') if ends else ''}{as_at:%d/%m/%Y} / 365"
                best = (f"{target} = {text}", good, bad)
    return best


def consistency_review(t: Table, as_at: dt.date | None, period_start: dt.date | None = None,
                       ledger: bool = False) -> Procedure | None:
    """Every row's arithmetic (the relations its columns keep), the listing's own total row, items entered twice,
    gaps in a numbered series, amounts on the wrong side, and dates outside the period or long without movement."""
    amounts = [n for n in t.columns if t.kinds.get(n) == "number" and _is_amounts(t, n)
               and not (_ID.search(n) and not _NOT_ID.search(n))]
    headed = [n for n in amounts if not _UNHEADED.fullmatch(n)]
    if len(headed) >= 2:  # a column without a heading next to headed ones is a side working, not part of the listing
        amounts = headed
    # A note to the accounts (its amount columns are periods: "As at 31 March 2026", "2024-25") repeats its line
    # labels year by year and carries "Less:" lines: only its arithmetic and totals are tested.
    periods = sum(bool(_is_period_heading(n)) for n in amounts)
    note = periods >= 2 and periods >= 0.6 * len(amounts)
    if len(t.records) < 3:
        return None
    rows: list[list[Any]] = []
    findings: list[str] = []
    singles: list[list[Any]] = []  # every exception, where a finding names only the first few
    tested: list[str] = []         # numbered series looked through for gaps
    covers: list[str] = []         # the pieces of work really tested on this listing
    if ledger:  # the Ledger agent has checked a ledger's arithmetic, duplicates and cut-off: only its numbering here
        _numbering(t, rows, findings, numeric=True, singles=singles)
        return Procedure("consistency", f"Numbering of {_name(t)}", t.name, ["Check", "Rows agreeing", "Rows not agreeing"],
                         rows, findings, {}, [], covers=("missing_numbers",), exceptions=singles) if findings else None
    accrual = _accrual_by_days(t, amounts, as_at, period_start)
    if accrual:
        text, good, bad = accrual
        rows.append(_row([text, good, len(bad)], t))
        singles += [_row([f"{text.split(' = ')[0]} does not accrue by the days held", _label(t, r), v, e, v - e], t, r) for r, v, e in bad]
        if bad:
            findings.append(f"{text.split(' = ')[0]} does not accrue by the days held on {len(bad)} row(s): " + "; ".join(
                f"{_label(t, r)[:45]} (row {r['_row']}): shown {_money(v)}, worked out {_money(e)}" for r, v, e in bad[:5])
                + ". Check the dates used for the accrual (a deposit that matured, or one placed during the year).")
    for rel in _relations(t, amounts)[:8]:
        bad = rel["exceptions"]
        rows.append(_row([f"{rel['target']} = {rel['formula']}", rel["good"], len(bad)], t))
        singles += [_row([f"{rel['target']} is not {rel['formula']}", _label(t, r), v, e, v - e], t, r) for r, v, e in bad]
        if bad:
            findings.append(_on("totals", f"{rel['target']} is not {rel['formula']} on {len(bad)} row(s): " + "; ".join(
                f"{_label(t, r)[:45]} (row {r['_row']}): shown {_money(v)}, worked out {_money(e)}" for r, v, e in bad[:5]) + "."))
    previous_total = 0
    for total in t.total_rows:  # each total line against its own section, all the rows above, or the subtotals above
        section = [r for r in t.records if previous_total < r["_row"] < total["_row"]]
        above = [r for r in t.records if r["_row"] < total["_row"]]
        subtotals = [x for x in t.total_rows if x["_row"] < total["_row"]]
        previous_total = total["_row"]
        wrong = []
        for c in amounts:
            shown = num(total.get(c))
            if shown is None or re.fullmatch(r"Column [A-Z]{1,3}", c):
                continue  # a column without a heading is a side working, not part of the listing
            if not any(_close(shown, w) for w in _ways_to_total(t, c, section, above, subtotals) if w or not shown):
                wrong.append((c, shown, sum(num(r[c]) or 0 for r in section)))
        rows.append(_row([f"The listing's total line (row {total['_row']}) against its rows", len(amounts) - len(wrong), len(wrong)], t, [*section, total]))
        singles += [_row([f"The total line does not add up: {c}", _label(t, total), shown, added, shown - added], t, total) for c, shown, added in wrong]
        for c, shown, added in wrong:
            why = _explain(t, c, shown - added, total["_row"])
            findings.append(_on("totals", f"The total line (row {total['_row']}) shows {c} {_money(shown)}; the rows it totals add up to "
                                f"{_money(added)} (difference {_money(shown - added)})" + (f": {why}" if why else "") + "."))
    fields = [c for c in t.columns]
    seen: dict[tuple, list[int]] = {}
    for r in t.records:
        key = tuple(str(r[c]) for c in fields)
        if any(r[c] not in (None, "", 0) for c in amounts):
            seen.setdefault(key, []).append(r["_row"])
    twice = [v for v in seen.values() if len(v) > 1]
    if t.total_rows and amounts:
        covers.append("totals")
    twice += _numbering(t, rows, findings, twice=twice, tested=tested, singles=singles)
    if tested:
        covers.append("missing_numbers")
    if note:
        twice = []
    rows.append(_row(["Entries appearing more than once", len(t.records), len(twice)], t))
    if twice:
        own = {r["_row"]: r for r in t.records}
        singles += [_traced(["The same entry or number more than once", _label(t, own[v[0]]), None, None, None], _seen_in(t, [{"_row": n} for n in v])) for v in twice]
        findings.append(_on("general", f"{len(twice)} entr{'y appears' if len(twice) == 1 else 'ies appear'} more than once (rows "
                            + ", ".join("/".join(map(str, v)) for v in twice[:8]) + "): check for double entry."))
    unsaid = note
    for c in amounts:
        values = [num(r[c]) for r in t.records if num(r[c])]
        negative = [] if note else [r for r in t.records if (num(r[c]) or 0) <= -1 and not _DEDUCTION.search(_label(t, r))]
        if values and negative and len(negative) <= max(2, 0.1 * len(values)) and len(negative) < len(values) / 2 \
                and not _NOT_SIGNED.search(c):
            singles += [_row([f"Negative {c}", _label(t, r), num(r[c]), None, None], t, r) for r in negative]
            findings.append(_on("negative_balances", f"{len(negative)} row(s) have a negative {c}: " + "; ".join(
                f"{_label(t, r)[:45]} {_money(num(r[c]))}" for r in negative[:5]) + "."))
        elif negative:
            unsaid = True  # negatives are usual in this column: they are not reported, so this does not cover them
    if amounts and not unsaid:
        covers.append("negative_balances")
    _value_below_cost(t, amounts, rows, findings, singles)
    _identifier_formats(t, rows, findings, singles)
    heading = " ".join(getattr(t, "titles", [t.title]))
    covers_period = bool(re.search(r"\bto\b|\bfor the\b|register|during|book|ledger|journal|day\s*book", heading, re.I)) and \
        not re.search(r"as\s+(on|at)|outstanding|ageing|aging|balance", heading, re.I)
    for c in _date_columns(t):
        if _date(c):
            continue  # a heading that is itself a date is a period column, not dates of entries
        stamped = [(r, _date(r[c])) for r in t.records if _date(r[c])]
        if as_at and _AGE_DATE.search(c) and not re.search(r"invoice|bill", c, re.I) or \
                as_at and re.search(r"last|movement", c, re.I):
            old = [(r, d) for r, d in stamped if (as_at - d).days > 365]
            if old:
                value = next((a for a in reversed(amounts) if re.search(r"value|amount|balance|total|cost", a, re.I)), None)
                worth = sum(num(r[value]) or 0 for r, _ in old) if value else None
                singles += [_row([f"{c} {d:%d/%m/%Y}, more than a year before the period end", _label(t, r), num(r[value]) if value else None, None, None], t, r) for r, d in old]
                findings.append(f"{len(old)} item(s) have a {c} more than a year before {as_at:%d/%m/%Y}"
                                + (f", together {_money(worth)} of {value}" if worth is not None else "") + ": "
                                + "; ".join(f"{_label(t, r)[:40]} ({d:%d/%m/%Y})" for r, d in old[:5])
                                + ". Consider whether they are slow-moving or need a provision.")
        elif as_at and _START.search(c) and not _END.search(c):
            # an item started long ago that had no movement at all this year (work-in-progress that has stalled,
            # an advance not recovered): only where the listing shows the year's movements
            moves = [a for a in amounts if re.search(r"addition|during|provided|utili[sz]|capitali[sz]|interest|paid|payment|"
                                                     r"recover|given|received|charge|depreciation|amorti|movement|incurred|revers|written|expensed|"
                                                     r"utilised|current\s+year", a, re.I)]
            # still carried at the end: the last balance column (a schedule over several years has one a year)
            held = [a for a in amounts if a not in moves and _BALANCE.search(a)][-1:]
            stalled = [(r, d) for r, d in stamped if (as_at - d).days > 365 and moves
                       and not any(abs(num(r[a]) or 0) >= 1 for a in moves)
                       and any(abs(num(r[a]) or 0) >= 1 for a in (held or [a for a in amounts if a not in moves]))]
            if stalled and len(stalled) < len(stamped):
                singles += [_row([f"{c} {d:%d/%m/%Y} and no movement in the year", _label(t, r), num(r[held[0]]) if held else None, None, None], t, r) for r, d in stalled]
                findings.append(f"{len(stalled)} item(s) have a {c} more than a year before {as_at:%d/%m/%Y} and no movement "
                                f"in the year ({', '.join(moves)} all nil): " + "; ".join(
                                    f"{_label(t, r)[:40]} ({d:%d/%m/%Y})" for r, d in stalled[:6])
                                + ". Ask why they have not moved (stalled, impaired, or not recoverable).")
        elif as_at and covers_period and not _START.search(c) and not _END.search(c) and not _date(c):
            begin = period_start or as_at.replace(year=as_at.year - 1) + dt.timedelta(days=1)
            outside = [(r, d) for r, d in stamped if d > as_at or d < begin]
            if len(outside) <= 0.5 * len(stamped):
                covers.append("cut_off")
            if outside and len(outside) <= 0.5 * len(stamped):
                singles += [_row([f"{c} {d:%d/%m/%Y}, outside the period", _label(t, r), None, None, None], t, r) for r, d in outside]
                findings.append(_on("cut_off", f"{len(outside)} row(s) have a {c} outside {begin:%d/%m/%Y} to {as_at:%d/%m/%Y}: "
                                    + "; ".join(f"row {r['_row']} ({d:%d/%m/%Y})" for r, d in outside[:5]) + ". Check cut-off."))
    if not rows:
        return None
    return Procedure("consistency", f"Arithmetic and consistency of {_name(t)}", t.name,
                     ["Check", "Rows agreeing", "Rows not agreeing"], rows, findings, {}, [], covers=tuple(dict.fromkeys(covers)), exceptions=singles)


# ------------------------------------------------------------------ trial balance

def trial_balance_review(t: Table) -> Procedure | None:
    """Debit and credit columns without dates: the totals must agree."""
    debit = next((n for n in t.columns if re.search(r"^\W*(debit|dr)\b", n, re.I) and _is_amounts(t, n)), None)
    credit = next((n for n in t.columns if re.search(r"^\W*(credit|cr)\b", n, re.I) and _is_amounts(t, n)), None)
    if not debit or not credit or _date_columns(t):
        return None
    dr, cr = float(t.total(debit)), float(t.total(credit))
    rows = [_row([f"Total of {debit}", t.total(debit)], t), _row([f"Total of {credit}", t.total(credit)], t), _row(["Difference", dr - cr], t)]
    singles: list[list[Any]] = []
    findings = [] if _close(dr, cr) else [f"It does not tally: the debits ({_money(dr)}) and credits ({_money(cr)}) differ by {_money(dr - cr)}; "
                                          f"the {'debits' if dr > cr else 'credits'} are more."]
    both = [r for r in t.records if num(r[debit]) and num(r[credit])]
    if both:
        findings.append(f"{len(both)} account(s) show both a debit and a credit: " + "; ".join(_label(t, r)[:45] for r in both[:5]) + ".")
        singles += [_row(["Both a debit and a credit", _label(t, r), num(r[debit]), num(r[credit]), None], t, r) for r in both]
    suspense = [r for r in t.records if re.search(r"suspense|difference\s+in|unreconciled|unidentified|un-?allocated", _label(t, r), re.I)
                and ((num(r[debit]) or 0) or (num(r[credit]) or 0))]
    for r in suspense:
        singles.append(_row(["Suspense or unidentified balance", _label(t, r), (num(r[debit]) or 0) or -(num(r[credit]) or 0), None, None], t, r))
        findings.append(f"{_label(t, r)} carries {_money((num(r[debit]) or 0) or (num(r[credit]) or 0))}: find out what it is "
                        "and clear it.")
    covers: tuple[str, ...] = ("tally",)
    basis = ""
    judged = [(r, _usual_side(t, r)) for r in t.records if (num(r[debit]) or 0) or (num(r[credit]) or 0)]
    if judged and sum(side is not None for _, side in judged) >= 0.5 * len(judged):
        covers = ("tally", "wrong_side")
        open_ones = [_label(t, r) for r, side in judged if side is None]
        basis = "Sides judged by each account's group or name" + (f"; not judged: {', '.join(open_ones[:8])}{' and others' if len(open_ones) > 8 else ''}" if open_ones else "") + "."
        for r, side in judged:
            net = (num(r[debit]) or 0) - (num(r[credit]) or 0)
            if side and (net > 0) != (side == "debit"):
                singles.append(_row([f"On the {'debit' if net > 0 else 'credit'} side; normally a {side} balance", _label(t, r), net, None, None], t, r))
                text = (f"{_label(t, r)} is on the {'debit' if net > 0 else 'credit'} side ({_money(abs(net))}); "
                        f"{_group_of(t, r) or 'accounts of this kind'} normally {'has' if _group_of(t, r) else 'have'} a {side} balance.")
                findings.append(_on("wrong_side", text) if _close(dr, cr) else text)  # when it does not tally, these are where to look
    if not _close(dr, cr):
        findings += _difference_leads(t, debit, credit, dr - cr)
    return Procedure("trial balance", f"Agreement of {_name(t)}", t.name, ["Particulars", "Amount"], rows, findings,
                     {"debits": dr, "credits": cr}, [2], covers=covers, exceptions=singles,
                     basis=basis, answer=f"The debits and credits agree: {_money(dr)} on each side." if _close(dr, cr) else "",
                     clear="No account is on the side opposite to its kind." if "wrong_side" in covers else "")


_SIDES = [  # the side an account of this kind normally has; the first words that fit decide
    (None, r"suspense|branch|head\s+office|inter[\s-]*unit|duties\s*(?:&|and)\s*taxes|profit\s*(?:&|and)\s*loss|rounding|difference|stock[\s-]*in[\s-]*trade\s+adj|"
           r"current\s+accounts?\s+of\s+partners?|deferred\s+tax|gain|exchange"),
    ("credit", r"accumulated\s+(?:dep|amort)|(?:dep\w*|amorti[sz]ation)\s+(?:reserve|fund|provision)|provision|allowance\s+for|discounts?\s+received|purchase\s+returns?|returns?\s+outward"),
    ("debit", r"drawings|sales\s+returns?|returns?\s+inward|discounts?\s+allowed|preliminary\s+expens|calls?\s+in\s+arrears"),
    ("debit", r"\badvances?\s+(?:to|given|paid)|\bprepaid|\bdeposits?\s+(?:with|given|paid)|receivables?|\bdebtors?\b|input\s+(?:tax\s+)?credit|\bassets?\b|\binvestments?\b|"
              r"\binventor(?:y|ies)\b|\bstock\b|\bcash\s+(?:in|on|at)\b|\bcash[\s-]*in[\s-]*hand|\bexpen(?:se|ses|diture)\b|\bpurchases?\b|\bloans?\s+(?:and|&)\s+advances?\b"),
    ("credit", r"payables?|\bcreditors?\b|liabilit|\bcapital\b|\bequity\b|\breserves?\b|\bsurplus\b|borrowings?|\bloans?\b|\bincomes?\b|\brevenues?\b|\bsales\b|\boverdraft\b|"
               r"\bcash\s+credit\b|\badvances?\s+(?:from|received)|\bdeposits?\s+(?:from|received)|retained\s+earnings"),
    ("debit", r"\bsalar|\bwages\b|\brent\b(?!\s+(?:received|income))|\bpower\b|\brepairs?\b|\bfreight\b|\bconsum|\bfees?\b(?!\s+(?:received|income))|\bmachinery\b|\bbuildings?\b|\bfurniture\b|"
              r"\bvehicles?\b|\bcomputers?\b|\bland\b|\bplant\b|\bdepreciation\b|\btravel|\bprinting\b|\btelephone\b|\binsurance\b"),
]
_CONTRA = re.compile(r"accumulated\s+(?:dep|amort)|(?:dep\w*|amorti[sz]ation)\s+(?:reserve|fund|provision)|provision\s+for\s+(?:doubtful|bad|dep|dimin|obsol)|allowance\s+for|"
                     r"drawings|returns?\b|discounts?\s+(?:received|allowed)|calls?\s+in\s+arrears|^\W*less\b", re.I)


def _group_of(t: Table, r: dict) -> str:
    c = next((c for c in t.columns if t.kinds.get(c) == "text" and re.search(r"\bgroup\b|\bcategory\b|\bclass\b|\bnature\b|\bhead\b|\bunder\b|\btype\b", c, re.I)), None)
    return str(r[c]).strip() if c and r.get(c) not in (None, "") else ""


def _usual_side(t: Table, r: dict) -> str | None:
    """The side of the trial balance an account normally stands on: by its group, except for accounts set against their group."""
    name, group = _label(t, r), _group_of(t, r)
    for text in ([name] if _CONTRA.search(name) else [group, name] if group else [name]):
        for side, words in _SIDES:
            if re.search(words, text, re.I):
                return side
    return None


def _difference_leads(t: Table, debit: str, credit: str, difference: float) -> list[str]:
    """Where an auditor looks first for a difference: an entry of the same amount, half of it on the wrong side, two digits exchanged."""
    out, whole = [], abs(round(difference, 2))
    side = debit if difference > 0 else credit
    exact = [r for r in t.records if any(_close(abs(num(r[c]) or 0), whole, 0.01) for c in (debit, credit))]
    half = [r for r in t.records if _close(num(r[side]) or 0, whole / 2, 0.01)]
    if exact:
        out.append(f"The difference equals the balance of {'; '.join(_label(t, r) for r in exact[:3])}: see whether it was left out or entered once too often.")
    if half:
        out.append(f"Half the difference equals the balance of {'; '.join(_label(t, r) for r in half[:3])}: see whether it is on the wrong side.")
    if not exact and not half and whole == int(whole) and int(whole) % 9 == 0:
        swapped = []
        for r in t.records:
            for c, sign in ((debit, 1), (credit, -1)):
                v = num(r[c])
                if not v or v != int(v):
                    continue
                digits = str(int(abs(v)))
                for i in range(len(digits) - 1):
                    other = int(digits[:i] + digits[i + 1] + digits[i] + digits[i + 2:])
                    if digits[i] != "0" and digits[i + 1] != "0" and _close(sign * (abs(v) - other), difference, 0.01):
                        swapped.append(f"{_label(t, r)} ({_money(abs(v))} for {_money(other)})")
        out.append("The difference divides by 9, which happens when two digits are exchanged"
                   + (f". Accounts where that would explain it, to be checked with the ledger: {'; '.join(swapped[:6])}." if 0 < len(swapped) <= 6 else "; compare the balances with the ledger."))
    return out


# ------------------------------------------------------------------ the same entries in two books (bank reconciliation)

def matching(data: Inputs, done: list[Procedure]) -> list[Procedure]:
    """Two ledgers of the same account (a bank book and its bank statement): each entry matched to the other by
    amount within a few days; what is left on either side reconciles the two balances."""
    ledgers = [p for p in done if p.kind == "ledger"]
    out = []
    tables = {t.name: t for t in data.tables}
    for i, a in enumerate(ledgers):
        for b in ledgers[i + 1:]:
            ta, tb = a.table or tables[a.source], b.table or tables[b.source]
            fa, fb = a.figures, b.figures

            def entries(t, f):
                return [(r, _date(r[f["date"]]), (num(r[f["debit"]]) or 0) - (num(r[f["credit"]]) or 0)) for r in t.records
                        if _date(r[f["date"]]) and ((num(r[f["debit"]]) or 0) or (num(r[f["credit"]]) or 0))]
            ea, eb = entries(ta, fa), entries(tb, fb)
            amounts_a = {round(abs(x), 2) for _, _, x in ea}
            common = sum(1 for _, _, x in eb if round(abs(x), 2) in amounts_a)
            if common < 0.5 * min(len(ea), len(eb)):
                continue  # not the same account
            na, nb = _told_apart(ta, tb)
            used, only_a = set(), []
            for r, d, x in ea:
                hit = next((k for k, (r2, d2, y) in enumerate(eb) if k not in used and _close(abs(x), abs(y), 0.01)
                            and abs((d2 - d).days) <= 7), None)
                if hit is None:
                    only_a.append((r, d, x))
                else:
                    used.add(hit)
            only_b = [e for k, e in enumerate(eb) if k not in used]
            ca, cb = fa.get("closing_shown", fa["closing"]), fb.get("closing_shown", fb["closing"])
            rows = [_row([f"Balance per {na}", ca], ta)]
            rows += [_row([f"  In {na} only: {d:%d/%m/%Y} {_label(ta, r)[:50]}", -x], ta, r) for r, d, x in only_a]
            rows += [_row([f"  In {nb} only: {d:%d/%m/%Y} {_label(tb, r)[:50]}", y], tb, r) for r, d, y in only_b]
            worked = ca - sum(x for _, _, x in only_a) + sum(y for _, _, y in only_b)
            both = (_seen_in(ta), _seen_in(tb))
            rows += [_traced([f"Balance per {nb} worked out", worked], *both), _row([f"Balance per {nb} as shown", cb], tb),
                     _traced(["Unexplained difference", cb - worked], *both)]
            findings = []
            if only_a:
                findings.append(f"{len(only_a)} entr{'y' if len(only_a) == 1 else 'ies'} of {na} "
                                f"{'is' if len(only_a) == 1 else 'are'} not in {nb}, "
                                f"together {_money(sum(x for _, _, x in only_a))}: " + "; ".join(
                                    f"{d:%d/%m/%Y} {_label(ta, r)[:40]} {_money(x)}" for r, d, x in only_a[:6]) + ".")
            if only_b:
                findings.append(f"{len(only_b)} entr{'y' if len(only_b) == 1 else 'ies'} of {nb} "
                                f"{'is' if len(only_b) == 1 else 'are'} not in {na}, "
                                f"together {_money(sum(y for _, _, y in only_b))}: " + "; ".join(
                                    f"{d:%d/%m/%Y} {_label(tb, r)[:40]} {_money(y)}" for r, d, y in only_b[:6]) + ".")
            if not _close(cb, worked):
                findings.append(f"After the unmatched entries {_money(cb - worked)} is still unexplained.")
            out.append(Procedure("reconciliation", f"Reconciliation of {na} with {nb}", a.source,
                                 ["Particulars", "Amount"], rows, findings, {"unexplained": cb - worked}, [2], table=(ta, tb)))
    return out + listing_matching(data, done, getattr(data, "everything", False))


def _told_apart(a: Table, b: Table) -> tuple[str, str]:
    """What two listings are called next to each other: their sheets, or their files when both sheets have one name."""
    return (a.name, b.name) if a.name.strip().casefold() != b.name.strip().casefold() else (a.source, b.source)


def _key(value: Any) -> str:
    return re.sub(r"[\s\-_/\\.]+", "", str(value or "")).upper().lstrip("0")


def listing_matching(data: Inputs, done: list[Procedure], everything: bool = False) -> list[Procedure]:
    """Two listings of the same documents (purchase books and GSTR-2B, sales register and e-invoices, a debtors
    listing and confirmations): matched on a shared reference column, each document present on one side only listed,
    and, for the documents on both, the amounts compared column by column. Which columns correspond is found from
    the figures: the pair that agrees on most matched documents."""
    ledgers = {id(p.table) for p in done if p.kind == "ledger" and p.table is not None}
    named = {p.source for p in done if p.kind == "ledger" and p.table is None}
    tables = [t for t in data.tables if id(t) not in ledgers and t.name not in named and len(t.records) >= 3]
    out = []

    def references(t):
        found = {}
        for c in t.columns:
            if not (_ID.search(c) and not _NOT_ID.search(c)) or t.kinds.get(c) not in ("text", "number", "code"):
                continue
            keys = [_key(r[c]) for r in t.records if r[c] not in (None, "")]
            if len(keys) >= 3 and len(set(keys)) >= 0.9 * len(keys):
                found[c] = {}
                for r in t.records:
                    if r[c] not in (None, ""):
                        found[c].setdefault(_key(r[c]), r)
        return found

    refs = {id(t): references(t) for t in tables}
    for i, a in enumerate(tables):
        for b in tables[i + 1:]:
            best = None
            for ca, ka in refs[id(a)].items():
                for cb, kb in refs[id(b)].items():
                    both = set(ka) & set(kb)
                    if len(both) >= max(3, 0.6 * min(len(ka), len(kb))) and (best is None or len(both) > len(best[4])):
                        best = (ca, cb, ka, kb, both)
            if not best:
                continue
            ca, cb, ka, kb, both = best
            if len(both) == len(ka) == len(kb) and all(ka[k] is kb[k] for k in both):
                continue
            # corresponding amount columns: the one in b that equals a's column on most matched documents
            pairs = []
            for x in [c for c in a.columns if a.kinds.get(c) == "number" and _is_amounts(a, c) and c != ca]:
                scored = []
                for y in [c for c in b.columns if b.kinds.get(c) == "number" and _is_amounts(b, c) and c != cb]:
                    live = [k for k in both if num(ka[k][x]) or num(kb[k][y])]
                    agree = sum(1 for k in live if _close(num(ka[k][x]) or 0, num(kb[k][y]) or 0))
                    if live and agree >= max(3, 0.7 * len(live)):
                        scored.append((agree, y))
                if scored:
                    pairs.append((x, max(scored)[1]))
            only_a = [ka[k] for k in ka if k not in kb]
            only_b = [kb[k] for k in kb if k not in ka]
            differ, apart = [], []
            for k in sorted(both, key=lambda k: ka[k]["_row"]):
                for x, y in pairs:
                    u, v = num(ka[k][x]) or 0, num(kb[k][y]) or 0
                    if not _close(u, v):
                        differ.append((ka[k], x, u, v))
                        apart.append((ka[k], x, u, v, k, y))
            na, nb = _told_apart(a, b)
            sides = (_seen_in(a), _seen_in(b))
            rows = [_row([f"Documents in {na} (by {ca})", len(ka)], a), _row([f"Documents in {nb} (by {cb})", len(kb)], b),
                    _traced(["Matched on both", len(both)], *sides), _row([f"In {na} only", len(only_a)], a, only_a or None), _row([f"In {nb} only", len(only_b)], b, only_b or None),
                    _traced(["Matched documents with a different amount", len(differ)], *sides)]
            rows += [_traced([f"  Compared: {x} with {y}", None]) for x, y in pairs]
            findings = []
            singles = [_traced([f"{x} differs from {y} in {nb}", f"{r[ca]} {_label(a, r)}", u, v, u - v], _seen_in(a, r), _seen_in(b, kb[k])) for r, x, u, v, k, y in apart]
            for t, side, other, items, col in ((a, na, nb, only_a, ca), (b, nb, na, only_b, cb)):
                if items:
                    v = next((x for x, _ in pairs), None) if t is a else next((y for _, y in pairs), None)
                    singles += [_row([f"In {side} but not in {other}", f"{r[col]} {_label(t, r)}", num(r[v]) if v else None, None, None], t, r) for r in items]
                    findings.append(f"{len(items)} document(s) are in {side} but not in {other}: " + "; ".join(
                        f"{r[col]} {_label(t, r)[:40]}" + (f" {_money(num(r[v]) or 0)}" if v else "") for r in items[:8]) + ".")
            if differ:
                findings.append(f"{len(differ)} amount(s) differ between {na} and {nb} on matched documents: " + "; ".join(
                    f"{r[ca]} {x} {_money(u)} against {_money(v)} (difference {_money(u - v)})" for r, x, u, v in differ[:8]) + ".")
            if findings or everything:
                out.append(Procedure("reconciliation", f"Matching of {na} with {nb}", a.name,
                                     ["Particulars", "Count"], rows, findings, {}, [], exceptions=singles, table=(a, b),
                                     clear=f"All {len(both)} documents are on both sides with the same amounts."))
    return out


# ------------------------------------------------------------------ agreement across files

def agreements(data: Inputs, done: list[Procedure]) -> list[Procedure]:
    """The same balance shown in two places: a ledger's closing against a schedule or listing that supports it."""
    out = []
    for ledger in [p for p in done if p.kind == "ledger"]:
        for other in [p for p in done if p.kind == "schedule" and p.figures.get("opening") is not None]:
            a, b = ledger.figures["opening"], other.figures["opening"]
            if abs(a - b) > max(abs(a), 1) * 0.5:
                continue
            la, lb = _seen_in(ledger.table) if ledger.table else "", _seen_in(other.table) if other.table else ""
            out.append(Procedure("agreement", f"Opening balance: {other.source} against {ledger.source}", other.source,
                                 ["Particulars", "Amount"], [_traced([f"Opening balance per {ledger.source}", a], la),
                                                             _traced([f"{other.figures['opening_column']} per {other.source}", b], lb),
                                                             _traced(["Difference", b - a], la, lb)],
                                 [] if _close(a, b) else [f"The opening balance per {other.source} ({_money(b)}) differs from "
                                                          f"the ledger's opening ({_money(a)}) by {_money(b - a)}."],
                                 {"difference": b - a}, [2]))
    closings = [(p, p.figures.get("closing_shown", p.figures.get("closing"))) for p in done if p.kind == "ledger"]
    supports = [(p, p.figures.get("shown") or p.figures.get("worked_out")) for p in done if p.kind == "schedule"]
    supports += [(p, float(p.figures["balance"])) for p in done if p.kind == "listing"]
    for ledger, closing in closings:
        for other, amount in supports:
            if closing is None or amount is None:
                continue
            difference = float(amount) - float(closing)
            if abs(difference) > max(abs(float(closing)), 1) * 0.5:
                continue  # not the same balance
            la, lb = _seen_in(ledger.table) if ledger.table else "", _seen_in(other.table) if other.table else ""
            rows = [_traced([f"Closing balance per {ledger.source}", closing], la), _traced([f"Balance per {other.source}", amount], lb),
                    _traced(["Difference", difference], la, lb)]
            findings = [] if _close(difference, 0) else [
                f"{other.source} supports {_money(amount)}, but {ledger.source} closes at {_money(closing)} "
                f"(difference {_money(difference)})."]
            out.append(Procedure("agreement", f"Agreement of {other.source} with {ledger.source}", other.source,
                                 ["Particulars", "Amount"], rows, findings, {"difference": difference}, [2]))
    return out


def relevant(found: list[Procedure], data: Inputs, request: str | None) -> list[Procedure]:
    """The procedures a working paper must hold: all of them when the files are listings only; with statements, those
    on listings the request names (their sheet, title or the account in their narrations)."""
    wanted = set(asked.keys(request or ""))
    chosen = [p for p in found if wanted & (set(p.covers) | set(p.unable))]
    if chosen:
        # The checks that were asked for, and nothing else: a piece one check could not do is shown only when no other did it.
        done = {k for p in chosen for k in p.covers}
        chosen = [replace(p, findings=[f for f in p.findings if getattr(f, "about", "") in ("", *wanted)]) for p in chosen
                  if wanted & (set(p.covers) | (set(p.unable) - done))]
        return sorted(chosen, key=lambda p: min((list(asked.keys(request or "")).index(k) for k in wanted & (set(p.covers) | set(p.unable))), default=99))
    found = [p for p in found if not p.only_if_asked]
    if not data.statements or request is None:
        return found if not data.statements else []
    words = {w for w in _words(request) if len(w) > 3}
    return [p for p in found if words & set(_words(f"{p.title} {p.source}"))]


@dataclass
class Agent:
    """One specialist of the audit team: what it is for, and the procedure it performs where the data fits it.

    An agent is chosen by the shape of the data (dates with debits and credits, start and end dates, two sides of a
    trial balance, two books of one account), never by the name of the account, so it works for any client's file.
    """
    name: str
    role: str
    perform: Any                   # (table, data) -> Procedure | None, or (data, done) -> list[Procedure] for team work
    on: str = "table"              # "table": one listing at a time; "team": works on what the others found


def _ledger(t: Table, data: Inputs) -> Procedure | None:
    return ledger_review(t, data.end_for(t), data.start_for(t))


def _schedule(t: Table, data: Inputs) -> Procedure | None:
    return schedule_review(t, data.end_for(t))


def _trial_balance(t: Table, data: Inputs) -> Procedure | None:
    return trial_balance_review(t)


def _listing(t: Table, data: Inputs) -> Procedure | None:
    return listing_review(t)


def _consistency(t: Table, data: Inputs) -> Procedure | None:
    return consistency_review(t, data.end_for(t))


# The specialists that each take a whole listing: the first whose data fits it performs its review.
MAIN = [
    Agent("Ledger agent", "Books of account: opening + debits − credits = closing, running balance, cut-off, "
          "entries without narration, duplicates and the largest entries", _ledger),
    Agent("Amortisation agent", "Items spread over time (prepaid expenses, deferred income, advances, insurance): "
          "each balance worked out by days and by months, expired items still carried, wrong monthly rates", _schedule),
    Agent("Trial balance agent", "Trial balances: debits equal credits, accounts on both sides, suspense balances", _trial_balance),
    Agent("Balances agent", "Balance listings and ageing (receivables, payables, advances): totals, age bands, "
          "old and negative balances, the largest parties", _listing),
]
CONSISTENCY = Agent("Arithmetic agent", "Any listing: relationships between columns found from the data and tested on "
                    "every row, the listing's own total lines, duplicates, gaps in numbering, negatives, stale items, cut-off",
                    _consistency)
TEAM_WORK = [
    Agent("Reconciliation agent", "Two books of the same account (cash book and bank statement, ledger and confirmation): "
          "entries matched, unmatched items listed, the difference explained", matching, on="team"),
    Agent("Tie-out agent", "Figures that must agree across files: ledger against schedule, opening and closing balances",
          agreements, on="team"),
]


def _rule(name: str, module: str = "audits") -> Any:
    """A check of audits.py or tds.py, looked up when it is needed (those modules build on this one)."""
    def perform(t: Table, data: Inputs) -> Procedure | None:
        held = importlib.import_module(f"{__package__}.{module}" if __package__ else module)
        return getattr(held, name)(t, data)
    return perform


# Checks that rest on a law or on the client's own rules; every one whose columns are there performs its check.
RULES = [
    Agent("Depreciation agent", "Fixed asset registers: the year's charge worked out again by days in use, residual value and the useful "
          "lives of Schedule II", _rule("depreciation_review")),
    Agent("Payroll agent", "Salary registers: PF, ESI, professional tax and net pay worked out again by the client's rules sheet, or by law", _rule("payroll_review")),
    Agent("Payments agent", "Payments: the same bill paid more than once", _rule("double_payments")),
    Agent("Cash payments agent", "Cash paid to one person in a day over the limit of section 40A(3)", _rule("cash_payments")),
    Agent("GST credit agent", "GSTR-2B and purchase registers: credit available, invoices without credit, tax against the rate", _rule("gst_credit_review")),
    Agent("TDS agent", "Payments and expenses: tax deducted from each party against the rate and the limit of its section", _rule("tds_review", "tds")),
]
TEAM = MAIN + [CONSISTENCY] + RULES + TEAM_WORK


def _attempt(agent: Agent, *args, failed: list | None = None) -> Any:
    try:
        return agent.perform(*args)
    except Exception as problem:  # an agent that cannot read a listing is skipped, not fatal
        if failed is not None:
            failed.append((agent, args[0], f"{type(problem).__name__}: {problem}"))
        return None


def run_all(data: Inputs, everything: bool = False, failed: list | None = None) -> list[Procedure]:
    """The audit team at work: every agent whose data fits performs its procedure on the listings in the inputs.

    ``everything`` also keeps reviews that found nothing to say, so that a full review can show they were made; ``failed`` receives
    (agent, listing, reason) for each agent that broke off, so that nobody takes its silence for a clean result."""
    data.everything = everything
    found: list[Procedure] = []
    for t in data.tables:
        main = None
        for agent in MAIN:
            main = _attempt(agent, t, data, failed=failed)
            if main:
                main.agent, main.table = agent.name, t
                found.append(main)
                break
        if main and main.kind == "ledger":  # a ledger's own review covers its entries; only its numbering is left
            extra = _attempt(Agent(CONSISTENCY.name, CONSISTENCY.role,
                                   lambda t, data: consistency_review(t, data.end_for(t), ledger=True)), t, data, failed=failed)
            if extra:
                extra.agent, extra.table = CONSISTENCY.name, t
                found.append(extra)
        else:
            extra = _attempt(CONSISTENCY, t, data, failed=failed)
            if extra and (everything or extra.findings or any(r[2] == 0 and r[1] for r in extra.rows if len(r) == 3)
                          or set(extra.covers) & set(asked.keys(getattr(data, "request", "") or ""))):
                extra.agent, extra.table = CONSISTENCY.name, t
                found.append(extra)
        for agent in RULES:
            p = _attempt(agent, t, data, failed=failed)
            if p:
                p.agent, p.table = agent.name, t if p.table is None else p.table
                found.append(p)
    for agent in TEAM_WORK:
        for p in _attempt(agent, data, found, failed=failed) or []:
            p.agent = agent.name
            found.append(p)
    return found


def team_summary(found: list[Procedure]) -> list[str]:
    """One line per agent that worked: what it reviewed and how many matters it raised."""
    lines = []
    for agent in TEAM:
        done = [p for p in found if p.agent == agent.name]
        if done:
            matters = sum(len(p.findings) for p in done)
            lines.append(f"{agent.name}: {len(done)} review(s) ({', '.join(sorted({p.source for p in done}))}), "
                         f"{matters} matter(s)")
    return lines
