"""Workpaper agent: writes the analysis as an editable Excel working paper.

Movements, percentages and common-size shares are live Excel formulas over the figures, and every figure row
carries the client cell it came from, so each calculation can be re-performed. The Summary sheet records the
objective, scope, sources, method, assumptions, limitations and review status.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .agents import Agent, FinancialStatementAgent, InvestigationAgent, StandardsAgent, VarianceAgent, DataAgent, _dep
from .contracts import AgentResult, Status

BOLD = Font(bold=True)
HEAD = PatternFill("solid", fgColor="DDE7F0")
FLAG = PatternFill("solid", fgColor="FFF2CC")
NUM = '#,##0.00;(#,##0.00);"-"'
PCT = '0.0%;-0.0%;"-"'


def _header(ws, row: int, names: list[str]) -> None:
    for c, name in enumerate(names, 1):
        cell = ws.cell(row, c, name)
        cell.font, cell.fill = BOLD, HEAD
        cell.alignment = Alignment(wrap_text=True, vertical="top")


def _widths(ws, widths: list[int]) -> None:
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


VARIANCE_COLUMNS = ["Particulars", "Section", "Note", "Current year", "Previous year", "Movement", "Movement %",
                    "Share of base CY", "Share of base PY", "Significant", "Flags", "Source (current)", "Source (previous)"]


def write(path: Path, context: dict[str, Any], results: dict[str, AgentResult], request: str) -> dict[str, Any]:
    by_agent = {r.agent: r for r in results.values()}
    fs, variance = by_agent.get(FinancialStatementAgent.name), by_agent.get(VarianceAgent.name)
    investigation, standards = by_agent.get(InvestigationAgent.name), by_agent.get(StandardsAgent.name)
    data_agent = by_agent.get(DataAgent.name)
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    layout: dict[str, Any] = {"variance_sheets": {}}

    # ---- variance sheets
    for table in (variance.output.get("tables", []) if variance else []):
        title = {"balance_sheet": "BS variance", "profit_and_loss": "P&L variance"}.get(table["kind"], table["statement"])[:31]
        ws = wb.create_sheet(title)
        ws["A1"], ws["A1"].font = f"{table['statement']} — {table['current']} against {table['previous']}", BOLD
        ws["A2"] = f"Units: {table['unit'] or 'as in the source'}. Base for shares: {table['base']}. " \
                   f"Significant: movement ≥ {table['threshold']:,.2f} and ≥ {table['settings']['pct_threshold']}%."
        _header(ws, 4, VARIANCE_COLUMNS)
        base_row = None
        first = 5
        for i, r in enumerate(table["rows"]):
            n = first + i
            if r["label"] == table["base"] and base_row is None:
                base_row = n
        rows_out = []
        for i, r in enumerate(table["rows"]):
            n = first + i
            ws.cell(n, 1, r["label"]).font = BOLD if r["is_total"] else Font()
            ws.cell(n, 2, r["section"])
            ws.cell(n, 3, r["note"])
            ws.cell(n, 4, r["current"]).number_format = NUM
            ws.cell(n, 5, r["previous"]).number_format = NUM
            ws.cell(n, 6, f"=N(D{n})-N(E{n})").number_format = NUM
            ws.cell(n, 7, f'=IF(N(E{n})=0,"",(N(D{n})-N(E{n}))/ABS(E{n}))').number_format = PCT
            if base_row:
                ws.cell(n, 8, f'=IF(N(D${base_row})=0,"",N(D{n})/D${base_row})').number_format = PCT
                ws.cell(n, 9, f'=IF(N(E${base_row})=0,"",N(E{n})/E${base_row})').number_format = PCT
            ws.cell(n, 10, "Yes" if r["significant"] else "")
            ws.cell(n, 11, "; ".join(r["flags"]))
            ws.cell(n, 12, r["ref_current"])
            ws.cell(n, 13, r["ref_previous"])
            if r["significant"]:
                for c in range(1, 11):
                    ws.cell(n, c).fill = FLAG
            rows_out.append({"row": n, "label": r["label"], "ref_current": r["ref_current"],
                             "ref_previous": r["ref_previous"], "current": r["current"], "previous": r["previous"],
                             "change": r["change"]})
        _widths(ws, [46, 30, 8, 16, 16, 16, 11, 11, 11, 10, 18, 34, 34])
        ws.freeze_panes = "B5"
        layout["variance_sheets"][title] = {"statement": table["statement"], "rows": rows_out, "base_row": base_row}

    # ---- ratios
    if variance and variance.output.get("ratios"):
        ws = wb.create_sheet("Ratios")
        _header(ws, 1, ["Ratio", "Current year", "Previous year", "Change", "Unit", "Numerator", "Denominator",
                        "Sources", "Not available because"])
        for i, r in enumerate(variance.output["ratios"], 2):
            ws.cell(i, 1, r["ratio"])
            if r.get("available"):
                ws.cell(i, 2, r["current"]); ws.cell(i, 3, r["previous"])
                ws.cell(i, 4, f'=IF(OR(B{i}="",C{i}=""),"",B{i}-C{i})')
                ws.cell(i, 5, r["unit"]); ws.cell(i, 6, r["numerator"]); ws.cell(i, 7, r["denominator"])
                ws.cell(i, 8, "; ".join(r["refs"]))
            else:
                ws.cell(i, 9, "line not found: " + ", ".join(r["missing"]))
        _widths(ws, [22, 14, 14, 12, 8, 18, 18, 50, 40])

    # ---- notes map
    if fs and fs.output.get("note_links"):
        ws = wb.create_sheet("Face to notes")
        _header(ws, 1, ["Statement", "Line", "Note cited", "Note sheets", "Status", "Agreed at", "Differences"])
        for i, l in enumerate(fs.output["note_links"], 2):
            ws.cell(i, 1, l["statement"]); ws.cell(i, 2, l["line"]); ws.cell(i, 3, l["note"])
            ws.cell(i, 4, "; ".join(l["note_sheets"])); ws.cell(i, 5, l["status"].replace("_", " "))
            ws.cell(i, 6, "; ".join(f"{s['where']} ({s['period']})" for s in l["supported_at"][:3]))
            ws.cell(i, 7, "; ".join(f"{d['where']}: {d['found']:,.2f} v {d['statement']:,.2f}" for d in l.get("discrepancies", [])))
            if l["status"] != "traced":
                ws.cell(i, 5).fill = FLAG
        _widths(ws, [14, 46, 10, 40, 14, 60, 50])

    # ---- investigation
    if investigation and investigation.output.get("cases"):
        ws = wb.create_sheet("Investigation")
        _header(ws, 1, ["Line", "Movement", "Movement %", "Driver", "Driver CY", "Driver PY", "Driver movement",
                        "Driver source", "Share of movement explained by top 3", "Missing evidence",
                        "Suggested procedure (for the auditor to decide)", "Status"])
        n = 2
        for case in investigation.output["cases"]:
            items = case["drivers"].get("items", []) or [{}]
            for j, item in enumerate(items[:6]):
                if j == 0:
                    ws.cell(n, 1, case["line"]).font = BOLD
                    ws.cell(n, 2, case["change"]).number_format = NUM
                    ws.cell(n, 3, None if case["pct"] is None else case["pct"] / 100).number_format = PCT
                    ws.cell(n, 9, None if case["share_explained_by_top_3"] is None else case["share_explained_by_top_3"] / 100).number_format = PCT
                    ws.cell(n, 10, "; ".join(case["missing_evidence"]))
                    ws.cell(n, 11, case["suggested_procedure"])
                    ws.cell(n, 12, case["status"])
                if item:
                    ws.cell(n, 4, item["label"]); ws.cell(n, 5, item["current"]).number_format = NUM
                    ws.cell(n, 6, item["previous"]).number_format = NUM
                    ws.cell(n, 7, f"=N(E{n})-N(F{n})").number_format = NUM
                    ws.cell(n, 8, item["where"])
                n += 1
        _widths(ws, [40, 14, 10, 40, 14, 14, 14, 36, 14, 36, 60, 10])

    # ---- data procedures
    if data_agent and data_agent.output.get("procedures"):
        ws = wb.create_sheet("Data procedures")
        _header(ws, 1, ["Agent", "Procedure", "Listing", "Rows", "Matter raised"])
        n = 2
        for p in data_agent.output["procedures"]:
            for text in p["findings"] or ["No matter raised."]:
                ws.cell(n, 1, p["agent"]); ws.cell(n, 2, p["title"]); ws.cell(n, 3, p["source"])
                ws.cell(n, 4, p["rows"]); ws.cell(n, 5, text)
                n += 1
        _widths(ws, [20, 40, 30, 8, 90])

    # ---- standards
    if standards and (standards.output.get("standards") or standards.output.get("audit")):
        ws = wb.create_sheet("Standards")
        _header(ws, 1, ["Area", "Topic", "Standard", "Source"])
        named = [(s["area"], s["topic"], s["standard"], s["source"]) for s in standards.output["standards"]]
        named += [(a["area"], a["title"], a["reference"], a["source"]) for a in standards.output.get("audit") or []]
        for i, about in enumerate(named, 2):
            for c, value in enumerate(about, 1):
                ws.cell(i, c, value)
        ws.cell(len(named) + 3, 1, standards.output["caveat"])
        _widths(ws, [40, 40, 16, 70])

    # ---- findings
    ws = wb.create_sheet("Findings")
    _header(ws, 1, ["#", "Agent", "Kind", "Severity", "Area", "Finding", "Detail", "References"])
    n = 2
    for r in results.values():
        for f in r.findings:
            for c, v in enumerate([n - 1, f.agent, f.kind, f.severity, f.area, f.title, f.detail, "; ".join(x for x in f.refs if x)], 1):
                ws.cell(n, c, v).alignment = Alignment(wrap_text=True, vertical="top")
            n += 1
    _widths(ws, [5, 18, 18, 9, 30, 44, 80, 50])

    # ---- summary
    understood = fs.output if fs else {}
    fw = understood.get("framework") or {}
    rows = [
        ("Working paper", "Financial statement analysis"),
        ("Entity", understood.get("entity", "")),
        ("Period", understood.get("period", "")),
        ("Prepared", f"{date.today():%d %b %Y} by GenesisAI (deterministic engines)"),
        ("Objective", request),
        ("Scope", "Face of the balance sheet and statement of profit and loss, the notes they cite, and the listings "
                  "provided."),
        ("Sources", "; ".join(sorted({s["source"] for s in understood.get("statements", [])})) or "see sheets"),
        ("Framework", f"{fw.get('framework') or 'not identified'} — {fw.get('confidence', '')} confidence"
                      + (f" ({fw.get('note')})" if fw.get("note") else "")),
        ("Currency and units", f"{(understood.get('currency') or {}).get('currency') or 'not stated'} — "
                               f"{(understood.get('currency') or {}).get('unit') or ''}"),
        ("Method", "Figures are read from the client's cells (each row shows its source cell). Movements, percentages "
                   "and shares are Excel formulas. Significance: movement at least the stated share of the base "
                   "and the stated percentage. Drivers are note rows that add up to the face figure."),
        ("Assumptions", "The first two period columns of each statement are the current and previous year."),
        ("Limitations", "Analytical procedures alone are not sufficient appropriate audit evidence. Explanations, "
                        "judgements and conclusions are for the auditor."),
    ]
    summary["A1"], summary["A1"].font = "GenesisAI working paper", Font(bold=True, size=14)
    for i, (k, v) in enumerate(rows, 3):
        summary.cell(i, 1, k).font = BOLD
        summary.cell(i, 2, v).alignment = Alignment(wrap_text=True, vertical="top")
    start = len(rows) + 5
    summary.cell(start, 1, "Agent").font = BOLD
    summary.cell(start, 2, "Status").font = BOLD
    summary.cell(start, 3, "Summary").font = BOLD
    for i, r in enumerate(results.values(), start + 1):
        summary.cell(i, 1, r.agent); summary.cell(i, 2, r.status.value); summary.cell(i, 3, r.summary)
    layout["status_rows"] = (start + 1, start + len(results))
    layout["review_cell"] = f"B{start + len(results) + 2}"
    summary.cell(start + len(results) + 2, 1, "Review status").font = BOLD
    summary[layout["review_cell"]] = "Not yet reviewed by the quality reviewer"
    _widths(summary, [22, 90, 80])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return layout


class WorkpaperAgent(Agent):
    name = "workpaper"
    role = "Prepares the editable working paper with live formulas and a source cell for every figure."
    capabilities = ("excel working paper", "formulas", "source references")

    def run(self, contract, context):
        path = Path(contract.inputs["path"])
        upstream = {k: v for k, v in context["results"].items() if k in contract.depends_on}
        layout = write(path, context, upstream, contract.objective)
        return AgentResult(contract.task_id, self.name, Status.COMPLETED, f"Working paper written: {path.name}",
                           {"path": str(path), "layout": layout})
