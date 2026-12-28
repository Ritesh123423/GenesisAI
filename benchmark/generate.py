"""Ten made-up client files with planted errors, and the right answers, worked out here and never shown to GenesisAI.

    python benchmark/generate.py [folder]          default: benchmark/generated (not kept in git)

Every name, number, tax number and bank in here is invented. The files are the same on every run (fixed seed), so two runs of the
benchmark can be compared."""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import random
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

COMPANY = "Himadri Precision Tools Private Limited"
HERE = Path(__file__).resolve().parent
D = dt.date
BOLD, HEAD = Font(bold=True), PatternFill("solid", fgColor="D9E1F2")


def inr(value: float, places: int = 2) -> str:
    """12,34,567.00"""
    whole, _, rest = f"{abs(value):.{places}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    return ("-" if value < 0 else "") + (f"{head},{tail}" if head else tail) + (f".{rest}" if rest else "")


def need(label: str, *any_of: object) -> dict:
    """One thing a right answer contains, in any of these spellings. Numbers are compared as numbers."""
    return {"label": label, "any_of": [x if isinstance(x, (int, float)) else str(x) for x in any_of]}


def header(ws, row: int, names: list[str]) -> None:
    for c, name in enumerate(names, 1):
        cell = ws.cell(row, c, name)
        cell.font, cell.fill, cell.alignment = BOLD, HEAD, Alignment(wrap_text=True, vertical="center")


# ---------------------------------------------------------------- 1 trial balance
def trial_balance(folder: Path) -> dict:
    rows = [  # code, name, group, debit, credit. Everything balances, and then three things are spoilt.
        (1001, "Share Capital", "Equity", 0, 5000000), (1002, "General Reserve", "Equity", 0, 2150000), (1003, "Retained Earnings", "Equity", 0, 3418250),
        (1101, "Term Loan - Everest Commercial Bank", "Borrowings", 0, 4200000), (1102, "Cash Credit - Everest Commercial Bank", "Borrowings", 0, 1865400),
        (1201, "Trade Payables - Local", "Current Liabilities", 0, 2274600), (1202, "Kaveri Alloys (Creditor)", "Current Liabilities", 84500, 0),
        (1203, "GST Payable", "Current Liabilities", 0, 312480), (1204, "TDS Payable", "Current Liabilities", 0, 48650), (1205, "Salaries Payable", "Current Liabilities", 0, 386200),
        (1206, "Audit Fees Payable", "Current Liabilities", 0, 90000), (1301, "Provision for Gratuity", "Provisions", 0, 545000),
        (2001, "Factory Building", "Fixed Assets", 6200000, 0), (2002, "Plant and Machinery", "Fixed Assets", 7845000, 0), (2003, "Furniture and Fixtures", "Fixed Assets", 412000, 0),
        (2004, "Computers", "Fixed Assets", 328500, 0), (2005, "Accumulated Depreciation", "Fixed Assets", 0, 3962300), (2101, "Investment in Fixed Deposits", "Investments", 750000, 0),
        (2201, "Inventory - Raw Material", "Current Assets", 1684300, 0), (2202, "Inventory - Finished Goods", "Current Assets", 1219800, 0),
        (2203, "Trade Receivables", "Current Assets", 3376900, 0), (2204, "Cash in Hand", "Current Assets", 38650, 0), (2205, "Everest Commercial Bank - Current A/c", "Current Assets", 642180, 0),
        (2206, "Prepaid Insurance", "Current Assets", 56400, 0), (2207, "GST Input Credit", "Current Assets", 418900, 0), (2208, "Advance to Suppliers", "Current Assets", 265000, 0),
        (3001, "Sales - Domestic", "Income", 0, 24865300), (3002, "Sales - Export", "Income", 0, 3140000), (3003, "Interest Income", "Income", 12400, 0),
        (4001, "Raw Material Consumed", "Expenses", 15238700, 0), (4002, "Salaries and Wages", "Expenses", 4986500, 0), (4003, "Power and Fuel", "Expenses", 1432600, 0),
        (4004, "Repairs and Maintenance", "Expenses", 36000, 0), (4005, "Rent", "Expenses", 960000, 0), (4006, "Freight Outward", "Expenses", 684200, 0),
        (4007, "Professional Fees", "Expenses", 275000, 0), (4008, "Finance Cost", "Expenses", 598400, 0), (4009, "Depreciation", "Expenses", 1046800, 0),
        (4010, "Miscellaneous Expenses", "Expenses", 0, 0), (9001, "Suspense Account", "Suspense", 0, 18750)]
    gap = sum(r[4] for r in rows) - sum(r[3] for r in rows)
    rows = [(c, n, g, gap, 0) if c == 4010 else (c, n, g, d, k) for c, n, g, d, k in rows]
    assert gap > 0 and sum(r[3] for r in rows) == sum(r[4] for r in rows)
    rows = [(c, n, g, 63000, k) if c == 4004 else (c, n, g, d, k) for c, n, g, d, k in rows]   # 36,000 typed as 63,000
    book = Workbook()
    ws = book.active
    ws.title = "TB 31-03-2026"
    ws["A1"], ws["A2"] = COMPANY, "Trial Balance as at 31 March 2026"
    ws["A1"].font = Font(bold=True, size=14)
    header(ws, 4, ["Ledger Code", "Particulars", "Group", "Debit (₹)", "Credit (₹)"])
    for r in rows:
        ws.append([r[0], r[1], r[2], r[3] or None, r[4] or None])
    debit, credit = sum(r[3] for r in rows), sum(r[4] for r in rows)
    ws.append([None, "Total", None, debit, credit])
    for row in ws.iter_rows(min_row=5, min_col=4, max_col=5):
        for cell in row:
            cell.number_format = "#,##0.00"
    for col, width in zip("ABCDE", (12, 42, 20, 18, 18)):
        ws.column_dimensions[col].width = width
    book.save(folder / "trial_balance.xlsx")
    assert debit - credit == 27000
    return {"title": "Trial balance (Excel)", "attach": ["trial_balance.xlsx"],
            "question": "Does this trial balance tally? If not, tell me the difference and which accounts look wrong or are on the wrong side.",
            "right": [need("difference 27,000", 27000), need("suspense account", "suspense"), need("creditor with a debit balance", "Kaveri"),
                      need("income with a debit balance", "Interest Income")],
            "note": f"Debits {inr(debit, 0)}, credits {inr(credit, 0)}. Repairs typed as 63,000 instead of 36,000 (the difference divides by 9)."}


# ---------------------------------------------------------------- 2 balance sheet and P&L in a PDF
WIDE = {" ": .278, ",": .278, ".": .278, "-": .333, "(": .333, ")": .333}


def pdf(pages: list[list[tuple]]) -> bytes:
    """A text PDF. Each item: x, y from the top, text, size, bold, right-aligned."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
    kids = []
    for page in pages:
        out = []
        for x, y, text, size, bold, right in page:
            if text == "---":
                out.append(f"0.6 w {x} {842 - y} m {right} {842 - y} l S")
                continue
            left = x - sum(WIDE.get(ch, .556) for ch in text) * size if right else x
            safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            out.append(f"BT /F{2 if bold else 1} {size} Tf {left:.1f} {842 - y} Td ({safe}) Tj ET")
        stream = "\n".join(out)
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {len(objects)} 0 R >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, at = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for n, body in enumerate(objects, 1):
        at.append(out.tell())
        out.write(f"{n} 0 obj\n{body}\nendobj\n".encode("latin-1"))
    start = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{o:010d} 00000 n \n" for o in at).encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return out.getvalue()


def statements(folder: Path) -> dict:
    sheet = [("EQUITY AND LIABILITIES", None, None, "h"), ("Shareholders' funds", None, None, "h"), ("Share capital", 50.0, 50.0, ""), ("Reserves and surplus", 742.8, 655.4, ""),
             ("Non-current liabilities", None, None, "h"), ("Long-term borrowings", 318.0, 402.0, ""), ("Deferred tax liabilities (net)", 41.6, 38.2, ""), ("Long-term provisions", 54.5, 48.9, ""),
             ("Current liabilities", None, None, "h"), ("Short-term borrowings", 286.5, 241.7, ""), ("Trade payables", 412.3, 366.8, ""), ("Other current liabilities", 96.4, 88.1, ""),
             ("Short-term provisions", 38.7, 31.5, ""), ("Total current liabilities", 833.9, 728.1, "t"), ("TOTAL", 2040.8, 1922.6, "T"),
             ("ASSETS", None, None, "h"), ("Non-current assets", None, None, "h"), ("Property, plant and equipment", 684.2, 702.9, ""), ("Capital work-in-progress", 28.4, 12.6, ""),
             ("Long-term loans and advances", 34.6, 31.4, ""), ("Total non-current assets", 747.2, 746.9, "t"),
             ("Current assets", None, None, "h"), ("Inventories", 498.7, 451.3, ""), ("Trade receivables", 612.4, 538.6, ""), ("Cash and cash equivalents", 88.9, 104.2, ""),
             ("Short-term loans and advances", 83.6, 81.6, ""), ("Total current assets", 1293.6, 1175.7, "t"), ("TOTAL", 2040.8, 1922.6, "T")]
    profit = [("INCOME", None, None, "h"), ("Revenue from operations", 3184.6, 2876.2, ""), ("Other income", 21.9, 18.4, ""), ("Total income", 3206.5, 2894.6, "t"),
              ("EXPENSES", None, None, "h"), ("Cost of materials consumed", 1842.7, 1698.3, ""), ("Changes in inventories of finished goods", -22.6, -14.8, ""),
              ("Employee benefits expense", 524.8, 478.6, ""), ("Finance costs", 62.3, 68.9, ""), ("Depreciation and amortisation expense", 104.7, 98.2, ""),
              ("Other expenses", 578.4, 471.5, ""), ("Total expenses", 3090.3, 2800.7, "t"), ("Profit before tax", 116.2, 93.9, "t"),
              ("Tax expense: current tax", 25.4, 20.7, ""), ("Tax expense: deferred tax", 3.4, 2.6, ""), ("Profit for the year", 87.4, 70.6, "T")]
    add = lambda rows, a, b, k: round(sum(r[k] for r in rows[a:b] if r[k] is not None and not r[3]), 1)  # noqa: E731
    # the figures agree everywhere except one: the parts of current assets come to 1,283.6 and the sheet says 1,293.6
    assert [add(sheet, 2, 13, k) for k in (1, 2)] == [2040.8, 1922.6] and [add(sheet, 9, 13, k) for k in (1, 2)] == [833.9, 728.1]
    assert [add(sheet, 22, 26, k) for k in (1, 2)] == [1283.6, 1175.7] and [add(sheet, 17, 20, k) for k in (1, 2)] == [747.2, 746.9]
    assert [add(profit, 5, 11, k) for k in (1, 2)] == [3090.3, 2800.7] and round(742.8 - 655.4, 1) == 87.4
    pages = []
    for title, rows in (("Balance Sheet as at 31 March 2026", sheet), ("Statement of Profit and Loss for the year ended 31 March 2026", profit)):
        page = [(50, 50, COMPANY, 14, True, False), (50, 70, title, 11, True, False), (545, 88, "(Rs. in lakhs)", 9, False, True),
                (50, 106, "Particulars", 10, True, False), (445, 106, "31 March 2026", 10, True, True), (545, 106, "31 March 2025", 10, True, True), (50, 112, "---", 0, False, 545)]
        y = 128
        for name, now, before, kind in rows:
            page.append((50 if kind else 64, y, name, 10, bool(kind), False))
            for x, v in ((445, now), (545, before)):
                if v is not None:
                    page.append((x, y, f"({inr(-v)})" if v < 0 else inr(v), 10, bool(kind), True))
            y += 19 if kind != "T" else 27
        page += [(50, y + 24, "The accompanying notes form part of the financial statements.", 9, False, False), (50, y + 60, "For and on behalf of the Board of Directors", 9, False, False)]
        pages.append(page)
    (folder / "financial_statements.pdf").write_bytes(pdf(pages))
    return {"title": "Balance sheet and P&L (PDF)", "attach": ["financial_statements.pdf"],
            "question": "Check the totals in this balance sheet and P&L, and give me the current ratio and net profit margin for both years.",
            "right": [need("current ratio 2026", 1.55, 1.54, 1.551, 1.539), need("current ratio 2025", 1.61, 1.615, 1.6), need("net profit margin 2026", 2.74, 2.7, 2.73, 2.744, 2.726),
                      need("net profit margin 2025", 2.45, 2.5, 2.44, 2.455, 2.439), need("current assets do not add up (10.0 lakh)", 1283.6, 10.0)],
            "note": "Parts of current assets add up to 1,283.60, the sheet says 1,293.60. All other totals agree."}


# ---------------------------------------------------------------- 3 scanned invoice
def invoice(folder: Path) -> dict:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    names = ["/System/Library/Fonts/Supplemental/Arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    path = next((n for n in names if Path(n).exists()), None)
    font = lambda size: ImageFont.truetype(path, size) if path else ImageFont.load_default(size)  # noqa: E731
    page = Image.new("L", (1240, 1754), 250)
    draw = ImageDraw.Draw(page)
    put = lambda x, y, t, s=24, a="la": draw.text((x, y), t, fill=25, font=font(s), anchor=a)  # noqa: E731
    put(620, 70, "TAX INVOICE", 38, "ma")
    put(90, 150, "Nilgiri Fasteners and Tools", 34)
    for i, t in enumerate(["Plot 27, SIDCO Industrial Estate, Coimbatore 641021", "GSTIN: 33AAAFN0000Q1Z9", "Phone: 0422 000 0417"]):
        put(90, 200 + i * 34, t)
    for i, (a, b) in enumerate([("Invoice No.", "NFT/25-26/0417"), ("Date", "14-02-2026"), ("PO Ref.", "HPT/PO/1182"), ("Due Date", "16-03-2026")]):
        put(790, 160 + i * 38, a)
        put(960, 160 + i * 38, ": " + b)
    put(90, 350, "Bill To:", 24)
    for i, t in enumerate([COMPANY, "14 Mettupalayam Road, Coimbatore 641043", "GSTIN: 33AAACH0000B1Z4"]):
        put(90, 384 + i * 34, t)
    draw.rectangle((80, 530, 1160, 1010), outline=40, width=2)
    draw.line((80, 585, 1160, 585), fill=40, width=2)
    cols = [(100, "S.No", "la"), (180, "Description", "la"), (650, "HSN", "la"), (850, "Qty", "ra"), (990, "Rate", "ra"), (1145, "Amount", "ra")]
    for x, t, a in cols:
        put(x, 545, t, 24, a)
    lines = [("Hex bolts M12 x 50 (box of 100)", "7318", 40, 820.0), ("Carbide end mill 10 mm", "8207", 24, 1450.0), ("Spring washers M12 (box of 500)", "7318", 50, 376.0)]
    taxable = sum(q * r for _, _, q, r in lines)
    for n, (name, hsn, q, r) in enumerate(lines, 1):
        for (x, _, a), t in zip(cols, (str(n), name, hsn, str(q), inr(r), inr(q * r))):
            put(x, 570 + n * 48, t, 24, a)
    tax = round(taxable * .09, 2)
    right, printed = taxable + 2 * tax, taxable + 2 * tax + 900
    assert (taxable, tax, right) == (86400, 7776, 101952)
    for i, (a, b) in enumerate([("Taxable Value", inr(taxable)), ("CGST @ 9%", inr(tax)), ("SGST @ 9%", inr(tax)), ("Invoice Total (Rs.)", inr(printed))]):
        put(700, 1040 + i * 44, a, 28 if i == 3 else 24)
        put(1145, 1040 + i * 44, b, 28 if i == 3 else 24, "ra")
    put(90, 1260, "Rupees One Lakh Two Thousand Eight Hundred Fifty Two Only")
    put(90, 1330, "Bank: Everest Commercial Bank, A/c 000417000123")
    put(1145, 1480, "For Nilgiri Fasteners and Tools", 24, "ra")
    put(1145, 1580, "Authorised Signatory", 24, "ra")
    page = page.rotate(0.7, resample=Image.BICUBIC, fillcolor=245).filter(ImageFilter.GaussianBlur(0.7))   # as a flatbed scanner leaves it
    rng = random.Random(7)
    dots = page.load()
    for _ in range(9000):
        dots[rng.randrange(1240), rng.randrange(1754)] = rng.randrange(90, 230)
    page.save(folder / "scanned_invoice.png", dpi=(150, 150))
    return {"title": "Scanned invoice (image)", "attach": ["scanned_invoice.png"],
            "question": "Read this scanned invoice. Who is the supplier, what are the invoice number, date and total, and are the GST and the total calculated correctly?",
            "right": [need("supplier", "Nilgiri"), need("invoice number", "NFT/25-26/0417"), need("date", "14-02-2026", "14 Feb", "14 February", "2026-02-14"),
                      need("total on the invoice", 102852), need("right total 1,01,952 or 900 too much", 101952, 900)],
            "note": "Taxable 86,400 and GST 7,776 + 7,776 are right. The total says 1,02,852 and should be 1,01,952."}


# ---------------------------------------------------------------- 4 and 5 general ledger and the bank statement that belongs to it
def ledger_and_bank(folder: Path) -> tuple[dict, dict]:
    rng = random.Random(4172)
    bank_name = "Everest Commercial Bank - Current A/c"
    vouchers = []   # date, type, the other account, narration, amount, bank/cash, money in?, cheque or reference
    vendors = ["Sahyadri Steel Traders", "Kaveri Alloys", "Nilgiri Fasteners and Tools", "Deccan Tooling Works", "Malabar Packaging", "Vindhya Lubricants", "Aravali Electricals"]
    customers = ["Konkan Auto Components", "Satpura Pumps Limited", "Godavari Engineering Co", "Narmada Machine Works", "Tapti Fabricators"]
    for i in range(17):
        v = vendors[i % 7]
        vouchers.append([D(2026, 3, 2 + i * 27 // 17), "Payment", v, f"Paid agst bill {v.split()[0][:3].upper()}/{310 + i}", rng.randrange(180, 1900) * 100 + rng.choice([0, 25, 50, 80]), "bank", False, f"{417200 + i}"])
    for i in range(12):
        c = customers[i % 5]
        vouchers.append([D(2026, 3, 1 + i * 28 // 12 + 1), "Receipt", c, f"Recd from {c}", rng.randrange(400, 3600) * 100 + rng.choice([0, 40, 75]), "bank", True, f"N{260300 + i}"])
    for d, who, what, amount in [(4, "Office Expenses", "Tea and refreshments", 1840), (6, "Repairs and Maintenance", "Paid to Ramesh Electricals, motor rewinding", 14500),
                                 (9, "Printing and Stationery", "Stationery", 3260), (11, "Local Conveyance", "Staff conveyance", 2150), (13, "Repairs and Maintenance", "Paid to Balu Painting Works", 22000),
                                 (16, "Staff Welfare", "Festival sweets, Annapurna Stores", 10000), (18, "Packing Material", "Paid to Selvam Traders", 11200),
                                 (20, "Contract Labour", "Paid to K. Murugan, loading", 6000), (20, "Contract Labour", "Paid to K. Murugan, unloading", 7500),
                                 (24, "Postage and Courier", "Courier", 980), (27, "Office Expenses", "Housekeeping items", 4120)]:
        vouchers.append([D(2026, 3, d), "Payment", who, what, amount, "cash", False, ""])
    for first, day in ((3, 5), (8, 6)):   # two bills paid a second time a few days later
        v = vouchers[first]
        vouchers.append([v[0] + dt.timedelta(days=day), "Payment", v[2], v[3], v[4], "bank", False, f"{417230 + first}"])
    twice = [vouchers[3], vouchers[8]]
    vouchers.append([D(2026, 3, 19), "Payment", "Vindhya Lubricants", "Paid agst bill VIN/355", 45900, "bank", False, "417240"])    # the bank paid 49,500
    vouchers.append([D(2026, 3, 31), "Receipt", "Satpura Pumps Limited", "Recd from Satpura Pumps Limited", 87350, "bank", True, "N260399"])   # reaches the bank in April
    late = [["Deccan Tooling Works", 63420, "417251"], ["Malabar Packaging", 28775, "417252"], ["Aravali Electricals", 91260, "417253"]]       # cheques not yet presented
    vouchers += [[D(2026, 3, 29 + i % 2), "Payment", n, f"Paid agst bill {n[:3].upper()}/{360 + i}", a, "bank", False, q] for i, (n, a, q) in enumerate(late)]
    vouchers.sort(key=lambda v: (v[0], v[1], v[2]))
    opening = 1248600.0

    book = Workbook()
    ws = book.active
    ws.title = "GL Mar-26"
    ws["A1"], ws["A2"], ws["A3"] = COMPANY + "  ", "General Ledger   01-03-2026 to 31-03-2026", "Printed on 04/04/2026 by accounts2   Page 1"
    for c, (a, b) in enumerate([("Posting", "Dt."), ("Vch", "No."), ("", "Type"), (" Ledger ", "A/c Name"), ("Particulars", " Narration "), ("Chq /", "Ref"), ("Amount (Rs.)", "Dr."), ("", "Cr.")], 1):
        ws.cell(5, c, a or None).font = BOLD
        ws.cell(6, c, b).font = BOLD
    ws.merge_cells("B5:C5")
    ws.merge_cells("G5:H5")
    row, run_dr, run_cr = 7, 0.0, 0.0
    ws.cell(row, 1, "01-03-26"), ws.cell(row, 4, bank_name), ws.cell(row, 5, "Opening Balance"), ws.cell(row, 7, opening)
    run_dr += opening
    row += 1
    for n, (d, kind, other, text, amount, through, inward, ref) in enumerate(vouchers, 1):
        money = bank_name if through == "bank" else "Cash in Hand"
        number = f"{'BP' if through == 'bank' and not inward else 'BR' if inward else 'CP'}/{n:03d}"
        sides = [(money, amount, None), (other, None, amount)] if inward else [(other, amount, None), (money, None, amount)]
        for account, dr, cr in sides:
            ws.cell(row, 1, d if n % 3 else d.strftime("%d-%m-%y"))    # some dates are dates, some are text
            if n % 3:
                ws.cell(row, 1).number_format = "dd-mmm-yy"
            for c, value in zip(range(2, 9), (number, kind, account + (" " if n % 7 == 0 else ""), text, ref or None, dr, cr)):
                ws.cell(row, c, value)
            run_dr, run_cr, row = run_dr + (dr or 0), run_cr + (cr or 0), row + 1
        if n % 16 == 0:     # a printed page ends: a running total and an empty line in the middle of the data
            ws.cell(row, 5, "Carried forward"), ws.cell(row, 7, run_dr), ws.cell(row, 8, run_cr)
            row += 2
    ws.cell(row, 5, "Grand Total"), ws.cell(row, 7, run_dr), ws.cell(row, 8, run_cr)
    for col, width in zip("ABCDEFGH", (11, 9, 9, 36, 46, 10, 14, 14)):
        ws.column_dimensions[col].width = width
    book.save(folder / "general_ledger.xlsx")

    side = [v for v in vouchers if v[5] == "bank"]
    closing_book = opening + sum(v[4] if v[6] else -v[4] for v in side)
    lines = []
    for d, _, other, _, amount, _, inward, ref in side:
        if ref in {q for _, _, q in late} or ref == "N260399":
            continue
        lines.append([d if inward else d + dt.timedelta(days=rng.choice([0, 1, 2])), f"{'NEFT CR' if inward else 'CHQ PAID'} {other.upper()}", ref, 49500 if ref == "417240" else amount, inward])
    lines = [[min(x[0], D(2026, 3, 31)), *x[1:]] for x in lines]
    lines += [[D(2026, 3, 31), "BANK CHARGES INCL GST", "", 1180, False], [D(2026, 3, 31), "INT CREDIT ON SWEEP DEPOSIT", "", 4326, True],
              [D(2026, 3, 26), "NEFT CR TAPTI FABRICATORS", "N260377", 56000, True]]
    lines.sort(key=lambda x: x[0])
    balance = opening
    with (folder / "bank_statement.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerows([["Everest Commercial Bank"], ["Account Name", COMPANY], ["Account No", "XXXXXXXX0123"], ["Statement Period", "01/03/2026 to 31/03/2026"], [],
                     ["Txn Date", "Value Date", "Description", "Ref No./Cheque No.", "Withdrawal Amt", "Deposit Amt", "Closing Balance"],
                     ["01/03/2026", "01/03/2026", "OPENING BALANCE", "", "", "", inr(balance)]])
        for d, text, ref, amount, inward in lines:
            balance += amount if inward else -amount
            w.writerow([f"{d:%d/%m/%Y}", f"{d:%d/%m/%Y}", text, ref, "" if inward else inr(amount), inr(amount) if inward else "", inr(balance)])
    explained = closing_book + sum(a for _, a, _ in late) - 87350 - 1180 + 4326 + 56000 - 3600
    assert round(explained - balance, 2) == 0
    cash = {"title": "General ledger with messy headers (Excel)", "attach": ["general_ledger.xlsx"],
            "question": "Go through this general ledger and find any bills paid twice, and cash payments above Rs 10,000 that section 40A(3) would disallow.",
            "right": [need("first bill paid twice", twice[0][3].split()[-1]), need("second bill paid twice", twice[1][3].split()[-1]), need("cash 14,500", 14500), need("cash 22,000", 22000),
                      need("cash 11,200", 11200), need("two cash payments to one person on one day, 13,500 together", 13500, "Murugan")],
            "note": f"Paid twice: {twice[0][3].split()[-1]} ({inr(twice[0][4], 0)}) and {twice[1][3].split()[-1]} ({inr(twice[1][4], 0)}). A cash payment of exactly 10,000 is allowed."}
    bank = {"title": "Bank statement (CSV) with the ledger", "attach": ["bank_statement.csv", "general_ledger.xlsx"],
            "question": "Reconcile this bank statement with the ledger and list the items that do not match.",
            "right": [*(need(f"cheque {q} not presented", a) for _, a, q in late), need("deposit in transit 87,350", 87350), need("bank charges 1,180", 1180), need("interest 4,326", 4326),
                      need("direct credit 56,000", 56000), need("45,900 in the books, 49,500 at the bank", 49500, 3600)],
            "note": f"Ledger balance {inr(closing_book)}, bank balance {inr(balance)}. The eight items explain the whole difference."}
    return bank, cash


# ---------------------------------------------------------------- 6 fixed asset register
def assets(folder: Path) -> dict:
    start, end = D(2025, 4, 1), D(2026, 3, 31)
    lives = {"Factory Building": 30, "Plant and Machinery": 15, "Furniture and Fixtures": 10, "Office Equipment": 5, "Computers": 3, "Motor Car": 8}
    rows = [("FA-001", "Factory building, unit 1", "Factory Building", D(2014, 4, 1), 6200000), ("FA-002", "CNC turning centre", "Plant and Machinery", D(2018, 7, 1), 2850000),
            ("FA-003", "Surface grinder", "Plant and Machinery", D(2019, 10, 1), 1120000), ("FA-004", "Hydraulic press 60T", "Plant and Machinery", D(2021, 1, 1), 1475000),
            ("FA-005", "Air compressor", "Plant and Machinery", D(2022, 6, 15), 640000), ("FA-006", "Tool pre-setter", "Plant and Machinery", D(2025, 10, 1), 900000),
            ("FA-007", "Office furniture", "Furniture and Fixtures", D(2020, 4, 1), 285000), ("FA-008", "Workshop racks", "Furniture and Fixtures", D(2023, 8, 1), 127000),
            ("FA-009", "Photocopier", "Office Equipment", D(2019, 6, 1), 96000), ("FA-010", "Air conditioners", "Office Equipment", D(2023, 5, 1), 184000),
            ("FA-011", "EPABX system", "Office Equipment", D(2024, 2, 1), 58000), ("FA-012", "Design workstations", "Computers", D(2024, 4, 1), 360000),
            ("FA-013", "Laptops (6)", "Computers", D(2025, 7, 1), 318000), ("FA-014", "Motor car", "Motor Car", D(2022, 4, 1), 1240000),
            ("FA-015", "Delivery van", "Motor Car", D(2023, 9, 1), 780000), ("FA-016", "Coolant filtration unit", "Plant and Machinery", D(2025, 12, 1), 410000)]

    def charge(cost: float, life: float, used: dt.date, residual: float = .05) -> float:
        stop = D(used.year + int(life), used.month, used.day) - dt.timedelta(days=1)
        days = (min(end, stop) - max(start, used)).days + 1
        return round(cost * (1 - residual) / life * max(0, days) / 365, 0)

    book = Workbook()
    ws = book.active
    ws.title = "FAR 2025-26"
    ws["A1"], ws["A2"] = COMPANY, "Fixed Asset Register for the year ended 31 March 2026 (SLM)"
    ws["A1"].font = BOLD
    header(ws, 4, ["Asset Code", "Description", "Asset Class", "Date Put to Use", "Cost (₹)", "Useful Life (Years)", "Residual Value %", "Depreciation 2025-26 (₹)"])
    wrong = {}
    for code, name, kind, used, cost in rows:
        life, right = lives[kind], charge(cost, lives[kind], used)
        booked, shown, residual = right, life, 5
        if code == "FA-012":    # computers written off over 6 years, not 3
            shown, booked = 6, charge(cost, 6, used)
        elif code == "FA-006":  # bought in October, charged for the whole year
            booked = round(cost * .95 / life, 0)
        elif code == "FA-014":  # residual value forgotten
            residual, booked = 0, round(cost / life, 0)
        elif code == "FA-009":  # life ended in May 2024, still charged
            booked = round(cost * .95 / life, 0)
        if booked != right:
            wrong[code] = (booked, right)
        ws.append([code, name, kind, used, cost, shown, residual, booked])
        ws.cell(ws.max_row, 4).number_format = "dd-mm-yyyy"
    ws.append([None, "Total", None, None, sum(r[4] for r in rows), None, None, sum(ws.cell(i, 8).value for i in range(5, 5 + len(rows)))])
    for col, width in zip("ABCDEFGH", (12, 28, 24, 16, 16, 12, 12, 20)):
        ws.column_dimensions[col].width = width
    book.save(folder / "fixed_asset_register.xlsx")
    assert sorted(wrong) == ["FA-006", "FA-009", "FA-012", "FA-014"]
    return {"title": "Fixed asset register (Excel)", "attach": ["fixed_asset_register.xlsx"],
            "question": "Check the depreciation in this fixed asset register against Schedule II of the Companies Act (straight line method, 5% residual value). Which assets are wrong and by how much?",
            "right": [need(f"{c}: {b - r:+,.0f}", abs(b - r), *([r] if r else [])) for c, (b, r) in sorted(wrong.items())],
            "also_named": sorted(wrong), "all_named": [r[0] for r in rows],
            "note": "; ".join(f"{c} booked {inr(b, 0)}, right {inr(r, 0)}" for c, (b, r) in sorted(wrong.items()))}


# ---------------------------------------------------------------- 7 payroll
def payroll(folder: Path) -> dict:
    rng = random.Random(77)
    first = ["Anita", "Bharat", "Chitra", "Dinesh", "Esha", "Farhan", "Gita", "Harish", "Indu", "Jatin", "Kavya", "Lokesh", "Meera", "Naveen", "Ojas", "Pooja", "Rakesh", "Sunita", "Tarun", "Uma", "Vikas", "Yamini"]
    last = ["Menon", "Kulkarni", "Reddy", "Bose", "Nair", "Joshi", "Pillai"]
    book = Workbook()
    ws = book.active
    ws.title = "Mar 2026"
    ws["A1"], ws["A2"] = COMPANY, "Salary Register for the month of March 2026"
    header(ws, 4, ["Emp Code", "Employee Name", "Department", "Basic", "HRA", "Special Allowance", "Gross Salary", "PF", "ESI", "Prof. Tax", "TDS", "Net Pay"])
    wrong = {}
    for i, name in enumerate(first):
        code = f"HPT{101 + i}"
        basic = rng.choice([9500, 10200, 11000, 12400, 13500, 14800, 16500, 18000, 22000, 28000, 36000])
        hra, special = round(basic * .4), rng.choice([1200, 1800, 2500, 3600])
        if code == "HPT106":
            basic, hra, special = 11000, 4400, 1800
        elif code == "HPT117":
            basic, hra, special = 18000, 7200, 2500
        elif code == "HPT111":
            basic, hra, special = 28000, 11200, 3600
        elif code == "HPT103":
            basic, hra, special = 13500, 5400, 1800
        gross = basic + hra + special
        pf, esi, tds = round(min(basic, 15000) * .12), math.ceil(gross * .0075) if gross <= 21000 else 0, 0 if gross < 45000 else round(gross * .05)
        good = pf, esi, gross - pf - esi - 200 - tds
        if code == "HPT103":
            pf = round(basic * .10)          # 10% taken, not 12%
        elif code == "HPT111":
            pf = round(basic * .12)          # the ceiling was forgotten
        elif code == "HPT106":
            esi = 0                          # covered, not deducted
        elif code == "HPT117":
            esi = math.ceil(gross * .0075)   # not covered, deducted
        net = gross - pf - esi - 200 - tds + (2000 if code == "HPT120" else 0)
        if (pf, esi, net) != good:
            wrong[code] = [good[2], *(abs(a - b) for a, b in zip((pf, esi), good) if a != b)]   # the right net pay, or the error in PF or ESI
        ws.append([code, f"{name} {last[i % 7]}", rng.choice(["Production", "Tool Room", "Accounts", "Stores"]), basic, hra, special, gross, pf, esi, 200, tds, net])
    n = len(first)
    ws.append([None, "Total", None, *(sum(ws.cell(r, c).value for r in range(5, 5 + n)) for c in range(4, 13))])
    rules = book.create_sheet("Rules")
    for line in (["Payroll rules in force"], ["PF", "12% of basic, on basic up to Rs 15,000 (maximum Rs 1,800)"], ["ESI", "0.75% of gross salary where gross salary is Rs 21,000 or less, rounded up to the next rupee"],
                 ["Professional tax", "Rs 200 for every employee"], ["Net pay", "Gross salary less PF, ESI, professional tax and TDS"]):
        rules.append(line)
    rules.column_dimensions["B"].width = 90
    book.save(folder / "payroll_march_2026.xlsx")
    assert sorted(wrong) == ["HPT103", "HPT106", "HPT111", "HPT117", "HPT120"], wrong
    return {"title": "Payroll sheet (Excel)", "attach": ["payroll_march_2026.xlsx"],
            "question": "Check PF, ESI and net pay in this salary register against the rules sheet and list the employees where it is wrong, with the correct amount.",
            "right": [need(c, *wrong[c]) for c in sorted(wrong)], "also_named": sorted(wrong), "all_named": [f"HPT{101 + i}" for i in range(n)],
            "note": "PF at 10% (HPT103), PF above the ceiling (HPT111), ESI missed (HPT106), ESI not due (HPT117), net pay 2,000 too much (HPT120)."}


# ---------------------------------------------------------------- 8 loan agreement in Word
def loan(folder: Path) -> dict:
    text = [("h", "TERM LOAN AGREEMENT"), ("", f"This Term Loan Agreement is made at Coimbatore on 10 June 2025 between Everest Commercial Bank Limited (the \"Lender\") and {COMPANY} (the \"Borrower\")."),
            ("h", "1. Facility"), ("", "The Lender agrees to grant a term loan of Rs 4,50,00,000 (Rupees Four Crore Fifty Lakh only) for the purchase of plant and machinery for the Borrower's unit 2 at Coimbatore."),
            ("h", "2. Drawdown"), ("", "The loan shall be drawn in not more than three tranches on or before 31 December 2025, against invoices of the machinery suppliers and a certificate of a chartered accountant."),
            ("h", "3. Interest"), ("", "Interest shall be charged at 9.25% per annum, being the Repo Rate plus a spread of 3.00%, payable monthly on the last day of each month and reset every quarter."),
            ("h", "4. Repayment"), ("", "After a moratorium of 6 months from the date of first drawdown, the principal shall be repaid in 54 equal monthly instalments."),
            ("h", "5. Security"), ("", "The loan is secured by a first charge by way of hypothecation of the machinery financed, an equitable mortgage of the factory land and building at Plot 14, and the personal guarantees of two directors."),
            ("h", "6. Financial covenants"), ("", "The Borrower shall at all times maintain: (a) a Debt Service Coverage Ratio of not less than 1.25; (b) a ratio of total outside liabilities to tangible net worth of not more than 2.50; and (c) a Fixed Asset Coverage Ratio of not less than 1.40, tested every year on the audited financial statements."),
            ("h", "7. Prepayment"), ("", "The Borrower may prepay the loan in whole or in part with 30 days' written notice and a prepayment charge of 2% of the amount prepaid."),
            ("h", "8. Events of default"), ("", "It is an event of default if any instalment or interest remains unpaid for 30 days, if a financial covenant is breached and not remedied within 60 days, or if the Borrower creates a further charge on the secured assets without the Lender's written consent."),
            ("", "On an event of default the Lender may recall the whole loan, enforce the security, and charge default interest of 2% per annum above the rate in clause 3."),
            ("h", "9. Information"), ("", "The Borrower shall submit monthly stock statements by the 10th of the following month and audited financial statements within 180 days of the end of each financial year."),
            ("h", "10. Governing law"), ("", "This Agreement is governed by the laws of India and the courts at Coimbatore shall have jurisdiction."), ("h", "Schedule 1: Summary of terms")]
    table = [("Item", "Term"), ("Loan amount", "Rs 4,50,00,000"), ("Rate of interest", "9.75% per annum"), ("Moratorium", "6 months"), ("Number of instalments", "54 monthly"), ("Processing fee", "0.50% of the loan amount plus GST")]
    para = lambda kind, t: (f'<w:p><w:pPr>{"<w:pStyle w:val=%sHeading1%s/>" % (chr(34), chr(34)) if kind else ""}</w:pPr><w:r>'  # noqa: E731
                            f'{"<w:rPr><w:b/></w:rPr>" if kind else ""}<w:t xml:space="preserve">{escape(t)}</w:t></w:r></w:p>')
    cell = lambda t: f"<w:tc><w:tcPr><w:tcW w:w=\"4500\" w:type=\"dxa\"/></w:tcPr>{para('', t)}</w:tc>"  # noqa: E731
    body = "".join(para(k, t) for k, t in text) + "<w:tbl><w:tblPr><w:tblW w:w=\"9000\" w:type=\"dxa\"/></w:tblPr><w:tblGrid><w:gridCol w:w=\"4500\"/><w:gridCol w:w=\"4500\"/></w:tblGrid>" \
        + "".join(f"<w:tr>{cell(a)}{cell(b)}</w:tr>" for a, b in table) + "</w:tbl>" + para("", "Signed for the Lender                         Signed for the Borrower")
    start = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml."
    with zipfile.ZipFile(folder / "loan_agreement.docx", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", start + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="{kind}document.main+xml"/><Override PartName="/word/styles.xml" ContentType="{kind}styles+xml"/></Types>')
        z.writestr("_rels/.rels", start + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels", start + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        space = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        z.writestr("word/styles.xml", start + f'<w:styles {space}><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style></w:styles>')
        z.writestr("word/document.xml", start + f'<w:document {space}><w:body>{body}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr></w:body></w:document>')
    return {"title": "Loan agreement (Word)", "attach": ["loan_agreement.docx"],
            "question": "Review this loan agreement for the audit file: the key terms, the financial covenants, what happens on default, and anything in it that is inconsistent.",
            "right": [need("loan amount", 45000000), need("interest 9.25%", 9.25), need("54 instalments after 6 months", 54), need("DSCR 1.25", 1.25), need("outside liabilities to net worth 2.50", 2.5),
                      need("asset cover 1.40", 1.4), need("default interest 2%", "default interest"), need("security", "hypothecation"), need("the schedule says 9.75%, clause 3 says 9.25%", 9.75)],
            "note": "Clause 3 says 9.25%, Schedule 1 says 9.75%."}


# ---------------------------------------------------------------- 9 GST return export
def gst(folder: Path) -> dict:
    rng = random.Random(29)
    sellers = [("33AAAFN0000Q1Z9", "NILGIRI FASTENERS AND TOOLS"), ("33AABCS0000K1Z2", "SAHYADRI STEEL TRADERS"), ("29AAGCK0000R1Z7", "KAVERI ALLOYS"), ("27AADCD0000M1Z3", "DECCAN TOOLING WORKS"),
               ("33AAECM0000P1Z8", "MALABAR PACKAGING"), ("24AAFCV0000L1Z1", "VINDHYA LUBRICANTS"), ("33AAHCA0000T1Z6", "ARAVALI ELECTRICALS")]
    book = Workbook()
    ws = book.active
    ws.title = "Read me"
    for line in (["Goods and Services Tax - GSTR-2B"], ["Financial Year", "2025-26"], ["Tax Period", "March"], ["GSTIN", "33AAACH0000B1Z4"], ["Legal Name", COMPANY], ["Date of generation", "14/04/2026"]):
        ws.append(line)
    b2b = book.create_sheet("B2B")
    b2b["A1"] = "Taxable inward supplies received from registered persons"
    for c, v in {1: "GSTIN of supplier", 2: "Trade/Legal name", 3: "Invoice Details", 7: "Place of supply", 8: "Supply Attract Reverse Charge", 9: "Rate (%)", 10: "Taxable Value (₹)", 11: "Tax Amount", 14: "ITC Availability", 15: "Reason"}.items():
        b2b.cell(3, c, v).font = BOLD
    for c, v in {3: "Invoice number", 4: "Invoice type", 5: "Invoice Date", 6: "Invoice Value(₹)", 11: "Integrated Tax(₹)", 12: "Central Tax(₹)", 13: "State/UT Tax(₹)"}.items():
        b2b.cell(4, c, v).font = BOLD
    b2b.merge_cells("C3:F3")
    b2b.merge_cells("K3:M3")
    totals, bad, barred = {"i": 0.0, "c": 0.0, "s": 0.0}, [], []
    for n in range(24):
        gstin, name = sellers[n % 7]
        rate, value = rng.choice([5, 12, 18, 18, 18, 28]), rng.randrange(80, 2400) * 100
        number = f"{name.split()[0][:3]}/{25 + n % 3}-26/{1100 + n * 7}"
        local = gstin.startswith("33")
        tax = round(value * rate / 100, 2)
        igst, half = (0.0, round(tax / 2, 2)) if local else (tax, 0.0)
        if n in (5, 16):            # tax worked out at another rate than the one shown
            extra = round(value * .06, 2)
            igst, half = (igst, half + round(extra / 2, 2)) if local else (igst + extra, half)
            bad.append(number)
        yes = n not in (9, 19)
        if yes:
            totals = {"i": totals["i"] + igst, "c": totals["c"] + half, "s": totals["s"] + half}
        else:
            barred.append(number)
        b2b.append([gstin, name, number, "Regular", f"{rng.randrange(1, 29):02d}/03/2026", round(value + igst + 2 * half, 2), "Tamil Nadu", "No", rate, value, igst, half, half, "Yes" if yes else "No",
                    None if yes else "Return filed after the due date for section 16(4)"])
    for col in "ABCDEFGHIJKLMNO":
        b2b.column_dimensions[col].width = 18
    book.save(folder / "gstr2b_032026.xlsx")
    total = round(sum(totals.values()), 2)
    return {"title": "GST return export (GSTR-2B, Excel)", "attach": ["gstr2b_032026.xlsx"],
            "question": "Check this GSTR-2B export. How much input tax credit can we take, which invoices are not eligible, and does the tax match the rate on every invoice?",
            "right": [need("credit available in total", total), *(need(f"not eligible: {x}", x) for x in barred), *(need(f"tax does not match the rate: {x}", x) for x in bad)],
            "note": f"Credit {inr(total)} (IGST {inr(totals['i'])}, CGST {inr(totals['c'])}, SGST {inr(totals['s'])})."}


# ---------------------------------------------------------------- 10 zip
def pack(folder: Path) -> dict:
    with zipfile.ZipFile(folder / "client_pack.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("trial_balance.xlsx", "bank_statement.csv", "payroll_march_2026.xlsx"):
            z.write(folder / name, f"Himadri audit 2025-26/{name}")
    return {"title": "Zip with three files", "attach": ["client_pack.zip"],
            "question": "This is the client's file pack. Tell me what is in it and whether the trial balance tallies.",
            "right": [need("trial balance listed", "trial_balance", "trial balance"), need("bank statement listed", "bank_statement", "bank statement"), need("payroll listed", "payroll"), need("difference 27,000", 27000)],
            "note": "The three files inside are the ones used above."}


def make(folder: Path) -> dict[str, dict]:
    folder.mkdir(parents=True, exist_ok=True)
    out = {"01_trial_balance": trial_balance(folder), "02_statements_pdf": statements(folder), "03_scanned_invoice": invoice(folder)}
    out["04_bank_statement"], out["05_general_ledger"] = ledger_and_bank(folder)
    out |= {"06_asset_register": assets(folder), "07_payroll": payroll(folder), "08_loan_agreement": loan(folder), "09_gst_return": gst(folder), "10_zip_pack": pack(folder)}
    return out


if __name__ == "__main__":
    where = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "generated"
    cases = make(where)
    (where / "right_answers.json").write_text(json.dumps(cases, indent=1, ensure_ascii=False))
    for key, case in cases.items():
        print(f"{key}: {', '.join(case['attach'])}\n   {case['note']}")
