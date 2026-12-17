"""Harness²-inspired Prompt Clarity & Experience Library for AuditAgent.

Adapts Google Research's Harness² concepts (structured harness components,
task-level plan clarity, and persistent EXPERIENCE.md lessons) for local
Ollama models like qwen2.5:3b.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any


from audit_agent.agent.rag import LocalAuditRAG


class Harness2ClarityEngine:
    """Clarifies any user prompt into an explicit tool plan + maintains EXPERIENCE.md + RAG."""

    def __init__(
        self,
        experience_path: str | Path = "./audit_output/EXPERIENCE.md",
        knowledge_dir: str | Path = "./knowledge_base",
        knowledge_db_path: str | Path | None = None,
    ) -> None:
        self.experience_path = Path(experience_path).expanduser().resolve()
        self.rag = LocalAuditRAG(knowledge_dir, knowledge_db_path or (self.experience_path.parent / "knowledge.sqlite3"))
        self.experience_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.experience_path.exists():
            self.experience_path.write_text(
                "# AuditAgent Experience Library (Harness²)\n\n"
                "- Always resolve filenames against the active workspace directory.\n"
                "- Run `clean_dataset` after `parse_tabular_file` before running anomaly or duplicate checks.\n"
                "- Use `multi_pass_reconcile` for bank-vs-book matching and review the Queries sheet for multi-signal candidates.\n"
                "- When Excel or PDF output is requested, call `generate_excel_workpaper` or `generate_pdf_report` and return `download_url`.\n",
                encoding="utf-8",
            )

    def read_lessons(self, max_lines: int = 12) -> list[str]:
        if not self.experience_path.exists():
            return []
        lines = [
            ln.strip()
            for ln in self.experience_path.read_text(encoding="utf-8").splitlines()
            if ln.strip().startswith("- ")
        ]
        return lines[-max_lines:]

    def record_lesson(self, lesson: str) -> None:
        clean = lesson.strip()
        if not clean:
            return
        existing = self.read_lessons(max_lines=100)
        bullet = f"- {clean}"
        if bullet in existing:
            return
        with self.experience_path.open("a", encoding="utf-8") as handle:
            handle.write(f"- [{datetime.now(tz=timezone.utc).strftime('%Y-%m-%d')}] {clean}\n")

    def clarify_prompt(
        self,
        raw_prompt: str,
        workspace_dir: Path,
        available_files: list[str],
        attached_files: list[str] | None = None,
        engagement_id: str | None = None,
    ) -> dict[str, Any]:
        """Transform any free-form user prompt into a crisp, unambiguous execution brief."""
        lower = raw_prompt.lower()
        target_files = list(attached_files or [])
        if not target_files:
            for fname in available_files:
                stem = fname.lower().replace("_", " ").rsplit(".", 1)[0]
                if fname.lower() in lower or stem in lower:
                    target_files.append(fname)

        plan_steps: list[str] = []
        if any(f.lower().endswith(".pdf") for f in target_files) or "pdf" in lower:
            plan_steps.append("read_pdf")
        if any(k in lower for k in ("reconcil", "bank vs", "book vs", "match", "compare")):
            plan_steps.extend(["parse_tabular_file", "clean_dataset", "multi_pass_reconcile"])
        else:
            if any(k in lower for k in ("collect", "folder", "workspace", "all files")):
                plan_steps.append("collect_evidence")
            if target_files or any(k in lower for k in ("csv", "excel", "xlsx", "ledger", "data", "table")):
                plan_steps.extend(["parse_tabular_file", "clean_dataset"])
            if any(k in lower for k in ("duplicate", "double")):
                plan_steps.append("detect_duplicates")
            if any(k in lower for k in ("anomal", "outlier", "benford", "fraud", "weekend", "profile")):
                plan_steps.append("detect_anomalies")
            if "sample" in lower:
                plan_steps.append("audit_sample")

        if any(k in lower for k in ("excel", "xlsx", "spreadsheet", "formula")):
            plan_steps.append("generate_excel_workpaper")
        if "pdf report" in lower or ("pdf" in lower and any(k in lower for k in ("generate", "export", "report", "download"))):
            plan_steps.append("generate_pdf_report")
        if any(k in lower for k in ("memo", "audit report", "markdown")) and "generate_excel_workpaper" not in plan_steps:
            plan_steps.append("generate_audit_report")

        # Deduplicate preserving order
        seen: set[str] = set()
        ordered_tools = [t for t in plan_steps if not (t in seen or seen.add(t))]

        lessons = self.read_lessons(max_lines=6)
        rag_hits = self.rag.retrieve(raw_prompt, top_k=2, engagement_id=engagement_id)
        rag_block = "\n  ".join(f"[{h['source']}] {h['text']}" for h in rag_hits) if rag_hits else "none"
        structured_prompt = "\n".join([
            f"[Harness² Clarity Brief]",
            f"- Workspace: {workspace_dir}",
            f"- Available Files: {', '.join(available_files) if available_files else 'none'}",
            f"- Target Files: {', '.join(target_files) if target_files else 'auto-select from workspace'}",
            f"- Recommended Tool Sequence: {' -> '.join(ordered_tools) if ordered_tools else 'collect_evidence -> analyze -> summarize'}",
            f"- Relevant Audit Playbooks (RAG):\n  {rag_block}",
            f"- Experience Lessons:\n  " + "\n  ".join(lessons),
            "",
            f"User Request: {raw_prompt}",
        ])
        return {
            "target_files": target_files,
            "recommended_tools": ordered_tools,
            "lessons_applied": len(lessons),
            "rag_sources": [h["source"] for h in rag_hits],
            "structured_prompt": structured_prompt,
        }
