"""PowerPoint writer on python-pptx (already a project dependency): one slide per report section."""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any

from audit_agent.output.model import clean

MAX_SLIDES = 24
MAX_TEXT = 6
MAX_COLS = 6


def _short(text: str, n: int) -> str:
    text = clean(text)
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def render_pptx(report: dict[str, Any], path: Path) -> dict[str, Any]:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    dark, grey = RGBColor(0x1F, 0x29, 0x37), RGBColor(0x6B, 0x72, 0x80)
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]
    state = {"n": 0}

    def box(slide: Any, x: float, y: float, w: float, h: float, text: str, size: int, bold: bool = False, color: Any = dark,
            italic: bool = False) -> Any:
        shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        frame = shape.text_frame
        frame.word_wrap = True
        para = frame.paragraphs[0]
        run = para.add_run()
        run.text = text
        run.font.size, run.font.bold, run.font.italic = Pt(size), bold, italic
        run.font.color.rgb = color
        return frame

    def new_slide(title: str) -> Any:
        slide = prs.slides.add_slide(blank)
        state["n"] += 1
        box(slide, 0.6, 0.35, 12.1, 0.9, _short(title, 90), 28, True)
        box(slide, 0.6, 7.0, 12.1, 0.3, f"DRAFT - not reviewed or approved   |   {state['n']}", 10, color=grey)
        return slide

    def bullets(slide: Any, items: list[str], y: float) -> float:
        frame = box(slide, 0.8, y, 11.7, 0.4, "", 14)
        first = True
        for item in items[:MAX_TEXT]:
            para = frame.paragraphs[0] if first else frame.add_paragraph()
            first = False
            run = para.add_run()
            run.text = "• " + _short(item, 230)
            run.font.size, run.font.color.rgb = Pt(14), dark
            para.space_after = Pt(6)
        extra = len(items) - MAX_TEXT
        if extra > 0:
            para = frame.add_paragraph()
            run = para.add_run()
            run.text = f"… and {extra} more item(s) in the Word or Excel report."
            run.font.size, run.font.italic, run.font.color.rgb = Pt(11), True, grey
        return y + 0.42 * min(len(items), MAX_TEXT) + 0.5

    def add_table(slide: Any, block: dict[str, Any], y: float) -> None:
        columns = block["columns"][:MAX_COLS]
        room = max(3, min(10, int((6.3 - y) / 0.27) - 1))  # rows that fit under the text on this slide
        rows = block["rows"][:room]
        note = f"Showing {len(rows):,} of {block['total_rows']:,} rows. The full table is in the Excel file or the dataset." if len(rows) < len(block["rows"]) or block["total_rows"] > len(rows) else ""
        shape = slide.shapes.add_table(len(rows) + 1, len(columns), Inches(0.6), Inches(y), Inches(12.1), Inches(0.27 * (len(rows) + 1)))
        grid = shape.table
        for r in range(len(rows) + 1):
            grid.rows[r].height = Inches(0.27)
        for c, name in enumerate(columns):
            cell = grid.cell(0, c)
            cell.text = _short(name, 30)
            cell.text_frame.paragraphs[0].runs[0].font.size = Pt(11)
            cell.text_frame.paragraphs[0].runs[0].font.bold = True
        for r, row in enumerate(rows, 1):
            for c in range(len(columns)):
                cell = grid.cell(r, c)
                cell.text = _short(row[c] if c < len(row) else "", 38)
                if cell.text:
                    cell.text_frame.paragraphs[0].runs[0].font.size = Pt(10)
        remark = " ".join(x for x in (block.get("note"), note, f"Showing {len(columns)} of {len(block['columns'])} columns." if len(block["columns"]) > MAX_COLS else "") if x)
        if remark:
            box(slide, 0.6, min(y + 0.27 * (len(rows) + 1) + 0.05, 6.35), 12.1, 0.3, remark, 10, color=grey, italic=True)

    def add_full_table(heading: str, block: dict[str, Any]) -> None:
        """Every row with its whole text, continued over as many slides as it needs (used for clause registers)."""
        columns = block["columns"] or [""]
        weights = block.get("widths") or [1] * len(columns)
        widths = [12.3 * w / sum(weights) for w in weights]

        def height(cells: list[str]) -> float:  # inches, from a deliberately generous wrapping estimate at 10 pt
            lines = max(len(textwrap.wrap(text, max(4, int((widths[c] - 0.12) * 13)))) or 1 for c, text in enumerate(cells))
            return 0.17 * lines + 0.16

        header = [clean(c) for c in columns]
        rows = [[clean(row[c]) if c < len(row) else "" for c in range(len(columns))] for row in block["rows"]]
        pages: list[list[list[str]]] = [[]]
        used = height(header)
        for row in rows:
            if pages[-1] and used + height(row) > 5.3:
                pages.append([])
                used = height(header)
            pages[-1].append(row)
            used += height(row)
        for number, page in enumerate(pages, 1):
            part = f" ({number} of {len(pages)})" if len(pages) > 1 else ""
            slide = new_slide(_short(f"{block.get('caption') or heading}{part}", 90))
            box(slide, 0.5, 1.05, 12.3, 0.3, _short(heading, 140), 11, color=grey)
            table = [header] + page
            shape = slide.shapes.add_table(len(table), len(columns), Inches(0.5), Inches(1.4), Inches(12.3),
                                           Inches(sum(height(r) for r in table)))
            grid = shape.table
            for c, width in enumerate(widths):
                grid.columns[c].width = Inches(width)
            for r, cells in enumerate(table):
                grid.rows[r].height = Inches(height(cells))
                for c, text in enumerate(cells):
                    cell = grid.cell(r, c)
                    cell.margin_left = cell.margin_right = Inches(0.06)
                    cell.margin_top = cell.margin_bottom = Inches(0.03)
                    cell.text = text
                    for para in cell.text_frame.paragraphs:
                        para.font.size, para.font.bold = Pt(10), r == 0
            if number == 1 and block.get("note"):
                box(slide, 0.5, 6.75, 12.3, 0.25, _short(block["note"], 220), 9, color=grey, italic=True)

    cover = prs.slides.add_slide(blank)
    state["n"] += 1
    box(cover, 0.8, 2.2, 11.7, 1.4, _short(report["title"], 110), 36, True)
    box(cover, 0.8, 3.7, 11.7, 0.5, report["status"], 16, True, RGBColor(0x92, 0x40, 0x0E))
    meta = [f"Task: {report['task']}"] if clean(report["task"]) else []
    meta += [f"Engagement: {report['engagement']}"] if clean(report["engagement"]) else []
    meta += [f"Generated: {report['generated_at']}", f"Requested by: {report['requested_by']}"]
    box(cover, 0.8, 4.4, 11.7, 1.6, "\n".join(_short(m, 160) for m in meta), 14, color=grey)
    for sec in report["sections"]:
        if state["n"] >= MAX_SLIDES - 1 and not any(b.get("full") for b in sec["blocks"]):
            continue  # the cap trims summaries, never a clause register or a loan calculation
        texts: list[str] = []
        caveats: list[str] = []
        tables = []
        for block in sec["blocks"]:
            if block["type"] == "paragraph":
                texts.append(block["text"])
            elif block["type"] == "bullets":
                texts += block["items"]
            elif block["type"] == "keyvalue":
                texts += [f"{k}: {v}" for k, v in block["rows"]]
            elif block["type"] == "caveat":
                caveats.append(block["text"])
            elif block["type"] == "table":
                tables.append(block)
        full = [t for t in tables if t.get("full")]
        for block in full:
            add_full_table(sec["heading"], block)
        tables = [t for t in tables if not t.get("full")]
        if full and not (texts or tables or caveats):
            continue
        slide = new_slide(sec["heading"])
        y = bullets(slide, texts, 1.4) if texts else 1.4
        if tables:
            add_table(slide, tables[0], min(y, 4.4))
        if caveats:
            box(slide, 0.6, 6.62, 12.1, 0.35, _short(caveats[0], 260), 9, color=grey, italic=True)
        for extra_block in tables[1:]:
            if state["n"] >= MAX_SLIDES - 1:
                break
            more = new_slide(f"{sec['heading']} (continued)")
            add_table(more, extra_block, 1.4)
    last = new_slide("Review")
    bullets(last, [f"{k}: {v if clean(v) else '________________'}" for k, v in report["review"]], 1.4)
    prs.save(path)
    return {"slides": len(prs.slides)}
