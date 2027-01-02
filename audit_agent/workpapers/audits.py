"""Audit checks that rest on a rule from outside the listing: a statutory life or limit, or the client's own rules sheet.

Each works from what the columns are, not from whose file it is, says which rule it used, and shows every figure it worked out next to
the figure in the client's file. What a check cannot decide goes into ``unable`` with the reason, never into the result.

Standalone like procedures.py: it is copied into the sandbox next to it.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from collections import Counter, defaultdict
from typing import Any, Callable

try:
    from . import asked
    from .procedures import Absent, Procedure, _date, _date_columns, _is_amounts, _is_credit, _is_debit, _label, _money, _name, _row
    from .readers import Inputs, Table, num
except ImportError:  # inside the sandbox
    import asked  # type: ignore[no-redef]
    from procedures import (  # type: ignore[no-redef]
        Absent, Procedure, _date, _date_columns, _is_amounts, _is_credit, _is_debit, _label, _money, _name, _row)
    from readers import Inputs, Table, num  # type: ignore[no-redef]


def _figure(record: dict[str, Any], column: str | None) -> float | None:
    """The number a record holds in a column, or None when it holds none or the listing has no such column."""
    return num(record.get(column)) if column else None


def _find(t: Table, pattern: str, amounts: bool | None = None, without: str = "") -> str | None:
    """The first column whose heading fits, holding amounts (True), no amounts (False) or anything (None)."""
    for c in t.columns:
        if re.search(pattern, c, re.I) and not (without and re.search(without, c, re.I)) and (amounts is None or _is_amounts(t, c) == amounts):
            return c
    return None


def _text(r: dict, c: str | None) -> str:
    return re.sub(r"\s+", " ", str(r.get(c) if c and r.get(c) is not None else "")).strip()


def _pieces(data: Inputs, *mine: str) -> tuple[str, ...]:
    """Which of a check's pieces the request asks for; all of them when it names none."""
    wanted = [k for k in asked.keys(getattr(data, "request", "") or "") if k in mine]
    return tuple(wanted) or mine


def _day(d: dt.date | None) -> str:
    return f"{d:%d-%m-%Y}" if d else "no date"


# ------------------------------------------------------------------------------------------ depreciation

# Useful lives in Part C of Schedule II, Companies Act 2013: (what it is, words, usual life, other lives the same class can have).
SCHEDULE_II = [
    ("servers and networks", r"\bservers?\b|\bnetwork\w*|\brouters?\b|\bfirewall", 6, ()),
    ("computers used by one person (desktops, laptops)", r"\bcomputers?\b|\blaptops?\b|\bdesktops?\b|\bworkstations?\b|\bprinters?\b|\bdata\s+processing", 3, ()),
    ("motor cycles and scooters", r"\bmotor\s*cycles?\b|\bscooters?\b|\btwo[\s-]*wheelers?\b|\bmopeds?\b|\bbikes?\b", 10, ()),
    ("motor cars, vans, lorries and buses", r"\bmotor\s+(?:cars?|vehicles?|bus\w*|lorr\w+)\b|\bvehicles?\b|\bcars?\b|\bvans?\b|\btrucks?\b|\blorr(?:y|ies)\b|\bbus(?:es)?\b|\btempos?\b", 8, (6,)),
    ("furniture and fittings", r"\bfurnitures?\b|\bfixtures?\b|\bfittings?\b|\bchairs?\b|\bdesks?\b|\bcupboards?\b|\balmirahs?\b|\bsofas?\b|\b(?:office|filing|steel|wooden|storage)\s+(?:tables?|cabinets?|racks?)\b", 10, (8,)),
    ("office equipment", r"\boffice\s+equip\w*", 5, ()),
    ("electrical installations and equipment", r"\belectrical\s+(?:installations?|equipments?|fittings?)", 10, ()),
    ("laboratory equipment", r"\blab(?:oratory)?\s+equip\w*", 10, (5,)),
    ("temporary structures", r"\btemporary\s+(?:structures?|erections?|sheds?)", 3, ()),
    ("fences, wells and tube wells", r"\bfenc(?:e|es|ing)\b|\btube\s*wells?\b|\bwells?\b", 5, ()),
    ("factory buildings", r"\bfactory\s+build\w*", 30, ()),
    ("buildings", r"\bbuild(?:ing|ings)\b|\boffice\s+premises\b", 60, (30, 5, 3)),
    ("roads", r"\broads?\b", 10, (5, 3)),
    ("plant and machinery", r"\bplant\b|\bmachiner(?:y|ies)\b|\bmachines?\b", 15, (8, 9, 10, 12, 13, 18, 20, 22, 25, 30, 40)),
]
_NO_DEPRECIATION = re.compile(r"\b(?:freehold\s+)?land\b(?!\s*(?:and|&)\s*build)|\bcapital\s+work|\bcwip\b", re.I)
_WDV = re.compile(r"\bwdv\b|written\s+down\s+value\s+method|\b(?:diminishing|reducing|declining)\s+balance", re.I)
_SLM = re.compile(r"\bslm\b|straight\s*[- ]?line", re.I)


def statutory_life(kind: str, description: str) -> tuple[str, int, tuple[int, ...]] | None:
    """The Schedule II class of an asset. What the item is ("server") decides over its heading ("Computers") only within computers."""
    for text in (f"{kind} {description}" if re.search(r"computer|data\s+processing|\bit\b", kind, re.I) else kind, description):
        for name, words, life, others in SCHEDULE_II:
            if re.search(words, text or "", re.I):
                return name, life, others
    return None


def _add_years(d: dt.date, years: float) -> dt.date:
    whole = int(years)
    try:
        moved = d.replace(year=d.year + whole)
    except ValueError:
        moved = d.replace(year=d.year + whole, day=28)
    return moved + dt.timedelta(days=round((years - whole) * 365))


def depreciation_review(t: Table, data: Inputs) -> Procedure | None:
    """The year's depreciation of every asset worked out again from its cost, date, residual value and useful life."""
    charge = [c for c in t.columns if re.search(r"\bdep(?:reciation|recn|rn|n|r)?\b\.?", c, re.I) and _is_amounts(t, c)
              and not re.search(r"accum|acc\.|up\s*to|upto|opening|closing|rate|%|method|as\s+(?:at|on)|w\.?d\.?v|net\b", c, re.I)]
    cost = _find(t, r"\bcost\b|gross\s+(?:block|value|carrying)|original\s+value|purchase\s+(?:value|price)|capitali[sz]ed\s+(?:value|amount)", True,
                 r"dep|accum|wdv|net\b|addition|deletion")
    when = next((c for p in (r"put\s+to\s+use|put\s*to\s*use|ready\s+for\s+use", r"capitali[sz]", r"install|commission", r"purchase|acqui|addition|invoice", r"date")
                 for c in _date_columns(t) if re.search(p, c, re.I) and not re.search(r"sold|sale|dispos|delet|scrap|end|expir", c, re.I)), None)
    if not charge or not cost or not when:
        return None
    dep = next((c for c in charge if re.search(r"year|period|current|charge|\d{4}", c, re.I)), charge[0])
    heading = " ".join([*t.titles, *t.columns])
    end = data.end_for(t)
    if end is None:
        m = re.search(r"\b(20\d{2})\s*[-/–]\s*(\d{2}|\d{4})\b", f"{dep} {heading}")
        end = dt.date(int(m.group(1)) + 1, 3, 31) if m else None
    title = f"Depreciation worked out again: {_name(t)}"
    if end is None:
        return Procedure("depreciation", title, t.name, ["Particulars", "Amount"], [], [], unable={"depreciation": "the register does not say which year it is for"})
    start = _add_years(end, -1) + dt.timedelta(days=1)
    in_year = (end - start).days + 1
    request = getattr(data, "request", "") or ""
    wdv = bool(_WDV.search(request)) if _WDV.search(request) or _SLM.search(request) else bool(_WDV.search(heading)) and not _SLM.search(heading)
    life_c = _find(t, r"\blife\b", True, r"remaining|balance|expired|used")
    residual_c = _find(t, r"residual|salvage|scrap", True)
    kind_c = _find(t, r"class|categor|group|\bblock\b|type|head\b", False)
    rate_c = _find(t, r"\brate\b|dep\w*\s*%|%\s*dep", True, r"residual")
    opening_c = _find(t, r"(?:opening|beginning|as\s+(?:at|on)\s+0?1).*(?:wdv|net|carrying|written)|(?:wdv|net\s+block|written\s+down|carrying).*(?:opening|0?1[./-]0?4)", True)
    sold_c = next((c for c in _date_columns(t) if re.search(r"sold|sale|dispos|delet|scrap|discard", c, re.I)), None)

    # A residual value is kept as an amount, as 5 (per cent) or as 0.05: its largest figure tells which.
    biggest = max((num(r[residual_c]) or 0 for r in t.records), default=0) if residual_c else 0

    def residual_of(r: dict) -> float | None:
        v, gross = (num(r[residual_c]) if residual_c else None), num(r[cost]) or 0
        if v is None or not biggest and residual_c and "%" not in residual_c:
            return None
        return v if biggest <= 1 else v / 100 if biggest <= 100 else v / gross if gross else None
    held = [round(x, 4) for r in t.records if (x := residual_of(r)) is not None]
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|per\s*cent)\s*(?:as\s+)?(?:residual|salvage|scrap)|(?:residual|salvage|scrap)\w*(?:\s+value)?\s*(?:of|is|at|@|:)?\s*(\d+(?:\.\d+)?)\s*%", request, re.I)
    residual = float(m.group(1) or m.group(2)) / 100 if m else min(0.05, Counter(held).most_common(1)[0][0]) if held else 0.05

    rupees = all(float(num(r[dep]) or 0).is_integer() for r in t.records)   # a register kept in whole rupees is answered in whole rupees
    rows, findings, skipped, untested, special = [], [], [], [], []
    total_shown = total_right = 0.0
    for r in t.records:
        gross, shown, used = num(r[cost]), num(r[dep]) or 0.0, _date(r[when])
        name = _label(t, {**r, kind_c: None}) if kind_c else _label(t, r)
        kind = _text(r, kind_c)
        about = " ".join(_text(r, c) for c in t.columns if t.kinds.get(c) == "text" and c != kind_c and _date(r[c]) is None)
        if not gross:
            continue
        if _NO_DEPRECIATION.search(kind or about):
            if shown:
                findings.append(f"{name}: depreciation of {_money(shown)} is charged, but land and work in progress are not depreciated.")
                rows.append(_row([name, _day(used), gross, None, None, 0, shown, 0.0, shown], t, r))
                total_shown += shown
            continue
        if used is None:
            skipped.append(f"{name} (no date put to use)")
            continue
        stated_life = _figure(r, life_c)
        own_life = stated_life / (12 if re.search(r"month", str(life_c), re.I) else 1) if stated_life else None
        law = statutory_life(kind, about)
        life, life_note = own_life, ""
        if law:
            name_law, usual, others = law
            if own_life is None:
                life = usual
            elif own_life != usual and own_life not in others:
                life, life_note = usual, f"the register uses {own_life:g} years, Schedule II gives {usual} years for {name_law}"
            elif own_life != usual:
                special.append(f"{name} ({own_life:g} years)")
        elif own_life:
            untested.append(name)
        stated = num(r[rate_c]) if rate_c else None
        stated = (stated / 100 if stated > 1 else stated) if stated else None
        if not life and stated and 0 < stated < 1:   # no class and no life, but the register's own rate: the life that rate stands for
            life = round(math.log(max(residual, 0.0001)) / math.log(1 - stated) if wdv else (1 - residual) / stated, 1)
            untested.append(name)
        if not life:
            skipped.append(f"{name} (no useful life or rate given and its class is not in Schedule II)")
            continue
        left = _date(r[sold_c]) if sold_c else None
        expires = _add_years(used, life) - dt.timedelta(days=1)
        rate_note, spent = "", False
        first, last = max(start, used), min(x for x in (end, left, None if wdv else expires) if x)
        days = max(0, (last - first).days + 1)
        if wdv:
            rate = stated
            fitting = 1 - max(residual, 0.0001) ** (1 / life)   # Schedule II: the rate that brings the cost down to its residual value over the life
            if rate and abs(rate - fitting) > 0.003:
                rate_note = f"the rate of {rate:.2%} does not fit a useful life of {life:g} years, which needs {fitting:.2%}"
            rate = fitting if rate is None or rate_note else rate
            book = num(r[opening_c]) if opening_c and num(r[opening_c]) else None
            if book is None:
                book, first_end = gross, dt.date(used.year + (used.month > end.month), end.month, end.day)
                if used < start:
                    book -= gross * rate * ((first_end - used).days + 1) / 365
                    book *= (1 - rate) ** max(0, end.year - first_end.year - 1)
            year_charge, right = book * rate, book * rate * days / in_year
            spent = book <= gross * residual + 1
            right = max(0.0, min(right, book - gross * residual))
        else:
            year_charge = gross * (1 - residual) / life
            right = year_charge * days / in_year
        by_month = year_charge * min(12, max(0, (last.year - first.year) * 12 + last.month - first.month + 1)) / 12 if days else 0.0
        slack = max(2.0, 0.001 * right)
        own_residual = residual_of(r)
        if used < dt.date(2014, 4, 1) and not wdv and abs(shown - right) > slack:
            skipped.append(f"{name} (in use before 1 April 2014: needs its carrying amount on that date)")
            continue
        total_shown += shown
        if min(abs(shown - right), abs(shown - by_month)) <= slack:
            total_right += shown
            rows.append(_row([name, _day(used), gross, life, f"{residual:.0%}", days, shown, right, 0.0], t, r))
            continue
        right = float(round(right)) if rupees else right
        total_right += right
        rows.append(_row([name, _day(used), gross, life, f"{residual:.0%}", days, shown, right, shown - right], t, r))
        why = []
        if life_note:
            why.append(life_note)
        if rate_note:
            why.append(rate_note)
        if spent and book is not None:
            why.append(f"its written down value of {_money(book)} is not above its residual value of {_money(gross * residual)}, so nothing more is due")
        elif days == 0 and used <= end:
            why.append(f"its useful life of {life:g} years ended on {_day(expires)}, so nothing more is due" if not left or expires <= left else f"it was disposed of on {_day(left)}")
        elif days < in_year and abs(shown - year_charge) <= slack:
            why.append(f"a full year is charged, but it was in use for {days} days of the year (from {_day(first)} to {_day(last)})")
        if own_residual is not None and abs(own_residual - residual) > 0.0015:
            why.append(f"the register uses a residual value of {own_residual:.0%}, not {residual:.0%}")
        findings.append(f"{name}: depreciation shown {_money(shown)}, should be {_money(right)} ({'over' if shown > right else 'under'}charged by {_money(abs(shown - right))}): "
                        + ("; ".join(why) if why else (f"{rate:.2%} of the written down value of {_money(book or 0.0)} for {days} days" if wdv else
                                                 f"cost {_money(gross)}, {residual:.0%} residual, {life:g} years, {days} days") + ": this does not give the figure shown") + ".")
    if not rows:
        return Procedure("depreciation", title, t.name, ["Particulars", "Amount"], [], [], unable={"depreciation": "no asset has a cost, a date and a useful life that can be read"})
    wrong = sum(1 for row in rows if row[-1])
    rows.append(_row(["Total", None, sum(r[2] for r in rows), None, None, None, total_shown, total_right, total_shown - total_right], t))
    if wrong:
        findings.append(f"In total {_money(total_shown)} is charged and {_money(total_right)} is right: {'over' if total_shown > total_right else 'under'}charged by "
                        f"{_money(abs(total_shown - total_right))} ({wrong} of {len(rows) - 1} assets).")
    if special:
        findings.append("Lives that Schedule II allows only for particular kinds of asset, taken as given; see that the asset is of that kind: " + "; ".join(special[:8]) + ".")
    if untested:
        findings.append("Lives or rates taken from the register because the class is not in Schedule II: " + "; ".join(untested[:8]) + ".")
    done = Procedure("depreciation", title, t.name,
                     ["Asset", "Put to use", "Cost", "Life (years)", "Residual %", "Days in use", "Depreciation shown", "Worked out", "Difference"], rows, findings,
                     {"shown": total_shown, "worked_out": total_right}, [3, 7, 8, 9],
                     basis=f"{'Written down value' if wdv else 'Straight line'} method, {residual:.0%} residual value, year {_day(start)} to {_day(end)}, charged by days in use. "
                           "Useful lives: Schedule II (Part C), Companies Act 2013; another life needs technical support and disclosure.",
                     clear=f"The depreciation is right on all {len(rows) - 1} assets.")
    if skipped:
        done.unable = {"depreciation": f"{len(skipped)} asset(s) could not be worked out: " + "; ".join(skipped[:6])}
    else:
        done.covers = ("depreciation",)
    return done


# ------------------------------------------------------------------------------------------ payroll

_EMPLOYER = r"employer|\ber\b|company|contribution\s+of|admin|edli|\beps\b|uan|\bno\b|number|\bwages?\b|account"


def _rule_lines(data: Inputs, t: Table) -> list[tuple[str, str]]:
    """Every line of words in the client's files, with where it stands: a rules sheet, or notes above and below the register."""
    out = []
    first, last = t.header_rows[0], max((r["_row"] for r in t.records), default=0)
    for (source, sheet), grid in data.sheets.items():
        same = source == t.source and sheet == t.name
        for n, row in enumerate(grid, 1):
            if same and first <= n <= last:
                continue
            words = " ".join(str(v).strip() for v in row if v not in (None, ""))
            if len(words) > 8:
                out.append((words, f"{sheet} row {n}"))
    return out


def _rule(lines: list[tuple[str, str]], subject: str) -> tuple[str, str] | None:
    return next(((x, w) for x, w in lines if re.search(subject, x, re.I) and re.search(r"\d", x) and re.search(r"%|per\s*cent|rs\.?|₹|inr|\d{3}", x, re.I)), None)


def _numbers_in(text: str) -> tuple[list[float], list[float]]:
    """(percentages, amounts) in a line of words."""
    percent = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*(?:%|per\s*cent)", text, re.I)]
    amounts = [float(x.replace(",", "")) for x in re.findall(r"(?<![\d.])(\d[\d,]*(?:\.\d+)?)(?!\s*(?:%|per\s*cent)|[\d,.]*\d)", text, re.I)]
    return percent, [a for a in amounts if a >= 100]


_DEDUCTED = re.compile(r"\be?pf\b|provident|\besi[cs]?\b|state\s+insurance|prof(?:ession(?:al)?|\.)?\s*\.?\s*tax|^\W*p\.?\s?t\.?\W*$|\bptax\b|\btds\b|income\s*tax|\blwf\b|welfare|"
                       r"\bloan|\badvance|recover|deduct|canteen|\bfine\b|penalt|\blic\b|\bvpf\b|\binsurance\b", re.I)
_ADDED = re.compile(r"reimburs|arrear|\badd\b", re.I)


def _net_pay_columns(t: Table, gross: str, net: str) -> tuple[list[str], list[str]]:
    """(columns added to, columns taken from gross pay) that give the net pay shown for most employees; nothing when none do."""
    amounts = [c for c in t.columns if t.kinds.get(c) == "number" and c not in (gross, net)
               and not re.search(r"days?\b|employer|\ber\b|ctc|rate|%|wages?\b|cost\s+to", c, re.I)]
    total = [c for c in amounts if re.search(r"total.*deduct|deduct.*total|^\W*deductions?\W*$", c, re.I)]
    named = [c for c in amounts if _DEDUCTED.search(c) and c not in total]
    order = t.columns
    between = [c for c in amounts if c not in total and order.index(gross) < order.index(c) < order.index(net)]
    extra = [c for c in amounts if _ADDED.search(c)]
    best: tuple[list[str], list[str]] = ([], [])
    most = 0
    for taken in (named, [c for c in between if c not in extra], total[:1]):
        for added in ([], extra):
            minus = [c for c in taken if c not in added]
            if not minus:
                continue
            agree = sum(abs((num(r[gross]) or 0) + sum(num(r[c]) or 0 for c in added) - sum(num(r[c]) or 0 for c in minus) - (num(r[net]) or 0)) <= 1.0
                        for r in t.records)
            if agree > most:
                best, most = (list(added), minus), agree
    return best if most >= 0.5 * len(t.records) else ([], [])


def payroll_review(t: Table, data: Inputs) -> Procedure | None:
    """PF, ESI, professional tax and net pay of every employee worked out again by the client's rules, or by the law's when there are none."""
    basic = _find(t, r"\bbasic\b", True)
    gross = _find(t, r"\bgross\b", True, r"deduct") or _find(t, r"total\s+(?:earnings?|salary|wages?)", True)
    net = _find(t, r"\bnet\b|take\s*-?\s*home|in\s*-?\s*hand", True)
    pf = _find(t, r"\be?pf\b|provident", True, _EMPLOYER)
    esi = _find(t, r"\besi[cs]?\b|state\s+insurance", True, _EMPLOYER)
    tax = _find(t, r"prof(?:ession(?:al)?|\.)?\s*\.?\s*tax|^\W*p\.?\s?t\.?\W*$|\bptax\b", True)
    if sum(bool(x) for x in (pf, esi, net)) < 2 or not (basic or gross):
        return None
    lines = _rule_lines(data, t)
    basis: list[str] = []
    covers: list[str] = []
    unable: dict[str, str] = {}
    # provident fund
    pf_base = _find(t, r"\bpf\s+wages?\b|provident\s+fund\s+wages?", True) or basic
    da = _find(t, r"^\W*d\.?a\.?\W*$|dearness", True)
    pf_rate, pf_open = 12.0, True
    pf_ceiling: float | None = 15000.0
    pf_max: float | None = None
    rule = _rule(lines, r"\be?pf\b|provident\s+fund")
    own = re.search(r"\b(?:e?pf|provident\s+fund)\b[^.;\n]{0,40}?\d+(?:\.\d+)?\s*(?:%|per\s*cent)[^.;\n]*", getattr(data, "request", "") or "", re.I)
    if own:                                              # the rate the user names goes before every other rule
        rule = (own.group().strip(), "your message")
    if rule:
        percent, amounts = _numbers_in(rule[0])
        pf_rate = percent[0] if percent else pf_rate
        high, low = [a for a in amounts if a >= 5000], [a for a in amounts if a < 5000]
        pf_ceiling, pf_max, pf_open = (high[0] if high else None), (low[0] if low else None), False
        with_da = bool(re.search(r"\bd\.?a\b|dearness", rule[0], re.I))
        basis.append(f"PF: “{rule[0][:160]}” ({rule[1]})")
    else:
        with_da = bool(da)
        basis.append("PF: 12% of basic wages, which an employer may limit to Rs 15,000 of wages (EPF scheme); no PF rule was found in the files")

    def pf_of(r: dict) -> list[float]:
        wage = (num(r[pf_base]) or 0) + ((num(r[da]) or 0) if da and with_da and pf_base == basic else 0)
        capped = min(wage, pf_ceiling) if pf_ceiling else wage
        value = capped * pf_rate / 100
        value = min(value, pf_max) if pf_max else value
        return [value, wage * pf_rate / 100] if pf_open else [value]
    # where the law leaves two ways open, the way most of the register follows is the one the others are held against
    ways = [0, 0]
    for r in t.records if pf and pf_open else ():
        both = pf_of(r)
        if abs(both[0] - both[1]) > 1.0:
            for n, x in enumerate(both):
                ways[n] += abs(x - (_figure(r, pf) or 0.0)) <= 1.0
    usual = int(ways[1] > ways[0])
    if usual:
        basis[-1] = basis[-1].replace("; no PF rule was found", f"; {ways[1]} employees are on their full basic wage, so the others are held to that; no PF rule was found")
    # employees' state insurance
    esi_rate, esi_limit, esi_up = 0.75, 21000.0, True
    rule = _rule(lines, r"\besi[cs]?\b|state\s+insurance")
    if rule:
        percent, amounts = _numbers_in(rule[0])
        esi_rate = min(percent) if percent else esi_rate   # "0.75% employee, 3.25% employer": the employee's share is the smaller
        esi_limit = next((a for a in amounts if a >= 5000), esi_limit)
        esi_up = not re.search(r"nearest|exact|without\s+round", rule[0], re.I)
        basis.append(f"ESI: “{rule[0][:160]}” ({rule[1]})")
    else:
        basis.append("ESI: 0.75% of gross wages up to Rs 21,000 a month, rounded up to the next rupee (ESI rules); no ESI rule was found in the files")

    def esi_of(r: dict) -> float:
        wage = num(r[gross]) or 0
        value = round(wage * esi_rate / 100, 6) if wage <= esi_limit else 0.0
        return float(math.ceil(value)) if esi_up else value
    # professional tax: only a flat amount can be tested, the slabs differ from state to state
    flat = None
    rule = _rule(lines, r"prof(?:ession(?:al)?|\.)?\s+tax|\bptax\b")
    if rule:
        _, amounts = _numbers_in(rule[0])
        if len(amounts) == 1 and re.search(r"every|each|all\b|per\s+(?:employee|month|head)|flat", rule[0], re.I):
            flat = amounts[0]
            basis.append(f"Professional tax: “{rule[0][:120]}” ({rule[1]})")
    # what is taken off between gross and net
    added, taken = _net_pay_columns(t, gross, net) if gross and net else ([], [])
    if taken:
        basis.append(f"Net pay: {gross}" + "".join(f" + {c}" for c in added) + "".join(f" − {c}" for c in taken))
    wanted = _pieces(data, "pf", "esi", "prof_tax", "net_pay")
    can_pf, can_esi, can_net = bool(pf and pf_base) and "pf" in wanted, bool(esi and gross) and "esi" in wanted, bool(taken) and "net_pay" in wanted
    can_tax = bool(tax and flat) and "prof_tax" in wanted
    for done, piece, why in ((can_pf, "pf", "the register has no wage column to work PF from" if pf else Absent("the register has no PF column with a wage to work it from")),
                             (can_esi, "esi", "the register has no gross pay column to work ESI from" if esi else Absent("the register has no ESI column with gross pay")),
                             (can_net, "net_pay", "net pay is not gross pay less the deductions shown for most employees, so it cannot be tested" if net else Absent("the register has no net pay column")),
                             (can_tax, "prof_tax", ("the slabs depend on the state and no flat rule was found" if tax else Absent("the register has no professional tax column")))):
        if done:
            covers.append(piece)
        elif piece in wanted:
            unable[piece] = why
    rows, findings = [], []
    for r in t.records:
        if not _figure(r, gross or basic):
            continue
        name, wrong, corrected = _label(t, r), [], 0.0
        right_pf = right_esi = right_net = None
        worked: tuple[tuple[bool, str | None, Callable[[], list[Any]], str], ...] = (
            (can_pf, pf, lambda: pf_of(r), "PF"), (can_esi, esi, lambda: [esi_of(r)], "ESI"), (can_tax, tax, lambda: [flat], "Professional tax"))
        for able, column, work_out, word in worked:
            if not able:
                continue
            shown, options = _figure(r, column) or 0.0, work_out()
            right = min(options, key=lambda x: abs(x - shown)) if min(abs(x - shown) for x in options) <= 1.0 else options[usual if word == "PF" else 0]
            if abs(shown - right) > 1.0:
                right = float(round(right)) if word == "PF" else right
                wrong.append(f"{word} shown {_money(shown)}, should be {_money(right)} ({'too much' if shown > right else 'short'} by {_money(abs(shown - right))})")
                corrected += shown - right
            else:
                right = shown
            if word == "PF":
                right_pf = right
            elif word == "ESI":
                right_esi = right
        if can_net:
            shown = _figure(r, net) or 0.0
            adds_to = (_figure(r, gross) or 0) + sum(num(r[c]) or 0 for c in added) - sum(num(r[c]) or 0 for c in taken)
            right_net = adds_to + corrected
            if abs(shown - adds_to) > 1.0:
                wrong.append(f"net pay shown {_money(shown)}, but gross less the deductions shown is {_money(adds_to)} ({'too much' if shown > adds_to else 'short'} by {_money(abs(shown - adds_to))})")
            if wrong:
                wrong.append(f"correct net pay {_money(right_net)}")
        if wrong:
            findings.append(f"{name}: " + "; ".join(wrong) + ".")
        rows.append(_row([name, _figure(r, pf), right_pf, _figure(r, esi), right_esi, _figure(r, net), right_net,
                          (_figure(r, net) or 0) - right_net if right_net is not None else None], t, r))
    if not rows:
        return None
    return Procedure("payroll", f"Payroll worked out again: {_name(t)}", t.name,
                     ["Employee", "PF shown", "PF correct", "ESI shown", "ESI correct", "Net pay shown", "Net pay correct", "Net pay difference"], rows, findings,
                     {"employees": len(rows)}, [2, 3, 4, 5, 6, 7, 8], covers=tuple(covers), unable=unable, basis=". ".join(b for b in basis if {"PF": "pf", "ESI": "esi", "Professional tax": "prof_tax", "Net pay": "net_pay"}[b.split(":")[0]] in covers) + ".",
                     clear=f"{', '.join({'pf': 'PF', 'esi': 'ESI', 'prof_tax': 'professional tax', 'net_pay': 'net pay'}[k] for k in covers)} "
                           f"{'is' if len(covers) == 1 else 'are'} right for all {len(rows)} employees." if covers else "")


# ------------------------------------------------------------------------------------------ payments

_BILL = re.compile(r"\b(?:bills?|inv(?:oices?)?|against|agst|ag\.?|towards|ref)\b[\s.:#-]*(?:(?:bills?|inv(?:oices?)?|nos?|number|ref)\b[\s.:#-]*)*([\w/-]*\d[\w/-]*)", re.I)
_CASH = re.compile(r"\bcash\b(?!\s*(?:credit|discount|flow|equivalents))|\bpetty\s+cash\b|\bimprest\b", re.I)
_BANK = re.compile(r"\bbank\b|\bcash\s+credit\b|\boverdraft\b|\b(?:cc|od|current)\s+a/?c\b", re.I)
_ACCOUNT = re.compile(r"^\W*(?:(?:a/?c|account|ledger|gl|g/l)(?:\s+(?:a/?c|account|ledger|head))?(?:\s*(?:name|title|description|head))?|account\s+head|head\s+of\s+account)\W*$", re.I)
_PAID_TO = re.compile(r"\b(?:paid|payment|pd|given)\s+(?:made\s+)?to\s+(?:m/?s\.?\s+)?([^,;(]+?)(?=\s*(?:,|;|\(|$|\bfor\b|\btowards\b|\bagainst\b|\bagst\b|\bbeing\b|\bon\s+a/c\b))", re.I)


class _Book:
    """The payments in a listing: a general ledger with its vouchers, a cash or bank book, or a list of payments."""

    def __init__(self, t: Table):
        self.t = t
        self.debit = next((c for c in t.columns if _is_debit(c) and _is_amounts(t, c)), None)
        self.credit = next((c for c in t.columns if _is_credit(c) and _is_amounts(t, c)), None)
        dates = _date_columns(t)
        self.date = next((c for c in dates if re.search(r"payment|paid|posting|vch|voucher|txn|transaction|entry", c, re.I)), dates[0] if dates else None)
        self.voucher = _find(t, r"\b(?:voucher|vch|vr|journal|document|doc|entry|jv|payment)\b.*\b(?:no|number|id)\b|^\W*(?:voucher|vch)\W*$", None, r"date|type")
        self.type = _find(t, r"\b(?:voucher|vch|vr|transaction|txn|entry)\s*type\b|^\W*type\W*$", False)
        self.cheque = _find(t, r"cheque|chq|instrument|utr|\bref(?:erence)?\b", None, r"date|voucher|vch")
        self.account = next((c for c in t.columns if _ACCOUNT.match(c) and len({_text(r, c).casefold() for r in t.records}) >= 2), None)
        self.words = [c for c in t.columns if t.kinds.get(c) == "text" and c not in (self.date, self.voucher, self.type, self.account) and c not in dates]
        self.narration = max(self.words, key=lambda c: (bool(re.search(r"narrat|particular|descr|detail|remark|purpose", c, re.I)), sum(len(_text(r, c)) for r in t.records)), default=None)
        self.party = _find(t, r"\b(?:party|vendor|supplier|payee|paid\s+to|beneficiary|creditor|customer)\b", False, r"code|gstin|pan|no\b") or \
            _find(t, r"^\W*name\W*$", False)
        self.bill = _find(t, r"\b(?:bill|invoice|inv)\b", None, r"date|amount|value|amt|total")
        self.mode = _find(t, r"\bmode\b|payment\s+(?:type|method)|paid\s+(?:by|through|via)", False)
        self.amount = None if self.debit or self.credit else _find(t, r"paid|payment", True, r"date|no\b") or _find(t, r"amount|value|total|net", True, r"tax|gst|rate")
        about = " ".join([*t.titles, t.name, t.source])
        self.cash_book = bool(re.search(r"cash\s*book|petty\s*cash|cash\s+(?:account|register|payments?|expenses?)", about, re.I)) and not self.account
        self.bank_book = bool(re.search(r"\bbank\s*(?:book|statement|account|a/?c)|pass\s*book", about, re.I)) and not self.account and bool(self.debit and self.credit)
        self.payment_list = bool(re.search(r"\bpayments?\b|\bpaid\s+(?:to|vouchers?)|disburse|cheques?\s+issued|\bpayment\s+vouchers?", about, re.I)
                                 or _find(t, r"\b(?:date\s+of\s+payment|payment\s+date|paid\s+on|paid\s+to|payee|amount\s+paid)\b"))
        self.bill_list = bool(re.search(r"purchase|expens|\bbills?\b|invoices?\s+(?:received|register|list)|creditor|payable|vendor", about, re.I))
        # The column of money going out: said by its heading ("Payments", "Withdrawal"), else credits in a book of one's own
        # cash or bank, and debits everywhere else (a bank's statement, a supplier's ledger).
        own_book = self.cash_book or self.bank_book and not re.search(r"statement|pass\s*book", about, re.I)
        self.out = self.amount or (self.debit if re.search(r"withdraw|payment|paid|outflow", str(self.debit), re.I) else self.credit if own_book else self.debit)
        groups: dict[str, list[dict]] = defaultdict(list)
        for r in t.records:
            if self.voucher and _text(r, self.voucher):
                groups[f"{_text(r, self.voucher)}|{_date(r[self.date]) if self.date else ''}"].append(r)
        self.groups = groups
        balanced = [abs(sum((num(r[self.debit]) or 0) - (num(r[self.credit]) or 0) for r in g)) < 0.05 and len(g) > 1 for g in groups.values()] \
            if self.debit and self.credit else []
        self.double_entry = bool(self.account and balanced and sum(balanced) >= 0.8 * len(balanced))

    def payee(self, r: dict) -> str:
        named = _PAID_TO.search(_text(r, self.narration))
        return named.group(1).strip() if named else ""

    def voucher_of(self, r: dict) -> list[dict]:
        return self.groups.get(f"{_text(r, self.voucher)}|{_date(r[self.date]) if self.date else ''}", [r]) if self.voucher else [r]

    def reference(self, r: dict) -> str:
        if self.bill and _text(r, self.bill):
            return re.sub(r"\.0$", "", _text(r, self.bill))
        for c in self.words:
            for m in _BILL.finditer(_text(r, c)):
                if (len(m.group(1)) >= 3 or re.match(r"bill|inv", m.group(), re.I)) and _date(m.group(1)) is None and not re.fullmatch(r"(?:19|20)\d{2}(?:-\d{2,4})?", m.group(1)):
                    return m.group(1).strip("/-")
        return ""

    def paid(self) -> list[dict]:
        """Every payment: {row, amount, party, reference, date, voucher, cheque}."""
        out = []
        for r in self.t.records:
            if self.date and _date(r[self.date]) is None:
                continue
            if self.double_entry:
                amount, name = _figure(r, self.debit) or 0, _text(r, self.account)
                money = [x for x in self.voucher_of(r) if x is not r and (_figure(x, self.credit) or 0) > 0 and (_BANK.search(_text(x, self.account)) or _CASH.search(_text(x, self.account)))]
                if amount <= 0 or not money or _BANK.search(name) or _CASH.search(name):
                    continue
                party = name
            else:
                amount, party = (num(r[self.out]) or 0) if self.out else 0, _text(r, self.party) or self.payee(r)
                if amount <= 0:
                    continue
            out.append({"row": r, "amount": amount, "party": party, "reference": self.reference(r), "date": _date(r[self.date]) if self.date else None,
                        "voucher": _text(r, self.voucher), "cheque": re.sub(r"\.0$", "", _text(r, self.cheque))})
        return out

    def where(self, p: dict) -> str:
        extra = ", ".join(x for x in (p["voucher"], f"cheque/ref {p['cheque']}" if p["cheque"] and p["cheque"] != p["voucher"] else "") if x)
        return f"{_day(p['date'])}" + (f" ({extra})" if extra else f" (row {p['row']['_row']})")


def _same(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def double_payments(t: Table, data: Inputs) -> Procedure | None:
    """The same bill paid more than once, by its reference; and the same amount paid to the same party more than once, whatever the bills are called."""
    book = _Book(t)
    pays = book.double_entry or book.cash_book or book.payment_list or book.bank_book
    if not book.date or not (pays or book.bill and book.party and book.bill_list):
        return None
    paid = book.paid()
    if len(paid) < 3:
        return None
    was, too_much = ("was paid", "Paid too much") if pays else ("is entered", "Entered too much")
    by_bill: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for p in paid:
        if p["reference"]:
            by_bill[(_same(p["party"]), _same(p["reference"]))].append(p)
    billed: dict[tuple[str, str], float] = defaultdict(float)
    returned: set[tuple[str, str]] = set()
    if book.double_entry:
        for r in t.records:
            ref, credit = book.reference(r), _figure(r, book.credit) or 0
            if ref and credit > 0:
                key = (_same(_text(r, book.account)), _same(ref))
                billed[key] += credit
                if any((num(x[book.debit]) or 0) > 0 and _BANK.search(_text(x, book.account)) for x in book.voucher_of(r)):
                    returned.add(key)   # the money came back: a returned cheque or a refund
    rows, findings, extra_paid, told = [], [], 0.0, set()
    for key, group in by_bill.items():
        if len(group) < 2 or key in returned or len({(p["voucher"], p["date"], p["cheque"]) for p in group}) < 2:
            continue
        amounts = Counter(round(p["amount"], 2) for p in group)
        again = [a for a, n in amounts.items() if n > 1]
        total = sum(p["amount"] for p in group)
        over = total - billed[key] if billed.get(key) and total > billed[key] + 1 else sum(a * (amounts[a] - 1) for a in again)
        if not again and not (billed.get(key) and total > billed[key] + 1):
            continue  # parts of one bill
        group.sort(key=lambda p: (p["date"] or dt.date.min, p["row"]["_row"]))
        extra_paid += over
        told |= {p["row"]["_row"] for p in group}
        first = group[0]
        for p in group:
            rows.append(_row([p["reference"], p["party"] or _label(t, p["row"]), _day(p["date"]), p["voucher"], p["cheque"], p["amount"]], t, p["row"]))
        findings.append(f"Bill {first['reference']}" + (f" of {first['party']}" if first["party"] else "") + f" {was} {'twice' if len(group) == 2 else str(len(group)) + ' times'}: "
                        + " and again ".join(f"{_money(p['amount'])} on {book.where(p)}" for p in group) + f". {too_much}: {_money(over)}.")
    seen: dict[tuple[str, float], list[dict]] = defaultdict(list)
    suppliers = {_same(_text(r, book.account)) for r in t.records if book.double_entry and (_figure(r, book.credit) or 0) > 0}      # an account of expenses is no party
    for p in paid:
        if p["party"] and (_same(p["party"]), _same(p["reference"])) not in returned and (not book.double_entry or _same(p["party"]) in suppliers) and not re.search(r"salar|wages|rent|emi|interest|tax|gst|tds|bank|loan|electric", p["party"], re.I):
            seen[(_same(p["party"]), round(p["amount"], 2))].append(p)
    for group in seen.values():
        if len(group) < 2 or len([p for p in group if p["row"]["_row"] not in told]) == 0 or len({(p["voucher"], p["date"], p["cheque"], p["reference"]) for p in group}) < 2:
            continue
        group.sort(key=lambda p: (p["date"] or dt.date.min, p["row"]["_row"]))
        bills = list(dict.fromkeys(p["reference"] or "none" for p in group))
        shown = group if len(group) < 5 else [group[0], group[-1]]
        findings.append(f"Possible: {_money(group[0]['amount'])} {'to' if pays else 'of'} {group[0]['party']} " + (" and again ".join(f"on {book.where(p)}" for p in shown) if shown is group else f"{len(group)} times, from {book.where(shown[0])} to {book.where(shown[1])}")
                        + "; " + ("no bill number is given" if bills == ["none"] else f"the bill numbers are {', '.join(bills[:6])}" + (" …" if len(bills) > 6 else "")) + ", so see the bills.")
        rows += [_row([p["reference"] or "no bill number", p["party"], _day(p["date"]), p["voucher"], p["cheque"], p["amount"]], t, p["row"]) for p in group if p["row"]["_row"] not in told]
    if extra_paid:
        findings.append(f"In total {_money(extra_paid)} {was} more than once.")
    referenced = sum(bool(p["reference"]) for p in paid)
    return Procedure("payments", f"Bills {'paid' if pays else 'entered'} more than once: {_name(t)}", t.name, ["Bill", "Paid to", "Date", "Voucher", "Cheque / reference", "Amount"], rows, findings,
                     {"payments": len(paid), "paid_twice": extra_paid}, [6], covers=("paid_twice",), only_if_asked=True,
                     clear=f"No bill {was} more than once among the {len(paid)} {'payments' if pays else 'bills'}, and no amount stands there twice for the same party.",
                     basis=f"{len(paid)} {'payments' if pays else 'bills'} compared by party and amount, {referenced} of them by bill number too. Part payments of one bill and returned payments are not counted.")


CASH_LIMIT, CARRIER_LIMIT = 10000.0, 35000.0
_CARRIER = re.compile(r"\b(?:lorry|truck|tempo|transporters?|goods\s+carriage|trailer)\b", re.I)


def cash_payments(t: Table, data: Inputs) -> Procedure | None:
    """Section 40A(3): cash paid to one person in one day, taken together, over Rs 10,000 (Rs 35,000 to a goods carrier)."""
    book = _Book(t)
    if not book.date:
        return None
    found: dict[tuple[dt.date, str], list[dict]] = defaultdict(list)
    count = 0
    for r in t.records:
        day = _date(r[book.date])
        if day is None:
            continue
        narration = _text(r, book.narration)
        if book.double_entry:
            amount = (_figure(r, book.credit) or 0) if _CASH.search(_text(r, book.account)) and not _BANK.search(_text(r, book.account)) else 0
            others = [_text(x, book.account) for x in book.voucher_of(r) if x is not r and (_figure(x, book.debit) or 0) > 0]
            if amount <= 0 or others and all(_BANK.search(x) or _CASH.search(x) for x in others):
                continue   # not cash, or cash put into the bank
        elif book.cash_book:
            amount, others = num(r[book.out]) or 0 if book.out else 0, []
        elif book.mode and _CASH.search(_text(r, book.mode)):
            amount, others = num(r[book.out]) or 0 if book.out else 0, []
        else:
            continue
        if amount <= 0 or re.search(r"\b(?:deposited|deposit)\s+(?:in|into|to)\s+bank\b|\bcontra\b|\bclosing\b|\bopening\b", narration, re.I):
            continue
        count += 1
        payee = book.payee(r) or _text(r, book.party) or narration or "; ".join(others)
        found[(day, _same(payee))].append({"row": r, "amount": amount, "payee": payee, "narration": narration, "heads": others, "date": day,
                                           "voucher": _text(r, book.voucher), "cheque": ""})
    if not count:
        return None
    rows, findings, total, at_limit = [], [], 0.0, 0
    for (day, _), group in sorted(found.items(), key=lambda x: x[0]):
        paid = sum(p["amount"] for p in group)
        carrier = any(_CARRIER.search(f"{p['narration']} {' '.join(p['heads'])}") for p in group)
        limit = CARRIER_LIMIT if carrier else CASH_LIMIT
        at_limit += paid == limit
        if paid <= limit:
            continue
        total += paid
        for p in group:
            rows.append(_row([_day(day), p["payee"], p["narration"], p["voucher"], p["amount"], paid], t, [x["row"] for x in group] if len(group) > 1 else p["row"]))
        findings.append(f"{_day(day)}, {group[0]['payee']}: {_money(paid)} in cash" + (f" in {len(group)} payments on one day ("
                        + " + ".join(f"{p['voucher']} {_money(p['amount'])}".strip() for p in group) + ")" if len(group) > 1 else f" ({group[0]['voucher'] or 'row ' + str(group[0]['row']['_row'])})")
                        + (f", above the limit of {_money(limit)} for a goods carrier" if carrier else "") + ".")
    if findings:
        findings.append(f"In total {_money(total)} is open to disallowance under section 40A(3), unless an exception in Rule 6DD applies.")
    clear = f"None of the {count} cash payments is over the limit."
    return Procedure("cash", f"Cash payments over the section 40A(3) limit: {_name(t)}", t.name,
                     ["Date", "Paid to", "Narration", "Voucher", "Amount", "Paid to them that day"], rows, findings, {"cash_payments": count, "disallowable": total}, [5, 6],
                     covers=("cash_limit",), only_if_asked=True, clear=clear,
                     basis=f"{count} cash payments looked at. Section 40A(3), Income-tax Act 1961: more than Rs 10,000 in cash to one person in one day, payments of a day added together"
                           + (f"; {at_limit} of exactly the limit is within it" if at_limit else "") + ".")


# ------------------------------------------------------------------------------------------ GST credit

def gst_credit_review(t: Table, data: Inputs) -> Procedure | None:
    """The input tax credit in a GSTR-2B export or purchase register, the invoices without credit, and the tax against the rate."""
    heads = [(label, c) for label, c in (("IGST", _find(t, r"\bigst\b|integrated\s+tax", True)), ("CGST", _find(t, r"\bcgst\b|central\s+tax", True)),
                                         ("SGST/UTGST", _find(t, r"\bsgst\b|\butgst\b|state(?:/ut)?\s*tax|state/ut", True)), ("Cess", _find(t, r"\bcess\b", True))) if c]
    taxable = _find(t, r"\btaxable\b", True)
    if len([h for h in heads if h[0] != "Cess"]) < 1 or not taxable:
        return None
    wanted = _pieces(data, "credit_available", "credit_blocked", "tax_rate", "invoice_arithmetic")
    rate = _find(t, r"\brate\b", True) or _find(t, r"\bgst\s*%|%\s*gst|tax\s*%", True)
    open_c = _find(t, r"itc\s*avail|avail\w*.*itc|itc\s*eligib|eligib\w*.*(?:itc|credit)|credit\s+avail|\beligib", False, r"reason")
    reason = _find(t, r"reason|remark", None)
    kind = _find(t, r"(?:invoice|document|note|supply)\s*type|^\W*type\W*$", False)
    number = _find(t, r"(?:invoice|inv|bill|document|note)\s*(?:no|num|#)", None)
    name = _find(t, r"trade|legal|supplier\s*name|party|vendor|^\W*name", False)
    gstin = _find(t, r"gstin", False)
    value = _find(t, r"(?:invoice|bill|document|gross|total)\s*(?:value|amount|total)", True, r"taxable")
    reverse = _find(t, r"reverse\s*charge|\brcm\b", False)
    credit = {h: 0.0 for h, _ in heads}
    blocked = {h: 0.0 for h, _ in heads}
    refused, mismatched, both, unmatched_value, rcm, unclear = [], [], [], [], [], []
    seen: dict[tuple[str, str], list[dict]] = defaultdict(list)
    rows = []
    for r in t.records:
        tax = {h: num(r[c]) or 0.0 for h, c in heads}
        base = num(r[taxable])
        if base is None and not any(tax.values()):
            continue
        sign = -1 if kind and re.search(r"credit\s*note|\bcdn\b|\bcr\.?\s*note", _text(r, kind), re.I) and sum(tax.values()) > 0 else 1
        about = f"{_text(r, number) or 'row ' + str(r['_row'])}" + (f" of {_text(r, name)}" if name else "")
        total = sum(tax.values())
        answer = _text(r, open_c).casefold() if open_c else ""
        available = None if not open_c else True if re.match(r"y|avail|eligib|true", answer) else False if re.match(r"n|inelig|block|false", answer) else None
        if open_c and available is None:
            unclear.append(about)
        if available is not None:
            for h in tax:
                (credit if available else blocked)[h] += sign * tax[h]
            if not available:
                refused.append(f"{about}: tax {_money(total)}" + (f"; reason given: {_text(r, reason)}" if reason and _text(r, reason) else ""))
        expected = None
        percent = _figure(r, rate)
        if percent is not None and base is not None:
            percent = percent * 100 if 0 < percent < 1 else percent
            expected = base * percent / 100
            due = total - tax.get("Cess", 0.0)
            if abs(due - expected) > max(1.0, 0.0005 * abs(expected)):
                mismatched.append(f"{about}: tax {_money(due)}, but {percent:g}% of {_money(base)} is {_money(expected)} ({'too much' if due > expected else 'short'} by {_money(abs(due - expected))})")
        if tax.get("IGST") and (tax.get("CGST") or tax.get("SGST/UTGST")):
            both.append(about)
        elif abs(tax.get("CGST", 0) - tax.get("SGST/UTGST", 0)) > 1.0 and len(heads) >= 3:
            both.append(f"{about} (CGST {_money(tax['CGST'])}, SGST {_money(tax['SGST/UTGST'])})")
        billed = _figure(r, value)
        if billed is not None and base is not None and abs(billed - base - total) > max(2.0, 0.001 * abs(base)):
            unmatched_value.append(f"{about}: value {_money(billed)}, taxable value and tax {_money(base + total)}")
        if reverse and re.match(r"y", _text(r, reverse), re.I):
            rcm.append(about)
        if number and _text(r, number):
            seen[(_same(_text(r, gstin) or _text(r, name)), _same(_text(r, number)))].append(r)
        rows.append(_row([about, base, num(r[rate]) if rate else None, *(tax[h] for h, _ in heads), expected, _text(r, open_c) if open_c else None, _text(r, reason) if reason else None], t, r))
    if not rows:
        return None
    findings, answer = [], ""
    if open_c and "credit_available" in wanted:
        answer = f"Input tax credit available: {_money(sum(credit.values()))} (" + ", ".join(f"{h} {_money(v)}" for h, v in credit.items() if v or h != "Cess") + ")."
    if open_c and ("credit_blocked" in wanted or "credit_available" in wanted):
        findings.append(f"{len(refused)} invoice(s) are not eligible, with tax of {_money(sum(blocked.values()))}: " + "; ".join(refused[:40]) + "." if refused else "Every invoice is marked as eligible.")
    if rate and ("tax_rate" in wanted or "invoice_arithmetic" in wanted):
        findings.append(f"{len(mismatched)} invoice(s) where the tax does not match the rate: " + "; ".join(mismatched[:40]) + "." if mismatched
                        else f"The tax matches the rate on all {len(rows)} invoices.")
    for label, items in (("Invoices with an odd split between IGST, CGST and SGST", both), ("Invoice values that are not taxable value plus tax", unmatched_value if "invoice_arithmetic" in wanted else []),
                         ("Invoices under reverse charge: credit only after the tax is paid in cash", rcm), ("Availability of credit not stated", unclear)):
        if items:
            findings.append(f"{label}: " + "; ".join(items[:20]) + ".")
    # One invoice can stand on several rows, one for each rate; the same amount at the same rate again is a second copy.
    twice = [f"{_text(g[0], number)} of {_text(g[0], name)}" if name else _text(g[0], number) for g in seen.values()
             if len(g) > 1 and (not rate or len({(num(x[rate]), num(x[taxable])) for x in g}) < len(g))]
    if twice:
        findings.append("Invoices listed more than once: " + "; ".join(twice[:20]) + ".")
    covers = (("credit_available", "credit_blocked") if open_c else ()) + (("tax_rate",) if rate else ()) + (("invoice_arithmetic",) if rate and value else ())
    unable: dict[str, str] = {} if open_c else {k: Absent("the file does not say on which invoices credit is available") for k in ("credit_available", "credit_blocked")}
    if unclear:
        unable["credit_available"] = f"{len(unclear)} invoice(s) do not say whether credit is available"
        covers = tuple(k for k in covers if k != "credit_available")
    if not rate:
        unable["tax_rate"] = Absent("the file has no rate column")
    if not (rate and value):
        unable["invoice_arithmetic"] = Absent(f"the file has no {'invoice value' if rate else 'rate'} column")
    return Procedure("gst", f"Input tax credit and tax rates: {_name(t)}", t.name,
                     ["Invoice", "Taxable value", "Rate (%)", *(h for h, _ in heads), "Tax at the rate", "Credit available", "Reason"], rows, findings,
                     {"credit": sum(credit.values()), "blocked": sum(blocked.values())}, [2, *range(4, 5 + len(heads))], covers=covers, unable=unable, answer=answer,
                     basis=("Credit is counted as the export marks it; whether the goods or services qualify under section 17(5) is not decided here." if open_c else
                            "Tax compared with the rate times the taxable value, invoice by invoice."))
