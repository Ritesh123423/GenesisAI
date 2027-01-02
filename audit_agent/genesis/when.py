"""Which days a request speaks of, and whether a table keeps to them. No model is asked.

``read`` finds every day, month, quarter and year in a message, in English, Hindi or Hinglish, and what the words around it say about
it: before, after, between, since, till, in. ``take_out`` and ``put`` write that into the condition of a sheet, on the date column the
message means. ``kept`` holds the finished table against it once more, row by row, whoever made the table. What was not kept is named
in the reply, and the reply is Partial (``checker.kept``).

A day can also be the day the figures are worked out for ("ageing as on 31 March", "depreciation for FY 2025-26"). Such a day limits
no rows; where it could mean either, the reply says how it was taken.
"""
from __future__ import annotations

import calendar
import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from difflib import get_close_matches
from typing import Any

import pandas as pd

from audit_agent.genesis import removal, wording
from audit_agent.genesis.evidence import Frame

_L = wording.LETTER
MONTHS = {name: n for n, names in enumerate((
    "jan january जनवरी", "feb february फरवरी फ़रवरी", "mar march मार्च", "apr april अप्रैल", "may मई", "jun june जून", "jul july जुलाई", "aug august अगस्त",
    "sep sept september सितंबर सितम्बर", "oct october अक्टूबर", "nov november नवंबर नवम्बर", "dec december दिसंबर दिसम्बर"), 1) for name in names.split()}
_FULL = [m for m in MONTHS if m.isascii() and len(m) > 4]
_FY = r"(?:f\.?\s?y\.?|(?:financial|fiscal|fin\.?|accounting)\s+year|वित्ती?य?\s+वर्ष|वित्त\s+वर्ष)"
_QUARTERS = {"1": 1, "2": 2, "3": 3, "4": 4, "first": 1, "second": 2, "third": 3, "fourth": 4, "last": 4, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4}
_APART = r"(?<![\w/.\-])"                                  # not a piece of an invoice number or an amount
_ENDS = r"(?![\w/]|[-.,]\d)"


# ------------------------------------------------------------------------------------------------- the days themselves
@dataclass(frozen=True)
class Point:
    """A day, month, quarter or year where it stands in a text."""
    at: int
    to: int
    first: date
    last: date
    what: str                                              # day, month, quarter, year
    dated: bool = True                                     # False: no year was written, it was taken from the period


def plain(text: str) -> str:
    """The text with the figures of every script as 0-9 and one form of each letter; places in it stay where they are."""
    return "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() and unicodedata.digit(c, None) is not None else c for c in unicodedata.normalize("NFC", text))


def _month(word: str) -> int:
    word = word.casefold()
    if word in MONTHS:
        return MONTHS[word]
    near = get_close_matches(word, _FULL, 1, 0.8) if len(word) >= 5 else []
    return MONTHS[near[0]] if near else 0


def _year(text: str) -> int:
    return int(text) + (2000 if len(text) == 2 else 0)


def _day(y: int, m: int, d: int) -> tuple[date, date, str] | None:
    try:
        return (one := date(y, m, d)), one, "day"
    except ValueError:
        return None


def _whole_month(y: int, m: int) -> tuple[date, date, str]:
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]), "month"


def _nearest(month: int, near: date) -> int:
    """The year of a month nobody gave a year: the last such month up to the end of the period."""
    return near.year if month <= near.month else near.year - 1


def points(text: str, near: date | None = None) -> list[Point]:
    """Every day, month, quarter and year of a text (``plain`` form), in the order they stand. ``near``: the end of the period, for "in March"."""
    near = near or date.today()
    out: list[Point] = []

    def each(pattern: str) -> Iterator[re.Match[str]]:
        rule, at = re.compile(_APART + pattern, re.I), 0
        while m := rule.search(text, at):
            at = m.start() + 1
            if not any(p.at < m.end() and m.start() < p.to for p in out):
                yield m

    def add(m: re.Match[str], found: tuple[date, date, str] | None, dated: bool = True) -> None:
        if found and not any(p.at < m.end() and m.start() < p.to for p in out):
            out.append(Point(m.start(), m.end(), *found, dated))
    for m in each(rf"(\d{{4}})[-/.](\d{{1,2}})[-/.](\d{{1,2}}){_ENDS}"):
        add(m, _day(int(m[1]), int(m[2]), int(m[3])))
    for m in each(rf"(\d{{1,2}})\s?[-/.]\s?(\d{{1,2}})\s?[-/.]\s?(\d{{4}}|\d{{2}}){_ENDS}"):
        add(m, _day(_year(m[3]), int(m[2]), int(m[1])) or _day(_year(m[3]), int(m[1]), int(m[2])))      # 03/31/2026 has no 31st month
    for m in each(rf"(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:to|till|-|–|se|से|(?<=between \d )and|(?<=between \d\d )and|(?<=between \d )&|(?<=between \d\d )&)\s*(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?({_L}{{3,}})(?:[\s.,/'’-]*(\d{{4}}|\d{{2}}))?{_ENDS}"):      # 1-5 March 2026
        if n := _month(m[3]):
            y = _year(m[4]) if m[4] else _nearest(n, near)
            one, two = _day(y, n, int(m[1])), _day(y, n, int(m[2]))
            add(m, (one[0], two[1], "range") if one and two and one[0] <= two[1] else None, bool(m[4]))
    for m in each(rf"(\d{{1,2}})(?:st|nd|rd|th)?[\s./-]*(?:of\s+)?({_L}{{3,}})[\s.,/'’-]*(\d{{4}}|\d{{2}}){_ENDS}"):
        add(m, _day(_year(m[3]), n, int(m[1])) if (n := _month(m[2])) else None)
    for m in each(rf"({_L}{{3,}})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}}){_ENDS}"):
        add(m, _day(int(m[3]), n, int(m[2])) if (n := _month(m[1])) else None)
    quarter = r"(?:q(?:uarter)?[\s-]?([1-4])|(first|second|third|fourth|last|1st|2nd|3rd|4th)\s+(?:quarter|qtr))\s*(?:of\s+|for\s+|,\s*)?(?:the\s+)?"
    for m in each(rf"(?:{quarter})?(?:({_FY}|year|साल|वर्ष)[\s:'’-]*)?(\d{{4}}|\d{{2}})\s?[-–/]\s?(\d{{4}}|\d{{2}}){_ENDS}"):
        start = _year(m[4])
        if (start + 1) % 100 == int(m[5]) % 100 and (len(m[4]) == 4 or m[3]):
            add(m, _part(start, m[1] or m[2]))
    for m in each(rf"(?:{quarter})?{_FY}[\s:'’-]*(\d{{4}}|\d{{2}}){_ENDS}"):          # FY26 and FY 2026 end in March 2026
        add(m, _part(_year(m[3]) - 1, m[1] or m[2]))
    for m in each(rf"{quarter}(?!\d)"):
        add(m, _part(near.year - (near.month < 4), m[1] or m[2]), False)
    for m in each(rf"({_L}{{3,}})(\s*[.,'’/-]\s*|\s+)?(\d{{4}}|\d{{2}}){_ENDS}"):
        if n := _month(m[1]):
            if len(m[3]) == 4 or (m[2] or "").strip() or abs(int(m[3]) - near.year % 100) <= 3:
                add(m, _whole_month(_year(m[3]), n))
            else:
                add(m, _day(_nearest(n, near), n, int(m[3])), False)
    for m in each(rf"(0?[1-9]|1[0-2])[/-](\d{{4}}){_ENDS}"):
        add(m, _whole_month(int(m[2]), int(m[1])))
    for m in each(rf"(\d{{1,2}})(?:st|nd|rd|th)?[\s.-]*(?:of\s+)?({_L}{{3,}})(?!{_L})"):
        add(m, _day(_nearest(n, near), n, int(m[1])) if (n := _month(m[2])) else None, False)
    for m in each(rf"({_L}{{3,}})(?!{_L})"):
        if n := MONTHS.get(m[1].casefold(), 0):
            add(m, _whole_month(_nearest(n, near), n), False)
    for m in each(rf"((?:19|20)\d\d){_ENDS}"):
        add(m, (date(int(m[1]), 1, 1), date(int(m[1]), 12, 31), "year"))
    return sorted(out, key=lambda p: p.at)


def _part(start: int, quarter: str | None) -> tuple[date, date, str]:
    """The financial year that starts in April of ``start``, or one quarter of it."""
    if not quarter:
        return date(start, 4, 1), date(start + 1, 3, 31), "year"
    month = 3 * _QUARTERS[quarter.casefold()] + 1
    y, m = (start, month) if month <= 12 else (start + 1, month - 12)
    return date(y, m, 1), _whole_month(y, m + 2)[1], "quarter"


def days(text: str, near: date | None = None) -> set[date]:
    """The first and the last day of everything a text names."""
    return {d for p in points(plain(text), near) for d in (p.first, p.last)}


# --------------------------------------------------------------------------------------- what is said about them
def _phrases(told: dict[str, str]) -> dict[tuple[str, ...], str]:
    return {tuple(p.split()): sign for sign, names in told.items() for p in names.split(", ")}


_IN_FRONT = _phrases({
    "<": "before, prior to, earlier than, older than, preceding",
    ">": "after, later than, newer than, post, subsequent to, beyond",
    "<=": "on or before, not after, not later than, no later than",
    ">=": "on or after, on and after, not before, not earlier than, no earlier than, since, from, starting, starting from, starting on, beginning, beginning from, effective from, with effect from, w e f, wef",
    "until": "till, until, til, upto, up to, by, latest by, to",
    "in": "on, dated, dt, date, in, within, during, between",
    "named": "for, of, pertaining to, relating to, covering",
    "day": "as on, as at, as of, position on, balance on, balances on",
    "ended": "ended, ended on, ending, ending on, end",
})
_BEHIND = _phrases({
    "<": "se pehle, se pahle, se phle, se pehele, ke pehle, ke pahle, pehle, pahle, se purane, se purana, se purani, se poorv, से पहले, के पहले, पहले, से पूर्व, से पुराने",
    ">": "ke baad, k baad, ke bad, k bad, baad, ke pashchat, ke aage, के बाद, बाद, के पश्चात",
    "<=": "or before, or earlier, and before, and earlier",
    ">=": "se, se lekar, se leke, se ab tak, se aaj tak, onwards, onward, and onwards, or after, or later, and after, and later, से, से लेकर, से अब तक, से आज तक",
    "until": "tak, तक",
    "in": "me, mein, mei, में, ko, को",
    "named": "ka, ke, ki, k, का, के, की, wale, wala, wali, वाले, वाली, वाला",
})
_WORDS_OF_TIME = frozenset("the this date dt day month months mahine mahina maah year saal quarter period tarikh tareekh taarikh tarik तारीख महीने महीना माह साल वर्ष".split())
_TYPED = [w for phrase in _IN_FRONT for w in phrase if len(phrase) == 1 and len(w) >= 5] + ["later", "earlier", "between"]
_TO = {(w,) for w in ("to", "till", "until", "upto", "through", "se", "से", "-", "–", "—")} | {("up", "to"), ("se", "lekar"), ("se", "leke"), ("से", "लेकर")}
_AND = {(w,) for w in ("and", "aur", "&", "or", "ya", "और", "या", ",")}
_BETWEEN = {"between", "btw", "beech", "bich", "bicha", "बीच"}
_NOT = {"not", "except", "excluding", "exclude", "without", "barring"}               # in front of the days
_NOT_BEHIND = {"chhodkar", "chhod", "छोड़कर", "alawa", "अलावा", "siwa", "सिवाय"}      # behind them: "the year except March" leaves the year in
_BREAK = set(".;:?!|\n।")
_LIMITS = ("<", ">", "<=", ">=")


@dataclass(frozen=True)
class Span:
    """A stretch of days a message limits something to, both ends taken in; no end: open on that side."""
    words: str                                             # as the user wrote it: "31.03.2026 ke baad"
    first: date | None
    last: date | None
    kind: str                                              # limit: rows are meant; until, named: rows, or the time the figures are worked out for; day: that alone
    what: str = "day"
    outside: bool = False                                  # "except March": everything but these days
    at: int = 0
    to: int = 0
    near: tuple[tuple[str, int], ...] = ()                 # the words beside it, with how far off they stand
    said: tuple[date, ...] = field(default=(), compare=False)      # the days as they stand in the message

    def holds(self, first: Any, last: Any) -> bool:
        """Whether something that lies between two days lies in the stretch."""
        if first is None or first != first:
            return False
        within = (self.first is None or first >= self.first) and (self.last is None or last <= self.last)
        return within != self.outside


def _tokens(text: str) -> list[str]:
    """Words, figures and signs in small letters; a misspelt "befor" or "untill" as it is meant."""
    out = []
    for t in re.findall(rf"{_L}+|\d[\d,.]*|[^\s\w]|\n", text.casefold()):
        near = get_close_matches(t, _TYPED, 1, 0.84) if len(t) >= 4 and t not in _TYPED and t.isascii() and t.isalpha() and (t,) not in _IN_FRONT and (t,) not in _BEHIND else []
        out.append(near[0] if near and t not in ("later", "alter", "sinces") else t)
    return out


def _said_in_front(tokens: list[str]) -> tuple[str, int, list[str]]:
    """(what the words in front of a date say about it, how many of them belong to it, the noun of "year ended")."""
    weak, used, left, noun = ("", 0), 0, list(tokens), ""
    while left:
        size = next((n for n in (3, 2, 1) if tuple(left[-n:]) in _IN_FRONT and len(left) >= n), 0)
        if size:
            sign = _IN_FRONT[tuple(left[-size:])]
            used += size
            if sign == "ended":
                noun = left[-size - 1] if len(left) > size else ""
                return "ended", used, [noun]
            if sign != "named":
                return sign, used, []
            weak = weak if weak[0] else (sign, used)
            left = left[:-size]
        elif left[-1] in _WORDS_OF_TIME:
            used, left = used + 1, left[:-1]
        else:
            break
    return weak[0], weak[1], []


def _said_behind(tokens: list[str]) -> tuple[str, int]:
    skipped = 0
    while skipped < len(tokens) and tokens[skipped] in _WORDS_OF_TIME:
        skipped += 1
    for at in dict.fromkeys((0, skipped)):
        for n in (3, 2, 1):
            if len(tokens) >= at + n and (sign := _BEHIND.get(tuple(tokens[at:at + n]))):
                return sign, at + n
    return "", 0


def _up_to_break(tokens: list[str], back: bool = False) -> list[str]:
    cut = [n for n, t in enumerate(tokens) if t in _BREAK]
    return tokens if not cut else tokens[cut[-1] + 1:] if back else tokens[:cut[0]]


def _of_an_amount(text: str, at: int, to: int) -> bool:
    """Whether a word for an amount stands beside a stretch of a text: "quarter total", "sum of Q2". That is a figure and no day."""
    from audit_agent.genesis import rules
    from audit_agent.workpapers import corrections

    def beside(words: list[str]) -> str:                   # the next word that is not one of the small ones between them
        return next((w for w in words if (w,) not in _IN_FRONT and (w,) not in _BEHIND and w not in _WORDS_OF_TIME), "")
    near = [beside(_up_to_break(_tokens(text[:at]), back=True)[::-1]), beside(_up_to_break(_tokens("." if "," in text[at:to] else text[to:])))]
    return any(w and rules._MONEY.fullmatch(corrections.in_english(w)) for w in near)


def loosely(text: str) -> str:
    """Words for a time nobody can put a day to ("last month", "Q2" without a year); empty when there are none, or when they belong to an amount."""
    text = plain(text)
    found = [m.span() for m in _LOOSE.finditer(text)] + [(p.at, p.to) for p in points(text) if p.what == "quarter" and not p.dated]
    return next((text[a:b] for a, b in sorted(found) if not _of_an_amount(text, a, b)), "")


def read(request: str, ends: Any = None) -> list[Span]:
    """Every stretch of days in a message. ``ends``: the end of the period, for a month nobody gave a year. A quarter without a year is a day
    only when a word says so ("before Q3", "in the second quarter"); beside "total" or "sum" it is an amount."""
    text = plain(request)
    near = ends if isinstance(ends, date) or ends is None else pd.Timestamp(ends).date()
    near = near.date() if isinstance(near, pd.Timestamp) else near
    found = [p for p in points(text, near) if p.dated or p.what != "quarter" or not _of_an_amount(text, p.at, p.to)]
    out: list[Span] = []
    n = 0
    while n < len(found):
        p, before = found[n], found[n - 1].to if n else 0
        front = _up_to_break(_tokens(text[before:p.at]), back=True)
        said, used, noun = _said_in_front(front)
        q = found[n + 1] if n + 1 < len(found) else None
        gap = _tokens(text[p.to:q.at]) if q else []
        joined = tuple(t for t in gap if t not in _WORDS_OF_TIME and t not in ("ke", "ki", "ka"))
        behind = _up_to_break(_tokens(text[(q or p).to:found[n + 2].at if q and n + 2 < len(found) else len(text)]))
        between = bool({"between", "btw"} & set(front[-3:])) or bool(_BETWEEN & set(behind[:3])) and bool(q)
        if q and (joined in _TO or between and joined in _AND or len(joined) == 2 and joined[0] in ("to", "till") and joined[1] in ("the", "end")):
            first = p.first if p.dated or not q.dated else _beside(p, q)
            tail = _said_behind(behind)
            sign = "in" if between or joined[0] in ("se", "से") or said in (*_LIMITS, "in") or tail[0] == "in" else "named"
            told = (used if said not in ("ended", "day") else 0, tail[1] + (2 if _BETWEEN & set(behind[:3]) else 0))
            if p.what == q.what == "quarter" and not p.dated and not q.dated and sign != "in":
                n += 2                                     # "the difference from Q1 to Q2" names no year
                continue
            if first <= q.last:
                out.append(_span(text, p.at, q.to, front, behind, told, first, q.last, "limit" if sign == "in" else "named", "range"))
                n += 2
                continue
        behind = _up_to_break(_tokens(text[p.to:q.at if q else len(text)]))
        after, more = _said_behind(behind)
        if q and not after and joined in _AND and not said.startswith("ended"):      # "in March and April", "March aur April ke"
            after, more = _said_behind(_up_to_break(_tokens(text[q.to:found[n + 2].at if n + 2 < len(found) else len(text)])))
            more = 0
            p = p if p.dated or not q.dated else replace(p, first=_beside(p, q), last=_whole_month(_beside(p, q).year, p.first.month)[1]) if p.what == "month" else p
        if not said and out and tuple(_tokens(text[before:p.at])) in _AND and out[-1].to >= found[n - 1].to and out[-1].what == p.what:
            said, used = {"limit": "in", "named": "named"}.get(out[-1].kind, ""), 0
        if said == "ended":
            whole = {"year": 12, "quarter": 3, "month": 1, "साल": 12}.get(noun[0] if noun else "", 0)
            said, used = "day", used
            if whole and p.what == "day":
                y, m = (p.last.year, p.last.month - whole + 1)
                p = replace(p, first=date(y - (m < 1), m + 12 * (m < 1), 1), what="year" if whole == 12 else "quarter" if whole == 3 else "month")
                deeper = _said_in_front(front[:-used - 1] if len(front) > used else [])
                said, used = deeper[0] or "named", used + 1 + deeper[1]
        sign = after if after in (*_LIMITS, "until") and said not in _LIMITS else said if said else after
        if p.what == "month" and not p.dated and not sign and (text[p.at:p.to].casefold() not in ("may", "mar") or text[p.at].isupper() and before + len(text[before:p.at].strip()) > 0):
            sign = "named"                                 # "April bills", "the bills of … and May"
        if p.what == "range":
            sign = "in" if sign not in ("", "named") else "named"
        if p.what in ("month", "quarter") and not p.dated and (not sign or sign == "named" and p.what == "quarter") or p.what == "year" and p.first.month == 1 and not sign:
            n += 1                                         # "may" is a verb, 2025 a number
            continue
        if sign in ("", "named") and p.what == "day":
            sign = "named" if sign else "day"
        if sign == "in" and after == "in" and said != "in" and p.what == "day" and (p.last + timedelta(days=1)).day == 1:
            sign = "named"                                 # "31 March ko kitna baaki hai"
        kind = "limit" if sign in (*_LIMITS, "in") else "until" if sign == "until" else "day" if sign == "day" else "named"
        since, until = {"<": (None, p.first - timedelta(days=1)), "<=": (None, p.last), "until": (None, p.last), ">": (p.last + timedelta(days=1), None), ">=": (p.first, None)}.get(sign, (p.first, p.last))
        out.append(_span(text, p.at, p.to, front, behind, (used, more), since, until, kind, p.what, (p.last if sign in (">", "<=", "until") else p.first,)))
        n += 1
    gone = removal.places(text, [(s.at, s.to) for s in out]) if out else {}       # "remove the bills dated before 1 April": everything but these days
    return [replace(s, words=gone[n], kind="limit", outside=True) if n in gone and s.kind != "day" and not s.outside else s for n, s in enumerate(out)]


def _beside(p: Point, q: Point) -> date:
    """The first day of a month or day without a year that stands before one with a year: "15 January to 10 March 2026"."""
    y = q.last.year - (p.first.month > q.last.month)
    return date(y, p.first.month, min(p.first.day, calendar.monthrange(y, p.first.month)[1]))


def _span(text: str, at: int, to: int, front: list[str], behind: list[str], told: tuple[int, int], first: date | None, last: date | None, kind: str, what: str, said: tuple[date, ...] = ()) -> Span:
    start, stop = at, to
    for _ in range(told[0]):                               # the words that say how the days are meant, in front and behind
        start = m.start() if (m := re.search(r"(?:[^\W_]|[\u0900-\u0963])+\W*$|[^\s\w]\s*$", text[:start])) else start
    for _ in range(told[1]):
        stop += m.end() if (m := re.match(r"\s*(?:(?:[^\W_]|[\u0900-\u0963])+|[^\s\w])", text[stop:])) else 0
    left = front[:len(front) - told[0]] if told[0] else front
    beside = [(w, n + 1) for n, w in enumerate(reversed(left[-7:]))] + [(w, n + 1) for n, w in enumerate(behind[told[1]:told[1] + 7])]
    for n, words in ((-1, left), (1, behind[told[1]:])):  # "except March", "March chhodkar" belongs to it
        at_ = next((k for k in (1, 2) if len(words) >= k and words[k - 1 if n > 0 else -k] in (_NOT_BEHIND if n > 0 else _NOT)), 0) if kind in ("limit", "named") else 0
        for _ in range(at_):
            if n < 0 and (m := re.search(r"(?:[^\W_]|[\u0900-\u0963])+\W*$", text[:start])):
                start = m.start()
            elif n > 0 and (m := re.match(r"\s*(?:[^\W_]|[\u0900-\u0963])+", text[stop:])):
                stop += m.end()
    outside = kind in ("limit", "named") and first is not None and last is not None and (bool(_NOT & set(left[-2:])) or bool(_NOT_BEHIND & set(behind[told[1]:told[1] + 2])))
    return Span(" ".join(text[start:stop].split()).strip(" ,"), first, last, kind, what, outside, start, stop, tuple(beside), said or tuple(d for d in (first, last) if d))


def without(text: str, ends: Any = None) -> str:
    """The text without its days and what is said about them."""
    out, at = "", 0
    clean = plain(text)
    for s in read(text, ends):
        out, at = out + clean[at:s.at] + " ", max(at, s.to)
    return out + clean[at:]


# ----------------------------------------------------------------------------------------------- the column that is meant
AHEAD = re.compile(r"\b(?:due|maturity|matures|expiry|expires|valid|renewal|next|end|upto|till)\b", re.I)      # days that lie after the entry
_EVENTS = [set(x.split()) for x in (
    "paid pay payment paying payments bhugtan pay भुगतान cleared", "invoice invoiced inv bill bills billed billing बिल", "due overdue maturity mature matures maturing expire expires expiry expiring lapse end ends valid renewal renew khatm समाप्त देय",
    "purchase purchased bought buy acquired acquisition addition additions added capitalised capitalized kharida kharide kharidi khareeda khareede khareedi खरीदा खरीदे खरीदी", "doj join joined joining joiner joiners hired appointed appointment", "dol left leaving exit exited resigned relieving relieved separation",
    "grn receipt received receive receiving collected collection mila mile prapt प्राप्त", "lr grn delivery delivered dispatch dispatched despatch despatched shipped sent bheja", "sale sold sales disposal disposed scrapped becha beche बेचा बेचे",
    "posting posted entry entries entered booked booking recorded transaction transactions txn trans value val", "start starts started commencement commence begin begins inception", "sanction sanctioned disbursed disbursement loan", "deposit deposited jama जमा", "issue issued issues", "approval approved approve", "order orders ordered po",
    "voucher vouchers", "claim claims claimed", "return returned returns filed filing", "return returned back wapas wapsi लौटा वापस", "inspection inspected", "count counted verification verified")]
_PLAIN = {"date", "dt", "dates", "on", "day", "of", "the", "no", "month", "period", "time", "in", "and", "for"}


_DEEDS = {"paid", "received", "collected", "returned", "delivered", "dispatched", "despatched", "shipped", "approved", "joined", "left", "resigned", "matured", "maturing", "matures", "expiring", "expired", "expires",
          "deposited", "cleared", "filed", "inspected", "sanctioned", "disbursed", "claimed", "due", "jama"}      # words that say what happened on the day, not what the list holds
_PAPERS = {"invoice", "bill", "purchase", "purchased", "sale", "sold", "voucher", "order"}      # the date of the paper stands for buying and selling as well


def _another_event(span: Span, column: str, only: bool = False) -> str:
    """"Paid after 31 March" where the file has only the date of the invoice: the word that no date of the file answers."""
    names = [w for w in wording.split(column) if w not in _PLAIN]
    mine = [g for g in _EVENTS if any(w in g for w in names)]
    if not names or not mine and only or any(g & {"posting", "transaction"} for g in mine):      # a plain "Date" is the date of whatever the list holds
        return ""
    for w, far in span.near:
        if far <= 3 and w in _DEEDS and not any(same_event(w, name) for name in names) and not any(g & _PAPERS for g in mine if any(w in x for x in _EVENTS if x & _PAPERS)):
            return w
    return ""


def same_event(word: str, name: str) -> bool:
    """Whether a word of the message speaks of what a heading names: "paid" of "Payment Date"."""
    return word == name or len(word) >= 5 and len(name) >= 5 and word[:5] == name[:5] or any(word in group and name in group for group in _EVENTS)


def stretches(f: Frame, column: str, near: Any = None) -> list[tuple[Any, Any]]:
    """The first and the last day each row stands for under a column of days, or of months and years written as words."""
    if f.kinds.get(column) == "date":
        return [(None, None) if v is None or v != v else (pd.Timestamp(v).date(),) * 2 for v in f.df[column]]
    held: dict[Any, tuple[Any, Any]] = {}
    for v in f.df[column].dropna().unique():
        got = points(plain(str(v)), near if isinstance(near, date) or near is None else pd.Timestamp(near).date())
        whole = len(got) == 1 and got[0].to - got[0].at >= 0.6 * len(str(v).strip()) and (got[0].what != "year" or got[0].first.month == 4 or len(str(v).strip()) == 4)
        held[v] = (got[0].first, got[0].last) if whole else (None, None)
    return [held.get(v, (None, None)) if isinstance(v, str) else (None, None) for v in f.df[column]]


def columns_of_days(f: Frame, near: Any = None) -> list[str]:
    """The columns that say when: dates, and texts such as "Apr-2025" or "Q1 FY 2025-26"."""
    out = [c for c, kind in f.kinds.items() if kind == "date" and c in f.df]
    for c, kind in f.kinds.items():
        if kind == "text" and c in f.df and 0 < f.df[c].nunique() <= 60:
            got = stretches(f, c, near)
            if sum(a is not None for a, _ in got) >= 0.8 * f.df[c].notna().sum():
                out.append(c)
    return out


def column_for(span: Span, f: Frame, near: Any = None, used: Iterable[str] = ()) -> tuple[str, bool]:
    """(the column of a table a stretch of days is about, whether the message leaves no doubt). ``used``: the columns the plan put a day on."""
    there = columns_of_days(f, near)
    if not there:
        return "", False
    best = min(((far, there.index(c), c) for c in there for w, far in span.near for name in wording.split(c) if name not in _PLAIN and same_event(w, name)), default=None)
    if best:
        return best[2], True
    if len(there) == 1:
        return there[0], not AHEAD.search(there[0]) or span.kind == "limit"
    chosen = [c for c in dict.fromkeys(used) if c in there]
    entry = [c for c in there if not AHEAD.search(c)]
    if len(chosen) == 1:
        return chosen[0], False
    return (entry or there)[0], len(entry) == 1


# ------------------------------------------------------------------------------------------------ into the plan, and held to it
@dataclass
class Use:
    """How a stretch of days is used for one table."""
    span: Span
    how: str                                               # rows: only the rows in it; column: a column of the paper carries it; working: the time the figures are worked out for; open: not used
    column: str = ""
    sure: bool = True
    why: str = ""


_COUNTED = re.compile(r"\b(?:period|year)[_ ]end\b|\bdays\b", re.I)


def _works_with_time(sheet: Any, f: Frame) -> list[Any]:
    """The columns that are worked out over time, such as interest, days overdue or depreciation."""
    dates = [k for k, kind in f.kinds.items() if kind == "date"]
    out = []
    for c in sheet.columns:
        named = [k for k in dates if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", c.rule, re.I)]
        if c.how == "work out" and (_COUNTED.search(c.rule) or len(named) > 1 or named and re.search(r"[-+*/]", re.sub(r"\d+[-/.]\d+[-/.]\d+", " ", c.rule))):
            out.append(c)
    return out


def _carried(span: Span, column: str, sheet: Any, marks: bool, ends: Any) -> str:
    """The column of the paper whose rule names these days on that date, unless it only says Yes or No where the rows themselves were asked for."""
    for c in sheet.columns:
        if c.how == "work out" and column and re.search(rf"(?<!\w){re.escape(column)}(?!\w)", c.rule, re.I) and set(span.said) & days(c.rule, _as_day(ends)):
            sums = re.search(r"\b(?:sum|total|count|number|average)\b|[-+*/]\s|\botherwise\s+-?\d", re.sub(r"\d+[-/.]\d+[-/.]\d+", " ", c.rule), re.I)
            if marks or sums:
                return c.name
    return ""


def _as_day(ends: Any) -> date | None:
    return None if ends is None else ends if type(ends) is date else pd.Timestamp(ends).date()


_MARK = {"mark", "marked", "flag", "flagged", "highlight", "highlighted", "tick", "indicate", "whether", "classify", "categorise", "categorize"}
_LASTING = [_EVENTS[n] for n in range(len(_EVENTS)) if _EVENTS[n] & {"purchase", "joined", "start", "sanction"}]      # the day from which something lasts: an asset, an employee, a loan
_LOOSE = re.compile(r"\b(?:last|past|previous|preceding|this|current|next|coming|pich+l[ei]|is|ag+l[ei])\s+(?:(?:\d{1,3}|one|two|three|six)\s+)?(?:months?|quarters?|weeks?|fortnight|days?|mahin[ea]|maah|haft[ea]|din)\b|(?:पिछले|पिछली|इस|अगले|अगली)\s+(?:\d{1,3}\s+)?(?:महीने|माह|तिमाही|हफ्ते|सप्ताह|दिन)", re.I)


def _texts(said: str | Sequence[str]) -> list[str]:
    return [said] if isinstance(said, str) else list(said)


def _spans(said: str | Sequence[str], ends: Any) -> list[Span]:
    return [s for text in _texts(said) for s in read(text, ends) if s.kind != "day"]


def follow(before: Sequence[str], message: str, ends: Any = None) -> list[str]:
    """The messages whose days hold after a follow-up: "only March" within the year narrows the rows down, "no, before 1 March" takes the place
    of "after 1 March", "add April as well" comes on top."""
    new = _spans(message, ends)
    if not new:
        return list(before)
    if {"also", "too", "bhi", "add", "include", "plus", "भी", "well"} & set(_tokens(plain(message))):
        return [*before, message]
    if all(s.outside for s in new):                        # "remove the March ones": from what is there
        return [*(text for text in before if any(s.outside for s in _spans(text, ends)) or _joined([*_spans(text, ends), *new])), message]

    def narrows(a: Span, b: Span) -> bool:
        """Whether the new stretch ``b`` is a part of the old one, or bounds it on its open side."""
        inside = (a.first is None or b.first is not None and b.first >= a.first) and (a.last is None or b.last is not None and b.last <= a.last)
        other = a.last is None and b.first is None and b.last is not None and a.first is not None and a.first <= b.last or a.first is None and b.last is None and b.first is not None and a.last is not None and b.first <= a.last
        return inside and (a.first is not None and a.last is not None) or other
    return [*(text for text in before if all(narrows(a, b) for a in _spans(text, ends) for b in new)), message]


def is_time(text: str) -> bool:
    """Whether a cell names nothing but a day, month, quarter or year: "Apr-2025"."""
    got = points(plain(text))
    return len(got) == 1 and got[0].to - got[0].at >= 0.6 * len(text.strip())


def _lasts(column: str) -> bool:
    """A column with the day from which something lasts: what was bought before the year is still there in the year."""
    return any(w in group for w in wording.split(column) for group in _LASTING)


def uses(sheet: Any, frames: Sequence[Frame], said: str | Sequence[str], ends: Any, alone: bool = True) -> list[Use]:
    """What becomes of every stretch of days of a request in one sheet. ``alone``: it is the only sheet."""
    of = [f for f in frames if f.name in sheet.tables] or list(frames[:1])
    near, out = _as_day(ends), []
    marks = any(_MARK & set(_tokens(plain(text))) for text in _texts(said))
    spans = _spans(said, ends)
    if not alone and any(set(s.said) & days(sheet.only, near) for s in spans):             # one sheet for the bills before, one for the bills after
        spans = [s for s in spans if set(s.said) & days(sheet.only, near)]
    for s in spans:
        put_on = [k for f in of for k in f.kinds if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", sheet.only, re.I)] if sheet.only else []
        choices = [(f, *column_for(s, f, ends, put_on)) for f in of]
        f, column, sure = next((x for x in choices if x[1] and x[2]), next((x for x in choices if x[1]), choices[0] if choices else (None, "", False)))
        if f is None:
            continue
        if not column:
            across = [k for f in of for k in f.kinds if len(p := points(plain(k), near)) == 1 and s.holds(p[0].first, p[0].last)]      # a column for every month
            taken = [k for k in across if any(k in (c.source, c.name) or k in c.rule for c in sheet.columns)]
            if across:
                out.append(Use(s, "column" if taken else "open", taken[0] if taken else across[0], why="" if taken else f"the column “{across[0]}” of your file is not used"))
            elif s.kind == "limit" and not (s.what == "day" and s.first == s.last == near):
                out.append(Use(s, "open", why=f"{f.source} has no column with dates it could be applied to"))
            elif f.period is not None and (s.first and f.period[1].date() < s.first or s.last and f.period[0].date() > s.last):
                out.append(Use(s, "open", why=f"{f.source} is for {f.period[2]}"))
            continue
        timed = _works_with_time(sheet, f)
        said_so = any(same_event(w, name) for w, _ in s.near for name in wording.split(column) if name not in _PLAIN)
        if (deed := _another_event(s, column, len(columns_of_days(f, _as_day(ends))) == 1)) and s.kind in ("limit", "until"):
            out.append(Use(s, "open", column, why=f"you ask for what was “{deed}” then, and {f.source} has no date for that, only “{column}”"))
        elif name := _carried(s, column, sheet, marks, ends):
            out.append(Use(s, "column", name, sure))
        elif s.what == "day" and s.first == s.last == near and not said_so:
            out.append(Use(s, "working", column, sure))    # "what was unpaid on 31 March": the day of the paper
        elif s.kind == "limit" and not (timed and s.what == "range"):
            out.append(Use(s, "rows", column, sure))
        elif s.kind == "limit":                            # "interest from 1 April to 30 June": of the loans given then, or for that time?
            meant = {w for w, _ in s.near}
            asked = next((c.name for c in timed if any(same_event(w, x) for w in meant for x in wording.split(c.name) if len(x) > 3 and x not in _PLAIN)), "")
            out.append(Use(s, "open", column, why=f"it may be the time “{asked}” is to be worked out for, or the rows that are wanted. Every row of the file is in the table, and “{asked}” is counted to {near:%d-%m-%Y}" if near else "the files name no period") if asked else Use(s, "rows", column, sure))
        elif s.kind == "until":
            out.append(Use(s, "working" if AHEAD.search(column) and not said_so else "rows", column, sure))
        elif timed:
            out.append(Use(s, "working" if near is not None and s.last == near else "rows", column, sure))
        elif AHEAD.search(column) and not said_so:
            out.append(Use(s, "working", column, sure) if near is not None and s.last == near else Use(s, "open", column, why=f"{f.source} has no date of the entries, only “{column}”"))
        elif _lasts(column) and not said_so:
            out.append(Use(s, "working", column, sure))
        else:
            out.append(Use(s, "rows", column, sure))
    for u in out:                                          # March and April side by side, but only March has a column
        beside = [x for x in out if x.how == "column" and x is not u and x.span.what == u.span.what]
        if u.how == "rows" and beside and any(b.span.last and u.span.first and b.span.last < u.span.first or u.span.last and b.span.first and u.span.last < b.span.first for b in beside):
            u.how, u.why = "open", f"the table has a column for “{beside[0].span.words}” and none for this"
    if not spans and (loose := next((m for text in _texts(said) if (m := loosely(text))), "")) and of and columns_of_days(of[0], ends):
        dates = columns_of_days(of[0], ends)
        if not days(sheet.only, near) and not any(re.search(rf"(?<!\w){re.escape(k)}(?!\w)", x, re.I) for k in dates for x in [sheet.only, *(c.rule for c in sheet.columns)]):
            out.append(Use(Span(loose, None, None, "named"), "open", dates[0], why=f"no row was picked by “{dates[0]}”"))
    return out


def _parts(only: str) -> list[list[str]]:
    """A condition as the ways to meet it, each a list of tests that all have to hold."""
    held = re.sub(r"(\bbetween\b[^<>=]+?) and ", "\\1 \x00 ", only)
    return [[p.strip().replace("\x00", "and") for p in wording.parts(way) if p.strip()] for way in wording.parts(held, "or")] if only.strip() else [[]]


def take_out(sheet: Any, frames: Sequence[Frame], found: Sequence[Use], ends: Any) -> None:
    """The model's own reading of days that the program has read by itself is left out of the condition."""
    mine = [u for u in found if u.how == "rows"]
    if not mine or not sheet.only:
        return
    dates = {k for f in frames if f.name in sheet.tables for k in columns_of_days(f, ends)}
    said, near = {d for u in mine for d in u.span.said}, _as_day(ends)

    def about(part: str) -> bool:
        on = [k for k in dates if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", part, re.I)]
        named = days(part, near)
        return bool(on) and (bool(named & said) or any(k in {u.column for u in mine} for k in on) and (bool(named) or bool(_COUNTED.search(part)))) or not on and bool(named & said)
    ways = [[p for p in way if not about(p)] for way in _parts(sheet.only)]
    sheet.only = "" if any(not way for way in ways) else " or ".join(dict.fromkeys(" and ".join(way) for way in ways))


def _test(column: str, s: Span, f: Frame, ends: Any) -> list[list[str]]:
    if f.kinds.get(column) != "date":
        values = dict.fromkeys(str(v) for v, (a, b) in zip(f.df[column], stretches(f, column, ends)) if s.holds(a, b))
        return [[f"{column} in ({', '.join(repr(v) for v in values)})"]] if values else [[f"{column} = {_said_day(s.first or s.last)}"]]
    first, last = s.first, s.last
    if s.outside:
        return [*([[f"{column} < {_said_day(first)}"]] if first else []), *([[f"{column} > {_said_day(last)}"]] if last else [])]
    if first and last:
        return [[f"{column} = {_said_day(first)}"]] if first == last else [[f"{column} >= {_said_day(first)}", f"{column} <= {_said_day(last)}"]]
    if first:
        return [[f"{column} > {_said_day(first - timedelta(days=1))}" if s.said and s.said[0] < first else f"{column} >= {_said_day(first)}"]]
    return [[f"{column} < {_said_day(last + timedelta(days=1))}" if last and s.said and s.said[0] > last else f"{column} <= {_said_day(last)}"]]


def _said_day(day: date | None) -> str:
    return f"{day:%d-%m-%Y}" if day else ""


def _joined(spans: Sequence[Span]) -> list[Span]:
    """Stretches of days on one column: what they have in common, or, when they have nothing in common ("March and May"), each of them."""
    if len(spans) < 2:
        return list(spans)
    if any(s.outside for s in spans):                      # "in the year, except March": what is left of the year without March
        left = _joined([s for s in spans if not s.outside]) or [replace(spans[0], first=None, last=None, outside=False)]
        for gone in (s for s in spans if s.outside):
            left = [piece for s in left for piece in _less(s, gone)]
        return left
    first, last = max((s.first for s in spans if s.first), default=None), min((s.last for s in spans if s.last), default=None)
    if first is None or last is None or first <= last:
        return [replace(spans[0], first=first, last=last, said=tuple(d for s in spans for d in s.said if d in (first, last) or first and d == first - timedelta(days=1) or last and d == last + timedelta(days=1)))] if first is None or last is None else [
            replace(spans[0], first=first, last=last)]
    return list(spans)


def _less(span: Span, gone: Span) -> list[Span]:
    """A stretch of days without another one: what lies before it and what lies after it."""
    out = []
    if gone.first is not None and (span.first is None or span.first < gone.first):
        out.append(replace(span, last=min(d for d in (span.last, gone.first - timedelta(days=1)) if d), said=()))
    if gone.last is not None and (span.last is None or span.last > gone.last):
        out.append(replace(span, first=max(d for d in (span.first, gone.last + timedelta(days=1)) if d), said=()))
    return out


def put(sheet: Any, frames: Sequence[Frame], found: Sequence[Use], ends: Any) -> list[str]:
    """The days as a condition on the rows; returns what the reply has to say about how they were read."""
    ways, out = _parts(sheet.only), []
    for column in dict.fromkeys(u.column for u in found if u.how == "rows"):
        f = next((f for f in frames if f.name in sheet.tables and column in f.kinds), frames[0])
        mine = [u for u in found if u.how == "rows" and u.column == column]
        spans, held = _joined([u.span for u in mine]), stretches(f, column, ends)
        if any(not any(s.holds(a, b) for s in spans) for a, b in held):
            ways = [[*way, *test] for way in ways for s in spans for test in _test(column, s, f, ends)]
        inside = sum(any(s.holds(a, b) for s in spans) for a, b in held)
        said = " and ".join(f"“{u.span.words}”" for u in mine)
        if (inside < len(held)) and any(u.span.kind != "limit" or not u.sure for u in mine):
            out.append(f"{said}: I went by “{column}” of {f.source}; {inside} of its {len(held)} rows {'are left' if any(u.span.outside for u in mine) else 'fall in it'}.")
        if 0 < (lacking := sum(a is None for a, _ in held)) and inside:
            out.append(f"{lacking} row{'s' * (lacking != 1)} of {f.source} {'have' if lacking != 1 else 'has'} no date under “{column}”, so nobody can say whether {said} holds. {'They are' if lacking != 1 else 'It is'} not in the table.")
    sheet.only = " or ".join(dict.fromkeys(" and ".join(way) for way in ways if way))
    for u in found:
        of = next((f for f in frames if f.name in sheet.tables and u.column in f.kinds), None)
        if u.how == "working" and of is not None and any(a is not None and not u.span.holds(a, b) for a, b in stretches(of, u.column, ends)):
            out.append(f"“{u.span.words}”: I took it as the time the paper is made for, not as a limit on the rows. If you want only the rows whose {u.column} falls in it, tell me.")
    return out


def into(sheet: Any, plan: Any, frames: Sequence[Frame], ends: Any) -> None:
    """The days of the request as a condition of a sheet, in the place of what the model made of them."""
    if not plan.days or not sheet.tables:
        return
    found = uses(sheet, frames, plan.days, ends, len(plan.sheets) < 2)
    take_out(sheet, frames, found, ends)
    plan.remarks += [line for line in put(sheet, frames, found, ends) if line not in plan.remarks]


def limits(sheet: Any, frames: Sequence[Frame], said: Sequence[str], ends: Any) -> bool:
    """Whether the request picks rows of a sheet by their day."""
    return bool(sheet.tables) and any(u.how == "rows" for u in uses(sheet, frames, said, ends))


def answered(plan: Any, words: str, frames: Sequence[Frame], ends: Any) -> bool:
    """Whether some words of the request say nothing but days, and the plan has taken them in."""
    mine = {w for s in plan.sheets if s.tables for u in uses(s, frames, plan.days, ends, len(plan.sheets) < 2) if u.how != "open" for w in wording.split(plain(u.span.words))}
    return bool(mine) and set(wording.split(plain(words))) <= mine


def kept(made: Any, plan: Any, ends: Any, frames: Sequence[Frame] = ()) -> list[str]:
    """The conditions about days that a finished table does not keep, each named in the user's words. The rows are compared with them once more."""
    sheet, f = made.sheet, made.main
    every = [*made.frames, *(x for x in frames if x.name in sheet.tables and not any(x is y for y in made.frames))]
    if made.table is None or not every or not plan.days:
        return []
    out: list[str] = []
    found = uses(sheet, every, plan.days, ends, len(plan.sheets) < 2)
    for u in found:
        if u.how == "open":
            out.append(f"the condition “{u.span.words}” was not applied to “{sheet.name}”: {u.why}")
    f = f or next((x for x in every if len(made.table) == 0), None)
    for column in dict.fromkeys(u.column for u in found if u.how == "rows"):
        mine = [u.span for u in found if u.how == "rows" and u.column == column]
        spans, said = _joined(mine), " and ".join(f"“{s.words}”" for s in mine)
        home = f if f is not None and column in f.kinds else None
        if home is None or len(made.table) and not made.rows.of:
            shown = next((c.name for c in sheet.columns if c.how == "copy" and c.source == column and c.name in made.table), "")
            if len(made.table) and not shown:
                out.append(f"the condition {said} could not be checked in “{sheet.name}”: the table does not show which rows of your file stand in it")
                continue
            late = [v for v in made.table[shown] if not any(s.holds(*([None if v is None or v != v else pd.Timestamp(v).date()] * 2)) for s in spans)] if shown else []
            if late:
                out.append(f"the condition {said} was not applied to “{sheet.name}”: {len(late)} of its {len(made.table)} rows do not meet it under “{column}”")
            continue
        held = stretches(home, column, ends)
        meets = {n for n, (a, b) in enumerate(held) if any(s.holds(a, b) for s in spans)}
        taken = {n for of in made.rows.of for n in of} | set(made.rows.taken) if len(made.table) else set()
        if wrong := sorted(taken - meets):
            rows = ", ".join(str(int(home.df["_row"].iloc[n])) for n in wrong[:6]) if "_row" in home.df else ""
            out.append(f"the condition {said} was not applied to “{sheet.name}”: {len(wrong)} of its {len(taken)} rows do not meet it under “{column}”" + (f" (row {rows}{' …' if len(wrong) > 6 else ''} of {home.source})" if rows else ""))
        only_days = all(any(p in test for s in spans for test in _test(column, s, home, ends)) for way in _parts(sheet.only) for p in way)
        if only_days and not sheet.first and not wrong and meets - taken and len({u.column for u in found if u.how == "rows"}) == 1:
            out.append(f"the condition {said}: {len(meets - taken)} rows of {home.source} meet it and are not in “{sheet.name}”")
    return out


def outside(frames: Iterable[Frame], request: str, ends: Any, periods: bool = False) -> list[str]:
    """For work that looks at whole files: the stretches of days a request limits it to although the files hold other rows.
    ``periods``: the work is done for a period anyway (a reconciliation for March), so that naming one is no limit on the rows."""
    out = []
    held = [f for f in frames if not f.hidden]
    for s in read(request, ends):
        if s.kind == "day" or periods and s.kind != "limit":
            continue
        for f in held:
            column, _ = column_for(s, f, ends)
            if column and any(a is not None and not s.holds(a, b) for a, b in stretches(f, column, ends)):
                out.append(f"the condition “{s.words}” was not applied: this looks at every row of {f.source}, also those whose “{column}” lies outside it")
                break
    return list(dict.fromkeys(out))
