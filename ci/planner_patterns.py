"""How many patterns the planner and its rules hold. The number may go down, never up: a wording that is read wrongly has a general cause,
and one more pattern for it does not mend that cause.

Counted are the calls of the ``re`` module, the alternatives inside their patterns, and the words in the word lists of the two modules, so
that neither a longer pattern nor a new list passes as nothing.

    python ci/planner_patterns.py
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ("audit_agent/genesis/planner.py", "audit_agent/genesis/rules.py")
_CALLS = {"compile", "search", "match", "fullmatch", "sub", "subn", "split", "findall", "finditer"}


def _texts(node: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def count(source: str) -> dict[str, int]:
    tree = ast.parse(source)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and n.func.value.id == "re" and n.func.attr in _CALLS]
    lists = [n.value for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None and not (isinstance(n.value, ast.Call) and n.value in calls)
             and isinstance(n.value, (ast.Tuple, ast.List, ast.Set, ast.Dict, ast.Call))]
    return {"patterns": len(calls), "alternatives": sum(t.count("|") for c in calls for a in c.args[:1] for t in _texts(a)), "listed_words": sum(len(t.split()) + t.count("|") for v in lists for t in _texts(v))}


def total(root: Path = ROOT) -> dict[str, int]:
    out = {"patterns": 0, "alternatives": 0, "listed_words": 0}
    for name in FILES:
        for k, n in count((root / name).read_text(encoding="utf-8")).items():
            out[k] += n
    return out


if __name__ == "__main__":
    now, most = total(), json.loads((ROOT / "ci" / "baseline.json").read_text())["planner"]
    print("\n".join(f"{k}: {n} (limit {most[k]})" for k, n in now.items()))
    raise SystemExit(any(now[k] > most[k] for k in now))
