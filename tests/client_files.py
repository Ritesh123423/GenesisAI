"""Synthetic client files for many audit areas, each with errors planted on purpose, so the procedures can be measured.

Every builder returns (workbook, planted) where ``planted`` lists what an auditor should find. The files look like
what clients send: a title or two above the headings, odd column names, totals at the bottom.
"""

from __future__ import annotations

import datetime as dt
import random

from openpyxl import Workbook

END = dt.date(2026, 3, 31)
START = dt.date(2025, 4, 1)


def _sheet(book, name, titles, headings, rows, total_of=()):
    ws = book.create_sheet(name)
    for t in titles:
        ws.append([t])
    ws.append([])
    ws.append(headings)
    for r in rows:
        ws.append(r)
    if total_of:
        ws.append(["Total"] + [sum((r[i] or 0) for r in rows) if i in total_of else None for i in range(1, len(headings))])
    return ws


def _book():
    b = Workbook()
    b.remove(b.active)
    return b


def fixed_assets():
    """A fixed asset register: opening, additions, deletions, closing cost; depreciation by rate."""
    rnd = random.Random(1)
    rows, planted = [], []
    for i in range(1, 31):
        opening = rnd.randrange(50_000, 900_000, 100)
        add = rnd.choice([0, 0, rnd.randrange(10_000, 200_000, 100)])
        dele = rnd.choice([0, 0, 0, min(opening, rnd.randrange(5_000, 50_000, 100))])
        closing = opening + add - dele
        rate = rnd.choice([10, 15, 40, 63.16])
        dep = round(closing * rate / 100, 2)
        if i == 7:
            closing += 25_000; planted.append("roll-forward of cost wrong on asset 7")
        if i == 19:
            dep = round(dep * 1.5, 2); planted.append("depreciation of asset 19 not cost x rate")
        rows.append([f"FA-{i:03d}", f"Asset {i} {rnd.choice(['Computer', 'Furniture', 'Vehicle', 'Plant'])}",
                     opening, add, dele, closing, rate, dep])
    b = _book()
    _sheet(b, "FAR", ["ACME LIMITED", "Fixed Asset Register for the year ended 31 March 2026"],
           ["Asset Code", "Description", "Opening Cost", "Additions", "Deletions", "Closing Cost", "Rate %", "Depreciation"],
           rows, total_of=(2, 3, 4, 5, 7))
    return b, planted


def inventory():
    rnd = random.Random(2)
    rows, planted = [], []
    for i in range(1, 41):
        qty = rnd.randrange(1, 500)
        rate = round(rnd.uniform(10, 900), 2)
        value = round(qty * rate, 2)
        if i == 11:
            value = round(value + 5_000, 2); planted.append("item 11 value is not qty x rate")
        if i == 23:
            qty, value = -12, round(-12 * rate, 2); planted.append("item 23 has negative stock")
        last = START + dt.timedelta(days=rnd.randrange(0, 360))
        if i in (5, 6):
            last = dt.date(2023, 6, 30); planted.append(f"item {i} not moved for over a year")
        rows.append([f"SKU{i:04d}", f"Item {i}", qty, "Nos", rate, value, last])
    b = _book()
    _sheet(b, "Stock", ["ACME LIMITED", "Inventory as at 31.03.2026"],
           ["Item Code", "Item Name", "Qty", "UOM", "Rate", "Value", "Last Movement Date"], rows, total_of=(5,))
    return b, planted


def sales_register():
    rnd = random.Random(3)
    rows, planted = [], []
    n = 0
    for i in range(1, 61):
        n += 1
        if i == 30:
            n += 2; planted.append("invoice numbers 30-31 missing from the sequence")
        taxable = rnd.randrange(5_000, 400_000, 10)
        rate = rnd.choice([5, 12, 18, 28])
        gst = round(taxable * rate / 100, 2)
        if i == 17:
            gst = round(gst + 1_000, 2); planted.append("invoice 17 GST not taxable x rate")
        total = taxable + gst
        rows.append([dt.date(2025, 4, 1) + dt.timedelta(days=i * 5), f"INV/{n:04d}", f"Customer {rnd.randrange(1, 15)}",
                     taxable, rate, gst, total])
    rows.append(list(rows[40])); planted.append("invoice of row 41 entered twice")
    b = _book()
    _sheet(b, "Sales Register", ["ACME LIMITED", "Sales Register 01/04/2025 to 31/03/2026"],
           ["Invoice Date", "Invoice No", "Party", "Taxable Value", "GST Rate", "GST Amount", "Invoice Total"], rows,
           total_of=(3, 5, 6))
    return b, planted


def payroll():
    rnd = random.Random(4)
    rows, planted = [], []
    for i in range(1, 26):
        basic = rnd.randrange(15_000, 120_000, 100)
        hra = round(basic * 0.4, 2)
        gross = basic + hra
        pf = round(basic * 0.12, 2)
        tds = round(gross * rnd.choice([0, 0.05, 0.1]), 2)
        net = gross - pf - tds
        if i == 9:
            net += 3_000; planted.append("employee 9 net pay is not gross less deductions")
        if i == 14:
            pf = round(basic * 0.10, 2); net = gross - pf - tds; planted.append("employee 14 PF not 12% of basic")
        rows.append([f"E{i:03d}", f"Employee {i}", basic, hra, gross, pf, tds, net])
    b = _book()
    _sheet(b, "Salary Mar-26", ["ACME LIMITED", "Salary register for March 2026"],
           ["Emp Code", "Name", "Basic", "HRA", "Gross Salary", "PF", "TDS", "Net Pay"], rows, total_of=(2, 3, 4, 5, 6, 7))
    return b, planted


def trial_balance():
    rnd = random.Random(5)
    rows, planted = [], []
    dr = cr = 0.0
    for i in range(1, 31):
        amount = rnd.randrange(10_000, 5_000_000, 10)
        if i % 2:
            rows.append([f"{1000 + i}", f"Ledger {i}", amount, None]); dr += amount
        else:
            rows.append([f"{1000 + i}", f"Ledger {i}", None, amount]); cr += amount
    rows.append(["2999", "Suspense", (cr - dr) + 12_345 if cr > dr else None, (dr - cr) + 12_345 if dr >= cr else None])
    planted.append("trial balance does not agree by 12,345")
    b = _book()
    _sheet(b, "TB", ["ACME LIMITED", "Trial Balance as at 31-03-2026"], ["GL Code", "Ledger Name", "Debit", "Credit"], rows,
           total_of=(2, 3))
    return b, planted


def bank():
    """A cash book and a bank statement for the same account; some entries only on one side."""
    rnd = random.Random(6)
    book_rows, bank_rows, planted = [], [], []
    bal_b = bal_s = 500_000.0
    book_rows.append([None, "Opening Balance", None, None, bal_b])
    bank_rows.append([None, "Opening Balance", None, None, bal_s])
    for i in range(1, 41):
        day = dt.date(2026, 3, 1) + dt.timedelta(days=i % 28)
        amount = rnd.randrange(1_000, 90_000, 10)
        receipt = i % 3 == 0
        bal_b += amount if receipt else -amount
        book_rows.append([day, f"Party {i}", amount if receipt else None, None if receipt else amount, bal_b])
        if i in (12, 35):
            planted.append(f"cash book entry {i} not in the bank statement")
            continue
        bal_s += amount if receipt else -amount
        bank_rows.append([day + dt.timedelta(days=1), f"NEFT Party {i}", None if receipt else amount,
                          amount if receipt else None, bal_s])
    bal_s -= 590.0
    bank_rows.append([dt.date(2026, 3, 31), "Bank charges", 590.0, None, bal_s])
    planted.append("bank charges 590 not in the cash book")
    b = _book()
    _sheet(b, "Cash Book", ["ACME LIMITED", "Bank Book - HDFC A/c 1234 01/03/2026 to 31/03/2026"],
           ["Date", "Particulars", "Receipts", "Payments", "Balance"], book_rows)
    _sheet(b, "Bank Statement", ["HDFC BANK", "Statement 01/03/2026 to 31/03/2026"],
           ["Txn Date", "Description", "Withdrawal", "Deposit", "Closing Balance"], bank_rows)
    return b, planted


def payables():
    rnd = random.Random(7)
    rows, planted = [], []
    for i in range(1, 36):
        bands = [rnd.choice([0, rnd.randrange(1_000, 300_000, 10)]) for _ in range(4)]
        total = sum(bands)
        if i == 4:
            total += 10_000; planted.append("vendor 4 total does not equal its age bands")
        if i == 20:
            bands = [-45_000, 0, 0, 0]; total = -45_000; planted.append("vendor 20 has a debit balance")
        rows.append([f"Vendor {i}", *bands, total])
    b = _book()
    _sheet(b, "Creditors Ageing", ["ACME LIMITED", "Trade payables ageing as on 31st March 2026"],
           ["Vendor Name", "0-30 Days", "31-90 Days", "91-180 Days", "More than 180 Days", "Total Outstanding"], rows,
           total_of=(1, 2, 3, 4, 5))
    return b, planted


def loans():
    rows, planted = [], []
    for i, (opening, rate) in enumerate([(5_000_000, 9.5), (2_500_000, 10.25), (12_000_000, 8.75), (800_000, 11)], 1):
        repaid = round(opening * 0.2, 2)
        interest = round(opening * rate / 100, 2)
        if i == 3:
            interest = round(interest * 0.8, 2); planted.append("loan 3 interest is not opening x rate")
        closing = opening - repaid
        rows.append([f"Term loan {i}", opening, 0, repaid, closing, rate, interest])
    b = _book()
    _sheet(b, "Borrowings", ["ACME LIMITED", "Schedule of borrowings for FY 2025-26"],
           ["Lender", "Opening Balance", "Drawn", "Repaid", "Closing Balance", "Interest Rate %", "Interest for the year"],
           rows, total_of=(1, 2, 3, 4, 6))
    return b, planted


ALL = {"fixed assets": fixed_assets, "inventory": inventory, "sales register": sales_register, "payroll": payroll,
       "trial balance": trial_balance, "bank": bank, "trade payables": payables, "borrowings": loans}
