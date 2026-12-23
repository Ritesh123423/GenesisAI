"""The neutral report model. JSON-safe except table blocks that name a dataset to stream from.

Blocks: ``paragraph {text}``, ``bullets {items}``, ``keyvalue {rows: [[k, v]]}``,
``table {caption, columns, rows, total_rows, note, dataset_id?}``, ``caveat {text}``.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

DRAFT_STATUS = "DRAFT - prepared by GenesisAI; not reviewed or approved"
RECON_CAUTION = ("The reconciliation engine has not yet had an independent accuracy assessment. Review candidates are not "
                 "confirmed matches. Check the results against the source records before relying on them.")
GENERAL_CAUTION = ("This is an automated draft built from the results listed above and the attached evidence. A reviewer must "
                   "check it against the source records before it is used or filed.")
TABLE_LIMITS = {"xlsx": 1_000_000, "docx": 50, "pdf": 50, "pptx": 10, "md": 200, "txt": 100, "csv": 1_000_000}
FULL_TABLE_ROWS = 600
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def clean(value: Any) -> str:
    """Display text for any cell: no control characters, exact decimals, ISO dates."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        text = format(value, "f")
    elif isinstance(value, float):
        text = repr(value) if type(value) is float else str(value)  # a formatted money value prints itself
    else:
        text = str(value)
    return _CONTROL.sub("", text).strip()


def table(columns: list[str], rows: list[list[Any]], caption: str = "", total_rows: int | None = None,
          dataset_id: str | None = None, note: str = "") -> dict[str, Any]:
    block: dict[str, Any] = {"type": "table", "caption": caption, "columns": [clean(c) for c in columns],
                             "rows": rows, "total_rows": len(rows) if total_rows is None else total_rows, "note": note}
    if dataset_id:
        block["dataset_id"] = dataset_id
    return block


def section(heading: str, *blocks: dict[str, Any]) -> dict[str, Any]:
    return {"heading": heading, "blocks": [b for b in blocks if b]}


def paragraph(text: str) -> dict[str, Any] | None:
    return {"type": "paragraph", "text": text} if clean(text) else None


def bullets(items: list[str]) -> dict[str, Any] | None:
    items = [i for i in items if clean(i)]
    return {"type": "bullets", "items": items} if items else None


def keyvalue(rows: list[list[Any]]) -> dict[str, Any] | None:
    return {"type": "keyvalue", "rows": [[clean(k), clean(v)] for k, v in rows]} if rows else None


def caveat(text: str) -> dict[str, Any]:
    return {"type": "caveat", "text": text}


def new_report(title: str, task: str, engagement: str, requested_by: str, evidence_ids: list[str]) -> dict[str, Any]:
    return {
        "title": clean(title)[:150] or "GenesisAI report", "task": clean(task)[:500], "engagement": clean(engagement),
        "generated_at": datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "requested_by": clean(requested_by),
        "status": DRAFT_STATUS, "evidence_ids": list(evidence_ids), "sections": [],
        "review": [["Prepared by", "GenesisAI (automated draft)"], ["Requested by", clean(requested_by) or "not recorded"],
                   ["Reviewed by", ""], ["Date reviewed", ""], ["Reviewer conclusion", ""], ["Approval status", "Not approved"]],
    }


def limited(rows: list[list[Any]], fmt: str, full: bool = False) -> tuple[list[list[Any]], str]:
    """Rows allowed in a format and the sentence that says what was left out."""
    limit = TABLE_LIMITS[fmt]
    if full and fmt in {"docx", "pdf"}:
        limit = FULL_TABLE_ROWS  # a clause register is the deliverable itself, so it is not cut short
    if len(rows) <= limit:
        return rows, ""
    return rows[:limit], f"Showing {limit:,} of {len(rows):,} rows. The full table is in the Excel file or the dataset."


def table_blocks(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [b for s in report["sections"] for b in s["blocks"] if b["type"] == "table"]


def slug(text: str, default: str = "report") -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()[:60] or default


def tagged(block: dict[str, Any] | None, tag: str) -> dict[str, Any] | None:
    """Mark a block as ``narrative`` (prose), ``matrix`` (the table form of the same facts) or ``findings`` (items needing attention)."""
    if block is not None:
        block["tag"] = tag
    return block


def shape(report: dict[str, Any], style: str, content: str | None) -> dict[str, Any]:
    """The part of a report a particular file should carry, chosen by how the user asked for it.

    Untagged blocks (results, evidence, caveats, review) are always kept. Narrative paragraphs go to prose and brief
    files, the matrix goes to table files, findings to a findings request, and a workpaper keeps everything.
    """
    def keep(block: dict[str, Any]) -> bool:
        tag = block.get("tag")
        if tag is None or content == "workpaper":
            return True
        if content == "findings":
            return tag == "findings"
        if content == "matrix":
            return tag == "matrix"
        if tag == "narrative":
            return style in {"prose", "brief"}
        if tag == "matrix":
            return style == "table"
        return False  # findings only when asked for
    shaped = dict(report)
    shaped["sections"] = []
    for sec in report["sections"]:
        blocks = [b for b in sec["blocks"] if keep(b)]
        if blocks or not any(b.get("tag") for b in sec["blocks"]):
            shaped["sections"].append({**sec, "blocks": blocks})
    return shaped


def primary_table(report: dict[str, Any], content: str | None) -> dict[str, Any] | None:
    """The table a CSV file carries: the one that matches the request, else the first result table (a key-value block counts)."""
    blocks = [b for s in report["sections"] for b in s["blocks"] if b["type"] in {"table", "keyvalue"}]
    for wanted in ({"matrix": "matrix", "findings": "findings"}.get(content or ""),):
        match = next((b for b in blocks if wanted and b.get("tag") == wanted), None)
        if match:
            return match
    if content == "findings":  # no tagged findings: a table that is about issues, exceptions or unmatched items
        named = next((b for b in blocks if re.search(r"issue|finding|exception|unmatched", clean(b.get("caption")), re.I)), None)
        if named:
            return named
    evidence = ("Evidence used", "Datasets")
    results = [b for b in blocks if b.get("caption") not in evidence] or blocks
    first = results[0] if results else None
    if first and first["type"] == "keyvalue":
        return {"type": "table", "caption": "Details", "columns": ["Item", "Detail"], "rows": first["rows"], "total_rows": len(first["rows"]), "note": ""}
    return first
