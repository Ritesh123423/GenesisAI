"""Ask the requests of UNSEEN.md of the application with the real local model, once each, and hold the workbooks against the right figures.

    .venv/bin/python benchmark/unseen.py [--only 3,7] [--out DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import run  # noqa: E402
import unseen_files  # noqa: E402


def requests() -> list[tuple[int, str, str]]:
    found = re.findall(r"^\| (\d+) \| ([^|]+) \| ([^|]+) \|", (HERE / "UNSEEN.md").read_text(encoding="utf-8"), re.M)
    return list({int(n): (int(n), f.strip(), q.strip()) for n, f, q in reversed(found)}.values())[::-1]


def _text(v: object) -> str:
    return v.strftime("%d-%m-%Y %b %B %Y") if isinstance(v, (date, datetime)) else str(v).strip().casefold() if v is not None else ""


def held(book: Path, wanted: dict) -> tuple[int, int, list[str]]:
    """(rows found with all their figures, rows wanted, what is missing) in the sheet that has the most of them."""
    best: tuple[int, int, list[str]] = (0, len(wanted["rows"]), list(wanted["rows"]))
    for ws in load_workbook(book, data_only=True):
        if ws.title in ("Checks", "Revision log"):
            continue
        rows = [[c.value for c in r] for r in ws.iter_rows()]
        found, missing, places = 0, [], []
        for name, figures in wanted["rows"].items():
            hit = None
            for at, row in enumerate(rows):
                texts = " | ".join(_text(v).casefold() for v in row)
                if not all(part.casefold() in texts for part in name.split("|")):
                    continue
                days = [v.date() if isinstance(v, datetime) else v for v in row if isinstance(v, date)]
                numbers = [abs(float(v)) for v in row if isinstance(v, (int, float)) and not isinstance(v, bool)]
                if all(f in days if isinstance(f, date) else any(abs(x - abs(f)) < 0.0151 or f and abs(x * 100 - abs(f)) < 0.0151 for x in numbers) or not f for f in figures):
                    hit = at
                    break
            if hit is None:
                missing.append(name)
            else:
                found += 1
                places.append(hit)
        if wanted["order"] and places != sorted(places):
            missing.append("(order)")
        if found > best[0]:
            best = (found, len(wanted["rows"]), missing)
    return best


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default=str(HERE / "results" / "unseen"))
    a = ap.parse_args()
    only = {int(n) for n in a.only.split(",") if n}
    out, files, right = Path(a.out), HERE / "generated" / "unseen", unseen_files.right()
    out.mkdir(parents=True, exist_ok=True)
    unseen_files.make(files)
    app = run.App()
    ids: dict[str, str] = {}
    session = None
    for number, file, request in requests():
        if only and number not in only:
            continue
        began, last = time.time(), {}
        if file != "↳":
            session = None
            if file not in ids:
                ids[file] = app.upload(files / file)[1]["evidence"]["id"]
        link, answer = app.send("POST", f"/api/engagements/{app.engagement}/assistant/turn", {"prompt": request + run.PAGE, "evidence_ids": [] if session else [ids[file]], "task_mode": "auto", "session_id": session})
        while line := answer.readline().decode():
            if line.startswith("data: "):
                last = json.loads(line[6:])
                session = last.get("session_id") or session
        link.close()
        text = last.get("content") or last.get("message") or ""
        (out / f"{number:02}.md").write_text(f"{request}\n[{last.get('status')}; {time.time() - began:.0f}s]\n\n{text}\n{json.dumps((last.get('clarification') or {}).get('options') or [], ensure_ascii=False)}\n", encoding="utf-8")
        made, seen = "no workbook", ""
        if last.get("artifacts"):
            path = out / f"{number:02}.xlsx"
            path.write_bytes(app.download(last["artifacts"][0]["download_url"]))
            found, of, missing = held(path, right[number])
            made, seen = f"rows with every figure right {found}/{of}", f" missing: {', '.join(missing[:6])}" if missing else ""
        print(f"{number:2} {last.get('status')} {time.time() - began:.0f}s {made}{seen}", flush=True)
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
