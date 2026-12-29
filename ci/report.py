"""One report a day from the results of the checks: a file, a line in the history, and one GitHub issue.

    python ci/report.py build   --results DIR --history runs.json --out DIR
    python ci/report.py publish --out DIR [--artifact URL]"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Kathmandu")
LABEL = "daily-report"
EXPECTED = {"tests": "Tests", "lint": "Lint", "types": "Type checks", "dependencies": "Dependency scan", "secrets": "Secret scan",
            "client-data": "No client files on GitHub", "practice": "Practice assignment (local model)",
            "live-server": "Live server check", "ai-review": "AI review"}
STATUSES = ("Failed", "Blocked", "Warning", "Passed")
MARK = {"Passed": "✅ Passed", "Warning": "🟡 Warning", "Failed": "❌ Failed", "Blocked": "⛔ Blocked"}
KEYS = re.compile(r"sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{30,}|gsk_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{20,}")


def clean(text: object, limit: int = 300) -> str:
    """Text from tools, made safe for a public page: no keys, no mentions, no markup, one line."""
    text = KEYS.sub("[removed]", re.sub(r"\s+", " ", str(text)).strip())[:limit]
    return text.replace("`", "'").replace("<", "&lt;").replace("|", "\\|").replace("@", "@\u200b")


def block(lines: list[str], most: int) -> list[str]:
    shown = [KEYS.sub("[removed]", re.sub(r"\s+", " ", str(x)))[:240].replace("```", "'''") for x in lines[:most]]
    return ["```text", *shown, *([f"... and {len(lines) - most} more, in the attached report"] if len(lines) > most else []), "```"]


def collect(folder: Path, spare: Path | None = None) -> dict[str, dict]:
    """Every expected check has a line. One that left no result failed; it is never left out or taken as passed.

    ``spare`` holds what ran on Linux because no Mac was free. It counts where the Mac left nothing, and says what a Mac still has to do."""
    found = {}
    for name in EXPECTED:
        try:
            file = folder / f"{name}.json"
            on_linux = not file.exists() and spare is not None and (spare / f"{name}.json").exists()
            r = json.loads(((spare if on_linux and spare else folder) / f"{name}.json").read_text())
            if on_linux and name == "tests":
                waiting = sum("macOS" in t["reason"] for t in r.get("blocked") or [])
                r["summary"] = f"on Linux, without a Mac: {r['summary']}; {waiting} of the blocked ones need a Mac"
                if waiting and r["status"] == "Passed":
                    r["status"] = "Warning"
            if r["status"] not in STATUSES:
                raise ValueError(f"unknown status {r['status']}")
            found[name] = r
        except FileNotFoundError:
            found[name] = {"status": "Failed", "summary": "left no result: its job stopped before the check finished", "details": [], "counts": {}}
        except (ValueError, KeyError, TypeError) as e:
            found[name] = {"status": "Failed", "summary": f"left a result that cannot be read ({e})", "details": [], "counts": {}}
    return found


def headline(checks: dict[str, dict]) -> str:
    n = {s: sum(c["status"] == s for c in checks.values()) for s in STATUSES}
    rest = [f"{n[s]} {s.lower()}" for s in ("Failed", "Blocked", "Warning", "Passed") if n[s]]
    word = "Failed" if n["Failed"] else "Blocked" if not n["Passed"] + n["Warning"] else "Incomplete" if n["Blocked"] else "Warning" if n["Warning"] else "Passed"
    return f"{word}: {', '.join(rest)}"


def changes(now: dict, before: dict | None) -> list[str]:
    if not before:
        return ["This is the first run in the history, so there is nothing to compare with yet."]
    out = [f"{EXPECTED.get(k, k)}: {before['checks'][k]['status']} → {c['status']}" for k, c in now["checks"].items()
           if k in before["checks"] and before["checks"][k]["status"] != c["status"]]
    new, old = set(now["failed_tests"]), set(before["failed_tests"])
    out += [f"Newly failing: `{clean(t)}`" for t in sorted(new - old)[:20]] + [f"No longer failing: `{clean(t)}`" for t in sorted(old - new)[:20]]
    return out or ["No check changed its status, and the same tests fail or pass as in the run before."]


def cell(check: dict | None) -> str:
    return MARK[check["status"]].split()[0] if check else "–"


def write(checks: dict[str, dict], now: dict, history: list[dict]) -> str:
    before = next((r for r in reversed(history) if r["run"] != now["run"]), None)
    when = dt.datetime.fromisoformat(now["time"]).astimezone(ZONE)
    out = [f"<!-- daily-checks:{now['date']} -->", f"## {headline(checks)}", "",
           f"{when:%d %B %Y, %H:%M} Nepal time · commit `{now['commit'][:7]}` · {'started by hand' if now['event'] == 'workflow_dispatch' else 'daily schedule' if now['event'] == 'schedule' else clean(now['event'])}"
           + (f" · [run log]({now['url']})" if now["url"] else ""), "",
           "| Check | Status | Result |", "|---|---|---|"]
    out += [f"| {title} | {MARK[checks[k]['status']]} | {clean(checks[k]['summary'])} |" for k, title in EXPECTED.items()]
    out += ["", "Blocked means the check could not run here. It is not a pass.", "", "### Since the run before", ""]
    out += [f"- {x}" for x in changes(now, before)]
    for k, title in EXPECTED.items():
        c = checks[k]
        if c["status"] in ("Failed", "Warning") and c.get("details"):
            out += ["", f"### {title}", "", *block(c["details"], 25 if c["status"] == "Failed" else 8)]
    waiting = checks["tests"].get("blocked") or []
    if waiting:
        why: dict[str, list[str]] = {}
        for t in waiting:
            why.setdefault(t["reason"], []).append(t["test"])
        out += ["", f"### Blocked tests ({len(waiting)})", ""]
        for reason, names in why.items():
            out += [f"- **{clean(reason)}**: " + ", ".join(f"`{clean(n.split('::', 1)[-1])}`" for n in names[:8]) + (f" and {len(names) - 8} more" if len(names) > 8 else "")]
    recent = [*[r for r in history if r["run"] != now["run"]], now][-14:]
    out += ["", "### Last runs", "", "| Day | " + " | ".join(EXPECTED.values()) + " | Tests passed / failed / blocked |", "|---" * (len(EXPECTED) + 2) + "|"]
    for r in reversed(recent):
        c = r["checks"].get("tests", {}).get("counts", {})
        day = f"[{r['date']}]({r['url']})" if r.get("url") else r["date"]
        out += [f"| {day} | " + " | ".join(cell(r["checks"].get(k)) for k in EXPECTED) + f" | {c.get('passed', '–')} / {c.get('failed', '–')} / {c.get('blocked', '–')} |"]
    return "\n".join(out) + "\n"


def build(results: Path, history_file: Path, out: Path, spare: Path | None = None) -> None:
    env = os.environ.get
    checks = collect(results, spare)
    time = dt.datetime.now(dt.timezone.utc)
    server, repo, run_id = env("GITHUB_SERVER_URL", "https://github.com"), env("GITHUB_REPOSITORY", ""), env("GITHUB_RUN_ID", "")
    now = {"date": time.astimezone(ZONE).date().isoformat(), "time": time.isoformat(timespec="seconds"), "run": run_id or "local",
           "url": f"{server}/{repo}/actions/runs/{run_id}" if run_id else "", "event": env("GITHUB_EVENT_NAME", "local"), "commit": env("GITHUB_SHA", "local"),
           "checks": {k: {"status": c["status"], "counts": c.get("counts", {})} for k, c in checks.items()},
           "failed_tests": checks["tests"].get("failed") or []}
    history = json.loads(history_file.read_text()) if history_file.exists() else []
    text = write(checks, now, history)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(text)
    (out / "report.json").write_text(KEYS.sub("[removed]", json.dumps({"headline": headline(checks), **now, "results": checks}, indent=1)))
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text(json.dumps([*[r for r in history if r["run"] != now["run"]], now][-800:], indent=0))
    print(headline(checks))


def gh(*args: str) -> str:
    done = subprocess.run(["gh", *args], capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"gh {args[0]} {args[1]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def publish(out: Path, artifact: str) -> None:
    """One issue a day: made by the first run, brought up to date by later ones. Only the newest day stays open."""
    done = json.loads((out / "report.json").read_text())
    body = (out / "report.md").read_text() + (f"\n[Full report as a file]({artifact})\n" if artifact else "")
    if len(body) > 60000:
        body = body[:59000].rsplit("\n", 1)[0] + "\n\n(cut here; the rest is in the attached report)\n"
    file = out / "issue.md"
    file.write_text(body)
    title = f"Daily checks {done['date']}: {done['headline']}"
    gh("label", "create", LABEL, "--force", "--color", "1D76DB", "--description", "Written by the daily checks")
    ours = [i for i in json.loads(gh("issue", "list", "--label", LABEL, "--state", "all", "--limit", "50", "--json", "number,body,state,author,url"))
            if i["author"].get("is_bot") and i["body"].startswith("<!-- daily-checks:")]
    today = next((i for i in ours if i["body"].startswith(f"<!-- daily-checks:{done['date']} -->")), None)
    if today:
        gh("issue", "edit", str(today["number"]), "--title", title, "--body-file", str(file))
        url = today["url"]
    else:
        url = gh("issue", "create", "--title", title, "--label", LABEL, "--body-file", str(file)).splitlines()[-1]
    for i in ours:
        if i["state"] == "OPEN" and i is not today:
            gh("issue", "close", str(i["number"]), "--comment", f"Replaced by the newer report: {url}")
    print(url)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["build", "publish"])
    ap.add_argument("--results", type=Path, default=Path("check-results"))
    ap.add_argument("--spare", type=Path, default=None, help="results of the tests that ran on Linux because no Mac was free")
    ap.add_argument("--history", type=Path, default=Path("check-history/runs.json"))
    ap.add_argument("--out", type=Path, default=Path("check-report"))
    ap.add_argument("--artifact", default="")
    a = ap.parse_args()
    build(a.results, a.history, a.out, a.spare) if a.what == "build" else publish(a.out, a.artifact)
