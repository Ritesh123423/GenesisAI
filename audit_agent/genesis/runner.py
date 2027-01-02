"""Carries out a plan no ready-made procedure covers: the model writes a short pandas program for each table, and it is run.

The program gets the client's tables already read (numbers are numbers, dates are dates, every row with the row of the file it
came from) and hands back one table. It runs in the sandbox: no network, two minutes, only the uploaded files readable, only the
output folder writable. When it stops with an error, or its table is not the one that was planned, the model gets the words of the
error back and may try again three times; after that the reply says plainly what failed.

The model never writes a figure down: every number comes out of the program, and ``tracing.py`` works each one out again.
"""

from __future__ import annotations

import ast
import json
import pickle
import re
import shutil
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Sequence

import pandas as pd

from audit_agent.genesis import blanks, cash_class, rules, sandbox, tracing, wording
from audit_agent.genesis.evidence import Frame, _show, idkey
from audit_agent.genesis.gateway import Call, Gateway, GatewayError, Outline
from audit_agent.genesis.planner import Plan, Sheet
from audit_agent.genesis.rules import Draft, described

AGAIN = 3                    # times a program is given back with what is wrong with it
REPLY_TOKENS = 1500

SYSTEM = """You write short Python programs with pandas for an auditor. The tables are already loaded as DataFrames called table_1, table_2 and so on. Answer with one Python code block and nothing else: no imports, no comments, no print, no files.

The program sets:
used = the rows of the table that are taken in, before any grouping. Keep all their columns, also "_row".
out = a DataFrame that has the columns asked for, under exactly the names given. Extra columns do no harm.
notes = a list of short sentences on what a row lacks or what had to be assumed; [] when there is nothing.

Rules: never write table_1 = ... and never type a figure, a name or a date from the rows into the program; everything comes from the tables. Colours, sorting and cutting to the first rows are done elsewhere. Text columns hold text or None, number columns floats (blank is NaN), date columns Timestamps (blank is NaT); days between dates: (a - b).dt.days. Conditions over rows: np.where or np.select, with & and | and brackets around each part. period_end is a Timestamp. A column asked for in one row per customer, month and the like needs groupby.

Example. table_1 has Vehicle, Trip Date, Driver, Diesel Cost. Wanted: one row per Vehicle, only trips of May, columns Diesel cost, Long trips cost (Km above 300) and Share of total %.
```python
df = table_1[table_1["Trip Date"].dt.month == 5].copy()
df["Long"] = np.where(df["Km"] > 300, df["Diesel Cost"], 0.0)
used = df
out = df.groupby("Vehicle", as_index=False).agg(**{"Diesel cost": ("Diesel Cost", "sum"), "Long trips cost": ("Long", "sum")})
out["Share of total %"] = out["Diesel cost"] / out["Diesel cost"].sum() * 100
notes = []
```
Example. df is given. Wanted: every trip with a column Kind (long above 300 km, otherwise short).
```python
df["Kind"] = np.where(df["Km"] > 300, "Long", "Short")
used = df
out = df
notes = []
```"""

_LOADER = '''import sys, json, math, traceback
from pathlib import Path
import datetime as dt
import pickle
import warnings
warnings.filterwarnings("ignore")
import numpy as np
import pandas as pd

given = pickle.loads(Path("input/tables.pickle").read_bytes())
space = {"pd": pd, "np": np, "dt": dt, "datetime": dt.datetime, "timedelta": dt.timedelta, "notes": [], "period_end": given["period_end"], **{k: v.copy() for k, v in given["tables"].items()}}
source = Path("program.py").read_text(encoding="utf-8")
try:
    exec(compile(source, "program.py", "exec"), space)
except BaseException as problem:
    lines = source.splitlines()
    where = [f.lineno for f in traceback.extract_tb(problem.__traceback__) if f.filename == "program.py"] or [getattr(problem, "lineno", None)]
    text = lines[where[-1] - 1].strip() if where[-1] and where[-1] <= len(lines) else ""
    print(f"{type(problem).__name__}: {problem}" + (f"\\nin line {where[-1]}: {text}" if text else ""), file=sys.stderr)
    sys.exit(1)


def plain(v):
    if v is None or v is pd.NaT or (isinstance(v, (float, np.floating)) and (math.isnan(v) or math.isinf(v))):
        return None
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date, np.datetime64)):
        return {"date": pd.Timestamp(v).isoformat()}
    if isinstance(v, (pd.Timedelta, dt.timedelta)):
        return v.days
    if isinstance(v, pd.Interval) or isinstance(v, pd.Period):
        return str(v)
    return None if str(v) in ("nan", "NaT", "None", "<NA>") else str(v)


def handed(name):
    t = space.get(name)
    if isinstance(t, pd.Series):
        t = t.to_frame()
    if not isinstance(t, pd.DataFrame):
        return None
    if any(n is not None for n in t.index.names) and not set(t.index.names) & set(map(str, t.columns)):
        t = t.reset_index()
    t.columns = [" ".join(str(x) for x in c if str(x)).strip() if isinstance(c, tuple) else str(c) for c in t.columns]
    return {"columns": list(t.columns), "rows": [[plain(v) for v in row] for row in t.astype(object).itertuples(index=False, name=None)]}


notes = space.get("notes")
said = [*(space.get("remarks") or []), *(notes if isinstance(notes, (list, tuple)) else [notes])]
Path("output/result.json").write_text(json.dumps({"out": handed("out"), "used": handed("used"), "notes": [str(n) for n in said if n]}, allow_nan=False), encoding="utf-8")
'''


@dataclass
class Made:
    """One table of the plan, worked out."""
    sheet: Sheet
    table: pd.DataFrame | None = None        # the planned columns, with "_row" and "_source" where a row is a row of the file
    used: pd.DataFrame | None = None         # the rows of the client's table that were taken in
    frames: list[Frame] = field(default_factory=list)
    main: Frame | None = None                # the client's table the rows were found in
    rows: tracing.Rows = field(default_factory=tracing.Rows)
    period_end: Any = None
    named_end: Any = None                    # the same day where the files or the user name it; None where the program had to take one
    none_found: str = ""                     # the condition the program itself has read; when no row meets it, that is the answer
    plain: list[str] = field(default_factory=list)            # yes/no columns that follow from a rule by itself
    decided: dict[str, str] = field(default_factory=dict)     # the conditions a rule in words was read into; "" holds which rows are wanted
    traces: dict[str, tracing.Trace] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    blank: list[str] = field(default_factory=list)      # columns nobody could fill
    faults: list[str] = field(default_factory=list)     # what is still wrong with it
    error: str = ""                                     # why there is no table at all
    tries: int = 0
    code: str = ""
    seconds: float = 0.0
    answered: dict[str, Any] = field(default_factory=dict)    # what the model said a word or a rule means, so that it is read the same way again
    typed: dict[tuple[str, int], Any] = field(default_factory=dict)     # (column, row of the table) -> a figure the user gave for that place
    written: list[str] = field(default_factory=list)          # columns the model wrote the program for, not the program itself from the rule
    unworked: dict[str, str] = field(default_factory=dict)    # columns with figures nobody could work out -> why; the cells are blank, never nil
    words: dict[tuple[str, int], str] = field(default_factory=dict)     # (column, row of the table) -> "No" or "-" that stands there among dates or figures
    part: list[str] = field(default_factory=list)             # rows of a column that could not be worked out, in words
    settled: set[tuple[str, int]] = field(default_factory=set)          # classes a standard settles until the user says otherwise (cash_class.py)
    asked: dict[tuple[str, int], tuple[str, str]] = field(default_factory=dict)     # of these the ones the user is asked about -> what is asked, and why the cell is blank


class Stopped(Exception):
    """The user pressed Stop."""


# --------------------------------------------------------------------------------------------------- the question
def _wanted(plan: Plan, sheet: Sheet, ends: Any, so_far: Draft | None) -> str:
    lines = [f"REQUEST: {plan.request.strip()[:900]}", "", f'Make the table "{sheet.name}"' + (f", one row per {sheet.each_row}." if sheet.each_row else ".")]
    if sheet.only and not (so_far and "" in so_far.decided):
        lines.append(f"Only these rows: {sheet.only}")
    lines.append(f"period_end is {ends:%Y-%m-%d}." if ends else "period_end is None: the files name no period.")
    if so_far:
        lines += [f"This part of the program has run already; do not repeat it, go on with {so_far.table}:", "```python", so_far.code, "```"]
    if so_far is None or not so_far.single and so_far.table == "df":
        keys = [c for c in sheet.columns if c.how == "copy"]
        if keys:
            lines.append("Columns that name the row or are taken over: " + "; ".join(f'"{c.name}"' + (f' (from "{c.source}")' if c.source != c.name else "") for c in keys))
    lines.append("Work these columns out:")
    lines += [f'- "{c.name}": {c.rule or "work it out"}' for c in (so_far.left if so_far else sheet.columns) if c.how == "work out"]
    lines.append("Then set used, out and notes.")
    return "\n".join(lines)


def program_in(text: str) -> str:
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)(?:```|\Z)", text, re.S)
    return max(blocks, key=len).strip() if blocks else text.strip().strip("`")


# --------------------------------------------------------------------------------------------------- the run
def _value(v: Any) -> Any:
    return pd.Timestamp(v["date"]) if isinstance(v, dict) else v


def _frame(raw: dict[str, Any] | None) -> pd.DataFrame | None:
    if raw is None:
        return None
    return pd.DataFrame([[_value(v) for v in row] for row in raw["rows"]], columns=raw["columns"], dtype=object)


def execute(code: str, frames: Sequence[Frame], files: Sequence[Path], ends: Any) -> tuple[dict[str, Any] | None, str]:
    """(what the program handed back, or None; the error)."""
    try:
        ast.parse(code)
    except SyntaxError as problem:
        return None, f"SyntaxError: {problem.msg} in line {problem.lineno}: {(problem.text or '').strip()}"
    with tempfile.TemporaryDirectory(prefix="program_") as tmp:
        folder = Path(tmp).resolve()
        (folder / "input").mkdir()
        (folder / "output").mkdir()
        for path in files:
            shutil.copyfile(path, folder / "input" / path.name)
        tables = {f"table_{n}": f.df for n, f in enumerate(frames, 1)}
        (folder / "input" / "tables.pickle").write_bytes(pickle.dumps({"tables": tables, "period_end": pd.Timestamp(ends) if ends else None}))
        (folder / "program.py").write_text(code, encoding="utf-8")
        (folder / "run.py").write_text(_LOADER, encoding="utf-8")
        ok, said = sandbox.run("run.py", folder)
        result = folder / "output" / "result.json"
        if not ok or not result.exists():
            return None, said.strip() or "The program stopped without an error message."
        return json.loads(result.read_text(encoding="utf-8")), ""


def _hint(error: str, frames: Sequence[Frame]) -> str:
    """What a wrong column name was probably meant to be."""
    m = re.search(r"KeyError: [\"'\[(]*([^\"'\])\n]+)", error)
    if m:
        names = [f'table_{n}: {", ".join(repr(c) for c in f.kinds)}' for n, f in enumerate(frames, 1)]
        return f"\nThere is no column {m.group(1)!r}. The columns are:\n" + "\n".join(names)
    return ""


_DOWN = re.compile(r"\bdesc|\bhigh|\blarg|\bbig|\bmost\b|\bnew|\blatest|\btop\b|\bdecreas", re.I)
_UP = re.compile(r"\basc|\blow|\bsmall|\bleast\b|\bold|\bearl|\ba\s*(?:to|-)\s*z\b|\bincreas|\balphab", re.I)


def _in_time(values: pd.Series) -> pd.Series | None:
    """Months, quarters and years written as text, as something that sorts in time; None when they are other words."""
    words = values.dropna().astype(str)
    for shape in ("%b-%Y", "%B %Y", "%b %Y", "%Y-%m", "%b-%y"):
        read = pd.to_datetime(words, format=shape, errors="coerce")
        if len(read) and read.notna().all():
            return read.reindex(values.index)
    if len(words) and words.str.fullmatch(r"Q\d FY\d{4}").all():
        return (words.str[-4:] + words.str[:2]).reindex(values.index)
    return None


def _sorted(sheet: Sheet, out: pd.DataFrame, table: pd.DataFrame) -> pd.DataFrame:
    """The rows in the order of the plan, and no more of them than were asked for."""
    said = sheet.order or ("highest first" if sheet.first else "")
    if said and len(out) > 1:
        named = sorted((c for c in out.columns if len(str(c)) > 1 and str(c).casefold() in said.casefold()), key=lambda c: -len(str(c)))
        words = {w for w in wording.split(said) if len(w) > 2} - {"first", "highest", "lowest", "largest", "smallest", "order", "sorted"}
        alike = [c for c in out.columns if words & set(wording.split(str(c)))]
        figures = [c.name for c in sheet.columns if tracing.is_figure(list(out[c.name]))]
        by = (named or [c for c in alike if c in figures] or alike or (figures if _DOWN.search(said) or _UP.search(said) else []))[:1]
        if by:
            down = bool(_DOWN.search(said)) or not _UP.search(said) and by[0] in figures and bool(sheet.first)
            values = out[by[0]]
            timed = None if tracing.is_figure(list(values)) or tracing._day(list(values)) else _in_time(values)
            sizes = tracing.is_figure(list(values)) and down and (bool(sheet.first) or re.search(r"\babs", said, re.I)) and (values < 0).any() and (values > 0).any()
            key = values.abs() if sizes else values if tracing.is_figure(list(values)) or tracing._day(list(values)) else timed if timed is not None else values.astype(str).str.casefold()
            order = pd.Series(list(key), index=out.index).sort_values(ascending=not down, kind="stable", na_position="last").index
            out = out.loc[order].reset_index(drop=True)
    return out.head(sheet.first).reset_index(drop=True) if sheet.first and len(out) > sheet.first else out


def fitted(sheet: Sheet, raw: dict[str, Any], frames: Sequence[Frame], condition: str = "") -> tuple[Made, list[str]]:
    """The table as it was planned, and what is wrong with it in words the model can act on."""
    made = Made(sheet, notes=list(dict.fromkeys(n.strip() for n in raw["notes"] if n.strip()))[:12], frames=list(frames), none_found=condition)
    table, used = _frame(raw["out"]), _frame(raw["used"])
    if table is None:
        return made, ["The program does not set out to a DataFrame."]
    names = {idkey(c): c for c in table.columns}
    absent = []
    keep: dict[str, Any] = {}
    for c in sheet.columns:
        real = c.name if c.name in table.columns else names.get(idkey(c.name)) or (c.source if c.how == "copy" and c.source in table.columns else None)
        if real is None and c.how != "leave blank":
            absent.append(c.name)
        elif c.how == "leave blank":
            keep[c.name] = [None] * len(table)   # nobody has the figure, whatever the program put there
        else:
            keep[c.name] = list(table[real])
    if absent:
        return made, [f"out has no column {', '.join(repr(a) for a in absent)}. It has {', '.join(repr(str(c)) for c in table.columns)}."]
    out = pd.DataFrame(keep, dtype=object)
    for extra in ("_row", "_source"):
        if extra in table.columns:
            out[extra] = list(table[extra])
    made.table, made.used = _sorted(sheet, out, table), used
    wrong = []
    if not len(out) and not made.none_found:
        wrong.append("out has no rows. Check the condition against the values the columns really hold.")
    for c in sheet.columns:
        if c.how == "work out" and len(out) and out[c.name].isna().all():
            wrong.append(f'The column "{c.name}" is empty in every row. Work it out, or say in notes what is missing for it.')
    return made, wrong


def typed_rows(code: str) -> bool:
    """Whether the program writes rows of a table down by itself instead of using the client's."""
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and re.fullmatch(r"table_\d+", t.id) for t in node.targets):
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "DataFrame" and node.args and isinstance(node.args[0], (ast.Dict, ast.List)):
            if sum(isinstance(x, ast.Constant) and x.value not in (None, "", 0) for value in ([*node.args[0].values] if isinstance(node.args[0], ast.Dict) else node.args[0].elts) for x in ast.walk(value)) > 4:
                return True
    return False


def _constants(code: str, allowed: str) -> list[str]:
    """Figures typed into the program that stand neither in the request, the plan nor the files."""
    known = {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", allowed)}
    known |= {x / 100 for x in known} | {x * k for x in known for k in (1e3, 1e5, 1e7)} | {1 + x / 100 for x in known}
    known |= {x + 1 for x in known} | {x - 1 for x in known}
    tree = ast.parse(code)
    edges = {id(x) for node in ast.walk(tree) if isinstance(node, (ast.List, ast.Tuple)) for x in ast.walk(node)}      # "bins=[-10000, 30, 60, 100000]"
    free = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 100, 365, 366, 360, 30, 31, 0.5, 0.01, 1e-6, 1e-9, 1000, float("inf")}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            v = float(node.value)
            if id(node) in edges and re.fullmatch(r"10*|9+", f"{abs(v):.0f}") and abs(v) >= 999:
                continue                                 # an open end of a list of bands, not a figure
            if v not in free and not any(abs(v - k) <= 1e-9 * max(1, abs(k)) for k in known):
                out.append(f"{node.value}")
    return list(dict.fromkeys(out))


def _apart(made: Made) -> int:
    """In how many rows the program and the second reading do not agree."""
    return sum(1 + fault.count("on a second reading") for fault in made.faults)


# the columns that were there already, when the program hands back only some of them
_KEEP = "out = out.join(df[[c for c in df.columns if c not in out.columns]]) if out.index.is_unique and out.index.isin(df.index).all() else out"


def _closed(made: Made) -> Made:
    made.blank = [c.name for c in made.sheet.columns if made.table is not None and len(made.table) and made.table[c.name].isna().all()]
    return made


def _tried(plan: Plan, sheet: Sheet, code: str, frames: Sequence[Frame], files: Sequence[Path], ends: Any, given: str, condition: str = "", written: Sequence[str] = (),
           decided: dict[str, str] | None = None) -> tuple[Made | None, list[str]]:
    """One program, run and held against the plan and the client's rows: (the table, or None; what is wrong)."""
    try:
        if typed_rows(code):
            return None, ["The program writes the rows of a table down by itself. table_1 is loaded already: start from it and never type its values."]
    except SyntaxError:
        pass                                     # said with its line by execute
    raw, error = execute(code, frames, files, ends)
    if raw is None:
        return None, [error + _hint(error, frames)]
    made, wrong = fitted(sheet, raw, frames, condition)
    if made.table is None:
        return None, wrong
    made.period_end, made.named_end = ends, None if plan.assumed_end else ends
    typed = _constants(code, " ".join([plan.request, plan.wants, given, *(c.name + " " + c.rule for c in sheet.columns), sheet.only, *(t for f in frames for t in (*f.titles, *f.kinds))]))
    if typed:
        wrong.append(f"The figure {', '.join(typed)} is typed into the program and stands neither in the request nor in the files. Take it from the tables, or leave the column blank and say so in notes.")
    made.written, made.decided = list(written), dict(decided or {})
    tracing.trace(made)
    wrong += blanks.not_worked_out(made, " ".join([plan.request, given]))
    cash_class.put_right(made, plan.request)
    made.words = blanks.as_in_the_file(made)
    wrong += made.faults
    made.faults = list(wrong)
    return made, wrong


def again(plan: Plan, sheet: Sheet, held: dict[str, Any], shown: Sequence[Frame], files: Sequence[Path], ends: Any) -> Made | None:
    """A table worked out again by the program it was made with, without the model; None when that program no longer gives it."""
    frames = [f for t in sheet.tables for f in shown if f.name == t] or list(shown[:1])
    made, _ = _tried(plan, sheet, held["code"], frames, files, ends, " ".join(held["decided"].values()), held["decided"].get("", ""), held.get("written") or [], held["decided"])
    if made is None:
        return None
    made.decided, made.plain, made.code, made.tries, made.answered = dict(held["decided"]), list(held["plain"]), held["code"], 1, dict(held["answered"])
    made.faults = list(dict.fromkeys([*made.faults, *held["doubts"]]))
    return _closed(made)


# --------------------------------------------------------------------------------------------------- what is put in words
MOST_READ = 9                # rows a second reading looks at
_CLASSES = 8                 # a column of at most so many different words puts the rows into classes


def read_again(plan: Plan, made: Made, gateway: Gateway, engagement_id: str = "") -> dict[str, str]:
    """A column that puts each row into a class has no figure to work out again. So the model is asked once more in another way: not
    for a program, but for the class of each row, one by one. Where the two do not agree the program is wrong or the case is not clear."""
    f, table = made.main, made.table
    wrong: dict[str, str] = {}
    if f is None or table is None or not len(table) or not made.rows.of:
        return {}
    for c in made.sheet.columns:
        got = made.traces.get(c.name)
        if got is None or got.kind != "text":
            continue
        if c.name in made.plain:
            got.kind = "class"
            continue
        held = [str(v) if v is not None and v == v else "(blank)" for v in table[c.name]]
        classes = list(dict.fromkeys([*held, *re.findall(r"'([^']{2,60})'", c.rule)]))
        if len(set(held)) > _CLASSES:
            got.text = f"{got.text} (in words, not checked)"
            continue
        # every class and every different kind of row is looked at, not the first rows of the file
        seen: dict[tuple[str, ...], int] = {}
        texts = [k for k, kind in f.kinds.items() if kind == "text" and f.df[k].nunique() <= _CLASSES]
        for n, of in enumerate(made.rows.of):
            seen.setdefault((held[n], *(str(f.df[t].iloc[of[0]]) for t in texts)), n)
        chosen = sorted([n for n in [*seen.values(), *(n for n in range(len(held)) if n not in set(seen.values()))] if (c.name, n) not in made.settled][:MOST_READ])
        if not chosen:
            continue
        shown = [k for k in f.kinds if k in c.rule or f.kinds[k] in ("text", "date") or len(f.kinds) <= 8][:9]
        lines = []
        for n in chosen:
            row = f.df.iloc[made.rows.of[n][0]]
            said = []
            for k in shown:
                v = row[k]
                far = ""
                if f.kinds[k] == "date" and made.period_end is not None and v == v and v is not None:
                    days = (pd.Timestamp(v) - pd.Timestamp(made.period_end)).days
                    far = f" ({abs(days)} days, about {abs(days) / 30.4:.1f} months, {'after' if days > 0 else 'before'} the period end)"
                said.append(f"{k}: {_show(v)[:40]}{far}")
            others = [f"{x.name}: {_show(table[x.name].iloc[n])[:30]}" for x in made.sheet.columns if x.name != c.name and x.name in c.rule and x.name not in f.kinds]
            lines.append(f"Row {n + 1}: " + "; ".join([*said, *others]))
        masked = Outline([{"headings": shown, "rows": [[_show(f.df[k].iloc[made.rows.of[n][0]]) for k in shown] for n in chosen[:5]]}])
        try:
            second = _judged(c, classes, dict(zip(chosen, lines)), gateway, engagement_id, masked)
            differ = [n for n in chosen if second.get(n, ("", held[n]))[1] != held[n]]
            if differ:                                   # a third look, at the rows the two do not agree on, with both answers side by side
                both = {n: f"{lines[chosen.index(n)]}\n  One reader: “{held[n]}”" + (f" by the tests: {made.decided[c.name]}" if c.name in made.decided else "") + f"\n  Another reader: “{second[n][1]}”, because {second[n][0]}" for n in differ[:6]}
                third = _judged(c, classes, both, gateway, engagement_id, masked)
                differ = [n for n in differ if third.get(n, second[n])[1] != held[n]]
        except GatewayError:
            wrong[c.name] = f"“{c.name}” was not read a second time, so please check it"
            continue
        if differ and c.name in plan.cautions:           # the files cannot settle it, and the reply says why
            made.notes.append(f"“{c.name}” could also be read otherwise for " + "; ".join(f"{_first_of(made, n)} (“{second[n][1]}”)" for n in differ[:5]) + ". Please check.")
            got.text = f"{c.rule or 'in words'} (read twice; not certain for {len(differ)} of {len(chosen)} rows)"
        elif differ:
            wrong[c.name] = f"“{c.name}” is not certain: " + "; ".join(f"{_first_of(made, n)}: “{held[n]}” by the program, “{second[n][1]}” on a second reading" for n in differ[:5])
        else:
            got.text, got.kind = f"{c.rule or 'in words'} (read twice, {len(chosen)} rows)", "class"
    return wrong


def _judged(c: Any, classes: list[str], lines: dict[int, str], gateway: Gateway, engagement_id: str, masked: Outline) -> dict[int, tuple[str, str]]:
    """What the model says each row is, with its reason: row number -> (because, is)."""
    one = {"type": "object", "properties": {"because": {"type": "string", "maxLength": 130}, "is": {"type": "string", "enum": classes}}, "required": ["because", "is"]}
    form = {"type": "object", "properties": {f"row_{n + 1}": one for n in lines}, "required": [f"row_{n + 1}" for n in lines]}
    system = ("Judge each row by the rule, by itself. First because = the words and figures of that row that decide it, held against the limit in the rule, in at most 15 words; then is = the answer that follows from it. "
              "1 month = 30 days, 3 months = 92 days, 1 year = 365 days. JSON in one line, no line breaks.")
    ask = f'Say for every row which "{c.name}" is right.\nRule: {c.rule or c.name}\n\n' + "\n".join(lines.values())
    reply = gateway.ask(Call("check", [{"role": "system", "content": system}, {"role": "user", "content": ask}], engagement_id=engagement_id, timeout=120, prefer_local=False, schema=form, outline=masked,
                             request=c.rule, instruction=system, options={"temperature": 0, "num_predict": 900, "num_ctx": 8192}))
    said = {n: (reply.data or {}).get(f"row_{n + 1}") for n in lines}
    return {n: (str(v.get("because") or ""), str(v["is"])) for n, v in said.items() if isinstance(v, dict) and v.get("is")}


def _first_of(made: Made, n: int) -> str:
    """The words that name a row of the finished table."""
    assert made.table is not None
    return next((str(made.table[c.name].iloc[n])[:50] for c in made.sheet.columns if made.table[c.name].iloc[n] not in (None, "") and not tracing.is_figure([made.table[c.name].iloc[n]])), f"row {n + 1}")


def _summed_beside(frames: Sequence[Frame], sheet: Sheet) -> tuple[Frame, str] | None:
    """One line per project in the first table, many entries per project in the second: the entries are added up before they are put beside
    it. Joined the other way round, the budget would be counted once for every entry."""
    named = {c.source for c in sheet.columns if c.how == "copy"}
    text = " ".join([sheet.only, *(f"{c.source} {c.rule}" for c in sheet.columns)])
    if re.search(r"\b(?:count|number|average|avg|mean|max\w*|min\w*|highest|lowest|latest|oldest) of\b", text, re.I):
        return None
    for a, b, one, two in ((frames[0], frames[1], "table_1", "table_2"), (frames[1], frames[0], "table_2", "table_1")):
        for key in [k for k in named if a.kinds.get(k) in ("text", "id") and b.kinds.get(k) in ("text", "id")]:
            mine, theirs = a.df[key].dropna(), b.df[key].dropna()
            figures = [k for k, kind in b.kinds.items() if kind == "number"]
            others = [k for k in b.kinds if k != key and k not in figures and k not in a.kinds]
            if mine.duplicated().any() or not theirs.duplicated().any() or not set(theirs) <= set(mine) or not figures or set(figures) & set(a.kinds):
                continue
            if any(re.search(rf"(?<!\w){re.escape(k)}(?!\w)", text) for k in others):       # a class or a day of the single entries is needed
                continue
            line = f"df = {one}.merge({two}.groupby({key!r}, as_index=False)[{figures!r}].sum(), on={key!r}, how='left').fillna({ {k: 0 for k in figures}!r})"
            joined = a.df.merge(b.df.groupby(key, as_index=False)[figures].sum(), on=key, how="left").fillna({k: 0 for k in figures})
            return replace(a, df=joined, kinds={**a.kinds, **{k: "number" for k in figures}}), line
    return None


def side_by_side(frames: Sequence[Frame], sheet: Sheet | None = None) -> tuple[Frame, str] | None:
    """Two tables that name the same things (item codes, account numbers) as one, the second beside the first, with the line that puts
    them together; None when they have no such name in common or share other headings."""
    if sheet is not None and (found := _summed_beside(frames, sheet)):
        return found
    for a, b, one, two in ((frames[0], frames[1], "table_1", "table_2"), (frames[1], frames[0], "table_2", "table_1")):
        common = [k for k, kind in a.kinds.items() if kind in ("text", "id") and b.kinds.get(k) in ("text", "id")]
        for key in common:
            mine, theirs = set(a.df[key].dropna()), b.df[key].dropna()
            if theirs.duplicated().any() or not mine or not set(theirs) <= mine:       # what stands in one table only would be lost
                continue
            more = [k for k in b.kinds if k not in a.kinds]
            if not more or any(k != key and b.kinds[k] == "number" for k in b.kinds if k in a.kinds):
                continue
            line = f"df = {one}.merge({two}[{[key, *more]!r}], on={key!r}, how='left')"
            joined = a.df.merge(b.df[[key, *more]], on=key, how="left")
            return replace(a, df=joined, kinds={**a.kinds, **{k: b.kinds[k] for k in more}}), line
    return None


def make_sheet(plan: Plan, sheet: Sheet, shown: Sequence[Frame], files: Sequence[Path], ends: Any, *, gateway: Gateway, engagement_id: str = "", given: str = "", answered: dict[str, Any] | None = None,
               log: Callable[[str], None] = lambda _: None, stopped: Callable[[], bool] = lambda: False) -> Made:
    """Write, run and check the program for one table. The best table so far is kept with what is still wrong with it."""
    by_name = {f.name: f for f in shown}
    frames = [by_name[t] for t in sheet.tables if t in by_name] or list(shown[:1])
    if not frames:
        return Made(sheet, error="none of the files holds a table to work from")
    said = " ".join([plan.request, given, *(t for f in frames for t in (*f.titles, f.source))])
    best: Made | None = None
    answered = dict(answered or {})

    def meaning(word: str, choices: list[str]) -> str:
        key = "count of " + " ".join(sorted({w for w in wording.split(word) if not w.isdigit()} - {"and", "or", "not"}))
        if answered.get(key) not in choices:
            answered[key] = rules.meaning_of(word, choices, plan.request, f=frames[0], gateway=gateway, engagement_id=engagement_id)
        return str(answered[key])

    def drafted(hints: dict[str, str]) -> Draft | None:
        """What follows from the plan by itself; the model only reads rules in words. Two tables at once need a program."""
        beside = side_by_side(frames, sheet) if len(frames) == 2 else None
        if len(frames) != 1 and beside is None:
            return None
        f = beside[0] if beside else frames[0]

        def ask(what: str, rule: str, classes: list[str], more: dict[str, str]) -> tuple[str, str]:
            hint = next((h for name, h in hints.items() if f'"{name}"' in what), "")
            key = "rule " + " | ".join([rule, *classes, *more])
            if hint or key not in answered:
                log(f"Reading the rule “{rule[:80]}”…")
                answered[key] = list(rules.decide(what, rule, classes, f, more, ends, gateway, engagement_id, hint))
            return answered[key][0], answered[key][1]
        flat = sheet
        if beside:                                       # "sum of Amount for the project in Table 2": beside each other it is one table
            names = "|".join(["table[ _]?\\d", "(?:first|second|other) (?:table|sheet|file)", *(re.escape(x.name) for x in frames)])
            flat = replace(sheet, columns=[replace(c, rule=re.sub(rf"\s+(?:in|from|of) (?:the )?(?:{names})(?!\w)", "", c.rule, flags=re.I)) if c.how == "work out" else c for c in sheet.columns])
        if beside and "groupby(" in beside[1]:           # the entries are added up already: "sum of Spent" is the figure that stands there
            flat = replace(sheet, each_row="", columns=[replace(c, rule=re.sub(r"\b(?:the )?(?:sum|total) of (?:all |the )?|\s+(?:for|per|of) (?:the|each|every|that|this) (?:same )?\w+(?: \w+)?$", "", c.rule, flags=re.I))
                                                        if c.how == "work out" and "all rows" not in c.rule else c for c in flat.columns])
        out = rules.draft(flat, f, ends, said, ask, meaning)
        if beside:
            out.lines[0] = beside[1]
        return out

    so_far = drafted({})
    for again in range(2):
        if so_far is None or not so_far.whole:
            break
        if stopped():
            raise Stopped
        code = f"{so_far.code}\n{so_far.end}"
        made, wrong = _tried(plan, sheet, code, frames, files, ends, " ".join([given, *so_far.decided.values()]), so_far.decided.get("", ""), (), so_far.decided)
        if made is None or wrong:
            so_far = None                       # the plan was not read as it was meant: the model writes the whole program
            break
        made.decided, made.plain, made.tries, made.code, made.answered = dict(so_far.decided), so_far.plain, again + 1, code, answered
        log(f'Reading "{sheet.name}" a second time…')
        doubts = read_again(plan, made, gateway, engagement_id)
        made.faults = list(doubts.values())
        if best is None or _apart(made) < _apart(best):
            best = made
        if again or _apart(made) <= 2:          # one row in doubt is for the reader to settle, not for a new set of tests
            return _closed(best)
        so_far = drafted({k: f"The first answer was not right for these rows. {v}" for k, v in doubts.items()})
    if best is not None:
        return _closed(best)
    decided = dict(so_far.decided) if so_far else {}
    given = " ".join([given, *decided.values()])
    wish = _wanted(plan, sheet, ends, so_far)
    task = f"{described(frames)}\n\n{wish}"
    turns: list[dict[str, str]] = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task}]
    masked = Outline([{"headings": list(f.kinds), "rows": [[_show(r[c]) for c in f.kinds] for _, r in f.df.head(5).iterrows()]} for f in frames])
    last = Made(sheet, frames=frames)
    for attempt in range(AGAIN + 1):
        if stopped():
            raise Stopped
        log(f'Writing the program for "{sheet.name}"…' if not attempt else f'"{sheet.name}": correcting the program (try {attempt + 1} of {AGAIN + 1})…')
        try:
            reply = gateway.ask(Call("code", turns, engagement_id=engagement_id, timeout=240, prefer_local=False, outline=masked, request=wish, instruction=SYSTEM,
                                     options={"temperature": 0 if attempt < 2 else 0.4, "num_predict": REPLY_TOKENS, "num_ctx": 8192}))
        except GatewayError as problem:
            last.error = last.error or str(problem)
            break
        code = program_in(reply.text)
        last.tries, last.code, last.seconds = attempt + 1, code, last.seconds + reply.seconds
        if stopped():
            raise Stopped
        log(f'Running the program for "{sheet.name}"…')
        whole = f"{so_far.code}\n{code}\n{_KEEP if so_far.single else ''}" if so_far and not re.match(r"\s*df\s*=\s*table_1\b", code) else code
        mine = [c.name for c in (so_far.left if so_far and whole is not code else sheet.columns) if c.how == "work out"]
        made, wrong = _tried(plan, sheet, whole, frames, files, ends, given, "", mine, decided)
        if made is None:
            last.error = wrong[0]
        else:
            made.decided, made.plain, made.answered = dict(decided), so_far.plain if so_far else [], answered
            if not wrong:
                doubts = read_again(plan, made, gateway, engagement_id)
                wrong = [v for k, v in doubts.items() if k not in decided]      # a rule read into tests is not for the program to put right
                made.faults = [*made.faults, *doubts.values()]
            made.tries, made.code, made.seconds = attempt + 1, whole, last.seconds
            if best is None or len(made.faults) < len(best.faults):
                best = made
        if not wrong:
            break
        turns = [*turns[:2], {"role": "assistant", "content": f"```python\n{code}\n```"}, {"role": "user", "content": "That is not right yet:\n- " + "\n- ".join(w[:700] for w in wrong[:5]) + "\nGive the whole corrected program."}]
    if best is None:
        last.error = last.error or "the program handed back no table"
        return last
    best.tries, best.seconds = last.tries, last.seconds
    return _closed(best)
