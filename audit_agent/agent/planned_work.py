"""A message about attached files, carried out from a plan.

The local model turns the message into a plan (genesis/planner.py). The ready-made procedures the plan names run as they always
did, each on its own plain request; what no procedure does is made as the sheets the plan describes. The answers become one reply,
and it is called completed only when every part of the plan was carried out and holds.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from audit_agent.agent import completion, orchestrator, task_router
from audit_agent.genesis import planner
from audit_agent.genesis.gateway import Gateway, GatewayError
from audit_agent.workpapers import asked

IN_WORDS = {"explain", "read_documents"}   # answered in words; no workbook is made
_KEPT = 700                                # characters of the last request kept for "the same for …"


class Held:
    """The event stream of one part of a plan: progress goes on to the user, the last word is kept for the joint reply."""

    def __init__(self, stream: Any) -> None:
        self.stream, self.final, self.error = stream, None, ""   # type: Any, dict[str, Any] | None, str
        self.terminal: str | None = None

    @property
    def turn_id(self) -> str:
        return self.stream.turn_id

    @property
    def session_id(self) -> Any:
        return self.stream.session_id

    def publish(self, name: str, payload: dict[str, Any] | None = None) -> None:
        if self.terminal:
            return
        if name == "final":
            self.terminal, self.final = name, dict(payload or {})
        elif name == "error":
            self.terminal, self.error = name, str((payload or {}).get("message") or "it stopped with an error")
        else:
            self.stream.publish(name, payload)

    __call__ = publish


# ------------------------------------------------------------------------------------------------- whether it is ours
def _attached(prepared: Any) -> list[dict[str, Any]]:
    chosen = set(prepared.turn_evidence_ids)
    return [r for r in prepared.inventory if r["id"] in chosen and r.get("file")]


def wanted(service: Any, prepared: Any, prompt: str) -> bool:
    """Every message about attached files, unless a question of another engine is waiting for just this answer."""
    from audit_agent.workpapers import maker
    if os.environ.get("GENESIS_PLANNER", "1") == "0" or not _attached(prepared):
        return False
    reading = service._reading(prepared, prompt)
    if reading.kind == "acknowledge" or reading.formats_only:
        return False
    pending = prepared.session.get("pending_plan")
    if pending and orchestrator.resolve_reply(pending, prompt, prepared.inventory) is not None:
        return False
    return not maker.available()


def _folder(service: Any, prepared: Any) -> Path:
    """The files of the turn under the names the user gave them."""
    folder = Path(tempfile.mkdtemp(prefix="planned-")).resolve()
    for row in _attached(prepared):
        path, name = Path(prepared.workspace) / row["file"], re.sub(r"[/\\:]", "_", Path(str(row["filename"])).name)
        if Path(name).suffix.lower() != path.suffix.lower():
            name += path.suffix
        shutil.copyfile(path, folder / name)
    return folder


# ------------------------------------------------------------------------------------------------- one turn
def run(service: Any, prepared: Any, prompt: str, references: list[dict[str, Any]], stream: Any) -> bool:
    """Plan the message and carry the plan out. False (nothing said yet) when no plan could be made."""
    from audit_agent.genesis.evidence import Evidence

    asked_before = prepared.session.pop("pending_request", None)
    request = f"{asked_before['request']}. {prompt.strip()}" if asked_before else prompt.strip()
    folder = _folder(service, prepared)

    def log(message: str) -> None:
        stream.publish("status", {"phase": "plan", "message": message})
    try:
        log("Reading your files…")
        evidence = Evidence(folder, quick=True)
        plan, shown = planner.make(request, evidence, gateway=Gateway(), engagement_id=str(prepared.engagement_id), before=str(prepared.session.get("last_request") or ""), log=log)
    except (GatewayError, OSError, ValueError) as problem:
        logging.getLogger(__name__).warning("No plan could be made: %s", problem)
        shutil.rmtree(folder, ignore_errors=True)
        return False
    try:
        return _carry_out(service, prepared, prompt, request, references, stream, plan, shown, evidence, bool(asked_before))
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _carry_out(service: Any, prepared: Any, prompt: str, request: str, references: list[dict[str, Any]], stream: Any, plan: planner.Plan, shown: list[Any], evidence: Any, answered: bool) -> bool:
    if plan.procedures and set(plan.procedures) <= IN_WORDS and not plan.sheets:
        _in_words(service, prepared, request, references, stream, plan.procedures[0])
        return True
    stream.publish("tool_start", {"step": 1, "tool": "plan_request", "arguments": {"files": [r["filename"] for r in _attached(prepared)]}})
    if not plan.procedures and not plan.sheets:
        stream.publish("tool_result", {"step": 1, "ok": True, "tool": "plan_request", "preview": {"question": plan.question}})
        if answered:       # one question is enough; the other engines try the request as it stands
            return False
        prepared.session["pending_request"] = {"request": request, "question": plan.question}
        prepared.agent.messages.append({"role": "user", "content": prompt.strip()})
        prepared.work.exempt = True
        service._finish_assistant_turn(prepared, plan.question, "NEEDS_INPUT", references, stream, extra={"clarification": {"question": plan.question, "options": [], "field": "request"}})
        return True
    stream.publish("tool_result", {"step": 1, "ok": True, "tool": "plan_request", "preview": {
        "understood": plan.wants, "checks": plan.procedures, "sheets": [{"name": s.name, "columns": [c.name for c in s.columns]} for s in plan.sheets], "looks": len(plan.looks)}})
    prepared.session["last_request"] = (plan.wants or request)[:_KEPT]
    prepared.looks, prepared.looked = list(plan.looks), ([], [])
    said = len(prepared.agent.messages)
    texts: list[str] = []
    missing: list[str] = []
    files: list[dict[str, Any]] = []
    extra: dict[str, Any] = {}
    for name in plan.procedures:
        if name in IN_WORDS:
            continue
        done, left, aside = _procedure(service, prepared, name, request, plan, references, stream)
        missing += left
        if done:
            texts.append(str(done.get("content") or "") + (f"\n\nAlso part of this check, but not possible here: {'; '.join(aside)}." if aside else ""))
            files += done.get("artifacts") or []
            references = done.get("evidence_references") or references
            extra |= {k: v for k, v in done.items() if k in ("reconciliation", "clarification")}
            if done.get("status") == "NEEDS_INPUT":
                extra["status"] = "NEEDS_INPUT"
    if plan.sheets:
        text, made, left = _sheets(service, prepared, plan, shown, evidence, request, references, stream)
        texts.append(text)
        files += made
        missing += left
    missing += [f"{line}: this could not be carried out" for line in prepared.looked[1] if line not in prepared.looked[0]]
    if plan.looks and not files:
        missing.append("the formatting: there is no workbook to format")
    missing += [f"{line}: I do not know how to do this" for line in plan.dropped]
    missing += [f"“{words}”: nothing in this reply answers it" for words in plan.uncovered]
    if prepared.looked[0]:
        texts.append("**Formatting done:** " + "; ".join(prepared.looked[0]) + ".")
    if plan.question:
        texts.append(f"If you meant something else, tell me: {plan.question}")
    del prepared.agent.messages[said:]                    # the parts spoke for themselves; the conversation keeps the joint reply
    prepared.agent.messages.append({"role": "user", "content": prompt.strip()})
    prepared.work = completion.Work(request=request, vouched="carried out from a plan, each part by the program")
    prepared.work.did_all("carried out from the plan")
    prepared.work.faults = list(dict.fromkeys(missing))
    status = extra.pop("status", "COMPLETED")
    service._finish_assistant_turn(prepared, "\n\n".join(t for t in texts if t), status, references, stream, extra={**extra, "artifacts": files})
    return True


def _in_words(service: Any, prepared: Any, request: str, references: list[dict[str, Any]], stream: Any, kind: str) -> None:
    rows = _attached(prepared)
    prose = [r for r in rows if Path(str(r["file"])).suffix.lower() in service.PROSE_EXTENSIONS]
    if kind == "read_documents" and rows and len(prose) == len(rows):
        service._run_verified_documents(prepared, task_router.plan(request, "auto", has_evidence=True), references, stream)
    elif kind == "read_documents":
        service._run_document_inspection(prepared, request, references, stream)
    else:
        service._run_general_turn(prepared, request, references, stream)


def _procedure(service: Any, prepared: Any, name: str, request: str, plan: planner.Plan, references: list[dict[str, Any]], stream: Any) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    """One ready-made procedure on its own plain request: (its answer, what it left open, what it could not do and nobody asked for)."""
    what, ask = planner.PROCEDURES[name]
    held = Held(stream)
    prepared.work = completion.Work(request=ask or request)
    if name == "full_review":
        everything: Any = task_router.full_review(ask)
        everything.limits = task_router.new_limits(request, again=True) or everything.limits
        done = service._run_full_review(prepared, ask, everything, references, held)
    elif name == "analytical_review":
        done = service._run_team_analysis(prepared, ask, references, held)
    elif name == "bank_reconciliation":
        prepared.agent.messages.append({"role": "user", "content": ask})
        service._run_deterministic_bank_reconciliation(prepared, ask, references, held)
        done = True
    elif name == "loan_review":
        done = service._answer_directly(prepared, ask, references, held)
    elif name == "rules_test":
        done = service._run_assignment(prepared, request, references, held)
    else:
        done = service._run_checks(prepared, ask, references, held)
    if not done or held.final is None:
        return None, [f"{what}: {held.error or 'the attached files hold nothing this check can work on'}"], []
    work = prepared.work
    named = set(asked.keys(" . ".join([request, plan.wants, *(a.means for a in plan.asks)])))
    aside = [key for key in work.unable if key not in named and work.performed] if name != "full_review" else []
    notes = [f"{asked.label(key)} ({work.unable.pop(key)})" for key in aside]
    work.did(aside)
    left = completion.missing(work) if held.final.get("status") != "NEEDS_INPUT" else []
    if held.final.get("status") in ("PARTIAL", "UNSUPPORTED") and not left:
        left = [str(x) for x in held.final.get("missing") or []] or [f"{what}: not finished, see below"]
    return held.final, left, notes


def _sheets(service: Any, prepared: Any, plan: planner.Plan, shown: list[Any], evidence: Any, request: str, references: list[dict[str, Any]], stream: Any) -> tuple[str, list[dict[str, Any]], list[str]]:
    """The tables no ready-made procedure makes: (what to say, the files, what is missing)."""
    held = Held(stream)
    prepared.work = completion.Work(request=request)
    service._run_model_workpaper(prepared, f"{request}\n\nIn short: {plan.wants}\nColumns: " + "; ".join(f"{s.name}: {', '.join(c.name for c in s.columns)}" for s in plan.sheets), references, held)
    final = held.final or {}
    left = completion.missing(prepared.work)
    return str(final.get("content") or ""), final.get("artifacts") or [], left or ([] if final.get("artifacts") else [f"the working paper: {held.error or 'it could not be made'}"])
