"""Lightweight local RAG (TF-IDF + keyword) over Audit & Reconciliation Playbooks."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from audit_agent.agent.knowledge import KnowledgeStore

DEFAULT_PLAYBOOKS: dict[str, str] = {
    "bank_vs_book_reconciliation.md": (
        "# Bank vs Book Reconciliation Playbook\n"
        "Use `multi_pass_reconcile` for standard bank-vs-book matching:\n"
        "1. Pass 1: Reference number\n"
        "2. Pass 2: Date + Amount\n"
        "3. Pass 3: Amount only\n"
        "Always export the result with `generate_excel_workpaper`."
    ),
    "three_way_po_invoice_grn.md": (
        "# 3-Way Match (PO vs Invoice vs Goods Receipt)\n"
        "Use `custom_reconcile` or `run_python_analysis` to match:\n"
        "1. PO Number across Purchase Orders, Invoices, and Goods Receipts.\n"
        "2. Compare ordered quantity vs received quantity vs invoiced quantity and unit price.\n"
        "3. Flag over-billing or unreceived goods."
    ),
    "gst_vat_tax_reconciliation.md": (
        "# GST / VAT / Tax Return vs General Ledger Reconciliation\n"
        "Use `custom_reconcile` with `keys: ['invoice_id']` or `keys: ['vendor', 'date']` "
        "and `amount_tolerance: 1.0` to compare tax portal filings against GL tax accounts."
    ),
    "ap_aging_and_duplicate_payments.md": (
        "# Accounts Payable Aging & Duplicate Payment Audit\n"
        "1. Parse and clean AP ledger (`parse_tabular_file` -> `clean_dataset`).\n"
        "2. Run `detect_duplicates` on `['invoice_id']` and on `['vendor', 'amount']`.\n"
        "3. Run `detect_anomalies` for Z-score outliers, weekend postings, and Benford's Law."
    ),
}


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_]{2,}", text.lower())


class LocalAuditRAG:
    """Zero-dependency TF-IDF RAG over markdown/text playbooks and EXPERIENCE.md."""

    def __init__(self, knowledge_dir: str | Path = "./knowledge_base", database_path: str | Path | None = None) -> None:
        self.knowledge_dir = Path(knowledge_dir).expanduser().resolve()
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)
        self.knowledge = KnowledgeStore(database_path or (self.knowledge_dir / ".knowledge.sqlite3"))
        for fname, content in DEFAULT_PLAYBOOKS.items():
            target = self.knowledge_dir / fname
            if not target.exists():
                target.write_text(content, encoding="utf-8")

    def _load_chunks(self) -> list[dict[str, str]]:
        chunks: list[dict[str, str]] = []
        for path in sorted(self.knowledge_dir.rglob("*")):
            if path.is_file() and path.suffix.lower() in {".md", ".txt"}:
                text = path.read_text(encoding="utf-8", errors="replace").strip()
                if text:
                    chunks.append({"source": path.name, "text": text})
        return chunks

    def retrieve(self, query: str, top_k: int = 2, engagement_id: str | None = None) -> list[dict[str, Any]]:
        chunks = self._load_chunks()
        if not chunks:
            return []
        q_tokens = _tokenize(query)
        if not q_tokens:
            return []

        doc_tokens = [_tokenize(c["text"]) for c in chunks]
        n_docs = len(doc_tokens)
        df: Counter[str] = Counter()
        for toks in doc_tokens:
            for t in set(toks):
                df[t] += 1

        scored: list[tuple[float, dict[str, str]]] = []
        for chunk, toks in zip(chunks, doc_tokens):
            tf = Counter(toks)
            score = 0.0
            for qt in q_tokens:
                if tf[qt] > 0:
                    idf = math.log((n_docs + 1) / (df[qt] + 1)) + 1.0
                    score += (tf[qt] / max(len(toks), 1)) * idf
            if score > 0:
                scored.append((round(score, 4), chunk))

        scored.sort(key=lambda x: x[0], reverse=True)
        legacy = [{"source": c["source"], "score": s, "text": c["text"], "status": "LEGACY"}
                  for s, c in scored[:top_k]]
        try:
            approved = self.knowledge.list(query=query, status="APPROVED", engagement_id=engagement_id, limit=top_k)
        except Exception:
            approved = []
        # Keep legacy playbooks in the established retrieval flow; structured
        # records enter that flow only after explicit approval.
        structured = []
        for record in approved:
            self.knowledge.log_usage(record["id"], query)
            structured.append({"source": f"knowledge:{record['id']}", "score": 1.0,
                               "text": f"[{record['category']}] {record['title']}\n{record['content']}",
                               "status": record["status"], "record_id": record["id"]})
        return (structured + legacy)[:top_k]
