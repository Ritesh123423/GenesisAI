"""The specialist agents. Each one takes a TaskContract and returns an AgentResult; none changes the overall
objective. They share one evidence reader (``context["data"]``) and read each other's outputs only through the
results of the tasks they depend on.

The figures every agent reports are computed in Python from the client's own cells, and carry the cell they
came from. The language model, when one is available and permitted, only writes explanations, and every number
it writes is checked against the figures before it is kept.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .contracts import AgentResult, Finding, Status, TaskContract
from . import fs_intel, knowledge

CATALOGUE = knowledge.CATALOGUE


def _dep(context: dict[str, Any], contract: TaskContract, agent: str) -> AgentResult | None:
    for task_id in contract.depends_on:
        result = context["results"].get(task_id)
        if result and result.agent == agent:
            return result
    return None


def _fmt(x: float | None) -> str:
    return "—" if x is None else f"{x:,.2f}"


class Agent:
    name = "agent"
    role = ""
    capabilities: tuple[str, ...] = ()

    def suits(self, data: Any) -> bool:
        return True

    def run(self, contract: TaskContract, context: dict[str, Any]) -> AgentResult:
        raise NotImplementedError


# ---------------------------------------------------------------------------------------------- agent 1
class FinancialStatementAgent(Agent):
    name = "financial_statements"
    role = "Recognises the statements, the framework, the period and currency, and links the face to the notes."
    capabilities = ("framework identification", "statement recognition", "face-to-notes mapping", "casting")

    def suits(self, data):
        return bool(data.statements)

    def run(self, contract, context):
        data = context["data"]
        found = fs_intel.understand(data)
        primary = fs_intel.primary_statements(data)
        links = fs_intel.note_map(data, [p for p in primary if p[1] in ("balance_sheet", "profit_and_loss")])
        found["note_links"] = links
        findings = []
        fw = found["framework"]
        if fw["uncertain"]:
            findings.append(Finding("Reporting framework not certain", fw.get("note", ""), "medium", "framework",
                                    agent=self.name, kind="missing_information"))
        for text in found["missing"]:
            findings.append(Finding("Statement not found", text, "high", "statements", agent=self.name,
                                    kind="missing_information"))
        for c in found["casting_differences"]:
            findings.append(Finding(f"Total does not add up: {c['line']}",
                                    f"{c['statement']} shows {_fmt(c['stated'])} for {c['period']}; its lines add up "
                                    f"to {_fmt(c['added'])}.", "high", "casting",
                                    refs=[getattr(c["stated"], "src", "")], agent=self.name, kind="exception"))
        for link in links:
            if link["status"] == "note_not_found":
                findings.append(Finding(f"Note {link['note']} not found for {link['line']}",
                                        "The face cites a note that is not in the files provided.", "medium",
                                        link["line"], agent=self.name, kind="missing_information"))
            for d in link.get("discrepancies", []):
                findings.append(Finding(f"Face and note differ: {link['line']}",
                                        f"{link['statement']} shows {_fmt(d['statement'])} for {d['period']}; "
                                        f"{d['where']} shows {_fmt(d['found'])}.", "high", link["line"],
                                        refs=[d["where"]], agent=self.name, kind="exception"))
        traced = sum(1 for l in links if l["status"] == "traced")
        status = Status.COMPLETED if found["primary"] else Status.PARTIAL
        summary = (f"{found['entity'] or 'The entity'}: {', '.join(p['kind'].replace('_', ' ') for p in found['primary'])}; "
                   f"framework {fw['framework'] or 'not identified'} ({fw['confidence']} confidence); "
                   f"{traced} of {len(links)} face lines traced to the notes.")
        return AgentResult(contract.task_id, self.name, status, summary, found, findings)


# ---------------------------------------------------------------------------------------------- agent 2
class VarianceAgent(Agent):
    name = "variance"
    role = "Horizontal, vertical and ratio analysis of the face; picks out significant movements for investigation."
    capabilities = ("horizontal analysis", "vertical analysis", "common size", "ratio analysis", "significance")

    def suits(self, data):
        return any(len(s.periods) >= 2 for s in data.statements)

    def run(self, contract, context):
        data = context["data"]
        settings = fs_intel.VarianceSettings(**contract.inputs.get("settings", {}))
        tables = fs_intel.variances(data, settings)
        ratio_rows = fs_intel.ratios(data)
        findings = []
        for t in tables:
            for r in t["rows"]:
                if r["significant"]:
                    pct = "new" if r["pct"] is None else f"{r['pct']:+.1f}%"
                    findings.append(Finding(f"{r['label']}: {pct}",
                                            f"{_fmt(r['previous'])} → {_fmt(r['current'])} ({_fmt(r['change'])}); "
                                            f"above the {t['unit'] or ''} threshold of {_fmt(t['threshold'])}.",
                                            "medium", r["label"], refs=[r["ref_current"], r["ref_previous"]],
                                            figures={"current": r["current"] or 0, "previous": r["previous"] or 0,
                                                     "change": r["change"]}, agent=self.name))
        for ratio in ratio_rows:
            if ratio.get("available") and ratio["current"] is not None and ratio["previous"]:
                move = abs(ratio["current"] - ratio["previous"]) / abs(ratio["previous"]) * 100
                if move >= 25:
                    findings.append(Finding(f"{ratio['ratio']} moved {move:.0f}%",
                                            f"{ratio['previous']} → {ratio['current']} {ratio['unit']}.", "low",
                                            ratio["ratio"], refs=ratio["refs"], agent=self.name))
        if not tables:
            return AgentResult(contract.task_id, self.name, Status.BLOCKED, issues=[
                "No balance sheet or P&L with two periods was found, so there is nothing to compare."])
        significant = sum(r["significant"] for t in tables for r in t["rows"])
        return AgentResult(contract.task_id, self.name, Status.COMPLETED,
                           f"{sum(len(t['rows']) for t in tables)} lines compared, {significant} significant movements, "
                           f"{sum(1 for r in ratio_rows if r.get('available'))} ratios worked out.",
                           {"tables": tables, "ratios": ratio_rows}, findings)


# ---------------------------------------------------------------------------------------------- agent 3
class DataAgent(Agent):
    name = "financial_data"
    role = "Profiles every listing (trial balance, ledgers, registers) and runs the audit team's procedures on it."
    capabilities = ("dataset profiling", "duplicates", "numbering gaps", "arithmetic", "ageing", "matching")

    def suits(self, data):
        return bool(data.tables)

    def run(self, contract, context):
        data = context["data"]
        procedures = data.procedures()
        findings, reviews = [], []
        for p in procedures:
            reviews.append({"agent": p.agent, "title": p.title, "source": p.source, "kind": p.kind,
                            "findings": list(p.findings), "rows": len(p.rows)})
            for text in p.findings:
                findings.append(Finding(p.title, text, "medium", p.source, refs=[p.source], agent=self.name,
                                        kind="exception"))
        profiles = [{"table": t.name, "source": t.source, "rows": len(t.records),
                     "columns": [str(h) for h in t.columns][:20]} for t in data.tables]
        return AgentResult(contract.task_id, self.name, Status.COMPLETED,
                           f"{len(profiles)} listings profiled; {len(reviews)} procedures performed; "
                           f"{len(findings)} matters raised.", {"profiles": profiles, "procedures": reviews}, findings)


# ---------------------------------------------------------------------------------------------- agent 4
class StandardsAgent(Agent):
    name = "standards"
    role = ("Names the accounting standard that governs each significant area under the identified framework, and for an audit in India "
            "the auditing standard, CARO clause and section that bear on it, with their source.")
    capabilities = ("framework-aware standard lookup", "approved knowledge retrieval")

    def run(self, contract, context):
        fs = _dep(context, contract, FinancialStatementAgent.name)
        variance = _dep(context, contract, VarianceAgent.name)
        fw = (fs.output.get("framework") or {}) if fs else {}
        name = fw.get("framework")
        if not name or name not in CATALOGUE["frameworks"]:
            return AgentResult(contract.task_id, self.name, Status.REQUIRES_REVIEW,
                               "The framework is not identified, so no standard is named.",
                               issues=["Confirm the reporting framework; standards differ between frameworks."])
        areas = sorted({f.area for f in (variance.findings if variance else []) if f.area})
        mapped = []
        for area in areas:
            for topic in CATALOGUE["topics"]:
                if re.search(topic["words"], area, re.I) and topic.get(name):
                    mapped.append({"area": area, "topic": topic["topic"], "standard": topic[name],
                                   "source": f"{CATALOGUE['frameworks'][name]['issuer']} (number and title only)"})
                    break
        audit = []
        if CATALOGUE["frameworks"][name]["jurisdiction"] == CATALOGUE["audit"]["jurisdiction"]:
            audit = [{"area": area, "reference": note.title.split(": ", 1)[0], "title": note.title.split(": ", 1)[1], "source": note.source}
                     for area in areas for note in knowledge.references(area)]
        approved = []
        try:
            from audit_agent.agent.knowledge import KnowledgeStore
            home = context.get("home")
            if home:
                store = KnowledgeStore(Path(home) / "knowledge.sqlite3")
                for area in areas[:10]:
                    for record in [r for r in store.list(query=area, status="APPROVED") if knowledge.applies(knowledge.tied(r), jurisdiction=CATALOGUE["frameworks"][name]["jurisdiction"], framework=name)][:2]:
                        approved.append({"area": area, "title": record.get("title"), "id": record.get("id"),
                                          "version": record.get("version")})
        except Exception:
            approved = []
        uncertain = fw.get("uncertain")
        status = Status.REQUIRES_REVIEW if uncertain else Status.COMPLETED
        return AgentResult(contract.task_id, self.name, status,
                           f"{len(mapped)} areas matched to {name} standards" + (" (framework uncertain)" if uncertain else ""),
                           {"framework": name, "standards": mapped, "audit": audit, "approved_knowledge": approved,
                            "caveat": CATALOGUE["_about"] + (" " + CATALOGUE["audit"]["_about"] if audit else "")})


# ---------------------------------------------------------------------------------------------- agent 6
GENERIC_STEPS = {
    "increase": "Obtain management's explanation for the increase; vouch the largest additions to source documents; "
                "check cut-off around the year end.",
    "decrease": "Obtain management's explanation for the decrease; trace the largest reductions (settlements, "
                "write-offs, disposals) to supporting documents and approvals.",
    "new": "Understand the nature of the new balance; inspect the underlying agreement or approval; confirm classification.",
    "nil": "Confirm the balance was settled or reclassified, and trace where it went.",
}


class InvestigationAgent(Agent):
    name = "investigation"
    role = "Looks behind each significant movement: the note lines that drive it and other evidence that mentions it."
    capabilities = ("driver analysis", "evidence tracing", "missing evidence", "suggested procedures")

    def run(self, contract, context):
        data = context["data"]
        variance = _dep(context, contract, VarianceAgent.name)
        fs = _dep(context, contract, FinancialStatementAgent.name)
        if not variance:
            return AgentResult(contract.task_id, self.name, Status.BLOCKED, issues=["No variance analysis to investigate."])
        links = {(l["statement"], l["line"], l["section"]): l for l in (fs.output.get("note_links", []) if fs else [])}
        cases, findings = [], []
        for table in variance.output["tables"]:
            for row in [r for r in table["rows"] if r["significant"]][: contract.inputs.get("limit", 25)]:
                link = links.get((table["statement"], row["label"], row["section"]), {})
                driver = fs_intel.drivers(data, table["statement"], row["label"], link.get("note_sheets"), row["section"])
                elsewhere = fs_intel.related_rows(data, row["label"], table["statement"])
                direction = "new" if "new this year" in row["flags"] else "nil" if "nil this year" in row["flags"] \
                    else "increase" if row["change"] > 0 else "decrease"
                explained = None
                if driver.get("found") and row["change"]:
                    explained = round(sum(i["change"] for i in driver["items"][:3]) / row["change"] * 100, 1)
                missing = []
                if not driver.get("found"):
                    missing.append("a breakdown of the balance that adds up to it")
                if not elsewhere:
                    missing.append("ledger or trial balance detail for the line")
                case = {"statement": table["statement"], "line": row["label"], "section": row["section"], "change": row["change"], "pct": row["pct"],
                        "drivers": driver, "share_explained_by_top_3": explained, "other_evidence": elsewhere,
                        "missing_evidence": missing, "suggested_procedure": GENERIC_STEPS[direction],
                        "status": "open"}
                cases.append(case)
                top = ", ".join(f"{i['label'][:40]} ({_fmt(i['change'])})" for i in driver.get("items", [])[:3])
                findings.append(Finding(f"Investigate {row['label']}",
                                        (f"Main drivers: {top}." if top else "No breakdown found in the notes.") +
                                        (f" Missing: {'; '.join(missing)}." if missing else ""), "medium", row["label"],
                                        refs=[row["ref_current"]] + [i["where"] for i in driver.get("items", [])[:3]],
                                        agent=self.name, kind="recommendation"))
        status = Status.COMPLETED if all(c["drivers"].get("found") for c in cases) else Status.PARTIAL
        return AgentResult(contract.task_id, self.name, status,
                           f"{len(cases)} movements investigated; {sum(1 for c in cases if c['drivers'].get('found'))} "
                           "explained by a breakdown that adds up.", {"cases": cases}, findings)


AGENT_TYPES = [FinancialStatementAgent, VarianceAgent, DataAgent, StandardsAgent, InvestigationAgent]
