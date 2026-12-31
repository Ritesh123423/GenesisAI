"""The daily report must be honest: what did not run is Blocked, what left no result failed, and neither is ever a pass."""

import json
import re
import textwrap
import subprocess
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ci"))
import ai_review  # noqa: E402
import checks  # noqa: E402
import report  # noqa: E402

WORKFLOW = ".github/workflows/daily-checks.yml"
ON_A_MAC = ".github/workflows/mac-tests.yml"


def results(folder: Path, **changed) -> Path:
    folder.mkdir(exist_ok=True)
    for name in report.EXPECTED:
        r = changed.get(name.replace("-", "_"), {"status": "Passed", "summary": "fine"})
        if r is not None:
            (folder / f"{name}.json").write_text(json.dumps(r))
    return folder


def build(tmp_path, monkeypatch, run="1", **changed) -> tuple[str, dict]:
    monkeypatch.setenv("GITHUB_RUN_ID", run)
    report.build(results(tmp_path / f"r{run}", **changed), tmp_path / "history" / "runs.json", tmp_path / "out")
    return (tmp_path / "out" / "report.md").read_text(), json.loads((tmp_path / "out" / "report.json").read_text())


def test_a_check_without_a_result_failed_and_a_blocked_one_is_no_pass(tmp_path, monkeypatch):
    text, data = build(tmp_path, monkeypatch, types=None, ai_review={"status": "Blocked", "summary": "no secret"})
    assert data["results"]["types"]["status"] == "Failed" and "left no result" in text
    assert data["headline"] == "Failed: 1 failed, 1 blocked, 7 passed"
    _, data = build(tmp_path, monkeypatch, run="2", ai_review={"status": "Blocked", "summary": "no secret"})
    assert data["headline"].startswith("Incomplete: 1 blocked")
    _, data = build(tmp_path, monkeypatch, run="3", lint={"status": "All good", "summary": "x"})
    assert data["results"]["lint"]["status"] == "Failed"
    assert build(tmp_path, monkeypatch, run="4")[1]["headline"] == "Passed: 9 passed"


def test_tests_on_linux_stand_in_for_a_mac_and_say_what_they_could_not_do(tmp_path, monkeypatch):
    linux = {"status": "Passed", "summary": "700 passed, 0 failed, 60 blocked, in 58 files", "counts": {"passed": 700, "failed": 0, "blocked": 60},
             "blocked": [{"test": f"tests/a.py::t{n}", "reason": "needs the macOS sandbox, which this computer does not have"} for n in range(50)] + [{"test": "tests/b.py::t", "reason": "needs the local model"}] * 10}
    spare = tmp_path / "linux"
    spare.mkdir()
    (spare / "tests.json").write_text(json.dumps(linux))
    without = results(tmp_path / "mac", tests=None)
    found = report.collect(without, spare)["tests"]
    assert found["status"] == "Warning" and "on Linux, without a Mac" in found["summary"] and "50 of the blocked ones need a Mac" in found["summary"]
    assert report.collect(without)["tests"]["status"] == "Failed" and report.collect(without, tmp_path / "none")["tests"]["status"] == "Failed"
    (spare / "tests.json").write_text(json.dumps({**linux, "status": "Failed"}))
    assert report.collect(without, spare)["tests"]["status"] == "Failed"
    assert report.collect(results(tmp_path / "both"), spare)["tests"]["status"] == "Passed"                  # the Mac's own result is the one that counts


def test_only_a_missing_mac_is_let_off(tmp_path):
    """The run is red when the headline begins with "Failed". A Mac that never came leaves no result."""
    spare = tmp_path / "linux"
    spare.mkdir()
    linux = {"status": "Passed", "summary": "900 passed", "counts": {"passed": 900}, "details": [], "blocked": [{"test": "a", "reason": "needs the macOS sandbox"}]}
    (spare / "tests.json").write_text(json.dumps(linux))
    no_mac = results(tmp_path / "no-mac")
    (no_mac / "tests.json").unlink()
    assert not report.headline(report.collect(no_mac, spare)).startswith("Failed")                          # Linux passed
    assert report.headline(report.collect(no_mac, tmp_path / "nothing")).startswith("Failed")               # the tests ran nowhere
    (no_mac / "tests.json").write_text(json.dumps({**linux, "status": "Failed", "summary": "1 failed"}))
    assert report.headline(report.collect(no_mac, spare)).startswith("Failed")                              # a test failed on the Mac, whatever Linux says


@pytest.mark.needs(f"file:{WORKFLOW}")
def test_the_tests_move_to_linux_only_when_no_mac_is_free():
    text = (ROOT / WORKFLOW).read_text().split("\njobs:\n")[1]
    jobs = dict(zip(re.findall(r"^  ([\w-]+):$", text, re.M), re.split(r"^  [\w-]+:\n", text, flags=re.M)[1:]))
    asks, linux = (re.sub(r"\n+(?:  #.*\n?)*\Z", "", jobs[k]) for k in ("tests-mac", "tests-linux"))
    mac = (ROOT / ON_A_MAC).read_text().rstrip("\n").replace("          ref: ${{ inputs.commit || github.sha }}\n", "")
    assert "runs-on: macos-latest" in mac and "runs-on: ubuntu-latest" in linux
    assert "macos" not in text, "a job of the daily run that waits for a Mac turns the run red when none comes"
    assert "needs.tests-mac.outputs.free != 'yes'" in linux and "gh workflow run mac-tests.yml" in asks and '-f commit="$GITHUB_SHA"' in asks
    assert re.search(r"^  workflow_dispatch:$", mac, re.M) and not re.search(r"^  (?:push|pull_request\w*|issue\w*|schedule):", mac, re.M), "only the daily run or a person starts it"
    assert not any("continue-on-error" in job.split("    steps:\n")[0] for job in jobs.values()) and "continue-on-error" not in jobs["report"], "nothing is let off"
    assert mac.split("    steps:\n")[1].replace("result-tests", "") == linux.split("    steps:\n")[1].replace("linux-tests", ""), "the two jobs must do the same"
    assert "needs: [plan, tests-mac, tests-linux," in jobs["report"] and "--spare linux-results" in jobs["report"]


FAKE_GH = """#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
  "workflow run "*) exit $STARTS ;;
  "run download "*) [ "$RESULT" = yes ] || exit 1; mkdir -p check-results; echo '{}' > check-results/tests.json ;;
  *"mac-tests.yml/runs"*) echo 77 ;;
  *"/jobs "*) echo "$STATE" ;;
  *".conclusion"*) echo "$ENDED" ;;
  *".status"*) echo completed ;;
esac
"""


@pytest.mark.needs(f"file:{WORKFLOW}")
@pytest.mark.parametrize("why, state, ended, result, starts, free, stopped", [
    ("no Mac came", "queued", "", "no", 0, "no", True),
    ("GitHub took the Mac away", "in_progress", "cancelled", "no", 0, "no", False),
    ("the tests ran", "in_progress", "success", "yes", 0, "yes", False),
    ("the Mac broke down before the tests", "completed", "failure", "no", 0, "yes", False),      # no result: the report turns the run red
    ("the workflow could not be started", "", "", "no", 1, "no", False),
])
def test_what_the_daily_run_does_about_the_mac(tmp_path, why, state, ended, result, starts, free, stopped):
    step = (ROOT / WORKFLOW).read_text().split("      - id: mac\n")[1].split("        run: |\n")[1].split("      - uses:")[0]
    for name, text in (("gh", FAKE_GH), ("sleep", "#!/bin/sh\n")):
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o755)
    out, log = tmp_path / "output", tmp_path / "log"
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "GITHUB_OUTPUT": str(out), "LOG": str(log), "STATE": state, "ENDED": ended, "RESULT": result, "STARTS": str(starts), "GITHUB_REPOSITORY": "a/b", "GITHUB_RUN_ID": "5",
           "GITHUB_RUN_ATTEMPT": "1", "GITHUB_REF_NAME": "main", "GITHUB_SHA": "c0"}
    done = subprocess.run(["bash", "-e", "-c", textwrap.dedent(step)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert (done.returncode, out.read_text()) == (0, f"free={free}\n"), (why, done.stdout, done.stderr)
    assert ("runs/77/cancel" in log.read_text()) == stopped, why


def test_the_history_shows_what_changed_and_a_second_try_of_one_run_is_not_counted_twice(tmp_path, monkeypatch):
    build(tmp_path, monkeypatch)
    broken = {"status": "Failed", "summary": "1 failed", "failed": ["tests/a.py::test_x"], "details": ["tests/a.py::test_x: 1 != 2"]}
    text, _ = build(tmp_path, monkeypatch, run="2", tests=broken)
    assert "Tests: Passed → Failed" in text and "Newly failing: `tests/a.py::test_x`" in text
    build(tmp_path, monkeypatch, run="2", tests=broken)
    assert [r["run"] for r in json.loads((tmp_path / "history" / "runs.json").read_text())] == ["1", "2"]
    assert "No longer failing: `tests/a.py::test_x`" in build(tmp_path, monkeypatch, run="3")[0]


def test_nothing_private_and_no_mention_reaches_the_public_page(tmp_path, monkeypatch):
    key = "sk-ant-" + "a1B2" * 8
    text, data = build(tmp_path, monkeypatch, tests={"status": "Failed", "summary": f"@someone <b>{key}</b>", "details": [f"``` {key}"], "failed": []})
    assert key not in text and key not in json.dumps(data) and "@someone" not in text and "<b>" not in text and "``` " not in text


def test_one_issue_a_day_and_only_the_newest_stays_open(tmp_path, monkeypatch):
    _, data = build(tmp_path, monkeypatch)
    calls, mark = [], "<!-- daily-checks:%s -->"
    issues = [{"number": 1, "body": mark % "2020-01-01", "state": "OPEN", "author": {"is_bot": True}, "url": "u1"},
              {"number": 2, "body": mark % "2020-01-01", "state": "OPEN", "author": {"is_bot": False}, "url": "u2"}]   # a person's copy is left alone

    def gh(*args):
        calls.append(args)
        return json.dumps(issues) if args[:2] == ("issue", "list") else "u9"
    monkeypatch.setattr(report, "gh", gh)
    report.publish(tmp_path / "out", "")
    assert [c[:3] for c in calls if c[1] in ("create", "edit", "close") and c[0] == "issue"] == [("issue", "create", "--title"), ("issue", "close", "1")]
    calls.clear()
    issues[:] = [{"number": 3, "body": mark % data["date"], "state": "OPEN", "author": {"is_bot": True}, "url": "u3"}]
    report.publish(tmp_path / "out", "")
    assert [c[:3] for c in calls if c[1] in ("create", "edit", "close") and c[0] == "issue"] == [("issue", "edit", "3")]


def ai(tmp_path, monkeypatch, event="schedule", token="", answer=None) -> dict:
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv(ai_review.SECRET, token)
    asked = tmp_path / "asked"
    tool = tmp_path / "claude"
    tool.write_text(f"#!/bin/sh\necho asked >> '{asked}'\ncat <<'END'\n{json.dumps(answer) if isinstance(answer, dict) else answer}\nEND\n")
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setattr(ai_review, "files_to_review", lambda today: (["ci/checks.py"], "for the test"))
    monkeypatch.setattr(sys, "argv", ["ai_review.py", "--out", str(tmp_path / "ai")])
    ai_review.main()
    return {**json.loads((tmp_path / "ai" / "ai-review.json").read_text()), "asked": asked.exists()}


def test_without_the_secret_or_on_another_event_the_ai_review_is_blocked_and_nothing_is_sent(tmp_path, monkeypatch):
    done = ai(tmp_path, monkeypatch, answer={"structured_output": {"findings": []}})
    assert (done["status"], done["asked"]) == ("Blocked", False) and ai_review.SECRET in done["summary"]
    for event in ("issues", "issue_comment", "pull_request", "push", ""):
        done = ai(tmp_path, monkeypatch, event=event, token="t", answer={"structured_output": {"findings": []}})
        assert (done["status"], done["asked"]) == ("Blocked", False), event


@pytest.mark.parametrize("answer", ["not json", {"is_error": True, "result": "usage limit reached", "structured_output": {"findings": []}}, {"result": "all fine"}])
def test_a_review_that_was_not_finished_is_blocked(tmp_path, monkeypatch, answer):
    assert ai(tmp_path, monkeypatch, token="t", answer=answer)["status"] == "Blocked"


def test_a_finding_must_point_to_a_real_line(tmp_path, monkeypatch):
    f = {"severity": "high", "problem": "p"}
    found = [{**f, "file": "ci/checks.py", "line": 3}, {**f, "file": "ci/checks.py", "line": 99999}, {**f, "file": "../../etc/passwd", "line": 1}, {**f, "file": "no.py", "line": 1}]
    done = ai(tmp_path, monkeypatch, token="t", answer={"structured_output": {"findings": found}})
    assert (done["status"], len(done["details"])) == ("Warning", 1) and "3 dropped" in done["summary"]


@pytest.mark.needs(f"file:{WORKFLOW}")
def test_only_the_schedule_and_a_start_by_hand_run_the_workflow():
    text = (ROOT / WORKFLOW).read_text()
    events = text.split("\non:\n")[1].split("\npermissions:")[0]
    assert re.findall(r"^  (\w+):", events, re.M) == ["schedule", "workflow_dispatch"] and '"15 23 * * *"' in events
    assert all(re.search(r"@[0-9a-f]{40} # v", line) for line in text.splitlines() if "uses:" in line), "an action is not pinned to a commit"
    assert text.count("secrets.") == 2 and "ANTHROPIC_API_KEY" not in text


def test_known_findings_warn_and_new_or_serious_ones_fail(monkeypatch):
    monkeypatch.setitem(checks.BASELINE, "lint", 5)
    of = lambda n, serious=(): checks._against("lint", n, list(serious), ["x"] * n, "findings")["status"]  # noqa: E731
    assert (of(0), of(5), of(6), of(5, ["E9"])) == ("Passed", "Warning", "Failed", "Failed")


def test_client_and_key_files_are_recognised_by_their_path():
    bad = ["sample_audit_data/a.json", "audit_output/x.json", ".env", "a/.env.local", "x/Bank Book.XLSX", "b.pdf", "k.pem", "talk.jsonl", ".venv/lib/a.py"]
    good = [".env.example", "audit_agent/output/writer.py", "tests/fixtures/routing_cases.json", "docs/TRACKER.md", "runs.json"]
    assert [p for p in bad if not checks.CLIENT_FILES.search(p)] == [] and [p for p in good if checks.CLIENT_FILES.search(p)] == []


def test_a_test_file_that_crashes_or_cannot_be_loaded_is_a_failure(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "conftest.py").write_text((ROOT / "tests" / "conftest.py").read_text())
    (tmp_path / "tests" / "test_ok.py").write_text("import pytest\ndef test_a(): pass\n@pytest.mark.needs('file:none.json')\ndef test_b(): assert 0\n")
    (tmp_path / "tests" / "test_crash.py").write_text("import os\ndef test_a(): os._exit(3)\n")
    (tmp_path / "tests" / "test_load.py").write_text("import does_not_exist\n")
    monkeypatch.setattr(checks, "ROOT", tmp_path)
    done = checks.tests(2)
    assert done["status"] == "Failed" and done["counts"] == {"passed": 1, "failed": 2, "blocked": 1, "files": 3}, done
    assert done["blocked"] == [{"test": "tests/test_ok.py::test_b", "reason": "needs none.json, which is not in the project"}]
