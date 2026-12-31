"""Data analysis and file delivery inside the central chat turn.

The orchestrator calls these from ``EngagementAssistantService._dispatch_turn``.
They reuse the platform's evidence, dataset and artifact services; nothing here
is a separate workflow, and every file is delivered as an artifact.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from audit_agent.data import planner, quality
from audit_agent.platform.datasets import TABULAR
from audit_agent.tools import workbook  # noqa: F401  (csv writer is used through DataService.export)

MD_ROWS = 10
FILE_STEP = 90


# Pieces of audit work (workpapers.asked) that an analysis of this kind answers.
_INTENT_COVERS = {"unmatched": ("unmatched",)}


def tabular_selection(prepared: Any) -> bool:
    chosen = set(prepared.turn_evidence_ids)
    rows = [r for r in prepared.inventory if r["id"] in chosen and r.get("file")]
    return bool(rows) and all(Path(str(r["file"])).suffix.lower() in TABULAR for r in rows)


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")[:60]


def markdown_table(columns: list[str], rows: list[list[Any]], limit: int = MD_ROWS) -> str:
    if not columns or not rows:
        return ""
    lines = ["| " + " | ".join(_cell(c) for c in columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows[:limit]]
    if len(rows) > limit:
        lines.append(f"\n_Showing {limit} of {len(rows)} rows; the full result is in the attached file or can be opened from this answer._")
    return "\n".join(lines)


def publish_artifacts(service: Any, prepared: Any, stream: Any, records: list[dict[str, Any]], step: int = FILE_STEP) -> list[dict[str, Any]]:
    """Report each file in the event stream (a tool result the interface already renders) and return public metadata."""
    public = [service.platform.artifacts.public(r) for r in records]
    for number, item in enumerate(public):
        stream.publish("tool_start", {"step": step + number, "tool": "create_file",
                                      "arguments": {"filename": item["filename"], "file_type": item["file_type"]}})
        if item["status"] == "READY":
            stream.publish("tool_result", {"step": step + number, "ok": True, "tool": "create_file", "data": {
                "filename": item["filename"], "download_url": item["download_url"], "artifact_id": item["artifact_id"],
                "file_type": item["file_type"], "size_bytes": item["size_bytes"], "artifacts": [item]}})
        else:
            stream.publish("tool_result", {"step": step + number, "ok": False, "tool": "create_file",
                                           "error": f"{item['filename']}: {item['error'] or 'the file could not be generated'}"})
    return public


def _with_progress(stream: Any, filename: str, writer: Callable[[Path], Any], every: float = 4.0) -> Callable[[Path], Any]:
    """Run a file writer while telling the client it is still working.

    A large workpaper can take a minute or more. Without a message in that time the browser, a proxy or the user
    may give up on the stream and the file is never seen, so a status event goes out every few seconds.
    """
    def run(target: Path) -> None:
        outcome: dict[str, BaseException] = {}

        def work() -> None:
            try:
                writer(target)
            except BaseException as exc:  # re-raised below so the artifact records the failure
                outcome["error"] = exc
        started = time.monotonic()
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        stream.publish("status", {"phase": "file", "message": f"Writing {filename}…"})
        while True:
            thread.join(every)
            if not thread.is_alive():
                break
            stream.publish("status", {"phase": "file", "message": f"Still writing {filename} ({int(time.monotonic() - started)} s). "
                                                                   "Large workpapers take a while."})
        if "error" in outcome:
            raise outcome["error"]
    return run


def _dressed(prepared: Any, writer: Callable[[Path], Any]) -> Callable[[Path], Any]:
    """The workbook of any engine with the colours, borders and formats the user asked for, read back from the finished file."""
    def run(target: Path) -> None:
        from audit_agent.workpapers import looks
        writer(target)
        done, not_done = looks.dress(target, prepared.looks)
        prepared.looked[0].extend(x for x in done if x not in prepared.looked[0])
        prepared.looked[1].extend(x for x in not_done if x not in prepared.looked[1])
    return run


def _with_results(writer: Callable[[Path], Any]) -> Callable[[Path], Any]:
    """The finished workbook with the results of its formulas, so that a phone or a preview shows the totals."""
    def run(target: Path) -> None:
        from audit_agent.genesis import xlformula
        writer(target)
        try:
            xlformula.with_results(target)
        except Exception:                                # the workbook is complete without them; Excel works them out
            logging.getLogger(__name__).warning("The results of the formulas could not be stored", exc_info=True)
    return run


def _held_against_files(prepared: Any, writer: Callable[[Path], Any]) -> Callable[[Path], Any]:
    """The finished workbook of any engine, with its totals looked up in the attached files (``genesis/checker.py``)."""
    def run(target: Path) -> None:
        from audit_agent.genesis import checker
        writer(target)
        try:
            sources = prepared.sources()
            if sources:
                prepared.proofs.append(checker.against_files(target, sources))
        except Exception:                                # the workbook is finished; a check that breaks down is reported, not passed over
            logging.getLogger(__name__).exception("The workbook could not be held against the files")
            prepared.proofs.append(checker.Proof(target.name, wrong=["the totals of the workbook could not be held against your files, so please compare them yourself"]))
    return run


def make_artifact(service: Any, prepared: Any, stream: Any, *, filename: str, file_type: str, writer: Callable[[Path], Any],
                  kind: str, description: str, dataset_ids: list[str] | None = None, operation_id: str | None = None,
                  generator: str = "") -> dict[str, Any]:
    if file_type == "xlsx" and getattr(prepared, "looks", None):
        writer = _dressed(prepared, writer)
    if file_type == "xlsx":
        writer = _with_results(writer)
    if file_type == "xlsx" and prepared.turn_evidence_ids:
        writer = _held_against_files(prepared, writer)
    return service.platform.artifacts.create(
        engagement_id=prepared.engagement_id, org_id=prepared.user.get("org_id"), user_id=prepared.user["id"], filename=filename,
        file_type=file_type, generator=_with_progress(stream, filename, writer), kind=kind, description=description, session_id=prepared.session_id,
        turn_id=getattr(stream, "turn_id", None), evidence_ids=list(prepared.turn_evidence_ids), dataset_ids=dataset_ids or [],
        operation_id=operation_id, generator_name=generator)


# --------------------------------------------------------------------- the turn

def run_data_request(service: Any, prepared: Any, plan: Any, references: list[dict[str, Any]], stream: Any, outputs: list[str] | None,
                     hints: dict[str, Any] | None = None, user_text: str | None = None, preloaded: list[dict[str, Any]] | None = None) -> None:
    data = service.platform.datasets
    prompt = plan.prompt
    started = time.monotonic()
    stream.publish("status", {"message": "Reading the table you pasted…" if preloaded else "Loading the attached tables…"})
    stream.publish("tool_start", {"step": 1, "tool": "load_datasets", "arguments": {"evidence_ids": list(prepared.turn_evidence_ids), **({"origin": "pasted_table"} if preloaded else {})}})
    try:
        loaded = {"datasets": preloaded, "skipped": []} if preloaded else data.for_evidence(prepared.engagement_id, prepared.user, list(prepared.turn_evidence_ids))
    except Exception as exc:
        stream.publish("tool_result", {"step": 1, "ok": False, "tool": "load_datasets", "error": f"Could not load the data ({type(exc).__name__})."})
        service._fail_assistant_turn(prepared, "dataset_load_failed", "The attached file could not be read as a table.", stream)
        return
    datasets = loaded["datasets"]
    stream.publish("tool_result", {"step": 1, "ok": bool(datasets), "tool": "load_datasets", **({"data": {
        "datasets": [data.public(d) for d in datasets], "skipped": loaded["skipped"]}} if datasets else
        {"error": "No attached file could be read as a table: " + "; ".join(f"{s['filename']} ({s['reason']})" for s in loaded["skipped"])})})
    if not datasets:
        service._fail_assistant_turn(prepared, "no_tables", "None of the attached files could be read as a table.", stream)
        return
    prepared.agent.messages.append({"role": "user", "content": (user_text or prompt).strip()})
    intent = planner.detect_intent(prompt)
    follow_up = prepared.session.get("last_result") or {}
    artifacts: list[dict[str, Any]] = []
    extra: dict[str, Any] = {}
    status, content = "COMPLETED", ""
    outcome: dict[str, Any] | None = None
    proposal_id = prepared.session.get("last_proposal_id")
    if proposal_id and re.search(r"\b(?:apply|go\s+ahead|do\s+it|proceed|yes)\b[^.?!]{0,40}\b(?:clean\w*|safe|steps?|changes|fixes|these|those|them|it)\b",
                                 prompt.casefold()):
        applied = _apply_safe(service, prepared, stream, proposal_id)
        if applied is None:
            return
        cleaned, content = applied
        extra["cleaning"] = {"dataset": cleaned["public"], "applied": cleaned["applied"]}
        prepared.session["last_result"] = {"dataset_id": cleaned["dataset_id"], "operation_id": cleaned["operation_id"]}
        prepared.session.pop("last_proposal_id", None)
        if outputs:
            records_ds = [data.dataset(prepared.engagement_id, cleaned["dataset_id"])]
            artifacts = _deliver_files(service, prepared, stream, records_ds, None, outputs, {}, "export the cleaned data")
            extra["artifacts"] = artifacts
            content += "\n\n**Files:** " + "; ".join(a["filename"] for a in artifacts if a["status"] == "READY")
        prepared.work.vouched = "carried out by the data engine"
        service._finish_assistant_turn(prepared, content, "COMPLETED", references, stream, extra=extra)
        return
    if intent:
        stream.publish("status", {"message": "Analysing the data…"})
        stream.publish("tool_start", {"step": 2, "tool": "analyze_dataset", "arguments": {"prompt": prompt.strip()[:300], "intent": intent}})
        outcome = data.analyze(prepared.engagement_id, prepared.user, prompt, datasets, hints=hints)
        if outcome["status"] == "needs_clarification":
            stream.publish("tool_result", {"step": 2, "ok": True, "tool": "analyze_dataset", "data": {"status": "needs_clarification", "question": outcome["question"], "options": outcome["options"]}})
            options = ("\n\n" + "\n".join(f"- {o}" for o in outcome["options"])) if outcome["options"] else ""
            service._remember_pending(prepared, {"kind": "analysis", "prompt": prompt, "field": outcome.get("field"),
                                                 "question": outcome["question"], "options": outcome["options"],
                                                 "hints": hints or {}, "evidence_ids": list(prepared.turn_evidence_ids),
                                                 "dataset_ids": [d["id"] for d in datasets if d.get("kind") == "pasted"]})
            service._finish_assistant_turn(prepared, outcome["question"] + options, "NEEDS_INPUT", references, stream,
                                           extra={"clarification": {"question": outcome["question"], "options": outcome["options"], "field": outcome.get("field")}})
            return
        if outcome["status"] == "failed":
            stream.publish("tool_result", {"step": 2, "ok": False, "tool": "analyze_dataset", "error": outcome["error"]})
            service._fail_assistant_turn(prepared, "analysis_failed", outcome["error"], stream)
            return
        result = outcome["result"]
        compact = dict(result)
        if isinstance(result.get("rows"), list):
            compact["rows"] = result["rows"][:20]
        lead_evidence = next((s["evidence_id"] for s in outcome.get("sources") or [] if s.get("evidence_id")), None)
        stream.publish("tool_result", {"step": 2, "ok": True, "tool": "analyze_dataset", "data": {
            "plan": outcome["plan"], "result": compact, "checks": outcome["checks"], "evidence_id": lead_evidence,
            "dataset_id": outcome.get("derived_dataset_id"), "duration_ms": int((time.monotonic() - started) * 1000)}})
        content = outcome["text"]
        if result.get("kind") == "table":
            content += "\n\n" + markdown_table(result["columns"], result["rows"])
        if outcome["assumptions"]:
            content += "\n\n**Assumptions:** " + " ".join(outcome["assumptions"])
        if outcome["limitations"]:
            content += "\n\n**Limitations:** " + " ".join(outcome["limitations"])
        failed = [c for c in outcome["checks"] if not c["passed"]]
        if not failed and intent in _INTENT_COVERS:
            prepared.work.did(_INTENT_COVERS[intent], "worked out from the rows")
        if failed:
            content += "\n\n**A result check failed:** " + "; ".join(c["check"] for c in failed) + ". Please review before relying on this."
            status = "COMPLETED_WITH_WARNINGS"
        sources = outcome.get("sources") or []
        if sources:
            content += "\n\n**Source:** " + "; ".join(f"{s.get('name')}" + (f" - columns {', '.join(s['columns'])}" if s.get("columns") else "") for s in sources)
        extra["analysis"] = {"plan": outcome["plan"], "result": compact, "checks": outcome["checks"], "sources": sources,
                             "assumptions": outcome["assumptions"], "limitations": outcome["limitations"],
                             "operation_id": outcome["operation_id"], "dataset_id": outcome.get("derived_dataset_id"),
                             "evidence_id": lead_evidence}
        prepared.session["last_result"] = {"dataset_id": outcome.get("derived_dataset_id"), "operation_id": outcome["operation_id"],
                                           "source_dataset_ids": [d["id"] for d in datasets]}
        if result.get("kind") == "cleaning_proposal":
            prepared.session["last_proposal_id"] = result["proposal_id"]
    prepared.session.pop("pending_plan", None)
    if outputs:
        if outcome is None:
            content = (content + "\n\n" if content else "") + ("I made a **data workpaper** for each file (column profile, data quality, proposed cleaning "
                       "if you asked, and the original data). It is not a reconciliation; to reconcile a bank book against a statement, "
                       "say so and I will produce the reconciliation workpaper instead.")
        artifacts = _deliver_files(service, prepared, stream, datasets, outcome, outputs, follow_up, prompt)
        extra["artifacts"] = artifacts
        ready = [a for a in artifacts if a["status"] == "READY"]
        if ready:
            content = (content + "\n\n" if content else "") + "**Files:** " + "; ".join(f"{a['filename']}" for a in ready) + " (attached below)."
        failed_files = [a for a in artifacts if a["status"] != "READY"]
        if failed_files:
            status = "COMPLETED_WITH_WARNINGS" if ready else "FAILED_OUTPUT"
            content += "\n\n**File not created:** " + "; ".join(f"{a['filename']}: {a['error']}" for a in failed_files)
    if not content:
        content = "Nothing to report."
    if any(d.get("kind") == "pasted" for d in datasets):
        content += "\n\n_Based on the table you pasted in this chat; it is not uploaded evidence and has no source file behind it._"
        extra["input_origin"] = [{"origin": "pasted_table", "dataset_id": d["id"], "source": d["name"], "rows": d["row_count"]} for d in datasets if d.get("kind") == "pasted"]
    prepared.work.vouched = "worked out from the rows and checked by the data engine"
    prepared.work.days_held = any(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(f.get("value"))) for f in ((outcome or {}).get("plan") or {}).get("filters") or [])
    service._finish_assistant_turn(prepared, content, status, references, stream, extra=extra)


def _apply_safe(service: Any, prepared: Any, stream: Any, proposal_id: str) -> tuple[dict[str, Any], str] | None:
    data = service.platform.datasets
    stream.publish("tool_start", {"step": 2, "tool": "apply_cleaning", "arguments": {"proposal_id": proposal_id, "scope": "steps that need no decision"}})
    try:
        done = data.apply_safe_cleaning(prepared.engagement_id, prepared.user, proposal_id)
    except Exception as exc:
        stream.publish("tool_result", {"step": 2, "ok": False, "tool": "apply_cleaning", "error": str(exc)[:300]})
        service._fail_assistant_turn(prepared, "cleaning_failed", str(exc)[:300], stream)
        return None
    if not done["dataset"]:
        stream.publish("tool_result", {"step": 2, "ok": True, "tool": "apply_cleaning", "data": {"note": done["note"]}})
        return {"public": None, "applied": [], "dataset_id": done["original_dataset_id"], "operation_id": None}, done["note"] or "Nothing needed changing."
    stream.publish("tool_result", {"step": 2, "ok": True, "tool": "apply_cleaning", "data": {
        "dataset": done["dataset"], "summary": done["summary"], "original_dataset_id": done["original_dataset_id"]}})
    steps = "; ".join(f"{s['op']} ({s.get('cells_changed', 0)} cells changed, {s['rows_in']}→{s['rows_out']} rows)" for s in done["summary"]["steps"])
    content = (f"Applied the steps that need no decision and saved the result as a **new dataset** ({done['dataset']['rows']:,} rows): {steps}. "
               "**Your original file and dataset are unchanged.** Duplicates, missing values, ambiguous dates and similar items "
               "still need your explicit choice; nothing was done to them.")
    return {"public": done["dataset"], "applied": done["applied"], "dataset_id": done["dataset"]["dataset_id"],
            "operation_id": done["operation_id"]}, content


def _deliver_files(service: Any, prepared: Any, stream: Any, datasets: list[dict[str, Any]], outcome: dict[str, Any] | None,
                   outputs: list[str], follow_up: dict[str, Any], prompt: str) -> list[dict[str, Any]]:
    """Every requested file for a data result, or for the attached tables when no question was asked."""
    from audit_agent.output import build, deliver

    data = service.platform.datasets
    engagement_id = prepared.engagement_id
    stream_rows = lambda dataset_id: (v for _, v in data.store.iter_rows(dataset_id))  # noqa: E731
    made: list[dict[str, Any]] = []
    step = FILE_STEP
    from audit_agent.output import deliver as _deliver
    specs = _deliver.specs_from(outputs)
    if outcome and outcome["status"] == "completed":
        report_specs = list(specs)
        target_id = outcome.get("derived_dataset_id")
        if target_id and any(sp["format"] == "csv" for sp in specs):  # a table result as CSV is the whole table, straight from the dataset
            report_specs = [sp for sp in specs if sp["format"] != "csv"]
            made += publish_artifacts(service, prepared, stream, [make_artifact(
                service, prepared, stream, filename="analysis_result.csv", file_type="csv", kind="export", description="Analysis result",
                dataset_ids=[target_id], operation_id=outcome["operation_id"], generator="workbook.write_csv",
                writer=lambda p: data.export(engagement_id, target_id, p, "csv"))], step=step)
            step += 5
        if report_specs:
            report = build.outcome_report(service, prepared, prompt, outcome, datasets)
            made += deliver.deliver(service, prepared, stream, report, report_specs, base="analysis", step=step,
                                    dataset_ids=[s["dataset_id"] for s in outcome.get("sources", []) if s.get("dataset_id")],
                                    operation_id=outcome["operation_id"], stream_rows=stream_rows)
        return made
    # No new question: export what was asked about (the last result, else each attached dataset).
    chosen = datasets
    if follow_up.get("dataset_id") and re.search(r"\b(?:this|that|the|above|previous|last)\b[^.?!]{0,15}\b(?:result|table|analysis|output|answer|breakdown|summary|findings?)\b", prompt.casefold()):
        try:
            chosen = [data.dataset(engagement_id, follow_up["dataset_id"])]
        except LookupError:
            chosen = datasets
    if not chosen:
        return [_failed(service, prepared, stream, "output.xlsx", "xlsx", "There is no data to put in a file yet.")]
    for dataset in chosen[:5]:
        stem = re.sub(r"[^A-Za-z0-9]+", "_", dataset["name"]).strip("_")[:50] or "dataset"
        if any(sp["format"] == "csv" for sp in specs):
            made += publish_artifacts(service, prepared, stream, [make_artifact(
                service, prepared, stream, filename=f"{stem}.csv", file_type="csv", kind="export", description=f"{dataset['name']} as CSV",
                dataset_ids=[dataset["id"]], generator="workbook.write_csv", writer=lambda p, d=dataset: data.export(engagement_id, d["id"], p, "csv"))], step=step)
            step += 5
        formats = [sp for sp in specs if sp["format"] != "csv"]
        if formats:
            profile = data.profile(dataset)
            issues = quality.detect(data.store, dataset, profile)
            proposal = quality.propose(data.store, dataset, profile, issues) if re.search(r"clean|tidy|standardi", prompt.casefold()) else None
            report = build.dataset_report(service, prepared, prompt, dataset, profile, issues, proposal)
            made += deliver.deliver(service, prepared, stream, report, formats, base=stem, step=step, dataset_ids=[dataset["id"]],
                                    stream_rows=stream_rows)
            step += 5
    return made



def _failed(service: Any, prepared: Any, stream: Any, filename: str, file_type: str, reason: str) -> dict[str, Any]:
    def refuse(_: Path) -> None:
        raise ValueError(reason)
    record = make_artifact(service, prepared, stream, filename=filename, file_type=file_type, writer=refuse, kind="output", description=reason)
    record["error"] = reason
    return publish_artifacts(service, prepared, stream, [record])[0]
