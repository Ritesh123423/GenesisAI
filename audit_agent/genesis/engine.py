"""Task execution engine: dependencies, controlled parallelism, retries, cancellation and persistent history.

Independent tasks run side by side (at most two at once, so the Mac stays cool); a task waits for the tasks it
depends on, and is BLOCKED if one of them failed. Every state change is written to SQLite, so a run can be
inspected later. Runs are stored per engagement and never read across engagements.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import traceback
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .contracts import DONE, AgentResult, Status, TaskContract

MAX_PARALLEL = 2


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat(timespec="seconds")


class History:
    def __init__(self, path: Path | None):
        self.path = path
        self._lock = threading.Lock()
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            with self._db() as db:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS genesis_runs (
                        run_id TEXT PRIMARY KEY, engagement_id TEXT, objective TEXT, request TEXT,
                        status TEXT, started_at TEXT, finished_at TEXT, summary TEXT);
                    CREATE TABLE IF NOT EXISTS genesis_tasks (
                        task_id TEXT PRIMARY KEY, run_id TEXT, engagement_id TEXT, agent TEXT, status TEXT,
                        contract TEXT, result TEXT, updated_at TEXT);
                    CREATE INDEX IF NOT EXISTS genesis_tasks_run ON genesis_tasks(run_id);
                    CREATE INDEX IF NOT EXISTS genesis_runs_engagement ON genesis_runs(engagement_id);
                """)

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def start_run(self, run_id: str, engagement_id: str, objective: str, request: str) -> None:
        if not self.path:
            return
        with self._lock, self._db() as db:
            db.execute("INSERT OR REPLACE INTO genesis_runs VALUES (?,?,?,?,?,?,?,?)",
                       (run_id, engagement_id, objective, request, "running", _now(), None, ""))

    def finish_run(self, run_id: str, status: str, summary: str) -> None:
        if not self.path:
            return
        with self._lock, self._db() as db:
            db.execute("UPDATE genesis_runs SET status=?, finished_at=?, summary=? WHERE run_id=?",
                       (status, _now(), summary, run_id))

    def task(self, run_id: str, contract: TaskContract, result: AgentResult | None) -> None:
        if not self.path:
            return
        with self._lock, self._db() as db:
            db.execute("INSERT OR REPLACE INTO genesis_tasks VALUES (?,?,?,?,?,?,?,?)",
                       (contract.task_id, run_id, contract.engagement_id, contract.agent, contract.status.value,
                        json.dumps(contract.to_dict(), default=str),
                        json.dumps(result.to_dict(), default=str) if result else None, _now()))

    def runs(self, engagement_id: str, limit: int = 20) -> list[dict[str, Any]]:
        if not self.path or not self.path.exists():
            return []
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM genesis_runs WHERE engagement_id=? ORDER BY started_at DESC LIMIT ?",
                              (engagement_id, limit)).fetchall()
            return [dict(r) for r in rows]

    def tasks(self, run_id: str, engagement_id: str) -> list[dict[str, Any]]:
        if not self.path or not self.path.exists():
            return []
        with self._db() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM genesis_tasks WHERE run_id=? AND engagement_id=?",
                              (run_id, engagement_id)).fetchall()
            return [dict(r) for r in rows]


class Engine:
    def __init__(self, agents: dict[str, Any], history: History | None = None,
                 on_event: Callable[[str, dict[str, Any]], None] | None = None):
        self.agents = agents
        self.history = history or History(None)
        self.on_event = on_event or (lambda name, payload: None)
        self.cancelled = threading.Event()

    def cancel(self) -> None:
        self.cancelled.set()

    def _run_one(self, contract: TaskContract, context: dict[str, Any]) -> AgentResult:
        agent = self.agents.get(contract.agent)
        if agent is None:
            return AgentResult(contract.task_id, contract.agent, Status.BLOCKED, issues=[f"No agent named {contract.agent}."])
        last_error = ""
        for attempt in range(contract.retries + 1):
            if self.cancelled.is_set():
                return AgentResult(contract.task_id, contract.agent, Status.CANCELLED)
            start = time.monotonic()
            try:
                result = agent.run(contract, context)
                result.seconds = round(time.monotonic() - start, 2)
                return result
            except Exception as exc:  # an agent fault must not stop the run; it is recorded and retried
                last_error = f"{type(exc).__name__}: {exc}"
                context.setdefault("_errors", []).append({"agent": contract.agent, "attempt": attempt + 1,
                                                          "error": last_error, "trace": traceback.format_exc(limit=4)})
        return AgentResult(contract.task_id, contract.agent, Status.UNRESOLVED, issues=[last_error])

    def run(self, run_id: str, contracts: list[TaskContract], context: dict[str, Any]) -> dict[str, AgentResult]:
        """Run contracts in dependency order. ``context["results"]`` holds finished results by task id, so an agent
        can read the outputs of the tasks it depends on."""
        by_id = {c.task_id: c for c in contracts}
        results: dict[str, AgentResult] = context.setdefault("results", {})
        pending = list(contracts)
        running: dict[Any, TaskContract] = {}
        with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
            while pending or running:
                for contract in list(pending):
                    deps = [results.get(d) for d in contract.depends_on if d in by_id or d in results]
                    if any(r is None for r in deps):
                        continue
                    pending.remove(contract)
                    failed = [r for r in deps if r.status not in DONE]
                    if failed or self.cancelled.is_set():
                        contract.status = Status.CANCELLED if self.cancelled.is_set() else Status.BLOCKED
                        why = [f"{r.agent} did not finish ({r.status.value})" for r in failed]
                        results[contract.task_id] = AgentResult(contract.task_id, contract.agent, contract.status, issues=why)
                        self.history.task(run_id, contract, results[contract.task_id])
                        self.on_event("task_blocked", {"task": contract.task_id, "agent": contract.agent, "why": why})
                        continue
                    contract.status = Status.RUNNING
                    self.history.task(run_id, contract, None)
                    self.on_event("task_started", {"task": contract.task_id, "agent": contract.agent,
                                                   "objective": contract.objective})
                    running[pool.submit(self._run_one, contract, context)] = contract
                if not running:
                    if pending:  # a dependency names a task that is not in the plan
                        for contract in pending:
                            contract.status = Status.BLOCKED
                            results[contract.task_id] = AgentResult(contract.task_id, contract.agent, Status.BLOCKED,
                                                                    issues=["A task it depends on is not in the plan."])
                        pending.clear()
                    break
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    contract = running.pop(future)
                    result = future.result()
                    contract.status = result.status
                    results[contract.task_id] = result
                    self.history.task(run_id, contract, result)
                    self.on_event("task_finished", {"task": contract.task_id, "agent": contract.agent,
                                                    "status": result.status.value, "summary": result.summary})
        return results
