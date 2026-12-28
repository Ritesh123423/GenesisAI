"""The daily checks. Each one runs a real tool and writes what it found to <out>/<name>.json. No model is called.

    python ci/checks.py lint types --out check-results

Passed   ran, and found nothing
Warning  ran, and found only what is already known (ci/baseline.json) or what has no fix yet
Failed   ran, and found something that needs work, or broke while running
Blocked  could not run here; the reason says what is missing. Never counts as passed."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "ci"
BASELINE = json.loads((HERE / "baseline.json").read_text())
SERVER = "http://127.0.0.1:8787"
# Commits of the history that was left on the owner's computer because it holds client files.
PRIVATE_COMMITS = ("e844e6f", "665452b", "4bc0461", "15d2891", "0000c6c", "70dadd6", "91b16ce")
CLIENT_FILES = re.compile(r"^(sample_audit_data|audit_output|output)/|(^|/)\.env($|\.(?!example))|(^|/)(node_modules|\.?venv)/"
                          r"|\.(xlsx?|xlsm|xlsb|csv|pdf|docx?|pptx?|db|sqlite3?|pem|key|p12|pfx|jsonl)$", re.I)


def result(status: str, summary: str, details: list[str] | None = None, **counts: int) -> dict:
    return {"status": status, "summary": summary, "details": details or [], "counts": counts}


def run(*command: str, timeout: int = 900, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout, **kw)


def tool(name: str) -> bool:
    return run(sys.executable, "-m", name, "--version").returncode == 0


def tests(workers: int) -> dict:
    """Every test file in its own process, so one that hangs or crashes is reported and does not hide the others."""
    files = sorted((ROOT / "tests").glob("test_*.py"))
    out = Path(tempfile.mkdtemp(prefix="tests-"))
    path = os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]])   # programs kept beside this Python, such as OCR

    def one(file: Path) -> list[dict]:
        name, target = f"tests/{file.name}", out / f"{file.stem}.json"
        try:
            done = run(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-W", "ignore", name, timeout=600,
                       env={**os.environ, "PATH": path, "CHECK_RESULTS": str(target)})
        except subprocess.TimeoutExpired:
            return [{"test": name, "status": "Failed", "reason": "did not finish in 10 minutes", "seconds": 600}]
        if done.returncode not in (0, 1) or not target.exists():
            tail = (done.stdout + done.stderr).strip().splitlines()[-1:] or ["no output"]
            kept = json.loads(target.read_text()) if target.exists() else []
            if not any(t["status"] == "Failed" for t in kept):
                kept.append({"test": name, "status": "Failed", "reason": f"pytest stopped with code {done.returncode}: {tail[0][:200]}", "seconds": 0})
            return kept
        found = json.loads(target.read_text())
        if done.returncode == 1 and not any(t["status"] == "Failed" for t in found):
            found.append({"test": name, "status": "Failed", "reason": "pytest reported a failure outside a test", "seconds": 0})
        return found

    with ThreadPoolExecutor(workers) as pool:
        rows = [t for part in pool.map(one, files) for t in part]
    by = {s: [t for t in rows if t["status"] == s] for s in ("Passed", "Failed", "Blocked")}
    n = {s: len(v) for s, v in by.items()}
    status = "Failed" if by["Failed"] else "Passed" if by["Passed"] else "Blocked"
    answer = result(status, f"{n['Passed']} passed, {n['Failed']} failed, {n['Blocked']} blocked, in {len(files)} files",
                    [f"{t['test']}: {t['reason']}" for t in by["Failed"]],
                    passed=n["Passed"], failed=n["Failed"], blocked=n["Blocked"], files=len(files))
    answer["blocked"] = [{"test": t["test"], "reason": t["reason"]} for t in by["Blocked"]]
    answer["failed"] = [t["test"] for t in by["Failed"]]
    answer["slowest"] = [[t["test"], t["seconds"]] for t in sorted(rows, key=lambda t: -t["seconds"])[:5]]
    return answer


def _against(name: str, found: int, serious: list[str], details: list[str], word: str) -> dict:
    """Known findings are a warning and stay visible; a new or serious one is a failure."""
    known = BASELINE[name]
    if serious or found > known:
        why = [f"{len(serious)} serious"] if serious else []
        why += [f"{found - known} more than the {known} already known"] if found > known else []
        return result("Failed", f"{found} {word}: {', '.join(why)}", serious or details, found=found, known=known, serious=len(serious))
    if found:
        return result("Warning", f"{found} {word}, none new (known: {known})", details, found=found, known=known, serious=0)
    return result("Passed", f"no {word}", found=0, known=known, serious=0)


def lint() -> dict:
    if not tool("ruff"):
        return result("Blocked", "ruff is not installed (pip install -r ci/requirements-tools.txt)")
    done = run(sys.executable, "-m", "ruff", "check", "--no-cache", "--config", "ci/ruff.toml", "--output-format", "json", ".")
    if done.returncode not in (0, 1):
        return result("Failed", "ruff itself failed: " + done.stderr.strip()[-300:])
    rows = json.loads(done.stdout)
    line = [f"{Path(r['filename']).relative_to(ROOT)}:{r['location']['row']}: {r['code'] or 'syntax'} {r['message']}" for r in rows]
    # code that cannot run, or that breaks when it is reached
    serious = [text for r, text in zip(rows, line) if re.match(r"E9|F50|F6|F7|F82|invalid", r["code"] or "invalid")]
    return _against("lint", len(rows), serious, line, "lint findings")


def types() -> dict:
    if not tool("mypy"):
        return result("Blocked", "mypy is not installed (pip install -r ci/requirements-tools.txt)")
    done = run(sys.executable, "-m", "mypy", "--ignore-missing-imports", "--no-error-summary", "--hide-error-context",
               "--cache-dir", tempfile.mkdtemp(prefix="mypy-"), "audit_agent")
    line = [x for x in done.stdout.splitlines() if ": error:" in x]
    if done.returncode not in (0, 1) or (done.returncode == 1 and not line):
        return result("Failed", "mypy itself failed: " + (done.stderr or done.stdout).strip()[-300:])
    return _against("types", len(line), [], line, "type errors")


def dependencies() -> dict:
    """Known vulnerabilities in the exact versions of ci/requirements.txt, from the public PyPI advisory data."""
    if not tool("pip_audit"):
        return result("Blocked", "pip-audit is not installed (pip install -r ci/requirements-tools.txt)")
    done = run(sys.executable, "-m", "pip_audit", "-r", "ci/requirements.txt", "--no-deps", "--disable-pip", "-f", "json", "--progress-spinner", "off")
    try:
        packages = json.loads(done.stdout)["dependencies"]
    except (ValueError, KeyError):
        return result("Failed", "pip-audit itself failed: " + done.stderr.strip()[-300:])
    skipped = [p["name"] for p in packages if "skip_reason" in p]
    rows = [(p, v) for p in packages for v in p.get("vulns", [])]
    line = [f"{p['name']} {p['version']}: {v['id']}, " + (f"fixed in {', '.join(v['fix_versions'])}" if v["fix_versions"] else "no fixed version yet")
            for p, v in rows] + [f"{n}: could not be checked" for n in skipped]
    fixable = sum(bool(v["fix_versions"]) for _, v in rows)
    counts = {"found": len(rows), "fixable": fixable, "packages": len(packages), "unchecked": len(skipped)}
    if fixable or skipped or not packages:
        return result("Failed", f"{len(rows)} known vulnerabilities in {len(packages)} packages, {fixable} with a fix; {len(skipped)} not checked", line, **counts)
    if rows:
        return result("Warning", f"{len(rows)} known vulnerability(ies) in {len(packages)} packages, none with a fix yet", line, **counts)
    return result("Passed", f"no known vulnerabilities in {len(packages)} packages", **counts)


def secrets() -> dict:
    """Every commit on GitHub. Only the rule and the place are kept, never the value."""
    gitleaks = shutil.which("gitleaks")
    if not gitleaks:
        return result("Blocked", "gitleaks is not installed on this computer")
    report = Path(tempfile.mkdtemp(prefix="secrets-")) / "found.json"
    done = run(gitleaks, "git", "--redact=100", "--no-banner", "--exit-code", "0", "--log-opts=--remotes=origin",
               "--report-format", "json", "--report-path", str(report), ".")
    if done.returncode or not report.exists():
        return result("Failed", "gitleaks itself failed: " + done.stderr.strip()[-300:])
    commits = run("git", "rev-list", "--count", "--remotes=origin").stdout.strip() or "0"
    if commits == "0":
        return result("Failed", "no commit from GitHub was available to scan")
    rows = json.loads(report.read_text() or "[]") or []
    line = sorted({f"{r['File']}:{r['StartLine']} ({r['RuleID']}, commit {r['Commit'][:7]})" for r in rows})
    return result("Failed" if rows else "Passed", f"{len(line)} possible secrets in {commits} commits" if rows else f"no secrets found in {commits} commits",
                  line, found=len(line), commits=int(commits))


def client_data() -> dict:
    """No client file, and no commit of the private history, may be on GitHub, on any branch."""
    listed = run("git", "rev-list", "--objects", "--remotes=origin")
    commits = run("git", "rev-list", "--remotes=origin").stdout.split()
    if listed.returncode or not commits:
        return result("Failed", "the history on GitHub could not be read: " + listed.stderr.strip()[-200:])
    paths = {x.split(" ", 1)[1] for x in listed.stdout.splitlines() if " " in x}
    files = sorted(p for p in paths if CLIENT_FILES.search(p))
    old = [c for c in PRIVATE_COMMITS if any(x.startswith(c) for x in commits)]
    line = [f"private commit {c} is on GitHub" for c in old] + [f"{p} is on GitHub" for p in files]
    return result("Failed" if line else "Passed", f"{len(files)} client or key files and {len(old)} private commits found" if line
                  else f"no client files and no private commits in {len(commits)} commits, {len(paths)} paths", line,
                  files=len(files), private_commits=len(old), commits=len(commits))


def practice() -> dict:
    """A practice assignment done by the local model from start to finish."""
    sys.path.insert(0, str(ROOT))
    from audit_agent.workpapers import maker
    why = maker.available()
    if why:
        return result("Blocked", why)
    out = tempfile.mkdtemp(prefix="practice-")
    done = run(sys.executable, "-W", "ignore", "-m", "tests.blind.run", "dev", "--only", "grant", "--out", out)
    total = re.search(r"TOTAL (\d+)/(\d+) points;.*?(\d+) clean items? wrongly raised", done.stdout)
    if not total:
        return result("Failed", "the practice run gave no result: " + (done.stderr or done.stdout).strip()[-200:])
    got, most, wrong = map(int, total.groups())
    return result("Passed" if got == most and not wrong else "Failed", f"{got} of {most} points, {wrong} wrongly raised", points=got, of=most, wrong=wrong)


def live_server() -> dict:
    """The running application answers, and does not answer without a login."""
    def code(path: str, method: str) -> int:
        try:
            with urllib.request.urlopen(urllib.request.Request(SERVER + path, method=method, data=b"{}" if method == "POST" else None), timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
    try:
        page, closed = code("/", "GET"), code("/api/engagements/x/assistant/stop", "POST")
    except OSError:
        return result("Blocked", f"needs the GenesisAI server at {SERVER}, which is not running here")
    good = page == 200 and closed == 401
    return result("Passed" if good else "Failed", f"page answered {page}, a protected address without login answered {closed}")


CHECKS = {"tests": tests, "lint": lint, "types": types, "dependencies": dependencies, "secrets": secrets,
          "client-data": client_data, "practice": practice, "live-server": live_server}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="+", choices=list(CHECKS))
    ap.add_argument("--out", default="check-results")
    ap.add_argument("--workers", type=int, default=2)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name in args.names:
        try:
            found = tests(args.workers) if name == "tests" else CHECKS[name]()
        except Exception as e:  # a check that breaks is a failure of the check, never a pass
            found = result("Failed", f"the check itself broke: {type(e).__name__}: {e}"[:300])
        (out / f"{name}.json").write_text(json.dumps({"check": name, **found}, indent=1))
        print(f"{name}: {found['status']} - {found['summary']}")


if __name__ == "__main__":
    main()
