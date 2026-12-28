"""A follow-up about a workpaper that was delivered in this chat: changed in the same file, without the model.

What the message means is read by workpapers/corrections.py and carried out by workpapers/revision.py. This module finds the
workbook the user is looking at, knows how to run its checks again on the client's files, keeps what is needed for that with
the conversation, and says what was done.
"""

from __future__ import annotations

import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from audit_agent.agent import completion, data_tools, task_router
from audit_agent.workpapers import checks, corrections, full_review, revision
from audit_agent.workpapers.corrections import Check, Known, Setting, Unclear, Undo

_KEPT = 10   # workbooks of one conversation that can still be corrected with their checks run again


def remember(prepared: Any, artifact: dict[str, Any], state: dict[str, Any]) -> None:
    papers = prepared.session.setdefault("papers", {})
    papers.pop(artifact["artifact_id"], None)
    papers[artifact["artifact_id"]] = state
    for old in list(papers)[:-_KEPT]:
        del papers[old]


def state_of_review(prompt: str, evidence: list[str]) -> dict[str, Any]:
    """The state of a full review. A message of limits alone ("flag above 5%") asks for a review of everything with those limits."""
    if task_router.full_review(prompt):
        return revision.fresh("review", prompt, evidence)
    return {**revision.fresh("review", "Check everything", evidence), "also": [prompt]}


def _request(state: dict[str, Any], everything: bool) -> Any:
    """The review a workbook was asked for, with what was said about it since."""
    ask: Any = task_router.full_review(state["request"]) or task_router.full_review("Check everything")
    if everything:
        ask.kinds = []
    for said in state["also"]:
        limits, period = task_router.new_limits(said, again=True), task_router.full_review(f"Check everything. {said}")
        if limits is not None:
            ask.limits = limits
        elif period is not None and period.period_end:
            ask.period_start, ask.period_end = period.period_start, period.period_end
        ask.own = f"{ask.own}. {said}"
    return ask


def _in_hand(service: Any, prepared: Any, prompt: str) -> tuple[dict[str, Any], Path] | None:
    """The workbook a follow-up is about: the one it names, else the one made or changed last in this conversation."""
    held, _ = service.platform.artifacts.list(prepared.engagement_id, prepared.session_id, limit=100)
    books = sorted((r for r in held if r["status"] == "READY" and r["file_type"] == "xlsx"), key=lambda r: str(r["completed_at"]), reverse=True)
    named = [r for r in books if str(r["filename"]).casefold() in prompt.casefold()]
    for record in [*named, *books][:1]:
        try:
            return record, service.platform.artifacts.locate(prepared.engagement_id, record["id"])[0]
        except (LookupError, ValueError):
            return None
    return None


def _state(prepared: Any, record: dict[str, Any]) -> dict[str, Any]:
    """What is remembered of the workbook; for one made before corrections were, what its record tells."""
    kept = (prepared.session.get("papers") or {}).get(record["id"])
    if kept:
        return kept
    evidence, words = record["evidence_ids"], str(record["description"] or "")
    if record["generator"] == "workpapers.full_review":
        return state_of_review(words if task_router.full_review(words) else str(prepared.session.get("full_review") or "Check everything"), evidence)
    return revision.fresh("checks" if record["generator"] == "workpapers.procedures" else "other", words, evidence)


_LEAVE_OUT = re.compile(r"\b(?:ignore|skip|exclude|drop|leave\s+out|do\s+not\s+(?:show|flag|list|report|include)|don['’]?t\s+(?:show|flag|list|report|include))\b(?P<what>[^.;\d]{0,40}?)\b(?:below|under|less\s+than|smaller\s+than|lower\s+than|up\s*to)\b", re.I)   # "ignore changes below 2 lakhs"


def _wishes(prompt: str, known: Known, state: dict[str, Any]) -> list[Any]:
    if state["engine"] == "review":
        limit = _LEAVE_OUT.sub(lambda m: f"flag {m.group('what')} above", prompt)
        if re.search(r"\b(?:threshold|tolerance|limit|materiality)\b", prompt, re.I):   # "the threshold should be 25%"
            limit = " ".join(re.sub(r"\b(?:should|must|shall|has|have|needs?|ought|to|be|is|it|the|level|percentage)\b", " ", re.sub(r"\b(?:threshold|tolerance|materiality\s+(?:level|limit))\b", "limit", prompt, flags=re.I), flags=re.I).split())
        if task_router.new_limits(prompt) is not None or limit != prompt and task_router.new_limits(limit, again=True) is not None:
            return [Setting(prompt.strip(), said=limit.strip())]
    found = corrections.read(prompt, known)
    if state["engine"] == "review" and all(isinstance(w, Unclear) for w in found) and task_router.new_limits(prompt, again=True) is not None:
        return [Setting(prompt.strip())]
    # "also check ESI" after a small check is a new request; on a full review it is a check that was left out
    return [w for w in found if not (isinstance(w, Check) and w.soft and state["engine"] != "review")]


def run(service: Any, prepared: Any, prompt: str, references: list[dict[str, Any]], stream: Any) -> bool:
    """Carry a correction out and answer. False (nothing said yet) when the message is not about a workbook made here."""
    waiting = prepared.session.get("pending_correction")
    held = _in_hand(service, prepared, prompt)
    if held is None:
        return False
    record, path = held
    state = _state(prepared, record)
    if waiting and waiting.get("artifact") != record["id"]:
        waiting = None
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True)
    sheets = list(book.sheetnames)
    book.close()
    files = [r["filename"] for r in prepared.inventory]
    if not waiting and not _wishes(prompt, Known(sheets, set(), files), state) and not corrections.may_be_a_remark(prompt):
        return False   # told apart without reading the whole workbook

    folder = Path(tempfile.mkdtemp(prefix="correction_"))
    try:
        return _carry_out(service, prepared, prompt, references, stream, record, path, state, waiting, folder / record["filename"], files)
    except full_review.Stopped:
        _finish(service, prepared, prompt, references, stream, "Stopped, as you asked. The workbook is as it was.", "UNSUPPORTED")
        return True
    except Exception as problem:  # said plainly; the model could not do it either
        logging.getLogger(__name__).exception("The correction could not be carried out")
        prepared.work = completion.Work(vouched="the program", faults=[f"the correction: it stopped with an error ({type(problem).__name__}: {str(problem)[:160]})"])
        _finish(service, prepared, prompt, references, stream, f"Nothing was changed: {record['filename']} is as it was.", "PARTIAL")
        return True
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _finish(service: Any, prepared: Any, prompt: str, references: list[dict[str, Any]], stream: Any, text: str, status: str, extra: dict[str, Any] | None = None) -> None:
    prepared.agent.messages.append({"role": "user", "content": prompt.strip()})
    service._finish_assistant_turn(prepared, text, status, references, stream, extra=extra)


def _carry_out(service: Any, prepared: Any, prompt: str, references: list[dict[str, Any]], stream: Any, record: dict[str, Any], path: Path, state: dict[str, Any],
               waiting: dict[str, Any] | None, draft: Path, files: list[str]) -> bool:
    shutil.copyfile(path, draft)

    def log(message: str) -> None:
        if prepared.stop.is_set():
            raise full_review.Stopped
        stream.publish("status", {"phase": "workpaper", "message": message})

    def rows_of(remembered: dict[str, Any]) -> list[dict[str, Any]]:
        chosen = [r for r in prepared.inventory if r["id"] in set(remembered["evidence"])]
        lost = [r["filename"] for r in chosen if not r.get("file")]
        if lost or len(chosen) < len(set(remembered["evidence"])):
            raise revision.NotPossible(f"{', '.join(lost) or 'a file it was made from'} is no longer among the files of this chat, so the checks cannot be run again")
        return chosen

    def papers_of(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"name": r["filename"], "payload": r.get("document_payload") or {}, "type": r.get("document_type"), "problem": r.get("validation_error")} for r in rows if r.get("file")]

    def missing(review: Any) -> list[str]:
        return completion.missing(service._work_of_review(prepared, _request(state, False), review))

    def perform(remembered: dict[str, Any], everything: bool) -> Any:
        rows = rows_of(remembered)
        if not rows:
            raise revision.NotPossible("it was made without any file of this chat")
        sheets = service._spreadsheets(prepared, {r["id"] for r in rows})
        left_out = service._left_out_of_archives(prepared, rows)
        if remembered["engine"] == "checks" and not everything:
            return checks.perform(remembered["request"], sheets, log, papers_of(rows), left_out, remembered["partly"], remembered["corrected"])
        return full_review.perform(_request(remembered, everything), sheets, papers_of(rows), left_out, log, missing, remembered["corrected"])

    attached = [i for i in prepared.turn_evidence_ids if i not in state["evidence"]]
    work = revision.Revision(draft, state, perform, missing, papers_of(prepared.inventory), log=log, attached=attached)
    known = work.known
    known.files = files
    wishes = None
    if waiting:
        prepared.session.pop("pending_correction", None)
        wishes = corrections.complete(corrections.from_data(waiting["wish"]), prompt, known)
        rest = [corrections.from_data(w) for w in waiting.get("rest") or []]
        if wishes == [] and not rest:
            prepared.work = completion.Work(exempt=True)
            _finish(service, prepared, prompt, [], stream, "All right, that is left as it is.", "COMPLETED")
            return True
        wishes = [*wishes, *rest] if wishes is not None else None
        for wish in wishes or []:   # the log shows the request and the answer that completed it
            if wish.words != prompt.strip() and wish not in rest:
                wish.words = f"{wish.words} … {prompt.strip()}"
    if wishes is None:
        wishes = _wishes(prompt, known, state)
        if not wishes and not attached:
            wishes = corrections.remarks(prompt, known)
        if not wishes:
            return False
    if any(isinstance(w, Unclear) for w in wishes) and prepared.session.get("pending_plan") and all(isinstance(w, Unclear) for w in wishes):
        return False   # an answer to a question another part of the program asked

    stream.publish("tool_start", {"step": 1, "tool": "correct_workpaper", "arguments": {"file": record["filename"], "words": prompt.strip()[:300]}})
    if any(isinstance(w, Undo) for w in wishes):
        return _undo(service, prepared, prompt, stream, record, state)
    result = work.carry_out(wishes)
    ran = result.again or any(k in ("figure correction", "missing procedure", "new limit") for k in result.kinds)
    stream.publish("tool_result", {"step": 1, "ok": True, "tool": "correct_workpaper", "preview": {"kind": result.kinds, "changes_logged": len(work.lines), "checks_that_changed": result.again}})
    files_out: list[dict[str, Any]] = []
    if result.changed:
        changed = service.platform.artifacts.revise(prepared.engagement_id, record["id"], lambda target: shutil.copyfile(draft, target))
        files_out = data_tools.publish_artifacts(service, prepared, stream, [changed])
        remember(prepared, files_out[0], work.state)
        result.said.append(f"This is the same workbook, {record['filename']}, changed in place. Each change is on its sheet “Revision log”; say “undo” to take the last one back.")
    prepared.work = completion.Work(vouched="carried out by the program and read back from the saved workbook", faults=list(dict.fromkeys(result.open)))
    names = {r["filename"] for r in prepared.inventory if r["id"] in set(work.state["evidence"])}
    references = service._as_read(references, {n: "" for n in names}, []) if ran else references
    text = "\n\n".join(result.said)
    if result.question is not None:
        question = result.question
        prepared.session["pending_correction"] = {"artifact": record["id"], "wish": corrections.to_data(question), "rest": [corrections.to_data(w) for w in result.rest]}
        left = [f"- {line[:1].upper()}{line[1:]}" for line in prepared.work.faults]
        text = "\n\n".join(x for x in (text, "**Not done:**\n" + "\n".join(left) if left else "", question.question) if x)
        _finish(service, prepared, prompt, references, stream, text, "NEEDS_INPUT",
                {"clarification": {"question": question.question, "options": question.options, "field": "correction"}, **({"artifacts": files_out} if files_out else {})})
        return True
    _finish(service, prepared, prompt, references, stream, text, "COMPLETED", {"artifacts": files_out} if files_out else None)
    return True


def _undo(service: Any, prepared: Any, prompt: str, stream: Any, record: dict[str, Any], state: dict[str, Any]) -> bool:
    earlier = service.platform.artifacts.previous(prepared.engagement_id, record["id"])
    if earlier is None or not state.get("before"):
        stream.publish("tool_result", {"step": 1, "ok": True, "tool": "correct_workpaper", "preview": {"kind": ["undo"], "changes_logged": 0}})
        prepared.work = completion.Work(vouched="the program", faults=[f"undoing: {record['filename']} has not been changed since it was made, so there is nothing to take back"])
        _finish(service, prepared, prompt, [], stream, "", "COMPLETED")
        return True
    told: list[Any] = []
    changed = service.platform.artifacts.revise(prepared.engagement_id, record["id"], lambda target: told.append(revision.undo(target, earlier, state, prompt.strip())))
    back, undone = told[0]
    stream.publish("tool_result", {"step": 1, "ok": True, "tool": "correct_workpaper", "preview": {"kind": ["undo"], "changes_logged": 1}})
    files_out = data_tools.publish_artifacts(service, prepared, stream, [changed])
    remember(prepared, files_out[0], back)
    prepared.work = completion.Work(vouched="the program put the version before the last change back")
    _finish(service, prepared, prompt, [], stream, f"**Undone:** “{undone}”. {record['filename']} is as it was before that change, and the sheet “Revision log” still lists both. Say “undo” again to bring the change back.",
            "COMPLETED", {"artifacts": files_out})
    return True
