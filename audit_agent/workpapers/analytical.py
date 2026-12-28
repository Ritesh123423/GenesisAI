"""Analytical review: every line of the balance sheet and the profit and loss account against last year, in amount and in per cent,
with a flag on each change above a limit the user can set. All arithmetic, no model."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Sequence

from .procedures import Procedure, _money, _traced
from .readers import Inputs, Statement

KINDS = {"balance_sheet": "Balance sheet", "profit_and_loss": "Profit and loss account"}
COLUMNS = ["Line", "Previous year", "Current year", "Change", "Change %", "Flag"]
# Lines that are not money: earnings per share, the number of shares, face value. The rupee limit says nothing about them.
_NOT_RUPEES = re.compile(r"\bper\s+(?:equity\s+)?share\b|\beps\b|\b(?:number|no\.?)\s+of\s+(?:equity\s+)?shares\b|\bface\s+value\b|\bnominal\s+value\s+per\b|%|\bper\s*cent", re.I)


@dataclass
class Limits:
    """What counts as a large change: above both the per cent and the amount in rupees, or above one of them when ``either``."""
    percent: float = 10.0
    amount: float = 100000.0
    either: bool = False
    stated: bool = False     # the user gave at least one of the two

    def exceeded(self, change: float, percent: float | None, rupees: bool = True) -> bool:
        """``change`` in rupees; ``percent`` None when there is nothing to compare with; ``rupees`` False for figures such as EPS."""
        by_percent = percent is not None and abs(percent) > self.percent + 1e-9
        by_amount = abs(change) > self.amount + 1e-6
        if not rupees:
            return by_percent
        if percent is None:
            return by_amount
        return by_percent or by_amount if self.either else by_percent and by_amount

    def __str__(self) -> str:
        percent = f"{self.percent:g}%"
        if not self.amount and not self.either:
            return f"more than {percent}"
        return f"more than {percent} {'or' if self.either else 'and'} more than Rs {_rupees(self.amount)}"


def _rupees(value: float) -> str:
    """1,00,000: grouped the Indian way."""
    whole = f"{value:.2f}".removesuffix(".00")
    digits, dot, paise = whole.partition(".")
    head, tail = digits[:-3], digits[-3:]
    head = re.sub(r"(\d)(?=(?:\d\d)+$)", r"\1,", head)
    return (f"{head},{tail}" if head else tail) + dot + paise


def _heading(fs: Statement, period: str) -> str:
    return re.sub(r"\s+", " ", str(fs.headings.get(period, period))).strip()


_UNIT = re.compile(r"(?:^|[\s(\[.₹'])(crores?|crs?|lakhs?|lacs?|millions?|mn|mln|thousands?|'?000'?s?)(?=$|[\s).,\]'])", re.I)
_SIZES = {"cr": 1e7, "la": 1e5, "mi": 1e6, "mn": 1e6, "ml": 1e6, "th": 1e3, "00": 1e3}


def unit_of(fs: Statement, data: Inputs) -> tuple[str, float, str]:
    """(the unit as written, rupees to one, where it was found). It may stand beside the title, over the amount columns, in a heading, or only on another
    statement of the same file. Without it the rupee limit would be held against figures in lakhs and nothing would ever be flagged."""
    def written(one: Statement) -> tuple[str, float] | None:
        first = one.lines[0].row if one.lines else 1
        for row in (data.sheets.get((one.source, one.name)) or [])[:max(first - 1, 0)]:
            for value in row:
                text = str(value or "")
                m = _UNIT.search(text) if len(text) <= 160 else None
                if m and (len(text) <= 25 or re.search(r"\bin\b|\brs\b|₹|\binr\b|\bnpr\b|rupee|amount|figure", text, re.I)):
                    return " ".join(text.split()).strip("() "), _SIZES[m.group(1).casefold().strip("'")[:2]]
        return None
    own = written(fs)
    if own:
        return *own, ""
    if fs.unit:
        return fs.unit.strip("() "), float(fs.scale or 1), ""
    others = {x for one in data.statements if one is not fs and one.source == fs.source for x in [written(one)] if x}
    if len({size for _, size in others}) == 1:
        text, size = sorted(others)[0]
        return text, size, ", as another statement in this file says"
    return "", 1.0, ""


def comparable(data: Inputs) -> list[tuple[Statement, str]]:
    """Every balance sheet and profit and loss account among the inputs, with its kind."""
    from audit_agent.genesis import fs_intel
    return [(fs, kind) for fs in data.statements if (kind := fs_intel.statement_kind(fs)) in KINDS]


def analytical_review(data: Inputs, limits: Limits | None = None, doubtful: Sequence[str] = ()) -> list[Procedure]:
    """One result for each statement; a statement that shows only one year says so instead of being left out in silence."""
    limits = limits or Limits()
    return [_review(fs, kind, limits, doubtful, unit_of(fs, data)) for fs, kind in comparable(data)]


def _review(fs: Statement, kind: str, limits: Limits, doubtful: Sequence[str], unit_found: tuple[str, float, str]) -> Procedure:
    from audit_agent.genesis import fs_intel
    title = f"{KINDS[kind]}, {fs.source} › {fs.name.strip()}"
    if len(fs.periods) < 2:
        return Procedure("analytical", title, fs.name, COLUMNS, [], [], unable={"analytical": f"{fs.source} › {fs.name.strip()} shows only one year"}, agent="Analytical review agent", table=fs)
    now, before = _heading(fs, fs.current), _heading(fs, fs.previous)
    unit, scale, whence = unit_found
    rows: list[list[Any]] = []
    singles: list[list[Any]] = []
    flagged: list[tuple[float, str]] = []
    shown: set[str] = set()
    count = 0
    for line in fs.lines:
        current, previous = line.values.get(fs.current), line.values.get(fs.previous)
        if current is None and previous is None:
            continue
        label = fs_intel.clean_label(line.label)
        if line.section and line.section not in shown and not fs_intel._is_total(line.label):
            shown.add(line.section)
            rows.append([line.section.split(" › ")[-1], None, None, None, None, None])
        a, b = float(current or 0), float(previous or 0)
        change = round(a - b, 4)
        percent = change / abs(b) * 100 if b else None
        rupees = not _NOT_RUPEES.search(f"{line.section or ''} {line.label}")
        large = limits.exceeded(change * scale if rupees else change, percent, rupees)
        said = [] if not large else ["Above the limit"]
        if not b and a:
            said.append("nothing last year")
        elif not a and b:
            said.append("nothing this year")
        elif a * b < 0:
            said.append("changed sign")
        count += 1
        where = [getattr(v, "src", "") for v in (previous, current)]
        rows.append(_traced([label, previous, current, change, None if percent is None else round(percent, 2), "; ".join(said) or None], *where))
        if large:
            by = f"{'up' if change > 0 else 'down'} {_money(abs(change))}" + (f" ({percent:+.1f}%)" if percent is not None else " (nothing last year)")
            singles.append(_traced([f"Change of {limits}", label, a, b, change], *where))
            if not fs_intel._is_total(line.label):
                flagged.append((abs(change) if rupees else 0.0, f"{label}: {_money(b)} to {_money(a)}, {by}."))
    in_words = f" Figures are as the statement gives them, {unit}{whence}." if unit else " The statement does not say its figures are in lakhs or thousands, so they are taken as rupees."
    unable = {}
    lost = [x for x in doubtful if x.startswith(f"{fs.name.split(' (')[0]}:")]
    if lost:
        unable["analytical"] = f"in {fs.source} these lines show one figure where two years are expected, so their change is not worked out: {'; '.join(lost[:5])}"
    elif not count:
        unable["analytical"] = f"no line with figures could be read in {fs.source} › {fs.name.strip()}"
    return Procedure("analytical", f"{title}: {now} against {before}", fs.name, COLUMNS, rows, [text for _, text in sorted(flagged, key=lambda x: -x[0])],
                     {"lines": count, "flagged": len(singles), "unit": unit}, [2, 3, 4, 5], covers=() if unable else ("analytical",), unable=unable, agent="Analytical review agent",
                     exceptions=singles, table=fs, clear=f"None of the {count} lines changed by {limits}.",
                     basis=f"Current year less previous year for each of the {count} lines; per cent on last year's figure. Flagged: a change of {limits}"
                           f"{'' if limits.stated else ' (the usual limits, as none was given)'}; a line with nothing last year is judged on the amount.{in_words}")
