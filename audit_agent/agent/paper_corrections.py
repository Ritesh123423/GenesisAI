"""A follow-up about a workpaper that was delivered in this chat: changed in the same file.

What a plain message means is read by workpapers/corrections.py without the model; any other wording is read by the local model
(genesis/followup.py) into the same wishes. workpapers/revision.py carries them out, and genesis/amend.py for a workbook that was
made from a plan. This module finds the
workbook the user is looking at, knows how to run its checks again on the client's files, keeps what is needed for that with
the conversation, and says what was done.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from audit_agent.agent import completion, data_tools, task_router
from audit_agent.genesis import cash_class
from audit_agent.workpapers import checks, corrections, full_review, grounds, revision
from audit_agent.workpapers.corrections import Change, Check, Figure, Known, Look, Setting, Unclear, Undo, Wording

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


def _planned(state: dict[str, Any]) -> bool:
    return bool(state["engine"] == "plan" and state.get("plan"))


def _asks_model(service: Any, prepared: Any, prompt: str) -> bool:
    """Whether the local model may read the message. New files with it are new work."""
    return os.environ.get("GENESIS_PLANNER", "1") != "0" and not prepared.session.get("pending_plan") and not prepared.session.get("pending_request") and bool(re.search(r"\w{2}", prompt)) \
        and service._reading(prepared, prompt).kind != "acknowledge"


_LOOK_WORDS = re.compile(r"colou?r|header|heading|title|total|figure|number|text|row|column|sheet|tab|cell|line|bold|border|font|format|size|width|wide|highlight|shad|background|italic|underline|align|cent(?:er|re)|freeze|filter|decimal|comma|style|print|page|"
                         r"negative|bracket|bigger|smaller|light|dark|grid|wrap|left|right|landscape|portrait|make|give|show|want|use|put|keep|change|set|please|should|need|like|also|only|all|every|with|without|remove|add|instead|not", re.I)


def _certain(prompt: str, known: Known, found: list[Any], planned: bool) -> bool:
    """Whether the program has read every wish of a message for certain, so that the model is not needed."""
    if not found or any(isinstance(w, Unclear) or isinstance(w, Check) and (planned or not w.keys) for w in found):
        return False
    if any(isinstance(w, Undo) for w in found):
        return True
    if planned and any(isinstance(w, Look) and (w.do == "add column" or w.do == "hide" and w.part == "column") or isinstance(w, Setting) or isinstance(w, Wording) and w.what == "period" for w in found):
        return False
    taken = corrections.take(corrections.without_numbered_names(prompt, known), known.words)
    figures = [w for w in found if isinstance(w, Figure)]
    if figures:
        given = [x for w in figures for x in (w.new, w.old) if x is not None]
        if len(taken.amounts) > len(given) or any(w.unsure or not (w.row or w.cell or w.old is not None) and not all(c.rstrip("s") in {k.rstrip("s") for k in known.words} for c in w.clues) for w in figures):
            return False
        return True
    names = {w for n in (*known.sheets, *known.files) for w in re.findall(r"[a-z0-9]+", n.casefold())}
    rest = [w for w in corrections.telling(taken.text) if not _LOOK_WORDS.search(w) and w not in corrections.COLOURS and w not in corrections.FONTS and w not in names and not any(w in f for f in corrections.FONTS)]
    return all(isinstance(w, (Wording, Setting, Check)) for w in found) or not rest


def _other_file(prepared: Any, prompt: str, state: dict[str, Any]) -> bool:
    """Whether the message speaks of a file this workbook was not made from: then it is new work."""
    said = set(re.findall(r"[^\W_]+", prompt.casefold()))
    used = {t for s in state["plan"]["sheets"] for t in s["tables"]}
    for row in prepared.inventory:
        words = {w for w in re.findall(r"[^\W_]+", Path(str(row["filename"])).stem.casefold()) if len(w) > 2 and not w.isdigit()}
        if len(words) > 1 and words <= said and not any(words <= set(re.findall(r"[^\W_]+", t.casefold())) for t in used):
            return not re.search(r"\b(?:add|also|bhi|same|this|isme|isi)\b", prompt, re.I)
    return False


def _read_by_model(service: Any, prepared: Any, prompt: str, path: Path, state: dict[str, Any], known: Known, found: list[Any]) -> tuple[list[Any], list[str]] | None:
    """The wishes of a message in any wording: (wishes, words that stay open). None when it is not about this workbook."""
    from openpyxl import load_workbook

    from audit_agent.genesis import followup
    from audit_agent.genesis.gateway import GatewayError
    planned = _planned(state)
    if planned and _other_file(prepared, prompt, state):
        return None
    try:
        said = followup.read(prompt, load_workbook(path), engagement_id=str(prepared.engagement_id))
    except GatewayError as problem:
        logging.getLogger(__name__).warning("The follow-up could not be read by the model: %s", problem)
        return (found, []) if found else None
    if said.about != followup.HERE and not found or not said.wishes:
        return (found, []) if found and not all(isinstance(w, (Unclear, Check)) for w in found) else None
    out: list[Any] = []
    for wish in said.wishes:
        if isinstance(wish, Look):                       # the program reads a colour more surely than the model
            wish = next((w for w in found if isinstance(w, Look) and (w.part, w.do) == (wish.part, wish.do)), wish)
        elif isinstance(wish, Change) and not planned:
            keys, _ = corrections.named_checks(corrections.plain(wish.means))
            if not keys:
                if len(said.wishes) == 1:
                    return None                          # a table of its own: planned as new work
            else:
                wish = Check(prompt.strip(), wish.means, keys)
        out.append(wish)
    changes = any(isinstance(w, Change) for w in out)
    out += [w for w in found if isinstance(w, Look) and w.do not in ("add column", "hide") and not changes and not any(isinstance(x, Look) and (x.part, x.do) == (w.part, w.do) for x in out)]
    out += [w for w in found if isinstance(w, Figure) and not changes and not any(isinstance(x, Figure) for x in out)]
    return out, [x for x in said.lost if len(x.split()) > 1]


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
    bare = Known(sheets, set(), files)
    if not waiting and not _wishes(grounds.of(prompt, bare)[0], bare, state) and not corrections.may_be_a_remark(prompt) and (not _asks_model(service, prepared, prompt) or corrections.is_question(prompt)):
        return False   # told apart without reading the whole workbook

    folder = Path(tempfile.mkdtemp(prefix="correction_"))
    prepared.about = record["id"]
    try:
        done = _carry_out(service, prepared, prompt, references, stream, record, path, state, waiting, folder / record["filename"], files)
        prepared.about = record["id"] if done else ""
        return done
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
    work: Any = None
    if _planned(state):
        from audit_agent.agent import planned_work
        from audit_agent.genesis import amend
        try:
            client_files = planned_work._folder(service, prepared, rows_of(state))
        except revision.NotPossible as problem:
            logging.getLogger(__name__).info("%s; only the look can be changed", problem)
            state = {**state, "engine": "other"}
        else:
            try:
                work = amend.Amended(draft, state, client_files, engagement_id=str(prepared.engagement_id), stopped=prepared.stop.is_set, papers=papers_of(prepared.inventory), log=log, attached=attached)
            except BaseException:
                shutil.rmtree(client_files, ignore_errors=True)
                raise
    try:
        return _changed(service, prepared, prompt, references, stream, record, path, state, waiting, draft, files, attached,
                        work or revision.Revision(draft, state, perform, missing, papers_of(prepared.inventory), log=log, attached=attached))
    finally:
        if work is not None:
            shutil.rmtree(client_files, ignore_errors=True)


def _changed(service: Any, prepared: Any, prompt: str, references: list[dict[str, Any]], stream: Any, record: dict[str, Any], path: Path, state: dict[str, Any], waiting: dict[str, Any] | None, draft: Path, files: list[str],
             attached: list[str], work: Any) -> bool:
    """Read the message, carry it out on the draft, put the draft in the place of the workbook, and answer."""
    known = work.known
    known.files = files
    sent = [str(r["filename"]) for r in prepared.inventory if r["id"] in set(prepared.sent_now) - set(state["evidence"])]
    known.others = [r["filename"] for r in prepared.inventory if r["id"] not in set(state["evidence"])]
    work.user = str(prepared.user.get("full_name") or prepared.user.get("email") or "")
    work.by = f"{work.user} ({str(prepared.user.get('role') or '').title()})" if prepared.user.get("role") else work.user
    wishes, answer = None, ""
    asked = corrections.from_data(waiting["wish"]) if waiting else None
    request, given = grounds.of(prompt, known, isinstance(getattr(asked, "held", None), Figure))
    if waiting and asked is not None:
        prepared.session.pop("pending_correction", None)
        if asked.lacks == "grounds" and sent and grounds.handed_over(prompt, known, sent):
            wishes = [asked.held]                        # the file is the answer
        else:
            wishes = corrections.complete(asked, prompt if asked.lacks == "grounds" else request, known)
        rest = [corrections.from_data(w) for w in waiting.get("rest") or []]
        if asked.lacks == "grounds" and wishes and isinstance(first := wishes[0], Figure):      # one answer for all the figures that were asked about together
            given = grounds.Grounds(first.why, first.proof, first.proof_file)
        if wishes == [] and not rest:
            prepared.work = completion.Work(exempt=True)
            _finish(service, prepared, prompt, [], stream, "All right, that is left as it is.", "COMPLETED")
            return True
        if wishes and _planned(state) and all(getattr(w, "words", "") == prompt.strip() for w in wishes):
            wishes = None                                # no answer to the question but another wish: read like any other message
        answer = str(waiting.get("first") or waiting["wish"].get("question") or "") if wishes else ""
        wishes = [*wishes, *rest] if wishes is not None else None
        for wish in wishes or []:   # the log shows the request and the answer that completed it
            if wish.words != prompt.strip() and (wish not in rest or asked.lacks == "grounds" and isinstance(wish, Figure)):
                wish.words = f"{wish.words} … {prompt.strip()}"
    lost: list[str] = []
    if wishes is None:
        request, given = grounds.of(prompt, known)
        wishes = _wishes(request, known, state)
        if not attached and _asks_model(service, prepared, prompt) and not _certain(request, known, wishes, _planned(state)) and not (not wishes and corrections.is_question(prompt)):
            stream.publish("status", {"phase": "workpaper", "message": "Reading your message against the workbook…"})
            read = _read_by_model(service, prepared, request, path, state, known, wishes)
            if read is None:
                return False
            wishes, lost = read
            if not given.proof and any(isinstance(w, Figure) for w in wishes):      # what the model had no place for may be the ground
                given, lost = grounds.among(lost, given, known)
        if _planned(state):                              # a column that is added or was missed is part of the plan, with or without the model
            wishes = [Change(w.words, f"add a column for {w.name.rsplit(' column', 1)[0]}") if isinstance(w, Check) and w.name.endswith(" column")
                      else Change(w.words, f"add a column for {w.value or w.at}") if isinstance(w, Look) and w.do == "add column" else w for w in wishes]
        if not wishes and not attached:
            wishes = corrections.remarks(request, known)
        if not wishes:
            return False
        for wish in wishes:                              # the log shows the message as it was typed
            for one in (wish, getattr(wish, "held", None)):
                if one is not None and one.words.strip() == request.strip():
                    one.words = prompt.strip()
    if sent and not given.proof:                         # a file sent with the correction is the evidence for it; one from an earlier message has to be named
        given.proof, given.file = ", ".join(sent), sent[0]
    figures = [f for w in wishes for f in (w, getattr(w, "held", None)) if isinstance(f, Figure) and not f.text]
    for figure in figures:
        figure.why, figure.proof, figure.proof_file = figure.why or given.why, figure.proof or given.proof, figure.proof_file if figure.proof else given.file
    if not figures:
        work.ground = (given.why, "")
    if any(isinstance(w, Unclear) for w in wishes) and prepared.session.get("pending_plan") and all(isinstance(w, Unclear) for w in wishes):
        return False   # an answer to a question another part of the program asked

    stream.publish("tool_start", {"step": 1, "tool": "correct_workpaper", "arguments": {"file": record["filename"], "words": prompt.strip()[:300]}})
    if any(isinstance(w, Undo) for w in wishes):
        return _undo(service, prepared, prompt, stream, record, state, work.by, given.why)
    try:
        result = work.carry_out(wishes)
    except revision.NotPossible as problem:
        prepared.work = completion.Work(vouched="the program", faults=[f"“{prompt.strip()[:200]}”: {problem}"])
        _finish(service, prepared, prompt, references, stream, f"Nothing was changed: {record['filename']} is as it was.", "PARTIAL")
        return True
    rules = " ".join(c.rule for s in getattr(getattr(work, "plan", None), "sheets", []) for c in s.columns)      # "10 percent" stands in "Total Rent * 10%"
    lost = [w for w in lost if not (figures := re.findall(r"\d+(?:\.\d+)?", w)) or not all(re.search(rf"(?<![\d.]){re.escape(x)}(?![\d.])", rules) for x in figures)]
    result.open += [f"“{words}”: I did not understand this part" for words in lost]
    if result.changed:
        _made_ready(draft, work, result)
    ran = result.again or any(k in ("figure correction", "missing procedure", "new limit", "change of the table") for k in result.kinds)
    stream.publish("tool_result", {"step": 1, "ok": True, "tool": "correct_workpaper", "preview": {"kind": result.kinds, "changes_logged": len(work.lines), "checks_that_changed": result.again}})
    files_out: list[dict[str, Any]] = []
    prepared.made_again = bool(getattr(work, "remade", ran))
    if result.changed:
        if waiting:                                      # closed for good: taking the change back does not ask for its grounds again
            completion.answered(prepared.session, record["id"], *(x for x in waiting.get("open") or [] if x not in result.open))
        completion.changed(prepared.session)
        if waiting and answer and not result.open:
            completion.answered(prepared.session, record["id"], answer)
        told = [list(dict.fromkeys(str(line[n]) for line in work.lines if line[n] and line[n] != grounds.NO_REASON)) for n in (3, 4, 5)]
        changed = service.platform.artifacts.revise(prepared.engagement_id, record["id"], lambda target: shutil.copyfile(draft, target), by=str(prepared.user["id"]),
                                                    request="; ".join(told[0]), reason="; ".join(told[1]), evidence="; ".join(told[2]))
        files_out = data_tools.publish_artifacts(service, prepared, stream, [changed])
        remember(prepared, files_out[0], work.state)
        result.said.append(f"This is the same workbook, {record['filename']}, changed in place. Each change is on its sheet “Revision log”; say “undo” to take the last one back.")
    prepared.work = completion.Work(vouched="carried out by the program and read back from the saved workbook", faults=list(dict.fromkeys(result.open)))
    names = {r["filename"] for r in prepared.inventory if r["id"] in set(work.state["evidence"])}
    references = service._as_read(references, {n: "" for n in names}, []) if ran else references
    text = "\n\n".join(x for x in (*result.said, getattr(work, "reply", "")) if x)
    if result.question is not None:
        question = result.question
        before = (waiting or {}).get("first") or asked.question if asked is not None and asked.lacks == question.lacks == "term" else ""      # asked on about the same account: the first question is still the open one
        prepared.session["pending_correction"] = {"artifact": record["id"], "wish": corrections.to_data(question), "rest": [corrections.to_data(w) for w in result.rest], "open": list(result.open), **({"first": before} if before else {})}
        unproven = question.lacks == "grounds"           # the old figure stands, so the work is done in part; what is left is listed with the status
        left = [] if unproven else [f"- {line[:1].upper()}{line[1:]}" for line in prepared.work.faults]
        text = "\n\n".join(x for x in (text, "**Not done:**\n" + "\n".join(left) if left else "", question.question) if x)
        _finish(service, prepared, prompt, references, stream, text, "PARTIAL" if unproven else "NEEDS_INPUT",
                {"clarification": {"question": question.question, "options": question.options, "field": "correction"}, **({"artifacts": files_out} if files_out else {})})
        return True
    if waiting and waiting["wish"].get("lacks") == "ends" and result.changed and (then := cash_class.question(work.tables)) is not None:      # with the balance sheet date known, one account is still open
        prepared.session["pending_correction"] = {"artifact": record["id"], "wish": corrections.to_data(then), "rest": []}
    _finish(service, prepared, prompt, references, stream, text, "COMPLETED", {"artifacts": files_out} if files_out else None)
    return True


def _made_ready(draft: Path, work: Any, result: Any) -> None:
    """The results stored beside the formulas, so that a phone shows them, and the totals of a planned workbook looked up in the files."""
    from audit_agent.genesis import checker, xlformula
    try:
        xlformula.with_results(draft)
        if hasattr(work, "evidence"):
            result.open += checker.against_files(draft, checker.Sources(work.evidence)).wrong
    except Exception:                                    # the change itself is made and was read back
        logging.getLogger(__name__).warning("The changed workbook could not be looked at once more", exc_info=True)
        result.open.append("the last look at the changed workbook: it could not be made, so please look over the totals")


def _undo(service: Any, prepared: Any, prompt: str, stream: Any, record: dict[str, Any], state: dict[str, Any], by: str, why: str) -> bool:
    earlier = service.platform.artifacts.previous(prepared.engagement_id, record["id"])
    if earlier is None or not state.get("before"):
        stream.publish("tool_result", {"step": 1, "ok": True, "tool": "correct_workpaper", "preview": {"kind": ["undo"], "changes_logged": 0}})
        prepared.work = completion.Work(vouched="the program", faults=[f"undoing: {record['filename']} has not been changed since it was made, so there is nothing to take back"])
        _finish(service, prepared, prompt, [], stream, "", "COMPLETED")
        return True
    told: list[Any] = []
    changed = service.platform.artifacts.revise(prepared.engagement_id, record["id"], lambda target: told.append(revision.undo(target, earlier, state, prompt.strip(), by=by, why=why)),
                                                by=str(prepared.user["id"]), request=prompt.strip(), reason=why)
    back, undone = told[0]
    stream.publish("tool_result", {"step": 1, "ok": True, "tool": "correct_workpaper", "preview": {"kind": ["undo"], "changes_logged": 1}})
    files_out = data_tools.publish_artifacts(service, prepared, stream, [changed])
    remember(prepared, files_out[0], back)
    completion.undone(prepared.session)
    prepared.work = completion.Work(vouched="the program put the version before the last change back")
    _finish(service, prepared, prompt, [], stream, f"**Undone:** “{undone}”. {record['filename']} is as it was before that change, and the sheet “Revision log” still lists both. Say “undo” again to bring the change back.",
            "COMPLETED", {"artifacts": files_out})
    return True
