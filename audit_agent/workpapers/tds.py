"""Tax deducted at source: what was deducted from each party against the rate and the limit of the law.

Works on a list of payments or expenses with a TDS column, and on a ledger whose vouchers credit a TDS account. The sections, rates,
limits and the words that tell what a payment is for are in tds_rates.json, each with the Act, Finance Act or notification it comes from;
nothing of the law is written here. What the file does not say is never assumed: an unknown payee is held to the lower of two rates, a
lower-rate certificate without its rate, a transporter without a declaration and a director's remuneration that may be salary are named
for the auditor to look at, and a file without a TDS column is reported as not tested. A result that rests on a rate without a primary
source is not completed work, and what of the law is not confirmed stands on the paper as a limitation.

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
_INTEREST = re.compile(r"\binterest\b|\bbyaj\b|\bvya+j\b", re.I)
_BORROWED = re.compile(r"\blenders?\b|\bdepositors?\b|\bborrow\w*|\bunsecured\b|\bloans?\s+(?:taken|from|payable)\b|\bdeposits?\s+(?:taken|accepted|from)\b|\bpublic\s+deposits?\b|\b(?:icds?|inter\W*corporate\s+deposits?)\s+(?:taken|from|accepted)\b|"
                       r"\binterest\s+(?:\w+\s+)?(?:paid|payable|credited|provided|expenses?|cost)\b|\b(?:paid|payable|payment\s+of)\s+interest\b", re.I)
_LENT = re.compile(r"\breceiv\w+|\brecoverable\b|\bearned\b|\bincome\b|\bbooked\b|\bborrowers?\b|\bloans?\s+(?:given|to|and\s+advances)\b|\binvest\w*", re.I)
_FORM_15 = re.compile(r"\b(?:form\s*)?15\s*-?\s*[gh]\b", re.I)
_NOT_YET = re.compile(r"\bnot?\b|\bpending\b|\bawaited\b|\bmissing\b|\bnahi\b", re.I)
_TOGETHER = "the file has one figure of TDS for the salary and for the commission or fee together"
_A_COMPANY = re.compile(r"\b(?:ltd|limited|llp|pvt)\b", re.I)
_NOT_THE_AMOUNT = r"\btds\b|\btax\b|\bgst\b|[cisu]t?gst|\brate\b|%|\bnet\b|balance|\bno\b|number|\bdate\b|cess|limit|threshold|deduct|certificate|interest|\bqty\b|quantity|\bdue\b|discount|round|\bmonth(?:ly|s)?\b|\bper\s"


@lru_cache(maxsize=1)
def law() -> dict[str, Any]:
    held = json.loads(RATES.read_text(encoding="utf-8"))
    for head in held["heads"]:
        for key in ("words", "not", "stated"):
            if head.get(key):
                head[key] = re.compile(rf"\b(?:{head[key]})\b" if key != "stated" else head[key], re.I)
        if head.get("exempt"):
            head["exempt"]["payee"] = re.compile(head["exempt"]["payee"], re.I)
    held["directors"] = {k: re.compile(v, re.I) if isinstance(v, str) and k != "_about" else v for k, v in held["directors"].items()}
    for payer in held["payers"].values():
        if isinstance(payer, dict):
            payer |= {k: re.compile(payer[k], re.I) for k in ("words", "not") if k in payer}
    for section in held["sections_with_two_rates"]:
        section["stated"] = re.compile(section["stated"], re.I)
    return held


def _head(key: str) -> dict[str, Any]:
    return next(h for h in law()["heads"] if h["key"] == key)


def of_a_director(text: str, beside: Iterable[str] = (), party: str = "", stated: str = "") -> tuple[str, str]:
    """Whether a payment is made to a director of the company: ("director", "") for a commission or a fee, ("salary", "") for salary, and
    what is to be looked at when it may be either. ``beside``: other cells of the row, for a post that stands alone ("Independent Director")."""
    says = law()["directors"]
    if says["never"].search(text):
        return "", ""
    text = says["aside"].sub(" ", text)
    post = " ".join(x for x in beside if says["post"].fullmatch(x.strip()))
    name = party if says["in_name"].search(says["aside"].sub(" ", party)) else ""
    sitting, about = says["sitting"].search(text), " ".join([text, post, name])
    if not (sitting or post or name or says["who"].search(text)):
        return "", ""
    salary, pay = says["salary"].search(text), says["remuneration"].search(text)
    fee = sitting or says["fee"].search(says["other_fee"].sub(" ", text)) or (post or name or says["to"].search(text)) and says["fee"].search(text)
    if not (salary or pay or fee):
        return "", ""                                       # rent, interest or travel: judged like that of anybody else
    outside = says["outside"].search(about)
    as_salary, employee = _head("salary")["stated"].search(stated), not outside and says["employee"].search(about)
    if salary:
        return ("director", says["asks"]["together"]) if fee else ("salary", "")
    if fee:
        return "director", says["asks"]["employee"] if not sitting and (employee or as_salary) else ""
    if as_salary or employee:
        return "salary", ""
    return "director", "" if outside or _head("director")["section"][:4] in re.sub(r"[\s-]", "", stated.upper()) else says["asks"]["unclear"]


def by_words(text: str) -> str:
    """What a payment is for, by the words of the client's own file; "" when they point to none of the sections."""
    director, _ = of_a_director(text)
    if director:
        return director
    for head in law()["heads"]:
        if head.get("words") and head["words"].search(text) and not (head.get("not") and head["not"].search(text)):
            return head["key"]
    return ""


def by_section(text: str) -> list[str] | None:
    """What a stated section covers: one kind of payment, two kinds with different rates, or [] for a section that is not tested here."""
    text = text.strip()
    if not text or _NIL.match(text):
        return None
    for head in law()["heads"]:
        if head.get("stated") and not head.get("not_tested") and head["stated"].search(text):
            return [head["key"]]
    for section in law()["sections_with_two_rates"]:       # "194J" without (a) or (b)
        if section["stated"].search(text):
            return list(section["heads"])
    return [] if re.search(r"\d", text) else None


def primary(period: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The Acts, Finance Acts and notifications a rate of this year is taken from. None: it is somebody's word."""
    return [s for s in (law()["sources"].get(name) or {} for name in period["heads"][key].get("from", ())) if s.get("kind") in law()["primary"] and s.get("url")]


def _payer(t: Table, data: Inputs) -> str:
    """What the client is, by the name at the head of its files: "bank", "society", or "" for anybody else."""
    for line in [*t.titles, *(x for other in data.tables if other is not t for x in other.titles)]:
        for kind, payer in law()["payers"].items():
            if isinstance(payer, dict) and payer["words"].search(line.strip()) and not ("not" in payer and payer["not"].search(line)):
                return kind
    return ""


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
    unsure: str = ""                    # why it may be under another section after all, so that no tax can be demanded for it
    misnamed: str = ""                  # the section the file names for a payment to a director, when it is another one
    senior: bool | None = None          # a senior citizen: said yes, said no, not said


@dataclass
class Read:
    """The payments found in one listing, and what could not be read of it."""
    lines: list[Line] = field(default_factory=list)
    other: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))     # not under the sections tested here: words -> amounts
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


def _year_named(t: Table) -> dt.date | None:
    """The last day of a financial year that stands bare in a title or the name of the file: "Interest paid 2025-26"."""
    for text in [*t.titles, t.name, t.source]:
        said = re.search(r"(?<![\d/-])(?<!\ba\.y\. )(?<!\bay )(?<!\bassessment year )(20\d\d)\s*[-–_/]\s*(?:20)?(\d\d)(?![\d/-])", text, re.I)
        if said and int(said.group(2)) == (int(said.group(1)) + 1) % 100:
            return dt.date(int(said.group(1)) + 1, 3, 31)
    return None


def _bare(section: str) -> str:
    return re.sub(r"^\W*(?:sec(?:tion)?\b\.?|u/s)\s*", "", section, flags=re.I)


def _interest_paid(t: Table, about: str, tds: str | None) -> str | None:
    """The column of interest in a list of loans or deposits taken; None in one of loans given, deposits made or anything else."""
    found = [c for c in t.columns if c != tds and _INTEREST.search(c) and _is_amounts(t, c) and not re.search(r"\brate\b|%|\btds\b|\btax\b|\bnet\b|\bdays?\b|\bdate\b|\bopening\b|\bclosing\b|\boutstanding\b|\bbalance\b", c, re.I)]
    if not found or not _BORROWED.search(f"{about} {' | '.join(map(str, t.columns))}") or _LENT.search(" ".join([about, *found, str(tds or "")])):
        return None
    return next((c for c in found if re.search(r"\bpaid\b|\bcredited\b|\bpayable\b|\bamount\b|\bgross\b", c, re.I)), found[0])


def _paid_to_directors(t: Table, about: str, party: str | None, tds: str | None) -> list[str]:
    """In a list of the directors with a column for each kind of payment: those columns ("Sitting fees", "Commission", "Salary")."""
    who = law()["directors"]["who"]
    if not (who.search(str(party or "")) or who.search(about)):
        return []
    return [c for c in t.columns if c not in (tds, party) and _is_amounts(t, c) and of_a_director(str(c), ["Director"])[0] and not re.search(r"\brate\b|%|\btds\b|\btax\b|\bnet\b|\btotal\b|\bdate\b|\bnos?\b|\bnumber\b|\blimit\b", c, re.I)]


def _of_a_list(t: Table) -> Read | None:
    """The payments of a listing with one row for each; None when the listing is about something else."""
    headings = " | ".join(map(str, t.columns))
    about = " ".join([*t.titles, t.name, t.source]).replace("_", " ")
    tds = next((c for c in t.columns if re.search(r"\btds\b|\btax\s+deducted\b", c, re.I) and not re.search(r"\brate\b|%|\bsec(?:tion)?\b|\bdate\b|challan|certificate|\bnet\b|after|limit|\bon\s+which\b|liable|applicable|receivable", c, re.I)
                and (_is_amounts(t, c) or all(_NIL.match(_text(r, c)) for r in t.records))), None)
    interest = _interest_paid(t, about, tds)
    of_directors = law()["directors"]["who"].search(" | ".join([about, *(c for c in t.columns if re.search(r"\bname\b|\bparty\b|^\W*directors?\W*$", c, re.I))]))
    if not of_directors and (_HAS_ITS_OWN.search(about) and not re.search(r"\b(?:payments?|expenses?|purchases?)\b", about, re.I) or re.search(r"\bbasic\s+(?:pay|salary)\b|\bgross\s+salary\b|\bemp(?:loyee)?\b|\bcustomers?\b|\bbuyers?\b", headings, re.I)) \
            or re.search(r"receivable|refund|\bsalar" + ("" if interest else r"|\binterest\b"), str(tds or ""), re.I):
        return None
    book = _Book(t)
    if tds is None and not interest and (book.cash_book or book.bank_book or not book.date or _A_BALANCE.search(headings) or _NOT_SPENT_YET.search(f"{about} {headings}") or not (_SPENT.search(f"{about} {headings}") or by_words(about))):
        return None
    party = book.party or _find(t, r"\bdeductee\b|\bcontractor\b|\blandlord\b|\bconsultant\b|\bname\s+of\b|\blender\b|\bdepositor\b|\bdirectors?\b", False)
    by_column = _paid_to_directors(t, about, party, tds)
    amount, said = _amount_column(t, tds)
    if by_column:
        amount, said = lambda r: sum(_figure(r, c) or 0 for c in by_column), "the columns " + ", ".join(f"“{c}”" for c in by_column)
    elif interest:
        amount, said = lambda r: _figure(r, interest), f"the column “{interest}”"
    if amount is None:
        said_so = _SPENT.search(" ".join([about, *(str(c) for c in t.columns if c != tds)]))
        return Read(has_tds=True, lacks="it has a column for TDS and none for the amount paid or credited") if tds and said_so else None
    section = next((c for c in t.columns if re.search(r"\bsec(?:tion)?\b|\bu/s\b", c, re.I) and not re.search(r"certificate|\b197\b|\blower\b|declaration", c, re.I)), None)
    pan, gstin = _find(t, r"\bpan\b"), _find(t, r"\bgstin\b|gst\s*(?:no|reg)", False)
    kind = _find(t, r"\b(?:status|constitution)\b|\b(?:payee|deductee|party|vendor)\s*(?:type|category|status)\b|\btype\s+of\s+(?:party|payee|deductee|vendor)\b", False)
    certificate = next((c for c in t.columns if re.search(r"\bcertificate\b|\b197\b|\blower\b|\bldc\b", c, re.I)), None)
    declaration = _find(t, r"declaration|44\s*ae|goods\s+carriages|\b15\s*-?\s*[gh]\b", None)
    senior = _find(t, r"\bsenior\b", None)
    months = next((c for c in t.columns if re.search(r"^\W*(?:no\.?\s+of\s+|number\s+of\s+)?months?\W*$", c, re.I) and _is_amounts(t, c)), None)
    days = _date_columns(t)
    date = next((c for c in days if re.search(r"payment|credit|paid|booking|voucher|posting", c, re.I)), next((c for c in days if not _ANOTHER_DAY.search(c)), None))
    taken = {party, section, pan, gstin, kind, certificate, declaration, senior, book.voucher, book.bill, *days}
    texts = [c for c in t.columns if c not in taken and t.kinds.get(c) == "text" and not re.search(r"\bmode\b|\bbank\b|\bstate\b|\baddress\b|\bpaid\s+(?:by|through)\b", c, re.I)]
    nature = [c for c in texts if re.search(r"nature|purpose|category|\bfor\b|service|account|head|ledger|expense", c, re.I)]
    words = [*nature, *(c for c in texts if c not in nature and re.search(r"narrat|particular|descri|detail|remark|\bitem\b", c, re.I))] or texts     # a project, branch or place says nothing of what was bought
    over = "" if nature else " | ".join(x for x in [t.name, *t.titles] if not _A_COMPANY.search(x))
    title = "interest" if interest and not by_column else next((k for k in map(by_words, over.split(" | ")) if k), "")
    post = ["Director"] if party and law()["directors"]["who"].search(party) else []
    out = Read(has_tds=tds is not None, said=said)
    for r in t.records:
        what = next((x for x in (_text(r, c) for c in words) if by_words(x)), "") or next((x for x in (_text(r, c) for c in words) if x), "")
        if re.search(r"\b(?:opening|closing)\s+balance\b|\bbrought\s+forward\b|\bcarried\s+forward\b", what, re.I):
            continue
        paid, held = amount(r), num(r.get(tds)) if tds else None
        if paid is None or tds and held is None and not _NIL.match(_text(r, tds)):
            out.unread += any(_text(r, c) for c in (party, tds) if c)
            continue
        stated, who = _bare(_text(r, section)), _text(r, party) or book.payee(r)
        if by_column:                                      # what each figure is stands above it
            number = _PAN.search(_text(r, pan).upper().replace(" ", "")) if pan else None
            out.lines += _by_column(Line(t, r, who, paid, held, _date(r[date]) if date else None, ["director"], pan=number.group() if number else "", asks_pan=bool(pan), payee=_text(r, kind)), by_column, [_text(r, c) for c in [kind, *texts] if c], stated)
            continue
        told, meant = by_words(what), by_section(stated)
        cells = [_text(r, c) for c in dict.fromkeys([kind, *texts]) if c]
        director, unsure = of_a_director(" | ".join(_text(r, c) for c in words), [*cells, *post], who, stated)
        if not director and not told and over and not interest:
            director, unsure = of_a_director(over, [*cells, *post], who, stated)
        if director:                                       # before anything else: a commission to a director is no brokerage, whatever section is named
            says = law()["directors"]
            what = next((x for x in cells if any(says[k].search(x) for k in ("fee", "salary", "remuneration"))), what or over)
        heads = [director] if director else [told or title] if meant is None and (told or title) else meant or []
        if not director and meant and len(meant) > 1 and told in meant:
            heads = [told]
        elif not director and meant and told == "transport" and "contract" in meant:
            heads = [told]
        if not heads:
            out.other[f"section {stated}" if meant == [] else what or "no words"].append(paid)
            continue
        same_section = {_head(h)["section"][:4] for h in heads}
        misnamed = stated if director and not unsure and meant is not None and not _head(director)["stated"].search(stated) and not {_head(h)["section"][:4] for h in meant} & same_section else ""
        told_in = [_text(r, c) for c in dict.fromkeys([declaration, certificate, *texts]) if c]
        declared = None if not declaration else bool(_YES.match(_text(r, declaration))) if _text(r, declaration) else False
        if heads == ["interest"] and any(_FORM_15.search(x) and not _NOT_YET.search(x) for x in told_in):
            declared = True
        old = bool(_YES.match(_text(r, senior))) if senior and _text(r, senior) else True if any(re.search(r"\bsenior\s+citizen", x, re.I) and not re.search(r"\bnon?\b|\bnot\b", x, re.I) for x in cells) else None if not senior else False
        number = _PAN.search(_text(r, pan).upper().replace(" ", "")) if pan else None
        from_gst = re.fullmatch(r"\d{2}([A-Z]{5}\d{4}[A-Z])\w{3}", _text(r, gstin).upper()) if gstin else None
        line = Line(t, r, who, paid, held, _date(r[date]) if date else None, heads, what or stated, stated if meant and not director else "",
                    told if meant and told and not director and _head(told)["section"][:4] not in same_section else "", number.group() if number else from_gst.group(1) if from_gst else "", bool(pan),
                    _text(r, kind), "" if _NIL.match(_text(r, certificate)) else _text(r, certificate), declared, max(_figure(r, months) or 1, 1), unsure, misnamed, old)
        out.lines.append(line)
    return out


def _by_column(row: Line, columns: list[str], cells: list[str], stated: str) -> list[Line]:
    """One row of a list of directors as a payment for each of its columns. One figure of TDS for salary and for a fee together tells nothing of either."""
    paid = [(c, *of_a_director(c, [*cells, "Director"], f"{row.party} (Director)", stated), _figure(row.record, c) or 0) for c in columns]
    paid = [x for x in paid if x[3] and x[1]]
    mixed = len({k for _, k, _, _ in paid}) > 1 and row.tds is not None
    out: list[Line] = []
    for c, k, unsure, amount in paid:
        first = not any(x.heads == [k] for x in out)
        held = None if not first or mixed and k != "salary" else row.tds
        out.append(Line(**{**row.__dict__, "amount": amount, "tds": held, "heads": [k], "what": c,
                           "unsure": _TOGETHER if mixed and k != "salary" else unsure}))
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
        known, unsure = [], {}
        for r in spent:
            account, narration = _text(r, book.account), _text(r, book.narration)
            k, unsure[id(r)] = of_a_director(f"{account} | {narration}", [_text(r, book.party)], party)
            k = k or by_words(account) or by_words(narration)
            if k and (k != "salary" or any(law()["directors"][w].search(x) for w, x in (("who", account), ("to", narration), ("in_name", party)))):
                known.append((r, k))                       # not the salaries of everybody with a director among them
        for r in spent:
            if not any(r is x for x, _ in known):
                out.other[_text(r, book.account)].append(_figure(r, book.debit) or 0)
        whole = sum(_figure(r, book.debit) or 0 for r, _ in known)
        if held > 0 and not known and party:
            out.loose[_same(party)] += held
        for r, k in known:
            amount = _figure(r, book.debit) or 0
            out.lines.append(Line(t, r, party, amount, max(held, 0) * amount / whole if out.has_tds else None, _date(r[book.date]) if book.date else None, [k], _text(r, book.account), unsure=unsure[id(r)]))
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
    notes: list[str] = field(default_factory=list)    # what of the law itself is not confirmed
    monthly: bool = False
    year: str = ""
    aside: str = ""                     # "free" when the section itself asks for no tax from this payee, "elsewhere" when it is not worked out here
    if_short: str = ""                  # what follows when the tax is not made good
    without_source: list[str] = field(default_factory=list)     # what of it rests on a rate without a primary source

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
    if _head(line.heads[0]).get("declaration") and line.declared:
        return 0.0, 0.0, [f"{_head(line.heads[0])['declaration']} is to be seen"]
    if _head(line.heads[0]).get("nil_with") and payee is not None:
        if line.declared and line.pan:
            return 0.0, 0.0, []
        if line.declared is None and not line.tds:
            return 0.0, highest, [f"no tax is right only with {_head(line.heads[0])['nil_with']}"]
    return lowest, highest, asks


def _year_limit(lines: list[Line], rule: dict[str, Any], payer: str) -> tuple[float, float, str]:
    """The limit of the year, twice when the file leaves it open whether the payee is a senior citizen, and what is to be looked at."""
    special = (rule.get("by_payer") or {}).get(payer)
    if not special:
        return rule["year"], rule["year"], ""
    old = next((x.senior for x in lines if x.senior is not None), None)
    pan = next((x.pan for x in lines if x.pan), "")
    if old:
        return special["senior"], special["senior"], ""
    if old is None and (pan[3:4] == "P" or not pan and _payee(lines) != "other"):
        return special["year"], special["senior"], f"the limit is {_money(special['senior'])} for a senior citizen and {_money(special['year'])} for anybody else; the file does not say which"
    return special["year"], special["year"], ""


def _test(party: str, lines: list[Line], period: dict[str, Any], named: bool, payer: str = "") -> Tested:
    """One group of payments held to the limit and the rate of its year."""
    rule = period["heads"][lines[0].heads[0]]
    head = _head(lines[0].heads[0])
    called = (period.get("called") or {}).get(lines[0].heads[0]) or (next((s["section"] for s in law()["sections_with_two_rates"] if len(lines[0].heads) > 1 and lines[0].heads[0] in s["heads"]), "") or head["section"])
    called = ((rule.get("by_payer") or {}).get(payer) or {}).get("called", called)
    paid = sum(x.amount for x in lines)
    done = Tested(party, called, lines, paid, only_if=rule.get("only_if", ""), year=period["year"], if_short=period.get("if_short", ""))
    done.without_source = [f"{_head(k)['for']}, {period['year']}" for k in lines[0].heads if not primary(period, k)]
    done.notes = [period["heads"][k]["to_check"] for k in lines[0].heads if period["heads"][k].get("to_check")]
    shown = [x.tds for x in lines if x.tds is not None]
    done.held = sum(shown) if shown else None
    exempt = head.get("exempt")
    if head.get("not_tested"):
        done.aside, done.why = "elsewhere", head["not_tested"]
        return done
    if exempt and named and exempt["payee"].search(party):
        done.aside, done.why = "free", exempt["why"]
        return done
    parts: list[tuple[Line, float]] = []
    unsure = False
    low_limit, high_limit, ask = _year_limit(lines, rule, payer) if "year" in rule else (0.0, 0.0, "")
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
    elif paid > low_limit:
        limit = f"{_money(low_limit)} in the year" if low_limit else ""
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
        if paid <= high_limit:
            unsure = True
            done.asks.append(ask)
    else:
        parts = [(x, x.amount) for x in lines if "single" in rule and x.amount > rule["single"]]
        done.why = f"single payments above {_money(rule['single'])}" if parts else "not above " + (f"{_money(rule['single'])} at a time or " if "single" in rule else "") + f"{_money(low_limit)} in the year"
    if parts and exempt and not named:
        unsure = True
        done.asks.append(exempt["unnamed"])
    society = law()["payers"].get(payer, {}).get("ask") if exempt else None
    if parts and society:
        unsure = True
        done.asks.append(society)
    payee = _payee(lines)
    no_pan = any(x.asks_pan for x in lines) and not any(x.pan for x in lines)
    used: dict[str, None] = {}
    for x, on in parts:
        low, high, asks = _rates(x, period, payee, no_pan)
        done.on += on
        done.low += 0 if unsure or x.unsure else on * low / 100
        asks += [x.unsure] if x.unsure else []
        done.high += on * high / 100
        used[_percent(low) if low == high else f"{_percent(low)} to {_percent(high)}"] = None
        done.asks += [a for a in asks if a not in done.asks]
    if unsure and "month" in rule:
        done.asks.append(f"the limit of {_money(rule['month'])} is for one month, and these payments have no date")
    done.low, done.high, done.rate = round(done.low, 2), round(done.high, 2), ", ".join(used)
    if no_pan and parts:
        done.why += f"; no valid PAN is shown, so {done.rate} under {_without_pan(period)['rule']}"
        done.notes += filter(None, [_without_pan(period).get("to_check")])
    if not named and not parts:
        done.why += " (no party is named, so each payment was taken alone)"
    return done


def _test_all(read: list[Read], fallback: dt.date | None, payer: str = "") -> tuple[list[Tested], dict[str, int]]:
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
        done = _test(group[0].party or f"No party named: {group[0].what}", group, period, bool(group[0].party), payer)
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
    """TDS deducted from each party against what the sections of tds_rates.json ask for."""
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
    payer = _payer(t, data)
    year_end = data.end_for(t) or _year_named(t)
    tested, outside = _test_all(read, year_end, payer)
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
        held = "no TDS of its own shown" if _TOGETHER in x.asks else "no TDS deducted" if not x.held else f"TDS of {_money(x.held)} deducted"
        remark = {"free": "No tax due", "elsewhere": f"Under section {x.section}"}.get(x.aside, "Below the limit" if not x.on else "In order")
        if x.short:
            remark = "Missing" if not x.held else "Short"
            findings.append(f"{x.party} ({x.section}, {words}): {held}, {_money(x.low)} due at {x.rate} on {_money(x.on)} ({x.why}). Short: {_money(x.short)}" + (f", if {x.only_if}" if x.only_if else "") + f". {x.if_short}.")
        elif x.open:
            remark = f"To confirm, {_money(x.low)} to {_money(x.high)} due"
            findings.append(f"To confirm, {x.party} ({x.section}, {words}): {held} on {_money(x.on)}. " + "; ".join(x.asks)[:1].upper() + "; ".join(x.asks)[1:] + ".")
        elif x.held and x.held - x.high > x.tolerance and x.aside != "elsewhere":
            remark = "More than the rate" if x.on else f"{remark}, deducted all the same"
        by_table: dict[int, list[Line]] = defaultdict(list)
        for line in x.lines:
            by_table[id(line.table)].append(line)
        rows.append(_traced([x.party, x.section, words, len(x.lines), x.paid, x.on, x.rate or None, x.low if x.on and not x.open else None, x.held, x.short or None, "; ".join([remark, x.why, *(x.asks if not x.open else [])]), x.if_short if x.short else None],
                            *(_seen_in(group[0].table, [line.record for line in group]) for group in by_table.values())))
    for x in tested:
        wrong = next((line for line in x.lines if line.misnamed), None)
        if wrong:
            findings.append(f"Section to check, {x.party}: section {wrong.misnamed} is named, while “{wrong.what}” is under section {x.section} ({_head(x.lines[0].heads[0])['for']}).")
        elsewhere = next((line for line in x.lines if line.elsewhere), None)
        if elsewhere is None:
            continue
        period = _period(elsewhere.day) or next(p for p in law()["periods"] if p["year"] == (_year(elsewhere.day) if elsewhere.day else law()["periods"][-1]["year"]))
        other = [Line(**{**line.__dict__, "heads": [line.elsewhere], "elsewhere": ""}) for line in x.lines if line.elsewhere == elsewhere.elsewhere]
        there = _test(x.party, other, period, True, payer)
        if there.low - (there.held or 0) > there.tolerance and there.low > x.low + x.tolerance:
            findings.append(f"Section to check, {x.party}: section {elsewhere.stated} is used, while “{elsewhere.what}” points to {there.section} ({there.rate}); TDS would then be {_money(there.low)} against {_money(there.held or 0)} deducted. {there.if_short}.")
    short = [x for x in tested if x.short]
    sure = sum(x.short for x in short if not x.only_if)
    if len(short) > 1 and sure:
        findings.append(f"In total {_money(sure)} of TDS is short or missing" + (f", without the parties under section {next(x.section for x in short if x.only_if)}" if any(x.only_if for x in short) else "") + ". " + " ".join(f"{s}." for s in dict.fromkeys(x.if_short for x in short)))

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
    bare = dict.fromkeys(what for x in tested for what in x.without_source)
    if bare:
        reasons.append(f"no Act, Finance Act or notification is held as the source of the rate for {_listed(bare, 4)}, so the result for it is not certain")
    if reasons:
        unable["tds"] = "; ".join(reasons)
        if not tested:
            return cannot(unable["tds"], True)
    others: dict[str, list[float]] = defaultdict(list)
    for r in read:
        for what, amounts in r.other.items():
            others[what] += amounts
    named = sorted(others.items(), key=lambda x: -sum(x[1]))
    periods = [p for p in law()["periods"] if any(_period(line.day or year_end) is p for r in read for line in r.lines)]
    days = [line.day for r in read for line in r.lines if line.day]
    used = {p["year"]: list(dict.fromkeys(k for x in tested if x.year == p["year"] for k in x.lines[0].heads)) for p in periods}
    laws = [f"{p['year']}, {p['act']}: " + "; ".join(dict.fromkeys(p["heads"][k].get("law", _head(k)["section"]) for k in used[p["year"]])) for p in periods if used[p["year"]]]
    sources = {s["title"]: f"{s['title']} ({s['by']}, {s['url']}, looked up on {s['read_on']})" for p in periods for k in used[p["year"]] for s in primary(p, k)}
    basis = [f"Rates and limits: {'. '.join(laws)}", f"Primary sources: {'; '.join(sources.values()) or 'none'}", *(p["note"] for p in periods if p.get("note")),
             f"The amount is {next((r.said for r in read if r.said), 'as shown')}; tax is worked out on the amount without GST where GST is shown separately",
             "Limits are held against the payments in this file" + (f", {min(days):%d-%m-%Y} to {max(days):%d-%m-%Y}" if days else "") + "; payments to the same party outside it could take a party over a limit"]
    if any(x.monthly for x in tested):
        basis.append("Rent paid at one time is taken as the rent of that month" + (", or of the number of months the file gives" if any(line.months > 1 for r in read for line in r.lines) else ""))
    limits = [law()["to_check"][:1].upper() + law()["to_check"][1:] + "."]
    for p in periods:
        open_points = [*dict.fromkeys(note for x in tested if x.year == p["year"] for note in x.notes), *([p["if_short_to_check"]] if p.get("if_short_to_check") and any(x.short and x.year == p["year"] for x in tested) else [])]
        if open_points:
            limits.append(f"To check for {p['year']}: {'; '.join(open_points)}.")
    if named:
        basis.append(f"Not under any of the sections tested here by their words, so not tested: {_many(sum(len(a) for _, a in named), 'payment')} of {_money(sum(sum(a) for _, a in named))}: " + _listed((f"{what} {_money(sum(a))}" for what, a in named), 8))
    right = sum(1 for x in tested if x.on and not x.short and not x.open)
    below = sum(1 for x in tested if not x.on and not x.aside)
    count = [(len(short), "short or missing"), (sum(x.open for x in tested), "to confirm"), (right, "in order"), (below, "below the limit"), (sum(x.aside == "free" for x in tested), "paid to a payee from whom no tax is deducted"),
             (sum(x.aside == "elsewhere" for x in tested), "salary of a director, not worked out here")]
    return Procedure("tds", title, where, ["Party", "Section", "What for", "Payments", "Paid or credited", "TDS due on", "Rate", "TDS due", "TDS deducted", "Short", "Result", "If not made good"], rows, findings,
                     {"tested": len(tested), "short": sure}, [5, 6, 8, 9, 10], covers=("tds",), only_if_asked=True, unable=unable, table=tuple(family) if len(family) > 1 else t,
                     answer=f"{_many(len(tested), 'party', 'parties')} tested section by section: " + ", ".join(f"{n} {words}" for n, words in count if n) + ".",
                     clear=f"The TDS of {_many(len(tested), 'party', 'parties')} is in order.", basis=". ".join(basis) + ".", limits=limits)
