"""GST workpapers laid out like the GST Audit Suite's own workbook (sheet names, group banners, colours, number format)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from audit_agent.finance import gst
from audit_agent.finance import xl

MONEY = xl.MONEY


def _num(value: Any) -> Any:
    return float(value) if isinstance(value, Decimal) else value


def _status_cell(styler: xl.Styler, cell: Any, status: str) -> None:
    bg, tx = {"Matched": (xl.OK_BG, xl.OK_TX), "Mismatch": (xl.ERR_BG, xl.ERR_TX), "Absolute Match": (xl.OK_BG, xl.OK_TX),
              "Mismatch ": (xl.ERR_BG, xl.ERR_TX)}.get(status, (xl.WARN_BG, xl.WARN_TX))
    styler.apply(cell, font=Font(name="Calibri", size=10, bold=True, color=tx[2:]), fill_=xl.fill(bg), alignment=Alignment(horizontal="center"),
                 border=xl.ALL_BORDERS)


def _cover(wb: Any, heading: str, rows: list[tuple[str, Any]], notes: list[str]) -> None:
    ws = wb.active
    ws.title = "Cover"
    ws.sheet_view.showGridLines = False
    xl.title(ws, heading, "Prepared by GenesisAI from the files listed on the Source files sheet. Draft: not reviewed or approved.")
    xl.widths(ws, [34, 26, 90])
    styler = xl.Styler(ws)
    for i, (label, value) in enumerate(rows, 4):
        a, b = ws.cell(i, 1, label), ws.cell(i, 2, _num(value))
        styler.apply(a, font=Font(name="Calibri", size=10, bold=True, color=xl.INK[2:]), border=xl.ALL_BORDERS)
        styler.apply(b, font=Font(name="Calibri", size=10, color=xl.INK[2:]), border=xl.ALL_BORDERS, alignment=Alignment(horizontal="right"))
    start = 5 + len(rows)
    for i, text in enumerate(notes, start):
        cell = ws.cell(i, 1, text)
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=3)
        styler.apply(cell, font=Font(name="Calibri", size=10, italic=True, color=xl.DIM[2:]), alignment=Alignment(wrap_text=True, vertical="top"))
        ws.row_dimensions[i].height = 30


def _sources(wb: Any, files: list[dict[str, Any]], review: bool = True) -> None:
    rows = [(f"{f.get('role', 'File')}", f"{f['filename']}  |  evidence {f['evidence_id']}  |  SHA-256 {f.get('sha256') or 'not recorded'}  |  "
                                         f"{f.get('rows', 0):,} rows  |  sheet {f.get('sheet') or '-'}") for f in files]
    if review:
        rows += [("Reviewed by", ""), ("Date reviewed", ""), ("Reviewer conclusion", ""), ("Approval status", "Not approved")]
    xl.notes_sheet(wb, "Source files", "Source files, lineage and review", rows)


def write_1_vs_3b(path: Path, rows: list[dict[str, Any]], summary: dict[str, Any], files: list[dict[str, Any]]) -> dict[str, Any]:
    wb = Workbook()
    counts = summary["counts"]
    _cover(wb, "GSTR-1 vs GSTR-3B reconciliation", [
        ("Returns reconciled", summary["returns"]), ("GSTR-1 returns loaded", summary["gstr1_loaded"]), ("Matched", counts["Matched"]),
        ("Tax Matched - Taxable Difference", counts["Tax Matched - Taxable Difference"]), ("Mismatches", counts["Mismatch"]),
        ("Missing GSTR-1", counts["Missing GSTR-1"]), ("GSTR-1 returns with no GSTR-3B", summary["gstr1_without_3b"]),
        ("Tolerance (tax / taxable value), rupees", f"{summary['tolerance']['tax']} / {summary['tolerance']['taxable']}")],
        ["A Mismatch is a reported tax difference above the tolerance. It is a variance to review; it does not by itself imply an error, "
         "fraud or non-compliance.", "3B comparable tax is table 3.1(a) plus 3.1(b); 3B comparable taxable value is 3.1(a) + 3.1(b) + 3.1(c)."])
    ws = wb.create_sheet("GSTR-1 vs 3B")
    ws.freeze_panes = "A3"
    styler = xl.Styler(ws)
    col = 1
    for label, span in (("", 4), ("GSTR-3B (3.1a+b+c)", 4), ("GSTR-1 (Total Liability)", 4), ("Difference", 2), ("Status", 1)):
        if label:
            ws.merge_cells(start_row=1, start_column=col, end_row=1, end_column=col + span - 1)
            ws.cell(1, col, label)
            for k in range(col, col + span):
                xl.header_cell(styler, ws.cell(1, k), xl.BRAND)
        else:
            for k in range(col, col + span):
                xl.header_cell(styler, ws.cell(1, k), xl.HEAD)
        col += span
    for i, name in enumerate(["GSTIN", "State", "Month", "", "3B Taxable", "3B IGST", "3B CGST", "3B SGST", "G1 Taxable", "G1 IGST", "G1 CGST", "G1 SGST",
                              "Δ Taxable", "Δ Tax", "Status"], 1):
        ws.cell(2, i, name)
        xl.header_cell(styler, ws.cell(2, i), xl.HEAD if i <= 4 else xl.BRAND_D)
    body = Font(name="Calibri", size=10, color=xl.INK[2:])
    red = Font(name="Calibri", size=10, bold=True, color=xl.ERR_TX[2:])
    for r, row in enumerate(rows, 3):
        g1 = row["g1"]
        values = [row["gstin"], row["state"], row["month"], "", _num(row["b3"]["taxable"]), _num(row["b3"]["igst"]), _num(row["b3"]["cgst"]), _num(row["b3"]["sgst"]),
                  _num(g1["taxable"]) if g1 else "-", _num(g1["igst"]) if g1 else "-", _num(g1["cgst"]) if g1 else "-", _num(g1["sgst"]) if g1 else "-",
                  _num(row["d_taxable"]) if g1 else "-", _num(row["d_tax"]) if g1 else "-", row["status"]]
        for c, value in enumerate(values, 1):
            cell = ws.cell(r, c, value)
            if c == 15:
                _status_cell(styler, cell, row["status"])
                continue
            flagged = (c == 13 and g1 and abs(row["d_taxable"]) > gst.TOLERANCE_TAXABLE) or (c == 14 and g1 and abs(row["d_tax"]) > gst.TOLERANCE_TAX)
            styler.apply(cell, font=red if flagged else body, border=xl.ALL_BORDERS, alignment=Alignment(horizontal="left" if c <= 4 else "right"),
                         fill_=xl.fill(xl.ROW_ALT) if (r % 2 == 0) else None, number_format=MONEY if isinstance(value, float) else None)
    xl.widths(ws, [20, 16, 12, 2, 15, 13, 13, 13, 15, 13, 13, 13, 13, 13, 30])
    ws.row_dimensions[1].height, ws.row_dimensions[2].height = 20, 24
    xl.notes_sheet(wb, "Audit Procedures", "Audit procedures and status definitions", [
        ("Join", "GSTR-3B returns are joined to GSTR-1 on GSTIN and return period."),
        ("Matched", f"Tax and taxable value both within {summary['tolerance']['tax']} rupees."),
        ("Tax Matched - Taxable Difference", "Tax is within tolerance but the taxable value is not; the difference needs review."),
        ("Mismatch", "The tax difference exceeds the tolerance (taxable value is secondary once tax disagrees)."),
        ("Missing GSTR-1", "A GSTR-3B return with no GSTR-1 for the same GSTIN and period."),
        ("Not covered", "GSTR-1 amendments, interest and late fee, and ITC are not part of this comparison.")])
    _sources(wb, files)
    wb.save(path)
    return {"rows": len(rows)}


def write_invoice_recon(path: Path, result: dict[str, Any], vendors: list[dict[str, Any]], files: list[dict[str, Any]]) -> dict[str, Any]:
    src = result["source"]
    short = src.replace("GSTR-", "")
    wb = Workbook()
    counts, totals = result["counts"], result["totals"]
    _cover(wb, f"{src} against purchase register: invoice reconciliation", [
        ("Purchase register lines", totals["books_lines"]), (f"{src} lines", totals["g2b_lines"]), ("Absolute Match", counts["Absolute Match"]),
        ("Potential Match", counts["Potential Match"]), ("Mismatch", counts["Mismatch"]), ("In Books Only", len(result["books_only"])),
        (f"In {src} Only", len(result["g2b_only"])), ("Books tax (credit notes negative)", totals["books_tax"]), (f"{src} tax", totals["g2b_tax"]),
        ("Rounding tolerance, rupees", result["tolerance"])],
        ["Mismatch means one thing: the tax amount does not agree. Every other difference (invoice number, date, GSTIN, type) can only make a pair a "
         "Potential Match. Supplier name is never compared.", "A match is a pairing candidate for review, not a conclusion about the supplier or the claim."])
    columns = [("Result", 18, None), ("Invoice No (Books)", 18, "books"), (f"Invoice No ({short})", 18, None), ("Invoice Date (Books)", 12, "books"),
               (f"Invoice Date ({short})", 12, None), (f"{short} Return Period", 14, None), ("Supplier GSTIN (Books)", 17, "books"),
               (f"Supplier GSTIN ({short})", 17, None), ("Supplier (Books)", 24, "books"), (f"Supplier ({short})", 24, None),
               ("Invoice Type (Books)", 15, "books"), (f"Invoice Type ({short})", 15, None), (f"RCM ({short})", 9, None),
               ("Books Taxable", 14, "books"), ("Books IGST", 12, "books"), ("Books CGST", 12, "books"), ("Books SGST", 12, "books"), ("Books Cess", 12, "books"),
               (f"{short} Taxable", 14, None), (f"{short} IGST", 12, None), (f"{short} CGST", 12, None), (f"{short} SGST", 12, None), (f"{short} Cess", 12, None),
               (f"ITC Availability ({short})", 16, None), (f"ITC Avl Reason ({short})", 28, None), ("Abs Diff (Total Tax)", 14, None), ("Matched On", 30, None),
               ("Reason", 70, None), ("Books source row", 10, "books"), (f"{short} source row", 10, None)]

    def line(inv: gst.Invoice | None) -> list[Any]:
        if inv is None:
            return [""] * 10
        return [inv.number, inv.date.isoformat() if inv.date else "Not available", inv.gstin, inv.name, inv.kind or "", inv.rcm]

    def sheet(name: str, entries: list[list[Any]]) -> None:
        ws = wb.create_sheet(name)
        ws.sheet_view.showGridLines = False
        ws.freeze_panes = "A3"
        styler = xl.Styler(ws)
        ws.cell(1, 1, f"{name}: {len(entries):,} lines")
        ws["A1"].font = Font(name="Calibri", size=12, bold=True, color=xl.BRAND[2:])
        for i, (label, width, side) in enumerate(columns, 1):
            ws.cell(2, i, label)
            xl.header_cell(styler, ws.cell(2, i), xl.BOOKS_HEAD if side == "books" else xl.HEAD)
        xl.widths(ws, [w for _, w, _ in columns])
        ws.row_dimensions[2].height = 30
        body = Font(name="Calibri", size=10, color=xl.INK[2:])
        for r, entry in enumerate(entries, 3):
            for c, value in enumerate(entry, 1):
                cell = ws.cell(r, c, _num(value))
                if c == 1:
                    _status_cell(styler, cell, str(value))
                else:
                    styler.apply(cell, font=body, border=xl.ALL_BORDERS, alignment=Alignment(vertical="top", wrap_text=c in (28,)),
                                 fill_=xl.fill(xl.ROW_ALT) if r % 2 == 0 else None, number_format=MONEY if isinstance(value, (Decimal, float)) and 14 <= c <= 23 or c == 26 else None)

    def amounts(inv: gst.Invoice | None) -> list[Any]:
        return [inv.signed("taxable"), inv.signed("igst"), inv.signed("cgst"), inv.signed("sgst"), inv.signed("cess")] if inv else [""] * 5

    def pair_entry(p: dict[str, Any]) -> list[Any]:
        b, g = p["b"], p["g"]
        return [p["label"], b.number, g.number, b.date.isoformat() if b.date else "Not available", g.date.isoformat() if g.date else "Not available",
                gst.period_label(g.period), b.gstin, g.gstin, b.name, g.name, b.kind, g.kind, g.rcm, *amounts(b), *amounts(g), g.itc, g.reason, p["diff"],
                p["matched_on"], p["reason"], b.source_row or "", g.source_row or ""]

    def only_entry(label: str, inv: gst.Invoice, side: str) -> list[Any]:
        blank5 = [""] * 5
        reason = ("In the purchase register but not found in " + src + ": check that the supplier filed, the period, and the invoice number."
                  if side == "books" else f"In {src} but not found in the purchase register: possible unrecorded purchase or a different invoice number.")
        if side == "books":
            return [label, inv.number, "", inv.date.isoformat() if inv.date else "Not available", "", "", inv.gstin, "", inv.name, "", inv.kind, "", inv.rcm, *amounts(inv), *blank5,
                    "", "", inv.signed("total_tax"), "", reason, inv.source_row or "", ""]
        return [label, "", inv.number, "", inv.date.isoformat() if inv.date else "Not available", gst.period_label(inv.period), "", inv.gstin, "", inv.name, "", inv.kind, inv.rcm,
                *blank5, *amounts(inv), inv.itc, inv.reason, inv.signed("total_tax"), "", reason, "", inv.source_row or ""]
    ws = wb.create_sheet("Reconciliation")
    wb.remove(ws)
    sheet("Reconciliation", [pair_entry(p) for p in result["pairs"]])
    sheet("In Books Only", [only_entry("In Books Only", b, "books") for b in result["books_only"]])
    sheet(f"In {short} Only", [only_entry(f"In {src} Only", g, "g2b") for g in result["g2b_only"]])
    vs = wb.create_sheet("Vendor GSTIN Summary")
    vs.sheet_view.showGridLines = False
    styler = xl.Styler(vs)
    heads = ["Supplier GSTIN", "Supplier", "Books tax", f"{short} tax", "Difference", "Matched pairs", "Mismatch pairs", "In Books only", f"In {short} only"]
    for i, name in enumerate(heads, 1):
        vs.cell(1, i, name)
        xl.header_cell(styler, vs.cell(1, i))
    for r, v in enumerate(vendors, 2):
        for c, value in enumerate([v["gstin"], v["name"], v["books_tax"], v["g2b_tax"], v["difference"], v["pairs"], v["mismatch"], v["books_only"], v["g2b_only"]], 1):
            styler.apply(vs.cell(r, c, _num(value)), font=Font(name="Calibri", size=10, color=xl.INK[2:]), border=xl.ALL_BORDERS,
                         number_format=MONEY if c in (3, 4, 5) else None)
    xl.widths(vs, [22, 34, 16, 16, 16, 13, 13, 13, 13])
    vs.freeze_panes = "A2"
    _sources(wb, files)
    wb.save(path)
    return {"pairs": len(result["pairs"]), "books_only": len(result["books_only"]), "g2b_only": len(result["g2b_only"])}
