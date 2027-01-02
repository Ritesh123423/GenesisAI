"""What a test needs, and a record of what really happened to it.

Whether a message wants rows shown or taken out is read by the local model (genesis/intent.py). The tests hold its real answers in
readings.json, so that they run everywhere. A message that is not in there fails its test. To ask the model for the missing ones:

    GENESIS_RECORD=1 python -m pytest tests/test_taken_out.py

After a change of the question put to the model the whole file is made anew: delete it and record with every test.

``@pytest.mark.needs("model")`` says a test cannot run without something. Where that is missing the test is Blocked,
with the reason, and never counted as passed. With CHECK_RESULTS set, every outcome is written there for the daily report."""

from __future__ import annotations

import fcntl
import json
import os
import socket
import sys
from pathlib import Path

import pytest

os.environ["GENESIS_FIRM_FILE"] = str(Path(__file__).parent / "no-firm.json")   # the tests do not depend on whose computer they run on
os.environ["GENESIS_PLANNER"] = "0"   # no test reaches the real model by itself; the tests of the planner switch it on with a scripted one

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    from audit_agent.genesis import intent  # noqa: E402
except ModuleNotFoundError:                                # this file is also tried out in a folder of its own, without the program
    intent = None

READINGS = Path(__file__).parent / "readings.json"
asks_the_model = intent._ask if intent else None                               # the real way, for the test that compares the recorded answers with the model


def _recorded(text: str, gateway: object, engagement_id: str, later: bool) -> tuple[dict, list[dict]]:
    key = ("later: " if later else "") + text
    held = json.loads(READINGS.read_text(encoding="utf-8")) if READINGS.exists() else {}
    if key not in held:
        if not os.environ.get("GENESIS_RECORD"):
            print(f"no recorded reading of {key!r}; see tests/conftest.py", file=sys.stderr)      # the server of a chat test swallows the error
            raise AssertionError(f"no recorded reading of {key!r}; see tests/conftest.py")
        from audit_agent.genesis.gateway import Gateway
        found = asks_the_model(text, Gateway(), "", later)
        if found is None:
            raise AssertionError("the local model could not be asked")
        answer = [[one["entries"], one["in_list"], {k: round(v, 3) for k, v in how.items()}] for one, how in zip(found[0].get("said") or [], found[1], strict=True)]
        with open(READINGS.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            held = json.loads(READINGS.read_text(encoding="utf-8")) if READINGS.exists() else {}
            held[key] = answer
            READINGS.write_text("{\n" + ",\n".join(f"{json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}" for k, v in sorted(held.items())) + "\n}\n", encoding="utf-8")
    return {"said": [{"entries": e, "in_list": s} for e, s, _ in held[key]]}, [how for _, _, how in held[key]]


if intent:
    intent._ask = _recorded
ORDER = ("Passed", "Blocked", "Failed")
_seen: dict[str, dict] = {}


def _closed(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
        return False
    except OSError:
        return True


def missing(need: str) -> str:
    """Why a need is not met here, or an empty string."""
    if need == "model":
        return "needs the local model (Ollama), which is not running here" if _closed(11434) else ""
    if need == "server":
        return "needs the GenesisAI server on port 8787, which is not running here" if _closed(8787) else ""
    if need == "sandbox":
        return "" if Path("/usr/bin/sandbox-exec").exists() else "needs the macOS sandbox, which this computer does not have"
    if need == "ocr":
        from audit_agent.tools.pdf_reader import _which   # also finds the programs kept inside the project's environment
        found = _which("tesseract") and (_which("pdftoppm") or _which("pdftocairo"))
        return "" if found else "needs Tesseract and Poppler, which are not installed here"
    if need.startswith("file:"):
        return "" if (ROOT / need[5:]).exists() else f"needs {need[5:]}, which is not in the project"
    raise ValueError(f"Unknown need: {need}")


@pytest.fixture(autouse=True)
def fresh_model_settings():
    """The model settings of the program are one per process: what a test saves must not reach the next one."""
    yield
    gateway = sys.modules.get("audit_agent.genesis.gateway")
    if gateway:
        gateway.configure()


def pytest_configure(config):
    config.addinivalue_line("markers", "needs(*names): what the test cannot run without (model, server, sandbox, ocr, file:<path>)")


def pytest_collection_modifyitems(items):
    known: dict[str, str] = {}
    for item in items:
        for need in (n for mark in item.iter_markers("needs") for n in mark.args):
            if need not in known:
                known[need] = missing(need)
            if known[need]:
                item.add_marker(pytest.mark.skip(reason=known[need]))


def _note(name: str, status: str, reason: str = "", seconds: float = 0.0) -> None:
    old = _seen.setdefault(name, {"test": name, "status": status, "reason": reason, "seconds": 0.0})
    old["seconds"] = round(old["seconds"] + seconds, 3)
    if ORDER.index(status) > ORDER.index(old["status"]):
        old.update(status=status, reason=reason)


def pytest_collectreport(report):
    if report.failed:
        _note(report.nodeid, "Failed", "could not be loaded: " + str(report.longrepr).strip().splitlines()[-1][:300])


def pytest_runtest_logreport(report):
    if report.failed:
        crash = getattr(getattr(report.longrepr, "reprcrash", None), "message", "") or str(report.longrepr)
        _note(report.nodeid, "Failed", (crash.strip().splitlines() or [""])[0][:300], report.duration)
    elif report.skipped:   # not run is never a pass, whatever the reason
        where = report.longrepr
        reason = getattr(report, "wasxfail", "") or (where[2] if isinstance(where, tuple) else str(where))
        _note(report.nodeid, "Blocked", reason.removeprefix("Skipped: ")[:300], report.duration)
    else:
        _note(report.nodeid, "Passed", "", report.duration)


def pytest_sessionfinish(session):
    if os.environ.get("CHECK_RESULTS"):
        Path(os.environ["CHECK_RESULTS"]).write_text(json.dumps(list(_seen.values())))
