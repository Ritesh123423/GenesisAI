"""What a plan says in words, turned into pandas by the program itself.

Most columns a user asks for are plain: a difference, a share, a sum per customer, a sum in a band of days, a month out of a date. A
small model gets their *meaning* right and their code wrong now and then. So whatever follows from the plan by itself is written
here, always in the same way, and a rule in free words ("deposits of more than three months") is asked for as a list of tests, never as
code. Only what is left after that needs a program of the model's own (runner.py).
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, replace
from difflib import get_close_matches
from typing import TYPE_CHECKING, Any, Callable, Sequence

import pandas as pd

from audit_agent.genesis import amounts, when, wording
from audit_agent.genesis.evidence import WORDS, Frame, _show, idkey, words_in
from audit_agent.genesis.gateway import Call, Gateway, GatewayError, Outline

if TYPE_CHECKING:                                        # the planner uses this module, so it cannot be loaded from here
    from audit_agent.genesis.planner import Column, Sheet


def described(frames: Sequence[Frame]) -> str:
    """The tables a program works on: names, kinds and a few rows, with the different words a short text column holds."""
    out = []
    for n, f in enumerate(frames, 1):
        out.append(f"table_{n}: {len(f.df)} rows" + (f" ({' / '.join(f.titles)[:100]})" if f.titles else ""))
        for c, kind in f.kinds.items():
            s = f.df[c]
            blank = int(s.isna().sum())
            tail = f", {blank} blank" if blank else ""
            if kind == "number":
                out.append(f'  "{c}": number{tail}')
            elif kind == "date":
                filled = s.dropna()
                out.append(f'  "{c}": date' + (f", {filled.min():%Y-%m-%d} to {filled.max():%Y-%m-%d}" if len(filled) else "") + tail)
            else:
                counts = s.dropna().value_counts()
                out.append(f'  "{c}": text, ' + (f"one of {', '.join(repr(str(v)[:30]) for v in counts.index)}" if 0 < len(counts) <= 8 else f"e.g. {', '.join(repr(str(v)[:30]) for v in counts.index[:3])}") + tail)
        for _, r in f.df.head(3).iterrows():
            out.append("  row: " + " | ".join(_show(r[c])[:24] for c in f.kinds)[:330])
    return "\n".join(out)


_SAID = (("divided by", "/"), ("multiplied by", "*"), ("less", "-"), ("minus", "-"), ("plus", "+"), ("times", "*"), ("×", "*"), ("−", "-"), ("–", "-"), ("÷", "/"))


def share(rule: str, kinds: dict[str, str]) -> str:
    """A rule that is the share of a column in its own total ("X / sum of X of all rows * 100"), as pandas; else empty."""
    said = re.fullmatch(r"\W*(?:(.+?)\W+(?:as )?(?:a |the )?(?:percentage|percent|share|%)(?: share)?(?: of| in)?(?: the)?(?: grand| overall)? total\W*(?:\*\s*100)?|(?:the )?(?:percentage|percent|share|%)(?: share)? of (?:the )?total (.+?))\W*", rule, re.I)
    if said and (one := next((k for k, kind in kinds.items() if kind == "number" and idkey(k) == idkey(said.group(1) or said.group(2) or "")), "")):
        return f"df[{one!r}] / df[{one!r}].sum() * 100"
    for name in sorted((k for k, kind in kinds.items() if kind == "number"), key=len, reverse=True):
        rest, times = re.subn(rf"(?<!\w){re.escape(name)}(?!\w)", "\x00", rule)
        if times == 2 and re.fullmatch(r"\W*(?:(?:the )?(?:sum|total)(?: of)?\W*)?\x00\W*(?:/|÷|divided by|as (?:a )?(?:percentage|share|%) of|as % of)\W*(?:the )?(?:sum|total)?(?: of)?(?: all)?\W*\x00\W*(?:(?:of|for|over|in) (?:all )?(?:the )?(?:rows|ledgers|table|file)[\w ]*)?\W*(?:\*|x|×|times)?\W*(?:100)?\W*%?\W*", rest, re.I) \
                and re.search(r"\bsum\b|\btotal\b|\ball\b", rest, re.I):
            return f"df[{name!r}] / df[{name!r}].sum() * 100"
    return ""


def expression(rule: str, kinds: dict[str, str]) -> str:
    """A rule that is plain arithmetic on columns of the table ("A - B", "A less B"), or two texts put together, as pandas; else empty."""
    if found := share(rule, kinds):
        return found
    rest = re.sub(r"\s+in days\s*$", "", rule, flags=re.I)
    names: list[str] = []
    for name in sorted(kinds, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", rest):
            rest = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", f"\x00{len(names)}\x01", rest)
            names.append(name)
    if not names:
        return ""
    if len(names) > 1 and all(kinds[n] in ("text", "id") for n in names):
        if re.fullmatch(r"(?:\s|\band\b|[+,|&/–-]|'[^'\w]*'|\"[^\"\w]*\")*", re.sub("\x00\\d+\x01", " ", rest)):
            order = [names[int(n)] for n in re.findall("\x00(\\d+)\x01", rest)]
            joined = " + ' - ' + ".join(f"df[{n!r}].fillna('').astype(str)" for n in order)
            return f"({joined}).str.replace(r'^( - )+|( - )+$', '', regex=True)"      # one of them is empty: no dash without a second name
        return ""
    for words, sign in _SAID:
        rest = re.sub(rf"(?<!\w){re.escape(words)}(?!\w)", sign, rest, flags=re.I)
    rest = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:%|per ?cent\b|percentage\b)(\s*of\b(?: the\b)?)?", lambda m: f"({m.group(1)} / 100)" + (" *" if m.group(2) else ""), rest, flags=re.I)      # "10% of Rent"
    rest = re.sub(r"(?<=[\x01)\d])\s+x\s+(?=[\x00(\d])", " * ", rest)
    rest, spans = _spans(rest, names, kinds)             # "End Date - Start Date" is a number of days
    if any(kinds[names[int(n)]] != "number" for n in re.findall("\x00(\\d+)\x01", rest)):
        return ""
    rest = re.sub(r"(?<!\w)(?:the )?abs(?:olute)?(?: value)?(?: of)?\s*(?=[(\x00])", "\x03", rest, flags=re.I)
    rest = re.sub("\x03(\x00\\d+\x01)", "\x03(\\1)", rest)
    for word, sign in (("max", "\x04"), ("min", "\x05")):
        rest = re.sub(rf"(?<!\w){word}(?:imum)?\s*(?=\([^()]*(?:\([^()]*\)[^()]*)*,)", sign, rest, flags=re.I)
    if not re.fullmatch("[\\d\\s+*/().\x03\x04\x05,-]*", re.sub("\x00\\d+\x01|\x02\\d+\x01", " 1 ", rest)) or "," in rest and not re.search("[\x04\x05]", rest) or len(names) > 1 and not re.search("[+*/\x02-]", rest):
        return ""
    code = re.sub("\x00(\\d+)\x01", lambda m: f"df[{names[int(m.group(1))]!r}]", rest)
    code = re.sub("\x02(\\d+)\x01", lambda m: spans[int(m.group(1))], code).replace("\x03", "abs").replace("\x04", "np.maximum").replace("\x05", "np.minimum").strip()
    try:
        ast.parse(code, mode="eval")
    except SyntaxError:
        return ""
    return code


def _spans(rest: str, names: list[str], kinds: dict[str, str]) -> tuple[str, list[str]]:
    """"End Date - period_end" inside a rule as a number of days: (the rule with a mark for each, the code behind the marks)."""
    spans: list[str] = []
    day = "\x00\\d+\x01|(?:the )?(?:period|year)[_ ]end|" + DATE

    def code(side: str) -> str:
        m = re.fullmatch("\x00(\\d+)\x01", side.strip())
        if m is None and (known := _day_in(side)) is not None:
            return f"pd.Timestamp({f'{known:%Y-%m-%d}'!r})"
        if m is None:
            return "period_end"
        return f"df[{names[int(m.group(1))]!r}]" if kinds[names[int(m.group(1))]] == "date" else ""

    def put(later: str, earlier: str, whole: str) -> str:
        one, two = code(later), code(earlier)
        if not one or not two or one == two:
            return whole
        spans.append(f"({one} - {two}).dt.days")
        return f"\x02{len(spans) - 1}\x01"
    rest = re.sub(rf"(?:number of )?days (?:from|between) ({day}) (?:to|and|until|till) ({day})", lambda m: put(m.group(2), m.group(1), m.group()), rest, flags=re.I)
    return re.sub(rf"({day})\s*-\s*({day})(?: in days)?", lambda m: put(m.group(1), m.group(2), m.group()), rest, flags=re.I), spans


# --------------------------------------------------------------------------------------------------- a condition written out
_OPS = (("less than or equal to", "<="), ("more than or equal to", ">="), ("greater than or equal to", ">="), ("is lower than", "<"), ("is less than", "<"), ("is more than", ">"), ("is greater than", ">"), ("is higher than", ">"),
        ("lower than", "<"), ("less than", "<"), ("more than", ">"), ("greater than", ">"), ("higher than", ">"), ("at least", ">="), ("at most", "<="), ("up to", "<="), ("is below", "<"), ("is above", ">"), ("below", "<"), ("above", ">"),
        ("exceeds", ">"), ("is before", "<"), ("is after", ">"), ("before", "<"), ("after", ">"), ("older than", ">"), ("earlier than", "<"), ("later than", ">"), ("≤", "<="), ("≥", ">="), ("is not", "!="), ("is equal to", "=="), ("equals", "=="), ("<>", "!="))
_DAY = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})|(\d{4})-(\d{1,2})-(\d{1,2})")
DATE = _DAY.pattern.replace("(", "(?:")                   # the same as a part of a longer pattern


def _day_in(text: str) -> pd.Timestamp | None:
    m = _DAY.fullmatch(text.strip().strip("'\""))
    if not m:
        return None
    y, mo, d = (int(m.group(3)), int(m.group(2)), int(m.group(1))) if m.group(3) else (int(m.group(4)), int(m.group(5)), int(m.group(6)))
    try:
        return pd.Timestamp(y, mo, d)
    except ValueError:
        return None


def _known_day(day: pd.Timestamp, ends: Any, said: str) -> bool:
    """Whether a date in a condition stands in the message or the files, or is a whole number of months from the period end."""
    if any(_day_in(m.group()) == day for m in _DAY.finditer(said)) or day.date() in when.days(said, None if ends is None else pd.Timestamp(ends).date()):
        return True
    if ends is None:
        return False
    end = pd.Timestamp(ends)
    return any(abs((end - pd.DateOffset(months=k) + pd.offsets.MonthEnd(0) - day).days) <= 1 for k in range(-60, 121))


_CLOSE = r"(?:the )?(?:(?:period|year)[_ ]end(?: date)?|end of the (?:period|year)|(?:current|today'?s?|reporting|balance sheet|as[- ]on|cut[- ]?off) date|today|now)"
_SHIFT = re.compile(r"(.+?)\s*([-+])\s*(\d{1,4})\s*(days?|weeks?|months?|years?)?", re.I)


def _moment(text: str, kinds: dict[str, str], ends: Any, said: str) -> str:
    """A day as pandas: a date column, the period end, a date, each with days, months or years added ("Invoice Date + 90 days"); else empty."""
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    column = next((c for c, kind in kinds.items() if kind == "date" and idkey(c) == idkey(text)), "")
    if column:
        return f"df[{column!r}]"
    if re.fullmatch(_CLOSE, text, re.I):
        return "period_end" if ends is not None else ""
    day = _day_in(text)
    if day is not None:
        return f"pd.Timestamp({f'{day:%Y-%m-%d}'!r})" if _known_day(day, ends, said) else ""
    shift = _SHIFT.fullmatch(text)
    base = _moment(shift.group(1), kinds, ends, said) if shift else ""
    if not shift or not base:
        return ""
    return f"({base} {shift.group(2)} pd.DateOffset({(shift.group(4) or 'days').lower().rstrip('s')}s={int(shift.group(3))}))"


def day_range(where: str) -> tuple[float, float] | None:
    """(first day, last day) of a condition on days alone ("days > 60 and days <= 120", "days is between 61 and 120", "days is 180 or more"), or None."""
    low, high = float("-inf"), float("inf")
    text = re.sub(r"\b(?:the |number of |overdue |past |past due )*days(?: (?:overdue|past due|late|old|outstanding))?\b", "days", where.strip().rstrip("."), flags=re.I)
    text = re.sub(r"\s+", " ", text)
    whole = re.fullmatch(r"(\d+) ?(<=?) ?days ?(<=?) ?(\d+)", text, re.I)                                          # "60 < days <= 120"
    if whole:
        return int(whole[1]) + (whole[2] == "<"), int(whole[4]) - (whole[3] == "<")
    both = re.fullmatch(r"days (?:is |are )?(?:between|from) (-?\d+) (?:and|to|-) (-?\d+)(?: days)?", text, re.I)
    if both:
        return int(both[1]), int(both[2])
    for part in re.split(r" (?:and|but) ", text, flags=re.I):
        m = re.fullmatch(r"(?:days )?(?:is |are )?(<=|>=|<|>|=<|=>|≤|≥|more than|greater than|over|above|less than|below|under|at least|at most|up to|not more than) ?(-?\d+)(?: days)?", part, re.I)
        after = re.fullmatch(r"(?:days )?(?:is |are )?(-?\d+)(?: days)? or (more|above|over|less|fewer|below)", part, re.I)
        if m:
            sign, day = m[1].casefold(), int(m[2])
            if sign in (">", "more than", "greater than", "over", "above"):
                low = max(low, day + 1)
            elif sign in (">=", "=>", "≥", "at least"):
                low = max(low, day)
            elif sign in ("<", "less than", "below", "under"):
                high = min(high, day - 1)
            else:
                high = min(high, day)
        elif after:
            low, high = (max(low, int(after[1])), high) if after[2].casefold() in ("more", "above", "over") else (low, min(high, int(after[1])))
        else:
            return None
    return (low, high) if low <= high else None


def broken(only: str, f: Frame, ends: Any, said: str, taken: Sequence[int], finished: Sequence[str] = ()) -> list[str]:
    """The parts of a condition that can be read and that rows taken in do not meet. A part about a column of the finished table is not about one entry."""
    out = []
    for part in [only] if re.search(r"\s+or\s+|\bbetween\b", only) else wording.parts(only):
        if not part.strip().startswith(ENTRIES) and any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", part, re.I) for name in finished):
            continue
        met = rows_met(part, f, ends, said)
        if met is not None and not set(taken) <= set(met):
            out.append(part.strip())
    return out


def _days(text: str, kinds: dict[str, str]) -> str:
    """"period_end - Due Date", "days from Due Date to period end" as pandas; else empty."""
    dates = [c for c, kind in kinds.items() if kind == "date"]
    ends = r"(?:the )?(?:period[_ ]end|year[_ ]end|end of the period|reporting date|balance sheet date)"
    for name in sorted(dates, key=len, reverse=True):
        col = re.escape(name)
        if re.fullmatch(rf"(?:days (?:from|since) )?(?:{ends}\s*[-–−]\s*{col}|{col} to {ends}|{ends} (?:less|minus) {col})(?: in days)?", text, re.I):
            return f"(period_end - df[{name!r}]).dt.days"
        if re.fullmatch(rf"(?:days (?:from|since) )?(?:{col}\s*[-–−]\s*{ends}|{ends} to {col}|{col} (?:less|minus) {ends})(?: in days)?", text, re.I):
            return f"(df[{name!r}] - period_end).dt.days"
        for other in dates:
            if other != name and re.fullmatch(rf"(?:days (?:from|since) )?{col}\s*[-–−]\s*{re.escape(other)}(?: in days)?", text, re.I):
                return f"(df[{name!r}] - df[{other!r}]).dt.days"
    return ""


_PARTY = re.compile(r"\b(?:party|parties|customer|client|debtor|buyer|supplier|vendor|creditor|payee|employee|person|name|ledger)\b", re.I)


_MONEY = re.compile(r"\b(?:amounts?|values?|totals?|sums?|figures?)\b", re.I)
REPEATS = re.compile(r"\bmore than once\b|\btwice\b|\bduplicates?\b|\bduplicated\b|\brepeat(?:s|ed)?\b|\bsame\b.*\b(?:again|another|other|two|different)\b", re.I)


def _repeated(rule: str, kinds: dict[str, str]) -> list[str]:
    """The columns that have to be the same in "same Customer and same Amount more than once", "duplicate Invoice No"; else empty."""
    if not REPEATS.search(rule) or re.search(r"[<>=]", rule):
        return []
    bare = re.sub(r"\b(?:more than once|twice|duplicates?|duplicated|repeat(?:s|ed)?|again|appears?|occurs?|is|are|rows?|entries|with|where|for|the|in (?:another|other|a different) \w+)\b", " ", rule, flags=re.I)
    names = []
    for part in re.split(r"\band\b|,|\bsame\b|\+|&", bare):
        if not (word := part.strip(" .:;'\"")):
            continue
        found = next((c for c in kinds if idkey(c) == idkey(word)), "") or next((c for c in kinds if idkey(c).rstrip("s") == idkey(word).rstrip("s")), "")
        if not found and _PARTY.search(word):            # "party" is whatever the file calls it
            found = next((c for c, kind in kinds.items() if kind == "text" and _PARTY.search(c)), "")
        if not found and _MONEY.search(word):            # "amount" likewise: the column of that name first, then a total, then a value
            money = [c for c, kind in kinds.items() if kind == "number"]
            found = next((c for sign in (r"\bamount\b", r"\btotal\b", r"\bvalue\b|\bbalance\b") for c in reversed(money) if re.search(sign, c, re.I)), "")
        if not found:
            return []
        names.append(found)
    return list(dict.fromkeys(names))


_TIMES = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7, "thousand": 1e3, "k": 1e3, "million": 1e6, "mn": 1e6}
_NONE_OF = re.compile(r"^(?:not|exclud\w+|except(?: for)?|without|leav\w+ out|other than|all but)\s+(?:in\s+)?(.+)$|^(.+?)\s+(?:is |are )?(?:excluded|left out|removed)$", re.I)


def _in_figures(rule: str) -> str:
    """ "10 lakh" as 1000000."""
    rule = amounts.in_figures(rule)
    return re.sub(rf"(\d[\d,]*(?:\.\d+)?)\s*({'|'.join(sorted(_TIMES, key=len, reverse=True))})\b", lambda m: f"{float(m.group(1).replace(',', '')) * _TIMES[m.group(2).casefold()]:.10g}", rule, flags=re.I)


def _named_rows(rule: str, kinds: dict[str, str], f: Frame) -> str:
    """Rows picked by the words that stand in them ("Customer is not A", "not in (A, B)", "exclude A", "Customer is A or B"), as pandas; else empty."""
    rule = rule.strip()
    words = {c: {str(v).strip().casefold() for v in f.df[c].dropna().unique()} for c, kind in kinds.items() if kind in ("text", "id") and c in f.df}
    words |= {c: {v.casefold() for v in words_in(f, c) if v} for c in kinds if WORDS + c in f.df}      # "No" in a column of dates

    def cells(c: str) -> str:
        return f"df[{WORDS + c if WORDS + c in f.df else c!r}].astype(str).str.strip().str.casefold()"

    def listed(text: str, held: set[str]) -> list[str]:
        """The names of a list, or nothing when one of them is not a word of the column."""
        text = text.strip().strip("()[]").strip().casefold()
        if text.strip("'\"") in held:
            return [text.strip("'\"")]
        got = wording.quoted(text)
        for x in [] if got else re.split(r"\s*,\s*(?:and\s+|or\s+)?|\s+(?:or|nor)\s+", text):
            x = x.strip()                                # "Kiran & Co" is one name, "Kiran and Moti" are two
            got += [x] if x in held or not x else [y.strip() for y in re.split(r"\s+(?:and|&)\s+", x)]
        return got if got and all(x in held for x in got) else []
    for c in sorted(words, key=len, reverse=True):
        m = re.fullmatch(rf"{re.escape(c)}\s*(?:is\s+|are\s+)?(not\s+in|not\s+one\s+of|not\s+equal\s+to|not|in|one\s+of|equal\s+to|equals|==|=|!=|<>|excludes|excluding)?\s*(.+)", rule, re.I)
        if m and (names := listed(m.group(2), words[c])):
            return f"{'~' if re.match(r'not|!|<|excl', m.group(1) or '', re.I) else ''}{cells(c)}.isin({names!r})"
    m = _NONE_OF.match(rule)
    found = [(c, names) for c, held in words.items() if (names := listed((m.group(1) or m.group(2)) if m else rule, held))]
    return f"{'~' if m else ''}{cells(found[0][0])}.isin({found[0][1]!r})" if len(found) == 1 else ""


_IF = re.compile(r"(?:if|when|where) (?P<if>.+?),? then (?P<yes>.+?),? (?:else|otherwise) (?P<no>.+)|(?P<yes2>.+?),? (?:if|when|where) (?P<if2>.+?),? (?:else|otherwise) (?P<no2>.+)", re.I)


def either(rule: str, kinds: dict[str, str], f: Frame, ends: Any, said: str) -> tuple[str, str]:
    """"if Value = Quantity * Rate then 'Agrees' else 'Differs'", "Amount if Paid On is blank, otherwise 0" as (pandas, what it gives:
    text or number); empty when it is not one condition with two answers."""
    m = _IF.fullmatch(rule.strip().rstrip("."))
    if m is None or len(re.findall(r"\b(?:if|when|else|otherwise)\b", rule, re.I)) != 2:
        return "", ""
    test = tested(m["if"] or m["if2"], kinds, f, ends, said)
    answers = [(m["yes"] or m["yes2"]).strip(), (m["no"] or m["no2"]).strip()]
    if not test:
        return "", ""
    codes = [a if re.fullmatch(r"-?\d+(?:\.\d+)?", a) else expression(a, kinds) for a in answers]
    if all(codes) and not any("astype" in c for c in codes):
        return f"np.where({test}, {codes[0]}, {codes[1]})", "number"
    words = [a.strip("'\"“”") for a in answers]
    if all(re.fullmatch(r"['\"“].*['\"”]", a) or re.fullmatch(r"[A-Za-z]+(?: [A-Za-z]+)?", a) and not c for a, c in zip(answers, codes)):
        return f"np.where({test}, {words[0]!r}, {words[1]!r})", "text"
    return "", ""


# "Approved By is blank", "Deposited On is not filled in", "Approver = ''": (column, not, filled)
_BLANK = re.compile(r"(?:the )?(.+?)\s*(?:\bis|\bare|\bhas been|=+)\s*(\bnot\b)?\s*(?:blank|empty|missing|null|none|nan|''|\"\"|(filled(?: in)?|given|present))", re.I)


def rows_met(only: str, f: Frame, ends: Any, said: str) -> list[int] | None:
    """The positions of the rows a condition holds for; None when it cannot be told without the model."""
    import numpy as np  # noqa: F401  # the condition is written with it
    code = tested(only, dict(f.kinds), f, ends, said) if only else ""      # columns of the finished table are not there yet
    if not code:
        return None
    try:
        mask = eval(code, {"__builtins__": {"abs": abs, "str": str}}, {"df": f.df, "pd": pd, "np": np, "period_end": ends})  # noqa: S307  # written by tested() from the headings of the table
        return [n for n, wanted in enumerate(mask.tolist()) if wanted is True]
    except Exception:  # a column that is not in the table yet
        return None


def tested(rule: str, kinds: dict[str, str], f: Frame, ends: Any, said: str, days: str = "") -> str:
    """A condition written out with columns of the table ("Selling Price < Cost Rate", "Due Date < 31-03-2025 and Balance > 0"), as
    pandas; else empty. ``days``: what the bare word "days" stands for."""
    rule = re.sub(rf"(?<!\w){ENTRIES} ", "", rule).replace("<>", "!=")
    rule = re.sub(r"^\s*(?:only |where |rows |items |those |yes |if )*(?:where |if |with )?", "", rule.strip(), flags=re.I).strip(" .")
    rule = re.sub(r"(?:,|;|then)?\s*(?:yes\b)?\s*(?:,|;)?\s*(?:otherwise|else)\s*:?\s*'?no'?$", "", rule, flags=re.I).strip()
    whole = re.fullmatch(r"([^'\"<>=!]+?)\s*(==?|!=)\s*(['\"])([^'\"]+)\3", rule)       # one name in quotation marks, whatever words it holds
    if whole and (column := next((c for c, kind in kinds.items() if kind in ("text", "id") and idkey(c) == idkey(whole.group(1))), "")) and column in f.df and whole.group(4).strip().casefold() in {str(v).strip().casefold() for v in f.df[column].dropna()}:
        return f"(df[{column!r}].astype(str).str.strip().str.casefold() {'!=' if whole.group(2) == '!=' else '=='} {whole.group(4).strip().casefold()!r})"
    between = re.fullmatch(r"(.+?) (?:is )?between (\S+|[^<>=]+?) and ([^<>=]+?)", rule, re.I)
    if between:
        rule = f"{between.group(1)} >= {between.group(2)} and {between.group(1)} <= {between.group(3)}"
    if re.search(r"\bthen\b.*['\"]|['\"].*\bif\b", rule):      # "if A > 0 then 'Income' else 'Expenses'" gives classes, no yes or no
        return ""
    rule = _in_figures(rule)
    if not _BLANK.search(rule) and (named := _named_rows(rule, kinds, f)):
        return f"({named})"
    either = wording.parts(rule, "or")
    if len(either) > 1:                                  # "Change % > 20 or Change % < -20"
        parts = [tested(x, kinds, f, ends, said, days) for x in either]
        return " | ".join(f"({x})" for x in parts) if all(parts) else ""
    if again := _repeated(rule, kinds):
        return f"(df.duplicated({again!r}, keep=False) & df[{again!r}].notna().all(axis=1))"
    codes, last = [], ""
    for part in wording.parts(rule, "&"):
        if blank := _BLANK.fullmatch(part.strip()):
            column = next((c for c in kinds if idkey(c) == idkey(blank.group(1))), "")
            if not column:
                return ""
            filled = (bool(blank.group(2)) != bool(blank.group(3))) != blank.group(1).rstrip().endswith("!")      # "is not blank", "is filled", "!= ''"
            empty = (f"(df[{column!r}].isna() & df[{WORDS + column!r}].isna())" if WORDS + column in f.df else f"df[{column!r}].isna()") if kinds[column] in ("date", "number") else f"(df[{column!r}].fillna('').astype(str).str.strip() == '')"
            codes.append(f"(~{empty})" if filled else f"({empty})")
            continue
        if named := _named_rows(part, kinds, f):
            codes.append(f"({named})")
            continue
        part = re.sub(rf"^(.+?)\s+(?:is |was )?(?:more than|older than|over|at least)\s+(\d+ (?:day|week|month|year)s?)\s+(?:old at|before|prior to)\s+({_CLOSE}|{DATE})$", r"\1 < \3 - \2", part.strip(), flags=re.I)
        for words, sign in _OPS:
            part = re.sub(rf"(?<!\w){re.escape(words)}(?!\w)", f" {sign} ", part, flags=re.I)
        part = re.sub(r"^(.+?)\s+is\s+(['\"]?(?:yes|no)['\"]?)$", r"\1 = \2", part.strip(), flags=re.I)
        m = re.fullmatch(r"(.*?)\s*(<=|>=|!=|==|<|>|=)\s*(.+?)", part.strip())
        if not m:
            return ""
        left, sign, right = (m.group(1).strip() or last), "==" if m.group(2) == "=" else m.group(2), m.group(3).strip()
        last = left
        column = next((c for c in kinds if idkey(c) == idkey(left)), "")
        old = re.fullmatch(r"(\d+)\s*(day|month|year)s?(?: old| ago| (?:before|prior to) (.+))?", right, re.I)
        if column and kinds[column] == "date" and old and (not old.group(3) or re.fullmatch(_CLOSE, old.group(3), re.I)) and ends is not None:      # "Invoice Date older than 90 days"
            codes.append(f"((df[{column!r}] + pd.DateOffset({old.group(2).lower()}s={int(old.group(1))})) {sign.translate(str.maketrans('<>', '><'))} period_end)")
            continue
        if not (column and kinds[column] == "date") or re.search(r"[-+]\s*\d+\s*(?:day|week|month|year)", right, re.I) or re.fullmatch(_CLOSE, right, re.I):
            here, there = _moment(left, kinds, ends, said), _moment(right, kinds, ends, said)
            if here and there and "df[" in here + there:
                codes.append(f"({here} {sign} {there})")
                continue
        count = days if re.fullmatch(r"(?:the )?(?:number of )?(?:days|age|ageing|overdue days|days overdue|age in days)", left, re.I) else _days(left, kinds)
        if count:
            figure = re.fullmatch(r"(\d+(?:\.\d+)?)(?: days)?", right)
            if not figure:
                return ""
            codes.append(f"({count} {sign} {float(figure.group(1)):g})")
        elif column and kinds[column] == "date":
            day = _day_in(right)
            other = next((c for c in kinds if kinds[c] == "date" and c != column and idkey(c) == idkey(right)), "")
            if re.fullmatch(r"(?:the )?(?:period|year)[_ ]end", right, re.I) and ends is not None:
                codes.append(f"(df[{column!r}] {sign} period_end)")
            elif other:
                codes.append(f"(df[{column!r}] {sign} df[{other!r}])")
            elif day is not None and _known_day(day, ends, said):
                codes.append(f"(df[{column!r}] {sign} pd.Timestamp({f'{day:%Y-%m-%d}'!r}))")
            else:
                return ""
        elif column and kinds[column] in ("text", "id") and sign in ("==", "!="):
            held = {str(v).strip().casefold() for v in f.df[column].dropna().unique()} if column in f.df else set()
            want = right.strip("'\"").casefold()
            if want not in held and not (column not in f.df and want in ("yes", "no")):      # a yes or no the plan itself works out
                return ""
            codes.append(f"(df[{column!r}].astype(str).str.strip().str.casefold() {sign} {want!r})")
        else:
            whole = re.fullmatch(r"(?:absolute(?: value)?(?: of)?|abs)\b\s*\(?\s*(.+?)\s*\)?", left, re.I)       # up or down
            one = expression(whole.group(1) if whole else left, kinds)
            one = f"({one}).abs()" if whole and one else one
            figure = re.fullmatch(r"(-?\s?\d[\d,]*(?:\.\d+)?)\s*%?", right)
            two = f"{float(figure.group(1).replace(',', '').replace(' ', '')):g}" if figure else expression(right, kinds)
            if not one or not two:
                return ""
            if sign in ("==", "!=") and (not figure or re.search(r"[-+*/]", re.sub(r"\[.*?\]", "", one))):      # 3 * 33.33 is 99.99, whatever is left behind the tenth decimal
                codes.append(f"((({one}) - ({two})).round(2) {sign} 0)")
            else:
                codes.append(f"({one} {sign} {two})")
    return " & ".join(codes)


# --------------------------------------------------------------------------------------------------- one row per customer, month, …
_TAKE = {"sum": "sum", "total": "sum", "min": "min", "max": "max", "avg": "mean", "oldest": "min", "newest": "max", "count": "count", "number": "count", "average": "mean", "mean": "mean", "highest": "max", "maximum": "max", "largest": "max", "latest": "max", "lowest": "min", "minimum": "min", "smallest": "min", "earliest": "min"}
_TAKEN = re.compile(rf"(?:the )?({'|'.join(_TAKE)})(?: of)?(?: all| the)? (.+)", re.I)
_EACH = re.compile(r"\s*,?\s*(?:for|per|of|in|by) (?:the|each|every|that|this) (?:\w+ ?){1,3}$|\s+per (?:\w+ ?){1,2}$", re.I)
_PARTS = (("month", "M", "%b-%Y"), ("quarter", "Q-MAR", "Q%q FY%F"), ("year", "Y-MAR", "FY%F"))       # quarters and years run from April; %F is the year they end in


def _calendar(rule: str, name: str, kinds: dict[str, str]) -> tuple[str, str]:
    """(the date column, the part of it) for "month of Invoice Date", "Date, month only"."""
    if any(sign in rule for sign in "<>") or _IF.fullmatch(rule.strip().rstrip(".")):      # "After year end": yes or no for each row, not the year of it
        return "", ""
    column = next((c for c in sorted(kinds, key=len, reverse=True) if kinds[c] == "date" and re.search(rf"(?<!\w){re.escape(c)}(?!\w)", rule, re.I)), "")
    rest = re.sub(re.escape(column), " ", rule, flags=re.I) if column else ""
    return next(((column, sign) for word, sign, _ in _PARTS if column and re.search(rf"\b{word}", f"{rest} {name}", re.I)), ("", ""))


@dataclass
class Draft:
    """The program as far as it follows from the plan, and what is still open."""
    lines: list[str] = field(default_factory=lambda: ["df = table_1.copy()", "remarks = []"])
    left: list[Column] = field(default_factory=list)          # columns that are still to be worked out
    single: bool = True                                       # one row of the table is one row of the file
    whole: bool = True                                        # everything the plan wants of the rows is in it
    decided: dict[str, str] = field(default_factory=dict)     # how a rule in words was read; "" = which rows are wanted
    plain: list[str] = field(default_factory=list)            # yes/no columns whose rule was written out, so that nobody had to read it

    @property
    def code(self) -> str:
        return "\n".join(self.lines)

    @property
    def table(self) -> str:
        """The DataFrame the program has got to: the rows (df) or the table that adds them up (out)."""
        return "out" if any(line.startswith("out = ") for line in self.lines) else "df"

    @property
    def end(self) -> str:
        return "used = df\nout = df" if self.single else ""

    def tell(self, test: str, words: str) -> None:
        """A sentence of the reply that is said when a test holds for some rows; # stands for their number."""
        before, _, after = words.partition("#")
        line = f"remarks += [{before!r} + str(int(({test}).sum())) + {after!r}] if ({test}).any() else []"
        if line not in self.lines:
            self.lines.append(line)


def _keys(sheet: Sheet, f: Frame) -> tuple[list[Column], list[Column]] | None:
    """(columns that name a row of a table that adds up, the other columns taken over), or None when every row is a row of the file."""
    kinds = f.kinds
    dated = [c for c in sheet.columns if c.how == "work out" and _calendar(c.rule, c.name, kinds)[0] and not _TAKEN.match(c.rule)]
    words = [c for c in sheet.columns if c.how == "copy" and kinds.get(c.source) != "number"]
    each = idkey(sheet.each_row)
    named = [c for c in words if idkey(c.source) and (idkey(c.source) in each or idkey(c.name) in each or len(each) > 3 and kinds.get(c.source) != "date" and each.removeprefix("each") in idkey(c.source))]
    if dated:
        return [*named, *dated] if named or re.search(r"month|quarter|year", sheet.each_row, re.I) else dated, [c for c in words if c not in named]
    figures = {**kinds, **{c.name: "number" for c in sheet.columns if c.how != "leave blank"}}
    adds = any(c.how == "work out" and _TAKEN.match(c.rule.strip()) and not share(c.rule, figures) for c in sheet.columns)
    classed = [c for c in sheet.columns if adds and c.how == "work out" and idkey(c.name) and idkey(c.name) in each and either(c.rule, kinds, f, None, c.rule)[1] == "text"]
    if classed:                                          # "late" and "in time", one row each
        return [*named, *classed], [c for c in words if c not in named]
    keys = named or words[:1]
    if not keys:
        return None
    repeated = f.df[[k.source for k in keys]].duplicated().any()
    if not repeated or not adds and not named:
        return None
    if not adds and any(f.df.groupby([k.source for k in keys], dropna=False)[c.source].nunique(dropna=False).max() > 1 for c in words if c not in keys):
        return None                                      # dates and numbers of single entries stand beside the name: a list of the entries
    for c in [c for c in words if c not in keys and 1 < f.df[c.source].nunique() <= min(12, len(f.df) // 3)]:
        if f.df.groupby([k.source for k in keys], dropna=False)[c.source].nunique().max() > 1:
            keys = [k for k in words if k in keys or k is c]                       # the branch beside the customer: a row for each customer of each branch
    return keys, [c for c in words if c not in keys]


def adds_up(sheet: Sheet, f: Frame) -> bool:
    """Whether a row of the table stands for several rows of the file."""
    return _keys(sheet, f) is not None


def _counted_from(choices: Sequence[str], said: str) -> str:
    """The one count of days whose date column the user names himself ("due date se 0-60 din"); empty when he names none or several."""
    spoken = [k for k in choices if k.endswith("the period end") and (m := re.match(r"days from (.+) to the period end$", k)) and idkey(m.group(1)) in idkey(said)]
    return spoken[0] if len(spoken) == 1 else ""


def draft(sheet: Sheet, f: Frame, ends: Any, said: str, ask: Callable[[str, str, list[str], dict[str, str]], tuple[str, str]], meaning: Callable[[str, list[str]], str]) -> Draft:
    """The program for one table. ``ask(what, rule, classes, more)`` reads a rule in free words into tests, ``meaning(word, choices)``
    what a bare word such as "days" counts; both ask the model."""
    out = Draft()
    kinds = dict(f.kinds)
    for c in sheet.columns:
        if c.how == "copy" and c.name not in kinds and c.source in kinds:
            out.lines.append(f"df[{c.name!r}] = df[{c.source!r}]")
            kinds[c.name] = kinds[c.source]
    if any(c.how == "work out" and OVERDUE in c.rule for c in sheet.columns) and OVERDUE not in kinds:
        choices = {k: code for k, (_, code) in _subjects(f, {}, ends).items() if k.startswith("days from ") and k.endswith("the period end")}
        chosen = (_counted_from(list(choices), said) or meaning(OVERDUE, list(choices))) if len(choices) > 1 else next(iter(choices), "")
        if chosen in choices:
            out.lines.append(f"df[{OVERDUE!r}] = {choices[chosen]}.clip(lower=0)")          # without the date nobody knows the days: blank, not nil
            kinds[OVERDUE], out.decided[OVERDUE] = "number", f"{OVERDUE} = {chosen}, nil before that"
            for column in _dates_in(choices[chosen], kinds):
                out.tell(f"df[{column!r}].isna()", f"Rows without {column}: #. Nothing is worked out on them for the time that has passed.")
    grouping = _keys(sheet, f)
    if grouping:
        return _added_up(out, sheet, f, kinds, grouping, ends, said, ask, meaning)
    for c in sheet.columns:
        if c.how != "work out":
            continue
        code = expression(c.rule, kinds) or _days(c.rule.strip(), kinds)
        if not code and "+" in c.rule:                   # "sum of A + B for the invoice" where every row is one invoice
            code = expression(re.sub(r"^\s*(?:the )?(?:sum|total) of (?:the )?", "", _EACH.sub("", c.rule.strip().rstrip(".")), flags=re.I), kinds)
        two, gives = ("", "") if code else either(c.rule, kinds, f, ends, said)
        if two:
            out.lines.append(f"df[{c.name!r}] = {two}")
            out.plain += [c.name] if gives == "text" else []
            kinds[c.name] = gives
            continue
        test = "" if code else tested(c.rule, kinds, f, ends, said)
        date_of, part = _calendar(c.rule, c.name, kinds) if not code and not test else ("", "")
        if code:
            out.lines.append(f"df[{c.name!r}] = {code}")
            kinds[c.name] = "text" if "astype(str)" in code else "number"
        elif test:
            out.lines.append(f"df[{c.name!r}] = np.where({test}, 'Yes', 'No')")
            out.plain.append(c.name)
            kinds[c.name] = "text"
        elif date_of:
            out.lines.append(f"df[{c.name!r}] = {_period(date_of, part)}")
            kinds[c.name] = "text"
        else:
            out.left.append(c)
    for c in [c for c in out.left if puts_into_classes(c)]:
        classes = list(dict.fromkeys(re.findall(r"'([^']{2,60})'", c.rule))) or ["Yes", "No"]
        code, words = ask(f'Which "{c.name}" does a row get?', c.rule, classes, {k: v for k, v in kinds.items() if k not in f.kinds and v == "number"})
        if code:
            out.lines.append(f"df[{c.name!r}] = {code}")
            out.decided[c.name] = words
            out.left.remove(c)
    if out.left:
        out.whole = False
    _only(out, sheet, f, kinds, ends, said, ask)
    return out


OVERDUE = "overdue days"                                  # days from the due date to the period end, never below nil


def _period(column: str, part: str) -> str:
    shape = next(x for _, sign, x in _PARTS if sign == part)
    return f"df[{column!r}].dt.to_period({part!r}).dt.strftime({shape!r})"


def _dates_in(code: str, kinds: dict[str, str]) -> list[str]:
    return [] if ".isna()" in code else [c for c, kind in kinds.items() if kind == "date" and f"df[{c!r}]" in code]


def _only(out: Draft, sheet: Sheet, f: Frame, kinds: dict[str, str], ends: Any, said: str, ask: Callable[..., tuple[str, str]]) -> None:
    if not sheet.only:
        return
    code = tested(sheet.only, kinds, f, ends, said)
    words = " and ".join(f"same {c}" for c in _repeated(sheet.only, kinds)) + " more than once" if "duplicated(" in code else sheet.only
    if not code and not REPEATS.search(sheet.only):      # whether an entry stands twice cannot be told from one row
        parts = [sheet.only] if re.search(r"\s+or\s+|\bbetween\b", sheet.only) else wording.parts(sheet.only)
        read = [x for part in parts if (x := tested(part, kinds, f, ends, said))]
        rest = " and ".join(part for part in parts if not tested(part, kinds, f, ends, said))      # only what the program cannot read by itself is asked
        code, words = ask("Which rows are wanted?", rest, ["wanted", "not wanted"], {k: v for k, v in kinds.items() if k not in f.kinds and v == "number"})
        code = " & ".join([*read, f"({code} == 'wanted')"]) if code else ""
        words = " and ".join([*(p for p in parts if p not in rest), words]) if code and read else words
    if code:
        for column in _dates_in(code, kinds):
            out.tell(f"df[{column!r}].isna()", f"Rows without {column}: #. They could not be judged and are not in the list.")
        out.lines.append(f"df = df[{code}]")
        if alike := re.search(r"df\.duplicated\((\[.+?\]), keep", code):       # what is the same stands together
            out.lines.append(f"df = df.sort_values({alike.group(1)}, kind='stable')")
        out.decided[""] = words
    else:
        out.whole = False


def _added_up(out: Draft, sheet: Sheet, f: Frame, kinds: dict[str, str], grouping: tuple[list[Column], list[Column]], ends: Any, said: str,
              ask: Callable[..., tuple[str, str]], meaning: Callable[[str, list[str]], str]) -> Draft:
    """A table that adds rows up: one row per customer, state, month."""
    keys, others = grouping
    out.single = False
    groups, each = _of_the_groups(sheet, f)
    _only(out, replace(sheet, only=each), f, kinds, ends, said, ask)
    if not out.whole:
        out.left = [c for c in sheet.columns if c.how == "work out"]
        return out
    by, after, takes = [], [], {}
    for c in keys:
        column, part = _calendar(c.rule, c.name, kinds) if c.how == "work out" else ("", "")
        if column:                                       # the rows in order of time, so that April stands before August
            out.lines += [f"df = df.sort_values({column!r}, kind='stable')", f"df[{c.name!r}] = {_period(column, part)}"]
        elif c.how == "work out":
            two = either(c.rule, kinds, f, ends, said)[0]
            if not two:
                out.left.append(c)
                continue
            out.lines.append(f"df[{c.name!r}] = {two}")
            for column in _dates_in(two, kinds):
                out.tell(f"df[{column!r}].isna()", f"Rows without {column}: #. Look at the “{c.name}” they were given.")
        by.append(c.name)
    for c in others:                                     # a word that belongs to the key, such as the GSTIN of a customer
        source = [k.source for k in keys if k.source in f.df]
        if source and f.df.groupby(source, dropna=False)[c.source].nunique().max() <= 1:
            takes[c.name] = (c.name, "first")
        else:
            out.left.append(c)
    days = ""
    figures = {k: v for k, v in kinds.items() if k in f.kinds or k == OVERDUE}
    done: dict[str, str] = {}                            # columns of the finished table -> number
    hidden: dict[str, str] = {}
    n = 0

    def adds(x: Column) -> str:
        """The column of the file a column of the table is the plain sum of."""
        m = re.fullmatch(r"(?:the )?(?:sum|total) of (?:the )?(.+)", _EACH.sub("", x.rule.strip().rstrip(".")), re.I) if x.how == "work out" else None
        return x.source or (next((k for k in figures if idkey(k) == idkey(m.group(1))), "") if m else "")

    def measure(rule: str, name: str) -> bool:
        nonlocal days, n
        bare = re.sub(r"\s+(?:where|for which)\s+(.+?)\s*(?:=|==|is)\s*(?:the |that |this )?(?:same )?\W*\1\W*$", "", rule.strip().rstrip("."), flags=re.I)      # "where Customer = Customer" says nothing
        bare = _EACH.sub("", bare).strip()
        bare = re.sub(rf"^({'|'.join(_TAKE)})\s*\((.+)\)$", r"\1 of \2", bare, flags=re.I)                             # COUNT(Invoice No)
        if _TAKE.get(bare.casefold()) == "count":        # "count", and no word of what: the rows
            bare += " of rows"
        m = _TAKEN.fullmatch(bare)
        if not m:
            return False
        take, rest = _TAKE[m.group(1).casefold()], f" {m.group(2)}"      # "count where Status is Open" has a test and no column
        what, _, where = (part.strip() for part in re.sub(r"\s+(?:where|when|if|with|whose|for which|having)\s+", "\x00", rest, count=1, flags=re.I).partition("\x00"))
        n += 1
        test = ""
        if where:
            if re.search(r"\b(?:days|age|ageing|overdue)\b", where, re.I) and not days:
                choices = {k: code for k, (_, code) in _subjects(f, {}, ends).items() if k.startswith("days from ")}
                chosen = (_counted_from(list(choices), said) or meaning(where, list(choices))) if len(choices) > 1 else next(iter(choices), "")
                days = choices.get(chosen, "")
                if days:
                    out.decided["days"] = f"days = {chosen}"
            test = tested(where, figures, f, ends, said, days)
            if test and days and days in test:
                for column in _dates_in(days, figures):
                    out.tell(f"df[{column!r}].isna()", f"Rows without {column}: #. They are in none of the columns that go by days.")
                if "<" in test and ">" not in test:
                    out.tell(f"{days} < 0", f"Rows not yet due on {f'{ends:%d-%m-%Y}' if ends else 'the period end'}: #. They are in “{name}”.")
            if not test:
                code, words = ask(f'Which rows are counted in "{name}"?', where, ["counted", "not counted"], {})
                if not code:
                    return False
                test, out.decided[name] = f"{code} == 'counted'", words
        if take == "count":
            column = next((c for c, kind in figures.items() if kind != "number" and idkey(what) and (idkey(what).rstrip("s") in idkey(c) or idkey(c).rstrip("s") in idkey(what))), "")
            if column and f.df[column].duplicated().any():
                out.lines.append(f"df['_m{n}'] = " + (f"df[{column!r}].where({test})" if test else f"df[{column!r}]"))
                takes[name] = (f"_m{n}", "nunique")
            else:
                out.lines.append(f"df['_m{n}'] = " + (f"np.where({test}, 1.0, 0.0)" if test else "1.0"))
                takes[name] = (f"_m{n}", "sum")
            return True
        code = expression(what, figures) if any(v == "number" for v in figures.values()) else ""
        if not code and take in ("max", "min"):
            column = next((c for c, kind in figures.items() if kind == "date" and idkey(c) == idkey(what)), "")
            code = f"df[{column!r}]" if column else ""
        if not code:
            return False
        if " + " in code and "astype" not in code:       # a blank in one of several figures added up is not a blank sum
            code = " + ".join(f"{part}.fillna(0)" if re.fullmatch(r"df\['[^']+'\]", part) else part for part in code.split(" + "))
        out.lines.append(f"df['_m{n}'] = " + (f"np.where({test}, {code}, " + ("0.0)" if take == "sum" else "np.nan)") if test else code))
        takes[name] = (f"_m{n}", take)
        return True

    for c in sheet.columns:
        if c in keys or c in others or c.how == "leave blank":
            continue
        if c.how == "copy":                              # a figure of the file in a table that adds up is its sum; a rate cannot be added
            if kinds.get(c.source) == "number" and not re.search(r"\brate\b|\bprice\b|%|\bper\b", c.source, re.I):
                measure(f"sum of {c.source}", c.name)
                done[c.name] = "number"
            else:
                out.left.append(c)
            continue
        if measure(c.rule, c.name):
            done[c.name] = "number"
            continue
        rule = c.rule if share(c.rule, {**figures, **done}) else _EACH.sub("", c.rule)       # "of the total" is no group
        for m in reversed(list(re.finditer(rf"(?:the )?\b(?:sum|total) of (?:the )?({'|'.join(re.escape(k) for k in sorted(figures, key=len, reverse=True) if figures[k] == 'number') or 'x^'})(?: for (?:the|each) \w+)?", rule, re.I))):
            if re.search(r"\ball\b|\ball rows\b", rule[m.end():m.end() + 12], re.I):
                continue                                 # the total of the whole table, not of the group
            figure = next(k for k in figures if k.casefold() == m.group(1).casefold())
            same = next((k for k in done if k == figure or next((adds(x) for x in sheet.columns if x.name == k), "") == figure), "") or hidden.get(figure, "")
            if not same:
                same = hidden[figure] = f"_t{len(hidden) + 1}"
                measure(f"sum of {figure}", same)
            rule = rule[:m.start()] + same + rule[m.end():]
        known = {**done, **{h: "number" for h in hidden.values()}}
        stand = {f"\x02{n}\x03": name for n, name in enumerate(sorted((k for k in done if k not in figures), key=len, reverse=True))}
        for mark, name in stand.items():                 # "Balance per ledger" is no "Balance"
            rule = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", mark, rule)
        for column in [x for x in figures if figures[x] == "number" and x not in known and re.search(rf"(?<!\w){re.escape(x)}(?!\w)", rule)]:
            same = next((k for k in done if next((adds(x) for x in sheet.columns if x.name == k), "") == column), "")
            if not same:
                same = hidden[column] = f"_t{len(hidden) + 1}"
                measure(f"sum of {column}", same)
                known[same] = "number"
            rule = re.sub(rf"(?<!\w){re.escape(column)}(?!\w)", same, rule)
        for mark, name in stand.items():
            rule = rule.replace(mark, name)
        code = expression(rule, known).replace("df[", "out[")
        two, gives = ("", "") if code else either(rule, known, f, ends, said)
        if two:
            code = two.replace("df[", "out[")
        test = "" if code else tested(rule, known, f, ends, said).replace("df[", "out[")
        if code or test:
            after.append(f"out[{c.name!r}] = " + (code or f"np.where({test}, 'Yes', 'No')"))
            done[c.name] = gives or ("number" if code else "text")
            out.plain += [] if code else [c.name]
        else:
            out.left.append(c)
    listed = ", ".join(f"{name!r}: ({column!r}, " + ("lambda s: s.sum(min_count=1)" if take == "sum" else repr(take)) + ")" for name, (column, take) in takes.items())
    out.lines += ["used = df", f"out = df.groupby({by!r}, sort=False, dropna=False).agg(**{{{listed}}}).reset_index()"]
    if groups:                                           # which customers, not which bills
        known = {c.name: kinds.get(c.source, "text") for c in keys if c.name in takes or c.name in by} | done
        code = tested(groups, known, f, ends, said).replace("df[", "out[")
        if not code:
            out.whole = False
            return out
        early = all(name in takes for name in done if f"out[{name!r}]" in code)
        pick = [f"out = out[{code}].reset_index(drop=True)", f"used = df[pd.MultiIndex.from_frame(df[{by!r}].astype(str)).isin(pd.MultiIndex.from_frame(out[{by!r}].astype(str)))]"]
        out.lines += [*pick, *after] if early else [*after, *pick]
        out.decided[""] = " and ".join(x for x in (each, groups) if x)
    else:
        out.lines += after
    out.whole = not out.left
    return out


ENTRIES = "entries with"         # a condition on the entries of the file, whatever columns the finished table has


def _of_the_groups(sheet: Sheet, f: Frame) -> tuple[str, str]:
    """The condition of a table that adds up in two parts: (what is asked of a finished row, what is asked of an entry of the file).
    "Balance > 10 lakh" in a list of customers with their balance means the balance of the customer, not of one bill."""
    shown = {idkey(c.name) for c in sheet.columns if c.how != "leave blank" and (c.how == "work out" or f.kinds.get(c.source) == "number")}
    names = {idkey(c.source): c.name for c in sheet.columns if c.how == "copy" and f.kinds.get(c.source) == "number"}
    groups, each = [], []
    for part in wording.parts(_in_figures(sheet.only), "&") if sheet.only else ():
        if part.strip().startswith(ENTRIES):
            each.append(part)
            continue
        left = part
        for words, sign in _OPS:
            left = re.sub(rf"(?<!\w){re.escape(words)}(?!\w)", f" {sign} ", left, flags=re.I)
        m = re.fullmatch(r"(?:only |where |rows |with )*(?:(?:the )?(?:sum|total) (?:of )?)?(.*?)\s*(<=|>=|!=|==|<|>|=)\s*(-?[\d,.]+)\s*", left.strip(), re.I)
        key = idkey(m.group(1)) if m else ""
        if m and key in shown:
            groups.append(f"{next(c.name for c in sheet.columns if idkey(c.name) == key)} {m.group(2)} {m.group(3)}")
        elif m and key in names:
            groups.append(f"{names[key]} {m.group(2)} {m.group(3)}")
        elif re.search(r"[<>=]", left) and any(c.how == "work out" and c.name not in f.kinds and re.search(rf"(?<!\w){re.escape(c.name)}(?!\w)", left) for c in sheet.columns):
            groups.append(left.strip())                  # "Total Spent > Allowed": two columns of the finished row
        else:
            each.append(part)
    return " and ".join(groups), " and ".join(each) if groups else sheet.only


# --------------------------------------------------------------------------------------------------- conditions
_TESTS = ("is one of", "is not one of", "at most", "less than", "at least", "more than", "is blank", "is filled")
_SIGN = {"at most": "<=", "less than": "<", "at least": ">=", "more than": ">"}


def puts_into_classes(c: Any) -> bool:
    return c.how == "work out" and (len(set(re.findall(r"'([^']{2,60})'", c.rule))) >= 2 or bool(re.search(r"\bif\b.*\b(?:otherwise|else)\b", c.rule, re.I | re.S)))


def _subjects(f: Frame, more: dict[str, str], ends: Any) -> dict[str, tuple[str, str]]:
    """What a condition can be about: every column, and the days between dates. name -> (kind, how it is written in pandas).
    Days are offered in the direction in which they are mostly positive, so that nobody has to think about the sign."""
    kinds = {**f.kinds, **more}
    out = {c: (kind, f"df[{c!r}]") for c, kind in kinds.items() if kind != "date"}
    dates = [c for c, kind in kinds.items() if kind == "date" and c in f.df]
    until = "the period end"
    for c in dates:
        out[c] = ("filled", f"df[{c!r}]")
        if ends is not None:
            ahead = (pd.to_datetime(f.df[c]) - pd.Timestamp(ends)).dt.days.dropna()
            if len(ahead) and (ahead > 0).mean() > 0.5:
                out[f"days from {until} to {c}"] = ("number", f"(df[{c!r}] - period_end).dt.days")
            else:
                out[f"days from {c} to {until}"] = ("number", f"(period_end - df[{c!r}]).dt.days")
    for n, a in enumerate(dates[:4]):
        for b in dates[n + 1:4]:
            apart = (pd.to_datetime(f.df[b]) - pd.to_datetime(f.df[a])).dt.days.dropna()
            first, then = (a, b) if not len(apart) or (apart >= 0).mean() >= 0.5 else (b, a)
            out[f"days from {first} to {then}"] = ("number", f"(df[{then!r}] - df[{first!r}]).dt.days")
    return out


def _condition(test: dict[str, Any], subjects: dict[str, tuple[str, str]], f: Frame) -> tuple[str, str]:
    """(one test as pandas, what is wrong with it)."""
    kind, code = subjects[test["what"]]
    name, how, value = test["what"], test["is"], test.get("value")
    if how in ("is blank", "is filled"):
        return f"{code}.{'isna' if how == 'is blank' else 'notna'}()", ""
    if how in _SIGN:
        if kind != "number":
            return "", f"{name} is not a figure, so it cannot be {how} something"
        if isinstance(value, str) and value in subjects:
            return (f"({code} {_SIGN[how]} {subjects[value][1]})", "") if value != name else ("", f"{name} is compared with itself")
        try:
            return f"({code} {_SIGN[how]} {float(str(value).replace(',', '')):g})", ""
        except ValueError:
            return "", f'"{name} {how} {value}" needs a figure'
    values = [str(v).strip() for v in (value if isinstance(value, list) else [value]) if str(v or "").strip()]
    held = {str(v).strip().casefold(): str(v) for v in f.df[name].dropna().unique()} if name in f.df else {v.casefold(): v for v in values}
    meant: list[str] = []
    for v in values:
        meant += [v.casefold()] if v.casefold() in held else get_close_matches(v.casefold(), held, 1, 0.85) or [h for h in held if len(v) > 3 and v.casefold() in h]
    if not meant:
        return "", f'no row has {", ".join(values) or "that"} in {name}; it holds {", ".join(list(held.values())[:8])}'
    return f"{'~' if how == 'is not one of' else ''}{code}.astype(str).str.strip().str.casefold().isin({list(dict.fromkeys(meant))!r})", ""


_MANY = 24                   # a text column of at most so many different words is offered word by word

_RULES = """Turn a rule into tests a program can run on every row of a table. Lines are tried from the top; the first line whose tests ALL hold gives the answer; when no line holds, "otherwise" is the answer.
Tests inside one line are joined by AND. For OR write one more line with the same answer. A kind of row that is not in the table needs no line. Test only what the rule speaks of.
Days are plain numbers: 1 month = 30, 3 months = 92, 6 months = 183, 1 year = 365. A blank date passes no test about days. Answer with JSON in one line, without spaces or line breaks between its parts."""

_SHOWN = [
    {"role": "user", "content": """table_1: 50 rows
  "Trip No": text, e.g. 'T1', 'T2'
  "Vehicle": text, one of 'Truck', 'Van', 'Hired car', 'Bus'
  "Km": number
  "Started": date, 2025-04-02 to 2026-02-11
  "Ended": date, 2025-04-03 to 2026-02-15, 2 blank

Which "Kind" does a row get?
Rule: 'Long haul' for buses, and for lorries on the road for more than 3 months or beyond 900 km; 'Open' while a lorry is not back; 'Local' for everything else"""},
    {"role": "assistant", "content": '{"lines":[{"when":[{"what":"Vehicle","is":"is one of","value":["Bus"]}],"then":"Long haul"},{"when":[{"what":"Vehicle","is":"is one of","value":["Truck"]},{"what":"days from Started to Ended","is":"more than","value":92}],"then":"Long haul"},'
                                     '{"when":[{"what":"Vehicle","is":"is one of","value":["Truck"]},{"what":"Km","is":"more than","value":900}],"then":"Long haul"},{"when":[{"what":"Vehicle","is":"is one of","value":["Truck"]},{"what":"Ended","is":"is blank"}],"then":"Open"}],"otherwise":"Local"}'}]


def _test_form(subjects: dict[str, tuple[str, str]], f: Frame) -> dict[str, Any]:
    """What a test may look like, so that a date is never compared with a word nor a word with a figure."""
    def one(names: Sequence[str], how: Sequence[str], value: dict[str, Any] | None) -> dict[str, Any]:
        return {"type": "object", "properties": {"what": {"type": "string", "enum": list(names)}, "is": {"type": "string", "enum": list(how)}, **({"value": value} if value else {})}, "required": ["what", "is", *(["value"] if value else [])]}
    figures = [n for n, (kind, _) in subjects.items() if kind == "number"]
    forms = []
    for n, (kind, _) in subjects.items():
        if kind in ("number", "filled"):
            continue
        held = [str(v) for v in f.df[n].dropna().unique()] if n in f.df else []
        forms.append(one([n], _TESTS[:2], {"type": "array", "minItems": 1, "maxItems": 12, "items": {"type": "string", "enum": held} if 0 < len(held) <= _MANY else {"type": "string", "maxLength": 60}}))
    if figures:
        forms.append(one(figures, list(_SIGN), {"type": "number"}))
    if len(figures) > 1:
        forms.append(one(figures, list(_SIGN), {"type": "string", "enum": figures}))
    forms.append(one(list(subjects), _TESTS[-2:], None))
    return {"anyOf": forms}


def decide(what: str, rule: str, classes: list[str], f: Frame, more: dict[str, str], ends: Any, gateway: Gateway, engagement_id: str = "", hint: str = "") -> tuple[str, str]:
    """A rule in words as a list of tests the model fills in, turned into pandas by the program: (np.select(...), the tests in words).
    Empty when no usable answer came."""
    subjects = _subjects(f, more, ends)
    line = {"type": "object", "properties": {"when": {"type": "array", "items": _test_form(subjects, f), "minItems": 1, "maxItems": 4}, "then": {"type": "string", "enum": classes}}, "required": ["when", "then"]}
    form = {"type": "object", "properties": {"lines": {"type": "array", "items": line, "minItems": 1, "maxItems": 8}, "otherwise": {"type": "string", "enum": classes}}, "required": ["lines", "otherwise"]}
    days = [n for n in subjects if n.startswith("days from ")]
    ask = described([f]) + "".join(f'\n  "{n}": number, worked out' for n in [*more, *days]) + (f"\nThe period ends on {ends:%Y-%m-%d}." if ends else "") + f"\n\n{what}\nRule: {rule}" + (f"\n\n{hint}" if hint else "")
    turns = [{"role": "system", "content": _RULES}, *_SHOWN, {"role": "user", "content": ask}]
    masked = Outline([{"headings": list(f.kinds), "rows": [[_show(r[c]) for c in f.kinds] for _, r in f.df.head(5).iterrows()]}])
    codes: list[str] = []
    for _ in range(2):
        try:
            reply = gateway.ask(Call("conditions", turns, engagement_id=engagement_id, timeout=120, prefer_local=False, schema=form, outline=masked, request=rule, instruction=_RULES, options={"temperature": 0, "num_predict": 700, "num_ctx": 8192}))
        except GatewayError:
            return "", ""
        wrong, codes, answers, said = [], [], [], []
        for one in (reply.data or {}).get("lines") or []:
            tests = [_condition(t, subjects, f) for t in one["when"]]
            wrong += [problem for _, problem in tests if problem]
            if all(not problem for _, problem in tests):
                codes.append(" & ".join(code for code, _ in tests))
                answers.append(one["then"])
                said.append(" and ".join(_in_words(t) for t in one["when"]) + f": {one['then']}")
        if not wrong and codes:
            break
        turns = [*turns[:4], {"role": "assistant", "content": reply.text}, {"role": "user", "content": "Correct this and answer again in full:\n- " + "\n- ".join(dict.fromkeys(wrong) or ["there is no line"])}]
    if not codes:
        return "", ""
    rest = str((reply.data or {}).get("otherwise") or classes[-1])
    return f"np.select([{', '.join(codes)}], {answers!r}, default={rest!r})", "; ".join([*said, f"otherwise: {rest}"])


def _in_words(test: dict[str, Any]) -> str:
    value = test.get("value")
    return f"{test['what']} {test['is']} " + (", ".join(map(str, value)) if isinstance(value, list) else f"{value:g}" if isinstance(value, (int, float)) else str(value or "")) if value not in (None, []) else f"{test['what']} {test['is']}"




def meaning_of(word: str, choices: list[str], request: str, f: Frame, gateway: Gateway, engagement_id: str = "") -> str:
    """Which of several counts a bare word of a rule means ("days" of an ageing: from the due date to the period end)."""
    form = {"type": "object", "properties": {"means": {"type": "string", "enum": choices}}, "required": ["means"]}
    system = "Say which count a word in a rule means. An ageing, or days overdue, runs from the due date to the period end; without a due date from the date of the bill. JSON in one line."
    masked = Outline([{"headings": list(f.kinds), "rows": [[_show(r[c]) for c in f.kinds] for _, r in f.df.head(5).iterrows()]}])
    ask = f"Request: {request[:300]}\nColumns: {', '.join(f.kinds)}\nRule: {word}\nWhat is counted here? One of: {'; '.join(choices)}"
    try:
        reply = gateway.ask(Call("conditions", [{"role": "system", "content": system}, {"role": "user", "content": ask}], engagement_id=engagement_id, timeout=60, prefer_local=False, schema=form, outline=masked,
                                 request=word, instruction=system, options={"temperature": 0, "num_predict": 60, "num_ctx": 8192}))
    except GatewayError:
        return ""
    return str((reply.data or {}).get("means") or "")
