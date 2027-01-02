"""How many patterns and listed words the program reads a message with. The number may go down, never up: a wording that is read wrongly has
a general cause, and one more pattern or word for it does not mend that cause.

Two groups are counted, each with limits of its own in ci/baseline.json:

* ``planner``: the planner and its rules;
* ``readers``: the modules that read what a message asks for, its days, its empty cells and what it wants taken out.

Counted are the calls of the ``re`` module, the alternatives inside their patterns, and the words in the word lists of a module, so that
neither a longer pattern nor a new list passes as nothing. For the readers the lists inside a function count as well.

    python ci/planner_patterns.py
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ("audit_agent/genesis/planner.py", "audit_agent/genesis/rules.py")
READERS = ("audit_agent/workpapers/asked.py", "audit_agent/genesis/when.py", "audit_agent/genesis/blanks.py", "audit_agent/genesis/removal.py", "audit_agent/genesis/intent.py")
GROUPS = {"planner": FILES, "readers": READERS}
_CALLS = {"compile", "search", "match", "fullmatch", "sub", "subn", "split", "findall", "finditer"}


def _texts(node: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _lists_inside(tree: ast.Module) -> list[ast.AST]:
    """The lists of words written inside functions and classes: two or more words and nothing else."""
    return [n for top in tree.body if isinstance(top, (ast.FunctionDef, ast.ClassDef)) for n in ast.walk(top)
            if isinstance(n, (ast.Set, ast.List, ast.Tuple)) and len(n.elts) > 1 and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in n.elts)]


def count(source: str, inside: bool = False) -> dict[str, int]:
    """``inside``: the lists of words inside functions count too."""
    tree = ast.parse(source)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id == "re" and n.func.attr in _CALLS]
    lists: list[ast.AST] = [n.value for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None and not (isinstance(n.value, ast.Call) and n.value in calls)
                            and isinstance(n.value, (ast.Tuple, ast.List, ast.Set, ast.Dict, ast.Call, ast.BinOp, ast.SetComp, ast.DictComp, ast.ListComp) if inside else (ast.Tuple, ast.List, ast.Set, ast.Dict, ast.Call))]
    lists += _lists_inside(tree) if inside else []
    return {"patterns": len(calls), "alternatives": sum(t.count("|") for c in calls for a in c.args[:1] for t in _texts(a)), "listed_words": sum(len(t.split()) + t.count("|") for v in lists for t in _texts(v))}


def total(root: Path = ROOT, group: str = "planner") -> dict[str, int]:
    out = {"patterns": 0, "alternatives": 0, "listed_words": 0}
    for name in GROUPS[group]:
        for k, n in count((root / name).read_text(encoding="utf-8"), group == "readers").items():
            out[k] += n
    return out


def main() -> int:
    """1 when a count is over its limit, which fails the daily check."""
    limits, over = json.loads((ROOT / "ci" / "baseline.json").read_text()), False
    for group in GROUPS:
        now, most = total(group=group), limits[group]
        print("\n".join(f"{group} {k}: {n} (limit {most[k]})" for k, n in now.items()))
        over = over or any(now[k] > most[k] for k in now)
    return int(over)


if __name__ == "__main__":
    raise SystemExit(main())
