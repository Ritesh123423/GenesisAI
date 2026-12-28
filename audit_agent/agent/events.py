"""Assistant event contract, version 1.

Every assistant route builds its stream events here, so live chat and replayed
chat show the same thing. The contract only adds fields: nothing that existing
consumers read is removed, renamed or retyped.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any, Callable

from audit_agent.agent.context_budget import shrink_json

SCHEMA_VERSION = 1
TERMINAL_EVENTS = frozenset({"final", "error"})
# Deterministic engine results are shown in full; they are already capped.
UNSHORTENED_TOOLS = frozenset({"multi_pass_reconcile", "reconcile_datasets", "custom_reconcile"})
RETRYABLE_ERRORS = frozenset({
    "unavailable", "timeout", "invalid_response", "ollama_http_error", "request_failed",
    "context_exceeded", "tool_selection_failed", "document_answer_failed",
})
EMPTY_RESULT = {"message": "The tool returned no records."}
# Multi-step orchestration (Phase C). Additive: consumers that do not know these events ignore them.
STEP_STATUSES = ("pending", "running", "completed", "partial", "needs_input", "unsupported", "failed", "skipped")
STEP_TERMINAL = frozenset(STEP_STATUSES) - {"pending", "running"}
PLAN_OUTCOMES = ("COMPLETED", "PARTIAL", "NEEDS_INPUT", "UNSUPPORTED", "FAILED")
CAPABILITIES = ("compare", "reconcile", "analyze", "explain", "generate")


def tool_start(step: Any, tool: str, arguments: Any, call_id: str | None = None) -> dict[str, Any]:
    return {"call_id": call_id or f"c{step}-{tool}", "step": step, "tool": tool,
            "arguments": arguments if isinstance(arguments, dict) else {}}


def _failure_text(data: Any) -> str | None:
    """Parsers report failure inside an otherwise successful tool call."""
    if isinstance(data, dict) and data.get("error") and not data.get("records") and not data.get("full_text"):
        return str(data["error"])
    return None


def tool_result(step: Any, tool: str, arguments: Any, result: dict[str, Any],
                call_id: str | None = None, duration_ms: int | None = None) -> dict[str, Any]:
    """Turn a registry result into the one ``tool_result`` shape.

    ``preview`` always holds exactly one of a non-empty ``data`` object or a
    non-empty ``error`` string.
    """
    result = result if isinstance(result, dict) else {"ok": False, "error": str(result)}
    preview = result.get("preview") if isinstance(result.get("preview"), dict) else {}
    data = result.get("data", preview.get("data"))
    failure = result.get("error") or preview.get("error") or _failure_text(data)
    ok = bool(result.get("ok", "error" not in result)) and not failure

    payload: dict[str, Any] = {
        "call_id": call_id or f"c{step}-{tool}", "step": step, "tool": tool,
        "arguments": arguments if isinstance(arguments, dict) else {},
        "ok": ok, "preview_truncated": False,
    }
    if ok:
        if data is not None and not isinstance(data, dict):
            data = {"value": data}
        if data and tool not in UNSHORTENED_TOOLS:
            data, payload["preview_truncated"] = shrink_json(data, list_limit=50, text_limit=2000)
        data = data or dict(EMPTY_RESULT)
        payload["preview"] = {"data": data}
        payload["data"] = data  # Deprecated alias, kept for one release.
    else:
        message = str(failure or "The tool failed without giving a reason.")[:1000]
        payload["preview"] = {"error": message}
        payload["error"] = message
        payload["error_code"] = str(result.get("error_code") or "tool_failed")
    if result.get("result_hash"):
        payload["result_hash"] = result["result_hash"]
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    for extra in ("datasets",):
        if extra in result:
            payload[extra] = result[extra]
    return payload


class EventStream:
    """Stamp every event of one turn, and let only one terminal event through."""

    def __init__(self, emit: Callable[[str, dict[str, Any]], None], session_id: str | None = None,
                 persist: Callable[[str, dict[str, Any]], None] | None = None,
                 before_final: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> None:
        self._emit = emit
        self._persist = persist
        self._before_final = before_final  # settles the status of the answer; no route can go around it
        self._lock = threading.Lock()
        self.session_id = session_id
        self.turn_id = uuid.uuid4().hex[:16]
        self.seq = 0
        self.terminal: str | None = None
        self._arguments: dict[tuple[Any, str], tuple[str, dict[str, Any]]] = {}
        self._calls = 0

    def publish(self, name: str, payload: dict[str, Any] | None = None) -> None:
        with self._lock:
            if self.terminal:
                return
            body = dict(payload or {})
            if name == "tool_start":
                self._calls += 1
                built = tool_start(body.get("step"), str(body.get("tool") or ""), body.get("arguments"),
                                   body.get("call_id") or f"c{self._calls}")
                self._arguments[(built["step"], built["tool"])] = (built["call_id"], built["arguments"])
                body = {**body, **built}
            elif name == "tool_result":
                key = (body.get("step"), str(body.get("tool") or ""))
                call_id, arguments = self._arguments.get(key, (None, {}))
                body = tool_result(key[0], key[1], body.get("arguments") or arguments, body,
                                   body.get("call_id") or call_id, body.get("duration_ms"))
            elif name == "error":
                body.setdefault("retryable", body.get("code") in RETRYABLE_ERRORS)
            elif name == "final" and self._before_final:
                body = self._before_final(body)
            if name in TERMINAL_EVENTS:
                self.terminal = name
            self.seq += 1
            body.update({"schema_version": SCHEMA_VERSION, "turn_id": self.turn_id, "seq": self.seq})
            if self.session_id:
                body["session_id"] = self.session_id
            # Progress messages are live only; everything else is replayable.
            if self._persist and name != "status":
                self._persist(name, body)
            self._emit(name, body)

    __call__ = publish


def normalise_events(events: list[Any]) -> list[Any]:
    """Fill gaps in stored events written before this contract, without rewriting them."""
    started: dict[tuple[Any, Any], dict[str, Any]] = {}
    normalised: list[Any] = []
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("data"), dict):
            normalised.append(event)
            continue
        name, data = event.get("event"), event["data"]
        key = (data.get("step"), data.get("tool"))
        if name == "tool_start":
            started[key] = data.get("arguments") if isinstance(data.get("arguments"), dict) else {}
        elif name == "tool_result":
            preview = data.get("preview") if isinstance(data.get("preview"), dict) else {}
            if not preview.get("data") and not preview.get("error") or "arguments" not in data:
                rebuilt = tool_result(data.get("step"), str(data.get("tool") or ""),
                                      data.get("arguments") or started.get(key, {}), data,
                                      data.get("call_id"), data.get("duration_ms"))
                event = {**event, "data": {**data, **rebuilt}}
        normalised.append(event)
    return normalised


def validate_event(name: str, payload: dict[str, Any]) -> list[str]:
    """Return contract violations for one stamped event (used by the tests)."""
    problems = []
    for field in ("schema_version", "turn_id", "seq"):
        if field not in payload:
            problems.append(f"{name}: missing {field}")
    if name in ("tool_start", "tool_result"):
        if not isinstance(payload.get("arguments"), dict):
            problems.append(f"{name}: arguments must be an object")
        for field in ("call_id", "step", "tool"):
            if payload.get(field) in (None, ""):
                problems.append(f"{name}: missing {field}")
    if name == "tool_result":
        preview = payload.get("preview")
        if not isinstance(preview, dict) or set(preview) - {"data", "error"} or len(preview) != 1:
            problems.append("tool_result: preview must hold exactly one of data or error")
        elif "data" in preview and not (isinstance(preview["data"], dict) and preview["data"]):
            problems.append("tool_result: preview.data must be a non-empty object")
        elif "error" in preview and not (isinstance(preview["error"], str) and preview["error"]):
            problems.append("tool_result: preview.error must be a non-empty string")
        elif payload.get("ok") is not ("data" in preview):
            problems.append("tool_result: ok does not match preview")
    if name == "plan":
        steps = payload.get("steps")
        if not isinstance(payload.get("plan_id"), str) or not isinstance(steps, list) or not steps:
            problems.append("plan: needs plan_id and a non-empty steps list")
        else:
            ids = [step.get("step_id") for step in steps]
            if len(ids) != len(set(ids)):
                problems.append("plan: duplicate step_id")
            for step in steps:
                if step.get("capability") not in CAPABILITIES or step.get("status") != "pending":
                    problems.append(f"plan: bad step {step.get('step_id')}")
                if any(dep not in ids for dep in step.get("depends_on", [])):
                    problems.append(f"plan: step {step.get('step_id')} depends on an unknown step")
    if name == "step":
        for field in ("plan_id", "step_id", "index", "total_steps", "capability", "title", "status"):
            if payload.get(field) in (None, ""):
                problems.append(f"step: missing {field}")
        if payload.get("status") not in STEP_STATUSES:
            problems.append(f"step: unknown status {payload.get('status')}")
        if payload.get("status") == "needs_input" and not (payload.get("needs_input") or {}).get("question"):
            problems.append("step: needs_input without a question")
        if payload.get("status") in {"completed", "partial"} and not payload.get("summary"):
            problems.append("step: a completed or partial step must say what it produced")
        if payload.get("status") in {"failed", "unsupported", "skipped"} and not (payload.get("error") or payload.get("reason")):
            problems.append("step: a failed, unsupported or skipped step must give a reason")
    if name == "error":
        for field in ("code", "message", "retryable"):
            if field not in payload:
                problems.append(f"error: missing {field}")
    if name == "final":
        if "content" not in payload:
            problems.append("final: missing content")
        orchestration = payload.get("orchestration")
        if orchestration is not None:
            if orchestration.get("status") not in PLAN_OUTCOMES:
                problems.append("final: orchestration.status is not a known outcome")
            states = [step.get("status") for step in orchestration.get("steps", [])]
            if any(state not in STEP_TERMINAL and state != "pending" for state in states):
                problems.append("final: orchestration has a step in a non-final state")
            if orchestration.get("status") == "COMPLETED" and any(state != "completed" for state in states):
                problems.append("final: COMPLETED but not every step completed")
            if payload.get("status") == "COMPLETED" and orchestration.get("status") != "COMPLETED":
                problems.append("final: status COMPLETED does not match the orchestration outcome")
        coverage = payload.get("coverage")
        if coverage is not None:
            rows = coverage.get("documents", [])
            ids = [row.get("evidence_id") for row in rows]
            if len(ids) != len(set(ids)):
                problems.append("final: a document appears twice in coverage")
            if coverage.get("complete") and any(row.get("status") != "included_full" for row in rows):
                problems.append("final: coverage cannot be complete")
            if payload.get("status") == "COMPLETED" and any(row.get("status") in ("omitted", "unreadable") for row in rows):
                problems.append("final: COMPLETED with an omitted or unreadable document")
        for item in (payload.get("answer") or {}).get("items", []):
            if item.get("status") == "found" and not item.get("citations"):
                problems.append(f"final: found item {item.get('key')} has no citation")
    return problems
