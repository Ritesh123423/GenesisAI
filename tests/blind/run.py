"""Blind evaluation: give the system files and a request it was not built for, and mark what it reports.

    python -m tests.blind.run dev                    the six development cases, new system
    python -m tests.blind.run dev --system maker     the same, with the earlier workpaper maker (the baseline)
    python -m tests.blind.run holdout --seed 7       the hold-out cases: to measure, never to tune
    python -m tests.blind.run dev --only payroll,forex

The answer key stays in this process; the system gets a folder of files and the request, nothing else.
"""

from __future__ import annotations

import argparse
import importlib
import json
import random
import re
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any

from .case import Case, Key


def _numbers(text: str) -> list[float]:
    out = []
    for m in re.finditer(r"(?<![\w.])-?\(?\d[\d,]*(?:\.\d+)?", text):
        try:
            out.append(float(m.group().replace(",", "").replace("(", "")))
        except ValueError:
            pass
    return out


def _has(text: str, name: str) -> bool:
    return re.search(rf"(?<![0-9A-Za-z]){re.escape(name)}(?![0-9A-Za-z])", text, re.I) is not None


def mark(key: Key, result: dict[str, Any]) -> dict[str, Any]:
    """Figures right, exceptions found, clean items wrongly raised, points that had to be said."""
    values = [abs(v) for v in result["values"]]
    figures = {f.label: any(abs(v - abs(f.value)) <= f.tolerance for v in values) for f in key.figures}
    raised = " \n ".join(result["raised"])
    flags = {f"{f.names[0]} ({f.why})": any(_has(raised, n) for n in f.names) for f in key.flags}
    wrong = [c for c in key.clean if _has(raised, c)]
    said = {p: re.search(p, result["text"], re.I | re.S) is not None for p in key.must_say}
    points = list(figures.values()) + list(flags.values()) + list(said.values())
    return {"figures": figures, "flags": flags, "wrongly_raised": wrong, "said": said, "status": result["status"],
            "got": sum(points), "of": len(points), "passed": all(points) and not wrong}


# ------------------------------------------------------------------------------------- the systems
def _watched(m: Any) -> None:
    """Print every program as it is made (development only), so that a slow or wrong step is seen while it happens."""
    if getattr(m.Mind, "watched", False):
        return
    working = m.Mind._working

    def shown(self: Any, step: Any, by: str, *rest: Any, **more: Any) -> Any:
        start = time.monotonic()
        w = working(self, step, by, *rest, **more)
        print(f"   | {step.id} {by}, {w['attempts']} attempt(s), {time.monotonic() - start:.0f}s: {m._brief(w['result'])[:200]} {w['problem'][:300]}\n"
              + "\n".join("   |     " + x for x in w["code"].splitlines()), flush=True)
        return w
    m.Mind._working, m.Mind.watched = shown, True


WATCH = False


def mind(request: str, folder: Path, out: Path) -> dict[str, Any]:
    from audit_agent.genesis import mind as m
    if WATCH:
        _watched(m)
    done = m.work(request, [(p, p.name) for p in sorted(folder.iterdir())], out_path=out / "workpaper.xlsx", log=lambda s: print("   ·", s, flush=True))
    (out / "trace.json").write_text(json.dumps(done.trace(), indent=1, default=str))
    return {"status": done.status, "text": done.reply, "values": [a["value"] for a in [*done.answers, *done.on_the_way] if isinstance(a["value"], (int, float))],
            "raised": [f"{f['item']} {' '.join(str(v) for v in f.get('record', {}).values())}" for f in done.exceptions]}


def maker(request: str, folder: Path, out: Path) -> dict[str, Any]:
    """The baseline. Marked generously: a figure anywhere in the workbook counts, and so does an item in any table that does
    not simply list the whole population."""
    from openpyxl import load_workbook

    from audit_agent.workpapers import maker as mk
    done = mk.make(request, [(p, p.name) for p in sorted(folder.iterdir())], log=lambda s: print("   ·", s, flush=True))
    text = "\n".join([done.error, *(str(f) for f in done.figures), *(x for p in done.procedures for x in p.findings)])
    values, raised = _numbers(text), [text]
    path = done.path
    if path:
        for ws in load_workbook(path, data_only=False):
            rows = [[str(v) for v in r if v not in (None, "")] for r in ws.iter_rows(values_only=True)]
            values += [v for r in ws.iter_rows(values_only=True) for v in r if isinstance(v, (int, float))]
            if len(rows) <= 24:
                raised += [" ".join(r) for r in rows]
    return {"status": "done" if path else f"no output: {done.error[:80]}", "text": "\n".join(raised), "values": values, "raised": raised}


SYSTEMS = {"mind": mind, "maker": maker}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", choices=["dev", "holdout"])
    ap.add_argument("--system", default="mind", choices=list(SYSTEMS))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--watch", action="store_true", help="print every program as it is made; for development cases only")
    args = ap.parse_args()
    global WATCH
    WATCH = args.watch and args.cases == "dev"
    cases: list[Case] = importlib.import_module(f"tests.blind.{args.cases}").CASES
    if args.only:
        cases = [c for c in cases if c.name in args.only.split(",")]
    root = Path(args.out or tempfile.mkdtemp(prefix="blind-"))
    table = []
    for c in cases:
        folder, out = Path(tempfile.mkdtemp(prefix="case-")), root / f"{c.name}-{args.seed}-{args.system}"
        out.mkdir(parents=True, exist_ok=True)
        key = c.build(random.Random(args.seed), folder)
        print(f"== {c.name}: {c.request}", flush=True)
        start = time.monotonic()
        try:
            result = SYSTEMS[args.system](c.request, folder, out)
        except Exception:
            traceback.print_exc()
            result = {"status": "crashed", "text": "", "values": [], "raised": []}
        m = mark(key, result)
        m["seconds"] = round(time.monotonic() - start)
        (out / "mark.json").write_text(json.dumps(m, indent=1, default=str))
        (out / "reply.md").write_text(result["text"])
        missed = [k for part in ("figures", "flags", "said") for k, ok in m[part].items() if not ok]
        print(f"   -> {m['got']}/{m['of']}  wrongly raised {len(m['wrongly_raised'])}  status {m['status']}  {m['seconds']}s"
              + (f"\n      missed: {missed}" if missed else "") + (f"\n      wrong: {m['wrongly_raised']}" if m["wrongly_raised"] else ""), flush=True)
        table.append((c.name, m))
    got, of = sum(m["got"] for _, m in table), sum(m["of"] for _, m in table)
    print(f"\nTOTAL {got}/{of} points; {sum(m['passed'] for _, m in table)}/{len(table)} assignments fully right; "
          f"{sum(len(m['wrongly_raised']) for _, m in table)} clean items wrongly raised; results in {root}")


if __name__ == "__main__":
    main()
