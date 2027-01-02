"""Every amount of a finished table is added up once more from the rows of the client's file, each under its own condition.

"Eligible ITC" beside "Total ITC" is wrong when both hold the same sum, and no total of the table shows it: both tie to the file. So each
figure is worked out again from the rows that stand behind its line, with the condition of its own column, whoever wrote the program.
``own_condition`` gives a figure the condition its name speaks of before the table is made; ``differences`` holds the finished table against
the file. What does not agree, or cannot be worked out again, is said, and the reply is Partial. No model is asked.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd

from audit_agent.genesis import wording
from audit_agent.genesis.evidence import Frame, idkey, says_no

MOST_CLASSES = 12                                          # a column of more different words names things, not classes
CENT = 0.011


def _frame(sheet: Any, frames: Sequence[Frame]) -> Frame | None:
    return next((f for f in frames if f.name in sheet.tables), None)


def _said(text: str) -> set[str]:
    from audit_agent.genesis import checker
    return {checker._stem(w) for w in wording.split(text)}


def _sum_of(rule: str, f: Frame) -> tuple[str, str, str] | None:
    """(how, column, condition) of "sum of Amount where Mode = 'Cash'" and "count where …"; None when it is no such figure."""
    from audit_agent.genesis import groups, rules
    whole = groups._FIGURE.fullmatch(rule)
    bare, test = (rule[:whole.start("test")], whole["test"].strip()) if whole else (rule, "")
    words = bare.split()
    bare = " ".join(words[:-1] if whole else words)        # without "where"
    how = next((rules._TAKE[w] for w in bare.casefold().split() if w in rules._TAKE), "")
    if how == "count":
        return how, "", test
    taken = rules._TAKEN.fullmatch(bare.strip())
    column = next((c for c, kind in f.kinds.items() if taken and kind == "number" and idkey(c) == idkey(taken.group(2))), "")
    return (rules._TAKE[taken.group(1).casefold()], column, test) if taken and column else None


def _class_named(name: str, f: Frame, apart_from: str) -> tuple[str, str]:
    """(column, cell) of the class of rows the name of a figure speaks of: "Eligible ITC" where the file has a column "Eligible" with Yes and No, or
    one with "Eligible" and "Blocked" in it. ``apart_from``: words that say something else, such as the column the figure comes from."""
    mine = _said(name) - _said(apart_from)
    found = []
    for c, kind in f.kinds.items():
        if kind not in ("text", "id") or c not in f.df or not mine:
            continue
        cells = [str(v) for v in f.df[c].dropna().unique()]
        if not 1 < len(cells) <= MOST_CLASSES:
            continue
        no = [v for v in cells if says_no(v)]
        if len(cells) == 2 and len(no) == 1:               # yes and no: the heading names the class
            if _said(c) <= mine:
                found.append((c, next(v for v in cells if v not in no)))
            continue
        found += [(c, v) for v in cells if (words := _said(v)) and words <= mine]
    return found[0] if len(found) == 1 else ("", "")


def own_condition(sheet: Any, plan: Any, frames: Sequence[Frame]) -> None:
    """Gives a figure whose name speaks of a class of rows the condition of that class, when neither its rule nor the sheet has one."""
    f = _frame(sheet, frames)
    if f is None or len(sheet.tables) != 1:
        return
    for c in sheet.columns:
        rule = f"sum of {c.source}" if c.how == "copy" and f.kinds.get(c.source) == "number" else c.rule if c.how == "work out" else ""
        read = _sum_of(rule, f) if rule else None
        if read is None or read[2]:
            continue
        column, cell = _class_named(c.name, f, f"{read[1]} {' '.join(k for k, kind in f.kinds.items() if kind == 'number')}")
        if not column or idkey(column) in idkey(sheet.only) or any(x.how == "copy" and x.source == column and idkey(x.name) in idkey(sheet.each_row) for x in sheet.columns):
            continue
        if c.how == "copy":
            c.how, c.rule, c.source = "work out", f"if {column} = '{cell}' then {c.source} else 0", ""
        else:
            c.rule = f"{rule.rstrip('. ')} where {column} = '{cell}'"
        told = f"“{c.name}” holds only the rows where {column} is {cell}."
        if told not in plan.remarks:
            plan.remarks.append(told)


def _again(how: str, values: np.ndarray, count: int) -> float:
    values = values[~np.isnan(values)]
    if how == "count":
        return float(count)
    if not len(values):
        return 0.0 if how == "sum" else float("nan")
    return float({"sum": np.sum, "mean": np.mean, "min": np.min, "max": np.max}[how](values))


def behind(made: Any, f: Frame, ends: Any) -> list[list[int]]:
    """The rows of the file behind each row of the table: those that carry its names and meet the condition of the sheet, found anew; where the
    table has no such names, the ones it says itself."""
    from audit_agent.genesis import rules
    sheet, table = made.sheet, made.table
    keys = rules._keys(sheet, f)
    held = made.rows.of if len(made.rows.of) == len(table) else []
    each = rules._of_the_groups(sheet, f)[1] if sheet.only and rules.adds_up(sheet, f) else sheet.only     # a limit on the total of a line takes out whole lines
    met = rules.rows_met(each, f, ends, each) if each else range(len(f.df))
    if not keys or met is None or any(k.how != "copy" or k.name not in table for k in keys[0]):
        return held
    where: dict[tuple[str, ...], list[int]] = {}
    columns = [[idkey(str(v)) for v in f.df[k.source]] for k in keys[0]]
    for n in met:
        where.setdefault(tuple(c[n] for c in columns), []).append(n)
    found = [where.get(tuple(idkey(str(table[k.name].iloc[n])) for k in keys[0]), []) for n in range(len(table))]
    return found if all(found) else held


def differences(made: Any, ends: Any, frames: Sequence[Frame] = ()) -> list[str]:
    """The figures of a finished table that do not come out again from the client's file under the condition of their column."""
    from audit_agent.genesis import groups, rules
    sheet, table = made.sheet, made.table
    f = made.main or _frame(sheet, [*made.frames, *frames])
    if table is None or not len(table) or f is None or len(sheet.tables) != 1:
        return []
    of_lines, out = behind(made, f, ends), []
    if not of_lines:
        return []
    for c in sheet.columns:
        if c.how != "work out" or c.name not in table or not any(groups._is_figure(v) for v in table[c.name]) or c.name in made.unworked:
            continue
        read, line = _sum_of(c.rule, f), ""
        if read is not None:
            how, source, test = read
            met = groups._rows(test, sheet, f, ends) if test else set(range(len(f.df)))
            if met is None:
                out.append(f"“{c.name}” in “{sheet.name}” was not added up a second time, because I could not read its condition “{test}” against your file by myself. Please compare it")
                continue
            figures = pd.to_numeric(f.df[source], errors="coerce").to_numpy(dtype=float) if source else np.zeros(len(f.df))
            again = [_again(how, figures[[n for n in of if n in met]] if of else np.array([]), sum(n in met for n in of)) for of in of_lines]
            line = f"where {test}" if test else "from all rows of its line"
        else:
            code, gives = rules.either(c.rule, dict(f.kinds), f, ends, c.rule)
            if not code or gives != "number" or any(len(of) != 1 for of in of_lines):
                continue                                   # worked out from other columns of the table: these are checked themselves
            try:
                each = pd.to_numeric(pd.Series(eval(code, {"__builtins__": {"abs": abs, "str": str}}, {"df": f.df, "pd": pd, "np": np, "period_end": ends})), errors="coerce")  # noqa: S307  # written by either() from the headings of the table
            except Exception:  # noqa: BLE001  # a column the table itself works out
                continue
            again, line = [float(each.iloc[of[0]]) for of in of_lines], f"by its rule “{c.rule}”"
        wrong = [(n, x, y) for n, (x, y) in enumerate(zip(table[c.name], again)) if (y == y and abs(y) > CENT if not groups._is_figure(x) else y != y or abs(float(x) - y) > CENT)]
        if wrong:
            n, x, y = wrong[0]
            name = next((str(table[k.name].iloc[n]) for k in sheet.columns if k.how == "copy" and k.name in table and isinstance(table[k.name].iloc[n], str)), f"row {n + 1}")
            out.append(f"“{c.name}” in “{sheet.name}” does not agree with your file in {len(wrong)} of {len(table)} rows when it is added up again {line}: for {name} the table shows {x if groups._is_figure(x) else 'nothing'}, the file gives {y:,.2f}")
    return out
