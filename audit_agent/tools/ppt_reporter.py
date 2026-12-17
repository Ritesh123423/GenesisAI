"""Local PowerPoint summaries for deterministic reconciliation runs."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import re

from audit_agent.tools.cleaner import parse_currency_or_number, parse_date_iso


def generate_reconciliation_pptx(
    *, title: str, client_name: str, result: dict[str, Any], output_dir: str,
) -> dict[str, Any]:
    """Write a review-ready PPTX with the client name and open queries separated."""
    try:
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
        from pptx.enum.shapes import MSO_SHAPE
        from pptx.util import Inches, Pt
    except ImportError:
        return {"error": "python-pptx is required for PowerPoint export; install the project requirements."}

    out_path = Path(output_dir).expanduser().resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", (client_name or title or "reconciliation")).strip("_")[:42] or "Reconciliation"
    file_path = out_path / f"{slug}_bank_book_reconciliation_{stamp}.pptx"

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    navy = RGBColor(31, 56, 100)
    blue = RGBColor(52, 87, 155)
    teal = RGBColor(15, 107, 120)
    copper = RGBColor(190, 86, 59)
    ink = RGBColor(34, 41, 55)
    muted = RGBColor(98, 110, 130)
    pale = RGBColor(241, 245, 250)
    white = RGBColor(255, 255, 255)
    line = RGBColor(218, 225, 235)
    summary = result.get("summary") or {}
    analysis = result.get("supporting_analysis") or {}
    metadata = result.get("source_metadata") or {}
    client = (client_name or result.get("client_name") or "Client / entity not provided").strip()

    def add_text(slide, text, x, y, w, h, size=14, color=ink, bold=False, align=None):
        box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        frame = box.text_frame
        frame.clear()
        frame.word_wrap = True
        para = frame.paragraphs[0]
        para.text = str(text or "")
        para.font.name = "Aptos"
        para.font.size = Pt(size)
        para.font.bold = bold
        para.font.color.rgb = color
        if align is not None:
            para.alignment = align
        return box

    def add_rect(slide, x, y, w, h, color, radius=False):
        shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE,
                                       Inches(x), Inches(y), Inches(w), Inches(h))
        shape.fill.solid()
        shape.fill.fore_color.rgb = color
        shape.line.fill.background()
        return shape

    def footer(slide, number: int):
        add_rect(slide, 0.58, 7.08, 12.18, 0.012, line)
        add_text(slide, "GENESISAI  ·  DETERMINISTIC RECONCILIATION  ·  FOR REVIEW", 0.62, 7.13, 10.8, 0.2,
                 size=8, color=muted, bold=True)
        add_text(slide, str(number), 12.15, 7.11, 0.55, 0.22, size=9, color=muted, align=PP_ALIGN.RIGHT)

    def heading(slide, eyebrow: str, title_text: str, subtitle: str = ""):
        add_rect(slide, 0, 0, 13.333, 0.13, navy)
        add_text(slide, eyebrow.upper(), 0.66, 0.42, 11.9, 0.25, size=9, color=teal, bold=True)
        add_text(slide, title_text, 0.66, 0.78, 12.0, 0.55, size=27, color=navy, bold=True)
        if subtitle:
            add_text(slide, subtitle, 0.68, 1.37, 11.9, 0.36, size=11, color=muted)

    def add_table(slide, headers: list[str], rows: list[list[Any]], x=0.66, y=1.95, w=12.0,
                  row_h=0.49, font_size=10):
        if not headers:
            return
        values = [headers] + rows
        table_shape = slide.shapes.add_table(len(values), len(headers), Inches(x), Inches(y), Inches(w), Inches(row_h * len(values)))
        table = table_shape.table
        for col in table.columns:
            col.width = Inches(w / len(headers))
        for r, vals in enumerate(values):
            for c, value in enumerate(vals):
                cell = table.cell(r, c)
                cell.text = str(value if value not in (None, "") else "—")
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.margin_left = Inches(0.09)
                cell.margin_right = Inches(0.08)
                cell.margin_top = Inches(0.045)
                cell.margin_bottom = Inches(0.045)
                cell.fill.solid()
                cell.fill.fore_color.rgb = navy if r == 0 else (pale if r % 2 == 0 else white)
                for para in cell.text_frame.paragraphs:
                    para.font.name = "Aptos"
                    para.font.size = Pt(font_size if r else font_size - 0.5)
                    para.font.bold = (r == 0)
                    para.font.color.rgb = white if r == 0 else ink
        return table_shape

    # Cover.
    slide = prs.slides.add_slide(blank)
    add_rect(slide, 0, 0, 13.333, 7.5, pale)
    add_rect(slide, 0, 0, 4.35, 7.5, navy)
    add_rect(slide, 0.68, 0.74, 0.1, 5.95, copper)
    add_text(slide, "GENESISAI", 0.98, 0.9, 2.8, 0.35, size=12, color=white, bold=True)
    add_text(slide, "AUDIT & RECONCILIATION", 0.98, 1.34, 2.9, 0.28, size=8, color=RGBColor(191, 205, 226), bold=True)
    add_text(slide, "Bank and Book\nReconciliation", 5.05, 1.37, 7.3, 1.6, size=34, color=navy, bold=True)
    add_text(slide, client, 5.08, 3.28, 7.2, 0.62, size=22, color=ink, bold=True)
    left = metadata.get("left") or {}
    right = metadata.get("right") or {}
    supporting = []
    if (metadata.get("vendor_master") or {}).get("file"):
        supporting.append("Vendor master: " + str(metadata["vendor_master"].get("file")))
    if (metadata.get("purchase_register") or {}).get("file"):
        supporting.append("Purchase register: " + str(metadata["purchase_register"].get("file")))
    period = (analysis.get("period") or {})
    dates = f"{period.get('from') or 'Period not derived'}  to  {period.get('to') or 'Period not derived'}"
    add_text(slide, f"Period  {dates}", 5.1, 4.05, 7.4, 0.3, size=12, color=muted)
    add_text(slide, f"Bank book  {left.get('file') or 'Source file'}", 5.1, 4.58, 7.3, 0.28, size=10, color=muted)
    add_text(slide, f"Bank statement  {right.get('file') or 'Source file'}", 5.1, 4.9, 7.3, 0.28, size=10, color=muted)
    if supporting:
        add_text(slide, "\n".join(supporting), 5.1, 5.28, 7.3, 0.64, size=9, color=muted)
    add_rect(slide, 5.08, 6.31, 2.55, 0.42, teal, radius=True)
    add_text(slide, "Prepared " + datetime.now().strftime("%d %b %Y"), 5.21, 6.41, 2.3, 0.2,
             size=9, color=white, bold=True)

    # Executive summary.
    slide = prs.slides.add_slide(blank)
    heading(slide, "01 · Executive summary", "Reconciliation at a glance",
            "Counts and amounts are taken from the deterministic matching engine. Suggested pairs and grouped allocations remain review items.")
    match_count = (summary.get("matched_by_reference", 0) + summary.get("matched_by_date_and_amount", 0)
                   + summary.get("matched_by_amount_only", 0))
    open_count = int(summary.get("unmatched_left", 0) or 0) + int(summary.get("unmatched_right", 0) or 0) + int(summary.get("amount_mismatches", 0) or 0)
    query_count = (len(result.get("verification_candidates") or [])
                   + int(summary.get("unmatched_left", 0) or 0)
                   + int(summary.get("unmatched_right", 0) or 0)
                   + len(analysis.get("queries") or []))
    metrics = [
        ("BANK BOOK ENTRIES", summary.get("total_left", 0), blue),
        ("BANK STATEMENT LINES", summary.get("total_right", 0), teal),
        ("MATCHED BY ENGINE", match_count, blue),
        ("ITEMS TO INVESTIGATE", open_count, copper),
    ]
    for i, (label, value, color) in enumerate(metrics):
        x = 0.66 + i * 3.04
        add_rect(slide, x, 2.02, 2.78, 1.23, white, radius=True)
        add_rect(slide, x, 2.02, 0.09, 1.23, color)
        add_text(slide, label, x + 0.23, 2.2, 2.35, 0.26, size=8, color=muted, bold=True)
        add_text(slide, value, x + 0.23, 2.53, 2.35, 0.48, size=25, color=navy, bold=True)
    add_text(slide, "Net movement", 0.72, 3.74, 2.2, 0.28, size=11, color=muted, bold=True)
    add_text(slide, f"Bank book  {summary.get('left_signed_total', 0):,.2f}", 0.72, 4.15, 4.4, 0.38, size=17, color=navy, bold=True)
    add_text(slide, f"Bank statement  {summary.get('right_signed_total', 0):,.2f}", 4.96, 4.15, 4.4, 0.38, size=17, color=navy, bold=True)
    variance = float(summary.get("signed_total_variance") or 0.0)
    add_text(slide, f"Movement variance  {variance:,.2f}", 9.13, 4.15, 3.55, 0.38, size=17,
             color=copper if abs(variance) > 0.01 else teal, bold=True)
    add_text(slide, f"Open review candidates  {query_count}", 0.72, 5.05, 4.0, 0.28, size=12, color=ink, bold=True)
    add_text(slide, f"Bank running-balance breaks  {summary.get('bank_balance_failures', 0)}", 4.96, 5.05, 4.2, 0.28, size=12, color=ink, bold=True)
    add_text(slide, "The detailed source lines, both reconciliation directions and all generated queries are in the Excel workpaper.",
             0.72, 5.76, 11.75, 0.48, size=11, color=muted)
    footer(slide, 2)

    # Matching methods.
    slide = prs.slides.add_slide(blank)
    heading(slide, "02 · Matching methods", "How the source lines were allocated",
            "Each source row is allocated once, grouped, left unmatched, or retained as a review candidate.")
    method_rows = [
        ["Reference / narration", summary.get("reference_exact_matches", summary.get("matched_by_reference", 0)), "Unique reference supported by the other signals"],
        ["Date and amount", summary.get("matched_by_date_and_amount", 0), "Date window and signed amount"],
        ["Amount only", summary.get("matched_by_amount_only", 0), "Date differs; candidate requires review"],
        ["Grouped / bulk allocations", summary.get("grouped_date_total_matches", 0), "Group total is not proof of individual allocation"],
        ["Unmatched bank-book entries", summary.get("unmatched_left", 0), "Book entries with no bank-side allocation"],
        ["Unmatched statement lines", summary.get("unmatched_right", 0), "Bank lines with no book-side allocation"],
    ]
    add_table(slide, ["Method", "Count", "Treatment"], method_rows, y=2.0, row_h=0.64, font_size=11)
    add_text(slide, f"Review candidates: {query_count}. No suggested, fuzzy, or grouped pair is represented as a confirmed line-level match.",
             0.72, 6.18, 11.7, 0.38, size=11, color=muted)
    footer(slide, 3)

    # Four-source vendor and purchase comparison.
    if analysis:
        slide = prs.slides.add_slide(blank)
        heading(slide, "03 · Party and purchase checks", "Supplier comparison across available sources",
                "The comparison links the bank statement, bank book, vendor master and purchase register where the columns support it.")
        checks = analysis.get("checks") or {}
        source_rows = [
            ["Vendor master", "Provided" if analysis.get("available", {}).get("vendor_master") else "Not provided", checks.get("vendor_master_rows", 0)],
            ["Purchase register", "Provided" if analysis.get("available", {}).get("purchase_register") else "Not provided", checks.get("purchase_register_rows", 0)],
            ["Bank parties reviewed", "Source-derived", checks.get("bank_party_rows_reviewed", 0)],
            ["Bank-book parties reviewed", "Source-derived", checks.get("book_party_rows_reviewed", 0)],
            ["Vendors compared", "Source-derived", checks.get("vendors_compared", 0)],
            ["Out-of-period purchase rows", "Excluded from period totals", checks.get("purchase_rows_outside_period", 0)],
        ]
        add_table(slide, ["Schedule", "Coverage", "Rows"], source_rows, y=2.0, row_h=0.56, font_size=10)
        if analysis.get("available", {}).get("purchase_register"):
            add_text(slide, f"Bank payments  {checks.get('bank_payment_total', 0):,.2f}    ·    Bank-book payments  {checks.get('book_payment_total', 0):,.2f}    ·    Net purchases  {checks.get('purchase_net_total', 0):,.2f}",
                     0.72, 6.15, 11.7, 0.36, size=11, color=navy, bold=True)
        footer(slide, len(prs.slides))

    # Queries get their own slides so the client-facing questions are easy to
    # find in a meeting. This section never contains only a headline count.
    all_queries: list[dict[str, Any]] = []
    # Put source and vendor review questions first in the meeting deck. The
    # Excel Queries and Vendor Queries tabs retain every source-level row.
    for q in analysis.get("queries") or []:
        all_queries.append({"source": q.get("source") or "Vendor / purchase register",
                            "reference": q.get("vendor_code") or "", "date": "", "amount": "",
                            "detail": q.get("query") or "Review source comparison",
                            "evidence": ", ".join(str(q.get(k)) for k in ("bank_rows", "book_rows", "purchase_rows") if q.get(k))})
    for candidate in (result.get("verification_candidates") or []):
        left = candidate.get("left") or {}
        right = candidate.get("right") or {}
        all_queries.append({
            "source": "Bank book ↔ bank statement",
            "reference": candidate.get("left_ref") or candidate.get("right_ref") or "",
            "date": candidate.get("left_date") or candidate.get("right_date") or "",
            "amount": candidate.get("left_amount") or candidate.get("right_amount") or "",
            "detail": candidate.get("status") or candidate.get("review_reason") or ", ".join(candidate.get("criteria") or []),
            "evidence": ", ".join(str(x) for x in [left.get("source_row"), right.get("source_row")] if x),
        })
    selected_columns = result.get("columns_used") or {}
    matching_parameters = result.get("matching_parameters") or {}
    for label, key, side, source in (("Book only", "unmatched_left", "left", "Bank book"),
                                     ("Bank only", "unmatched_right", "right", "Bank statement")):
        for row in result.get(key) or []:
            if not isinstance(row, dict):
                continue
            fields = selected_columns.get(side) or {}
            date_value = row.get(fields.get("date")) if fields.get("date") else ""
            date_value = parse_date_iso(date_value) or str(date_value or "")
            reference = row.get(fields.get("ref")) if fields.get("ref") else ""
            amount_field = matching_parameters.get(f"{side}_amount_field") or fields.get("amount")
            amount = parse_currency_or_number(row.get(amount_field)) if amount_field else None
            if amount is None:
                debit = matching_parameters.get(f"{side}_debit_field")
                credit = matching_parameters.get(f"{side}_credit_field")
                d = parse_currency_or_number(row.get(debit)) if debit else None
                c = parse_currency_or_number(row.get(credit)) if credit else None
                if d is not None or c is not None:
                    if side == "left":
                        amount = (d or 0.0) - (c or 0.0) if matching_parameters.get("left_debit_is_incoming", True) else (c or 0.0) - (d or 0.0)
                    else:
                        amount = (c or 0.0) - (d or 0.0)
            source_row = row.get("source_row", row.get("__source_row__", ""))
            narration = row.get(fields.get("narration")) if fields.get("narration") else ""
            all_queries.append({"source": source, "reference": str(reference or ""), "date": date_value,
                                "amount": amount, "detail": f"{label} transaction line remains unmatched. Confirm timing, omitted postings, and source completeness.",
                                "evidence": f"{source} source row {source_row}: {str(narration or '')[:220]}"})
    if not all_queries:
        all_queries.append({"source": "Reconciliation", "reference": "", "date": "", "amount": "",
                            "detail": "No open queries were generated by the current deterministic checks.", "evidence": "See the Excel workpaper for the full control schedules."})

    query_limit = 40
    queries = all_queries[:query_limit]
    omitted_queries = max(0, len(all_queries) - len(queries))

    for offset in range(0, len(queries), 8):
        slide = prs.slides.add_slide(blank)
        heading(slide, "04 · Client queries", "Open queries" + (f" · continued" if offset else ""),
                "Resolve each item with the original supporting documents before signing off the reconciliation.")
        rows = []
        for index, q in enumerate(queries[offset:offset + 8], offset + 1):
            date_value = q.get("date") or ""
            amount = q.get("amount")
            if isinstance(amount, (int, float)):
                amount_text = f"{amount:,.2f}"
            else:
                amount_text = str(amount or "")
            rows.append([f"Q{index}", q.get("source", ""), date_value, amount_text,
                         (str(q.get("detail") or "")[:250] + ("…" if len(str(q.get("detail") or "")) > 250 else ""))])
        add_table(slide, ["Ref", "Source", "Date", "Amount", "Question / review point"], rows,
                  y=1.92, row_h=0.58, font_size=9)
        if any(q.get("evidence") for q in queries[offset:offset + 8]):
            add_text(slide, "Source row references are preserved in the Queries sheet in the Excel workpaper.",
                     0.72, 6.65, 11.5, 0.25, size=9, color=muted)
        if offset + 8 >= len(queries) and omitted_queries:
            add_text(slide, f"Showing {len(queries)} query items here. {omitted_queries} additional source-level items remain in the Excel Queries and Vendor Queries sheets.",
                     0.72, 6.88, 11.5, 0.18, size=8, color=muted)
        footer(slide, len(prs.slides))

    # Controls and method note.
    slide = prs.slides.add_slide(blank)
    heading(slide, "05 · Controls and next steps", "What to review before sign-off",
            "This presentation summarises the generated workpaper; it is not an audit conclusion.")
    controls = [
        ["Opening balance variance", summary.get("opening_balance_variance", "Not available")],
        ["Closing balance variance", summary.get("closing_balance_variance", "Not available")],
        ["Bank running-balance rows tested", summary.get("bank_balance_rows_tested", 0)],
        ["Bank running-balance breaks", summary.get("bank_balance_failures", 0)],
        ["Grouped lines requiring allocation review", int(summary.get("grouped_left_rows", 0) or 0) + int(summary.get("grouped_right_rows", 0) or 0)],
        ["Vendor/purchase open queries", len(analysis.get("queries") or [])],
    ]
    add_table(slide, ["Control", "Result"], controls, y=2.0, row_h=0.57, font_size=11)
    add_rect(slide, 0.72, 6.0, 11.9, 0.62, pale, radius=True)
    add_text(slide, "Next: resolve the separate Queries section, review grouped and fuzzy candidates against source evidence, and retain the Excel workpaper with the underlying records.",
             0.92, 6.14, 11.45, 0.34, size=10, color=navy, bold=True)
    footer(slide, len(prs.slides))

    prs.core_properties.title = title
    prs.core_properties.subject = "Bank and book reconciliation"
    prs.core_properties.author = "GenesisAI"
    prs.core_properties.keywords = "audit, bank, book, reconciliation"
    prs.save(file_path)
    return {"powerpoint_report": str(file_path), "filename": file_path.name,
            "download_url": f"/api/download?name={file_path.name}", "slide_count": len(prs.slides),
            "template": "bank_book_reconciliation"}

