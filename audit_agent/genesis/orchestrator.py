"""Central GenesisAI orchestrator: understands the objective, looks at the evidence, plans the work, assigns it to
the specialist agents, runs it, has it independently reviewed and returns the consolidated result.

The plan is built from what the request asks for and what the evidence holds, not from a fixed workflow: an
agent is planned only when the objective needs it and the evidence suits it. The orchestrator owns the task;
agents cannot change the objective. Every run is recorded per engagement.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from audit_agent.workpapers.readers import Inputs

from .agents import DataAgent, FinancialStatementAgent, InvestigationAgent, StandardsAgent, VarianceAgent
from .contracts import DONE, AgentResult, Status, TaskContract
from .engine import Engine, History
from .gateway import Call, Gateway, GatewayError
from .quality import QualityReviewAgent, numbers_in
from .workpaper import WorkpaperAgent
from . import template as templates

AGENTS = {a.name: a for a in (FinancialStatementAgent(), VarianceAgent(), DataAgent(), StandardsAgent(),
                              InvestigationAgent(), WorkpaperAgent(), QualityReviewAgent(), templates.TemplateAgent())}

WANTS = {
    "statements": r"financial\s+statements?|balance\s*sheet|profit\s*(and|&)\s*loss|p\s*&\s*l|income\s+statement|"
                  r"\bnotes?\b|framework|face|cash\s*flow|statement\s+of",
    "variance": r"varian|movement|fluctuat|analytic|compar|horizontal|vertical|common[\s-]size|trend|increase|decrease|"
                r"change|ratio|year[\s-]on[\s-]year|\byoy\b|previous\s+year|prior\s+year",
    "abnormal": r"abnormal|unusual|anomal|exception|red\s*flag|irregular|outlier|suspicious|investigat|discrepanc|"
                r"inconsisten|error|mistake|issue",
    "data": r"trial\s+balance|\btb\b|ledger|\bgl\b|listing|register|transactions?|journal",
    "standards": r"standard|ind\s*as|ifrs|nfrs|\bnas\b|compliance|disclosure|requirement",
    "workpaper": r"work\s*paper|working|workings|schedule|excel|xlsx|sheet|prepare|document",
    "analyse": r"analy[sz]|review|examine|assess|understand|look\s+at|go\s+through|check",
}


@dataclass
class Plan:
    objective: str
    wants: set[str]
    contracts: list[TaskContract] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def describe(self) -> list[str]:
        return [f"{c.agent}: {c.objective}" + (f" (after {', '.join(c.depends_on)})" if c.depends_on else "")
                for c in self.contracts]


def objectives(request: str) -> set[str]:
    return {k for k, p in WANTS.items() if re.search(p, request, re.I)}


def plan(request: str, data: Inputs, engagement_id: str, out_path: Path, settings: dict[str, Any] | None = None) -> Plan:
    wants = objectives(request)
    p = Plan(request.strip(), wants)
    has_statements = bool(data.statements)
    has_tables = bool(data.tables)
    general = not (wants - {"analyse", "workpaper"})  # "analyse this client's files" with no particular angle

    def add(agent: str, objective: str, deps: list[TaskContract] = (), **inputs) -> TaskContract:
        c = TaskContract(agent, objective, engagement_id, evidence=sorted({s for s, _ in data.sheets}),
                         inputs=inputs, depends_on=[d.task_id for d in deps],
                         restrictions=["Use only the evidence provided", "Do not change the overall objective",
                                       "Every figure must carry its source cell"])
        p.contracts.append(c)
        return c

    fs = var = None
    if has_statements and (wants & {"statements", "variance", "abnormal", "standards"} or general):
        fs = add(FinancialStatementAgent.name, "Recognise the statements, framework, period and currency; link the "
                                               "face to the notes; check the totals.")
    if has_statements and (wants & {"variance", "abnormal"} or general or "statements" in wants):
        var = add(VarianceAgent.name, "Compare the current and previous year line by line, with common-size shares "
                                      "and ratios; mark significant movements.", settings=settings or {})
    data_task = None
    if has_tables and (wants & {"data", "abnormal"} or general or not has_statements):
        data_task = add(DataAgent.name, "Profile every listing and perform the procedures its data supports.")
    inv = None
    if var and fs and (wants & {"variance", "abnormal"} or general):
        inv = add(InvestigationAgent.name, "Find what drives each significant movement and what evidence is missing.",
                  [var, fs])
    std = None
    if fs and var and (wants & {"standards", "abnormal"} or general or "variance" in wants):
        std = add(StandardsAgent.name, "Name the governing standard for each significant area under the framework.",
                  [fs, var])
    upstream = [c for c in (fs, var, data_task, inv, std) if c]
    if not upstream:
        p.notes.append("The files hold no financial statements or listings that the agents can read.")
        return p
    wp = add(WorkpaperAgent.name, p.objective, upstream, path=str(out_path))
    add(QualityReviewAgent.name, "Re-perform the work from the original files and the working paper.", [wp] + upstream)
    return p


@dataclass
class Outcome:
    run_id: str
    status: str
    plan: list[str]
    results: dict[str, dict[str, Any]]
    workpaper: str | None
    summary: str
    narrative: str = ""
    narrative_by_model: str = ""
    notes: list[str] = field(default_factory=list)


def overall(results: dict[str, AgentResult]) -> Status:
    review = next((r for r in results.values() if r.agent == QualityReviewAgent.name), None)
    if any(r.status in (Status.UNRESOLVED, Status.BLOCKED) for r in results.values()):
        return Status.PARTIAL if review and review.status in DONE else Status.BLOCKED
    if review and review.status == Status.REQUIRES_REVIEW:
        return Status.REQUIRES_REVIEW
    if any(r.status in (Status.PARTIAL, Status.REQUIRES_REVIEW) for r in results.values() if r is not review):
        return Status.PARTIAL
    if review and review.status == Status.VERIFIED:
        return Status.VERIFIED
    if review and review.status == Status.REQUIRES_REVIEW:
        return Status.REQUIRES_REVIEW
    return Status.COMPLETED


def _known_figures(results: dict[str, AgentResult]) -> list[float]:
    out: list[float] = []

    def walk(x: Any) -> None:
        if isinstance(x, bool):
            return
        if isinstance(x, (int, float)):
            out.append(float(x))
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
    for r in results.values():
        walk(r.output)
        for f in r.findings:
            walk(f.figures)
    return out


def _narrative(gateway: Gateway | None, engagement_id: str, request: str, results: dict[str, AgentResult],
               known: list[float]) -> tuple[str, str]:
    """An explanation written by the local model from the agents' findings, kept only if its figures check out."""
    if gateway is None:
        return "", ""
    facts = []
    for r in results.values():
        facts.append(f"[{r.agent}] {r.summary}")
        facts += [f"- {f.title}: {f.detail}" for f in r.findings[:12]]
    messages = [{"role": "system", "content": "You are an audit senior. Write a short, plain explanation (at most 180 "
                 "words) of these analysis results for the engagement partner. Use only figures that appear in the "
                 "facts. Do not draw audit conclusions; say what needs the auditor's attention."},
                {"role": "user", "content": f"Request: {request}\nFacts:\n" + "\n".join(facts)[:6000]}]
    try:
        reply = gateway.ask(Call("reason", messages, confidential=True, engagement_id=engagement_id, timeout=240))
    except GatewayError:
        return "", ""
    bad = [x for x in numbers_in(reply.text)
           if not any(abs(abs(x) - abs(k)) <= max(0.6, abs(k) * 0.001) for k in known)]
    if bad:
        return "", ""
    return reply.text.strip(), f"{reply.provider}/{reply.model}"


def run(request: str, files: list[Path], *, engagement_id: str = "local", home: Path | None = None,
        out_path: Path | None = None, settings: dict[str, Any] | None = None, use_model: bool = False,
        gateway: Gateway | None = None, on_event: Callable[[str, dict], None] | None = None) -> Outcome:
    """Run a request on files. The files are copied into a private folder first; originals are never changed."""
    run_id = uuid.uuid4().hex[:12]
    work = Path(tempfile.mkdtemp(prefix="genesis-"))
    try:
        out_path = Path(out_path or (Path(home or tempfile.gettempdir()) / f"genesis_{run_id}.xlsx"))
        template_path = None
        if templates.wants_format(request):
            chosen, current, why = templates.pick_template([Path(f) for f in files], request)
            if chosen is None:
                return Outcome(run_id, Status.BLOCKED.value, [], {}, None, why, notes=[why])
            (work / "template").mkdir()
            (work / "current").mkdir()
            template_path = work / "template" / chosen.name
            shutil.copy2(chosen, template_path)
            for f in current:
                shutil.copy2(f, work / "current" / Path(f).name)
            data = Inputs(work / "current")
            p = Plan(request.strip(), {"template"}, notes=[f"Format: {chosen.name} ({why})."])
            made = TaskContract(templates.TemplateAgent.name, request.strip(), engagement_id,
                                evidence=sorted({s for s, _ in data.sheets}),
                                inputs={"template": str(template_path), "path": str(out_path)},
                                restrictions=["Keep the template's layout, formats and formulas",
                                              "Never carry last year's figures or judgements into this year"])
            p.contracts = [made, TaskContract(QualityReviewAgent.name, "Re-perform the roll-forward from the original "
                                              "files.", engagement_id, depends_on=[made.task_id])]
            folder = work / "current"
        else:
            for f in files:
                shutil.copy2(f, work / Path(f).name)
            data = Inputs(work)
            p = plan(request, data, engagement_id, out_path, settings)
            folder = work
        history = History(Path(home) / "genesis.sqlite3" if home else None)
        history.start_run(run_id, engagement_id, p.objective, request)
        if on_event:
            on_event("plan", {"steps": p.describe(), "notes": p.notes})
        if not p.contracts:
            history.finish_run(run_id, Status.BLOCKED.value, "; ".join(p.notes))
            return Outcome(run_id, Status.BLOCKED.value, [], {}, None, "; ".join(p.notes), notes=p.notes)
        context: dict[str, Any] = {"data": data, "folder": str(folder), "home": str(home) if home else None,
                                   "engagement_id": engagement_id, "template": str(template_path) if template_path else None}
        engine = Engine(AGENTS, history, on_event)
        # Everything except the review runs first, so a model explanation (if any) can be checked by the reviewer.
        review = [c for c in p.contracts if c.agent == QualityReviewAgent.name]
        results = engine.run(run_id, [c for c in p.contracts if c not in review], context)
        narrative, by_model = "", ""
        if use_model:
            known = _known_figures(results)
            narrative, by_model = _narrative(gateway or Gateway(home), engagement_id, request, results, known)
            context["narrative"], context["known_figures"] = narrative, known
        for c in review:
            c.depends_on = [d for d in c.depends_on if d in results]
        if review:
            engine.run(run_id, review, context)  # adds the review to context["results"], which is ``results``
        status = overall(results)
        lines = [f"{r.agent}: {r.status.value} — {r.summary}" for r in results.values()]
        summary = "\n".join(lines)
        history.finish_run(run_id, status.value, summary)
        workpaper = next((r.output.get("path") for r in results.values()
                          if r.agent in (WorkpaperAgent.name, templates.TemplateAgent.name) and r.status in DONE), None)
        return Outcome(run_id, status.value, p.describe(), {k: v.to_dict() for k, v in results.items()}, workpaper,
                       summary, narrative, by_model, p.notes)
    finally:
        shutil.rmtree(work, ignore_errors=True)
