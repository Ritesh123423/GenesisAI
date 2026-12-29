"""Asks GenesisAI one question about each made-up file, the way the chat page does, and keeps everything it answers.

    python benchmark/run.py [--only 03,07] [--out benchmark/results]

A separate copy of the application is started on an empty workspace in a temporary folder, with the real local model, so no real
engagement is touched. For each case: sign in, upload the files, open a new chat, send the question with the files attached, read the
events until the answer is final, and download every file that came back. Only the first answer counts; nobody helps it along.

The points counted here are a first look (is the right figure in the answer or its workbook?). Whether an answer is right, traceable and
useful is judged by reading it; that judgement is in REPORT.md."""

from __future__ import annotations

import argparse
import base64
import io
import json
import re
import shutil
import sys
import tempfile
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import generate  # noqa: E402

from audit_agent.web.server import WebAppState, make_handler  # noqa: E402

LIMIT = 1500  # seconds for one question


# the page adds the user's preferences to every message; the benchmark sends what the page sends
PAGE = ("\n\n[Response preferences: Act as an audit assistant. Reference approved audit knowledge where relevant. Answer clearly and completely, with figures stated explicitly. "
        "Engagement context: FY2026 Inventory & AP Review (FY 2026 Q3).]")


class App:
    """The application as the page sees it: HTTP on this computer only."""

    def __init__(self) -> None:
        base = Path(tempfile.mkdtemp(prefix="genesis-benchmark-"))
        shutil.copytree(HERE.parent / "knowledge_base", base / "knowledge_base")   # the same notes the real application starts with
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(WebAppState(workspace_dir=str(base / "workspace"), output_dir=str(base / "output"))))
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.session = ""
        link, answer = self.send("POST", "/api/auth/login", {"email": "auditor@genesisai.local", "password": "Auditor@1234"})   # the demo account of a new workspace
        self.session = answer.getheader("Set-Cookie", "").split(";")[0]                                  # the session is a cookie, as in a browser
        answer.read()
        link.close()
        self.engagement = self.call("GET", "/api/engagements")[1]["engagements"][0]["id"]

    def send(self, method: str, path: str, body: object = None):
        link = HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=LIMIT)
        link.request(method, path, None if body is None else json.dumps(body), {"Content-Type": "application/json", **({"Cookie": self.session} if self.session else {})})
        return link, link.getresponse()

    def call(self, method: str, path: str, body: object = None) -> tuple[int, dict]:
        link, answer = self.send(method, path, body)
        data = answer.read()
        link.close()
        return answer.status, json.loads(data or b"{}")

    def download(self, url: str) -> bytes:
        link, answer = self.send("GET", url)
        data = answer.read()
        link.close()
        return data

    def upload(self, path: Path) -> tuple[int, dict]:
        return self.call("POST", "/api/evidence/upload", {"engagement_id": self.engagement, "filename": path.name, "category": "OTHER", "content_base64": base64.b64encode(path.read_bytes()).decode()})

    def ask(self, question: str, files: list[str]) -> list[tuple[float, str, dict]]:
        began, seen, name = time.time(), [], ""
        link, answer = self.send("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": question + PAGE, "evidence_ids": files, "task_mode": "auto"})
        if answer.status != 200:
            return [(round(time.time() - began, 1), "refused", {"http": answer.status, **json.loads(answer.read() or b"{}")})]
        while line := answer.readline().decode():
            if line.startswith("event: "):
                name = line[7:].strip()
            elif line.startswith("data: "):
                seen.append((round(time.time() - began, 1), name, json.loads(line[6:])))
        link.close()
        return seen


def text_of(name: str, data: bytes) -> str:
    """The words and numbers of a file that came back, to look for the right figures in it."""
    if name.lower().endswith(".xlsx"):
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(data), data_only=True)
        return "\n".join(" | ".join(str(v) for v in row if v is not None) for ws in book for row in ws.iter_rows(values_only=True))
    if name.lower().endswith(".pdf"):
        from pypdf import PdfReader
        return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
    return data.decode("utf-8", "replace") if name.lower().endswith((".csv", ".md", ".txt", ".json")) else ""


def has(text: str, wanted: list) -> bool:
    numbers = [float(n.replace(",", "")) for n in re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?", text)]
    words = re.sub(r"\s+", " ", text).lower()
    return any(any(abs(n - w) < 0.0051 for n in numbers) if isinstance(w, (int, float)) else str(w).lower() in words for w in wanted)


def count(case: dict, folder: Path, files: list[str]) -> dict:
    """The first look, from the saved reply and files."""
    reply = (folder / "reply.md").read_text().split("\n\n", 1)[1]
    texts = [text_of(n, (folder / Path(n).name).read_bytes()) for n in files]
    points = [{"point": p["label"], "in_reply": has(reply, p["any_of"]), "in_files": any(has(t, p["any_of"]) for t in texts)} for p in case["right"]]
    return {"points": points, "found": sum(p["in_reply"] or p["in_files"] for p in points), "of": len(points)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="", help="case numbers, such as 03,07")
    ap.add_argument("--ask", default="", help="ask this instead of the case's own question (to compare wordings; use with --only and --out)")
    ap.add_argument("--out", type=Path, default=HERE / "results")
    ap.add_argument("--recount", action="store_true", help="count the points of the saved answers again, asking nothing")
    args = ap.parse_args()
    files = HERE / "generated"
    cases = {k: c for k, c in generate.make(files).items() if not args.only or k[:2] in args.only.split(",")}
    if args.recount:
        for key, case in cases.items():
            if (saved := args.out / key / "result.json").exists():
                done = json.loads(saved.read_text())
                done |= count(case, saved.parent, done["files_back"])
                saved.write_text(json.dumps(done, indent=1, ensure_ascii=False))
                print(f"{key}: {done['found']}/{done['of']}, {done['seconds']:.0f}s, {done['status']}; missed: {', '.join(p['point'] for p in done['points'] if not (p['in_reply'] or p['in_files']))}")
        return
    app = App()
    for key, case in cases.items():
        case["question"] = args.ask or case["question"]
        folder = args.out / key
        folder.mkdir(parents=True, exist_ok=True)
        ids, uploads = [], []
        for name in case["attach"]:
            status, got = app.upload(files / name)
            item = got.get("evidence") or {}
            uploads.append({"file": name, "http": status, "error": got.get("error"), **{k: item.get(k) for k in ("processing_status", "validation_error", "metadata", "document_type") if item.get(k)}})
            if item.get("id"):
                ids.append(item["id"])
        events = app.ask(case["question"], ids)   # as on the page: the question goes even when a file was refused
        seconds, last, final = events[-1] if events else (0, "nothing", {})
        reply = final.get("content") or final.get("message") or final.get("error") or ""
        made = []
        for a in final.get("artifacts") or []:
            data = app.download(a["download_url"]) if a.get("download_url") else b""
            (folder / Path(a["filename"]).name).write_bytes(data)
            made.append(a["filename"])
        (folder / "reply.md").write_text(f"**{case['question']}**\n\n{reply}\n")
        done = {"case": key, "question": case["question"], "uploads": uploads, "ended_with": last, "status": final.get("status"), "seconds": seconds, "files_back": made,
                "tools": [p.get("tool") for _, n, p in events if n == "tool_start"], "errors": [p for _, n, p in events if n in ("error", "refused")],
                **count(case, folder, made)}
        (folder / "events.json").write_text(json.dumps(events, indent=1, ensure_ascii=False))
        (folder / "result.json").write_text(json.dumps(done, indent=1, ensure_ascii=False))
        print(f"{key}: {seconds:.0f}s, {last} {done['status'] or ''}, first look {done['found']}/{done['of']}, uploads {[u['http'] for u in uploads]}, tools {done['tools']}, files {made}", flush=True)


if __name__ == "__main__":
    main()
