"""Multi-step orchestration for the central chat (Phase C).

A request that names two or more different jobs ("compare these files, reconcile
them, explain the exceptions, then prepare a workpaper") becomes an ordered plan.
Each step calls an existing deterministic engine, reports its own status, and may
depend on earlier steps. Nothing here calculates anything: reconciliation, data
analysis, comparison and file generation are the existing engines, and the
explanation is a fixed template over their output (no model, no generated code).

Status rules: a step is ``completed`` only when its result was produced and passed
its structural checks; ``partial`` when it produced something with a stated gap;
``needs_input`` when the evidence or mapping is ambiguous; ``unsupported`` when no
engine can do it; ``failed`` when an engine errored; ``skipped`` when a step it
depends on did not complete. The turn never reports more than its steps achieved.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from audit_agent.agent import data_tools, events, task_router
from audit_agent.data import planner

MAX_STEPS = 8
_VERB = (r"compare|reconcile|explain|identify|generate|prepare|create|produce|export|analy[sz]e|show|list|summari[sz]e|find|"
         r"calculate|clean|combine|check|work\s+out|give|build|make")
_SPLIT = re.compile(
    r"\s*(?:;|\.\s+(?=[A-Za-z])|,?\s*\b(?:and\s+then|then|after\s+that|afterwards|next|finally|lastly)\b,?|"
    rf",\s*(?:and\s+)?(?=(?:{_VERB})\b)|\s+and\s+(?=(?:{_VERB})\b))\s*", re.I)
_PATTERNS = (
    ("generate", re.compile(r"\b(?:generate|prepare|create|produce|export|build|make|give|attach|save)\b[^.?!]{0,60}?"
                            r"\b(?:workpapers?|workbooks?|spreadsheets?|excel|xlsx|csv|pdf|reports?|schedules?|powerpoint|pptx|"
                            r"presentation|word|docx|files?)\b")),
    ("reconcile", re.compile(r"\breconcil\w*|\bmatch\b[^.?!]{0,60}\b(?:ledger|books?|statement|cash\s*book)\b")),
    ("compare", re.compile(r"\bcompare\b|\bdifferences?\s+between\b|\bside\s+by\s+side\b")),
    ("explain", re.compile(r"\bexplain\b|\bwhy\b|\bexceptions?\b|\bunmatched\b|\bdifferences?\b|\bvariances?\b|\bdiscrepanc\w*|"
                           r"\bidentify\b[^.?!]{0,30}\b(?:items|issues|breaks|exceptions|differences)\b|\breasons?\b")),
)
TITLES = {"compare": "Compare the files", "reconcile": "Reconcile bank book and bank statement",
          "analyze": "Analyse the data", "explain": "Explain the exceptions", "generate": "Prepare the file"}


@dataclass
class Step:
    step_id: str
    index: int
    capability: str
    title: str
    clause: str
    depends_on: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    status: str = "pending"
    summary: str = ""
    error: str = ""
    needs_input: dict[str, Any] | None = None
    artifacts: list[dict[str, Any]] = field(default_factory=list)

    def listed(self) -> dict[str, Any]:
        return {"step_id": self.step_id, "index": self.index, "capability": self.capability, "title": self.title,
                "depends_on": list(self.depends_on), "status": self.status, "clause": self.clause}

    def final(self) -> dict[str, Any]:
        return {**self.listed(), "summary": self.summary or None, "error": self.error or None,
                "needs_input": self.needs_input, "artifact_ids": [a["artifact_id"] for a in self.artifacts]}


def classify(clause: str) -> str | None:
    lowered = " ".join(clause.casefold().split())
    for capability, pattern in _PATTERNS:
        if pattern.search(lowered):
            return capability
    return "analyze" if planner.detect_intent(lowered) else None


def decompose(prompt: str) -> list[Step]:
    """Ordered steps for a compound request; an empty list means "use the single-step path"."""
    text, _ = task_router.split_prompt(prompt)
    raw = [c.strip(" ,.:-") for c in _SPLIT.split(text) if c and c.strip(" ,.:-")]
    steps: list[Step] = []
    for clause in raw:
        capability = classify(clause)
        if capability is None:
            continue
        if steps and capability == "explain" and steps[-1].capability == "explain":
            steps[-1].clause += "; " + clause  # "identify unmatched items" and "explain the differences" are one job
            continue
        if steps and capability == steps[-1].capability == "generate":
            continue
        steps.append(Step(f"s{len(steps) + 1}", len(steps) + 1, capability, TITLES[capability], clause))
    # One job plus a file is the existing single-step path; a compound plan needs two different jobs.
    jobs = [s for s in steps if s.capability != "generate"]
    if len(jobs) < 2 or len(steps) > MAX_STEPS:
        return []
    for step in steps:
        before = steps[:step.index - 1]
        if step.capability == "explain":
            step.depends_on = [s.step_id for s in before if s.capability in {"reconcile", "compare", "analyze"}][-1:]
        elif step.capability == "generate":
            step.depends_on = [s.step_id for s in before if s.capability != "generate"]
            step.params["deliverables"] = task_router.deliverables(step.clause) or [{"format": "xlsx", "style": "table", "content": None}]
            step.params["outputs"] = [spec["format"] for spec in step.params["deliverables"]]
        if step.capability == "analyze":
            step.title = "Analyse: " + re.sub(r"\s+", " ", step.clause)[:70]
    return steps


# ------------------------------------------------------------------ replies

def resolve_reply(pending: dict[str, Any], reply: str, inventory: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Turn the user's answer to a clarification into hints, or None when it does not answer the question."""
    if pending.get("collect"):  # a question about inputs (lease terms, pasted tables, figures): any message that supplies one of them answers it
        from audit_agent.agent import chat_inputs
        if not chat_inputs.reply_answers(pending, reply):
            return None
        found: dict[str, Any] = {"collect_reply": True, "asked": list(pending.get("asked") or [])}
        if pending.get("field") == "table_roles":
            tables = [chat_inputs.PastedTable.from_json(t) for t in (pending.get("hints") or {}).get("inputs", {}).get("tables", [])]
            mapping = chat_inputs.resolve_table_roles(pending.get("roles_for") or "bank", tables, reply)
            if mapping:
                found["table_roles"] = mapping
        if pending.get("field") == "reporting_date":
            from audit_agent.finance import inputs as finance_inputs
            when = finance_inputs.reporting_date_from_text(reply) or finance_inputs.parse_text_date(reply.strip())
            if when:
                found["reporting_date"] = when.isoformat()
        return found
    text = " ".join(reply.casefold().split())
    if not text or len(text) > 400:
        return None
    field_name = pending.get("field")
    options = [str(o) for o in pending.get("options") or []]
    if field_name == "lease_inputs":  # the user replies with the missing lease details in their own words
        return {"lease_text": reply.strip()} if re.search(r"\d", text) else None
    if field_name == "reporting_date":
        from audit_agent.finance import inputs as finance_inputs
        found = finance_inputs.reporting_date_from_text(reply) or finance_inputs.parse_text_date(reply.strip())
        return {"reporting_date": found.isoformat()} if found else None
    if field_name == "gst_roles":  # "<file> is the GSTR-3B" / "<file> is the purchase register"
        words = pending.get("role_words") or {}
        files = pending.get("files") or []
        norm = text.replace("_", " ").replace("-", " ")
        named = [f for f in files if re.sub(r"[^a-z0-9]+", " ", Path(f["filename"]).stem.casefold()).strip() in re.sub(r"[^a-z0-9]+", " ", norm)]
        if len(named) != 1 or len(words) != 2:
            return None
        stem = re.sub(r"[^a-z0-9]+", " ", Path(named[0]["filename"]).stem.casefold()).strip()
        rest = re.sub(r"[^a-z0-9]+", " ", norm).replace(stem, " ")
        hit = [role for role, pattern in words.items() if re.search(pattern, rest)]
        if len(hit) != 1:
            return None
        other = next(role for role in words if role != hit[0])
        return {"roles": {named[0]["id"]: hit[0], **{f["id"]: other for f in files if f["id"] != named[0]["id"]}}}
    if field_name == "workpaper_type":  # "reconciliation" / "bank" or "data" / "profile", or the option itself
        if re.search(r"reconcil|\breco\b|bank|book vs|books", text):
            return {"workpaper_type": "reconciliation"}
        if re.search(r"\bdata\b|profile|quality|each file|dataset", text):
            return {"workpaper_type": "data"}
        return None
    if field_name in {"book", "files"} or pending.get("kind") == "reconcile":
        files = {row["id"]: Path(row["filename"]).stem.casefold() for row in inventory if row["filename"] in options or not options}
        norm = text.replace("_", " ").replace("-", " ")
        mentioned = [eid for eid, stem in files.items() if stem.replace("_", " ").replace("-", " ") in norm]
        if len(mentioned) == 1:
            stem = files[mentioned[0]].replace("_", " ").replace("-", " ")
            roles = norm.replace(stem, " ")  # the file's own name must not count as a role word
            statement_word = re.search(r"\b(?:statement|stmt)\b", roles)
            book_word = re.search(r"\b(?:book|ledger|cash\s*book|books)\b", roles)
            only = mentioned[0]
            if statement_word and not book_word:  # "X is the statement": the other file is the book
                other = next((eid for eid in files if eid != only), None)
                return {"book_evidence_id": other} if other else None
            return {"book_evidence_id": only}
        first = re.search(r"\b(first|1st|second|2nd)\b", norm)
        ids = list(files)
        if first and len(ids) == 2 and re.search(r"\b(book|ledger)\b", norm):
            return {"book_evidence_id": ids[0] if first.group(1) in {"first", "1st"} else ids[1]}
        return None
    hits = [o for o in options if o.casefold() == text or re.search(rf"(?<![a-z0-9]){re.escape(o.casefold())}(?![a-z0-9])", text)]
    if len(hits) != 1:
        return None
    key = {"group_by": "group_by", "measure": "measure", "date_column": "date_column", "dataset": "dataset", "keys": "keys"}.get(field_name or "")
    return {key: hits[0]} if key else None


# ---------------------------------------------------------------- execution

class Run:
    def __init__(self, service: Any, prepared: Any, stream: Any, references: list[dict[str, Any]], steps: list[Step],
                 hints: dict[str, Any], prompt: str, carried: dict[str, Any] | None = None) -> None:
        self.service, self.prepared, self.stream, self.references = service, prepared, stream, references
        self.steps, self.hints, self.prompt = steps, hints, prompt
        self.plan_id = uuid.uuid4().hex[:12]
        self.results: dict[str, Any] = dict((carried or {}).get("results") or {})
        self.completed = set((carried or {}).get("completed") or [])
        self._datasets: list[dict[str, Any]] | None = None
        self.artifacts: list[dict[str, Any]] = []
        self.resumed = bool(carried)

    # -- events
    def publish_plan(self) -> None:
        self.stream.publish("plan", {"plan_id": self.plan_id, "mode": "multi_step", "total_steps": len(self.steps),
                                     "resumed": self.resumed, "evidence_ids": list(self.prepared.turn_evidence_ids),
                                     "steps": [s.listed() for s in self.steps]})

    def publish_step(self, step: Step, reason: str = "", carried: bool = False) -> None:
        payload: dict[str, Any] = {"plan_id": self.plan_id, "step_id": step.step_id, "index": step.index,
                                   "total_steps": len(self.steps), "capability": step.capability, "title": step.title,
                                   "status": step.status, "depends_on": list(step.depends_on)}
        if step.status in {"completed", "partial"}:
            payload["summary"] = step.summary
        if step.status in {"failed", "unsupported"}:
            payload["error"] = step.error
        if carried:
            payload["carried_over"] = True  # finished in an earlier turn of this task; not run again
        if step.status == "skipped":
            payload["reason"] = reason or step.error
        if step.error and step.status in {"partial"}:
            payload["detail"] = step.error
        if step.needs_input:
            payload["needs_input"] = step.needs_input
        if step.artifacts:
            payload["artifacts"] = step.artifacts
        self.stream.publish("step", payload)

    # -- shared inputs
    def datasets(self) -> list[dict[str, Any]]:
        if self._datasets is None:
            loaded = self.service.platform.datasets.for_evidence(self.prepared.engagement_id, self.prepared.user,
                                                                 list(self.prepared.turn_evidence_ids))
            self._datasets = loaded["datasets"]
        return self._datasets

    def pair(self) -> list[dict[str, Any]] | dict[str, Any]:
        """Two tables to compare, or a needs-input description."""
        tables = self.datasets()
        wanted = self.hints.get("datasets")
        if wanted:
            tables = [d for d in tables if d["name"].casefold() in {w.casefold() for w in wanted}]
        if len(tables) == 2:
            return tables
        names = [d["name"] for d in self.datasets()]
        if len(tables) < 2:
            return {"question": "Comparing needs two tables. Attach or select a second file.", "options": names, "field": "files"}
        return {"question": "More than two tables are attached. Which two should I compare?", "options": names[:10], "field": "dataset"}

    # -- steps
    def execute(self, step: Step) -> None:
        handler = getattr(self, "_" + step.capability)
        base = step.index * 10
        try:
            handler(step, base)
        except planner.Clarify as ask:
            step.status, step.needs_input = "needs_input", {"question": ask.question, "options": ask.options, "field": ask.field}
        except Exception as exc:  # an engine error is reported as a failed step, never as success
            step.status, step.error = "failed", f"{type(exc).__name__}: {str(exc)[:300]}"

    def _compare(self, step: Step, base: int) -> None:
        pair = self.pair()
        if isinstance(pair, dict):
            step.status, step.needs_input = "needs_input", pair
            return
        self.stream.publish("tool_start", {"step": base + 1, "tool": "compare_datasets",
                                           "arguments": {"left": pair[0]["name"], "right": pair[1]["name"]}})
        outcome = self.service.platform.datasets.analyze(self.prepared.engagement_id, self.prepared.user, step.clause, pair,
                                                         plan_override={"intent": "unmatched"}, hints=self.hints)
        if outcome["status"] == "needs_clarification":
            self.stream.publish("tool_result", {"step": base + 1, "ok": True, "tool": "compare_datasets",
                                                "data": {"status": "needs_clarification", "question": outcome["question"], "options": outcome["options"]}})
            step.status, step.needs_input = "needs_input", {"question": outcome["question"], "options": outcome["options"], "field": outcome.get("field")}
            return
        if outcome["status"] != "completed":
            self.stream.publish("tool_result", {"step": base + 1, "ok": False, "tool": "compare_datasets", "error": outcome.get("error", "comparison failed")})
            step.status, step.error = "failed", outcome.get("error", "The comparison failed.")
            return
        result = outcome["result"]
        self.stream.publish("tool_result", {"step": base + 1, "ok": True, "tool": "compare_datasets", "data": {
            "plan": outcome["plan"], "result": {k: v for k, v in result.items() if k not in {"unmatched_left", "unmatched_right"}},
            "checks": outcome["checks"]}})
        self.results["compare"] = _slim(outcome)
        counts = result["counts"]
        step.status, step.summary = "completed", re.sub(r"[*`]", "", outcome["text"])
        if counts.get("fuzzy_candidate") or counts.get("ambiguous"):
            step.error = f"{counts.get('fuzzy_candidate', 0)} similar-but-unconfirmed and {counts.get('ambiguous', 0)} ambiguous records need review."

    def _reconcile(self, step: Step, base: int) -> None:
        out = self.service._reconcile_core(self.prepared, self.stream, book_hint=self.hints.get("book_evidence_id"), base_step=base)
        if out["status"] == "needs_input":
            step.status = "needs_input"
            step.needs_input = {"question": out["message"], "options": out.get("options", []), "field": out.get("field")}
        elif out["status"] == "failed":
            step.status, step.error = "failed", out["message"]
        else:
            summary = out["summary"]
            required = ("unmatched_left", "unmatched_right")
            if not all(isinstance(summary.get(k), int) for k in required):  # structural check on the engine output
                step.status, step.error = "failed", "The engine result did not contain the expected counts, so it was not accepted."
                return
            self.results["reconcile"] = out
            step.status = "completed"
            step.summary = (f"{out['matched']} confirmed matches; {summary.get('unmatched_left', 0)} book items and "
                            f"{summary.get('unmatched_right', 0)} bank items unmatched; {summary.get('review_candidate_pairs', 0)} review "
                            f"candidates. Not independently verified.")

    def _analyze(self, step: Step, base: int) -> None:
        self.stream.publish("tool_start", {"step": base + 1, "tool": "analyze_dataset", "arguments": {"prompt": step.clause[:300]}})
        outcome = self.service.platform.datasets.analyze(self.prepared.engagement_id, self.prepared.user, step.clause, self.datasets(), hints=self.hints)
        if outcome["status"] == "needs_clarification":
            self.stream.publish("tool_result", {"step": base + 1, "ok": True, "tool": "analyze_dataset",
                                                "data": {"status": "needs_clarification", "question": outcome["question"], "options": outcome["options"]}})
            step.status, step.needs_input = "needs_input", {"question": outcome["question"], "options": outcome["options"], "field": outcome.get("field")}
            return
        if outcome["status"] != "completed":
            self.stream.publish("tool_result", {"step": base + 1, "ok": False, "tool": "analyze_dataset", "error": outcome.get("error", "analysis failed")})
            step.status, step.error = "failed", outcome.get("error", "The analysis failed.")
            return
        result = outcome["result"]
        compact = dict(result)
        if isinstance(result.get("rows"), list):
            compact["rows"] = result["rows"][:20]
        lead = next((s["evidence_id"] for s in outcome.get("sources") or [] if s.get("evidence_id")), None)
        self.stream.publish("tool_result", {"step": base + 1, "ok": True, "tool": "analyze_dataset", "data": {
            "plan": outcome["plan"], "result": compact, "checks": outcome["checks"], "evidence_id": lead,
            "dataset_id": outcome.get("derived_dataset_id")}})
        self.results.setdefault("analyze", []).append(_slim(outcome))
        failed = [c["check"] for c in outcome["checks"] if not c["passed"]]
        step.summary = re.sub(r"[*`]", "", outcome["text"])
        step.status = "partial" if failed else "completed"
        if failed:
            step.error = "A result check failed: " + "; ".join(failed)

    def _explain(self, step: Step, base: int) -> None:
        text = explain(self.results)
        if not text:
            step.status, step.error = "skipped", "There is no reconciliation, comparison or analysis result to explain."
            return
        step.status, step.summary = "completed", text["summary"]
        self.results["explain"] = text

    def _generate(self, step: Step, base: int) -> None:
        from audit_agent.output import build, deliver

        specs = step.params.get("deliverables") or [{"format": "xlsx", "style": "table", "content": None}]
        outputs = [spec["format"] for spec in specs]
        data = self.service.platform.datasets
        recon = self.results.get("reconcile")
        analyses = self.results.get("analyze") or []
        made: list[dict[str, Any]] = []
        compare = self.results.get("compare")
        derived = next((o for o in [compare, *analyses] if o and o.get("derived_dataset_id")), None)
        # Reconciliation files stay with the existing generators: its Excel workpaper and PowerPoint deck. The user's other files
        # (Word, PDF, Markdown, text, CSV) come from the task report below, which includes the reconciliation, the steps,
        # the comparison, the analyses and the exceptions. No reconciliation figure is recalculated anywhere.
        if recon and any(f in outputs for f in ("xlsx", "pptx")):
            made += self.service._reconciliation_files(self.prepared, self.prompt, recon["data"], recon["registry"], recon["book"],
                                                       recon["statement"], recon["execution_id"], self.stream, step=base + 40, formats=outputs)
        report_specs = []
        for spec in specs:
            kind = spec["format"]
            if (kind == "pptx" and recon) or (kind == "xlsx" and recon and not (compare or analyses)):
                continue
            if kind == "csv" and not recon and derived:
                dataset_id = derived["derived_dataset_id"]
                made += data_tools.publish_artifacts(self.service, self.prepared, self.stream, [data_tools.make_artifact(
                    self.service, self.prepared, self.stream, filename="result.csv", file_type="csv", kind="export", description="Result table",
                    dataset_ids=[dataset_id], operation_id=derived.get("operation_id"), generator="workbook.write_csv",
                    writer=lambda target, d=dataset_id: data.export(self.prepared.engagement_id, d, target, "csv"))], step=base + 45)
                continue
            report_specs.append(spec)
        if report_specs:
            others = [s for s in self.steps if s is not step]
            report = build.task_report(self.service, self.prepared, self.prompt, [s.final() for s in others], self.results, overall(others))
            rows = lambda dataset_id: (v for _, v in data.store.iter_rows(dataset_id))  # noqa: E731
            dataset_ids = [x["dataset_id"] for o in [compare, *analyses] if o for x in o.get("sources", []) if x.get("dataset_id")]
            made += deliver.deliver(self.service, self.prepared, self.stream, report, report_specs, base="task", step=base + 50,
                                    dataset_ids=dataset_ids, stream_rows=rows)
        if not made:
            step.status, step.error = "failed", "There was no completed result to put in a file."
            return
        step.artifacts = made
        ready = [a for a in made if a["status"] == "READY"]
        failed = [a for a in made if a["status"] != "READY"]
        self.artifacts += made
        if not ready:
            step.status, step.error = "failed", "; ".join(f"{a['filename']}: {a['error']}" for a in failed)
        else:
            step.status = "partial" if failed else "completed"
            step.summary = "Created " + ", ".join(a["filename"] for a in ready) + "."
            if failed:
                step.error = "Not created: " + "; ".join(f"{a['filename']}: {a['error']}" for a in failed)


def _slim(outcome: dict[str, Any]) -> dict[str, Any]:
    """What a later step or a resumed turn needs from an analysis outcome (JSON-safe)."""
    return {k: outcome.get(k) for k in ("status", "plan", "operation_id", "derived_dataset_id", "result", "checks", "text",
                                        "assumptions", "limitations", "sources")}


def explain(results: dict[str, Any]) -> dict[str, Any] | None:
    """A fixed-template explanation of what the engines found. Facts first; possible causes are labelled as unconfirmed."""
    recon = results.get("reconcile")
    lines: list[str] = []
    if recon:
        data, summary = recon["engine_data"], recon["summary"]
        lines.append(f"Reconciliation: {recon['matched']} confirmed matches, {summary.get('unmatched_left', 0)} book items not in the bank, "
                     f"{summary.get('unmatched_right', 0)} bank items not in the book, {data['review_candidate_count']} review candidates, "
                     f"{summary.get('amount_mismatches', 0)} amount mismatches, {summary.get('date_mismatches', 0)} date mismatches.")

        def show(rows: list[dict[str, Any]], label: str) -> None:
            for row in rows[:8]:
                where = f"row {row['source_row']}" if row.get("source_row") is not None else "row not recorded"
                lines.append(f"- {label} ({where}): {row.get('date', '')} {row.get('reference', '')} {row.get('amount', row.get('positive_amount', row.get('negative_amount', '')))} {row.get('narration', '')}".rstrip())
        show(data["unmatched_left"], "In the book, not found in the bank")
        show(data["unmatched_right"], "In the bank, not found in the book")
        if data["unmatched_truncated"]:
            lines.append("- Only the first 100 unmatched items per side are listed here; the workpaper has the full list.")
        causes = []
        if summary.get("unmatched_left"):
            causes.append("book items not yet cleared by the bank (timing), or recorded with a different reference or amount")
        if summary.get("unmatched_right"):
            causes.append("bank charges, interest or receipts not yet recorded in the book")
        if causes:
            lines.append("Possible reasons to check (not established by the data): " + "; ".join(causes) + ".")
    compare = results.get("compare")
    if compare:
        counts = compare["result"]["counts"]
        lines.append(f"Comparison: {counts.get('exact', 0) + counts.get('normalised', 0)} records matched on the key, "
                     f"{counts.get('unmatched_left', 0)} only in the first file, {counts.get('unmatched_right', 0)} only in the second, "
                     f"{counts.get('fuzzy_candidate', 0)} similar but unconfirmed.")
    for outcome in results.get("analyze") or []:
        lines.append("Analysis: " + re.sub(r"[*`]", "", outcome["text"]))
    if not lines:
        return None
    return {"summary": " ".join(lines[:1]) if len(lines) == 1 else lines[0] + f" ({len(lines) - 1} detail lines are listed under Exceptions and differences.)", "lines": lines}


def overall(steps: list[Step]) -> str:
    states = [s.status for s in steps]
    if all(s == "completed" for s in states):
        return "COMPLETED"
    if "needs_input" in states:
        return "NEEDS_INPUT"
    done = [s for s in states if s in {"completed", "partial"}]
    if done:
        return "PARTIAL"
    if all(s == "unsupported" for s in states):
        return "UNSUPPORTED"
    return "FAILED"


def run_plan(service: Any, prepared: Any, plan: Any, references: list[dict[str, Any]], stream: Any, steps: list[Step],
             hints: dict[str, Any] | None = None, user_text: str | None = None, carried: dict[str, Any] | None = None) -> None:
    run = Run(service, prepared, stream, references, steps, hints or {}, plan.prompt, carried)
    prepared.agent.messages.append({"role": "user", "content": (user_text or plan.prompt).strip()})
    run.publish_plan()
    blocked, waiting = False, None
    for step in steps:
        if step.step_id in run.completed:
            step.status, step.summary = "completed", (carried or {}).get("summaries", {}).get(step.step_id) or "Completed earlier in this task."
            run.publish_step(step, carried=True)
            continue
        unmet = [d for d in step.depends_on if next(s for s in steps if s.step_id == d).status not in {"completed", "partial"}]
        if step.capability == "generate" and len(unmet) < len(step.depends_on):
            unmet = []  # a file can still be made from the results that did complete; the gap is reported
        if blocked or unmet:
            step.status = "skipped"
            step.error = ("An earlier step needs your answer first." if blocked else
                          "Not run because " + ", ".join(unmet) + " did not complete.")
            run.publish_step(step, step.error)
            continue
        step.status = "running"
        run.publish_step(step)
        stream.publish("status", {"message": f"Step {step.index} of {len(steps)}: {step.title}…"})
        run.execute(step)
        if step.status == "running":  # a handler that returned without deciding must not look successful
            step.status, step.error = "failed", "The step ended without a result."
        run.publish_step(step)
        if step.status == "needs_input":
            blocked = True
            waiting = step
    outcome = overall(steps)
    finish(service, prepared, plan, references, stream, run, steps, outcome, waiting)


_STEP_WORDS = {
    "compare": "compare comparison two both side files sheets differences changes",
    "reconcile": "reconcile reconciliation match matched matching transactions entries items bank book cash ledger statement brs",
    "explain": "explain explanation exceptions unmatched unreconciled open pending differences variances discrepancies mismatches reasons causes items entries",
    "generate": "prepare generate create reconciliation comparison workpaper report summary word pdf excel csv docx xlsx powerpoint memo file",
}


def finish(service: Any, prepared: Any, plan: Any, references: list[dict[str, Any]], stream: Any, run: Run, steps: list[Step],
           outcome: str, waiting: Step | None) -> None:
    parts = []
    icon = {"completed": "Done", "partial": "Partly done", "needs_input": "Needs your answer", "unsupported": "Not available",
            "failed": "Failed", "skipped": "Not run"}
    for step in steps:
        line = f"**Step {step.index} - {step.title}:** {icon.get(step.status, step.status)}"
        detail = step.summary or step.error
        if step.status == "needs_input" and step.needs_input:
            detail = step.needs_input["question"]
        parts.append(line + (f". {detail}" if detail else "."))
    done = {s.capability for s in steps if s.status == "completed"}
    service_work: tuple[str, ...]
    if "reconcile" in done:
        service_work = ("bank_reconciliation", "unmatched")
    else:
        service_work = ("unmatched",) if "compare" in done else ()
    prepared.work.did(service_work, "carried out as a step of the plan")
    prepared.work.vouched = "every step of the plan reports its own outcome"
    # The words each finished step stands for. Not its whole clause: "reconcile the bank and check gratuity" is one clause, and only half of it was done.
    prepared.work.known += " " + " ".join([*(_STEP_WORDS.get(name, "") for name in done), *(s.clause for s in steps if s.status == "completed" and s.capability == "analyze")])
    explanation = run.results.get("explain")
    body = "\n\n".join(parts)
    if explanation and len(explanation["lines"]) > 1:
        body += "\n\n**Exceptions and differences**\n" + "\n".join(explanation["lines"])
    if run.artifacts:
        ready = [a for a in run.artifacts if a["status"] == "READY"]
        if ready:
            body += "\n\n**Files:** " + "; ".join(a["filename"] for a in ready) + " (attached below)."
    if any(s.capability == "reconcile" and s.status in {"completed", "partial"} for s in steps):
        body += ("\n\n_Review the results before relying on them: the reconciliation engine has not yet had an independent accuracy "
                 "assessment, and review candidates are not confirmed matches._")
    heading = {"COMPLETED": "All steps completed.", "PARTIAL": "Some steps could not be completed; see below.",
               "NEEDS_INPUT": "I need an answer before I can continue.", "UNSUPPORTED": "None of these steps is available yet.",
               "FAILED": "No step could be completed."}[outcome]
    content = f"{heading}\n\n{body}"
    orchestration = {"plan_id": run.plan_id, "status": outcome, "total_steps": len(steps),
                     "completed_steps": sum(s.status == "completed" for s in steps), "steps": [s.final() for s in steps]}
    if outcome == "NEEDS_INPUT" and waiting is not None:
        service._remember_pending(prepared, {
            "kind": "plan", "prompt": plan.prompt, "field": waiting.needs_input.get("field"), "question": waiting.needs_input["question"],
            "options": waiting.needs_input.get("options", []), "waiting_step": waiting.step_id,
            "evidence_ids": list(prepared.turn_evidence_ids), "hints": run.hints,
            "completed": [s.step_id for s in steps if s.status == "completed"],
            "summaries": {s.step_id: s.summary for s in steps if s.status == "completed"},
            "results": {k: v for k, v in run.results.items() if k in {"compare", "analyze"}}})
        service._finish_assistant_turn(prepared, content, "NEEDS_INPUT", references, stream, extra={
            "orchestration": orchestration, "clarification": {**waiting.needs_input, "step_id": waiting.step_id},
            **({"artifacts": run.artifacts} if run.artifacts else {})})
        return
    prepared.session.pop("pending_plan", None)
    extra: dict[str, Any] = {"orchestration": orchestration}
    if run.artifacts:
        extra["artifacts"] = run.artifacts
    if outcome == "FAILED":
        service._fail_assistant_turn(prepared, "plan_failed", content, stream, orchestration=orchestration)
        return
    status = {"COMPLETED": "COMPLETED", "PARTIAL": "PARTIAL", "UNSUPPORTED": "UNSUPPORTED"}[outcome]
    service._finish_assistant_turn(prepared, content, status, references, stream, extra=extra)
