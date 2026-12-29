"""Lightweight local search over the audit playbooks and the approved records, ranked together by BM25."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from audit_agent.agent.knowledge import KnowledgeStore, telling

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


def bm25(query: str, texts: list[str], k: float = 1.2, b: float = 0.75) -> list[float]:
    """How well each text answers the query, from 0 (shares no telling word) towards 1 (is full of every one of them).
    The usual BM25, divided by the most a text could reach with this query, so scores of different kinds of text compare."""
    docs = [Counter(_tokenize(t)) for t in texts]
    asked = list(dict.fromkeys(_tokenize(" ".join(telling(query)))))
    if not docs or not asked:
        return [0.0] * len(docs)
    lengths = [sum(d.values()) for d in docs]
    average = sum(lengths) / len(lengths) or 1.0
    weight = {}
    for word in asked:
        having = sum(1 for d in docs if d[word])
        weight[word] = math.log(1 + (len(docs) - having + 0.5) / (having + 0.5))
    most = sum(weight.values()) * (k + 1)
    return [round(sum(weight[w] * d[w] * (k + 1) / (d[w] + k * (1 - b + b * n / average)) for w in asked if d[w]) / most, 4)
            for d, n in zip(docs, lengths)]


class LocalAuditRAG:
    """Zero-dependency search over markdown/text playbooks and the approved records of the knowledge store."""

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
        """The best passages for a query, playbooks and approved records ranked on one scale. A record enters only after approval;
        being approved does not put it before a playbook that answers the question better."""
        hits: list[dict[str, Any]] = [{"source": c["source"], "text": c["text"], "status": "LEGACY"} for c in self._load_chunks()]
        try:
            approved = self.knowledge.list(query=query, status="APPROVED", engagement_id=engagement_id, limit=max(20, top_k))
        except Exception:
            approved = []
        hits += [{"source": f"knowledge:{r['id']}", "text": f"[{r['category']}] {r['title']}\n{r['content']}",
                  "status": r["status"], "record_id": r["id"]} for r in approved]
        for hit, score in zip(hits, bm25(query, [h["text"] for h in hits])):
            hit["score"] = score
        found = sorted((h for h in hits if h["score"] > 0), key=lambda h: (-h["score"], h["status"] == "LEGACY"))[:top_k]
        for hit in found:
            if hit.get("record_id"):
                self.knowledge.log_usage(hit["record_id"], query)
        return found
