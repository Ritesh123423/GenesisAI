"""Run GenesisAI's audit team on the extra synthetic areas (tests/lab/extra_areas.py) and report what it caught.

For each area: the agents that ran, each planted error caught or missed, and for misses the findings produced and
how the listing was read (table name, columns, number of records, notes), plus findings that match no planted error
(possible false alarms on clean rows). No language model, no server.

Run:  cd /Users/manishapaudel/Documents/audit-agent && timeout 300 nice -n 15 .venv/bin/python -m tests.lab.run_extra [area ...]
"""

from __future__ import annotations

import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from audit_agent.workpapers.readers import inputs  # noqa: E402
from tests.lab.extra_areas import EXTRA, EXTRA_MUST_FIND  # noqa: E402


def run_area(area: str) -> dict:
    book, planted = EXTRA[area]()
    folder = Path(tempfile.mkdtemp(prefix="genesis_extra_"))
    book.save(folder / "client.xlsx")
    began = time.time()
    try:
        data = inputs(folder)
        found = data.procedures()
        error = ""
    except Exception as e:  # noqa: BLE001
        data, found, error = None, [], f"{type(e).__name__}: {e}"
    lines = [f for p in found for f in p.findings]
    text = "\n".join(lines)
    patterns = EXTRA_MUST_FIND[area]
    result = []
    for what, pat in zip(planted, patterns):
        result.append((what, pat, bool(re.search(pat, text))))
    matched_lines = {i for i, line in enumerate(lines) for pat in patterns if re.search(pat, line)}
    other = [line for i, line in enumerate(lines) if i not in matched_lines]
    return {"area": area, "planted": planted, "result": result, "found": found, "data": data, "error": error,
            "other": other, "seconds": time.time() - began, "mismatch": len(planted) != len(patterns)}


def show(r: dict) -> None:
    caught = sum(ok for _, _, ok in r["result"])
    print(f"\n=== {r['area'].upper()}  caught {caught}/{len(r['result'])}  ({r['seconds']:.1f}s)")
    if r["mismatch"]:
        print(f"  !! {len(r['planted'])} planted but {len(EXTRA_MUST_FIND[r['area']])} patterns")
    if r["error"]:
        print(f"  CRASH: {r['error']}")
        return
    d = r["data"]
    print(f"  period_end={d.period_end}  unread={d.unread}  statements={[s.name for s in d.statements]}")
    for p in r["found"]:
        print(f"  agent: {getattr(p, 'agent', '?')} | {p.kind} | {p.title} | {len(p.findings)} finding(s)")
    if not r["found"]:
        print("  agent: none ran")
    for what, pat, ok in r["result"]:
        print(f"  [{'CAUGHT' if ok else 'MISSED'}] {what}")
    if not all(ok for _, _, ok in r["result"]):
        for t in d.tables:
            print(f"  read table {t.name!r}: {len(t.records)} records; header row {t.header_row}")
            print(f"    columns: {[(c, t.kinds.get(c)) for c in t.columns]}")
            if t.notes:
                print(f"    notes: {t.notes[:4]}")
        print("  findings produced:")
        for p in r["found"]:
            for f in p.findings:
                print(f"    - ({p.kind}) {f[:400]}")
            if p.kind == "consistency":
                rels = [row for row in p.rows if len(row) == 3]
                print(f"    relations/checks: {[row[0] for row in rels][:10]}")
    if r["other"]:
        print("  findings matching no planted error (check for false alarms):")
        for f in r["other"]:
            print(f"    ? {f[:300]}")


def main(areas: list[str]) -> int:
    chosen = areas or list(EXTRA)
    results = [run_area(a) for a in chosen]
    for r in results:
        show(r)
    total = sum(len(r["result"]) for r in results)
    caught = sum(ok for r in results for _, _, ok in r["result"])
    print(f"\nSUMMARY: {caught}/{total} planted errors caught over {len(results)} areas")
    for r in results:
        c = sum(ok for _, _, ok in r["result"])
        agents = sorted({getattr(p, "agent", "?") for p in r["found"]})
        print(f"  {r['area']:20s} {c}/{len(r['result'])}  agents={agents}  other_findings={len(r['other'])}")
    return 0 if caught == total else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
