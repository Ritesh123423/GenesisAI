"""Where every figure of a finished table comes from, found again without the program that made it.

A program says what it did, but nobody should have to believe it. This module looks at the finished table and the client's table
side by side and looks for a way from one to the other: this column is that column of the file; this one is the sum of that one
for each customer; this one is the difference of two columns beside it; this one is a share of the total. What is found is worked
out again here from the client's rows, so it also tells which rows of the file stand behind each figure and whether the totals
agree. A column no way is found to is named as such, and the reply does not call the work completed.
"""

from __future__ import annotations

import ast
import itertools
import math
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd

from audit_agent.genesis.evidence import Frame, idkey

MOST_TERMS = 26


@dataclass
class Trace:
    kind: str                       # copy, sum, count, stat, part, worked out, share, text, blank, not found
    text: str                       # in words: "sum of Balance for each Customer"
    template: str = ""              # as an Excel formula over the columns beside it: "={Per books}-{Per statement}"
    source: str = ""                # the client's column the figures add up to
    paper_total: float | None = None
    used_total: float | None = None      # the rows of the file that were taken in
    file_total: float | None = None      # every row of the file
    frame: Any = None                    # another table of the files than the main one, and its rows behind the paper
    rows: Any = None


@dataclass
class Rows:
    """Which rows of the client's table stand behind each row of the paper."""
    of: list[list[int]] = field(default_factory=list)       # positions in the client's table, for every row of the paper
    taken: list[int] = field(default_factory=list)          # every position taken in
    keys: list[tuple[str, str]] = field(default_factory=list)   # (column of the paper, column of the file) the rows are grouped by
    single: bool = False                                    # one row of the paper is one row of the file


# ------------------------------------------------------------------------------------------------- numbers
def numbers(values: Iterable[Any]) -> np.ndarray:
    out = []
    for v in values:
        try:
            out.append(float("nan") if v is None or isinstance(v, (str, bool, pd.Timestamp)) else float(v))
        except (TypeError, ValueError):
            out.append(float("nan"))
    return np.array(out, dtype=float)


def is_figure(values: Sequence[Any]) -> bool:
    filled = [v for v in values if v is not None and v is not pd.NaT and v == v and v != ""]
    return bool(filled) and sum(isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool) for v in filled) >= 0.6 * len(filled)


def agree(a: np.ndarray, b: np.ndarray, loose: float = 0.0) -> bool:
    """Every figure of ``a`` equal to that of ``b`` to the paisa (or to the rounding of a percentage); a blank matches a blank or a nil."""
    if len(a) != len(b):
        return False
    a0, b0 = np.nan_to_num(a), np.nan_to_num(b)
    if np.any(np.isinf(b0)) or not np.any(~np.isnan(a) & ~np.isnan(b)):
        return False
    return bool(np.all(np.abs(a0 - b0) <= np.maximum(0.011 + loose, np.abs(b0) * 1e-7)))


def money(v: float) -> str:
    return f"{v:,.2f}"


# ------------------------------------------------------------------------------------------------- ways from one to the other
@dataclass
class Term:
    label: str
    values: np.ndarray
    own: bool                       # a column of the paper itself, so that a formula can point at it
    total: float = float("nan")     # of every row of the file, where it is a sum or a copy of a column
    named: bool = False             # the plan names it for this column


def _cell(t: Term) -> str:
    return "{" + t.label + "}"


def _ways(a: Term, b: Term) -> Iterable[tuple[str, np.ndarray, str, float]]:
    x, y = np.nan_to_num(a.values), np.nan_to_num(b.values)
    with np.errstate(all="ignore"):
        yield f"{a.label} less {b.label}", x - y, f"={_cell(a)}-{_cell(b)}", 0
        yield f"{b.label} less {a.label}", y - x, f"={_cell(b)}-{_cell(a)}", 0
        yield f"{a.label} plus {b.label}", x + y, f"={_cell(a)}+{_cell(b)}", 0
        yield f"{a.label} times {b.label}", x * y, f"={_cell(a)}*{_cell(b)}", 0
        yield f"{b.label} per cent of {a.label}", x * y / 100, f"={_cell(a)}*{_cell(b)}/100", 0.01
        yield f"the lower of {a.label} and {b.label}", np.minimum(x, y), f"=MIN({_cell(a)},{_cell(b)})", 0
        yield f"the higher of {a.label} and {b.label}", np.maximum(x, y), f"=MAX({_cell(a)},{_cell(b)})", 0
        for p, q, s, t in ((a, b, x, y), (b, a, y, x)):
            safe = np.where(t == 0, np.nan, t)
            yield f"{p.label} divided by {q.label}", s / safe, f'=IF({_cell(q)}=0,"",{_cell(p)}/{_cell(q)})', 0.005
            yield f"{p.label} as a percentage of {q.label}", s / safe * 100, f'=IF({_cell(q)}=0,"",{_cell(p)}/{_cell(q)}*100)', 0.006
            yield f"change from {q.label} to {p.label} in per cent", (s - t) / safe * 100, f'=IF({_cell(q)}=0,"",({_cell(p)}-{_cell(q)})/{_cell(q)}*100)', 0.006
            yield f"change from {q.label} to {p.label} as a fraction", (s - t) / safe, f'=IF({_cell(q)}=0,"",({_cell(p)}-{_cell(q)})/{_cell(q)})', 0.0001
            yield f"{p.label} less {q.label}, not below nil", np.maximum(s - t, 0), f"=MAX({_cell(p)}-{_cell(q)},0)", 0


def way_to(goal: np.ndarray, terms: list[Term], constants: Sequence[float] = ()) -> tuple[str, str, str] | None:
    """(in words, as a formula, kind) of the simplest way to a column from the ones there are, or None."""
    terms = sorted(terms, key=lambda t: (not t.named, not t.own))[:MOST_TERMS]
    if not np.any(np.nan_to_num(goal)):                 # a nil comes out of any two figures that happen to be equal: only those the rule names count, or the only two there are
        own = [t for t in terms if t.own]
        pairs = [(a, b) for a, b in itertools.combinations(terms, 2) if a.named and b.named] or ([(own[0], own[1])] if len(own) == 2 else [])
    else:
        pairs = list(itertools.combinations(terms, 2))
        for t in terms:
            if agree(goal, t.values):
                return f"the same as {t.label}", f"={_cell(t)}" if t.own else "", "copy"
        for t in terms:
            for whole, of in ((t.total, "all rows of the file"), (float(np.nansum(t.values)), "the rows shown")):
                if whole and whole == whole and np.any(np.nan_to_num(t.values)):
                    for times, loose in ((100, 0.006), (1, 0.0001)):
                        if agree(goal, t.values / whole * times, loose):
                            return f"{t.label} as a share of its total of {money(whole)} ({of})", "", "share"
        for t in terms:
            for k in constants:
                for factor, said in ((k, f"{k:g}"), (k / 100, f"{k:g}%")):
                    if factor not in (0, 1) and agree(goal, np.nan_to_num(t.values) * factor, 0.01):
                        return f"{said} of {t.label}", f"={_cell(t)}*{factor:.10g}" if t.own else "", "worked out"
    pairs.sort(key=lambda p: (-(p[0].named + p[1].named), -(p[0].own + p[1].own)))
    for a, b in pairs:
        for said, values, formula, loose in _ways(a, b):
            if agree(goal, values, loose):
                return said, formula if a.own and b.own else "", "worked out"
    if not np.any(np.nan_to_num(goal)):
        return None
    figures = [t for t in terms if np.any(np.nan_to_num(t.values))][:12]
    for size in (3, 4, 5):
        for some in itertools.combinations(figures, size):
            if agree(goal, np.sum([np.nan_to_num(t.values) for t in some], axis=0)):
                return " plus ".join(t.label for t in some), "=" + "+".join(_cell(t) for t in some) if all(t.own for t in some) else "", "worked out"
    for a, b, c in itertools.permutations(figures[:9], 3):
        if b.label < c.label and agree(goal, np.nan_to_num(a.values) - np.nan_to_num(b.values) - np.nan_to_num(c.values)):
            return f"{a.label} less {b.label} less {c.label}", f"={_cell(a)}-{_cell(b)}-{_cell(c)}" if a.own and b.own and c.own else "", "worked out"
        x, y, z = (np.nan_to_num(t.values) for t in (a, b, c))
        with np.errstate(all="ignore"):
            if agree(goal, x * y / np.where(z == 0, np.nan, z), 0.01):
                return f"{a.label} times {b.label} divided by {c.label}", f"={_cell(a)}*{_cell(b)}/{_cell(c)}" if a.own and b.own and c.own else "", "worked out"
            if b.label < c.label and agree(goal, x * y * z / 100, 0.01):
                return f"{a.label} times {b.label} times {c.label} / 100", "", "worked out"
            if agree(goal, (x - y) * z, 0.01):
                return f"the difference of {a.label} and {b.label}, times {c.label}", f"=({_cell(a)}-{_cell(b)})*{_cell(c)}" if a.own and b.own and c.own else "", "worked out"
    for t in terms:   # an ageing band, a "disallowed" column: the figure where the condition holds, nil elsewhere
        put = np.nan_to_num(goal) != 0
        if put.any() and not put.all() and agree(goal[put], t.values[put]):
            return f"{t.label} where the condition holds", "", "part"
    for a, b in pairs[:200]:
        put = np.nan_to_num(goal) != 0
        if put.any() and not put.all():
            for said, values, _, loose in _ways(a, b):
                if agree(goal[put], values[put], loose):
                    return f"{said}, where the condition holds", "", "part"
    return None


# ------------------------------------------------------------------------------------------------- which rows
def _day(values: Sequence[Any]) -> bool:
    filled = [v for v in values if v is not None and v == v]
    return bool(filled) and all(isinstance(v, pd.Timestamp) for v in filled)


def _place(f: Frame) -> dict[tuple[str, int], int]:
    sources = f.df["_source"] if "_source" in f.df else [f.source] * len(f.df)
    return {(str(s), int(r)): n for n, (s, r) in enumerate(zip(sources, f.df["_row"]))}


def _positions(table: pd.DataFrame | None, f: Frame) -> list[int] | None:
    """The rows of the client's table that rows of ``table`` name, or None when they do not name them all."""
    if table is None or "_row" not in table:
        return None
    places = _place(f)
    by_row: dict[int, list[int]] = {}
    for (_, r), n in places.items():
        by_row.setdefault(r, []).append(n)
    out = []
    for s, r in zip(table["_source"] if "_source" in table else [None] * len(table), table["_row"]):
        try:
            at = places[(str(s), int(r))] if s is not None else by_row[int(r)][0] if len(by_row[int(r)]) == 1 else None
        except (KeyError, TypeError, ValueError):
            return None
        if at is None:
            return None
        out.append(at)
    return out


def _folded(values: Iterable[Any]) -> list[str]:
    return [f"{v:%Y-%m-%d}" if isinstance(v, pd.Timestamp) and v is not pd.NaT else idkey(v) for v in values]


def rows_behind(table: pd.DataFrame, used: pd.DataFrame | None, f: Frame, columns: Sequence[str]) -> Rows | None:
    """Which rows of the file stand behind each row of the paper; None when that cannot be told."""
    direct = _positions(table, f)
    if direct is not None and len(set(direct)) == len(direct):
        return Rows([[n] for n in direct], sorted(direct), [], True)
    taken = _positions(used, f)
    everything = list(range(len(f.df)))
    texts = [c for c in columns if not is_figure(list(table[c])) and table[c].notna().any()]
    best: Rows | None = None
    for base in ([taken] if taken is not None else []) + [everything]:
        part = f.df.iloc[base]
        # a column the program made to group by (a month, an age band) stands beside the rows it took in
        made = {c: used[c].tolist() for c in used.columns if c not in f.kinds and not c.startswith("_")} if used is not None and base is taken else {}
        values = {**{c: _folded(part[c]) for c in f.kinds}, **{c: _folded(v) for c, v in made.items()}}
        keys: list[tuple[str, str]] = []
        for c in texts:
            mine = _folded(table[c])
            found = [(k != c, k) for k, v in values.items() if v and {m for m in mine if m} <= set(v)]
            if found:
                keys.append((c, min(found)[1]))
        for chosen in ([keys] if keys else []) + [[k] for k in keys]:
            groups: dict[tuple[str, ...], list[int]] = {}
            for at, key in zip(base, zip(*(values[k] for _, k in chosen))):
                groups.setdefault(key, []).append(at)
            mine_keys = list(zip(*(_folded(table[c]) for c, _ in chosen)))
            if len(set(mine_keys)) == len(mine_keys) and all(k in groups for k in mine_keys):
                rows = Rows([groups[k] for k in mine_keys], sorted(base), chosen, all(len(groups[k]) == 1 for k in mine_keys))
                if best is None or len(chosen) > len(best.keys):
                    best = rows
        if best is not None:
            return best
    if len(table) == 1:   # one total over everything taken in
        base = taken if taken is not None else everything
        return Rows([base], sorted(base), [], False)
    return None


# ------------------------------------------------------------------------------------------------- the whole table
_ADDED = re.compile(r"%|\bper\s*cent|\bpercent|\bshare\b|\brate\b|\bratio\b|\bdays?\b|\bage\b|\byears\b|^(?:financial |fin\.? |accounting )?year$|\(year\)|\bprice\b|\bmargin\b", re.I)


# the oldest or the latest date of the entries behind a row says nothing about which entries they are
_FIRST_OR_LAST = re.compile(r"\W*(?:the )?(min|minimum|earliest|oldest|first|max|maximum|latest|newest|last|most recent)\b", re.I)


def trace(made: Any) -> None:
    """Fill ``made.traces`` and add to ``made.faults`` what does not hold."""
    table, frames = made.table, made.frames
    if table is None or not frames:
        return
    planned = {c.name: c for c in made.sheet.columns}
    found: tuple[Frame, Rows] | None = None
    best = (-1, False)

    def taken_over(f: Frame, rows: Rows) -> int:
        """How many of the columns taken over stand in the same rows of this table: row 4 is in every table, "North" is not."""
        firsts = [x[0] if x else None for x in rows.of]
        return sum(_folded(table[c.name]) == ["" if n is None else v for n, v in zip(firsts, _folded(f.df[c.source].iloc[[n or 0 for n in firsts]]))]
                   for c in planned.values() if c.how == "copy" and c.source in f.kinds and c.name in table) if len(firsts) == len(table) else 0
    for f in frames:
        rows = rows_behind(table, made.used, f, [k for k, c in planned.items() if not (c.how == "work out" and _FIRST_OR_LAST.match(c.rule))])
        if rows is None:
            continue
        rank = (taken_over(f, rows) if len(frames) > 1 else 0, rows.single)
        if rank > best:
            found, best = (f, rows), rank
    if found is None:
        f, rows = frames[0], Rows()
    else:
        f, rows = found
    made.main, made.rows = f, rows
    allowed = " ".join([c.rule for c in planned.values()] + [made.sheet.only])
    constants = [float(x) for x in dict.fromkeys(re.findall(r"\d+(?:\.\d+)?", allowed.replace(",", "")))][:8]

    terms: list[Term] = []
    if rows.of:
        for name, kind in f.kinds.items():
            if kind != "number":
                continue
            whole = numbers(f.df[name])
            put = np.array([math.fsum(x for x in whole[of] if x == x) if of else float("nan") for of in rows.of])
            terms.append(Term(name, put, False, float(np.nansum(whole))))
    for name, c in planned.items():
        values = list(table[name])
        if c.how == "leave blank":
            made.traces[name] = Trace("blank", "left blank: to be filled in")
            continue
        if not is_figure(values):
            made.traces[name] = _words_from_another(values, c, f, made) or _text_trace(name, values, c, f, rows, made)
            continue
        goal = numbers(values)
        got = _figure_trace(name, goal, c, f, rows, terms, constants, made)
        if got.kind == "not found":                      # a figure of the second table, or the plan's own rule worked out once more
            got = _from_another(name, goal, c, f, terms, constants, made) or _by_rule(goal, c.rule, f, rows, terms, made.period_end) or got
        elif got.kind == "worked out" and (not np.any(np.nan_to_num(goal)) or any(idkey(t.label) not in idkey(c.rule) and (_cell(t) in got.template or t.label in got.text) for t in terms)):       # a way that is right by chance of the figures
            got = _by_rule(goal, c.rule, f, rows, terms, made.period_end) or got
        elif got.kind == "nothing" and not _of_itself(c.rule, f):
            got = _by_rule(goal, c.rule, f, rows, terms, made.period_end) or _from_another(name, goal, c, f, terms, constants, made) or got
        made.traces[name] = got
        whole_file = made.used is not None and name in made.used and len(rows.taken) == len(f.df)      # worked out for every row before the table was cut
        mine = Term(name, goal, True, got.file_total if got.file_total is not None and got.kind in ("copy", "sum") else float(np.nansum(numbers(made.used[name]))) if whole_file else float("nan"))
        terms.append(mine)
    _bands(made, f, rows)
    for name, got in made.traces.items():
        if got.kind == "not found":
            made.faults.append(f'the figures of “{name}” could not be worked out again from {f.source}')
        if got.kind == "share" and "the rows shown" in got.text and len({n for of in rows.of for n in of}) < len(rows.taken):
            made.faults.append(f'“{name}” is a share of the total of the rows shown only. Work it out over all rows and do not cut the table: that is done afterwards')
    from audit_agent.genesis import rules
    if made.sheet.only and rows.taken and (missed := rules.broken(made.sheet.only, f, made.period_end, "", rows.taken, 
                                                                                [c.name for c in made.sheet.columns if c.how == "work out"] + ([] if rows.single else [k for k, kind in f.kinds.items() if kind == "number"]))):
        made.faults.append(f"rows are taken in that do not meet the condition “{' and '.join(missed)}”")
    if rows.of and not made.sheet.first:
        shown = {n for of in rows.of for n in of}
        lost = [n for n in rows.taken if n not in shown]
        if lost:
            made.faults.append(f"{len(lost)} of the rows taken in are in no row of the table (row {', '.join(str(int(f.df['_row'].iloc[n])) for n in lost[:6])})")


def _words_from_another(values: list[Any], c: Any, main: Frame, made: Any) -> Trace | None:
    """Words taken over from the second table, each held against the row there that bears the same name."""
    if c.how != "copy" or c.source in main.kinds:
        return None
    mine = _folded(pd.Series(values))
    for g in made.frames:
        if g is main or c.source not in g.kinds:
            continue
        theirs = _folded(g.df[c.source])
        for column in [k for k in made.table if k in {x.name for x in made.sheet.columns}]:
            names = _folded(made.table[column])
            for key in [k for k, kind in g.kinds.items() if kind in ("text", "id") and k != c.source]:
                there = dict(zip(_folded(g.df[key]), theirs))
                if len(there) == len(g.df) and any(n in there for n in names) and all(there.get(n, "") == v for n, v in zip(names, mine)):
                    return Trace("copy", f"{c.source} as in {g.source}, by {key}")
    return None


def _from_another(name: str, goal: np.ndarray, c: Any, main: Frame, own: list[Term], constants: Sequence[float], made: Any) -> Trace | None:
    """The figure as it stands in, or adds up from, another table of the files, found by the name both tables hold."""
    for g in made.frames:
        if g is main:
            continue
        for column in [k for k in made.table if not str(k).startswith("_") and not is_figure(list(made.table[k]))]:
            mine = _folded(made.table[column])
            if len(set(mine)) < len(mine):
                continue
            for key in [k for k, kind in g.kinds.items() if kind in ("text", "id", "date")]:
                there: dict[str, list[int]] = {}
                for at, v in enumerate(_folded(g.df[key])):
                    there.setdefault(v, []).append(at)
                of = [there.get(v, []) if v else [] for v in mine]
                if sum(map(bool, of)) < 0.5 * len(of):
                    continue
                rows = Rows(of, sorted({n for x in of for n in x}), [(column, key)], all(len(x) == 1 for x in of))
                terms = [Term(k, np.array([math.fsum(v for v in numbers(g.df[k])[x] if v == v) for x in of]), False, float(np.nansum(numbers(g.df[k])))) for k, kind in g.kinds.items() if kind == "number"]
                got = _figure_trace(name, goal, c, g, rows, [*own, *terms], constants, made)
                if got.kind not in ("not found", "nothing"):
                    got.text, got.frame, got.rows = f"{got.text}, from {g.source} by {key}", g, rows
                    return got
    return None


_CALLS = {"abs": np.abs, "max": np.maximum, "min": np.minimum}
_IN_WORDS = (("divided by", "/"), ("multiplied by", "*"), ("minus", "-"), ("less", "-"), ("plus", "+"), ("times", "*"), ("×", "*"), ("÷", "/"), ("−", "-"), ("–", "-"))


def _by_rule(goal: np.ndarray, rule: str, f: Frame, rows: Rows, terms: list[Term], ends: Any) -> Trace | None:
    """The rule of the plan worked out figure by figure from the client's cells, apart from the program that made the table."""
    if not rule or not rows.of:
        return None

    def dates(at: list[int]) -> dict[str, np.ndarray]:
        out = {k: np.array([d.toordinal() if hasattr(d, "toordinal") and d == d else np.nan for d in f.df[k].iloc[at]], dtype=float) for k, kind in f.kinds.items() if kind == "date"}
        return out | ({n: np.full(len(at), float(ends.toordinal())) for n in ("period_end", "period end")} if ends is not None else {})
    held: dict[str, np.ndarray] = {}
    for t in terms:                                      # a column of the paper before one of the file with the same name
        if t.label not in held or t.own:
            held[t.label] = np.nan_to_num(t.values)
    if rows.single:
        held = dates([of[0] for of in rows.of]) | held
    put = _worked_out(rule, held)
    said = "worked out again row by row from the file"
    if (put is None or not agree(goal, put, 0.006)) and not rows.single and re.match(r"(?:the )?(?:sum|total) of ", rule, re.I):
        entries = {k: np.nan_to_num(numbers(f.df[k])) for k, kind in f.kinds.items() if kind == "number"} | dates(list(range(len(f.df))))
        each = _worked_out(rule, entries)                # "sum of Quantity * Rate": for every entry first, then put together
        put = None if each is None else np.array([math.fsum(x for x in each[of] if x == x) for of in rows.of])
        said = "worked out again for every entry of the file and added up"
    return Trace("worked out", f"{rule.strip()}, {said}") if put is not None and put.shape == goal.shape and agree(goal, put, 0.006) else None


def _worked_out(rule: str, held: dict[str, np.ndarray]) -> np.ndarray | None:
    """A rule such as "(Opening + Closing) / 2 * 8%" with the figures behind its names; None when it is not plain arithmetic."""
    marks: list[str] = []
    held = dict(held)
    for day in set(re.findall(r"\b\d{1,2}[-/.]\d{1,2}[-/.]\d{4}\b", rule)) - set(held):      # a day given in words of the rule
        d, m, y = map(int, re.split(r"[-/.]", day))
        if 1 <= m <= 12 and 1 <= d <= 28 + (m != 2) * 2 + (m in (1, 3, 5, 7, 8, 10, 12)):
            held[day] = np.array(float(date(y, m, d).toordinal()))
    text = re.sub(r"\s+in days\b|\b(?:the )?(?:sum|total) of (?:the )?(?=[^\d\W])", " ", rule)
    text = re.sub(r"\s+(?:for|per|of|in) (?:the|each|every) \w+$", "", text.strip().rstrip("."), flags=re.I)
    for name in sorted(held, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I):
            text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", f" v_{len(marks)}_ ", text, flags=re.I)
            marks.append(name)
    for words, sign in _IN_WORDS:
        text = re.sub(rf"(?<!\w){re.escape(words)}(?!\w)", sign, text, flags=re.I)
    text = re.sub(r"\babsolute(?: value)?(?: of)?\s*(v_\d+_)", r"abs(\1)", text, flags=re.I)
    text = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:%|per ?cent\b)(\s*of\b)?", lambda m: f"({m.group(1)}/100)" + ("*" if m.group(2) else ""), text, flags=re.I)

    def work(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return work(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and re.fullmatch(r"v_\d+_", node.id):
            return held[marks[int(node.id[2:-1])]]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -work(node.operand)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _CALLS and not node.keywords:
            return _CALLS[node.func.id](*(work(a) for a in node.args))
        if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
            a, b = work(node.left), work(node.right)
            if isinstance(node.op, ast.Div):
                return a / np.where(np.asarray(b) == 0, np.nan, b)
            return a + b if isinstance(node.op, ast.Add) else a - b if isinstance(node.op, ast.Sub) else a * b
        raise ValueError(type(node).__name__)
    if not marks:
        return None
    try:
        with np.errstate(all="ignore"):
            return np.asarray(work(ast.parse(text.strip(), mode="eval")), dtype=float)
    except (SyntaxError, ValueError, TypeError):
        return None


def _named(rule: str, terms: list[Term]) -> list[Term]:
    said = re.sub(r"\W+", " ", rule.casefold())
    return [Term(t.label, t.values, t.own, t.total, bool(said) and re.sub(r"\W+", " ", t.label.casefold()).strip() in said) for t in terms]


def _figure_trace(name: str, goal: np.ndarray, c: Any, f: Frame, rows: Rows, terms: list[Term], constants: Sequence[float], made: Any) -> Trace:
    by = " and ".join(k for _, k in rows.keys)
    each = f" for each {by}" if by and not rows.single else ""
    paper = float(np.nansum(goal))
    nil = not np.any(np.nan_to_num(goal))
    if rows.of:
        order = ([c.source] if c.source in f.kinds else []) + [k for k in f.kinds if k in c.rule and k != c.source] + [k for k in f.kinds if k != c.source and k not in c.rule]
        for source in order:
            if f.kinds[source] != "number":
                continue
            whole = numbers(f.df[source])
            if not np.any(np.nan_to_num(goal)) and source != c.source and source not in c.rule:
                continue
            put = np.array([math.fsum(x for x in whole[of] if x == x) for of in rows.of])
            if agree(goal, put):
                return Trace("copy" if rows.single else "sum", f"{source} as in the file" if rows.single else f"sum of {source}{each}", "", source, paper, float(np.nansum(whole[rows.taken])), float(np.nansum(whole)))
        if c.how == "copy" and rows.single:
            whole = numbers(f.df[c.source]) if c.source in f.kinds else np.array([])
            wrong = [n for n, of in enumerate(rows.of) if len(whole) and abs(np.nan_to_num(whole[of[0]]) - np.nan_to_num(goal[n])) > 0.011]
            return Trace("not found", f"differs from {c.source} of the file in {len(wrong)} rows")
        if not rows.single:
            counts = np.array([len(of) for of in rows.of], dtype=float)
            if agree(goal, counts):
                return Trace("count", f"number of rows{each}", "", "", paper, float(len(rows.taken)), float(len(f.df)))
            for source in order:
                columns = f.df[source]
                if nil and source != c.source and source not in c.rule:
                    continue
                if f.kinds[source] == "number":
                    whole = numbers(columns)
                    for said, work in (("average", np.nanmean), ("highest", np.nanmax), ("lowest", np.nanmin)):
                        with np.errstate(all="ignore"):
                            put = np.array([work(whole[of]) if np.any(~np.isnan(whole[of])) else np.nan for of in rows.of])
                        if agree(goal, put, 0.006):
                            return Trace("stat", f"{said} {source}{each}")
                elif agree(goal, np.array([columns.iloc[of].nunique() for of in rows.of], dtype=float)):
                    return Trace("count", f"number of different {source}{each}")
            split = _split(name, goal, f, rows, made) or _chosen(goal, c, f, rows, made)
            if split:
                return split
    dates = _over_time(goal, c, f, rows, made) or (_days(goal, f, rows, made) if not nil or re.search(r"day|month|year|\bage", c.rule, re.I) else None)
    if dates:
        return dates
    way = way_to(goal, _named(c.rule, terms), constants)
    if way:
        return Trace(way[2], way[0], way[1])
    if nil:                                              # the program itself has written the rule out, or nobody knows where the nil comes from
        return Trace("nothing", "") if name in made.written or _of_itself(c.rule, f) else Trace("worked out", "nil in every row")
    return Trace("not found", "")


def _of_itself(rule: str, f: Frame) -> bool:
    """"Basic - Basic": a column taken from itself is nil whatever the files hold."""
    m = re.fullmatch(r"\W*(.+?)\s*(?:-|–|\bless\b|\bminus\b)\s*(.+?)\W*", rule.strip(), re.I)
    return m is not None and idkey(m[1]) == idkey(m[2])


def _split(name: str, goal: np.ndarray, f: Frame, rows: Rows, made: Any) -> Trace | None:
    """A column that is one value of another ("Delhi", "31-60"): the sum over the rows that hold it."""
    used = made.used
    taken = _positions(used, f)
    marks: dict[str, list[str]] = {c: _folded(f.df[c]) for c, k in f.kinds.items() if k == "text"}
    if used is not None and taken is not None:
        for c in used.columns:
            if c not in f.kinds and not str(c).startswith("_") and not is_figure(list(used[c])):
                marks[c] = [""] * len(f.df)
                for at, v in zip(taken, _folded(used[c])):
                    marks[c][at] = v
    want = idkey(name)
    for mark, held in marks.items():
        values = {v for v in held if v and (v == want or v in want and len(v) > 2)}
        for value in sorted(values, key=len, reverse=True)[:3]:
            where = np.array([v == value for v in held])
            for source, kind in f.kinds.items():
                if kind != "number":
                    continue
                whole = np.where(where, np.nan_to_num(numbers(f.df[source])), 0)
                if agree(goal, np.array([whole[of].sum() for of in rows.of])):
                    return Trace("sum", f"sum of {source} where {mark} is {name}", "", source, float(np.nansum(goal)), float(whole[rows.taken].sum()), float(whole.sum()))
            if agree(goal, np.array([where[of].sum() for of in rows.of], dtype=float)):
                return Trace("count", f"number of rows where {mark} is {name}")
    return None


def _figures_in(rule: str, f: Frame) -> dict[str, np.ndarray]:
    """The number columns of the file, those a rule names first, and what the rule takes from one another ("Billed - Collected")."""
    known = sorted((k for k, kind in f.kinds.items() if kind == "number"), key=lambda k: (k not in rule, -len(k)))
    out = {k: np.nan_to_num(numbers(f.df[k])) for k in known}
    for a in known:
        for b in known:
            if a != b and re.search(rf"(?<!\w){re.escape(a)}\s*(?:-|–|\bless\b|\bminus\b)\s*{re.escape(b)}(?!\w)", rule, re.I):
                out = {f"{a} less {b}": out[a] - out[b], **out}
    return out


def _chosen(goal: np.ndarray, c: Any, f: Frame, rows: Rows, made: Any) -> Trace | None:
    """A sum over the rows a condition holds for: every row went in with its own figure of the file, or not at all."""
    used, taken = made.used, _positions(made.used, f)
    if used is None or taken is None:
        return None
    for put_in in [k for k in used.columns if str(k).startswith("_m") and is_figure(list(used[k]))]:
        went = np.full(len(f.df), 0.0)
        went[taken] = np.nan_to_num(numbers(used[put_in]))
        if not agree(goal, np.array([went[of].sum() for of in rows.of])):
            continue
        for source, whole in _figures_in(c.rule, f).items():
            inside = np.abs(went) > 1e-9
            if inside.any() and np.all(np.abs(went[inside] - whole[inside]) <= 0.011):
                return Trace("part", f"{source} of {int(inside.sum())} of the {len(rows.taken)} rows, each row wholly or not at all")
        if np.all((went == 0) | (went == 1)) and went.any():
            return Trace("part", f"number of rows it holds for ({int(went.sum())} of {len(rows.taken)})")
    return None


def _over_time(goal: np.ndarray, c: Any, f: Frame, rows: Rows, made: Any) -> Trace | None:
    """An amount that runs with time, such as interest: amount x rate x days overdue / 365 for every row of the file, then added up."""
    ends = getattr(made, "period_end", None)
    if ends is None or not rows.of or "day" not in c.rule.casefold():
        return None
    rates = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", c.rule.replace(",", "")) if float(x) not in (100, 360, 365, 366)]
    order = sorted((k for k in f.kinds if f.kinds[k] == "number"), key=lambda k: k not in c.rule)
    for column in (k for k, kind in f.kinds.items() if kind == "date"):
        days = np.maximum(np.nan_to_num((pd.Timestamp(ends) - pd.to_datetime(f.df[column])).dt.days.to_numpy(dtype=float)), 0)
        for source, rate, year in itertools.product(order, rates, (365, 360, 366)):
            each = np.nan_to_num(numbers(f.df[source])) * rate / 100 * days / year
            if agree(goal, np.array([each[of].sum() for of in rows.of]), 0.01):
                return Trace("worked out", f"{source} × {rate:g}% × days from {column} to the period end / {year}, for each row of the file; nothing for days before it")
    return None


def _days(goal: np.ndarray, f: Frame, rows: Rows, made: Any) -> Trace | None:
    if not rows.of or not rows.single:
        return None
    dates = {c: pd.to_datetime(f.df[c]).iloc[[of[0] for of in rows.of]].reset_index(drop=True) for c, k in f.kinds.items() if k == "date"}
    ends = getattr(made, "period_end", None)
    if ends is not None:
        dates["the period end"] = pd.Series([pd.Timestamp(ends)] * len(rows.of))
    for (a, x), (b, y) in itertools.permutations(dates.items(), 2):
        gap = (y - x).dt.days.to_numpy(dtype=float)
        for said, values in ((f"days from {a} to {b}", gap), (f"days from {a} to {b}, both counted", gap + 1), (f"days from {a} to {b}, not below nil", np.maximum(np.nan_to_num(gap), 0))):
            if agree(goal, values):
                return Trace("worked out", said)
        for said, values in ((f"months from {a} to {b}", gap / 30.4375), (f"years from {a} to {b}", gap / 365.25), (f"years from {a} to {b}", gap / 365)):
            if agree(goal, values, 0.06):
                return Trace("worked out", said)
    return None


def _by_days(made: Any, f: Frame, rows: Rows) -> None:
    """Bands of days that cover every day hold the whole figure between them. A bill in two bands, or in none, is a fault, although every
    band is a sum of bills of the file."""
    from audit_agent.genesis import rules
    groups: dict[str, list[tuple[str, tuple[float, float]]]] = {}
    for c in made.sheet.columns:
        m = re.fullmatch(r"\s*sum of (.+?) (?:where|when|if) (.+)", c.rule, re.I) if c.how == "work out" and c.name in made.traces else None
        if m and (span := rules.day_range(m[2])):
            groups.setdefault(m[1].strip(" ()"), []).append((c.name, span))
    dated = [k for k, kind in f.kinds.items() if kind == "date"]
    known = ~f.df[dated].isna().any(axis=1).to_numpy() if dated else np.ones(len(f.df), dtype=bool)
    for what, bands in groups.items():
        whole = next(((k, v) for k, v in _figures_in(what, f).items() if idkey(k) == idkey(re.sub(r"\s(?:-|–|minus)\s", " less ", what))), None)
        if len(bands) < 2 or whole is None or not rows.of or min(s[0] for _, s in bands) > 1 or max(s[1] for _, s in bands) < float("inf"):
            continue
        together = np.sum([np.nan_to_num(numbers(made.table[n])) for n, _ in bands], axis=0)
        name, figures = whole
        if not agree(together, np.array([math.fsum(figures[of]) for of in rows.of])) and not agree(together, np.array([math.fsum(figures[of] * known[of]) for of in rows.of])):
            made.faults.append(f"the {len(bands)} columns by days add up to {math.fsum(together):,.2f}, but {name} of these rows is {math.fsum(math.fsum(figures[of]) for of in rows.of):,.2f}: "
                               "a row stands in two of the columns or in none")


def _bands(made: Any, f: Frame, rows: Rows) -> None:
    """Columns that split one figure between them (the ageing bands of a balance): each part was seen in the file, and together
    they must be the whole figure. Checked once more as a sum, since a row put into two bands would look right in each."""
    _by_days(made, f, rows)
    parts = [n for n, t in made.traces.items() if t.kind in ("part", "not found")]
    if len(parts) < 2 or not rows.of:
        return
    together = np.sum([np.nan_to_num(numbers(made.table[n])) for n in parts], axis=0)
    for source, whole in _figures_in(" ; ".join(c.rule for c in made.sheet.columns if c.name in parts), f).items():
        put = np.array([math.fsum(whole[of]) for of in rows.of])
        if np.any(put) and agree(together, put):
            for n in parts:
                made.traces[n] = Trace("part", f"part of {source}; the {len(parts)} columns add up to it in every row", "", source)
            made.split = (parts, source)
            return


def _text_trace(name: str, values: list[Any], c: Any, f: Frame, rows: Rows, made: Any) -> Trace:
    if all(v is None or v != v or v == "" for v in values):
        return Trace("blank", "nothing could be filled in")
    if c.how == "copy" and c.source in f.kinds and rows.of:
        held = _folded(f.df[c.source])
        wrong = [n for n, (v, of) in enumerate(zip(_folded(values), rows.of)) if v and v not in {held[x] for x in of}]
        if wrong:
            made.faults.append(f'“{name}” is not what the file has in “{c.source}” in {len(wrong)} rows')
            return Trace("not found", "")
        return Trace("copy", f"{c.source} as in the file")
    if rows.of and c.how == "work out" and (end := _FIRST_OR_LAST.match(c.rule)):
        pick = min if end.group(1).casefold() in ("min", "minimum", "earliest", "oldest", "first") else max
        for column in sorted((k for k, kind in f.kinds.items() if kind == "date" and re.search(rf"(?<!\w){re.escape(k)}(?!\w)", c.rule, re.I)), key=len, reverse=True):
            days = f.df[column]
            due = [[days.iloc[x] for x in of if days.iloc[x] == days.iloc[x]] for of in rows.of]
            if _folded(values) == _folded([pick(d) if d else None for d in due]):
                return Trace("copy", f"the {'earliest' if pick is min else 'latest'} {column} of the entries behind the row")
            made.faults.append(f"the dates of “{name}” are not the {'earliest' if pick is min else 'latest'} {column} in {f.source}")
            return Trace("not found", "")
    if rows.of:
        put = _put_together(values, f, rows) or _calendar(values, f, rows)
        if put:
            return Trace("copy", put)
    return Trace("text", c.rule or "in words")


def _put_together(values: list[Any], f: Frame, rows: Rows) -> str:
    """The columns whose words make up a text ("HDFC Bank - 501002"), when every row says nothing but its own cells."""
    held = {c: [str(v) for v in f.df[c]] for c in f.kinds}
    used: set[str] = set()
    for v, of in zip(values, rows.of):
        rest = str(v or "")
        for c in sorted(held, key=lambda c: -len(held[c][of[0]])):
            cell = held[c][of[0]]
            if len(cell) > 1 and cell not in ("nan", "None", "NaT") and cell in rest:
                rest = rest.replace(cell, " ", 1)
                used.add(c)
        if re.search(r"\w", rest):
            return ""
    return " and ".join(c for c in f.kinds if c in used) + " as in the file" if used else ""


def _calendar(values: list[Any], f: Frame, rows: Rows) -> str:
    """The date whose month, quarter or year a text names."""
    want = [str(v).casefold() for v in values]
    for c, kind in f.kinds.items():
        if kind != "date":
            continue
        days = pd.to_datetime(f.df[c])
        for said, shape in (("month", "%b-%Y"), ("month", "%B %Y"), ("month", "%Y-%m"), ("month", "%b %Y"), ("month", "%b-%y"), ("month", "%b %y"), ("month", "%B-%Y"), ("month", "%m-%Y"), ("month", "%m/%Y"), ("month", "%B"), ("month", "%b"), ("year", "%Y"), ("day", "%A")):
            if all({str(x).casefold() for x in days.iloc[of].dropna().dt.strftime(shape)} == {w} for w, of in zip(want, rows.of)):
                return f"the {said} of {c}"
        for said, part, shape in (("quarter", "Q-MAR", "Q%q FY%F"), ("financial year", "Y-MAR", "FY%F"), ("quarter", "Q", "%YQ%q")):
            if all({str(p).casefold() for p in days.iloc[of].dropna().dt.to_period(part).dt.strftime(shape)} == {w} for w, of in zip(want, rows.of)):
                return f"the {said} of {c}"
    return ""
