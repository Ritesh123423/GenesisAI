"""Where every figure of a finished table comes from, found again without the program that made it.

A program says what it did, but nobody should have to believe it. This module looks at the finished table and the client's table
side by side and looks for a way from one to the other: this column is that column of the file; this one is the sum of that one
for each customer; this one is the difference of two columns beside it; this one is a share of the total. What is found is worked
out again here from the client's rows, so it also tells which rows of the file stand behind each figure and whether the totals
agree. A column no way is found to is named as such, and the reply does not call the work completed.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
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
    if not np.any(np.nan_to_num(goal)):
        pairs = [(a, b) for a, b in itertools.combinations(terms, 2) if a.named and b.named] or list(itertools.combinations(terms, 2))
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
_ADDED = re.compile(r"%|\bper\s*cent|\bpercent|\bshare\b|\brate\b|\bratio\b|\bdays?\b|\bage\b|\byears?\b|\bprice\b|\bmargin\b", re.I)


# the oldest or the latest date of the entries behind a row says nothing about which entries they are
_FIRST_OR_LAST = re.compile(r"\W*(?:the )?(min|minimum|earliest|oldest|first|max|maximum|latest|newest|last|most recent)\b", re.I)


def trace(made: Any) -> None:
    """Fill ``made.traces`` and add to ``made.faults`` what does not hold."""
    table, frames = made.table, made.frames
    if table is None or not frames:
        return
    planned = {c.name: c for c in made.sheet.columns}
    found: tuple[Frame, Rows] | None = None
    for f in frames:
        rows = rows_behind(table, made.used, f, [k for k, c in planned.items() if not (c.how == "work out" and _FIRST_OR_LAST.match(c.rule))])
        if rows is not None and (found is None or rows.single and not found[1].single):
            found = (f, rows)
            if rows.single:
                break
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
            made.traces[name] = _text_trace(name, values, c, f, rows, made)
            continue
        goal = numbers(values)
        made.traces[name] = got = _figure_trace(name, goal, c, f, rows, terms, constants, made)
        whole_file = made.used is not None and name in made.used and len(rows.taken) == len(f.df)      # worked out for every row before the table was cut
        mine = Term(name, goal, True, got.file_total if got.file_total is not None and got.kind in ("copy", "sum") else float(np.nansum(numbers(made.used[name]))) if whole_file else float("nan"))
        terms.append(mine)
    _bands(made, f, rows)
    for name, got in made.traces.items():
        if got.kind == "not found":
            made.faults.append(f'the figures of “{name}” could not be worked out again from {f.source}')
        if got.kind == "share" and "the rows shown" in got.text and len({n for of in rows.of for n in of}) < len(rows.taken):
            made.faults.append(f'“{name}” is a share of the total of the rows shown only. Work it out over all rows and do not cut the table: that is done afterwards')
    if rows.of and not made.sheet.first:
        shown = {n for of in rows.of for n in of}
        lost = [n for n in rows.taken if n not in shown]
        if lost:
            made.faults.append(f"{len(lost)} of the rows taken in are in no row of the table (row {', '.join(str(int(f.df['_row'].iloc[n])) for n in lost[:6])})")


def _named(rule: str, terms: list[Term]) -> list[Term]:
    said = re.sub(r"\W+", " ", rule.casefold())
    return [Term(t.label, t.values, t.own, t.total, bool(said) and re.sub(r"\W+", " ", t.label.casefold()).strip() in said) for t in terms]


def _figure_trace(name: str, goal: np.ndarray, c: Any, f: Frame, rows: Rows, terms: list[Term], constants: Sequence[float], made: Any) -> Trace:
    by = " and ".join(k for _, k in rows.keys)
    each = f" for each {by}" if by and not rows.single else ""
    paper = float(np.nansum(goal))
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
    dates = _over_time(goal, c, f, rows, made) or _days(goal, f, rows, made)
    if dates:
        return dates
    way = way_to(goal, _named(c.rule, terms), constants)
    if way:
        return Trace(way[2], way[0], way[1])
    if not np.any(np.nan_to_num(goal)):
        return Trace("worked out", "nil in every row")
    return Trace("not found", "")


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
        order = [k for k in f.kinds if k in c.rule] + [k for k in f.kinds if k not in c.rule]
        for source in [k for k in order if f.kinds[k] == "number"]:
            whole = np.nan_to_num(numbers(f.df[source]))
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


def _bands(made: Any, f: Frame, rows: Rows) -> None:
    """Columns that split one figure between them (the ageing bands of a balance): each part was seen in the file, and together
    they must be the whole figure. Checked once more as a sum, since a row put into two bands would look right in each."""
    parts = [n for n, t in made.traces.items() if t.kind in ("part", "not found")]
    if len(parts) < 2 or not rows.of:
        return
    together = np.sum([np.nan_to_num(numbers(made.table[n])) for n in parts], axis=0)
    for source, kind in f.kinds.items():
        if kind != "number":
            continue
        whole = numbers(f.df[source])
        put = np.array([math.fsum(x for x in whole[of] if x == x) for of in rows.of])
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
