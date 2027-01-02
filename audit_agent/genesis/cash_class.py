"""Under which head of the balance sheet a bank account stands: cash and cash equivalents, other bank balances, other financial assets,
borrowings or a book overdraft. What no file says is asked, never guessed.

A cash credit, an overdraft or a loan is money the bank has lent. Ind AS 7 lets a bank overdraft into cash and cash equivalents only when
it is repayable on demand and forms part of how the entity manages its cash, so it is put under borrowings and the user is asked. The
original maturity of a deposit, from the day it was placed, decides only whether it is a cash equivalent (Ind AS 7 para 7). Every other
deposit is current or not by the time left after the balance sheet date (Schedule III).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from difflib import get_close_matches
from typing import Any, Iterable, Sequence

import pandas as pd

from audit_agent.genesis import amounts, when, wording
from audit_agent.workpapers.procedures import _END, _START

CASH = "Cash and cash equivalents"
OTHER = "Bank balances other than cash and cash equivalents"
LONG = "Other financial assets (non-current)"
BORROWINGS = "Borrowings"
BOOK = "Other financial liabilities - book overdraft"
BASIS = "Ind AS 7 para 7 and Schedule III"
_LENT = {"overdraft": "an overdraft", "overdrafts": "an overdraft", "od": "an overdraft", "occ": "a cash credit account", "cc": "a cash credit account", "wcdl": "a loan", "loan": "a loan", "loans": "a loan",
         "ओवरड्राफ्ट": "an overdraft", "ऋण": "a loan", "लोन": "a loan", "कर्ज": "a loan"}
_PAIRS = {("cash", "credit"): "a cash credit account", ("o", "d"): "an overdraft", ("c", "c"): "a cash credit account", ("over", "draft"): "an overdraft", ("packing", "credit"): "a loan",
          ("कैश", "क्रेडिट"): "a cash credit account", ("नकद", "ऋण"): "a cash credit account"}
# what makes an account an asset although a loan is named beside it, as the user gave it: a deposit, money that is tied up, money the company has given
_DEPOSIT, _TIED, _GIVEN = ("deposit", "fd", "fds", "fixed"), {"lien": "is under lien", "margin": "is margin money", "earmarked": "is earmarked"}, ("advance", "employees", "staff")
_ON_CALL = frozenset("current saving savings demand चालू बचत".split())           # "savings deposit": no term to ask for
_BALANCE = frozenset("balance balances amount outstanding book books ledger statement closing gl tb शेष बैलेंस राशि".split())
_NO_BALANCE = frozenset("difference differences diff variance farak limit limits sanctioned adjustment adjustments unreconciled opening change movement interest charges rate अंतर फर्क".split())
_PLACED = re.compile(r"opened|opening date|placed|invested|value date|renewed on", re.I)           # the day a deposit was made, beside what _START knows
_TENURE = re.compile(r"\b(?:tenure|tenor|term|period|duration)\b", re.I)


def is_cash(value: Any) -> bool:
    words = [w for w in wording.split(value) if w != "and"][:3] if isinstance(value, str) else []
    return words[:2] == ["cash", "cash"] and words[2:] in (["equivalent"], ["equivalents"])


def head(value: Any) -> str:
    """Which of the five heads a text names, however it is written; empty for any other."""
    words = wording.split(value) if isinstance(value, str) else []
    if is_cash(value):
        return CASH
    if words[:1] == ["borrowings"] or words == ["borrowing"]:
        return BORROWINGS
    if "overdraft" in words and ("liabilities" in words or words[0] == "book"):
        return BOOK
    if "other" in words and "bank" in words[:3] and {"balance", "balances"} & set(words[:3]):
        return OTHER
    return LONG if words[:1] == ["other"] and "financial" in words and {"asset", "assets"} & set(words) and ("non" in words or "noncurrent" in words or "current" not in words) else ""


def is_balance(heading: str) -> bool:
    words = set(wording.split(heading))
    return bool(words & _BALANCE) and not words & _NO_BALANCE


# ------------------------------------------------------------------------------------------- what the texts of an account say
@dataclass
class Nature:
    lent: str = ""            # "an overdraft": the bank has lent it
    first: bool = False       # the loan is named before the deposit: "OD against FD"
    deposit: bool = False
    tied: str = ""            # "is under lien"
    given: bool = False       # a loan or an advance the company has given
    on_call: bool = False     # a current or a savings account, cash in hand


def _like(word: str, names: Iterable[str]) -> str:
    return word if word in names else next(iter(get_close_matches(word, [n for n in names if len(n) > 4], 1, 0.85)), "") if len(word) > 4 else ""


def nature(texts: Iterable[Any]) -> Nature:
    """The first text that speaks of a loan or of a deposit says what the account is ("Term loan", and in another column "secured by FD").
    What stands beside a deposit ("under lien for a term loan") does not make it a loan."""
    out = Nature()
    for text in texts:
        words = wording.split(text) if isinstance(text, str) else []
        out.on_call |= bool(_ON_CALL & set(words)) or words[:1] == ["cash"]
        loans = [(n, _LENT[w]) for n, w in enumerate(words) if w in _LENT] + [(n, _PAIRS[p]) for n, p in enumerate(zip(words, words[1:])) if p in _PAIRS]
        at, lent = min(loans, default=(-1, ""))
        fixed = [n for n, w in enumerate(words) if w != "deposited" and (k := _like(w, _DEPOSIT) or ("deposit" if when.same_event(w, "deposit") else "")) and not (k == "fixed" and lent and words[n + 1:n + 2] != ["deposit"])]      # "fixed rate term loan"
        tied = [(n, _TIED[k]) for n, w in enumerate(words) if (k := _like(w, _TIED))]
        if "dividend" in words and (len(words) <= 6 or {"unpaid", "unclaimed"} & set(words)):
            tied.append((words.index("dividend"), "is an unpaid dividend account"))
        to = words[at + 1:at + 3] if lent == "a loan" else []
        if any(_like(w, _GIVEN) for w in words) or to[:1] == ["to"] and to[1:] and not (to[1][0].isdigit() or to[1] in when.MONTHS):      # "loan to employees", "loan to a subsidiary"; not "loan to 2027"
            return Nature(given=True)
        if (fixed or tied) and not (out.lent and not out.first):
            out.deposit |= bool(fixed) and not (_ON_CALL & set(words) and not {"fixed", "fd"} & set(words))
            out.tied = out.tied or (tied[0][1] if tied else "")
            if lent and not out.lent:
                out.lent, out.first = lent, at < min([*fixed, *(n for n, _ in tied)])
        elif lent and not (out.lent or out.deposit or out.tied):
            out.lent = lent
    return out


def below_nil(balances: Iterable[Any]) -> float | None:
    return next((float(v) for v in balances if isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(v) and v < 0), None)


def why_not(texts: Iterable[Any], balances: Iterable[Any]) -> str:
    """Why an account is money owed and no asset; empty when nothing speaks against it. A loan, an overdraft or a cash credit is one only when its
    balance is below nil or its texts name no asset."""
    got, below = nature(texts), below_nil(balances)
    if below is None:
        return f"is {got.lent}" if got.lent and not (got.deposit or got.tied or got.given) else ""
    return (f"is {got.lent} with a negative balance" if got.lent else "has a negative balance") + f" ({below:,.2f})"


# ------------------------------------------------------------------------------------ the original maturity, and the day it falls due
@dataclass
class Term:
    """How long a deposit was made for. ``longest``: 3 or 12 when it is no longer than so many months, 99 when it is longer; 0 when nobody can tell."""
    longest: int = 0
    said: str = ""
    months: float = 0.0
    days: float = 0.0
    due: Any = None           # the day it falls due
    made: Any = None          # the day it was made, where the length is counted from it


def _of(months: float, days: float) -> int:
    for most, in_days in ((3, 92), (12, 366)):
        if days <= in_days if not months else months + days / 31 <= most:
            return most
    return 99


def stated(text: str) -> Term:
    """"6 months", "180 days", "1 year 3 months", "12M". Two periods that class the deposit in two ways tell nothing."""
    found = [(k, float(v), said) for (k, v), said in amounts.figures(text).items() if k in ("months", "days") and isinstance(v, float)]
    for short in re.finditer(r"(?<![\w.])(\d+(?:\.\d+)?)\s?([MDY])\b", text, re.I):
        found.append(("days" if short[2] in "dD" else "months", float(short[1]) * (12 if short[2] in "yY" else 1), short.group()))
    if not found:
        return Term()
    if len(found) == 2 and re.search(rf"{re.escape(found[0][2])}\W*(?:and\W+)?{re.escape(found[1][2])}", text) and (found[0][0], found[1][0]) != ("days", "months") and (found[1][0] == "days" or found[0][1] >= 12 > found[1][1]):
        months, left = sum(v for k, v, _ in found if k == "months"), sum(v for k, v, _ in found if k == "days")
        return Term(_of(months, left), f"{found[0][2]} {found[1][2]}", months, left)
    ways = {_of(v, 0) if k == "months" else _of(0, v) for k, v, _ in found}
    if len(ways) != 1:
        return Term()
    kind, value, said = found[0]
    return Term(ways.pop(), said, *((value, 0.0) if kind == "months" else (0.0, value)) if len(found) == 1 else (0.0, 0.0))


def _day(value: Any) -> pd.Timestamp | None:
    if isinstance(value, str):
        days = [p for p in when.points(when.plain(value)) if p.what == "day" and p.dated]
        return pd.Timestamp(days[0].first) if len(days) == 1 and days[0].to - days[0].at >= 0.6 * len(value.strip()) else None
    return pd.Timestamp(value).normalize() if isinstance(value, (date, datetime, pd.Timestamp)) and value == value else None


def _between(start: Any, end: Any) -> Term:
    longest = next((m for m in (3, 12) if end <= start + pd.DateOffset(months=m)), 99)
    return Term(longest, f"{start:%d %b %Y} to {end:%d %b %Y}", due=end, made=start)


def _after(start: Any, made: Term) -> Any:
    """The day a deposit falls due that was made on ``start`` for so long; None when its length is not known to the month or the day."""
    return start + pd.DateOffset(months=int(made.months), days=round(made.days + made.months % 1 * 30)) if made.months or made.days else None


def term(fields: Sequence[tuple[str, Any]], got: Nature) -> Term:
    """The original maturity of an account and the day it falls due, from all its row says: the days it was made and falls due, its tenure, its name ("FD 6 months")."""
    days = [(h, d) for h, v in fields if not set(wording.split(h)) & _BALANCE and (d := _day(v)) is not None]
    due = [d for h, d in days if _END.search(h)]
    own = [d for h, d in days if not _END.search(h) and (_START.search(h) or _PLACED.search(h) or not [w for w in wording.split(h) if w not in ("date", "dt", "of", "on") and not _like(w, _DEPOSIT)])]
    found: list[Term] = []
    if due and (before := [d for d in own if d < max(due)]):
        found.append(_between(max(before), max(due)))
    for h, v in fields:
        if not isinstance(v, str) and isinstance(v, (int, float)) and v == v and v > 0 and _TENURE.search(h) and not _END.search(h):
            v = f"{v:g} " + next((w for w in wording.split(h) if any(p.fullmatch(w) for p, _, _ in amounts._PERIODS)), "")
        elif not isinstance(v, str) or not (_TENURE.search(h) or nature([v]).deposit):
            continue
        said = [p for p in when.points(when.plain(v)) if p.what == "day" and p.dated]
        if len(said) == 1 and not due and _END.search(v[:said[0].at]):          # "FD maturing 15 June 2026"
            due = [pd.Timestamp(said[0].first)]
        found.append(_between(pd.Timestamp(said[0].first), pd.Timestamp(said[1].first)) if len(said) == 2 and said[0].first < said[1].first else stated(v))
    found = [t for t in found if t.longest]
    falls = [max(due)] if due else [d for t in found if (d := t.due if t.due is not None else _after(max(own), t) if own else None) is not None]
    out = found[0] if found else Term()
    if len({t.longest == 3 for t in found}) > 1 or not due and len({t.longest for t in found}) > 1:
        out = Term(0, " but also ".join(dict.fromkeys(t.said for t in found)))
    return replace(out, due=falls[0] if falls else None)


# --------------------------------------------------------------------------------------------------------------- the head
def placed(texts: Sequence[Any], balances: Sequence[Any], fields: Sequence[tuple[str, Any]], ends: Any = None) -> tuple[str, str, str]:
    """(the head an account stands under, why, what is asked). The head is empty when only the user can tell; all three are when the texts say nothing.
    "plain": an account of every day, which needs no word in the reply."""
    got, owed = nature(texts), why_not(texts, balances)
    if owed:
        return (BORROWINGS, owed, "lent") if got.lent else (BOOK, owed, "book")
    if got.given:
        return "", "is a loan or an advance the company has given and no bank balance", "head"
    if got.lent and got.first:
        return "", f"names {got.lent} first and a deposit after it", "which"
    runs = term(fields, got)
    if runs.longest == 3 and not got.tied:
        return CASH, f"was made for 3 months or less ({runs.said})", ""
    if got.tied and not got.deposit and runs.due is None and not runs.said and got.tied not in (_TIED["lien"], _TIED["margin"]):
        return OTHER, got.tied, ""                      # an unpaid dividend account falls due on no day
    if got.deposit or got.tied or runs.longest or runs.said:
        length = f"was made on {runs.made:%d %b %Y} for more than 3 months" if runs.made is not None else f"was made for more than 3 months ({runs.said})" if runs.longest else f"was made for {runs.said}"
        known = [*([got.tied] if got.tied else []), *([length] if runs.said and runs.longest != 3 else [])]
        if runs.due is None:
            return "", " and ".join([*known, "the file does not say when it falls due"]), "ends" if ends is None else "due" if got.tied or runs.longest else "both"
        falls = f"falls due on {runs.due:%d %b %Y}"
        if ends is None:
            return "", " and ".join([*known, falls]), "ends"
        after = pd.Timestamp(ends)
        if runs.due > after + pd.DateOffset(months=12):
            return LONG, " and ".join([*known, f"{falls}, more than 12 months after {after:%d %b %Y}"]), ""
        if got.tied or runs.longest or runs.due > after + pd.DateOffset(months=3):         # made before the year end, it was made for more than 3 months
            return OTHER, " and ".join([*known, f"{falls}, within 12 months of {after:%d %b %Y}"]), ""
        return "", " and ".join([*known, falls] if runs.said else [falls, "the file does not say when it was made"]), "term"
    return (CASH, "is a current or a savings account or cash in hand", "plain") if got.on_call and below_nil(balances) is None else ("", "", "")


_MADE = "It was made for 3 months or less"
_QUESTIONS = {"head": "Under which head should it stand?", "which": "Is it money the bank has lent, or the deposit itself?",
              "term": "Was it made for 3 months or less?", "due": "When does it fall due?", "both": "When does it fall due, or was it made for 3 months or less?", "ends": "Which is the balance sheet date?"}


def _told(names: Sequence[tuple[str, str]]) -> str:
    return "; ".join(f"{name} {why}" for name, why in names[:6]) + (f"; and {len(names) - 6} more" if len(names) > 6 else "")


def _asked(names: Sequence[tuple[str, str]], column: str) -> str:
    return (f"{_told(names)}, so “{column}” says {BORROWINGS}. Ind AS 7 lets a bank overdraft into cash and cash equivalents only if it is repayable on demand and forms part of the company's cash management. "
            "Is that so here? If yes, tell me and I will move it.")


def _booked(names: Sequence[tuple[str, str]], column: str) -> str:
    return (f"{_told(names)} and nothing in the file calls it an overdraft or a cash credit, so “{column}” says {BOOK} (Schedule III). "
            f"Has the bank lent this money? If yes, tell me and I will move it to {BORROWINGS}.")


def _texts(fields: Sequence[tuple[str, Any]]) -> list[str]:
    return [v for _, v in fields if isinstance(v, str)]


def _called(table: Any, column: str, n: int) -> str:
    """The account of a row by as many of its texts as tell it from every other row: "Sagar Bank 90060"."""
    said: list[str] = []
    same = list(range(len(table)))
    for k in table.columns:
        v = table[k].iloc[n]
        if k != column and not str(k).startswith("_") and isinstance(v, str) and v.strip():
            left = [r for r in same if table[k].iloc[r] == v]
            if not said or len(left) < len(same):
                said.append(v.strip()[:60])
            same = left
            if len(same) == 1:
                break
    return " ".join(said)


def put_right(made: Any, request: str = "") -> None:
    """The class of each account of a finished table (runner.Made). What the row of the file settles is put there, what nobody can tell is left
    blank and asked. Where a row adds several accounts up, it cannot be moved by itself: then it is a fault. A head the user has named in the
    request keeps the user's wording."""
    table, f = made.table, made.main
    if table is None or not len(table):
        return
    for c in made.sheet.columns:
        heads = [head(v) for v in table[c.name]] if c.name in table else []
        if not {CASH, OTHER} & set(heads):
            continue
        mine = c.how != "copy"                           # the client's own classes are not rewritten; what is wrong there is named by the check of the workbook
        whole = mine and all(h for h, v in zip(heads, table[c.name]) if isinstance(v, str) and v.strip())       # a list of bank accounts, no trial balance with all its heads
        names = {h: str(v) for h, v in zip(heads, table[c.name]) if h and (h in (CASH, BORROWINGS) or str(v).casefold() in request.casefold())}
        told: dict[str, list[tuple[str, str]]] = {"lent": [], "book": [], "": []}
        for n, now in enumerate(heads):
            if now != CASH and not (whole and now):
                continue
            behind = made.rows.of[n] if f is not None and n < len(made.rows.of) else []
            rows = [[(k, f.df[k].iloc[r]) for k in f.kinds] for r in behind]
            if len(behind) > 1:
                away = [(r, got) for r, fields in zip(behind, rows) if (got := placed(_texts(fields), [v for k, v in fields if is_balance(k)], fields, made.named_end))[1] and got[0] != now and (got[2], now) != ("plain", OTHER)]
                for where in dict.fromkeys(got[0] for _, got in away):
                    those = [int(f.df["_row"].iloc[r]) for r, got in away if got[0] == where]
                    made.faults.append(f"the row “{table[c.name].iloc[n]}” adds up {len(those)} accounts that {next(got[1] for _, got in away if got[0] == where)} (row {', '.join(map(str, those[:6]))} of the file). "
                                       + (f"They belong under '{where}'" if where else "So it is not certain that they belong there"))
                continue
            own = [(k, table[k].iloc[n]) for k in table.columns if k != c.name and not str(k).startswith("_")]
            fields = [*own, *(rows[0] if rows else [])]
            where, why, asked = placed(_texts(fields), [v for k, v in fields if is_balance(k)], fields, made.named_end)
            if not why or asked == "plain" and now == OTHER or not mine and asked not in ("lent", "book"):      # an "escrow current account" may well be tied up
                if whole and now in (OTHER, LONG, BOOK):
                    table.at[table.index[n], c.name] = names.get(now, now)
                continue
            name = _called(table, c.name, n) or f"row {n + 1}"
            table.at[table.index[n], c.name] = names.get(where, where) if where else None
            made.settled.add((c.name, n))
            if not where:
                because = f"{name}, because {why}" if why.startswith("the file") else f"{name}: it {why}"
                made.asked[(c.name, n)] = (asked, because if asked == "ends" else f"“{c.name}” is left blank for {because}. {_QUESTIONS[asked]}")
            elif asked != "plain" and (not asked or where != now or where == BOOK):
                told[asked].append((name, why if asked else f"{why}: {names.get(where, where)}"))
                if asked:
                    made.asked[(c.name, n)] = (asked, "")
        if told["lent"]:
            made.notes.append(_asked(told["lent"], c.name))
        if told["book"]:
            made.notes.append(_booked(told["book"], c.name))
        if told[""]:
            made.notes.append(f"“{c.name}” puts a deposit that was made for 3 months or less under cash and cash equivalents, and any other one by the time left after the balance sheet date ({BASIS}): {_told(told[''])}.")


def missing(made: Any) -> list[str]:
    """What only the user can tell, as long as nobody has: the cell is blank. The balance sheet date is one question, however many accounts wait for it."""
    open_ = [(column, kind, line) for (column, n), (kind, line) in made.asked.items() if line and made.table is not None and (column, n) not in made.typed and not isinstance(made.table[column].iloc[n], str)]
    out = [line for _, kind, line in open_ if kind != "ends"]
    for column in dict.fromkeys(c for c, kind, _ in open_ if kind == "ends"):
        waiting = [line for c, kind, line in open_ if (c, kind) == (column, "ends")]
        out.append(f"“{column}” is left blank for {'; '.join(waiting[:6])}{f'; and {len(waiting) - 6} more' if len(waiting) > 6 else ''}. Neither the files nor your message name the balance sheet date, and the class depends on the time left after it. {_QUESTIONS['ends']}")
    return out


def question(made: Sequence[Any]) -> Any:
    """The open question on one account, or on the balance sheet date of all, so that a plain "yes" or "1 June 2026" answers it; None when there is none or more than one."""
    from audit_agent.workpapers.corrections import Change, Figure, Unclear
    moved = [(one, column, n, asked) for one in made for (column, n), (asked, _) in sorted(one.asked.items())]
    if any(asked == "ends" for *_, asked in moved):        # it comes first: what else is open may be settled by it
        return Unclear("the balance sheet date", _QUESTIONS["ends"], lacks="ends", held=Change("the balance sheet date", ""))
    if len(moved) != 1 or moved[0][3] not in ("lent", "book", "term", "due", "both"):
        return None
    one, column, n, asked = moved[0]
    name = _called(one.table, column, n)
    if not name:
        return None
    clues = [w for w in wording.split(name) if len(w) > 1]
    if asked in ("term", "due", "both"):
        last = pd.Timestamp(one.named_end) + pd.DateOffset(months=12)
        options = {CASH: _MADE, OTHER: f"It {'' if asked == 'due' else 'was made for longer and '}falls due on or before {last:%d %b %Y}", LONG: f"It falls due after {last:%d %b %Y}"}
        options.pop({"term": LONG, "due": CASH}.get(asked, ""), "")
        return Unclear(f"{name}: {column}", _QUESTIONS[asked], list(options.values()), "term", Figure(f"{name}: {column}", None, clues=clues, heading=column, text=OTHER), [{"text": h} for h in options])
    put = BORROWINGS if asked == "book" else next((v for v in one.table[column] if is_cash(v)), CASH)
    return Unclear(f"{name}: {column}", f"Has the bank lent the money of {name}?" if asked == "book" else f"Is {name} repayable on demand and part of the company's cash management?", ["Yes", "No"],
                   held=Figure(f"{name}: {column} is {put}", None, clues=clues, heading=column, text=str(put)), choices=[{}, None])


def option(answer: str, options: Sequence[str]) -> int | str | None:
    """Which of the ``options`` of ``question`` an answer means: "it falls due on 1 June 2026", "1 Oct 2025 to 1 Apr 2026", "6 months". What it leaves open
    comes back as the next question, and None when it is no answer. A length alone is taken for neither the time it was made for nor the time left where the two
    would class the deposit in two ways."""
    from audit_agent.workpapers.corrections import chosen
    heads = [CASH if o.startswith(_MADE) else LONG if " after " in o else OTHER for o in options]
    last = pd.Timestamp(next(p.first for o in options for p in when.points(o) if p.what == "day"))
    words, soon = set(wording.split(answer)), last - pd.DateOffset(months=9)               # 3 months after the balance sheet date
    days = [pd.Timestamp(p.first) for p in when.points(when.plain(answer)) if p.what == "day" and p.dated]
    when_due = f"On which day does it fall due? It matters whether that is after {last:%d %b %Y}." if LONG in heads else _QUESTIONS["term"]
    got = where = ""
    if len(days) == 2 and days[0] < days[1]:
        where = CASH if _between(*days).longest == 3 and CASH in heads else LONG if days[1] > last else OTHER
    elif len(days) == 1:
        made = (_START.search(answer) or _PLACED.search(answer)) and not _END.search(answer)
        where = "" if made or LONG not in heads else LONG if days[0] > last else OTHER if days[0] > soon or CASH not in heads else ""
        got = when_due if made or LONG not in heads else _QUESTIONS["term"]
    elif longest := stated(answer).longest:
        over = bool(words & {"over", "more", "above", "beyond", "longer", "zyada", "jyada"}) and not words & {"to", "upto", "less"}
        left = bool(words & {"left", "remaining", "baaki", "baki"}) or CASH not in heads
        got = when_due
        if LONG not in heads:                                # it falls due soon: only what it was made for is asked
            where = OTHER if over or longest != 3 else CASH
        elif longest == 3 and not over:
            where = OTHER if CASH not in heads else CASH if not left and words & {"made", "less", "within", "under", "tenure"} else ""
            got = _QUESTIONS["term"]
        elif longest == 12 and not over:
            where = OTHER
        elif left and (longest == 99 or longest == 12):
            where = LONG
    elif (yes := chosen(answer, ("Yes", "No"))) is not None:
        where = (CASH, OTHER)[yes] if LONG not in heads else ""
        got = when_due if yes == 0 else ""
    return heads.index(where) if where in heads else got or None


def year_end_said(answer: str) -> date | None:
    """The balance sheet date an answer names: "31 March 2026", "FY 2025-26"; None when it speaks of the day a deposit falls due."""
    from audit_agent.workpapers.readers import period_end_in
    if re.search(r"\bmatur\w*|\bdue\b", answer, re.I):
        return None
    days = [p.first for p in when.points(when.plain(answer)) if p.what == "day" and p.dated]
    return days[0] if len(days) == 1 else period_end_in([answer]) if not days else None


def in_workbook(book: Any, sums: Any, own_sheets: Any, ends: Any = None) -> list[str]:
    """Accounts that stand under cash and cash equivalents or other bank balances in a finished workbook, whatever made it, although their own
    row says otherwise. What the user has decided stands in the revision log and is left alone. ``ends``: the balance sheet date the files name."""
    from audit_agent.workpapers import pack
    decided = " ".join(str(v) for line in pack.read_log(book) if any(head(v) for v in line) for v in line if v)
    out = []
    for ws in book.worksheets:
        if own_sheets.match(ws.title) or ws.max_row * ws.max_column > 60_000:
            continue
        rows = list(ws.iter_rows())
        for n, row in enumerate(rows):
            at = next((c for c in row if head(c.value) in (CASH, OTHER) and any(isinstance(x.value, str) and x.value.strip() and not x.value.startswith("=") for x in row if x.column < c.column)), None)
            if at is None:
                continue
            headings = next((r for r in reversed(rows[:n]) if isinstance(r[at.column - row[0].column].value, str) and sum(isinstance(c.value, str) for c in r) >= max(2, sum(c.value is not None for c in r) - 1)
                             and not head(r[at.column - row[0].column].value)), None)
            if headings is None:
                continue
            fields = [(str(h.value), sums.safe(ws.title, c.coordinate) if isinstance(c.value, str) and c.value.startswith("=") else c.value) for c, h in zip(row, headings) if c is not at and isinstance(h.value, str)]
            texts = [c.value for c in row if c is not at and isinstance(c.value, str) and not c.value.startswith("=")]
            where, why, asked = placed(texts, [v for h, v in fields if is_balance(h)], fields, ends)
            no_cash = head(at.value) == CASH and asked in ("due", "ends") and term(fields, nature(texts)).longest > 3      # whatever is left of it
            if why and where != head(at.value) and asked != "plain" and (where or asked == "head" or no_cash) and not (texts and texts[0] in decided or f"{at.coordinate}" in decided.split()):
                out.append(f"{texts[0][:60]} stands under “{at.value}” in {ws.title}!{at.coordinate}, but it {why}. " + (
                    "It belongs under borrowings, unless you tell me it is repayable on demand and part of the company's cash management" if asked == "lent" else f"It belongs under “{where}”" if where else "It belongs elsewhere"))
    return out
