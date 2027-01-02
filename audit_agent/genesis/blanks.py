"""Empty cells, cells that say "No", and figures nobody worked out. No model is asked.

"No", "Nil" and "-" in a cell are answers, not gaps: a register that says "No" under "Returned" has been filled in. ``gaps`` finds the
cells in which nothing stands, ``lacking`` also those that say no, and ``no_is_a_word`` puts a condition right that looks for empty cells
where the file says no. A figure that cannot be worked out is left blank and named (``not_worked_out``); it is never a nil.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd

from audit_agent.genesis import wording
from audit_agent.genesis.evidence import WORDS, Frame, idkey, says_no, words_in

_EMPTY = re.compile(r"\b(?:blank|empty|not filled|unfilled|khaa?li)\b|खाली|ख़ाली", re.I)
_AS_EMPTY = re.compile(r"(?:(?<!\w)[-–—](?!\w)|\bdash(?:es)?\b|\bhyphens?\b|\bnil\b|\bno\b|\bn/?a\b)\W{1,4}(?:\w+\W+){0,3}?(?:as|is|are|means?|ko|matlab)\W+(?:\w+\W+){0,2}?(?:blank|empty|khaa?li|missing)\b", re.I)


def _nothing(v: Any) -> bool:
    return v is None or v is pd.NaT or v != v or isinstance(v, str) and not v.strip()


def gaps(f: Frame, column: str) -> list[int]:
    """The rows in which nothing stands in a column. A cell that says "No", "Nil" or "-" is filled."""
    if column not in f.df:
        return []
    said = words_in(f, column)
    return [n for n, v in enumerate(f.df[column].tolist()) if _nothing(v) and said[n] is None]


def _noes(f: Frame, column: str) -> dict[int, str]:
    """The rows whose cell says that something is not there, with its words. In a column of figures a dash or a "Nil" is the figure nil."""
    figures = f.kinds.get(column) == "number"
    return {n: v for n, v in enumerate(words_in(f, column)) if v is not None and says_no(v) and not (figures and f.df[column].iloc[n] == 0)} if column in f.df else {}


def lacking(f: Frame, column: str) -> list[int]:
    """The rows for which something is not there or not done: the cell is empty, or it says so."""
    return sorted({*gaps(f, column), *_noes(f, column)})


def without(f: Frame, column: str) -> str:
    """The condition for those rows: "Returned is blank", "Returned = 'No'", or both."""
    words = list(dict.fromkeys(_noes(f, column).values()))
    said = f"{column} = {words[0]!r}" if len(words) == 1 else f"{column} in ({', '.join(map(repr, words))})" if words else ""
    return " or ".join(x for x in (f"{column} is blank" if gaps(f, column) or not words else "", said) if x)


def told(f: Frame, column: str) -> str:
    """For the outline of a table: ", 3 empty, 4 “No”"."""
    empty, words = len(gaps(f, column)), list(_noes(f, column).values())
    return (f", {empty} empty" if 0 < empty < len(f.df) else "") + "".join(f", {words.count(w)} “{w}”" for w in list(dict.fromkeys(words))[:2])


def dashes(frames: Sequence[Frame], request: str) -> list[str]:
    """"Treat - as blank": then a dash or a "Nil" in a column of figures is no nil but a gap. Returns what the reply has to say."""
    if not _AS_EMPTY.search(request):
        return []
    out = []
    for f in frames:
        for column in [k for k, kind in f.kinds.items() if kind == "number" and WORDS + k in f.df]:
            rows = [n for n, v in enumerate(words_in(f, column)) if v is not None and says_no(v)]
            if rows:
                f.df[column] = [float("nan") if n in set(rows) else v for n, v in enumerate(f.df[column])]
                f.df[WORDS + column] = pd.Series([None if n in set(rows) else v for n, v in enumerate(f.df[WORDS + column])], dtype="object", index=f.df.index)
                out.append(f"As you asked, {len(rows)} cells under “{column}” of {f.source} that say “-”, “Nil” or “No” are treated as empty.")
    return out


# --------------------------------------------------------------------------------------------------- "is blank" in a plan
def _looked_for(text: str, column: str) -> re.Match[str] | None:
    return re.search(rf"(?<!\w){re.escape(column)}\s*(?:\bis|\bare|=+)\s*(not\s+)?(?:blank|empty|missing|null|none|not filled(?: in)?|''|\"\")(?!\w)", text, re.I)


def keyless_stay(sheet: Any, frames: Sequence[Frame], request: str, some: bool) -> list[str]:
    """A list of accounts limited to "Account No is not blank" loses the accounts nobody gave a number, and with them their amounts: often what
    an auditor looks for. Such a condition is the model's own. It is taken out where it tests the name or number the rows go by and a row it
    shuts out has an amount, unless the user wants ``some`` rows only and speaks of that name. Returns what the reply has to say."""
    from audit_agent.genesis import rules
    if not sheet.only or "or" in sheet.only.casefold().split() or len(sheet.tables) != 1 or (f := next((f for f in frames if f.name in sheet.tables), None)) is None:
        return []
    each, first = idkey(sheet.each_row), next((c for c in sheet.columns if c.how != "leave blank"), None)
    of = idkey(f"{first.source} {first.rule}") if first is not None else ""
    said, parts = idkey(request), " ".join(sheet.only.split()).split(" and ")
    out: list[str] = []
    for column, kind in f.kinds.items():
        key = idkey(column)
        if kind == "number" or kind == "date":               # an amount is no name, and a day often says that something was done
            continue
        empty = set(gaps(f, column)) if key and (key in each or key in of or len(each) > 3 and each.removeprefix("each") in key) else set()
        if not empty or some and key in said or not any(float(f.df[c].iloc[n] or 0) for c, k in f.kinds.items() if k == "number" for n in empty if f.df[c].iloc[n] == f.df[c].iloc[n]):
            continue
        for part in [p for p in parts if key in idkey(p)]:
            met = rules.rows_met(part, f, None, "")
            gone = set(range(len(f.df))) - set(met) if met is not None else set()
            if gone and empty <= gone <= set(lacking(f, column)):
                parts.remove(part)
                sheet.only = " and ".join(parts)
                out.append(f"{len(gone)} rows of {f.source} have no “{column}” but do have amounts. They are in “{sheet.name}” with that cell as it is in the file. Tell me if you want them left out.")
    return out


def no_is_a_word(sheet: Any, plan: Any, frames: Sequence[Frame]) -> None:
    """"Not returned yet" where the file says "No": the condition "Returned is blank" would find nothing. It becomes the test for what stands
    there. When the user asks for empty cells in so many words, only empty cells count, and the reply names the others."""
    for f in (f for f in frames if f.name in sheet.tables):
        for column in f.kinds:
            words = _noes(f, column)
            if words:
                _whole_no(sheet, plan, f, column)
            for of in ([sheet] if words else []) + ([c for c in sheet.columns if c.how == "work out"] if words else []):
                text = of.only if of is sheet else of.rule
                m = _looked_for(text, column)
                if m is None or re.search(rf"(?<!\w){re.escape(column)}\s*(?:=|not in|in)\s*\(?['\"]", text, re.I):
                    continue
                if _EMPTY.search(" ".join([plan.request, *(a.words for a in plan.asks)])):
                    plan.remarks.append(f"{len(words)} cells under “{column}” of {f.source} say “{next(iter(words.values()))}”. That is an answer, so I did not count them as empty.")
                    continue
                held = list(dict.fromkeys(words.values()))
                if m.group(1):
                    new = f"{column} is not blank and {column} not in ({', '.join(map(repr, held))})"
                elif re.search(r"\s+and\s+", text):      # every way of meeting the condition holds one of the two tests
                    ways = re.split(r"\s+or\s+", text)
                    out = [w.replace(m.group(), x) for w in ways for x in (without(f, column).split(" or ") if m.group() in w else [""])]
                    new, m = " or ".join(dict.fromkeys(out)), re.search(re.escape(text), text)
                else:
                    new = without(f, column)
                assert m is not None
                text = text[:m.start()] + new + text[m.end():]
                if of is sheet:
                    sheet.only = text
                else:
                    of.rule = text


# the user names the word itself: "where Checked says No", "'Nil' likha hai"
_THE_WORD = re.compile(r"""["'“‘](?:no|nil|na|n/a|none|-)["'”’]|(?:\bsays?|\bsaid|\bmarked|\bshows?|\breads?|\bis|\bare|\bas|\bequals?|=)\s*(?:no|nil|na|n/a|none|-)\s*(?:$|[.,;?!)]|(?:in|under|and|or|for)\b)|\b(?:no|nil|na)\s+(?:likha|likhi|hai|aaya)\b""", re.I)


def _tests_for_no(text: str, f: Frame, column: str) -> list[str]:
    """The parts of a condition that pick the cells of a column saying "No": "Checked = 'No'", "Checked in ('No', '-')"."""
    found = re.finditer(rf"(?<!\w){re.escape(column)}\s*(?:==?|\bis\b(?!\s+(?:not|in|blank|empty)\b)|\b(?:is\s+)?in\b|\bequals\b)\s*(\([^)]*\)|'[^']*'|\"[^\"]*\"|[^'\"()]+?)(?=\s+(?:and|or)\b|\s*$)", text, re.I)
    return [m.group() for m in found if all(says_no(v.strip().strip("'\"")) for v in m.group(1).strip("()").split(","))]


def _widened(text: str, tests: Sequence[str], f: Frame, column: str) -> str:
    """The same condition with every way in which the column can say that something is not there, the empty cell included."""
    instead = without(f, column).split(" or ")
    ways = [way.replace(test, x) for way in re.split(r"\s+or\s+", text) for test in [next((t for t in tests if t in way), "")] for x in (instead if test else [""])]
    return " or ".join(dict.fromkeys(ways))


def _left_out(text: str, f: Frame, column: str) -> tuple[str, int]:
    """(the condition as it is meant, how many rows it adds) when a condition takes the "No" of a column and passes over its empty cells or its dashes."""
    from audit_agent.genesis import rules
    if not (tests := _tests_for_no(text, f, column)) or " or " in column:
        return "", 0
    wide = _widened(text, tests, f, column)
    now, then = rules.rows_met(text, f, None, ""), rules.rows_met(wide, f, None, "")
    more = len(set(then or []) - set(now or [])) if then is not None and now is not None else len(set(lacking(f, column)) - {n for n, v in _noes(f, column).items() if any(v in t for t in tests)})
    return (wide, more) if more else ("", 0)


def _whole_no(sheet: Any, plan: Any, f: Frame, column: str) -> None:
    """"Not checked" is every row that nobody has marked as checked. Asked for the word "No" itself, only the word counts, and the reply names the others."""
    wide, more = _left_out(sheet.only, f, column) if sheet.only else ("", 0)
    if not more:
        return
    rows = f"In {more} more row{'s' * (more != 1)} of {f.source} “{column}” is empty or says it in another way."
    if _THE_WORD.search(plan.request):
        plan.remarks.append(f"{rows} You asked for the word itself, so {'they are' if more != 1 else 'it is'} not in the table.")
    else:
        sheet.only = wide
        plan.remarks.append(f"{rows} Nothing in the file says that it was done there, so {'they are' if more != 1 else 'it is'} in the table too.")


def looked_past(made: Any, plan: Any) -> list[str]:
    """What is wrong with a table that was made by looking for empty cells where the file says "No"."""
    f = made.main or next(iter(made.frames), None)
    if f is None or _EMPTY.search(" ".join([plan.request, *(a.words for a in plan.asks)])):
        return []
    text = " ; ".join([made.sheet.only, made.none_found, *made.decided.values()])
    out = []
    if not _THE_WORD.search(plan.request):
        for column in f.kinds:
            _, more = _left_out(made.sheet.only or made.decided.get("", ""), f, column) if _noes(f, column) else ("", 0)
            if more:
                out.append(f"“{made.sheet.name}” leaves out {more} rows in which “{column}” is empty or says “no” in another way")
    for column in f.kinds:
        words = _noes(f, column)
        if words and (m := _looked_for(text, column)) is not None and not re.search(rf"(?<!\w){re.escape(column)}\s*(?:=|is|not in|in)\s*\(?['\"]?{re.escape(next(iter(words.values())))}", text, re.I):
            out.append(f"“{made.sheet.name}” looks for {'filled' if m.group(1) else 'empty'} cells under “{column}”, but {len(words)} cells there say “{next(iter(words.values()))}”, which is an answer and not an empty cell")
    return out


# --------------------------------------------------------------------------------------------------- a nil nobody worked out
def _named(rule: str, names: Sequence[str]) -> list[str]:
    out, rest = [], rule
    for name in sorted(names, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", rest, re.I):
            rest = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", rest, flags=re.I)
            out.append(name)
    return out


def as_in_the_file(made: Any) -> dict[tuple[str, int], str]:
    """The words of copied columns of dates and figures: where the register says "No" the copy says "No" too, and is not left empty."""
    f, out = made.main, {}
    if made.table is None or f is None or len(made.rows.of) != len(made.table):
        return {}
    for c in made.sheet.columns:
        if c.how == "copy" and WORDS + c.source in f.df and c.name in made.table:
            said, values = words_in(f, c.source), made.table[c.name].tolist()
            out.update({(c.name, n): said[of[0]] for n, of in enumerate(made.rows.of) if len(of) == 1 and _nothing(values[n]) and said[of[0]] is not None})
    return out


_CONDITION = re.compile(r"\b(?:if|when|where|otherwise|else|whose|blank|empty|count|number of|sum of|total of)\b", re.I)


# words that begin with a capital letter in a rule and name nothing a file would have to hold
_NO_INPUT = frozenset("""sum total number count average mean difference less minus plus add subtract multiply divide divided times percent percentage share if else then otherwise when where yes no
 not nil none blank empty true false and or of the a an each every all for from to by per in on is are days day months month years year date dates period end start_of financial fy as at rs inr max min
 maximum minimum highest lowest first last earliest latest round abs same different agrees differs ok row rows entry entries table file amount value figure figures take use show mark list get work out calculate""".split())


def _needs(rule: str, sheet: Any, frames: Sequence[Frame], said: str) -> list[str]:
    """What a rule takes figures from that no file holds: "End Date" and "Start Date" in a list of machines without either."""
    from audit_agent.genesis.planner import _column
    held = {w[:5] for f in frames for text in (*f.kinds, *f.titles, f.source) for w in wording.split(text)} | {w[:5] for c in sheet.columns for w in wording.split(c.name)} | {w[:5] for w in wording.split(said)}
    held |= {w[:5] for f in frames for k, kind in f.kinds.items() if kind == "text" for v in f.df[k].dropna().astype(str).unique()[:200] for w in wording.split(v)}
    out = []
    for name in re.findall(r"(?<![\w'\"])[A-Z][\w/%]*(?: (?:of |and )?[A-Z0-9][\w/%]*)*(?![\w'\"])", rule):
        words = [w for w in wording.split(name) if w not in _NO_INPUT and len(w) > 1 and not w.isdigit()]
        if name.casefold() in ("end date", "start date") and not any(k.casefold() == name.casefold() for f in frames for k in f.kinds):
            words = [name.split()[0].casefold()]
        if words and not any(w[:5] in held for w in words) and not _column(name, frames):
            out.append(name)
    return list(dict.fromkeys(out))


def _own_way(c: Any, got: Any, sheet: Any, frames: Sequence[Frame], said: str) -> bool:
    """Whether the model alone decided how a figure comes about: its rule names no column, and neither do the words of the user name one of those it took."""
    names = [k for f in frames for k, kind in f.kinds.items() if kind in ("number", "date")]
    taken = _named(got.text, names)
    return got.kind in ("worked out", "share") and bool(taken) and not _named(c.rule, names + [x.name for x in sheet.columns if x is not c and (x.how != "copy" or x.source in names)]) and not any(
        w[:5] in {v[:5] for v in wording.split(f"{c.name} {said}")} for k in taken for w in wording.split(k) if len(w) > 2 and not w.isdigit())


def not_worked_out(made: Any, said: str = "") -> list[str]:
    """Takes the nils out of a finished table that stand for a figure nobody could work out, and says which: a whole column of nil that
    neither the rule nor the files explain, and single rows in which what the rule needs is missing. A blank says that; a nil says something else."""
    table, f = made.table, made.main
    out: list[str] = []
    if table is None or not len(table) or f is None:
        return out
    for c in made.sheet.columns:
        got = made.traces.get(c.name)
        if c.how != "work out" or got is None:
            continue
        values = [v if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool) and v == v else None for v in table[c.name]]
        if not any(v is not None for v in values) or any(isinstance(v, str) and v.strip() for v in table[c.name]):
            continue
        lacks_all = _needs(c.rule, made.sheet, made.frames or [f], said) if c.name in made.written else []
        if lacks_all:                                        # the program went on with something else: that is another figure than the one asked for
            table[c.name] = pd.Series([None] * len(table), dtype=object, index=table.index)
            got.kind, got.text, got.template = "blank", "not worked out", ""
            made.unworked[c.name] = f"it needs {' and '.join(lacks_all)}, which your files do not have"
            continue
        if c.name in made.written and _own_way(c, got, made.sheet, made.frames or [f], said):
            made.part.append(f"“{c.name}” was taken as {got.text}. Neither your message nor the file says that it is worked out like this, so please confirm it")
        if got.kind == "nothing":
            table[c.name] = pd.Series([None] * len(table), dtype=object, index=table.index)
            got.kind, got.text, got.template = "blank", "not worked out", ""
            made.unworked[c.name] = "nothing in the files shows how it comes about"
            out.append(f'The column "{c.name}" is 0 in every row, and neither its rule nor the files show why. A figure that cannot be worked out stays blank and is named in notes; it is never filled with 0. Work it out, or leave it blank.')
            continue
        rule = c.rule + (f" {made.decided[k]}" if (k := next((k for k in made.decided if k and k in c.rule and k != c.name), "")) else "")
        if not made.rows.of or _CONDITION.search(c.rule):
            continue
        dates, figures = _named(rule, [k for k, kind in f.kinds.items() if kind == "date"]), _named(c.rule, [k for k, kind in f.kinds.items() if kind == "number"])
        missing: dict[str, set[int]] = {k: set(gaps(f, k)) | set(_noes(f, k)) for k in dates + figures}
        bad = [n for n, of in enumerate(made.rows.of) if values[n] == 0 and of and (any(set(of) <= missing[k] for k in dates) or bool(figures) and all(set(of) <= missing[k] for k in figures))]
        if bad and len(bad) < len(values):
            lacks = next((k for k in dates if any(set(made.rows.of[n]) <= missing[k] for n in bad)), figures[0] if figures else "")
            table.loc[table.index[bad], c.name] = None
            made.unworked[c.name] = f"{len(bad)} rows have no {lacks}"
            made.part.append(f"“{c.name}” was not worked out for {len(bad)} of {len(values)} rows, because they have no {lacks}. Those cells are left blank")
    return out
