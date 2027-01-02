"""A message about attached files, carried out from a plan.

The local model turns the message into a plan (genesis/planner.py). The ready-made procedures the plan names run as they always
did, each on its own plain request; what no procedure does is made as the sheets the plan describes. The answers become one reply,
and it is called completed only when every part of the plan was carried out and holds.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from audit_agent.agent import completion, orchestrator, task_router
from audit_agent.genesis import amend, cash_class, checker, intent, paper, planner, removal, runner, sandbox, when
from audit_agent.genesis.gateway import Call, Gateway, GatewayError
from audit_agent.workpapers import asked, corrections

IN_WORDS = {"explain", "read_documents"}   # answered in words; no workbook is made
_COMPANY = re.compile(r"\b(?:ltd|limited|llp|pvt|private|inc|co|company|traders|enterprises|industries|trust|society|sons|bros|corporation)\b\.?", re.I)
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


def sources(prepared: Any) -> checker.Sources | None:
    """Where every figure of the attached files stands. None when there is nothing to hold a workbook against."""
    rows = _attached(prepared)
    if not rows or sum((Path(prepared.workspace) / r["file"]).stat().st_size for r in rows) > checker.MOST_BYTES:
        return None
    if prepared.evidence is None:
        from audit_agent.genesis.evidence import Evidence
        folder = _folder(prepared.service, prepared)
        try:
            prepared.evidence = Evidence(folder, quick=True)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    return checker.Sources(prepared.evidence)


_BY_ENTRY = ("paid_twice", "cash_limit", "gst")          # checks of single entries: "in March" means the entries of March


def days_left_out(prepared: Any) -> list[str]:
    """The days a message limits the work to ("after 31 March") and the rows it wants left out ("except Kiran") when the engine that answered looked at
    every row of the files and says nothing about them."""
    work = prepared.work
    if work.days_held or work.exempt or not work.request or completion.wants_to_know(work.request) or not _attached(prepared):
        return []
    if all(Path(str(r["file"])).suffix.lower() in prepared.service.PROSE_EXTENSIONS for r in _attached(prepared)) or sources(prepared) is None:
        return []
    frames = list(prepared.evidence.frames.values())
    heard = intent.hear(when.plain(work.request), Gateway(), str(prepared.engagement_id)) if os.environ.get("GENESIS_PLANNER", "1") != "0" else None
    ends = planner.counted_to(prepared.evidence, work.request)[0]
    out = [*when.outside(frames, work.request, ends, periods=True), *removal.outside(frames, work.request, ends)]
    if heard is None:                                      # nobody could read whether rows are to be left out: a name or a figure the check does not explain is said
        rest = work.request
        for topic in asked.parts(rest):
            rest = topic.pattern.sub(lambda m: " " * len(m.group()), rest)
        if words := removal.names_rows(rest, frames):
            out.append(f"“{words}”: every row was looked at. Whether your message wants these rows left out, or only these, needs the local model, and it could not be asked")
    return out


def _folder(service: Any, prepared: Any, rows: list[dict[str, Any]] | None = None) -> Path:
    """The files of the turn (or ``rows``) under the names the user gave them."""
    folder = Path(tempfile.mkdtemp(prefix="planned-")).resolve()
    for row in [r for r in _attached(prepared) if not r.get("unopened")] if rows is None else rows:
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
    request, about = prompt.strip(), (asked_before or {}).get("asked") or {}
    folder = _folder(service, prepared)

    def log(message: str) -> None:
        stream.publish("status", {"phase": "plan", "message": message})
    try:
        log("Reading your files…")
        evidence = prepared.evidence = Evidence(folder, quick=True)
        if asked_before:
            request = _with_the_answer(asked_before["request"], about, prompt.strip(), str(prepared.engagement_id))
        plan, shown = planner.make(request, evidence, gateway=Gateway(), engagement_id=str(prepared.engagement_id), before=str(prepared.session.get("last_request") or ""), log=log,
                                   may_ask=not asked_before or bool(about) and not about["options"])      # which rows, and then whether they are to go: two things, each asked once
    except (GatewayError, OSError, ValueError) as problem:
        logging.getLogger(__name__).warning("No plan could be made: %s", problem)
        shutil.rmtree(folder, ignore_errors=True)
        return False
    try:
        return _carry_out(service, prepared, prompt, request, references, stream, plan, shown, evidence, bool(asked_before) and not plan.asked)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _with_the_answer(request: str, about: dict[str, Any], said: str, engagement_id: str) -> str:
    """The request a question was about, with the answer to it."""
    if about.get("options"):                               # are these rows to go, or are only they wanted?
        text, gateway = when.plain(request), Gateway()
        if intent.hear(text, gateway, engagement_id) is not None and removal.answer(text, about["words"], said, gateway, engagement_id):
            return request
    elif about and about["words"] in request and len(said.split()) < 12:
        return request.replace(about["words"], said.rstrip(" ."), 1)      # "remove them" and "the cash ones"
    return f"{request}. {said}"


_TAKEN_AS = ("Your message did not say which check or table you want, so I made every check that fits what is attached. "
             "For one thing only, name it with the sheet, for example: the bank reconciliation of the sheet “Summary”.")
_LINE = """Someone gave an assistant files and a request. Instead of doing the work the assistant wrote a line back. Say what that line wants from the person.
"wants": "file" when it asks for a file, document or data to be given; "answer" when it asks for a decision or a fact: which one, what date, what rate, what to make.
"named": every document the line asks for by what it is, with the file that holds it. "not given" when no file in the list is that document: a file of another kind does not count.
Words that fit any file name none, also with what it is wanted for (the file, the data, the document to be checked): then the list stays empty.
Names of files are often short: "FA" is fixed assets, "SO" sales orders."""
_LINES: list[tuple[str, str, str, str, list[tuple[str, str]]]] = [
    ("File 1: bus_log_july.xlsx (Trips)", "look at this and do the needful", "Kindly share the file so I can begin.", "file", []),
    ("File 1: bus_log_july.xlsx (Trips)", "compare the trips with the fuel bills", "Please upload the fuel bills.", "file", [("fuel bills", "not given")]),
    ("File 1: bus_log_july.xlsx (Trips)\nFile 2: fuel_bills.pdf", "compare both", "I need the trip log and the fuel bills.", "file", [("trip log", "File 1"), ("fuel bills", "File 2")]),
    ("File 1: bus_log_july.xlsx (Trips)", "check this report for me", "Could you share the report to be checked?", "file", []),
    ("File 1: SO_july.xlsx (SO)", "see if all is fine", "Please send the sales orders.", "file", [("sales orders", "File 1")]),
    ("File 1: bus_log_july.xlsx (Trips)", "check the permits", "Please attach the permits.", "file", [("permits", "not given")]),
    ("File 1: bus_log_july.xlsx (Trips)", "make the summary", "Should the summary be by driver or by route?", "answer", []),
    ("File 1: bus_log_july.xlsx (Trips)", "iska analysis karo", "Document bhej dijiye.", "file", []),
    ("File 1: bus_log_july.xlsx (Trips)", "driver ki salary check karo", "Salary sheet bhejiye.", "file", [("salary sheet", "not given")]),
    ("File 1: bus_log_july.xlsx (Trips)", "compare with June", "Please share the log for June.", "file", [("log for June", "not given")]),
    ("File 1: bus_log_july.xlsx (Trips)", "late trips ki list", "After how many minutes does a trip count as late?", "answer", [])]


def _asks_for_what_is_here(line: str, request: str, prepared: Any, evidence: Any) -> bool:
    """Whether the model only asks for a file that is attached and was read. The local model reads the line; where it cannot, the line stands as it is."""
    if not evidence.frames and not evidence.inputs.sheets:
        return False
    sheets: dict[str, list[str]] = {}
    for source, sheet in evidence.inputs.sheets:
        sheets.setdefault(source, []).append(sheet)
    given = [str(r["filename"]) for r in _attached(prepared)][:12]
    files = "\n".join(f"File {n}: {name[:120]} ({', '.join(sheets.get(name, [])[:8])[:200]})".replace(" ()", "") for n, name in enumerate(given, 1))
    turns = [{"role": "system", "content": _LINE}]
    for held, asked_for, said, wants, named in _LINES:
        turns += [{"role": "user", "content": f"{held}\nRequest: {asked_for}\nLine: {said}"},
                  {"role": "assistant", "content": json.dumps({"wants": wants, "named": [{"what": what, "where": where} for what, where in named]})}]
    turns.append({"role": "user", "content": f"{files}\nRequest: {request[:600]}\nLine: {line[:300]}"})
    one = {"type": "object", "properties": {"what": {"type": "string", "maxLength": 80}, "where": {"type": "string", "enum": [*(f"File {n}" for n in range(1, len(given) + 1)), "not given"]}}, "required": ["what", "where"]}
    form = {"type": "object", "properties": {"wants": {"type": "string", "enum": ["file", "answer"]}, "named": {"type": "array", "items": one, "maxItems": 6}}, "required": ["wants", "named"]}
    try:                                                   # without the engagement's name no outside provider may take it: names of files stay here
        reply = Gateway().ask(Call("checking", turns, timeout=60, schema=form, options={"temperature": 0, "num_predict": 250, "num_ctx": 8192}))
    except GatewayError:
        return False
    data = reply.data or {}
    return data.get("wants") == "file" and all(x.get("where") != "not given" for x in data.get("named") or [])


def _carry_out(service: Any, prepared: Any, prompt: str, request: str, references: list[dict[str, Any]], stream: Any, plan: planner.Plan, shown: list[Any], evidence: Any, answered: bool) -> bool:
    if plan.procedures and set(plan.procedures) <= IN_WORDS and not plan.sheets:
        _in_words(service, prepared, request, references, stream, plan.procedures[0])
        return True
    stream.publish("tool_start", {"step": 1, "tool": "plan_request", "arguments": {"files": [r["filename"] for r in _attached(prepared)]}})
    if not plan.procedures and not plan.sheets:
        stream.publish("tool_result", {"step": 1, "ok": True, "tool": "plan_request", "preview": {"question": plan.question}})
        if not plan.asked and plan.question.strip() and _asks_for_what_is_here(plan.question, request, prepared, evidence):
            ask = task_router.full_review("Check everything")      # there is nothing to wait for: the work starts on what is attached
            if ask is not None:
                ask.own = request
                if service._run_full_review(prepared, prompt, ask, references, stream, taken_as=_TAKEN_AS):
                    return True
        if answered:       # one question is enough; the other engines try the request as it stands
            return False
        plan.question = plan.question.strip() or "I could not tell what to do with that. What should I make or change, and in which of your files or workbooks?"
        prepared.session["pending_request"] = {"request": request, "question": plan.question, **({"asked": plan.asked} if plan.asked else {})}
        prepared.agent.messages.append({"role": "user", "content": prompt.strip()})
        prepared.work.exempt = True
        service._finish_assistant_turn(prepared, plan.question, "NEEDS_INPUT", references, stream, extra={"clarification": {"question": plan.question, "options": plan.asked.get("options") or [], "field": "request"}})
        return True
    stream.publish("tool_result", {"step": 1, "ok": True, "tool": "plan_request", "preview": {
        "understood": plan.wants, "checks": plan.procedures, "sheets": [{"name": s.name, "columns": [c.name for c in s.columns]} for s in plan.sheets], "looks": len(plan.looks)}})
    prepared.session["last_request"] = (plan.wants or request)[:_KEPT]
    prepared.looks, prepared.looked = list(plan.looks), ([], [])
    said = len(prepared.agent.messages)
    texts: list[str] = []
    missing: list[str] = []
    checked: list[str] = []
    files: list[dict[str, Any]] = []
    extra: dict[str, Any] = {}
    for name in plan.procedures:
        if name in IN_WORDS:
            continue
        done, left, aside = _procedure(service, prepared, name, request, plan, references, stream)
        if done is None and not aside and not plan.sheets and not texts and [p for p in plan.procedures if p not in IN_WORDS] == [name]:
            other = _table_instead(prepared, request, evidence, stream)
            if other is not None:                         # the check is made for other files; a table of its own can still answer
                plan.sheets, plan.uncovered, plan.remarks, plan.cautions = other.sheets, other.uncovered, other.remarks, other.cautions
                continue
        missing += left
        if done:
            texts.append(str(done.get("content") or "") + (f"\n\nAlso part of this check, but not possible here: {'; '.join(aside)}." if aside else ""))
            files += done.get("artifacts") or []
            references = done.get("evidence_references") or references
            extra |= {k: v for k, v in done.items() if k in ("reconciliation", "clarification")}
            if done.get("status") == "NEEDS_INPUT":
                extra["status"] = "NEEDS_INPUT"
    if plan.sheets:
        try:
            text, made, left = _sheets(service, prepared, plan, shown, evidence, request, references, stream)
        except runner.Stopped:
            prepared.agent.messages.append({"role": "user", "content": prompt.strip()})
            prepared.work.exempt = True
            service._finish_assistant_turn(prepared, "Stopped, as you asked. No file was created. Send the request again to start afresh.", "UNSUPPORTED", references, stream)
            return True
        texts.append(text)
        files += made
        missing += left
        checked = left
        used = {t for s in plan.sheets for t in s.tables or [shown[0].name]}
        missing += [f"the rest of {name}: {why}" for name in dict.fromkeys(f.source.split(" › ")[0] for f in shown if f.name in used) for why in evidence.partly.get(name, [])]
    missing += [f"{line}: this could not be carried out" for line in prepared.looked[1] if line not in prepared.looked[0]]
    if plan.charts and sum(proof.charts for proof in prepared.proofs) < len(plan.charts):
        missing += [f"“{chart.words}”: the chart is not in the workbook" for chart in plan.charts]
    if plan.looks and not files:
        missing.append("the formatting: there is no workbook to format")
    missing += [f"{line}: I do not know how to do this" for line in plan.dropped]
    missing += [f"“{words}”: {checker.why_not(plan, words)}" for words in plan.uncovered]
    missing += [f"{line}. Please look at this: the workbook may not do it" for line in plan.doubts]
    if prepared.looked[0]:
        texts.append("**Formatting done:** " + "; ".join(prepared.looked[0]) + ".")
    if plan.question:
        texts.append(f"If you meant something else, tell me: {plan.question}")
    del prepared.agent.messages[said:]                    # the parts spoke for themselves; the conversation keeps the joint reply
    prepared.agent.messages.append({"role": "user", "content": prompt.strip()})
    prepared.work = completion.Work(request=request, vouched="carried out from a plan, each part by the program")
    prepared.work.did_all("carried out from the plan")
    prepared.work.days_held = True                        # each table and each check has said what it did with them
    prepared.work.faults = list(dict.fromkeys(missing))
    prepared.work.checked = checked
    status = extra.pop("status", "COMPLETED")
    service._finish_assistant_turn(prepared, "\n\n".join(t for t in texts if t), status, references, stream, extra={**extra, "artifacts": files})
    return True


def _table_instead(prepared: Any, request: str, evidence: Any, stream: Any) -> planner.Plan | None:
    """A plan without ready-made checks, after the one that was chosen found nothing to work on in these files."""
    stream.publish("status", {"phase": "plan", "message": "The ready-made check does not fit these files, planning a table instead…"})
    try:
        plan, _ = planner.make(request, evidence, gateway=Gateway(), engagement_id=str(prepared.engagement_id), without=list(planner.PROCEDURES))
    except (GatewayError, OSError, ValueError):
        return None
    return plan if plan.sheets else None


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
        return None, [f"{what}: {held.error or 'the attached files hold nothing this check can work on'}"], [held.error] if held.error else []
    work = prepared.work
    named = set(asked.keys(" . ".join([request, plan.wants, *(a.means for a in plan.asks)])))
    aside = [key for key in work.unable if key not in named and work.performed] if name != "full_review" else []
    notes = [f"{asked.label(key)} ({work.unable.pop(key)})" for key in aside]
    work.did(aside)
    left = completion.missing(work) if held.final.get("status") != "NEEDS_INPUT" else []
    if held.final.get("status") in ("PARTIAL", "UNSUPPORTED") and not left:
        left = [str(x) for x in held.final.get("missing") or []] or [f"{what}: not finished, see below"]
    if name != "cut_off" and prepared.evidence is not None and held.final.get("status") != "NEEDS_INPUT":      # the cut-off test is about the days outside the period
        left += when.outside(prepared.evidence.frames.values(), request, planner.counted_to(prepared.evidence, request)[0], periods=name not in _BY_ENTRY)
        left += removal.outside(prepared.evidence.frames.values(), request, planner.counted_to(prepared.evidence, request)[0])
    return held.final, left, notes


def _sheets(service: Any, prepared: Any, plan: planner.Plan, shown: list[Any], evidence: Any, request: str, references: list[dict[str, Any]], stream: Any) -> tuple[str, list[dict[str, Any]], list[str]]:
    """The tables no ready-made procedure makes, each by a program the model writes: (what to say, the files, what is missing)."""

    def log(message: str) -> None:
        stream.publish("status", {"phase": "workpaper", "message": message})
    unable = sandbox.available()
    if unable:
        return "", [], [f"the table “{s.name}”: {unable}" for s in plan.sheets]
    stream.publish("tool_start", {"step": 2, "tool": "make_workpaper", "arguments": {"files": [r["filename"] for r in _attached(prepared)], "sheets": [s.name for s in plan.sheets]}})
    ends, assumed = planner.counted_to(evidence, request)
    plan.assumed_end = bool(assumed)
    client, period = _about(evidence, None if assumed else ends)
    made: list[runner.Made] = []
    with _Alive(log) as said:
        for sheet in plan.sheets:
            made.append(runner.make_sheet(plan, sheet, shown, evidence.files, ends, gateway=Gateway(), engagement_id=str(prepared.engagement_id), log=said, stopped=prepared.stop.is_set))
    if assumed and any("period_end" in one.code for one in made):
        plan.remarks.append(assumed)
    missing = [line for one in made for line in paper.open_points(one)]
    folder = Path(tempfile.mkdtemp(prefix="paper-"))
    book = paper.write(folder / "workpaper.xlsx", plan, made, client=client, period=period)
    if not book.placed:
        shutil.rmtree(folder, ignore_errors=True)
        stream.publish("tool_result", {"step": 2, "ok": False, "tool": "make_workpaper", "error": "; ".join(missing)[:500] or "no table could be made"})
        return "No workbook was made.", [], missing
    missing += paper.verify(book)
    missing += [line for one in made for line in checker.refused(one, plan, ends, shown, book.ties)]
    missing += removal.not_shown(made, request, shown, ends)
    stream.publish("tool_result", {"step": 2, "ok": True, "tool": "make_workpaper", "preview": {"sheets": [p.sheet for _, p in book.placed], "tries": sum(m.tries for m in made), "open": len(missing)}})
    title = plan.sheets[0].name if len(plan.sheets) == 1 else plan.wants or plan.sheets[0].name
    state = amend.remembered(plan, made, book, request=request, evidence=prepared.turn_evidence_ids, ends=ends, client=client, period=period)
    files = service._publish_workpaper(prepared, request, book, stream, title[:60], f"genesis.runner ({plan.model})", state)
    if files and files[0]["status"] == "READY" and (open_ := cash_class.question(made)) is not None:
        prepared.session["pending_correction"] = {"artifact": files[0]["artifact_id"], "wish": corrections.to_data(open_), "rest": []}
    if not files or files[0]["status"] != "READY":
        missing.append(f"the workbook: {files[0]['error'] if files else 'it could not be saved'}")
    return paper.reply(book), files, missing


class _Alive:
    """Says every quarter of a minute that work goes on, so that nobody takes a slow model for a dead one."""

    def __init__(self, log: Any) -> None:
        self.log, self.last, self.started, self.over = log, "Working", time.monotonic(), threading.Event()

    def __enter__(self) -> Any:
        threading.Thread(target=self._tick, daemon=True).start()
        return self._say

    def _say(self, message: str) -> None:
        self.last = message
        self.log(message)

    def _tick(self) -> None:
        while not self.over.wait(15):
            self.log(f"{self.last} ({int(time.monotonic() - self.started)} s so far; the local model is slow but private)")

    def __exit__(self, *_: Any) -> None:
        self.over.set()


def _about(evidence: Any, ends: Any) -> tuple[str, str]:
    """The client and the period for the head of the paper, as far as the files name them."""
    client = next((t for f in evidence.frames.values() for t in f.titles if _COMPANY.search(t) and len(t) < 90), "")
    return client.strip(), f"Period ended {ends:%d-%m-%Y}" if ends else ""
