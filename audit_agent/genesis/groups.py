"""A split starts from all rows it is about, not from the rows of one of its own groups.

"Split the payments into on time and late, with amount and count" is answered wrongly by a table that takes in only the late ones and then
looks for the ones on time among them: that group comes out with 0. ``from_all`` takes such a condition out of the plan. ``emptied`` looks at
the finished table: a group in which nothing stands although the file has rows for it is no result, and the reply says so. No model is asked.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from audit_agent.genesis import wording
from audit_agent.genesis.evidence import Frame, idkey

_FIGURE = re.compile(r"\s*(?:the )?(?:sum|total|count|number|average|avg|mean|min\w*|max\w*|highest|lowest)\b.*?\s(?:where|when|if|with|whose|for which)\s+(?P<test>.+)", re.I | re.S)
_COUNTS = re.compile(r"\b(?:count|number|no\.?|nos\.?|how many|entries|qty|sankhya|ginti)\b|संख्या|गिनती", re.I)
_NEGATED = re.compile(r"!=|<>|\bnot\b", re.I)
_COUNTED = re.compile(r"\s*(?:the )?(?:count|number)(?: of (?:rows|entries))?\s+(?:where|when|if|with)\b", re.I)      # every row counts once


@dataclass
class Group:
    """One of the groups a table splits its rows into."""
    name: str
    test: str
    rows: set[int]
    columns: set[str]


def _in_full(text: str, sheet: Any) -> str:
    """A test with the rules of the columns of the paper put in the place of their names: "Days Late > 0" is "Paid On - Due Date > 0"."""
    from audit_agent.genesis import planner
    whole = planner._in_full(planner.Column("", "work out", "", text), sheet.columns)
    return " and ".join(re.sub(r"^\s*\(([^()]+)\)(?=\s*[<>=!])", r"\1", p) for p in wording.parts(whole))


def _columns(text: str, sheet: Any, f: Frame) -> set[str]:
    rest, out = _in_full(text, sheet), set()
    for name in sorted(f.kinds, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", rest, re.I):
            out.add(name)
            rest = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", rest, flags=re.I)
    return out


def _labels(rule: str, f: Frame, ends: Any) -> list[Any] | None:
    """What a rule with two answers ("if Paid On > Due Date then 'Late' else 'On time'") says for every row of the file."""
    from audit_agent.genesis import rules
    code, gives = rules.either(rule, dict(f.kinds), f, ends, rule)
    if not code or gives != "text":
        return None
    try:
        return list(eval(code, {"__builtins__": {"abs": abs, "str": str}}, {"df": f.df, "pd": pd, "np": np, "period_end": ends}))  # noqa: S307  # written by either() from the headings of the table
    except Exception:  # a column that is not in the table
        return None


def _rows(test: str, sheet: Any, f: Frame, ends: Any) -> set[int] | None:
    """The rows of the file a test holds for; None when it cannot be told."""
    from audit_agent.genesis import rules
    for text in dict.fromkeys((test, _in_full(test, sheet))):
        if (met := rules.rows_met(text, f, ends, text)) is not None:
            return set(met)
    for c in sheet.columns:                                # "Timing is Late", a column of the paper that puts the rows into classes
        if c.how == "work out" and re.search(rf"(?<!\w){re.escape(c.name)}(?!\w)", test, re.I) and (labels := _labels(c.rule, f, ends)):
            named = {x for x in set(labels) if re.search(rf"(?<!\w){re.escape(str(x))}(?!\w)", test, re.I)}
            if len(named) == 1:
                other = bool(_NEGATED.search(test))
                return {n for n, x in enumerate(labels) if (x in named) != other}
    return None


def classes(sheet: Any, f: Frame, ends: Any) -> list[tuple[Any, list[Any]]]:
    """The columns that name a class with two answers, with the class of every row of the file, in a table whose rows are these classes."""
    each = idkey(sheet.each_row)
    adds = any(c.how == "work out" and re.match(r"\s*(?:the )?(?:sum|total|count|number|average)\b", c.rule, re.I) for c in sheet.columns)
    return [(c, labels) for c in sheet.columns if c.how == "work out" and (adds or idkey(c.name) in each) and (labels := _labels(c.rule, f, ends))]


def of(sheet: Any, f: Frame, ends: Any) -> list[Group]:
    """The groups a sheet splits the rows of the file into, as far as they can be told: the figures with a test of their own, and the classes its rows stand for."""
    out = []
    for c in sheet.columns:
        m = _FIGURE.fullmatch(c.rule) if c.how == "work out" else None
        if m and (met := _rows(m["test"], sheet, f, ends)) is not None:
            out.append(Group(c.name, m["test"], met, _columns(m["test"], sheet, f)))
    for c, labels in classes(sheet, f, ends):
        out += [Group(str(x), c.rule, {n for n, y in enumerate(labels) if y == x}, _columns(c.rule, sheet, f)) for x in dict.fromkeys(labels)]
    return out


def as_figures(sheet: Any, frames: Sequence[Frame], ends: Any) -> None:
    """In a table that adds up, "if Paid On > Due Date then Amount else 0" is the sum of the amounts where that holds, and "then 1 else 0" counts them."""
    from audit_agent.genesis import rules
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or len(sheet.tables) != 1 or not rules.adds_up(sheet, f):
        return
    own = {idkey(c.name) for c in sheet.columns if c.how == "work out"}
    for c in sheet.columns:
        m = rules._IF.fullmatch(c.rule.strip().rstrip(".")) if c.how == "work out" else None
        if m is None or (m["no"] or m["no2"]).strip(" '\"") not in ("0", "0.0", "", "blank", "nil"):
            continue
        test, what = (m["if"] or m["if2"]).strip(), (m["yes"] or m["yes2"]).strip()
        figure = next((k for k, kind in f.kinds.items() if kind == "number" and idkey(k) == idkey(what)), "")
        if any(idkey(x) in own for x in _columns(test, sheet, f)) or rules.rows_met(test, f, ends, test) is None:
            continue                                       # the test is about the sum of the group, not about its entries
        if what == "1" or figure:
            c.rule = f"count where {test}" if what == "1" else f"sum of {figure} where {test}"


def _own_wish(part: str, plan: Any, sheet: Any, frames: Sequence[Frame], ends: Any) -> bool:
    """Conditions the program itself has read from the message: its days, and what is taken out."""
    from audit_agent.genesis import removal, when
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None:
        return False
    days = {p for u in when.uses(sheet, frames, plan.days, ends, len(plan.sheets) < 2) if u.how == "rows" for way in when._test(u.column, u.span, f, ends) for p in way}
    out = {x for entry in plan.removed.values() for line in removal._lines(entry, f) for t in line for x in t.opposite(f)}
    return part in days | out


def shut_out(sheet: Any, plan: Any, frames: Sequence[Frame], ends: Any) -> list[tuple[str, Group]]:
    """(a part of the condition of a sheet, a group of the same sheet it leaves no row for, although the file has some). Only a part about the
    columns the split itself goes by is meant: "only cash payments, split into late and on time" may well have none that is late."""
    from audit_agent.genesis import when
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or not sheet.only:
        return []
    split = of(sheet, f, ends)
    ways = when._parts(sheet.only)
    out = []
    for part in dict.fromkeys(ways[0]) if len(ways) == 1 else [sheet.only]:
        met, about = _rows(part, sheet, f, ends), _columns(part, sheet, f)
        if met is None or _own_wish(part, plan, sheet, frames, ends):
            continue
        out += [(part, g) for g in split if g.columns & about and g.rows and not g.rows & met]
        for column in _grouped_by(sheet, f):               # "a total for cash and for cheque", limited to cash
            values = f.df[column].astype(str).str.strip()
            if column in about and not _NEGATED.search(part):          # "Donor != 'Kiran'" leaves Kiran out on purpose
                out += [(part, Group(v, part, rows, {column})) for v in _spoken(plan, values) if not (rows := {n for n, x in enumerate(values) if x == v}) & met]
    return out


def _grouped_by(sheet: Any, f: Frame) -> list[str]:
    from audit_agent.genesis import rules
    keys = rules._keys(sheet, f)
    return [c.source for c in keys[0] if f.kinds.get(c.source) == "text" and c.source in f.df] if keys else []


def _spoken(plan: Any, values: Any) -> list[str]:
    """The names of a column the message speaks of, without those it wants taken out."""
    from audit_agent.genesis import removal
    said = removal._outside(plan.request)
    return [v for v in dict.fromkeys(values) if len(v) > 2 and re.search(rf"(?<!\w){re.escape(v)}(?!\w)", said, re.I)]


def _asked_for(g: Group, plan: Any) -> bool:
    """Whether the message speaks of a group. In Hindi letters it cannot be told, and it is taken as asked for."""
    from audit_agent.genesis import checker, removal
    said = " ".join([plan.request, *(a.means for a in plan.asks)])
    if re.search(r"[\u0900-\u097F]", plan.request):
        return True
    there = {checker._stem(x) for w in wording.split(said) for x in removal._plain(w)}
    words = [w for w in wording.split(g.name) if w not in ("amount", "count", "total", "sum", "no", "of", "number", "value", "payments", "bills", "entries", "the", "in", "on")]
    return bool(words) and any(checker._held(w, there) for w in words)


def from_all(sheet: Any, plan: Any, frames: Sequence[Frame], ends: Any) -> None:
    """Takes a condition out of a sheet that leaves one of its own groups without a row the file has for it."""
    from audit_agent.genesis import when
    gone = {part: g for part, g in shut_out(sheet, plan, frames, ends) if _asked_for(g, plan)}
    if not gone:
        return
    ways = when._parts(sheet.only)
    f = next(f for f in frames if f.name in sheet.tables)
    sheet.only = "" if len(ways) > 1 else " and ".join(p for p in ways[0] if p not in gone)
    told = f"“{sheet.name}” is split over {'every row' if not sheet.only else 'the rows'} of {f.source}" + (f" where {sheet.only}" if sheet.only else "") + ", so that each group has its own rows."
    if told not in plan.remarks:
        plan.remarks.append(told)


# ---------------------------------------------------------------------------------------------- the finished table
def emptied(made: Any, plan: Any, ends: Any, frames: Sequence[Frame] = ()) -> list[str]:
    """The groups of a finished table in which nothing stands although the file has rows for them."""
    sheet, table, f = made.sheet, made.table, made.main or next((f for f in [*made.frames, *frames] if f.name in made.sheet.tables), None)
    if table is None or not len(table) or f is None:
        return []
    out = [f"“{sheet.name}”: the group “{g.name}” is left empty, although {len(g.rows)} rows of {f.source} belong to it. The table was made only from rows where {part}" for part, g in shut_out(sheet, plan, [f], ends)]
    if out:
        return list(dict.fromkeys(out))
    from audit_agent.genesis import rules
    met = rules.rows_met(sheet.only, f, ends, sheet.only) if sheet.only else range(len(f.df))
    allowed = set(met) if met is not None else set(range(len(f.df)))
    figures = [c for c in table.columns if table[c].map(_is_figure).any()]
    counts = [c.name for c in sheet.columns if c.how == "work out" and c.name in figures and (re.match(r"\s*(?:the )?(?:count|number)\b", c.rule, re.I) or _COUNTS.search(c.name))]
    rows = made.rows.of if len(made.rows.of) == len(table) else []
    for g in of(sheet, f, ends):                           # a figure with a test of its own
        if g.name in figures and g.rows & allowed and all(not _is_figure(v) or v == 0 for v in table[g.name]) and (g.name in counts or _adds_to_something(g, sheet, f, allowed)):
            out.append(f"“{sheet.name}”: “{g.name}” is 0 in every row, although {len(g.rows & allowed)} rows of {f.source} belong to it")
        elif g.name in figures and not sheet.first and _COUNTED.match(next(c.rule for c in sheet.columns if c.name == g.name)) and (n := sum(v for v in table[g.name] if _is_figure(v))) != len(g.rows & allowed):
            out.append(f"“{sheet.name}”: “{g.name}” counts {n:g}, but {len(g.rows & allowed)} rows of {f.source} belong to it")
    if not sheet.first:
        for c, labels in classes(sheet, f, ends):
            shown = {str(v).strip().casefold() for v in table[c.name]} if c.name in table else set()
            for x in dict.fromkeys(labels):
                own = {n for n, y in enumerate(labels) if y == x} & allowed
                at = next((n for n in range(len(table)) if c.name in table and str(table[c.name].iloc[n]).strip().casefold() == str(x).casefold()), None)
                if own and shown and (at is None or rows and not rows[at]):
                    out.append(f"“{sheet.name}”: the group “{x}” {'is missing' if at is None else 'is empty'}, although {len(own)} rows of {f.source} belong to it")
    for n in range(len(table)):
        out += _bare_row(n, made, f, rows, counts, figures, sheet)
    return list(dict.fromkeys(out))


def _adds_to_something(g: Group, sheet: Any, f: Frame, allowed: set[int]) -> bool:
    """Whether the rows of a group hold any figure that could be added up under it."""
    from audit_agent.genesis import rules
    c = next(c for c in sheet.columns if c.name == g.name)
    named = [k for k, kind in f.kinds.items() if kind == "number" and k in f.df and re.search(rf"(?<!\w){re.escape(k)}(?!\w)", c.rule, re.I)]
    code = rules._TAKEN.match(c.rule.strip())
    return bool(code) and any(any(v == v and v for v in f.df[k].iloc[sorted(g.rows & allowed)]) for k in named)


def _is_figure(v: Any) -> bool:
    return isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool) and v == v


def _bare_row(n: int, made: Any, f: Frame, rows: Sequence[Sequence[int]], counts: Sequence[str], figures: Sequence[str], sheet: Any) -> list[str]:
    """A row of the table behind which no entry of the file stands: right for a month in which nothing happened, wrong for a group the file knows."""
    from audit_agent.genesis import when
    table = made.table
    none = [c for c in counts if _is_figure(table[c].iloc[n]) and table[c].iloc[n] == 0 and not _FIGURE.fullmatch(next(x.rule for x in sheet.columns if x.name == c))]
    if not none and (not rows or rows[n] or made.rows.single):
        return []
    label = next((str(v).strip() for c in table.columns if not str(c).startswith("_") and isinstance(v := table[c].iloc[n], str) and v.strip()), "")
    if not label or when.is_time(label):
        return []
    amount = next((c for c in figures if c not in counts and not str(c).startswith("_") and _is_figure(table[c].iloc[n]) and table[c].iloc[n] != 0), None)
    if none and amount is not None:
        return [f"“{sheet.name}”: “{label}” has {none[0]} 0 but {amount} {table[amount].iloc[n]:,.2f}. Both cannot be right"]
    known = next((sum(f.df[k].astype(str).str.strip().str.casefold() == label.casefold()) for k, kind in f.kinds.items() if kind in ("text", "id") and k in f.df and (f.df[k].astype(str).str.strip().str.casefold() == label.casefold()).any()), 0)
    if known:
        return [] if made.sheet.only and _left_by_wish(made, f, label) else [f"“{sheet.name}”: the group “{label}” is empty, although {known} rows of {f.source} belong to it"]
    if sheet.only and re.search(r"[<>=]|\bis\b|\bin\b", sheet.only):
        return [f"“{sheet.name}”: no row of your file stands behind the group “{label}”, and the table takes in only rows where {sheet.only}. I could not check whether the file has rows for it"]
    return []


def _left_by_wish(made: Any, f: Frame, label: str) -> bool:
    """A name whose rows all fall outside a condition on another column: nothing of it is left, and that is the answer."""
    from audit_agent.genesis import rules
    met = rules.rows_met(made.sheet.only, f, made.period_end, made.sheet.only)
    if met is None:
        return False
    for k, kind in f.kinds.items():
        if kind in ("text", "id") and k in f.df and re.search(rf"(?<!\w){re.escape(k)}(?!\w)", made.sheet.only, re.I) and (f.df[k].astype(str).str.strip().str.casefold() == label.casefold()).any():
            return False
    return not any(str(f.df[k].iloc[n]).strip().casefold() == label.casefold() for n in met for k, kind in f.kinds.items() if kind in ("text", "id") and k in f.df)
