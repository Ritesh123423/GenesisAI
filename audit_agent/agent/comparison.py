"""Deterministic cross-document comparison. No model is involved.

Clauses are located by wording and quoted; values are the first matching date,
amount or period in the quoted text. Everything is a candidate for review, and
"not located" means the wording search found nothing, not that the document is
silent.
"""

from __future__ import annotations

import re
from typing import Any

from audit_agent.agent import retrieval
from audit_agent.tools.clause_candidates import clause_value

QUOTE_CHARS = 400


def default_items(documents: list[dict[str, Any]]) -> list[str]:
    kinds = {retrieval.document_kind(str((d.get("metadata") or {}).get("document_type") or "")) for d in documents}
    if "invoice" in kinds and "contract" not in kinds:
        return list(retrieval.INVOICE_ITEMS)
    return list(retrieval.CONTRACT_ITEMS) if "contract" in kinds else []


def _key(value: Any) -> str:
    if isinstance(value, list):
        return " & ".join(sorted(_key(v) for v in value))
    return re.sub(r"[^\w]+", " ", str(value or "").casefold().replace(",", "")).strip()


def _tables(document: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"name": table.get("name"), "headers": [str(h) for h in table.get("headers") or []],
             "rows": len(table.get("rows") or []), "source_location": table.get("source_location") or {}}
            for table in document.get("tables") or []]


def compare(entries: list[tuple[str, str, dict[str, Any]]], requested: list[str] | None = None) -> dict[str, Any]:
    """Compare ``(evidence_id, filename, document)`` entries item by item."""
    documents = [document for _, _, document in entries]
    keys = [key for key in (requested or default_items(documents)) if key in retrieval.ITEMS]
    passages = {evidence_id: retrieval.passages_from(document) for evidence_id, _, document in entries}
    rows: list[dict[str, Any]] = []
    for key in keys:
        item = retrieval.ITEMS[key]
        cells = []
        for evidence_id, filename, _ in entries:
            order = retrieval.rank(passages[evidence_id], item, "")
            if not order:
                cells.append({"evidence_id": evidence_id, "status": "not_located", "value": None, "citation": None})
                continue
            chosen = passages[evidence_id][order[0]]
            value = clause_value(key, chosen.text)
            cells.append({
                "evidence_id": evidence_id, "status": "located", "value": value,
                "other_passages": len(order) - 1,
                "citation": {"evidence_id": evidence_id, "filename": filename, **chosen.location(),
                             "quote": chosen.text[:QUOTE_CHARS]},
            })
        values = [_key(cell["value"]) for cell in cells if cell["value"]]
        if len(values) < len(cells) or len(values) < 2:
            outcome = "cannot_compare"
        else:
            outcome = "same" if len(set(values)) == 1 else "different"
        rows.append({"key": key, "label": item.label, "comparison": outcome, "entries": cells})

    table_view = [{"evidence_id": evidence_id, "filename": filename, "tables": _tables(document)}
                  for evidence_id, filename, document in entries]
    header_sets = [{h.strip().casefold() for t in view["tables"] for h in t["headers"]} for view in table_view]
    with_tables = [headers for headers in header_sets if headers]
    complete_rows = [{"evidence_id": evidence_id, "filename": filename,
                      "status": "included_full" if passages[evidence_id] else "unreadable",
                      "reason_code": None if passages[evidence_id] else "extraction_failed",
                      "passages_total": len(passages[evidence_id])} for evidence_id, filename, _ in entries]
    return {
        "mode": "deterministic", "review_required": True, "items": rows,
        "tables": {"documents": table_view,
                   "shared_columns": sorted(set.intersection(*with_tables)) if len(with_tables) > 1 else []},
        # "Full" means every passage was searched, not that every clause was understood.
        "coverage": {"complete": all(row["status"] == "included_full" for row in complete_rows),
                     "documents": complete_rows},
        "note": "Located by wording and quoted from the source. Confirm each item before relying on it.",
    }
