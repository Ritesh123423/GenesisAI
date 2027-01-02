"""ReAct agentic loop and automated end-to-end audit pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from audit_agent.agent import context_budget, events
from audit_agent.agent.audit_trail import AuditTrailLogger
from audit_agent.agent.ollama_client import OllamaClient, extract_tool_calls
from audit_agent.agent.prompts import AUDIT_SYSTEM_PROMPT
from audit_agent.tools.registry import AuditToolRegistry


class AuditAgent:
    """Agentic AI orchestrator using local Ollama (Qwen 2.5 3B) + AuditToolRegistry."""

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        workspace_dir: str | Path = "./sample_audit_data",
        trail_path: str | Path = "./audit_output/audit_trail.jsonl",
        max_steps: int = 12,
        on_step: Callable[[str], None] | None = None,
    ) -> None:
        self.client = OllamaClient(model=model, base_url=base_url)
        self.registry = AuditToolRegistry(workspace_dir=workspace_dir, output_dir=Path(trail_path).expanduser().resolve().parent)
        self.client.files = lambda: any(p.is_file() and not p.name.startswith(".") for p in self.registry.workspace_dir.rglob("*"))
        self.trail = AuditTrailLogger(trail_path)
        self.max_steps = max_steps
        self.on_step = on_step or (lambda msg: print(msg))
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": AUDIT_SYSTEM_PROMPT}]
        self.budget_reports: list[dict[str, Any]] = []

    def reset(self) -> None:
        """Reset short-term conversation memory while preserving loaded datasets."""
        self.messages = [{"role": "system", "content": AUDIT_SYSTEM_PROMPT}]

    def run_turn(self, user_prompt: str, on_event: Callable[[str, dict[str, Any]], None] | None = None) -> str:
        """Execute one user request through the multi-step Perceive->Act->Observe loop."""
        def notify(event: str, payload: dict[str, Any]) -> None:
            if on_event:
                on_event(event, payload)

        self.messages.append({"role": "user", "content": user_prompt})
        self.trail.log("user_prompt", {"content": user_prompt})

        tools = self.registry.ollama_tools()
        self.budget_reports = []
        for step in range(1, self.max_steps + 1):
            notify("status", {"step": step, "message": f"Thinking (step {step})...", "phase": "model"})
            response, report = context_budget.budgeted_chat(self.client, self.messages, tools)
            self.budget_reports.append(report)
            message = response.get("message", {})
            tool_calls = extract_tool_calls(response)

            if not tool_calls:
                answer = (message.get("content") or "").strip()
                self.messages.append({"role": "assistant", "content": answer})
                self.trail.log("assistant_final", {"step": step, "content": answer})
                return answer

            self.messages.append(
                {
                    "role": "assistant",
                    "content": message.get("content") or "",
                    "tool_calls": [
                        {"type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}}
                        for tc in tool_calls
                    ],
                }
            )

            for tc in tool_calls:
                name = tc["name"]
                args = tc["arguments"]
                self.on_step(f"  [Step {step}] Running `{name}` with {json.dumps(args, default=str)}")
                notify("tool_start", {"step": step, "tool": name, "arguments": args})
                result = self.registry.execute(name, args)
                self.trail.log("tool_call", {"step": step, "tool": name, "arguments": args, "ok": result.get("ok")})
                notify("tool_result", events.tool_result(step, name, args, result))
                window = int(getattr(self.client, "num_ctx", 4096))
                content, _ = context_budget.fit_json(result, context_budget.input_budget(window) // 2)
                self.messages.append({"role": "tool", "name": name, "content": content})

        fallback = "Reached maximum reasoning steps. Please review the audit trail or narrow the request."
        self.trail.log("max_steps_reached", {"max_steps": self.max_steps})
        return fallback


def run_automated_audit(input_dir: str, output_dir: str = "./audit_output") -> dict[str, Any]:
    """Run a deterministic end-to-end audit pipeline (collect -> read PDF -> parse -> clean -> analyze -> report).

    Works offline without requiring an LLM call, while logging every step to the audit trail.
    """
    # The requested audit directory is the deliberate workspace boundary for
    # this trusted deterministic pipeline; model tool calls remain confined to
    # their configured registry workspace.
    registry = AuditToolRegistry(workspace_dir=input_dir, output_dir=output_dir)
    trail = AuditTrailLogger(Path(output_dir) / "audit_trail.jsonl")

    collected = registry.execute("collect_evidence", {"directory": input_dir, "recursive": True})["data"]
    trail.log("auto_collect", {"total_files": collected.get("total_files", 0)})

    findings: list[dict[str, Any]] = []
    evidence_names: list[str] = []
    cleaned_datasets: list[str] = []

    for item in collected.get("files", []):
        evidence_names.append(item["relative_path"])
        ext = item["extension"]
        if ext == ".pdf":
            pdf_res = registry.execute("read_pdf", {"path": item["path"]})["data"]
            fields = pdf_res.get("extracted_fields", {})
            if not pdf_res.get("full_text"):
                findings.append({
                    "title": f"Unreadable or empty PDF: {item['name']}",
                    "severity": "Low",
                    "description": "No text could be extracted from this PDF.",
                    "evidence": item["path"],
                    "recommendation": "Verify whether the PDF is scanned and requires OCR.",
                })
            else:
                trail.log("auto_pdf_read", {"file": item["name"], "fields": fields})

        elif ext in {".csv", ".tsv", ".xlsx", ".json", ".jsonl"}:
            ds_name = Path(item["name"]).stem
            parse_res = registry.execute("parse_tabular_file", {"path": item["path"], "dataset_name": ds_name})["data"]
            if "error" in parse_res:
                continue

            clean_res = registry.execute("clean_dataset", {"dataset_name": ds_name})["data"]
            clean_name = clean_res["cleaned_dataset_name"]
            cleaned_datasets.append(clean_name)
            qr = clean_res["quality_report"]

            if qr["exact_duplicates_removed"] > 0 or qr["numeric_parse_failures"] > 0:
                findings.append({
                    "title": f"Data Quality Issues in {item['name']}",
                    "severity": "Medium",
                    "description": (
                        f"Removed {qr['exact_duplicates_removed']} exact duplicates; "
                        f"encountered {qr['numeric_parse_failures']} numeric parse failures."
                    ),
                    "evidence": f"Dataset `{clean_name}` ({qr['rows_in']} rows -> {qr['rows_out']} rows)",
                    "recommendation": "Enforce input validation and unique constraints at source.",
                })

            # Check anomalies if an amount-like column exists
            cols = list(registry.datasets[clean_name][0].keys()) if registry.datasets[clean_name] else []
            amount_col = next((c for c in cols if any(t in c for t in ("amount", "total", "debit", "balance"))), None)
            date_col = next((c for c in cols if "date" in c), None)

            if amount_col:
                anom = registry.execute(
                    "detect_anomalies",
                    {"dataset_name": clean_name, "amount_field": amount_col, "date_field": date_col},
                )["data"]
                if anom.get("outliers"):
                    findings.append({
                        "title": f"Statistical Amount Outliers in {item['name']}",
                        "severity": "High",
                        "description": f"Detected {len(anom['outliers'])} transaction(s) with |Z-score| >= 2.0.",
                        "evidence": json.dumps(anom["outliers"][:3], default=str),
                        "recommendation": "Inspect high-value outliers against approved contracts and invoices.",
                    })
                if anom.get("weekend_postings"):
                    findings.append({
                        "title": f"Weekend Postings Detected in {item['name']}",
                        "severity": "Medium",
                        "description": f"Found {len(anom['weekend_postings'])} transaction(s) posted on Saturday/Sunday.",
                        "evidence": json.dumps(anom["weekend_postings"][:3], default=str),
                        "recommendation": "Verify authorization for out-of-hours / weekend postings.",
                    })

            # Check invoice/id duplicates if an id column exists
            id_col = next((c for c in cols if "invoice" in c or c.endswith("_id")), None)
            if id_col:
                dups = registry.execute("detect_duplicates", {"dataset_name": clean_name, "key_fields": [id_col]})["data"]
                if dups.get("duplicate_group_count", 0) > 0:
                    findings.append({
                        "title": f"Duplicate '{id_col}' Values in {item['name']}",
                        "severity": "High",
                        "description": f"Found {dups['duplicate_group_count']} duplicate key group(s) on `{id_col}`.",
                        "evidence": json.dumps(dups["duplicates"][:3], default=str),
                        "recommendation": "Investigate potential duplicate payments or double-posted entries.",
                    })

    report = registry.execute(
        "generate_audit_report",
        {
            "title": "Automated Audit Workpaper & Findings Report",
            "scope": f"Evidence directory: {input_dir}",
            "summary": f"Examined {len(evidence_names)} evidence file(s) across {len(cleaned_datasets)} cleaned dataset(s).",
            "findings": findings,
            "output_dir": output_dir,
            "evidence_files": evidence_names,
        },
    )["data"]

    return {"collected_files": len(evidence_names), "findings_count": len(findings), "report": report}
