"""Ask the sealed requests of the application with the real local model, once each, and score the answers.

    .venv/bin/python benchmark/sealed.py [--set 2] [--only 3,7] [--out DIR]

The texts stand in sealed_requests.local.md (sealed_requests_2.local.md), on this computer only. SEALED.md (SEALED_2.md) holds the SHA-256 of each, and nothing is asked when one of them is
missing or was changed. Nothing in the application may be changed because of what comes out here; see SEALED.md.
"""
from __future__ import annotations

import argparse
import colorsys
import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import sealed_files  # noqa: E402
import sealed_files_2  # noqa: E402

SEALS, TEXTS = HERE / "SEALED.md", HERE / "sealed_requests.local.md"
SETS: dict[int, tuple[Path, Path, Any]] = {1: (SEALS, TEXTS, sealed_files), 2: (HERE / "SEALED_2.md", HERE / "sealed_requests_2.local.md", sealed_files_2)}
SKIP = ("Checks", "Revision log")
HUES = {"green": (70, 170), "blue": (185, 265)}


class SealBroken(Exception):
    """The texts are not the ones that were sealed, so a score would mean nothing."""


def seals(page: Path = SEALS) -> list[tuple[int, str, str]]:
    """What the repository holds: number, file and SHA-256 of each request."""
    found = re.findall(r"^\| (\d+) \| ([^|]+) \| ([0-9a-f]{64}) \|$", page.read_text(encoding="utf-8"), re.M)
    if not found:
        raise SealBroken(f"{page.name} holds no SHA-256 of any request")
    return [(int(n), f.strip(), sha) for n, f, sha in found]


def requests(page: Path = SEALS, local: Path = TEXTS) -> list[tuple[int, str, str]]:
    """Number, file and text of every request. All of them must be the sealed ones, also when only some are to be asked."""
    if not local.is_file():
        raise SealBroken(f"the texts of the requests are not on this computer ({local})")
    sealed, held = seals(page), re.findall(r"^\| (\d+) \| (.+) \|$", local.read_text(encoding="utf-8"), re.M)
    texts = {int(n): q.strip() for n, q in held}
    numbers = [n for n, _, _ in sealed]
    if sorted(int(n) for n, _ in held) != sorted(numbers) or len(set(numbers)) != len(numbers):
        raise SealBroken(f"{local.name} does not hold the {len(numbers)} requests of {page.name}, each once")
    changed = [n for n, _, sha in sealed if hashlib.sha256(texts[n].encode()).hexdigest() != sha]
    if changed:
        raise SealBroken(f"the text of request {', '.join(map(str, changed))} is not the one that was sealed")
    return [(n, f, texts[n]) for n, f, _ in sealed]


def _text(v: Any) -> str:
    return v.strftime("%d-%m-%Y %b %B %Y").casefold() if isinstance(v, (date, datetime)) else str(v).strip().casefold() if v is not None else ""


def _typed(cell: str) -> Any:
    """A cell of a table in the reply: its figure or its day, when it is one."""
    bare = re.sub(r"[*₹%\s]|(?<=\d),(?=\d)|\brs\.?", "", cell, flags=re.I)
    if day := re.fullmatch(r"(\d\d)-(\d\d)-(\d{4})", bare):
        return date(int(day[3]), int(day[2]), int(day[1]))
    return float(bare) if re.fullmatch(r"-?\d+(\.\d+)?", bare) else cell.strip().strip("*")


def tables(book: Any, reply: str) -> dict[str, list[list[Any]]]:
    """The rows of every sheet; the tables and lines of the reply when no workbook was made."""
    if book is not None:
        return {ws.title: [[c.value for c in row] for row in ws.iter_rows()] for ws in book if ws.title not in SKIP}
    rows = []
    for line in reply.splitlines():
        cells = [_typed(c) for c in line.strip().strip("|").split("|")] if "|" in line else [line, *(float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", line))]
        rows.append(cells)
    return {"reply": rows}


def _names(name: str, row: str) -> bool:
    return name.startswith("*") or all(any(one.casefold() in row for one in part.split("=")) for part in name.split("|"))


def _bears(wanted: list[Any], row: list[Any]) -> bool:
    days = [v.date() if isinstance(v, datetime) else v for v in row if isinstance(v, date)]
    numbers = [abs(float(v)) for v in row if isinstance(v, (int, float)) and not isinstance(v, bool)]
    texts = [_text(v) for v in row if isinstance(v, str)]
    return all(f in days if isinstance(f, date) else any(re.search(rf"\b{f}\b", t, re.I) for t in texts) if isinstance(f, str) else not f or any(abs(x - abs(f)) < 0.0151 or abs(x * 100 - abs(f)) < 0.0151 for x in numbers) for f in wanted)


def _hue(cell: Any) -> str:
    code = cell.fill.fgColor.rgb if cell.fill and cell.fill.fill_type == "solid" else None
    if not isinstance(code, str) or len(code) != 8:
        return ""
    hue, _, strength = colorsys.rgb_to_hsv(*(int(code[n:n + 2], 16) / 255 for n in (2, 4, 6)))
    return next((name for name, (low, high) in HUES.items() if strength > 0.1 and low <= hue * 360 <= high), "another colour")


def judge(book: Any, reply: str, want: dict[str, Any]) -> tuple[str, str]:
    """("fully right" | "partly right" | "wrong", what is missing or too much)."""
    best: tuple[int, int, list[str]] | None = None
    for title, rows in tables(book, reply).items():
        places, problems = [], []
        for name, figures in want["rows"].items():
            hit = next((n for n, row in enumerate(rows) if n not in places and _names(name, " | ".join(map(_text, row))) and _bears(figures, row)), None)
            if hit is None:
                problems.append(f"{name}: not there or a figure is not right")
            else:
                places.append(hit)
        if want["order"] and places != sorted(places):
            problems.append("the order")
        extra = sorted({x for row in rows if sum(v is not None for v in row) > 1 for x in want["never"] if x.casefold() in " | ".join(map(_text, row))}) if places else []
        problems += [f"not asked for: {', '.join(extra[:4])}"] if extra else []
        look = want["look"]
        if book is not None and places and look:
            ws = book[title]
            head = next((r for r in range(min(places), 0, -1) if sum(isinstance(c.value, str) for c in ws[r]) > 1), 1)
            if "header" in look and _hue(ws.cell(head, next(c.column for c in ws[head] if c.value is not None))) != look["header"]:
                problems.append(f"the header is not {look['header']}")
            if look.get("bold_total") and not any(c.font.b for row in ws.iter_rows() for c in row if re.match(r"(grand\s+)?total", _text(c.value))):
                problems.append("the total is not bold")
        if look.get("sheet") and (book is None or look["sheet"].casefold() not in [s.casefold() for s in book.sheetnames]):
            problems.append(f"no sheet {look['sheet']}")
        if best is None or (len(places), -len(problems)) > best[:2]:
            best = (len(places), -len(problems), problems)
    found, _, problems = best or (0, 0, ["nothing"])
    return ("fully right" if not problems else "partly right" if found else "wrong"), f"{found}/{len(want['rows'])}" + ("; " + "; ".join(problems[:4]) if problems else "")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", type=int, choices=sorted(SETS), default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    page, local, made = SETS[a.set]
    try:
        asked = requests(page, local) if a.set > 1 else requests()
    except SealBroken as why:
        raise SystemExit(f"Not run: {why}.") from None
    import run
    only = {int(n) for n in a.only.split(",") if n}
    name = "sealed" if a.set == 1 else f"sealed_{a.set}"
    out, files, right = Path(a.out or HERE / "results" / name), HERE / "generated" / name, made.right()
    out.mkdir(parents=True, exist_ok=True)
    made.make(files)
    app = run.App()
    ids: dict[str, str] = {}
    session, score, false, began = None, {"fully right": 0, "partly right": 0, "wrong": 0}, [], time.time()
    for number, file, request in asked:
        if only and number not in only:
            continue
        start, last = time.time(), {}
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
        reply, status = last.get("content") or last.get("message") or "", last.get("status") or "FAILED"
        (out / f"{number:02}.md").write_text(f"{request}\n[{status}; {time.time() - start:.0f}s]\n\n{reply}\n{json.dumps((last.get('clarification') or {}).get('options') or [], ensure_ascii=False)}\n", encoding="utf-8")
        book = None
        if last.get("artifacts") and last["artifacts"][0].get("download_url"):
            path = out / f"{number:02}.xlsx"
            path.write_bytes(app.download(last["artifacts"][0]["download_url"]))
            book = load_workbook(path, data_only=True)
        verdict, why = judge(book, reply, right[number])
        score[verdict] += 1
        if status == "COMPLETED" and verdict != "fully right":
            false.append(number)
        print(f"{number:2} {verdict:12} {status} {time.time() - start:.0f}s {why}", flush=True)
    line = ", ".join(f"{n} {k}" for k, n in score.items()) + f"; false Completed {len(false)}{' ' + str(false) if false else ''}; {(time.time() - began) / 60:.0f} minutes"
    print("SEALED:", line, flush=True)
    (out / "score.txt").write_text(line + "\n", encoding="utf-8")
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
