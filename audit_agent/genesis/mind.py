"""The central intelligence: takes an assignment it was not programmed for, and works it through as a colleague would.

understand -> plan -> do one step at a time -> look at the result -> have it re-done independently -> re-plan -> conclude

Division of work. The evidence map (evidence.py) finds the facts and the links without a model. The model makes the small
decisions that need judgement: what is asked, which test a rule calls for, what a program for one step should say. Every
figure and every exception comes out of a program that ran on the client's own rows, and counts as a finding only when a
second program, written without seeing the first, comes to the same. No assignment, account or rule is named in this file.
"""

from __future__ import annotations

import ast
import datetime as dt
import json
import math
import pickle
import re
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from audit_agent.agent.context_budget import estimate_request, estimate_tokens, fit_lines
from audit_agent.genesis import desk as desk_module
from audit_agent.genesis import knowledge
from audit_agent.genesis.contracts import AgentResult, Status, TaskContract
from audit_agent.genesis.engine import History
from audit_agent.genesis.evidence import ID_WORD, Evidence, binding, idkey, naming_column, plain_numbers
from audit_agent.genesis.gateway import MAX_CONTEXT, Call, Gateway, GatewayError

CONTEXT = MAX_CONTEXT
BUDGET_SECONDS = 900      # after this no new step is started; what was not done is said
REPAIRS = 2               # times a program is given back with what is wrong with it
MOST_STEPS = 12

SYSTEM = """You are a senior audit and accounting professional who works through assignments by writing short Python programs.

The client's tables are ready as pandas DataFrames, under the names in the evidence below. Column names are exactly as quoted there.
Dates are real dates (compare with pd.Timestamp("2025-03-31")), numbers are numbers, blanks are NaN. "_row" is the Excel row.
Total rows are already left out. Tables that belong together are ALREADY JOINED: each table also has the columns of the tables it
links to, named "other_table: Column", and "other_table: found" (True or False). Never merge, never import, never read a file.

Ready to use: pd, np, and
  answer("name of the figure", number)     report a figure that was asked for
  answer_each(df, item="Column", amount="Column", label="name of the figure")    report a figure asked for each party, branch, asset ...
  schedule(df, "title")                    keep a table as the working
  limitation("text")                       something needed is not in the files
  differs(a, b), same(a, b)                compare two amounts or two texts, ignoring rounding, case and punctuation
  idkey(x)                                 one form of a code or name, for matching
  items_in(cell, ";")                      the set of items in a cell that holds a list
  records(df)                              the rows one by one, as dictionaries; a blank is None

Take every number, limit, rate and date from the evidence. Never invent one. Never type client rows into a program."""


def _str(limit: int = 400) -> dict[str, Any]:
    return {"type": "string", "maxLength": limit}


# ------------------------------------------------------------------------------------- what a run is
@dataclass
class Step:
    id: str
    kind: str                          # figure | test
    question: str
    table: str = ""
    others: list[str] = field(default_factory=list)
    basis: list[str] = field(default_factory=list)   # rules, links, leads and method notes it rests on
    item: str = ""                     # the column that names an exception
    how: str = ""
    figures: list[str] = field(default_factory=list)
    per: dict[str, str] = field(default_factory=dict)   # figure -> the column with one figure for each of its values
    steps_on_the_way: list[str] = field(default_factory=list)   # figures shown when confirmed, but not what the user asked for
    after: dict[str, str] = field(default_factory=dict)  # the figures worked out before this one, with what they mean
    later: list[str] = field(default_factory=list)       # the figures worked out after this one
    status: Status = Status.PENDING
    workings: list[dict[str, Any]] = field(default_factory=list)   # {"code", "result", "by", "attempts", "problem"}
    answers: list[dict[str, Any]] = field(default_factory=list)
    exceptions: list[dict[str, Any]] = field(default_factory=list)
    disputed: list[dict[str, Any]] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    tested: int = 0
    note: str = ""

    @property
    def wanted(self) -> list[str]:
        return [n for n in self.figures if n not in self.steps_on_the_way] or self.figures

    def contract(self, engagement_id: str) -> TaskContract:
        """The step in the form every agent's task is recorded in."""
        return TaskContract("central", self.question, engagement_id, evidence=[self.table, *self.others],
                            inputs={"basis": self.basis, "method": self.how, "kind": self.kind},
                            expected_output=", ".join(self.figures) or f"exceptions named by {self.item}",
                            verification=["a second working, written without seeing the first, gives the same result"],
                            task_id=self.id, status=self.status)


@dataclass
class Done:
    status: str = Status.UNRESOLVED.value
    reply: str = ""
    objective: str = ""
    understanding: dict[str, Any] = field(default_factory=dict)
    steps: list[Step] = field(default_factory=list)
    answers: list[dict[str, Any]] = field(default_factory=list)
    on_the_way: list[dict[str, Any]] = field(default_factory=list)   # amounts between the files and the figures, on which two workings agree
    exceptions: list[dict[str, Any]] = field(default_factory=list)
    disputed: list[dict[str, Any]] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    not_needed: list[dict[str, str]] = field(default_factory=list)
    methods: list[str] = field(default_factory=list)
    rules: list[Any] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    workpaper: Path | None = None
    model: str = ""
    run_id: str = ""
    seconds: float = 0.0
    calls: int = 0
    error: str = ""

    def trace(self) -> dict[str, Any]:
        return {"status": self.status, "understanding": self.understanding, "seconds": self.seconds, "calls": self.calls, "model": self.model,
                "error": self.error, "answers": self.answers, "on_the_way": self.on_the_way, "limitations": self.limitations, "not_needed": self.not_needed,
                "steps": [{**{k: getattr(s, k) for k in ("id", "kind", "question", "table", "others", "basis", "item", "how", "figures",
                                                          "steps_on_the_way", "answers", "disputed", "limitations", "tested", "note")},
                           "status": s.status.value, "exceptions": [e["item"] for e in s.exceptions],
                           "workings": [{"by": w["by"], "attempts": w["attempts"], "problem": w["problem"], "sent_back": w.get("sent_back", []), "code": w["code"],
                                         "found": _brief(w["result"])} for w in s.workings]} for s in self.steps]}


def _brief(result: dict[str, Any] | None) -> str:
    if not result:
        return "nothing"
    return "; ".join([f"{a['label']} = {a['value']}" for a in result["answers"]]
                     + [f"{x['label']} {x['item']} = {x['value']:,.2f}" for x in result.get("each", [])[:8]]
                     + [f"{len(result['flags'])} raised: {', '.join(f['item'] for f in result['flags'][:12])}"] + result["limitations"])[:500]


# --------------------------------------------------------------------------------- the critic (no model)
_FREE = {0.0, 1.0, 2.0, 100.0, 12.0, 365.0, 1000.0, 100000.0, 10000000.0, 0.01, 0.5, -1.0, 24.0, 7.0}
_WORDS = {"once": 1, "twice": 2, "double": 2, "half": .5, "thrice": 3, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
          "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "sixty": 60, "ninety": 90,
          "quarter": .25, "hundred": 100}


def slab_rates(rule: str) -> list[float]:
    """The rates of a sentence that gives one rate for the first part of an amount and another for the next."""
    rates = [float(x) / 100 for x in re.findall(r"(\d+(?:\.\d+)?)\s*(?:%|per\s?cent)", rule, re.I)]
    return rates if len(rates) > 1 and re.search(r"\b(first|next|above|beyond|exceed\w*|slab|tier|balance|remaining|thereafter)\b", rule, re.I) else []


def known_numbers(text: str) -> set[float]:
    """Every number the evidence, the request or the notes state, with the forms a program may use it in (10% -> 0.1, 1.1, 0.9)."""
    found = set(_FREE)
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", text):
        try:
            value = float(m.group().replace(",", ""))
        except ValueError:
            continue
        after = text[m.end():m.end() + 12].casefold()
        forms = {value}
        for word, scale in (("lakh", 1e5), ("lac", 1e5), ("crore", 1e7), ("cr", 1e7), ("thousand", 1e3), ("million", 1e6), ("k", 1e3)):
            if re.match(rf"\s*{word}s?\b", after):
                forms.add(value * scale)
        if value <= 100:
            forms |= {value / 100, 1 + value / 100, 1 - value / 100}
        found |= {round(f, 6) for f in forms}
    for hour, half in re.findall(r"\b(\d{1,2})(?:[.:]\d{2})?\s*([ap])\.?m\b", text, re.I):   # 3.00 pm is 15 on a clock of 24 hours
        found.add(float(int(hour) % 12 + (12 if half.casefold() == "p" else 0)))
    for word, value in _WORDS.items():
        if re.search(rf"\b{word}\b", text, re.I):
            found.add(float(value))
    return found


GIVEN = {n for n in desk_module.__all__ if callable(getattr(desk_module, n)) and not n.startswith("_")}   # what a program may call, and not define anew


_UNITS = {"weight": {"kg": 1.0, "kgs": 1.0, "kilogram": 1.0, "kilograms": 1.0, "mt": 1000.0, "tonne": 1000.0, "tonnes": 1000.0, "ton": 1000.0, "tons": 1000.0,
                     "quintal": 100.0, "quintals": 100.0, "qtl": 100.0, "gm": 0.001, "gms": 0.001, "gram": 0.001, "grams": 0.001},
          "time": {"hours": 60.0, "hour": 60.0, "hrs": 60.0, "hr": 60.0, "minutes": 1.0, "minute": 1.0, "mins": 1.0, "min": 1.0},
          "volume": {"litre": 1.0, "litres": 1.0, "liter": 1.0, "liters": 1.0, "ltr": 1.0, "ltrs": 1.0, "ml": 0.001, "kl": 1000.0},
          "money": {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7, "rs": 1.0, "inr": 1.0}}


def unit_of(column: str) -> tuple[str, str, float] | None:
    """The unit a heading names: ("weight", "MT", 1000). A rate per unit has none of its own."""
    own = column.split(": ")[-1]
    found = []
    for m in re.finditer(r"[A-Za-z]+", own):
        for kind, names in _UNITS.items():
            if m.group().casefold() in names:
                if re.search(r"(?:\bper|/)\s*$", own[:m.start()], re.I):
                    return None
                found.append((kind, m.group(), names[m.group().casefold()]))
    return max(found, key=lambda x: x[2]) if found and len({f[0] for f in found}) == 1 else None


def mixed_units(tree: ast.AST) -> list[str]:
    """Amounts in different units (tonnes and kilograms, hours and minutes) held against each other or added up as they stand."""
    named: dict[str, Any] = {}

    def number(node: ast.AST) -> bool:
        return all(isinstance(x, (ast.Constant, ast.BinOp, ast.UnaryOp, ast.operator, ast.unaryop)) for x in ast.walk(node))

    def unit(node: ast.AST) -> Any:
        if isinstance(node, ast.Subscript):
            return (*u, node.slice.value) if (c := _column_of(node)) and (u := unit_of(c)) else None
        if isinstance(node, ast.Name):
            return named.get(node.id)
        if isinstance(node, ast.UnaryOp):
            return unit(node.operand)
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, (ast.Add, ast.Sub)):
                return unit(node.left) or unit(node.right)
            for one, other in ((node.left, node.right), (node.right, node.left)):
                if number(other) and unit(one):
                    # a factor near one is an allowance; any other factor may be the conversion
                    values = [x.value for x in ast.walk(other) if isinstance(x, ast.Constant) and isinstance(x.value, (int, float))]
                    return unit(one) if values and all(v <= 2 for v in values) and max(values) >= 0.5 else None
            return None
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in ("sum", "fillna", "abs", "round", "max", "min", "mean"):
                return unit(node.func.value)
            return unit(node.args[0]) if getattr(node.func, "id", "") in ("abs", "round", "float", "sum") and node.args else None
        return None

    out = []
    for node in sorted((n for n in ast.walk(tree) if hasattr(n, "lineno")), key=lambda n: (n.lineno, not isinstance(n, ast.Assign))):
        pairs: list[tuple[ast.AST, ast.AST]] = []
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            named[node.targets[0].id] = unit(node.value)
        elif isinstance(node, ast.Compare) and len(node.comparators) == 1:
            pairs = [(node.left, node.comparators[0])]
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            pairs = [(node.left, node.right)]
        elif isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("differs", "same", "above", "below") and len(node.args) == 2:
            pairs = [(node.args[0], node.args[1])]
        for a, b in ((unit(x), unit(y)) for x, y in pairs):
            if a and b and a[0] == b[0] and a[2] != b[2]:
                big, small = (a, b) if a[2] > b[2] else (b, a)
                out.append(f'"{big[3]}" is in {big[1]} and "{small[3]}" is in {small[1]}: 1 {big[1]} is {big[2] / small[2]:,.10g} {small[1]}. '
                           "Bring both to one unit before they are held against each other or added up.")
    return list(dict.fromkeys(out))[:2]


def with_given(code: str) -> str:
    """The program without its own copies of the functions it was given: the tested ones are the ones that run."""
    try:
        own = [n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.FunctionDef) and n.name in GIVEN]
    except SyntaxError:
        return code
    lines = code.split("\n")
    for n in own:
        for i in range(n.lineno - 1, n.end_lineno):
            lines[i] = None if i > n.lineno - 1 else " " * n.col_offset + f"pass  # {n.name}() is the given one"
    return "\n".join(x for x in lines if x is not None)


def check_program(code: str, tables: dict[str, pd.DataFrame], known: set[float]) -> list[str]:
    """What can be seen to be wrong with a program before it runs: invented constants, columns or values that do not exist."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"The program is not valid Python: line {exc.lineno}: {exc.msg}"]
    faults = []
    sums = {a + b for a in known if 0 < a < 1000 and float(a).is_integer() for b in (1.0, -1.0)}
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "by_slab"):
        ends = [float(c.value) for c in ast.walk(call) if isinstance(c, ast.Constant) and isinstance(c.value, (int, float)) and c.value >= 1]
        sums |= {a + b for a in ends for b in known if b >= 1}   # "the next 150" after 200 ends at 350, which no document says
    days = {id(c) for n in ast.walk(tree) if isinstance(n, (ast.Compare, ast.Call))
            and any(isinstance(x, ast.Attribute) and x.attr in ("weekday", "isoweekday", "dayofweek", "day_of_week") for x in ast.walk(n))
            for c in ast.walk(n) if isinstance(c, ast.Constant) and c.value in range(8)}   # Saturday is 5: the calendar, not an invention
    faults += mixed_units(tree)
    for node in ast.walk(tree):
        if id(node) in days:
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if any(n.split(".")[0] not in {"pandas", "numpy", "math", "datetime", "re", "collections", "itertools", "desk"} for n in names):
                faults.append(f"Import nothing: {', '.join(names)} is not available.")
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            value = float(node.value)
            if abs(value) > 1e-9 and round(abs(value), 6) not in known and round(abs(value), 6) not in sums and abs(value) >= 0.001:
                near = next((k for k in sorted(known, reverse=True) if k >= 10 and idkey(f"{k:.10g}").rstrip("0") == idkey(f"{abs(value):.10g}").rstrip("0")), None)
                faults.append(f"The number {node.value} in line {node.lineno} is not in the evidence or the request. "
                              + (f"The evidence says {near:.10g}." if near else "Take it from there, or work it out from the tables."))
        if isinstance(node, ast.Compare) and len(node.comparators) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq, ast.In)):
            left, right = node.left, node.comparators[0]
            column = _column_of(left)
            if column and isinstance(right, ast.Constant) and isinstance(right.value, str):
                faults += _absent(column, [right.value], tables, node.lineno)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "isin" and node.args:
            column = _column_of(node.func.value)
            if column and isinstance(node.args[0], (ast.List, ast.Tuple, ast.Set)):
                faults += _absent(column, [e.value for e in node.args[0].elts if isinstance(e, ast.Constant) and isinstance(e.value, str)],
                                  tables, node.lineno)
    return list(dict.fromkeys(faults))[:5]


def _column_of(node: ast.AST) -> str:
    """The column a comparison reads: df["Status"], row["Status"], df["Status"].str.lower() is left alone."""
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
        return node.slice.value
    return ""


def _absent(column: str, values: list[str], tables: dict[str, pd.DataFrame], line: int) -> list[str]:
    """Values compared with a column that never holds any of them: the comparison would silently find nothing."""
    held: set[str] = set()
    for t in tables.values():
        if column in t.columns and not pd.api.types.is_numeric_dtype(t[column]) and not pd.api.types.is_datetime64_any_dtype(t[column]):
            held |= {str(v) for v in t[column].dropna().unique()}
    if not held or not values or any(v in held for v in values):
        return []
    shown = ", ".join(sorted(held)[:12])
    return [f'Line {line}: "{column}" never holds {", ".join(map(repr, values[:4]))}. It holds: {shown}.']


_ASKS_AMOUNT = re.compile(r"\b(?:how\s+(?:much|many)|totals?|amounts?|sum|figures?|value|worth|net|gross|balance|calculat\w*|comput\w*|work(?:ed)?\s+out|"
                          r"determine|quantif\w*|estimate|restat\w*|revalu\w*|owed?|payable|receivable|liabilit\w*|provision|gain|loss|excess|"
                          r"shortfall|impact|effect|percentage|rate|count|number\s+of)\b", re.I)


# -------------------------------------------------------------------------------------------- the work
class Mind:
    def __init__(self, gateway: Gateway, model: str, *, engagement_id: str = "", log: Callable[[str], None] = lambda s: None,
                 history: History | None = None, cancelled: Callable[[], bool] = lambda: False, budget: float = BUDGET_SECONDS):
        self.gateway, self.model, self.engagement_id, self.log = gateway, model, engagement_id, log
        self.history, self.cancelled = history, cancelled
        self.deadline = time.monotonic() + budget
        self.calls = 0
        self.system = SYSTEM
        self.evidence: Evidence
        self.tables: dict[str, pd.DataFrame] = {}
        self.known: set[float] = set()
        self.sure: dict[str, Any] = {}     # figures confirmed so far: name -> amount, or name -> {party: amount}
        self.request = ""
        self.methods: list[knowledge.Note] = []

    # ------------------------------------------------------------------ talking to the model
    def _ask(self, user: str | list[dict[str, str]], schema: dict[str, Any] | None = None, *, temperature: float = 0.1, most: int = 900) -> Any:
        turns = [{"role": "user", "content": user}] if isinstance(user, str) else user
        self.calls += 1
        room = CONTEXT - most - 250 - estimate_request(turns)  # what the evidence may take of the window
        system = self.system if estimate_tokens(self.system) <= room else fit_lines(self.system, max(600, room))[0]
        reply = self.gateway.ask(Call(role="code", messages=[{"role": "system", "content": system}, *turns], schema=schema,
                                      engagement_id=self.engagement_id, model=self.model, timeout=300, retries=1,
                                      options={"num_ctx": CONTEXT, "temperature": temperature, "num_predict": most, "keep_alive": "5m"}))
        return reply.data if schema else reply.text

    def _time_left(self) -> bool:
        return time.monotonic() < self.deadline and not self.cancelled()

    # ------------------------------------------------------------------ understand
    def understand(self) -> dict[str, Any]:
        each = [f"{n}.{c}" for n, f in self.evidence.frames.items() for c, k in f.kinds.items() if k == "text" and f.df[c].nunique() > 1]
        rules = [x.id for x in self._bearing()] + [f"M{n}" for n in range(1, len(self.methods) + 1)]
        rests = {"rules": {"type": "array", "maxItems": 4, "items": {"type": "string", "enum": rules}}} if rules else {}
        schema = {"type": "object", "required": ["objective", "find_exceptions", "figures", "missing"], "properties": {
            "objective": _str(300),
            "find_exceptions": {"type": "boolean"},
            "figures": {"type": "array", "maxItems": 6, "items": {"type": "object", "required": ["name", "meaning", *rests, "role", "for_each"], "properties": {
                "name": _str(80), "meaning": _str(300), **rests, "role": {"type": "string", "enum": ["what the user wants to know", "a step on the way"]},
                "for_each": {"type": "string", "enum": ["one amount", *each]}}}},
            "missing": {"type": "array", "maxItems": 4, "items": _str(200)}}}
        said = self._ask(
            f"THE ASSIGNMENT, in the user's words:\n\"{self.request}\"\n\nSay what is being asked, before any work.\n"
            "- objective: the assignment in one plain sentence.\n"
            "- find_exceptions: true when the user wants records checked, verified, reviewed or gone through for what is wrong, "
            "missing or not allowed. false when only an amount has to be worked out.\n"
            "- figures: every amount or count the user asks for by name or in effect, each once and never the same amount under two names. When the user asks what is owed, payable, due or to be booked, "
            "the last figure is what remains after every advance, deduction, cap or adjustment the documents name, and the amounts "
            "the documents define on the way to it come before it. A total the user wants confirmed is the total of the column as recorded; "
            "whether single records are right is tested apart from it. Leave empty when no amount is asked for.\n"
            "- meaning: how it is worked out, in words: from which columns or earlier figures, at what rate or limit, what is added and what is "
            "taken away. Saying the name again is no meaning.\n"
            + ("- rules: the rules of the documents (R) and the method notes (M) that this one amount is worked out from. A rule that only "
               "changes a later amount belongs to that later amount.\n" if rules else "") +
            "- role: \"a step on the way\" for an amount that only leads to what the user wants to know.\n"
            "- for_each: \"one amount\", unless the user wants the figure separately for each party, person, branch, asset and so on; then "
            "the column that names them.\n"
            "- missing: what the work needs that is in none of the tables or documents. Leave empty when nothing is missing.", schema)
        if said["find_exceptions"] and not _ASKS_AMOUNT.search(self.request):
            said["figures"] = []  # a review that asks for no amount is not given one
        seen, figures = set(), []
        for f in said["figures"]:
            if idkey(f["name"]) and idkey(f["name"]) not in seen:
                seen.add(idkey(f["name"]))
                figures.append(f)
        if figures and all(f["role"] == "a step on the way" for f in figures):
            figures[-1]["role"] = "what the user wants to know"
        if not figures and _ASKS_AMOUNT.search(self.request):
            figures = self._amounts(said, schema["properties"]["figures"])
        said["figures"] = figures
        self._define(figures)
        return said

    def _amounts(self, said: dict[str, Any], schema: dict[str, Any]) -> list[dict[str, Any]]:
        """The request has words for an amount and no figure came of it. Asked once more, for that alone; what is asked for and still
        not named is reported as open."""
        again = self._ask(
            f"THE ASSIGNMENT, in the user's words:\n\"{self.request}\"\n\nDoes the user, beside having records checked, want to be told an amount or a count?\n"
            "- words: the user's own words that ask for it (\"how much ...\", \"the total ...\"), or \"none\" when no amount or count is asked for.\n"
            "- figures: each amount or count those words ask for, by a short name. meaning: how it is worked out, in words: from which columns, held "
            "against what, at what rate, what is added and what is taken away.\n- rules: the rules it is worked out from.\n"
            "- for_each: \"one amount\", unless it is wanted for each party, bill, person and so on.",
            {"type": "object", "required": ["words", "figures"], "properties": {"words": _str(200), "figures": {**schema, "maxItems": 3}}})
        if idkey(again["words"]) in ("", "none", "no"):
            return []
        figures = [f for n, f in enumerate(again["figures"]) if idkey(f["name"]) and idkey(f["name"]) not in {idkey(x["name"]) for x in again["figures"][:n]}]
        if figures:
            figures[-1]["role"] = "what the user wants to know"
        else:
            said["missing"] = [*said["missing"], f'You asked for this and it was not worked out: "{again["words"]}"']
        return figures

    def _define(self, figures: list[dict[str, Any]]) -> None:
        """A meaning that only says the name again ("net gain: the net gain to book") tells nobody how to work the figure out, and
        everyone guesses. Such a figure is defined again, as a calculation."""
        empty = "the a an of to for at on in by and or as is be it this that after all per its from amount value figure total final calculated based".split()
        words = lambda text: {w.rstrip("s") for w in re.findall(r"[a-z]+", text.casefold())} - {w.rstrip("s") for w in empty}
        round_ = [f for f in figures if words(f["meaning"]) <= words(f["name"]) | words(self.request)]
        if not round_:
            return
        said = self._ask(
            f"THE ASSIGNMENT: \"{self.request}\"\n\nThe figures, in the order they are worked out:\n"
            + "\n".join(f"- {f['name']}: {f['meaning']}" for f in figures)
            + "\n\nFor these it is not yet said how they are worked out: " + "; ".join(f["name"] for f in round_)
            + ".\nState each as a calculation: from which columns of which table or from which earlier figure, multiplied by or held against what, "
            "what is added and what is taken away. Follow the rules of the documents, and where they are silent the method notes.",
            {"type": "object", "required": [f["name"] for f in round_], "properties": {f["name"]: _str(300) for f in round_}}, most=130 * len(round_) + 40)
        for f in round_:
            f["meaning"] = said[f["name"]] or f["meaning"]

    def _bearing(self) -> list[Any]:
        """The sentences of the documents a figure may rest on, in the order they are written."""
        return [r for r in self.evidence.relevant_rules(self.request) if binding(r)][:10]

    # ------------------------------------------------------------------ plan
    def _basis_ids(self) -> dict[str, str]:
        return {r.id: plain_numbers(r.text) for r in self.evidence.rules} | {f"M{n}": m.shown() for n, m in enumerate(self.methods, 1)}

    def _test_schema(self, extra: dict[str, Any] | None = None, conditions: bool = True) -> dict[str, Any]:
        items = [f"{n}.{c}" for n, f in self.evidence.frames.items() for c, k in f.kinds.items() if k == "text"]
        fields = {**(extra or {}), "table": {"type": "string", "enum": list(self.evidence.frames)},
                  "item": {"type": "string", "enum": items or list(self.evidence.frames)},
                  "question": _str(160), **({"looks_at": _str(200), "in_order_when": _str(260)} if conditions else {})}
        return {"type": "object", "required": list(fields), "properties": fields}

    def _step(self, t: dict[str, Any], basis: list[str], n: int) -> Step:
        table = t["table"]
        owner, _, column = t["item"].partition(".")
        frame = self.evidence.frames[table]
        best = naming_column(frame)
        if owner != table or column not in frame.kinds or (best and frame.df[best].is_unique and (ID_WORD.search(best) or not frame.df[column].is_unique)):
            column = best or column
        how = (f"Looks at rows where {t['looks_at'].rstrip('.')}. Of these a row is in order when {t['in_order_when'].rstrip('.')}."
               if "looks_at" in t else "Every row the rule bears on is held against its exact words.")
        return Step(f"T{n}", "test", t["question"], table, [], basis, column, how)

    GUIDE = ("- table: the table whose rows the test looks at. When a limit is set for a group or a head, that is the table with one row per "
             "group, which has the group's total brought in.\n"
             "- item: the column of that table that names a row.\n"
             "- question: what is tested, as a question that is answered yes when all is well.\n")
    CONDITIONS = ("- looks_at: the rows where the thing the rule speaks about occurs at all, whether it is allowed there or not, as a condition on "
             "exact column names. Example for \"Meals are paid only to field staff\": \"Meal Amount\" is above 0.\n"
             "- in_order_when: which of those rows obey the rule, as a condition on exact column names (the brought-in ones too), with the "
             "limit. In the example: \"staff: Category\" is Field.\n")

    def plan(self, understanding: dict[str, Any]) -> tuple[list[Step], list[dict[str, str]]]:
        """The steps, in three parts: the figures asked for, what the engine already sees and somebody has to judge, and one test
        for every rule. No rule can be left out silently: each has to be answered for in the reply."""
        steps: list[Step] = []
        skipped: list[dict[str, str]] = []
        if understanding["figures"]:
            # one figure at a time, in the order they build on each other, so that a slip in one is seen before the next rests on it
            bearing = [r.id for r in self._bearing()]
            taken = {i for f in understanding["figures"] for i in f.get("rules", [])}
            notes = [f"M{n}" for n in range(1, len(self.methods) + 1)]
            before: dict[str, str] = {}
            for n, f in enumerate(understanding["figures"], 1):
                basis = [i for i in bearing if i in f.get("rules", [])]
                # a rule nobody claimed is not lost: the last figure has to answer for it, unless every rule gets a test of its own
                if not taken or (n == len(understanding["figures"]) and not understanding["find_exceptions"]):
                    basis = [i for i in bearing if i in basis or i not in taken]
                basis += [i for i in notes if i in f.get("rules", [])] or ([] if bearing else notes[:2])
                steps.append(Step(f"F{n}", "figure", f"Work out: {f['name']}", figures=[f["name"]], how=f["meaning"], after=dict(before),
                                  basis=basis,
                                  later=[x["name"] for x in understanding["figures"][n:]],
                                  per={f["name"]: f["for_each"].split(".", 1)[1]} if "." in f["for_each"] else {},
                                  steps_on_the_way=[f["name"]] if f["role"] == "a step on the way" else []))
                before[f["name"]] = f["meaning"]
        if not understanding["find_exceptions"] or not self.evidence.frames:
            return steps, skipped
        ask = f"THE ASSIGNMENT: \"{self.request}\"\nObjective: {understanding['objective']}\n\n"
        if self.evidence.facts:
            told = {f.id: f for f in self.evidence.facts}
            said = self._ask(
                ask + "The engine has seen these in the data:\n" + "\n".join(f"{f.id}: {f.text}" for f in told.values())
                + "\n\nFor each one say whether the user would want it raised in this assignment (raise), and why. Raise what may be an error, "
                "a loss, a missing record or a breach. Do not raise what is normal for records of this kind.",
                {"type": "object", "required": list(told), "properties": {i: {"type": "object", "required": ["why", "raise"], "properties": {
                    "why": _str(140), "raise": {"type": "boolean"}}} for i in told}}, most=80 * len(told) + 60)
            for i, f in told.items():
                if said[i]["raise"]:
                    steps.append(Step(f"T{len(steps) + 1}", "match", f.question, f.table, item=f.item, how=f"Worked out by the engine. {said[i]['why']}",
                                      basis=[i]))
                else:
                    skipped.append({"id": i, "why": f"{f.text}: {said[i]['why']}"})
        rules = [r for r in self.evidence.relevant_rules(self.request) if binding(r)][:14]
        for group in (rules[:7], rules[7:]):
            if not group:
                continue
            one = self._test_schema({"kind": {"type": "string", "enum": ["condition the records can break", "definition or scope", "cannot be tested here"]}},
                                    conditions=False)
            said = self._ask(
                ask + "Go through these rules of the documents one by one:\n" + "\n".join(f"{r.id}: \"{plain_numbers(r.text)}\"" for r in group)
                + "\n\nFor each rule plan the test of the records it governs.\n"
                "- kind: a rule that allows, forbids, limits or requires something is a condition the records can break. A sentence that only "
                "explains a term or a rate used by another rule is a definition. Use the last kind only when no table holds what is needed.\n"
                + self.GUIDE + "For a definition fill the other fields with \"-\" or any value.",
                {"type": "object", "required": [r.id for r in group], "properties": {r.id: one for r in group}}, most=130 * len(group))
            for r in group:
                t = said[r.id]
                if t["kind"].startswith("condition"):
                    twin = next((x for x in steps if x.kind == "test" and (x.table, idkey(x.question)) == (t["table"], idkey(t["question"]))), None)
                    if twin:  # two sentences that state one rule make one test, held against both
                        twin.basis += [i for i in self._with_context(r.id) if i not in twin.basis]
                    else:
                        steps.append(self._step(t, self._with_context(r.id), len(steps) + 1))
                else:
                    skipped.append({"id": r.id, "why": f"\"{r.text}\": {t['kind']}"})
        planned = "\n".join(f"- {s.question}" for s in steps if s.kind != "figure") or "- none yet"
        more = self._ask(
            ask + f"Tests planned so far:\n{planned}\n\nWhich further tests does this evidence call for? Think of tables that state conditions "
            "or limits for another table, dates and statuses that contradict each other, amounts that should follow from other columns, and "
            "the method notes. Who is in one table but not in another, repeated numbers and double entries are already done by the engine. "
            "Plan only tests the columns can answer and that are not planned yet. Give an empty list when there are none.\n"
            "- basis: the method note or rule it rests on, or \"table\" when it rests on the tables themselves.\n" + self.GUIDE + self.CONDITIONS,
            {"type": "object", "required": ["tests"], "properties": {"tests": {"type": "array", "maxItems": 4, "items": self._test_schema(
                {"basis": {"type": "string", "enum": ["table", *self._basis_ids()]}})}}}, most=900)["tests"]
        seen = {(s.table, idkey(s.question)) for s in steps}
        for t in more:
            if (t["table"], idkey(t["question"])) not in seen:
                seen.add((t["table"], idkey(t["question"])))
                steps.append(self._step(t, [] if t["basis"] == "table" else [t["basis"]], len(steps) + 1))
        return steps[:MOST_STEPS], skipped

    def _with_context(self, rule_id: str) -> list[str]:
        """The rule with the sentences beside it in the same paragraph or clause, which often finish its meaning."""
        source = next(r.source for r in self.evidence.rules if r.id == rule_id)
        return [rule_id] + [r.id for r in self.evidence.rules if r.source == source and r.id != rule_id][:3]

    # ------------------------------------------------------------------ do
    def _task(self, step: Step, by: str = "preparer") -> str:
        ids = self._basis_ids()
        rests = "\n".join(f"  {i}: {ids[i][:1000]}" for i in step.basis if i in ids)
        if any(slab_rates(ids[i]) for i in step.basis if i in ids and i.startswith("R")):
            rests += ("\nFor rates that change by slab there is by_slab(amount, (0, a, rate), (a, b, rate), (b, None, rate)): each slab is (from, to, rate), "
                      "each part of the amount takes its own rate.")
        if step.kind == "figure":
            name = step.figures[0]
            sure = [n for n in step.after if n in self.sure]
            given = "\n".join(f'  confirmed["{n}"]: ' + (f"{self.sure[n]:.10g}" if not isinstance(self.sure[n], dict) else "a dictionary, one amount for each name")
                              + f"   ({step.after[n]})" for n in sure)
            open_ = "\n".join(f"  - {n}: {step.after[n]}" for n in step.after if n not in self.sure)
            return (f"THE ASSIGNMENT: \"{self.request}\"\n\nWork out one figure: {name}" + (f" (for each {step.per[name]}: use answer_each)" if name in step.per else "")
                    + f"\nWhat it means: {plain_numbers(step.how)}\n"
                    + (f"These are confirmed. Build on them and do not work them out again:\n{plain_numbers(given)}\n" if given else "")
                    + (f"Not confirmed yet, so work them out afresh if you need them:\n{plain_numbers(open_)}\n" if open_ else "")
                    + (f"Worked out later, on top of this figure, so nothing of them belongs in it: {'; '.join(step.later)}.\n" if step.later else "")
                    + (f"The rules it rests on, word for word:\n{rests}\n" if rests else "") +
                    f"Report it with answer(\"{name}\", number)" + (" or answer_each" if name in step.per else "") + ", and nothing else. Keep the working "
                    "with schedule(...): the lines the figure is built from, with the rate or limit used on each.\n")
        columns = ", ".join(f'"{c}"' for c in self.tables[step.table].columns if not c.startswith("_"))
        period = getattr(self.evidence.frames.get(step.table), "period", None)
        covers = f"{step.table} covers {period[2]} ({period[0]:%Y-%m-%d} to {period[1]:%Y-%m-%d}).\n" if period else ""
        # everyone reads the rule of the documents itself, not the planner's reading of it
        told = "" if any(i.startswith("R") for i in step.basis) else step.how
        return (f"THE ASSIGNMENT: \"{self.request}\"\n\nOne test: {step.question}\nEvery row of {step.table} is looked at. Its columns: {columns}\n{covers}"
                + (f"{told}\n" if told else "") + (f"The rule, word for word:\n{rests}\n" if rests else ""))

    CHECK = (
        "Write one function that looks at a single row of {table}, from the exact words of the rule:\n"
        "def check(row):\n"
        "    # row[\"Column\"] is one value; a blank is None, so test for None before comparing or calculating\n"
        "    # return \"does not apply\" when the rule does not cover this row\n"
        "    # return None when the row is in order\n"
        "    # return the reason, with the figures, when the row breaks the rule\n"
        "Make the first line inside the function a comment that says in plain words: breaks the rule when ..., in order when ...\n"
        "Reply with one short Python code block holding only this function and nothing else.")
    FILTER = (
        "You are the second person on this work and must reach the result on your own, from the exact words of the rule. Write the test "
        "as a filter over whole columns. `rows` is a copy of {table}, one row per {item}:\n"
        "bad = ...       # True/False for every row: True where the row breaks the rule. Put every comparison in brackets: (a > 0) & (b == 1)\n"
        "why = \"the reason in a few words\"\n"
        "amount = ...    # the money at stake on each row (what is over the limit, or the amount not allowed), or None\n"
        "Make the first line a comment that says in plain words: breaks the rule when ..., in order when ...\n"
        "Reply with one short Python code block and nothing else.")
    FIGURE = {
        "preparer": "Make the first lines a comment that says in plain words how each figure is worked out, with every condition of the rules. "
                    "Reply with one short Python code block.",
        "reviewer": "You are the second person on this work and must reach the figures on your own, from the exact words of the definitions. "
                    "Go through the rows one by one with records(...) and add up. A rate, slab or limit is applied after the loop, to "
                    "the total, unless a rule speaks of each single row, item or party. Make the first lines a comment that says in "
                    "plain words how each figure is worked out, with every condition of the rules.\nReply with one short Python code block.",
        "third": "Work it out step by step: first the base the documents define, then what is applied to it. "
                 "Reply with one short Python code block."}

    def _form(self, step: Step, by: str) -> str:
        """The shape of the program asked for. The people work in different ways on purpose: one judges a row at a time, the
        second filters whole columns, so that a slip in one is less likely to be repeated in the other. Both first put the rule in plain
        words, which a small model then follows; without that line it often turns a rule round."""
        if step.kind == "figure":
            return self.FIGURE[by]
        return (self.FILTER if by == "reviewer" else self.CHECK).format(table=step.table, item=step.item)

    def _whole(self, step: Step, by: str, code: str) -> tuple[str, list[str]]:
        """The program as it is run: comparisons made safe for rounding, and the ending that reports the result."""
        if step.kind == "figure":
            given = {n: self.sure[n] for n in step.after if n in self.sure}
            return f"confirmed = Confirmed({given!r})\n" + traced(tidy(code)), []
        code = tidy(resolve(code, step.table, self.tables[step.table]))
        names = {n.id for x in ast.walk(ast.parse(code)) if isinstance(x, ast.Assign) for t in x.targets for n in ast.walk(t) if isinstance(n, ast.Name)}
        start = f"rows = {step.table}.copy()\n"
        # a row whose record is missing in the other table cannot be judged by that table's columns; who is missing is a test of its own
        used = {n.value for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        found = [c for c in map(str, self.tables[step.table].columns) if c.endswith(": found")]
        unlinked = [c for c in found if c not in used and any(u.startswith(c[:-5]) for u in used)]
        if by == "reviewer":
            if "bad" not in names:
                return code, ["The program does not set bad. Set bad, why and amount."]
            code = amount_is_optional(code)
            end = (f"\n_finish_columns(rows, bad, {'why' if 'why' in names else repr(step.question)}, "
                   f"{'amount' if 'amount' in names else 'None'}, {step.item!r}, {unlinked!r})")
            return start + code + end, []
        if not any(isinstance(x, ast.FunctionDef) and x.name == "check" for x in ast.walk(ast.parse(code))):
            return code, ["The program must define check(row)."]
        return start + code + f"\n_finish_check(rows, check, {step.item!r}, {unlinked!r})", []

    def _working(self, step: Step, by: str, temperature: float, extra: str = "") -> dict[str, Any]:
        turns = [{"role": "user", "content": self._task(step, by) + extra + "\n" + self._form(step, by)}]
        code, problem, questioned, attempt, back = "", "no program", False, 0, []
        for attempt in range(1, REPAIRS + 2):
            before = code
            code, result = with_given(_program(self._ask(turns, temperature=temperature, most=900 if step.kind == "figure" else 600))), None
            faults = check_program(code, self.tables, self.known)
            if not faults:
                whole, faults = self._whole(step, by, code)
            if not faults:
                result, faults = self._run(whole)
                if result is not None:
                    faults = self._doubts(step, result, questioned) or ([] if questioned else self._questions(step, code, result) if step.kind == "figure"
                                                                        else self._other_side(code, result))
                    questioned = questioned or bool(faults)
            if not faults:
                return {"by": by, "code": code, "result": result, "attempts": attempt, "problem": "", "sent_back": back}
            problem = " ".join(faults)
            back.append(problem[:400])
            if attempt > REPAIRS or not self._time_left() or (code == before and result is None):
                break
            turns = turns[:1] + [{"role": "assistant", "content": f"```python\n{code}\n```"},
                                 {"role": "user", "content": "This does not stand yet:\n- " + "\n- ".join(faults)
                                  + "\nThink about the cause, then reply with the whole corrected code in one Python code block."}]
            temperature = min(0.7, temperature + 0.15)
        return {"by": by, "code": code, "result": None, "attempts": attempt, "problem": problem[:600], "sent_back": back}

    def _questions(self, step: Step, code: str, result: dict[str, Any]) -> list[str]:
        """What can be held against the program of a figure without a model: kinds of entry that work against each other, rates by
        slab worked out by hand or landing outside the rates, and numbers of a rule that belongs to a later figure."""
        out = opposites(code, self.tables)
        own = [r for r in self.evidence.rules if r.id in step.basis]
        value = next((a["value"] for a in result["answers"] if idkey(a["label"]) == idkey(step.figures[0]) and isinstance(a["value"], (int, float))), None)
        for rule in (r for r in own if slab_rates(r.text)):
            rates = slab_rates(rule.text)
            if "by_slab(" not in code:
                out.append(f'"{plain_numbers(rule.text)}" gives rates by slab. Use by_slab(amount, (from, to, rate), ...), which gives each part its own rate. '
                           "If this figure does not need the rates, send the same code again.")
            base = next((n for n, v in self.sure.items() if isinstance(v, (int, float)) and v and value and f'"{n}"' in code.replace("'", '"')
                         and abs(value) < abs(v)), None)
            if base and not min(rates) - 1e-6 <= abs(value / self.sure[base]) <= max(rates) + 1e-6:
                out.append(f"{value:,.0f} is {100 * value / self.sure[base]:.2f}% of {base} ({self.sure[base]:,.0f}), but the rates are "
                           f"{100 * min(rates):g}% to {100 * max(rates):g}%, so their average must lie between. Check the slabs, and whether something is "
                           "taken off that belongs to a later figure.")
        if step.later and own:
            mine = known_numbers(" ".join([*(r.text for r in own), step.how, self.request])) | {round(abs(float(v)), 6) for v in self.sure.values() if isinstance(v, (int, float))}
            typed = {round(abs(float(n.value)), 6) for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))
                     and not isinstance(n.value, bool) and abs(n.value) >= 1}
            for rule in (r for r in self.evidence.rules if r.id not in step.basis and binding(r)):
                odd = sorted(n for n in typed - mine if n in known_numbers(rule.text))
                if odd:
                    out.append(f'{odd[-1]:.10g} comes from "{plain_numbers(rule.text)}". {step.figures[0]} does not rest on that; later figures are '
                               f"{'; '.join(step.later)}. Leave it out here, unless the definition of {step.figures[0]} itself asks for it.")
        return out[:3]

    def _other_side(self, code: str, result: dict[str, Any]) -> list[str]:
        """The engine saw records whose date lies on one side of the period a table covers. A program that turns on the same date and
        raises only others has probably read before and after the wrong way round."""
        raised = {idkey(f["item"]): f for f in result["flags"]}
        spoken = {n.value.split(": ")[-1] for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        about = [f for f in self.evidence.facts if raised and f.column and f.column in spoken]
        if any(idkey(x["item"]) in raised for f in about for x in f.found):
            return []
        for fact in about:
            seen = {idkey(x["item"]): x for x in fact.found}
            if seen:
                mine, theirs = next(iter(raised.values())), next(iter(seen.values()))
                shown = next((v for k, v in mine["record"].items() if k.split(": ")[-1] == fact.column), None)
                return [f"This raises {mine['item']}, whose {fact.column} is {shown}, but not {theirs['item']}: {theirs['why']}. Read the rule again: does it "
                        "forbid what happens before that date or after it? Which of the two has what the rule forbids? Correct the condition, or, if it "
                        "is right as it stands, send the same code again."]
        return []

    def _doubts(self, step: Step, result: dict[str, Any], asked_before: bool) -> list[str]:
        """What a careful senior would send back after reading the result."""
        out = []
        if step.kind == "figure":
            have = {idkey(a["label"]): a["value"] for a in result["answers"]}
            each = {idkey(x["label"]) for x in result["each"]}
            for name, value in ((n, self.sure[n]) for n in step.after if isinstance(self.sure.get(n), (int, float))):
                if isinstance(have.get(idkey(name)), (int, float)) and not _close(have[idkey(name)], value):
                    out.append(f'"{name}" is confirmed as {value:.10g}, but this program makes it {have[idkey(name)]:.10g}. Use confirmed["{name}"] as it stands.')
            for name in step.wanted:
                if name in step.per and idkey(name) in each:
                    continue
                if name in step.per and not result["limitations"]:
                    out.append(f'The figure "{name}" is wanted for each {step.per[name]}: use answer_each(df, item=..., amount=..., label="{name}").')
                elif idkey(name) not in have and not result["limitations"]:
                    out.append(f'The figure "{name}" was not reported. Use answer("{name}", ...).')
                elif isinstance(have.get(idkey(name)), str):
                    out.append(f'The figure "{name}" was reported as text. Report the number.')
            return out
        if not asked_before and max([*result["tested"], 0]) == 0 and not result["limitations"]:
            return ["By this program the rule covers no row at all. Is that right? Look at the values the columns hold. If it is right, "
                    "send the same code again."]
        frame = self.tables.get(step.table)
        population = max([*result["tested"], 0]) or (len(frame) if frame is not None else 0)
        if not asked_before and population >= 8 and len(result["flags"]) > 0.4 * population:
            sample = "; ".join(json.dumps({k: v for k, v in f["record"].items() if v is not None}, default=str)[:260] for f in result["flags"][:2])
            out.append(f"{len(result['flags'])} of {population} rows were raised. That is rarely right: the condition may be the wrong way round, a "
                       f"blank may mean the rule does not apply, or rounding may be taken for a difference. Two of them: {sample}. "
                       "If every one truly breaks the rule, send the same code again.")
        return out

    def _run(self, code: str) -> tuple[dict[str, Any] | None, list[str]]:
        """Run one program in the sandbox. Only the JSON it reports through desk.py comes back."""
        from audit_agent.workpapers.maker import _sandboxed
        folder = Path(tempfile.mkdtemp(prefix="genesis-step-")).resolve()
        try:
            shutil.copy(desk_module.__file__, folder / "desk.py")
            (folder / "tables.pickle").write_bytes(pickle.dumps(self.tables))
            ok, said = _sandboxed("from desk import *\n" + code, folder)
            if not ok:
                return None, [_explain(said, self.tables)]
            return json.loads((folder / "output/result.json").read_text(encoding="utf-8")), []
        except (OSError, ValueError) as exc:
            return None, [f"The program left no result ({type(exc).__name__})."]
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def do(self, step: Step) -> None:
        """One step: a working, an independent second one, and a third when they differ."""
        if step.kind == "match":  # already worked out from the values themselves; the planner only judged that it matters
            fact = next(f for f in self.evidence.facts if f.id in step.basis)
            step.exceptions = [{**f, "step": step.id, "question": step.question, "agree": 1, "of": 1} for f in fact.found]
            step.tested, step.status = fact.looked_at, Status.VERIFIED
            return
        if step.kind == "figure" and (stated := self._stated_totals(step)):
            step.workings.append(stated)
        for by, temperature in (("preparer", 0.1), ("reviewer", 0.3), ("third", 0.4), ("reviewer", 0.5)):
            if len(step.workings) >= 3 and not blunt(step):
                break
            good = [w for w in step.workings if w["result"] and w not in blunt(step)]
            if any(same(step, a["result"], b["result"]) for n, a in enumerate(good) for b in good[n + 1:]) or (step.workings and not self._time_left()):
                break
            step.workings.append(self._working(step, by, temperature, self._difference(step, good[-2:]) if by == "third" and len(good) >= 2 else ""))
        settle(step)
        self._keep(step)
        try:
            self._hold(step)
        except GatewayError:
            pass  # the two workings stand; only the extra look is missing

    def _keep(self, step: Step) -> None:
        """What is confirmed is given to the figures that build on it."""
        for a in step.answers if step.kind == "figure" and step.status == Status.VERIFIED else []:
            if "group" in a:
                self.sure.setdefault(a["group"], {})[a["label"].split(": ", 1)[-1]] = a["value"]
            elif isinstance(a["value"], (int, float)):
                self.sure[a["label"]] = a["value"]
                self.known.add(round(abs(float(a["value"])), 6))

    def _stated_totals(self, step: Step) -> dict[str, Any] | None:
        """The total of a column the user names ("confirm the total gross pay") is added up by the engine. It counts as one
        working: a second one still has to reach the same figure."""
        def words(text: str, drop: str) -> list[str]:
            return [w for w in re.findall(r"[a-z0-9]+", text.casefold()) if w not in drop.split()]
        spoken = " ".join(words(self.request, "the of all overall"))
        answers, lines = [], []
        for name in (n for n in step.figures if n not in step.per):
            wanted = words(name, "the of all overall total sum amount rs inr for month year")
            found = [(t, c) for t, f in self.evidence.frames.items() for c, k in f.kinds.items()
                     if k == "number" and ": " not in c and wanted and words(c, "amount rs inr total") == wanted]
            if len(found) == 1 and f"total {' '.join(wanted)}" in spoken:
                t, c = found[0]
                answers.append({"label": name, "value": float(self.tables[t][c].sum()), "unit": ""})
                lines.append(f'answer("{name}", {t}["{c}"].sum())')
        if not answers:
            return None
        if len(answers) == len(step.figures):
            step.basis = []
            step.how = "; ".join(f"{a['label']}: the total of the amounts as recorded in that column. Single records are tested in the other steps" for a in answers)
        return {"by": "engine", "code": "\n".join(lines), "attempts": 1, "problem": "",
                "result": {"answers": answers, "each": [], "flags": [], "tested": [], "schedules": [], "limitations": []}}

    def _hold(self, step: Step) -> None:
        """A test that raises several records is held against the words of the rule on two of them. When both are in order by the
        rule itself, the programs misread it: the records are put up for checking and are not called exceptions. This can only
        take a finding back, never make one."""
        agreed = [w["code"] for w in step.workings if w["result"] and w["code"]]
        if step.kind == "test" and step.exceptions and any(self._other_side(c, {"flags": step.exceptions}) for c in agreed):
            step.disputed += step.exceptions
            step.exceptions, step.status = [], Status.REQUIRES_REVIEW
            step.note = "The programs read this date the other way round from what the engine saw in the period of the table, so nothing here is called an exception."
            return
        ids = self._basis_ids()
        rule = "\n".join(ids[i] for i in step.basis if i in ids and i.startswith("R"))
        if len(step.exceptions) < 3 or not rule or not self._time_left():
            return
        schema = {"type": "object", "required": ["rule_requires", "record_shows", "verdict"], "properties": {
            "rule_requires": _str(160), "record_shows": _str(160), "verdict": {"type": "string", "enum": ["in order", "breaks the rule"]}}}
        for e in (step.exceptions[0], step.exceptions[-1]):
            shown = {k: v for k, v in e["record"].items() if v is not None and not k.startswith("_")}
            said = self._ask(
                f"THE ASSIGNMENT: \"{self.request}\"\n\nThe rule, word for word:\n{rule}\n\nOne record of {step.table}:\n"
                f"{json.dumps(shown, default=str, ensure_ascii=False)[:1500]}\n\nA colleague raised it with this reason, which may be mistaken: "
                f"\"{e['why']}\"\n\nHold this one record against the words of the rule.\n- rule_requires: what the rule allows, forbids or "
                "requires, and for whom.\n- record_shows: the values of this record that matter for it.\n- verdict: \"breaks the rule\" when this "
                "record has something the rule does not allow, or lacks what it requires. Otherwise \"in order\".", schema, temperature=0.0, most=260)
            if said["verdict"] != "in order":
                return
        step.disputed += step.exceptions
        step.exceptions, step.status = [], Status.REQUIRES_REVIEW
        step.note = "The programs raised these records, but two of them read against the words of the rule were in order."

    def replan(self, steps: list[Step]) -> list[Step]:
        """One more round for what is still open: a test no program could carry out is planned afresh. Bounded: what fails again is
        reported as open."""
        again: list[Step] = []
        for s in steps:
            if s.kind == "test" and s.status == Status.UNRESOLVED and s.basis:
                ids = self._basis_ids()
                t = self._ask(f"THE ASSIGNMENT: \"{self.request}\"\n\nThis test could not be carried out:\n{s.question}\nTable: {s.table}. Condition: {s.how}\n"
                              f"What went wrong: {s.note[:400]}\n\nThe rule, word for word:\n" + "\n".join(ids[i] for i in s.basis if i in ids)
                              + "\n\nPlan the test again so that it can be done with the columns there are: another table, or a simpler condition.\n" + self.GUIDE + self.CONDITIONS,
                              self._test_schema(), most=300)
                again.append(self._step(t, s.basis, 0))
                again[-1].id = f"{s.id}a"
        return again

    def _difference(self, step: Step, good: list[dict[str, Any]]) -> str:
        """What the two workings disagree on, for the third person, who is not told which working said what."""
        a, b = (w["result"] for w in good)
        if step.kind == "figure":
            gave = sorted({_num(x["value"]) for r in (a, b) for x in [*r["answers"], *r["each"]]})
            return f"\nTwo workings gave different results ({'; '.join(gave[:8])}). At least one is wrong. Do not choose between them: work it out afresh.\n"
        left, right = ({idkey(f["item"]): f for f in r["flags"]} for r in (a, b))
        only = [left.get(k) or right[k] for k in left.keys() ^ right.keys()]
        rows = "\n".join("  " + json.dumps({k: v for k, v in f["record"].items() if not k.startswith("_")}, default=str)[:420] for f in only[:3])
        return (f"\nTwo workings differ on {len(only)} rows: one raised them, the other did not. Some of these rows:\n{rows}\n"
                "Hold each against the exact words of the rule before you write the code.\n")


# Kinds of entry that work against each other: adding them up as if they were alike gives a wrong net figure.
_OPPOSITES = [("receivable", "payable"), ("debit", "credit"), ("dr", "cr"), ("asset", "liability"), ("income", "expense"), ("sale", "purchase"),
              ("receipt", "payment"), ("receipt", "issue"), ("inflow", "outflow"), ("inward", "outward"), ("in", "out"), ("gain", "loss"),
              ("profit", "loss"), ("deposit", "withdrawal"), ("increase", "decrease"), ("addition", "deduction"), ("addition", "deletion"),
              ("buy", "sell"), ("long", "short"), ("given", "taken"), ("lent", "borrowed"), ("invoice", "credit note"), ("invoice", "return"),
              ("sale", "return"), ("charge", "refund"), ("earned", "used"), ("credit", "redeemed"), ("accrued", "availed")]


def opposites(code: str, tables: dict[str, pd.DataFrame]) -> list[str]:
    """A table that holds both receivables and payables, debits and credits, sales and returns, in a program that never looks at
    the column saying which is which."""
    spoken = {idkey(n.value) for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    names = {n.id for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Name)}
    for name, t in tables.items():
        if name not in names:
            continue
        for c in (c for c in t.columns if ": " not in str(c) and not pd.api.types.is_numeric_dtype(t[c]) and not pd.api.types.is_datetime64_any_dtype(t[c])):
            values = [str(v) for v in t[c].dropna().unique()]
            if not 2 <= len(values) <= 12 or idkey(str(c)) in spoken:
                continue
            words = {v: {w.rstrip("s") for w in re.findall(r"[a-z]+", v.casefold())} for v in values}
            for left, right in _OPPOSITES:
                a, b = ([v for v in values if set(side.split()) <= words[v] or (side.endswith("y") and side[:-1] + "ie" in words[v])] for side in (left, right))
                if a and b and set(a) != set(b):
                    return [f'Column "{c}" of {name} holds both {a[0]!r} and {b[0]!r}. They work in opposite directions: what adds on one takes away '
                            "on the other. The program does not tell them apart. Bring that in; if it truly makes no difference here, send the same code again."]
    return []


# ------------------------------------------------------------------------- comparing the workings
def _num(v: Any) -> str:
    return f"{v:,.2f}" if isinstance(v, (int, float)) else str(v)


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-5, abs_tol=0.51)
    return str(a) == str(b)


def same(step: Step, a: dict[str, Any], b: dict[str, Any]) -> bool:
    if step.kind == "figure":
        left, right = ({idkey(x["label"]): x["value"] for x in r["answers"]} for r in (a, b))
        for n in (n for n in step.per if n in step.wanted):
            mine, theirs = _each(a, n), _each(b, n)
            if not mine or any(not _close(mine.get(k, (0, 0.0))[1], theirs.get(k, (0, 0.0))[1]) for k in mine.keys() | theirs.keys()):
                return False
        single = [n for n in step.wanted if n not in step.per]
        return bool(left or step.per) and all(idkey(n) in left and idkey(n) in right and _close(left[idkey(n)], right[idkey(n)]) for n in single)
    return {idkey(f["item"]) for f in a["flags"]} == {idkey(f["item"]) for f in b["flags"]}


def _each(result: dict[str, Any], name: str) -> dict[str, tuple[str, float]]:
    return {idkey(x["item"]): (x["item"], x["value"]) for x in result.get("each", []) if idkey(x["label"]) == idkey(name)}


def blunt(step: Step) -> list[dict[str, Any]]:
    """Workings of a test that raise most of the rows where another raises few. Such a program agrees with everything, so its
    agreement confirms nothing."""
    good = [w for w in step.workings if w["result"]]
    rows = max([max([*w["result"]["tested"], 0]) for w in good] or [0])
    if step.kind == "figure" or rows < 8 or not any(len(w["result"]["flags"]) <= 0.2 * rows for w in good):
        return []
    return [w for w in good if len(w["result"]["flags"]) > 0.5 * rows]


def settle(step: Step) -> None:
    """Keep what two workings agree on. What only one of them found is disputed, not found."""
    struck = blunt(step)
    good = [w for w in step.workings if w["result"] and w not in struck]
    if struck:
        step.note = f"A working that raised {len(struck[0]['result']['flags'])} of {max([*struck[0]['result']['tested'], 0])} rows was set aside: it does not tell the records apart."
    if step.kind != "figure" and len(good) > 2:
        pair = next(((a, b) for n, a in enumerate(good) for b in good[n + 1:] if same(step, a["result"], b["result"])), None)
        for w in [w for w in good if pair and w not in pair]:
            raised = len(w["result"]["flags"])
            if pair[0]["result"]["flags"] or raised > 3:  # one or two records that only one person saw are still worth a look
                good = [x for x in good if x is not w]
                step.note = (step.note + f" Two workings agree. Another one raised {raised} of {max([*w['result']['tested'], 0])} rows and was set aside.").strip()
    step.limitations = list(dict.fromkeys(x for w in good for x in w["result"]["limitations"]))[:4]
    step.tested = max([max([*w["result"]["tested"], 0]) for w in good] or [0])
    if not good:
        step.status = Status.UNRESOLVED
        step.note = "No program for this step ran to the end. Last problem: " + (step.workings[-1]["problem"] if step.workings else "none was written")
        return
    if step.kind == "figure":
        whole = True
        for name in step.per:
            told = [e for w in good if (e := _each(w["result"], name))]
            for key in dict.fromkeys(k for e in told for k in e):
                values = [e.get(key, ("", 0.0))[1] for e in told]
                best = max(values, key=lambda v: sum(_close(v, x) for x in values))
                support = sum(_close(best, x) for x in values)
                record = {"label": f"{name}: {next(e[key][0] for e in told if key in e)}", "value": best, "agree": support, "of": len(values),
                          "step": step.id, "group": name}
                if support >= 2:
                    step.answers.append(record)
                elif name in step.wanted:
                    step.disputed.append({**record, "values": values})
                    whole = False
            whole = whole and (bool(told) or name not in step.wanted)
        for name in (n for n in step.figures if n not in step.per):
            # one value from each working, its last, however often a program reported it
            values = [v[-1] for w in good if (v := [a["value"] for a in w["result"]["answers"] if idkey(a["label"]) == idkey(name)])]
            best = max(values, key=lambda v: sum(_close(v, x) for x in values), default=None)
            if best is None:
                continue
            support = sum(_close(best, x) for x in values)
            record = {"label": name, "value": best, "agree": support, "of": len(values), "step": step.id}
            if support >= 2:
                step.answers.append(record)
            elif name in step.wanted:
                step.disputed.append({**record, "values": values})
        complete = whole and {a["label"] for a in step.answers if "group" not in a} >= {n for n in step.wanted if n not in step.per}
    else:
        seen: dict[str, list[dict[str, Any]]] = {}
        for w in good:
            for key, f in {idkey(f["item"]): f for f in w["result"]["flags"]}.items():
                seen.setdefault(key, []).append(f)
        for found in seen.values():
            record = {**found[0], "step": step.id, "question": step.question, "agree": len(found), "of": len(good)}
            (step.exceptions if len(found) >= 2 else step.disputed).append(record)
        complete = len(good) >= 2
    step.status = (Status.VERIFIED if complete and not step.disputed else Status.REQUIRES_REVIEW if complete or step.disputed
                   else Status.PARTIAL)
    if len(good) < 2:
        step.note = ("Only one working could be made, so nothing in this step is confirmed. " + step.note).strip()


def merge_repeats(steps: list[Step]) -> None:
    """Two sentences that state one rule lead to two tests with the same exceptions: they are reported once."""
    seen: dict[tuple[str, frozenset[str]], Step] = {}
    for s in steps:
        if s.kind == "figure" or not s.exceptions:
            continue
        mark = (s.table, frozenset(idkey(e["item"]) for e in s.exceptions))
        first = seen.setdefault(mark, s)
        rule = {b for b in s.basis if b.startswith("R")}
        if first is not s and (rule and rule == {b for b in first.basis if b.startswith("R")} or _alike(first, s)):
            first.basis += [b for b in s.basis if b not in first.basis]
            s.note, s.exceptions = f"Same exceptions as {first.id}, reported there.", []
    raised = {(s.table, idkey(e["item"])): s.id for s in steps if s.kind != "figure" for e in s.exceptions}
    for s in steps:  # what only one person saw here, but two confirmed under another rule, needs no second look
        there = {raised[k] for d in s.disputed if s.kind != "figure" and (k := (s.table, idkey(d.get("item", "")))) in raised}
        if there:
            s.disputed = [d for d in s.disputed if (s.table, idkey(d["item"])) not in raised]
            s.note = (s.note + f" Records already raised in {', '.join(sorted(there))} are not repeated here.").strip()
            if not s.disputed and s.status == Status.REQUIRES_REVIEW and sum(bool(w["result"]) for w in s.workings) >= 2:
                s.status = Status.VERIFIED


def _alike(a: Step, b: Step) -> bool:
    words = [set(re.findall(r"[a-z0-9]{3,}", f"{s.question} {s.how}".casefold())) for s in (a, b)]
    return len(words[0] & words[1]) >= 0.4 * min(map(len, words))


def resolve(code: str, table: str, frame: pd.DataFrame) -> str:
    """Column names a program got nearly right: its own column with the table's name before it, a brought-in column without it,
    or another case or spacing. A name that could mean two columns is left as it is and fails."""
    columns = [str(c) for c in frame.columns]
    plain = {idkey(c): c for c in reversed(columns)}

    def right(name: str) -> str:
        if name in columns:
            return name
        bare = re.sub(rf"^{re.escape(table)}\s*[.:]\s*", "", name)
        if bare in columns:
            return bare
        if idkey(bare) in plain:
            return plain[idkey(bare)]
        tail = idkey(re.split(r":\s*", bare)[-1])
        ends = [c for c in columns if ": " in c and idkey(c.split(": ", 1)[1]) == tail] if ":" not in bare else []
        return ends[0] if len(ends) == 1 else name

    class Fix(ast.NodeTransformer):
        def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
            self.generic_visit(node)
            base = node.value.id if isinstance(node.value, ast.Name) else ""
            if base in ("rows", "row", "r", table) or (isinstance(node.value, ast.Attribute) and node.value.attr == "loc"):
                for c in ast.walk(node.slice):
                    if isinstance(c, ast.Constant) and isinstance(c.value, str):
                        c.value = right(c.value)
            return node

        def visit_Call(self, node: ast.Call) -> ast.AST:
            self.generic_visit(node)
            if isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.func.value, ast.Name) and node.func.value.id in ("rows", "row", "r") and isinstance(node.args[0].value, str):
                node.args[0].value = right(node.args[0].value)
            return node
    return ast.unparse(ast.fix_missing_locations(Fix().visit(ast.parse(code))))


class _Tidy(ast.NodeTransformer):
    """Amounts are never compared to the last paisa: a != b becomes differs(a, b), and a > b * rate becomes above(a, b * rate)."""

    def visit_Compare(self, node: ast.Compare) -> ast.AST:
        self.generic_visit(node)
        if len(node.ops) != 1:
            return node
        op, a, b = node.ops[0], node.left, node.comparators[0]
        if isinstance(a, ast.Constant) or isinstance(b, ast.Constant):
            return node
        call = lambda name: ast.copy_location(ast.Call(ast.Name(name, ast.Load()), [a, b], []), node)
        if isinstance(op, ast.NotEq):
            return call("differs")
        if isinstance(op, ast.Eq):
            return call("same")
        worked_out = any(isinstance(x, ast.BinOp) and isinstance(x.op, (ast.Mult, ast.Div)) for side in (a, b) for x in ast.walk(side))
        if worked_out and isinstance(op, (ast.Gt, ast.Lt)):
            return call("above" if isinstance(op, ast.Gt) else "below")
        return node


class _Brackets(ast.NodeTransformer):
    """a > 0 & b is read by Python as a > (0 & b). Over columns (a > 0) & b is always what was meant."""

    @staticmethod
    def _joined(x: ast.AST) -> bool:
        return isinstance(x, ast.BinOp) and isinstance(x.op, (ast.BitAnd, ast.BitOr))

    def visit_Compare(self, node: ast.Compare) -> ast.AST:
        self.generic_visit(node)
        sides = [node.left, *node.comparators]
        if not any(map(self._joined, sides)) or any(isinstance(x, ast.Constant) and isinstance(x.value, bool) for x in sides):
            return node
        whole = sides[0]
        for op, right in zip(node.ops, sides[1:]):
            end, start = whole, right
            above_end = above_start = None
            while self._joined(end):
                above_end, end = end, end.right
            while self._joined(start):
                above_start, start = start, start.left
            if isinstance(end, ast.Compare):
                return node  # a chain such as 0 < a < 5: left as it is
            compared: ast.AST = ast.Compare(end, [op], [start])
            if above_start is not None:
                above_start.left = compared
                compared = right
            if above_end is not None:
                above_end.right = compared
            else:
                whole = compared
        return whole


def tidy(code: str) -> str:
    return ast.unparse(ast.fix_missing_locations(_Tidy().visit(ast.fix_missing_locations(_Brackets().visit(ast.parse(code))))))


def amount_is_optional(code: str) -> str:
    """A slip in the money at stake leaves it blank; it does not cost the test."""
    tree = ast.parse(code)
    for n, node in enumerate(tree.body):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "amount" for t in node.targets):
            shell = ast.parse("try:\n    pass\nexcept Exception:\n    amount = None").body[0]
            shell.body = [node]
            tree.body[n] = shell
    return ast.unparse(tree)


def traced(code: str) -> str:
    """The program of a figure, noting every amount as it is worked out, so that the calculation can be shown and followed."""
    def names(node: ast.stmt) -> dict[str, str]:
        found: dict[str, str] = {}
        inside = {id(y) for x in ast.walk(node) if isinstance(x, (ast.For, ast.While)) for y in ast.walk(x)}   # a value of one row, not of the whole
        for x in ast.walk(node):
            if isinstance(x, ast.Assign) and id(x) not in inside and len(x.targets) == 1 and isinstance(x.targets[0], ast.Name):
                found.setdefault(x.targets[0].id, ast.unparse(x.value))
            elif isinstance(x, ast.AugAssign) and isinstance(x.target, ast.Name):
                step = ast.unparse(ast.BinOp(x.target, x.op, x.value))
                found[x.target.id] = step if node is x else f"adding up {ast.unparse(x.value)}" if isinstance(x.op, ast.Add) else step
        return found
    tree = ast.parse(code)
    body: list[ast.stmt] = []
    for node in tree.body:
        body.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Expr)):
            body += [ast.parse(f"_note({n!r}, globals().get({n!r}), {how[:160]!r})").body[0] for n, how in names(node).items()]
    tree.body = body
    return ast.unparse(tree)


def on_the_way(step: Step) -> list[dict[str, Any]]:
    """The amounts between the files and the figure that two workings both arrive at."""
    good = [w["result"] for w in step.workings if w["result"] and any(
        idkey(a["label"]) == idkey(b["label"]) and _close(a["value"], b["value"]) for a in w["result"]["answers"] for b in step.answers)]
    lines = [[r for x in g["schedules"] if x["title"] == "Calculation" for r in x["rows"]] for g in good]
    final, out = [a["value"] for a in step.answers], []
    for name, how, value in lines[0] if len(lines) > 1 else []:
        if value and any(_close(value, r[2]) for other in lines[1:] for r in other) and not any(_close(value, v) for v in [*final, *(o["value"] for o in out)]):
            out.append({"label": name, "value": value, "how": how, "step": step.id})
    return out[:8]


def _program(text: str) -> str:
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)(?:```|\Z)", text, re.S)
    code = max(blocks, key=len) if blocks else text
    return re.sub(r"^\s*(?:from desk import .*|import (?:pandas|numpy)(?: as \w+)?)\s*$", "", code, flags=re.M).strip()


def _explain(stderr: str, tables: dict[str, pd.DataFrame]) -> str:
    """A Python error in words a second attempt can use."""
    lines = [x for x in stderr.strip().splitlines() if x.strip()]
    last = lines[-1] if lines else "it stopped without a message"
    at = [re.search(r'task\.py", line (\d+)', x) for x in lines]
    where = [i for i, m in enumerate(at) if m]
    shown = f" at: {lines[where[-1] + 1].strip()}" if where and where[-1] + 1 < len(lines) else ""
    hint = ""
    if last.startswith("KeyError"):
        hint = " Columns by table: " + "; ".join(f"{n}: {[c for c in t.columns if not str(c).startswith('_')]}" for n, t in tables.items())
        hint = hint[:700]
    elif "tz" in last or "datetime" in last.casefold():
        hint = " Dates in the tables are pandas Timestamps; compare them with pd.Timestamp(...)."
    elif "NameError" in last:
        hint = f" The tables are: {', '.join(tables)}."
    return f"It stopped with {last}{shown}.{hint}"[:900]


# ------------------------------------------------------------------------------------- one assignment
def work(request: str, files: list[tuple[Path, str]], *, engagement_id: str = "", home: Path | None = None, out_path: Path | None = None,
         gateway: Gateway | None = None, store: Any = None, standing: list[str] = (), log: Callable[[str], None] = lambda s: None,
         cancelled: Callable[[], bool] = lambda: False, budget: float = BUDGET_SECONDS, jurisdiction: str = "", framework: str = "", on: dt.date | None = None) -> Done:
    """Take the user's request and files through to a checked result. ``standing`` holds approved lessons of the engagement; ``jurisdiction``, ``framework`` and ``on``,
    its period end, say which notes of the library apply."""
    from audit_agent.workpapers import maker
    start, done = time.monotonic(), Done(run_id=uuid.uuid4().hex[:12])
    folder = Path(tempfile.mkdtemp(prefix="genesis-mind-"))
    history = History(home / "genesis.sqlite3" if home else None)
    gateway = gateway or Gateway(home)
    try:
        for path, name in files:
            shutil.copy(path, folder / Path(name).name)
        log("Reading the files")
        evidence = Evidence(folder)
        done.sources, done.rules = [name for _, name in files], evidence.rules
        if not evidence.frames and not evidence.rules:
            done.status, done.error = Status.BLOCKED.value, "Nothing could be read from the files: " + ", ".join(evidence.unread or done.sources)
            return done
        done.model, why = maker.choose_model()
        if not done.model:
            done.status, done.error = Status.BLOCKED.value, why
            return done
        mind = Mind(gateway, done.model, engagement_id=engagement_id, log=log, history=history, cancelled=cancelled, budget=budget)
        mind.request, mind.evidence = re.sub(r"\s+", " ", request).strip()[:1500], evidence
        mind.tables = {n: f.df for n, f in evidence.frames.items()}
        about = f"{request} {' '.join(evidence.frames)} {' '.join(c for f in evidence.frames.values() for c in f.kinds)} " \
                + " ".join(r.text for r in evidence.rules[:40])
        where: dict[str, Any] = {"store": store, "engagement_id": engagement_id, "jurisdiction": jurisdiction, "framework": framework, "on": on}
        mind.methods = knowledge.search(about, **where)
        if _ASKS_AMOUNT.search(request):   # what the files are about can drown out what the user asks: the request alone picks one note too
            mind.methods += [n for n in knowledge.search(request, **where, limit=1) if n not in mind.methods]
        done.methods = [m.title for m in mind.methods]
        mind.system = SYSTEM + "\n\nEVIDENCE\n" + evidence.describe(request)
        if mind.methods:
            mind.system += "\n\nMETHOD NOTES (general practice; the client's documents prevail)\n" + "\n".join(
                f"M{n}: {m.shown()[2:]}" for n, m in enumerate(mind.methods, 1))
        if standing:
            mind.system += "\n\nSTANDING INSTRUCTIONS FROM THE USER\n" + "\n".join(f"- {s}" for s in standing)
        mind.known = known_numbers("\n".join([evidence.corpus(), request, *(m.shown() for m in mind.methods), *standing]))

        log("Working out what is asked")
        done.understanding = mind.understand()
        done.objective = done.understanding["objective"]
        history.start_run(done.run_id, engagement_id, done.objective, mind.request)
        log("Planning the work")
        done.steps, done.not_needed = mind.plan(done.understanding)
        def carry_out(step: Step, place: str) -> None:
            if not mind._time_left():
                step.status = Status.CANCELLED if cancelled() else Status.BLOCKED
                step.note = "Not started: " + ("stopped by the user" if cancelled() else "the time set for one assignment was used up")
                return
            log(f"{place}: {step.question[:90]}")
            step.status = Status.RUNNING
            try:
                mind.do(step)
            except (GatewayError, OSError, ValueError, KeyError, TypeError) as exc:  # one step that breaks does not take the others with it
                step.status, step.note = Status.UNRESOLVED, f"It could not be carried out ({type(exc).__name__}: {exc})"[:300]
            history.task(done.run_id, step.contract(engagement_id),
                         AgentResult(step.id, "central", step.status, _brief(step.workings[0]["result"]) if step.workings else f"{len(step.exceptions)} found by the engine", used_model=done.model))

        for n, step in enumerate(done.steps, 1):
            carry_out(step, f"Step {n} of {len(done.steps)}")
        try:
            second = mind.replan(done.steps) if mind._time_left() else []
        except GatewayError:
            second = []
        for step in second:
            carry_out(step, "Trying another way")
            adopt(done.steps, step)
        done.calls = mind.calls
        conclude(done, evidence)
        if out_path and done.steps:
            from audit_agent.genesis import deliver
            log("Writing the working paper")
            done.workpaper = deliver.workbook(done, evidence, out_path)
            done.reply = deliver.reply(done, evidence)
        return done
    except GatewayError as exc:
        done.status, done.error = Status.UNRESOLVED.value, str(exc)
        return done
    finally:
        done.seconds = round(time.monotonic() - start, 1)
        if done.objective:
            history.finish_run(done.run_id, done.status, done.reply[:400] or done.error)
        shutil.rmtree(folder, ignore_errors=True)


def adopt(steps: list[Step], again: Step) -> None:
    """Take what a second round settled into the step it belongs to. What it did not settle leaves that step as it was."""
    old = next(s for s in steps if again.id.startswith(s.id) and s.id != again.id and again.id[len(s.id):].isalpha())
    if again.status in (Status.VERIFIED, Status.REQUIRES_REVIEW):
        steps[steps.index(old)] = again
        again.note = (again.note + f" Planned again after {old.id} could not be carried out.").strip()


def conclude(done: Done, evidence: Evidence) -> None:
    """Bring the steps together. The status is the weakest thing that is true of the whole."""
    merge_repeats(done.steps)
    done.answers = [a for s in done.steps for a in s.answers]
    known = [a["value"] for a in done.answers]
    done.on_the_way = [x for s in done.steps if s.kind == "figure" and s.status == Status.VERIFIED for x in on_the_way(s)
                       if not any(_close(x["value"], v) for v in known)]
    done.exceptions = [e for s in done.steps for e in s.exceptions]
    asked = [s for s in done.steps if not (s.kind == "figure" and s.steps_on_the_way)]
    # a figure on the way matters through the one it leads to: when that one is confirmed, it holds up nothing
    settled = asked and all(s.status == Status.VERIFIED for s in asked if s.kind == "figure")
    done.disputed = [d for s in (asked if settled else done.steps) for d in s.disputed]
    done.limitations = list(dict.fromkeys([*done.understanding.get("missing", []), *(x for s in done.steps for x in s.limitations),
                                           *(f"Could not be read: {u}" for u in evidence.unread), *(f"Not read: the rest of {name}: {why}" for name, notes in evidence.partly.items() for why in notes)]))
    if done.understanding.get("find_exceptions") and done.steps and all(s.kind != "test" for s in done.steps):
        done.limitations.append("Only what the lists and columns show by themselves was looked at. No rule or condition was tested, so other errors would not be seen.")
    states = {s.status for s in asked or done.steps}
    if not done.steps or states <= {Status.UNRESOLVED, Status.BLOCKED, Status.CANCELLED}:
        done.status = Status.UNRESOLVED.value
    elif states & {Status.UNRESOLVED, Status.BLOCKED, Status.CANCELLED, Status.PARTIAL}:
        done.status = Status.PARTIAL.value
    elif states == {Status.VERIFIED} and not done.limitations:
        done.status = Status.VERIFIED.value
    else:
        done.status = Status.REQUIRES_REVIEW.value
