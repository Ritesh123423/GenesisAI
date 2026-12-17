"""Excel writer: a Summary sheet, one sheet per result table (streamed), and a Review sheet.

Built on ``tools.workbook.write_workbook`` (write-only openpyxl, text stays text, so no formula injection).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable

from audit_agent.output.model import clean, table_blocks
from audit_agent.tools import workbook


def render_xlsx(report: dict[str, Any], path: Path, stream_rows: Callable[[str], Iterable[list[Any]]] | None = None) -> dict[str, Any]:
    summary: list[list[Any]] = [["Task", report["task"]], ["Engagement", report["engagement"]], ["Generated", report["generated_at"]],
                                ["Requested by", report["requested_by"]], ["Status", report["status"]], ["", ""]]
    for sec in report["sections"]:
        summary.append([sec["heading"], ""])
        for block in sec["blocks"]:
            kind = block["type"]
            if kind == "paragraph":
                summary.append(["", block["text"]])
            elif kind == "bullets":
                summary += [["", "- " + item] for item in block["items"]]
            elif kind == "keyvalue":
                summary += [[k, v] for k, v in block["rows"]]
            elif kind == "caveat":
                summary.append(["Caveat", block["text"]])
            elif kind == "table":
                summary.append(["", f"Table: {block.get('caption') or 'results'} ({block['total_rows']:,} rows) - see its own sheet"])
        summary.append(["", ""])
    sheets: list[dict[str, Any]] = [{"name": "Summary", "columns": ["Item", "Detail"], "rows": summary,
                                     "notes": [report["title"]], "widths": [28, 120]}]
    expected: list[dict[str, Any]] = []
    for number, block in enumerate(table_blocks(report), 1):
        name = clean(block.get("caption")) or f"Table {number}"
        notes = [name, f"{block['total_rows']:,} rows." + (f" {block['note']}" if block.get("note") else "")]
        rows: Iterable[list[Any]] = stream_rows(block["dataset_id"]) if block.get("dataset_id") and stream_rows else block["rows"]
        sheets.append({"name": name, "columns": block["columns"], "rows": rows, "notes": notes,
                       "widths": [min(70, max(14, len(str(c)) + 8, *(len(clean(r[i])) + 2 for r in block["rows"][:40] if i < len(r))))
                                  for i, c in enumerate(block["columns"])]})
        expected.append({"caption": name, "rows": block["total_rows"]})
    sheets.append({"name": "Review", "columns": ["Item", "Detail"], "rows": report["review"],
                   "notes": ["Review and sign-off (left blank for the reviewer)"], "widths": [28, 60]})
    result = workbook.write_workbook(path, sheets, report["title"])
    return {"sheets": result["sheets"], "expected_tables": expected}
