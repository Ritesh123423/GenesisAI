"""Stage 2: a read-only review by Claude, on the owner's own Claude subscription.

Without the CLAUDE_CODE_OAUTH_TOKEN secret nothing is sent and the result is Blocked. It is also Blocked when the review
could not be finished. The model may only read files of this checkout: it has no commands, no network tools and no GitHub access.
What it reports is an opinion, so findings are a Warning, and one that names a file or line that does not exist is dropped."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRET = "CLAUDE_CODE_OAUTH_TOKEN"
EVENTS = ("schedule", "workflow_dispatch")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["findings"], "properties": {"findings": {"type": "array", "maxItems": 15, "items": {
    "type": "object", "additionalProperties": False, "required": ["file", "line", "severity", "problem"], "properties": {
        "file": {"type": "string"}, "line": {"type": "integer"}, "severity": {"enum": ["high", "medium", "low"]}, "problem": {"type": "string"}}}}}}


def answer(status: str, summary: str, details: list[str] | None = None, **counts: int) -> dict:
    return {"check": "ai-review", "status": status, "summary": summary, "details": details or [], "counts": counts}


def files_to_review(today: dt.date) -> tuple[list[str], str]:
    """What changed in the last day; on a quiet day, the next few files in turn, so all of them are read over time."""
    git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()  # noqa: E731
    code = [f for f in git("ls-files", "audit_agent", "ci", ".github") if f.endswith((".py", ".yml")) and (ROOT / f).stat().st_size]
    changed = sorted(set(git("log", "--since=25 hours ago", "--name-only", "--format=")) & set(code))
    if changed:
        return changed[:12], "changed in the last day"
    start = today.toordinal() * 4 % len(code)
    return (code + code)[start:start + 4], "next in turn, as nothing changed in the last day"


def review(claude: str, token: str, today: dt.date) -> dict:
    files, why = files_to_review(today)
    prompt = (ROOT / "ci" / "ai_review_prompt.md").read_text() + "\nFiles to review:\n" + "\n".join(f"- {f}" for f in files)
    try:
        done = subprocess.run([claude, "-p", prompt, "--model", "sonnet", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
                               "--tools", "Read,Grep,Glob", "--allowedTools", "Read,Grep,Glob", "--restricted", "--strict-mcp-config",
                               "--permission-mode", "dontAsk", "--max-turns", "40", "--no-session-persistence"],
                              cwd=ROOT, capture_output=True, text=True, timeout=1200, stdin=subprocess.DEVNULL,
                              env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], SECRET: token})
        data = json.loads(done.stdout)
    except subprocess.TimeoutExpired:
        return answer("Blocked", "the review did not finish in 20 minutes")
    except ValueError:
        return answer("Blocked", "Claude gave no readable answer: " + (done.stderr.strip() or "no message").replace(token, "[removed]")[-200:])
    found = (data.get("structured_output") or {}).get("findings")
    if data.get("is_error") or not isinstance(found, list):
        return answer("Blocked", "the review could not be finished: " + str(data.get("result") or data.get("subtype") or "no reason given").replace(token, "[removed]")[:200])
    real = [f for f in found if real_place(f)]
    line = [f"[{f['severity']}] {f['file']}:{f['line']}: {f['problem']}".replace(token, "[removed]") for f in real]
    note = f"{len(files)} files read ({why})" + (f"; {len(found) - len(real)} dropped, their place does not exist" if len(found) > len(real) else "")
    return answer("Warning" if real else "Passed", f"{len(real)} points to look at, {note}" if real else f"no points raised, {note}", line, found=len(real), files=len(files))


def real_place(finding: dict) -> bool:
    path = (ROOT / str(finding.get("file", ""))).resolve()
    return path.is_relative_to(ROOT) and path.is_file() and 1 <= int(finding.get("line", 0)) <= len(path.read_text(errors="replace").splitlines())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path("check-results"))
    out = ap.parse_args().out
    token, event, claude = os.environ.get(SECRET, "").strip(), os.environ.get("GITHUB_EVENT_NAME", ""), shutil.which("claude")
    if event not in EVENTS:
        found = answer("Blocked", "runs only on the schedule or when started by hand")
    elif not token:
        found = answer("Blocked", f"the repository secret {SECRET} is not set, so nothing was sent to a model")
    elif not claude:
        found = answer("Blocked", "Claude Code could not be installed on the runner")
    else:
        found = review(claude, token, dt.date.today())
    out.mkdir(parents=True, exist_ok=True)
    (out / "ai-review.json").write_text(json.dumps(found, indent=1))
    print(f"ai-review: {found['status']} - {found['summary']}")


if __name__ == "__main__":
    main()
