"""Tax deducted at source: what was deducted from each party against the rate and the limit of the law.

Works on a list of payments or expenses with a TDS column, and on a ledger whose vouchers credit a TDS account. The sections, rates,
limits and the words that tell what a payment is for are in tds_rates.json with their source; nothing of the law is written here.
What the file does not say is never assumed: an unknown payee is held to the lower of two rates, a lower-rate certificate without its
rate and a transporter without a declaration are named for the auditor to look at, and a file without a TDS column is reported as not
tested.

Standalone like audits.py: it is copied into the sandbox next to it.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

try:
    from .audits import _BANK, _CASH, _Book, _figure, _find, _same, _text
    from .procedures import Absent, Procedure, _date, _date_columns, _is_amounts, _money, _name, _seen_in, _traced
    from .readers import Inputs, Table, num
except ImportError:  # inside the sandbox
    from audits import _BANK, _CASH, _Book, _figure, _find, _same, _text  # type: ignore[no-redef]
    from procedures import Absent, Procedure, _date, _date_columns, _is_amounts, _money, _name, _seen_in, _traced  # type: ignore[no-redef]
    from readers import Inputs, Table, num  # type: ignore[no-redef]

RATES = Path(__file__).with_name("tds_rates.json")
_PAN = re.compile(r"[A-Z]{5}\d{4}[A-Z]")
_NIL = re.compile(r"^\W*(?:nil|na|n/?a|no|none|not\s+(?:applicable|deducted|available)|zero)?\W*$", re.I)
_YES = re.compile(r"^\W*(?:y|yes|received|obtained|available|held|on\s+(?:file|record)|haan)\b", re.I)
_TDS_ACCOUNT = re.compile(r"\btds\b|\btax\s+deducted\s+at\s+source\b", re.I)
_OF_OTHERS = re.compile(r"receivable|recoverable|refund|\basset", re.I)      # TDS the client's own customers kept back
_TAX_ACCOUNT = re.compile(r"\b(?:gst|[cisu]t?gst|vat|cess|itc)\b|\binput\s+(?:tax|credit)\b|round(?:ing|ed)?\s*-?\s*off", re.I)
_HAS_ITS_OWN = re.compile(r"\bsalar(?:y|ies)\b|\bpay\s*roll\b|\bwages?\s+(?:register|sheet)\b|gstr|\bsales?\b|\bcustomers?\b|\bdebtors?\b|\breceivables?\b|26\s*-?as\b|\bdepreciation\b|\basset\s+register\b|\btrial\s+balance\b", re.I)
_SPENT = re.compile(r"purchas|expen[sd]|\bpayments?\b|\bpaid\b|\bbills?\b|\bvouchers?\b|disburs|\btds\b|\btax\s+deduct", re.I)
_A_BALANCE = re.compile(r"\boutstanding\b|\boverdue\b|\bage(?:ing)?\b|\bdays\b|\bbalance\s+(?:due|payable)\b|\bopening\b|\bclosing\b", re.I)
_ANOTHER_DAY = re.compile(r"\bdue\b|\bends?\b|expir|matur|\bstart|\bfrom\b|\bto\b|\btill\b|\buntil\b|\bvalid|challan|deposit|\bdeducted\b|certificate", re.I)
_NOT_SPENT_YET = re.compile(r"\bpre\s*-?\s*paid\b|\bprepayments?\b|\bunexpired\b|\bdeferred\b|\bprovisions?\b|\bbudget(?:ed)?\b|\bquotations?\b|\bpurchase\s+orders?\b", re.I)
_NOT_THE_AMOUNT = r"\btds\b|\btax\b|\bgst\b|[cisu]t?gst|\brate\b|%|\bnet\b|balance|\bno\b|number|\bdate\b|cess|limit|threshold|deduct|certificate|interest|\bqty\b|quantity|\bdue\b|discount|round|\bmonth(?:ly|s)?\b|\bper\s"


@lru_cache(maxsize=1)
def law() -> dict[str, Any]:
    held = json.loads(RATES.read_text(encoding="utf-8"))
    for head in held["heads"]:
        for key in ("words", "not", "stated"):
            if head.get(key):
                head[key] = re.compile(rf"\b(?:{head[key]})\b" if key != "stated" else head[key], re.I)
    for section in held["sections_with_two_rates"]:
        section["stated"] = re.compile(section["stated"], re.I)
    return held


def _head(key: str) -> dict[str, Any]:
    return next(h for h in law()["heads"] if h["key"] == key)


def by_words(text: str) -> str:
    """What a payment is for, by the words of the client's own file; "" when they point to none of the five sections."""
    for head in law()["heads"]:
        if head["words"].search(text) and not (head.get("not") and head["not"].search(text)):
            return head["key"]
    return ""


def by_section(text: str) -> list[str] | None:
    """What a stated section covers: one kind of payment, two kinds with different rates, or [] for a section that is none of the five."""
    text = text.strip()
    if not text or _NIL.match(text):
        return None
    for section in law()["sections_with_two_rates"]:       # "194J" without (a) or (b)
        if section["stated"].search(text) and not any(_head(k).get("stated") and _head(k)["stated"].search(text) for k in section["heads"]):
            return list(section["heads"])
    for head in law()["heads"]:
        if head.get("stated") and head["stated"].search(text):
            return [head["key"]]
    return [] if re.search(r"\d", text) else None


def _period(day: dt.date | None) -> dict[str, Any] | None:
    return next((p for p in law()["periods"] if day and p["from"] <= day.isoformat() <= p["to"]), None)


def _year(day: dt.date) -> str:
    first = day.year if day.month >= 4 else day.year - 1
    return f"{first}-{(first + 1) % 100:02d}"


# ------------------------------------------------------------------------------------------ the payments of a file

@dataclass
class Line:
    """One payment or bill, as the client's file has it."""
    table: Table
    record: dict[str, Any]
    party: str
    amount: float
    tds: float | None
    day: dt.date | None
    heads: list[str]                    # what it is for; two when the section has two rates and nothing tells which
    what: str = ""                      # the client's words
    stated: str = ""                    # the section the file names
    elsewhere: str = ""                 # what the words point to when the stated section is another one
    pan: str = ""
    asks_pan: bool = False              # the file has a place for the PAN
    payee: str = ""                     # what the file says the payee is (individual, company ...)
    certificate: str = ""
    declared: bool | None = None        # section 194C(6): said yes, said no, not said
    months: float = 1                   # how many months of rent it covers, when the file says so


@dataclass
class Read:
    """The payments found in one listing, and what could not be read of it."""
    lines: list[Line] = field(default_factory=list)
    other: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))     # not under the five sections: words -> amounts
    has_tds: bool = False
    unread: int = 0
    said: str = ""                      # how the amount was taken
    loose: dict[str, float] = field(default_factory=lambda: defaultdict(float))          # TDS booked for a party in a voucher of its own
    lacks: str = ""


def _amount_column(t: Table, tds: str | None) -> tuple[Any, str]:
    """How the amount before tax is read from a row, and what to say about it."""
    first = next((c for c in t.columns if re.search(r"liable|subject\s+to|amount\s+on\s+which", c, re.I) and _is_amounts(t, c) and c != tds), None) or \
        _find(t, r"\btaxable\b|\bbasic\b|\bbase\b|assessable|\bexcl|before\s+(?:gst|tax)|without\s+gst", True, r"\brate\b|%|\btds\s+amount\b")
    if first:
        return lambda r: _figure(r, first), f"the column “{first}”"
    whole = _find(t, r"credited", True, r"\btds\b|\btax\b|\bnet\b|date") or _find(t, r"\bgross\b", True, _NOT_THE_AMOUNT) or \
        _find(t, r"\b(?:bill|invoice|expen\w+|rent|fees?|commission|purchase)\b.*\b(?:amount|amt|value|total)\b|\b(?:amount|amt|value)\b", True, _NOT_THE_AMOUNT) or \
        _find(t, r"\b(?:debit|paid|payments?)\b", True, _NOT_THE_AMOUNT) or _find(t, r"\b(?:bill|invoice|expenses?|total|rent|fees?)\b", True, _NOT_THE_AMOUNT)
    gst = [c for c in t.columns if re.search(r"\b(?:gst|[cisu]t?gst)\b", c, re.I) and _is_amounts(t, c) and not re.search(r"\brate\b|%|\bno\b|gstin", c, re.I)]
    if whole and gst and re.search(r"total|gross|incl|with\s+gst|invoice\s+value", whole, re.I):
        return lambda r: None if _figure(r, whole) is None else (_figure(r, whole) or 0) - sum(_figure(r, c) or 0 for c in gst), f"“{whole}” less the GST shown separately"
    if whole:
        return lambda r: _figure(r, whole), f"the column “{whole}”"
    net = _find(t, r"\bnet\b", True, r"\brate\b|%")
    if net and tds:
        return lambda r: None if _figure(r, net) is None else (_figure(r, net) or 0) + (_figure(r, tds) or 0), f"“{net}” with the TDS added back"
    return None, ""


def _of_a_list(t: Table) -> Read | None:
    """The payments of a listing with one row for each; None when the listing is about something else."""
    headings = " | ".join(map(str, t.columns))
    about = " ".join([*t.titles, t.name, t.source]).replace("_", " ")
    tds = next((c for c in t.columns if re.search(r"\btds\b|\btax\s+deducted\b", c, re.I) and not re.search(r"\brate\b|%|\bsec(?:tion)?\b|\bdate\b|challan|certificate|\bnet\b|after|limit|\bon\s+which\b|liable|applicable|receivable", c, re.I)
                and (_is_amounts(t, c) or all(_NIL.match(_text(r, c)) for r in t.records))), None)
    if _HAS_ITS_OWN.search(about) and not re.search(r"\b(?:payments?|expenses?|purchases?)\b", about, re.I) or re.search(r"\bbasic\s+(?:pay|salary)\b|\bgross\s+salary\b|\bemp(?:loyee)?\b|\bcustomers?\b|\bbuyers?\b", headings, re.I) or re.search(r"receivable|refund|\binterest\b|\bsalar", str(tds or ""), re.I):
        return None
    book = _Book(t)
    if tds is None and (book.cash_book or book.bank_book or not book.date or _A_BALANCE.search(headings) or _NOT_SPENT_YET.search(f"{about} {headings}") or not (_SPENT.search(f"{about} {headings}") or by_words(about))):
        return None
    amount, said = _amount_column(t, tds)
    party = book.party or _find(t, r"\bdeductee\b|\bcontractor\b|\blandlord\b|\bconsultant\b|\bname\s+of\b", False)
    if amount is None:
        said_so = _SPENT.search(" ".join([about, *(str(c) for c in t.columns if c != tds)]))
        return Read(has_tds=True, lacks="it has a column for TDS and none for the amount paid or credited") if tds and said_so else None
    section = next((c for c in t.columns if re.search(r"\bsec(?:tion)?\b|\bu/s\b", c, re.I) and not re.search(r"certificate|\b197\b|\blower\b|declaration", c, re.I)), None)
    pan, gstin = _find(t, r"\bpan\b"), _find(t, r"\bgstin\b|gst\s*(?:no|reg)", False)
    kind = _find(t, r"\b(?:status|constitution)\b|\b(?:payee|deductee|party|vendor)\s*(?:type|category|status)\b|\btype\s+of\s+(?:party|payee|deductee|vendor)\b", False)
    certificate = next((c for c in t.columns if re.search(r"\bcertificate\b|\b197\b|\blower\b|\bldc\b", c, re.I)), None)
    declaration = _find(t, r"declaration|44\s*ae|goods\s+carriages", None)
    months = next((c for c in t.columns if re.search(r"^\W*(?:no\.?\s+of\s+|number\s+of\s+)?months?\W*$", c, re.I) and _is_amounts(t, c)), None)
    days = _date_columns(t)
    date = next((c for c in days if re.search(r"payment|credit|paid|booking|voucher|posting", c, re.I)), next((c for c in days if not _ANOTHER_DAY.search(c)), None))
    taken = {party, section, pan, gstin, kind, certificate, declaration, book.voucher, book.bill, *days}
    texts = [c for c in t.columns if c not in taken and t.kinds.get(c) == "text" and not re.search(r"\bmode\b|\bbank\b|\bstate\b|\baddress\b|\bpaid\s+(?:by|through)\b", c, re.I)]
    nature = [c for c in texts if re.search(r"nature|purpose|category|\bfor\b|service|account|head|ledger|expense", c, re.I)]
    words = [*nature, *(c for c in texts if c not in nature and re.search(r"narrat|particular|descri|detail|remark|\bitem\b", c, re.I))] or texts     # a project, branch or place says nothing of what was bought
    title = "" if nature else next((k for k in (by_words(x) for x in [t.name, *t.titles] if not re.search(r"\b(?:ltd|limited|llp|pvt)\b", x, re.I)) if k), "")
    out = Read(has_tds=tds is not None, said=said)
    for r in t.records:
        what = next((x for x in (_text(r, c) for c in words) if by_words(x)), "") or next((x for x in (_text(r, c) for c in words) if x), "")
        if re.search(r"\b(?:opening|closing)\s+balance\b|\bbrought\s+forward\b|\bcarried\s+forward\b", what, re.I):
            continue
        paid, held = amount(r), num(r.get(tds)) if tds else None
        if paid is None or tds and held is None and not _NIL.match(_text(r, tds)):
            out.unread += any(_text(r, c) for c in (party, tds) if c)
            continue
        told, meant = by_words(what), by_section(_text(r, section))
        heads = [told or title] if meant is None and (told or title) else meant or []
        if meant and len(meant) > 1 and told in meant:
            heads = [told]
        elif meant and told == "transport" and "contract" in meant or meant == ["professional"] and told == "director":
            heads = [told]
        if not heads:
            out.other[f"section {_text(r, section)}" if meant == [] else what or "no words"].append(paid)
            continue
        same_section = {_head(h)["section"][:4] for h in heads}
        number = _PAN.search(_text(r, pan).upper().replace(" ", "")) if pan else None
        from_gst = re.fullmatch(r"\d{2}([A-Z]{5}\d{4}[A-Z])\w{3}", _text(r, gstin).upper()) if gstin else None
        out.lines.append(Line(t, r, _text(r, party) or book.payee(r), paid, held, _date(r[date]) if date else None, heads, what or _text(r, section), _text(r, section) if meant else "",
                              told if meant and told and _head(told)["section"][:4] not in same_section else "", number.group() if number else from_gst.group(1) if from_gst else "", bool(pan),
                              _text(r, kind), "" if _NIL.match(_text(r, certificate)) else _text(r, certificate),
                              None if not declaration else bool(_YES.match(_text(r, declaration))) if _text(r, declaration) else False, max(_figure(r, months) or 1, 1)))
    return out


def _of_vouchers(t: Table, book: _Book) -> Read:
    """The expenses of a ledger with whole vouchers: the account debited says what for, the account credited to whom, and the TDS account what was deducted."""
    debits: dict[str, float] = defaultdict(float)
    credits: dict[str, float] = defaultdict(float)
    for r in t.records:
        debits[_text(r, book.account)] += _figure(r, book.debit) or 0
        credits[_text(r, book.account)] += _figure(r, book.credit) or 0

    def is_money(a: str) -> bool:
        return bool(_BANK.search(a) or _CASH.search(a))

    def is_tds(a: str) -> bool:
        return bool(_TDS_ACCOUNT.search(a) and not _OF_OTHERS.search(a))

    def is_party(a: str) -> bool:
        return not is_money(a) and not is_tds(a) and not _TAX_ACCOUNT.search(a) and credits[a] > 0.5 * debits[a]
    out = Read(has_tds=any(is_tds(a) for a in credits), said="the debits to the expense accounts, without the GST booked separately")
    for group in book.groups.values():
        held = sum((_figure(r, book.credit) or 0) - (_figure(r, book.debit) or 0) for r in group if is_tds(_text(r, book.account)))
        spent = [r for r in group if (_figure(r, book.debit) or 0) > 0 and not any(f(_text(r, book.account)) for f in (is_money, is_tds, is_party, _TAX_ACCOUNT.search))]
        named = [_text(r, book.account) for r in group if is_party(_text(r, book.account))]
        party = named[0] if named else next((x for r in group for x in (_text(r, book.party), book.payee(r)) if x), "")
        known = [(r, k) for r in spent for k in [by_words(_text(r, book.account)) or by_words(_text(r, book.narration))] if k]
        for r in spent:
            if not any(r is x for x, _ in known):
                out.other[_text(r, book.account)].append(_figure(r, book.debit) or 0)
        whole = sum(_figure(r, book.debit) or 0 for r, _ in known)
        if held > 0 and not known and party:
            out.loose[_same(party)] += held
        for r, k in known:
            amount = _figure(r, book.debit) or 0
            out.lines.append(Line(t, r, party, amount, max(held, 0) * amount / whole if out.has_tds else None, _date(r[book.date]) if book.date else None, [k], _text(r, book.account)))
    return out


# ------------------------------------------------------------------------------------------ what the law asks for

@dataclass
class Tested:
    """One party under one section in one year."""
    party: str
    section: str
    lines: list[Line]
    paid: float
    on: float = 0.0                     # the part tax is due on
    low: float = 0.0                    # the tax that is due at the least
    high: float = 0.0                   # and at the most, where the file leaves something open
    rate: str = ""
    held: float | None = None
    why: str = ""                       # the limit that was passed, or not
    asks: list[str] = field(default_factory=list)     # what the auditor has to look at
    only_if: str = ""
    notes: list[str] = field(default_factory=list)    # what of the law itself is not certain
    monthly: bool = False

    @property
    def tolerance(self) -> float:
        return max(1.0, float(len(self.lines)))         # each deduction may be rounded to the rupee

    @property
    def short(self) -> float:
        gap = self.low - (self.held or 0)
        return round(gap, 2) if gap > self.tolerance else 0.0

    @property
    def open(self) -> bool:
        return not self.short and self.high - (self.held or 0) > self.tolerance


def _payee(lines: list[Line]) -> str:
    """"individual or HUF", "other", or "" when the file does not say."""
    pan = next((x.pan for x in lines if x.pan), "")
    if pan:
        return "individual or HUF" if pan[3] in "PH" else "other"
    said = " ".join({x.payee for x in lines})
    if re.search(r"\b(?:individual|huf|hindu\s+undivided|propriet\w*)\b", said, re.I):
        return "individual or HUF"
    if re.search(r"\b(?:compan(?:y|ies)|firm|llp|partnership|trust|aop|boi|society|others?|domestic)\b", said, re.I) or re.search(r"\b(?:ltd|limited|llp|pvt|private)\b", lines[0].party, re.I):
        return "other"
    return ""


def _percent(rate: float) -> str:
    return f"{rate:g}%"


def _certificate_rate(line: Line, usual: float) -> float | None:
    """The rate a lower-rate certificate allows, when the file gives it."""
    said = re.search(r"(\d+(?:\.\d+)?)\s*%", line.certificate)
    if said:
        return float(said.group(1))
    plain = num(line.certificate)
    if plain is None or plain > usual:
        return None
    for value in (plain, plain * 100):                  # 0.5 for 0.5%, and 0.005 as Excel keeps it
        if line.tds and value <= usual and abs(line.amount * value / 100 - line.tds) <= 1:
            return value
    return plain if plain >= 0.1 else plain * 100


def _without_pan(period: dict[str, Any]) -> dict[str, Any]:
    return period.get("without_pan") or law()["without_pan"]


def _rates(line: Line, period: dict[str, Any], payee: str, no_pan: bool) -> tuple[float, float, list[str]]:
    """The lowest and the highest rate this payment can carry by what the file says, and what is to be looked at."""
    low, high, asks = [], [], []
    for key in line.heads:
        rule = period["heads"][key]
        rate = rule["rate"]
        if isinstance(rate, dict):
            low.append(rate.get(payee) or min(rate.values()))
            high.append(rate.get(payee) or max(rate.values()))
            if not payee:
                asks.append(" or ".join(f"{_percent(v)} for an {k}" if k[0] in "aeiou" and k != "other" else f"{_percent(v)} for any other payee" for k, v in rate.items()) + "; the file does not say what the payee is")
        else:
            for start, later in rule.get("rate_from", ()):
                if line.day and line.day.isoformat() >= start:
                    rate = later
            low.append(rate)
            high.append(rate)
    if len(line.heads) > 1:
        asks.append(" or ".join(f"{_percent(period['heads'][k]['rate'])} for {_head(k)['for']}" for k in line.heads) + "; the file does not say which")
    lowest, highest = min(low), max(high)
    if no_pan:
        flat = max(highest, period["heads"][line.heads[0]].get("without_pan", _without_pan(period)["rate"]))
        return flat, flat, []
    if line.certificate:
        allowed = _certificate_rate(line, highest)
        if allowed is not None:
            return allowed, allowed, [f"the lower-rate certificate ({_percent(allowed)}) is to be seen for its period and limit"]
        return 0.0, highest, [f"a lower-rate certificate is named ({line.certificate}) without its rate"]
    if _head(line.heads[0]).get("nil_with") and payee is not None:
        if line.declared and line.pan:
            return 0.0, 0.0, []
        if line.declared is None and not line.tds:
            return 0.0, highest, [f"no tax is right only with {_head(line.heads[0])['nil_with']}"]
    return lowest, highest, asks


def _test(party: str, lines: list[Line], period: dict[str, Any], named: bool) -> Tested:
    """One group of payments held to the limit and the rate of its year."""
    rule = period["heads"][lines[0].heads[0]]
    head = _head(lines[0].heads[0])
    called = (period.get("called") or {}).get(lines[0].heads[0]) or (next((s["section"] for s in law()["sections_with_two_rates"] if len(lines[0].heads) > 1 and lines[0].heads[0] in s["heads"]), "") or head["section"])
    paid = sum(x.amount for x in lines)
    done = Tested(party, called, lines, paid, only_if=rule.get("only_if", ""))
    shown = [x.tds for x in lines if x.tds is not None]
    done.held = sum(shown) if shown else None
    parts: list[tuple[Line, float]] = []
    unsure = False
    if "month" in rule:
        months: dict[Any, list[Line]] = defaultdict(list)
        for n, x in enumerate(lines):
            months[f"line {n}" if x.months > 1 else (x.day.year, x.day.month) if x.day else None].append(x)
        for month, group in months.items():
            if sum(x.amount / x.months for x in group) > rule["month"]:
                parts += [(x, x.amount) for x in group]
                unsure = unsure or month is None and len(group) > 1
        done.monthly = True
        done.why = f"above {_money(rule['month'])} in a month" if parts else f"not above {_money(rule['month'])} in any month"
    elif paid > rule["year"]:
        limit = f"{_money(rule['year'])} in the year" if rule["year"] else ""
        done.why = f"above {limit}" if limit else "due from the first rupee"
        if rule.get("only_the_excess"):
            left = float(rule["year"])
            for x in sorted(lines, key=lambda x: x.day or dt.date.min):
                over = max(0.0, x.amount - left)
                left = max(0.0, left - x.amount)
                if over:
                    parts.append((x, over))
            done.why += ", on the part above it"
        else:
            parts = [(x, x.amount) for x in lines]
    else:
        parts = [(x, x.amount) for x in lines if "single" in rule and x.amount > rule["single"]]
        done.why = f"single payments above {_money(rule['single'])}" if parts else "not above " + (f"{_money(rule['single'])} at a time or " if "single" in rule else "") + f"{_money(rule['year'])} in the year"
    if parts and rule.get("note"):
        done.notes.append(rule["note"])
    payee = _payee(lines)
    no_pan = any(x.asks_pan for x in lines) and not any(x.pan for x in lines)
    used: dict[str, None] = {}
    for x, on in parts:
        low, high, asks = _rates(x, period, payee, no_pan)
        done.on += on
        done.low += 0 if unsure else on * low / 100
        done.high += on * high / 100
        used[_percent(low) if low == high else f"{_percent(low)} to {_percent(high)}"] = None
        done.asks += [a for a in asks if a not in done.asks]
    if unsure:
        done.asks.append(f"the limit of {_money(rule['month'])} is for one month, and these payments have no date")
    done.low, done.high, done.rate = round(done.low, 2), round(done.high, 2), ", ".join(used)
    if no_pan and parts:
        done.why += f"; no valid PAN is shown, so {done.rate} under {_without_pan(period)['rule']}"
        done.notes += filter(None, [_without_pan(period).get("note")])
    if not named and not parts:
        done.why += " (no party is named, so each payment was taken alone)"
    return done


def _test_all(read: list[Read], fallback: dt.date | None) -> tuple[list[Tested], dict[str, int]]:
    """Every party under every section in every year, the short ones first; and the payments of years the rates are not held for."""
    lines = [x for one in read for x in one.lines]
    dated = {_year(x.day) for x in lines if x.day}
    alone = next((x.day for x in lines if x.day), None) if len(dated) == 1 else fallback
    pans: dict[str, str] = {}
    for x in lines:
        if x.party and x.pan:
            pans.setdefault(_same(x.party), x.pan)
    groups: dict[tuple[Any, ...], list[Line]] = defaultdict(list)
    outside: dict[str, int] = defaultdict(int)
    for n, x in enumerate(lines):
        day = x.day or alone
        period = _period(day)
        if day is None or period is None:
            outside[_year(day) if day else "no date"] += 1
            continue
        who = pans.get(_same(x.party), _same(x.party)) if x.party else f"line {n}"
        groups[(who, period["year"], _head(x.heads[0]).get("limit_with", x.heads[0]))].append(x)
    loose: dict[str, float] = defaultdict(float)
    for one in read:
        for who, held in one.loose.items():
            loose[who] += held
    tested = []
    for (who, year, _), group in groups.items():
        period = next(p for p in law()["periods"] if p["year"] == year)
        done = _test(group[0].party or f"No party named: {group[0].what}", group, period, bool(group[0].party))
        extra = loose.get(_same(group[0].party), 0.0)
        if extra and done.high > (done.held or 0):
            used = min(extra, done.high - (done.held or 0))
            loose[_same(group[0].party)] -= used
            done.held = (done.held or 0) + used
        tested.append(done)
    return sorted(tested, key=lambda d: (-d.short, not d.open, not d.on, d.party.casefold())), dict(outside)


# ------------------------------------------------------------------------------------------ the result

def _same_shape(t: Table, data: Inputs) -> list[Table]:
    """The sheets of one file with the same headings (a sheet for every month): the limits of a year are applied to all of them together."""
    return [x for x in data.tables if x.source == t.source and x.columns == t.columns] or [t]


def _many(n: int, one: str, more: str = "") -> str:
    return f"{n} {one if n == 1 else more or one + 's'}"


def _listed(items: Iterable[str], most: int) -> str:
    items = list(items)
    return "; ".join(items[:most]) + (f"; and {len(items) - most} more" if len(items) > most else "")


def tds_review(t: Table, data: Inputs) -> Procedure | None:
    """TDS deducted from each party against what sections 194C, 194H, 194I, 194J and 194Q ask for."""
    family = _same_shape(t, data)
    if family[0] is not t:
        return None                    # tested together with the first of them
    read: list[Read] = []
    for one in family:
        book = _Book(one)
        got = _of_vouchers(one, book) if book.double_entry else _of_a_list(one)
        if got is None:
            return None
        read.append(got)
    title, where = f"TDS on payments: {_name(t)}", " and ".join(x.name for x in family) if len(family) < 4 else f"{len(family)} sheets"

    def cannot(why: str, applies: bool) -> Procedure:
        return Procedure("tds", title, where, [], [], unable={"tds": why if applies else Absent(why)}, only_if_asked=True, table=tuple(family) if len(family) > 1 else t)
    lacking = next((r.lacks for r in read if r.lacks), "")
    if lacking:
        return cannot(lacking, True)
    has_tds = any(r.has_tds for r in read)
    if not any(r.lines for r in read):
        return cannot("neither a section nor what each payment was for can be told from it, so no rate could be chosen", True) if has_tds and any(r.other for r in read) else None
    tested, outside = _test_all(read, data.end_for(t))
    due = [x for x in tested if x.low > x.tolerance]
    if not has_tds:
        certain = [x for x in due if not x.only_if]
        why = "it has no " + ("account" if _Book(t).double_entry else "column") + " for the TDS deducted, so what was deducted could not be compared"
        if due:
            why += f". By the limits TDS is due on {_many(len(due), 'party', 'parties')}: " + _listed((f"{x.party} ({x.section}, {x.rate} of {_money(x.on)}: {_money(x.low)}" + (f", if {x.only_if}" if x.only_if else "") + ")" for x in due), 5)
        return cannot(why, bool(certain))

    findings, rows = [], []
    for x in tested:
        words = _head(x.lines[0].heads[0])["for"]
        held = "no TDS deducted" if not x.held else f"TDS of {_money(x.held)} deducted"
        remark = "Below the limit" if not x.on else "In order"
        if x.short:
            remark = "Missing" if not x.held else "Short"
            findings.append(f"{x.party} ({x.section}, {words}): {held}, {_money(x.low)} due at {x.rate} on {_money(x.on)} ({x.why}). Short: {_money(x.short)}" + (f", if {x.only_if}" if x.only_if else "") + ".")
        elif x.open:
            remark = f"To confirm, {_money(x.low)} to {_money(x.high)} due"
            findings.append(f"To confirm, {x.party} ({x.section}, {words}): {held} on {_money(x.on)}. " + "; ".join(x.asks)[:1].upper() + "; ".join(x.asks)[1:] + ".")
        elif x.held and x.held - x.high > x.tolerance:
            remark = "More than the rate" if x.on else "Below the limit, deducted all the same"
        by_table: dict[int, list[Line]] = defaultdict(list)
        for line in x.lines:
            by_table[id(line.table)].append(line)
        rows.append(_traced([x.party, x.section, words, len(x.lines), x.paid, x.on, x.rate or None, x.low if x.on and not x.open else None, x.held, x.short or None, "; ".join([remark, x.why, *(x.asks if not x.open else [])])],
                            *(_seen_in(group[0].table, [line.record for line in group]) for group in by_table.values())))
    for x in tested:
        elsewhere = next((line for line in x.lines if line.elsewhere), None)
        if elsewhere is None:
            continue
        period = _period(elsewhere.day) or next(p for p in law()["periods"] if p["year"] == (_year(elsewhere.day) if elsewhere.day else law()["periods"][-1]["year"]))
        other = [Line(**{**line.__dict__, "heads": [line.elsewhere], "elsewhere": ""}) for line in x.lines if line.elsewhere == elsewhere.elsewhere]
        there = _test(x.party, other, period, True)
        if there.low - (there.held or 0) > there.tolerance and there.low > x.low + x.tolerance:
            findings.append(f"Section to check, {x.party}: section {elsewhere.stated} is used, while “{elsewhere.what}” points to {there.section} ({there.rate}); TDS would then be {_money(there.low)} against {_money(there.held or 0)} deducted.")
    short = [x for x in tested if x.short]
    sure = sum(x.short for x in short if not x.only_if)
    if len(short) > 1 and sure:
        findings.append(f"In total {_money(sure)} of TDS is short or missing" + (", without the parties under section 194Q" if any(x.only_if for x in short) else "") + ".")

    unable: dict[str, str] = {}
    unread = sum(r.unread for r in read)
    reasons = []
    if outside:
        held_for = ", ".join(p["year"] for p in law()["periods"])
        lost = outside.pop("no date", 0)
        if lost:
            reasons.append(f"{_many(lost, 'payment')} without a date, and the file does not say which year they are of")
        if outside:
            reasons.append("; ".join(f"{_many(n, 'payment')} of {y}" for y, n in outside.items()) + f": the rates are held for {held_for} only")
    if unread:
        reasons.append(f"{_many(unread, 'row')} with an amount or TDS that is not a number")
    if reasons:
        unable["tds"] = "; ".join(reasons)
        if not tested:
            return cannot(unable["tds"], True)
    others: dict[str, list[float]] = defaultdict(list)
    for r in read:
        for what, amounts in r.other.items():
            others[what] += amounts
    named = sorted(others.items(), key=lambda x: -sum(x[1]))
    periods = [p for p in law()["periods"] if any(_period(line.day or data.end_for(t)) is p for r in read for line in r.lines)]
    days = [line.day for r in read for line in r.lines if line.day]
    basis = [f"Rates and limits: {', '.join(dict.fromkeys(p['act'] for p in periods))}, from " + "; ".join(f"{s['title']} ({s['by']}, {s['url']}, read on {s['read_on']})" for s in (law()["sources"][k] for k in dict.fromkeys(p["source"] for p in periods))),
             law()["to_check"].rstrip("."),
             f"The amount is {next((r.said for r in read if r.said), 'as shown')}; tax is worked out on the amount without GST where GST is shown separately",
             "Limits are held against the payments in this file" + (f", {min(days):%d-%m-%Y} to {max(days):%d-%m-%Y}" if days else "") + "; payments to the same party outside it could take a party over a limit"]
    if any(x.monthly for x in tested):
        basis.append("Rent paid at one time is taken as the rent of that month" + (", or of the number of months the file gives" if any(line.months > 1 for r in read for line in r.lines) else ""))
    basis += dict.fromkeys(note for x in tested for note in x.notes)
    if named:
        basis.append(f"Not under any of the five sections by their words, so not tested: {_many(sum(len(a) for _, a in named), 'payment')} of {_money(sum(sum(a) for _, a in named))}: " + _listed((f"{what} {_money(sum(a))}" for what, a in named), 8))
    right = sum(1 for x in tested if x.on and not x.short and not x.open)
    below = sum(1 for x in tested if not x.on)
    count = [(len(short), "short or missing"), (sum(x.open for x in tested), "to confirm"), (right, "in order"), (below, "below the limit")]
    return Procedure("tds", title, where, ["Party", "Section", "What for", "Payments", "Paid or credited", "TDS due on", "Rate", "TDS due", "TDS deducted", "Short", "Result"], rows, findings,
                     {"tested": len(tested), "short": sure}, [5, 6, 8, 9, 10], covers=("tds",), only_if_asked=True, unable=unable, table=tuple(family) if len(family) > 1 else t,
                     answer=f"{_many(len(tested), 'party', 'parties')} tested section by section: " + ", ".join(f"{n} {words}" for n, words in count if n) + ".",
                     clear=f"The TDS of {_many(len(tested), 'party', 'parties')} is in order.", basis=". ".join(basis) + ".")
