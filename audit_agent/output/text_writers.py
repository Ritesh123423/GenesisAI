"""Plain-text formats from the report model: Markdown, TXT and CSV."""

from __future__ import annotations

import csv
import textwrap
from pathlib import Path
from typing import Any, Callable, Iterable

from audit_agent.output.model import clean, limited, primary_table
from audit_agent.tools.workbook import _csv_safe


def _cell(value: Any) -> str:
    return clean(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_md(report: dict[str, Any], path: Path) -> dict[str, Any]:
    out = [f"# {clean(report['title'])}", "", f"> **{report['status']}**", ""]
    for label, value in (("Task", report["task"]), ("Engagement", report["engagement"]), ("Generated", report["generated_at"]),
                         ("Requested by", report["requested_by"])):
        if clean(value):
            out.append(f"**{label}:** {clean(value)}  ")
    out.append("")
    tables = 0

    def grid(columns: list[str], rows: list[list[Any]]) -> None:
        nonlocal tables
        out.append("| " + " | ".join(_cell(c) for c in columns) + " |")
        out.append("|" + "|".join("---" for _ in columns) + "|")
        for row in rows:
            out.append("| " + " | ".join(_cell(row[i]) if i < len(row) else "" for i in range(len(columns))) + " |")
        tables += 1
        out.append("")
    for sec in report["sections"]:
        out += [f"## {clean(sec['heading'])}", ""]
        for block in sec["blocks"]:
            kind = block["type"]
            if kind == "paragraph":
                out += [clean(block["text"]), ""]
            elif kind == "bullets":
                out += [f"- {clean(i)}" for i in block["items"]] + [""]
            elif kind == "caveat":
                out += [f"> *{clean(block['text'])}*", ""]
            elif kind == "keyvalue":
                grid(["Item", "Detail"], block["rows"])
            elif kind == "table":
                rows, note = limited(block["rows"], "md")
                if block.get("caption"):
                    out += [f"**{clean(block['caption'])}**", ""]
                grid(block["columns"], rows)
                extra = " ".join(x for x in (block.get("note"), note) if x)
                if extra:
                    out += [f"*{extra}*", ""]
    out += ["## Review", ""]
    grid(["Item", "Detail"], report["review"])
    path.write_text("\n".join(out), encoding="utf-8")
    return {"sections": len(report["sections"]) + 1, "tables": tables}


def _text_table(columns: list[str], rows: list[list[Any]], width: int = 100) -> list[str]:
    columns = [clean(c) for c in columns]
    cells = [[clean(c) for c in columns]] + [[clean(r[i]) if i < len(r) else "" for i in range(len(columns))] for r in rows]
    natural = [min(40, max(len(row[i]) for row in cells) or 1) for i in range(len(columns))]
    scale = min(1.0, (width - 3 * len(columns)) / max(1, sum(natural)))
    sizes = [max(6, int(n * scale)) for n in natural]
    lines: list[str] = []
    for number, row in enumerate(cells):
        wrapped = [textwrap.wrap(row[i], sizes[i], break_long_words=True) or [""] for i in range(len(columns))]
        for k in range(max(len(w) for w in wrapped)):
            lines.append("  ".join((w[k] if k < len(w) else "").ljust(sizes[i]) for i, w in enumerate(wrapped)).rstrip())
        if number == 0:
            lines.append("  ".join("-" * s for s in sizes))
    return lines


def render_txt(report: dict[str, Any], path: Path) -> dict[str, Any]:
    out = [clean(report["title"]), "=" * min(len(clean(report["title"])), 100), report["status"], ""]
    for label, value in (("Task", report["task"]), ("Engagement", report["engagement"]), ("Generated", report["generated_at"]),
                         ("Requested by", report["requested_by"])):
        if clean(value):
            out += textwrap.wrap(f"{label}: {clean(value)}", 100)
    out.append("")
    tables = 0
    for sec in report["sections"]:
        out += [clean(sec["heading"]).upper(), "-" * min(len(clean(sec["heading"])), 100), ""]
        for block in sec["blocks"]:
            kind = block["type"]
            if kind == "paragraph":
                out += textwrap.wrap(clean(block["text"]), 100) + [""]
            elif kind == "bullets":
                for item in block["items"]:
                    out += textwrap.wrap(clean(item), 98, initial_indent="- ", subsequent_indent="  ")
                out.append("")
            elif kind == "caveat":
                out += textwrap.wrap("NOTE: " + clean(block["text"]), 100) + [""]
            elif kind == "keyvalue":
                out += _text_table(["Item", "Detail"], block["rows"]) + [""]
                tables += 1
            elif kind == "table":
                rows, note = limited(block["rows"], "txt")
                if block.get("caption"):
                    out.append(clean(block["caption"]))
                out += _text_table(block["columns"], rows)
                extra = " ".join(x for x in (block.get("note"), note) if x)
                out += ([extra] if extra else []) + [""]
                tables += 1
    out += ["REVIEW", "------", ""] + _text_table(["Item", "Detail"], report["review"]) + [""]
    path.write_text("\n".join(out), encoding="utf-8")
    return {"sections": len(report["sections"]) + 1, "tables": tables + 1}


def render_csv(report: dict[str, Any], path: Path, content: str | None = None,
               stream_rows: Callable[[str], Iterable[list[Any]]] | None = None) -> dict[str, Any]:
    block = primary_table(report, content)
    if block is None:
        raise ValueError("This report has no table, so there is nothing to put in a CSV file. Ask for Excel, Word or text instead.")
    rows: Iterable[list[Any]] = stream_rows(block["dataset_id"]) if block.get("dataset_id") and stream_rows else block["rows"]
    count = 0
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([_csv_safe(c) for c in block["columns"]])
        for row in rows:
            writer.writerow([_csv_safe(clean(v) if v is not None else "") if not isinstance(v, (int, float)) else v for v in row])
            count += 1
    return {"rows": count, "columns": block["columns"], "caption": block.get("caption") or "table"}
