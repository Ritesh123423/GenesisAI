"""Read a generated file back and compare it with the report it should contain.

Returns a reason (string) when the file cannot be accepted, or None. These are
structural and content checks (the file opens, the title, sections, tables and
rows are there); they do not judge the numbers, which come from the engines.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from audit_agent.output.model import clean, limited, table_blocks

FULL_READBACK_ROWS = 200_000
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def verify(report: dict[str, Any], fmt: str, path: Path, rendered: dict[str, Any]) -> str | None:
    try:
        return {"xlsx": _xlsx, "docx": _docx, "pptx": _pptx, "pdf": _pdf, "md": _md, "txt": _txt, "csv": _csv}[fmt](report, path, rendered)
    except Exception as exc:  # a file that cannot be read back is not accepted
        return f"The file could not be read back ({type(exc).__name__}: {str(exc)[:160]})."


def _xlsx(report: dict[str, Any], path: Path, rendered: dict[str, Any]) -> str | None:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True)
    names = wb.sheetnames
    if "Summary" not in names or "Review" not in names:
        return "The workbook is missing its Summary or Review sheet."
    written = rendered["sheets"]
    if names != [w["sheet"] for w in written]:
        return "The workbook sheets differ from what was written."
    for item in written:
        if item["sheet"] in {"Summary", "Review"}:
            continue
        ws = wb[item["sheet"]]
        if item["rows"] > FULL_READBACK_ROWS:  # very large sheets: header and first rows only (documented limit)
            seen = sum(1 for _ in zip(range(50), ws.iter_rows(values_only=True)))
            if seen < 50:
                return f"Sheet '{item['sheet']}' is shorter than expected."
            continue
        filled = sum(1 for row in ws.iter_rows(values_only=True) if any(v not in (None, "") for v in row))
        if filled < item["rows"] + 1:  # the data rows plus the header row
            return f"Sheet '{item['sheet']}' holds {max(filled - 1, 0):,} data rows but {item['rows']:,} were written."
    for table_info, item in zip(rendered["expected_tables"], [w for w in written if w["sheet"] not in {"Summary", "Review"}]):
        if item["rows"] != min(table_info["rows"], 1_000_000 - 5):
            return f"Sheet '{item['sheet']}' holds {item['rows']:,} rows but the result has {table_info['rows']:,}."
    return None


def _docx(report: dict[str, Any], path: Path, rendered: dict[str, Any]) -> str | None:
    with zipfile.ZipFile(path) as package:
        root = ElementTree.fromstring(package.read("word/document.xml"))
        ElementTree.fromstring(package.read("word/styles.xml"))
        ElementTree.fromstring(package.read("word/footer1.xml"))
    text = " ".join(t.text or "" for t in root.iter(f"{_W}t"))
    if clean(report["title"]) not in text:
        return "The title is not in the document."
    tables = list(root.iter(f"{_W}tbl"))
    if len(tables) != rendered["tables"]:
        return f"The document has {len(tables)} tables but {rendered['tables']} were written."
    headings = [p for p in root.iter(f"{_W}p") if any(s.get(f"{_W}val") == "Heading1" for s in p.iter(f"{_W}pStyle"))]
    if len(headings) != len(report["sections"]) + 1:
        return "The section headings do not match the report."
    for block in table_blocks(report):
        rows, _ = limited(block["rows"], "docx", block.get("full", False))
        if rows and clean(rows[-1][0]) and clean(rows[-1][0]) not in text:
            return f"The last row of table '{block.get('caption') or 'results'}' is missing."
    return None


def _pptx(report: dict[str, Any], path: Path, rendered: dict[str, Any]) -> str | None:
    from pptx import Presentation

    prs = Presentation(str(path))
    if len(prs.slides) != rendered["slides"] or not len(prs.slides):
        return "The slide count does not match."
    first = " ".join(shape.text_frame.text for shape in prs.slides[0].shapes if shape.has_text_frame)
    if clean(report["title"])[:60] not in first:
        return "The title is not on the first slide."
    last = " ".join(shape.text_frame.text for shape in prs.slides[-1].shapes if shape.has_text_frame)
    if "Review" not in last:
        return "The review slide is missing."
    return None


def _pdf(report: dict[str, Any], path: Path, rendered: dict[str, Any]) -> str | None:
    data = path.read_bytes()
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        return "The PDF header or trailer is missing."
    count = re.search(rb"/Type /Pages /Kids \[[^\]]*\] /Count (\d+)", data)
    if not count or int(count.group(1)) != rendered["pages"] or data.count(b"/Type /Page ") != rendered["pages"]:
        return "The PDF page count does not match."
    probe = clean(report["title"])[:18].replace("₹", "INR ").encode("cp1252", errors="replace")
    if probe not in data:
        return "The title is not in the PDF text."
    startxref = int(re.search(rb"startxref\s+(\d+)", data).group(1))
    if data[startxref:startxref + 4] != b"xref":
        return "The PDF cross-reference table is misplaced."
    return None


def _md(report: dict[str, Any], path: Path, rendered: dict[str, Any]) -> str | None:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("# " + clean(report["title"])):
        return "The title is not at the top of the Markdown file."
    if len(re.findall(r"^## ", text, re.M)) != rendered["sections"]:
        return "The Markdown section headings do not match the report."
    if len(re.findall(r"^\|(?:---\|)+$", text, re.M)) != rendered["tables"]:
        return "The Markdown table count does not match the report."
    return None


def _txt(report: dict[str, Any], path: Path, rendered: dict[str, Any]) -> str | None:
    text = path.read_text(encoding="utf-8")
    if not text.startswith(clean(report["title"])):
        return "The title is not at the top of the text file."
    for sec in report["sections"]:
        if clean(sec["heading"]).upper() not in text:
            return f"The heading '{sec['heading']}' is missing from the text file."
    if "REVIEW" not in text:
        return "The review block is missing from the text file."
    return None


def _csv(report: dict[str, Any], path: Path, rendered: dict[str, Any]) -> str | None:
    import csv

    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle))
    if not rows or [c.lstrip("'") for c in rows[0]] != [clean(c) for c in rendered["columns"]]:
        return "The CSV header does not match the table."
    if len(rows) - 1 != rendered["rows"]:
        return f"The CSV holds {len(rows) - 1:,} rows but {rendered['rows']:,} were written."
    return None
