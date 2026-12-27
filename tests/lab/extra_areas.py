"""More synthetic client files, for audit areas the first set (tests/client_files.py) does not cover.

Each builder returns (workbook, planted) like client_files.py: the workbook looks like what an Indian client sends
(a company name and a schedule title above the headings, amounts partly typed as text with Indian grouping, Dr/Cr
suffixes, totals at the bottom, notes under the table), and ``planted`` lists the errors put in on purpose.

``EXTRA_MUST_FIND`` gives, per area, one pattern per planted error (same order as ``planted``) that the findings
text must match. Each pattern asks for the planted row's own label and a word saying what is wrong with it, in the
same finding line, so a finding about some other row does not count. Period: FY 2025-26, ending 31/03/2026.
"""

from __future__ import annotations

import datetime as dt
import random

from openpyxl import Workbook

END = dt.date(2026, 3, 31)
START = dt.date(2025, 4, 1)
CO = "ACME PVT LTD"


# --------------------------------------------------------------------------- helpers

def _book():
    b = Workbook()
    b.remove(b.active)
    return b


def _sheet(book, name, titles, headings, rows, total_of=(), total_label="Total", notes=(), blank=True):
    ws = book.create_sheet(name)
    for t in titles:
        ws.append([t])
    if blank:
        ws.append([])
    ws.append(headings)
    for r in rows:
        ws.append(r)
    if total_of:
        ws.append([total_label] + [round(sum(_n(r[i]) for r in rows), 2) if i in total_of else None
                                   for i in range(1, len(headings))])
    if notes:
        ws.append([])
        for n in notes:
            ws.append([n])
    return ws


def _n(v) -> float:
    if v is None or v == "":
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").strip()
    neg = False
    if s.endswith(("Dr", "Cr")):
        neg = s.endswith("Cr")
        s = s[:-2].strip()
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    try:
        return -float(s) if neg else float(s)
    except ValueError:
        return 0.0


def indian(x: float, dp: int = 2) -> str:
    """12345678.5 -> '1,23,45,678.50' (how Tally and most Indian clients print amounts)."""
    neg, x = x < 0, abs(x)
    whole, frac = f"{x:.{dp}f}".split(".") if dp else (f"{x:.0f}", "")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:]); head = head[:-2]
    if head:
        groups.insert(0, head)
    text = ",".join(groups + [tail]) + ("." + frac if dp else "")
    return ("-" if neg else "") + text


def drcr(x: float) -> str:
    return f"{indian(abs(x))} {'Dr' if x >= 0 else 'Cr'}"


def _month_end(y: int, m: int) -> dt.date:
    nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def _add_months(d: dt.date, k: int) -> dt.date:
    m = d.month - 1 + k
    return dt.date(d.year + m // 12, m % 12 + 1, 1)


def hit(label: str, *words: str) -> str:
    """A pattern: one finding line naming ``label`` and (if given) any of ``words``."""
    return "(?im)^(?=.*(?:" + label + "))" + "".join(f"(?=.*(?:{w}))" for w in words)


# --------------------------------------------------------------------------- 1 prepaid expenses

def prepaid():
    rnd = random.Random(101)
    kinds = ["Fire insurance (Factory)", "Software subscription - Tally", "AMC - DG set", "Rent advance - Godown",
             "Vehicle insurance MH-12", "Professional membership", "Website hosting", "Keyman insurance",
             "Annual license fee", "Group mediclaim", "Office rent (advance)", "Cloud backup", "Trade fair stall",
             "Lift AMC", "Fleet GPS subscription"]
    rows, planted = [], []
    for i in range(1, 16):
        months = rnd.choice([12, 12, 12, 24, 36])
        start = dt.date(2025, rnd.randrange(5, 13), 1) if months == 12 else dt.date(2024, rnd.randrange(6, 13), 1)
        amount = months * rnd.randrange(500, 20_000, 50)
        if i == 9:
            months, start, amount = 12, dt.date(2025, 1, 1), 12 * 4_250
        last = _add_months(start, months - 1)
        end = _month_end(last.year, last.month)
        elapsed = (2026 - start.year) * 12 + (3 - start.month) + 1
        remaining = max(0, min(months, months - elapsed))
        monthly = amount / months
        fy_months = max(0, min(months, elapsed) - max(0, (2025 - start.year) * 12 + (3 - start.month) + 1))
        charged = monthly * fy_months
        balance = monthly * remaining
        if i == 4:
            balance = monthly * (remaining + 4); planted.append("PP04 amortised over the wrong months (balance 4 months too high)")
        if i == 9:
            balance = monthly * 3; planted.append("PP09 expired on 31/12/2025 but still carries a balance")
        if i == 13:
            monthly = amount / 10; planted.append("PP13 monthly charge is amount / 10, not over its 12 months")
        rows.append([i, f"PP{i:02d} {kinds[i - 1]}", f"Vendor {rnd.randrange(1, 9)}", start, end,
                     indian(amount) if i % 3 == 0 else amount, round(monthly, 2), round(charged, 2), round(balance, 2)])
    b = _book()
    _sheet(b, "Prepaid", [CO, "Schedule of Prepaid Expenses as at 31st March 2026", "(Amount in Rs.)"],
           ["Sl. No.", "Particulars", "Vendor", "Period From", "Period To", "Amount Paid", "Monthly Charge",
            "Charged to P&L FY 2025-26", "Balance as at 31.03.2026"], rows, total_of=(5, 7, 8),
           notes=["Note: Prepaid amounts are amortised on a monthly basis."])
    return b, planted


# --------------------------------------------------------------------------- 2 deferred revenue (AMC)

def deferred_revenue():
    rnd = random.Random(102)
    rows, planted = [], []
    for i in range(1, 15):
        start = dt.date(2025, rnd.randrange(4, 13), 1) if i != 11 else dt.date(2025, 2, 1)
        last = _add_months(start, 11)
        end = _month_end(last.year, last.month)
        value = 12 * rnd.randrange(2_000, 40_000, 100)
        elapsed = min(12, (2026 - start.year) * 12 + (3 - start.month) + 1)
        before = max(0, (2025 - start.year) * 12 + (3 - start.month) + 1)
        recognised = value * (elapsed - before) / 12
        deferred = value - value * elapsed / 12
        if i == 5:
            deferred = value; planted.append("DR05 whole contract still deferred though months have elapsed")
        if i == 11:
            deferred = value * 2 / 12; planted.append("DR11 contract ended 31/01/2026 but revenue still deferred")
        if i == 13:
            recognised += 15_000; planted.append("DR13 recognised + deferred does not equal contract value")
        rows.append([f"Customer {chr(64 + i)} Ltd", f"AMC/{25}{i:03d}", start.strftime("%d/%m/%Y"), end.strftime("%d/%m/%Y"),
                     value, round(recognised, 2), round(deferred, 2)])
    b = _book()
    _sheet(b, "AMC Deferred", [CO, "Statement of Income received in advance (AMC) as at 31-03-2026"],
           ["Customer Name", "Contract No.", "Start Date", "End Date", "Contract Value", "Revenue Recognised FY 25-26",
            "Unearned Revenue as on 31.03.2026"], rows, total_of=(4, 5, 6))
    return b, planted


# --------------------------------------------------------------------------- 3 purchase register with GST

def purchase_register():
    rnd = random.Random(103)
    rows, planted = [], []
    for i in range(1, 51):
        d = START + dt.timedelta(days=i * 7)
        taxable = rnd.randrange(5_000, 300_000, 10)
        rate = rnd.choice([5, 12, 18, 28])
        inter = rnd.random() < 0.3
        name, gstin = f"Supplier {rnd.randrange(1, 12)}", f"27AAACS{rnd.randrange(1000, 9999)}K1Z{rnd.randrange(1, 9)}"
        igst = round(taxable * rate / 100, 2) if inter else 0
        cgst = sgst = 0 if inter else round(taxable * rate / 200, 2)
        if i == 18:
            name, inter, igst = "Bansal Steel Traders", False, 0
            cgst, sgst = round(taxable * 0.09, 2), round(taxable * 0.07, 2)
            planted.append("Bansal Steel Traders bill: CGST 9% but SGST 7% (halves differ)")
        total = taxable + igst + cgst + sgst
        if i == 31:
            name = "Kaveri Packaging"; total += 2_500; planted.append("Kaveri Packaging bill total is not taxable + taxes")
        if i == 40:
            name, gstin = "Shree Ganesh Agencies", "27ABCDE1234"
            planted.append("Shree Ganesh Agencies GSTIN is not a valid 15-character GSTIN")
        rows.append([d, f"PB/{i:04d}", name, gstin, taxable, cgst, sgst, igst, round(total, 2)])
    dup = list(rows[24]); dup[0] = dup[0] + dt.timedelta(days=2)
    rows.insert(27, dup); planted.append(f"bill {rows[24][1]} of {rows[24][2]} entered twice")
    rows.append([dt.date(2026, 4, 6), "PB/0051", "Mehta Electricals", "27AAACM5555K1Z5", 48_000, 4_320, 4_320, 0, 56_640])
    planted.append("Mehta Electricals bill dated 06/04/2026, after the year end (cut-off)")
    b = _book()
    _sheet(b, "Purchase Register", [CO, "Purchase Register (GST) from 01-04-2025 to 31-03-2026"],
           ["Date", "Bill No.", "Supplier Name", "GSTIN", "Taxable Value", "CGST", "SGST", "IGST", "Bill Amount"], rows,
           total_of=(4, 5, 6, 7, 8), total_label="Grand Total")
    return b, planted


# --------------------------------------------------------------------------- 4 GSTR-2B against purchase books

def gstr2b():
    rnd = random.Random(104)
    books, portal, planted = [], [], []
    names = ["Arihant Metals", "Balaji Plastics", "Chetan Chemicals", "Deepak Fasteners", "Eastern Logistics",
             "Fortune Papers", "Gupta Hardware", "Hind Lubricants", "Indus Tools", "Jain Packaging"]
    for i in range(1, 41):
        name = names[i % 10] if i not in (7, 22, 33) else {7: "Kamal Enterprises", 22: "Laxmi Transport",
                                                          33: "Mohan Spares"}[i]
        gstin = f"27AAA{chr(65 + i % 26)}{chr(66 + i % 20)}{1000 + i}F1Z{i % 9}"
        inv = f"{name.split()[0][:3].upper()}/25-26/{100 + i}"
        d = START + dt.timedelta(days=i * 8)
        taxable = rnd.randrange(10_000, 250_000, 10)
        tax = round(taxable * 0.18, 2)
        igst, cgst, sgst = (tax, 0, 0) if i % 4 == 0 else (0, round(tax / 2, 2), round(tax / 2, 2))
        books.append([d, gstin, name, inv, taxable, igst, cgst, sgst])
        if i in (7, 22):
            planted.append(f"{name} invoice {inv} is in the books but not in GSTR-2B (ITC at risk)")
            continue
        p_tax = (igst, cgst, sgst)
        if i == 33:
            p_tax = (igst, round(cgst - 1_800, 2), round(sgst - 1_800, 2))
            planted.append(f"{name} invoice {inv}: tax in GSTR-2B lower than in books by 3,600")
        portal.append([gstin, name, inv, d.strftime("%d-%m-%Y"), taxable, *p_tax])
    portal.append(["27AAANP9999F1Z2", "Nirmal Agencies", "NIR/25-26/88", "14-02-2026", 60_000, 0, 5_400, 5_400])
    planted.append("Nirmal Agencies invoice NIR/25-26/88 is in GSTR-2B but not in the books")
    b = _book()
    _sheet(b, "Purchase Books", [CO, "Purchase register for ITC FY 2025-26 (01/04/2025 to 31/03/2026)"],
           ["Invoice Date", "Supplier GSTIN", "Supplier Name", "Invoice No", "Taxable Value", "IGST", "CGST", "SGST"], books,
           total_of=(4, 5, 6, 7))
    _sheet(b, "GSTR-2B", ["GSTR-2B - Auto drafted ITC statement", "Financial Year 2025-26 (April 2025 to March 2026)"],
           ["GSTIN of supplier", "Trade/Legal name", "Invoice number", "Invoice Date", "Taxable Value (₹)",
            "Integrated Tax(₹)", "Central Tax(₹)", "State/UT Tax(₹)"], portal)
    return b, planted


# --------------------------------------------------------------------------- 5 TDS deducted against rates

def tds():
    rnd = random.Random(105)
    sections = [("194C", "Contract - transport", 2), ("194J", "Professional fees", 10), ("194I", "Rent - building", 10),
                ("194H", "Commission", 2), ("194Q", "Purchase of goods", 0.1)]
    rows, planted = [], []
    for i in range(1, 31):
        sec, nature, rate = sections[i % 5]
        pan = f"AAB{chr(65 + i % 26)}C{1000 + i}{chr(70 + i % 10)}"
        party = f"Deductee {i}"
        amount = rnd.randrange(40_000, 900_000, 100)
        shown_rate = rate
        if i == 6:
            party = "Rathi Consultants"; sec, nature, rate = "194J", "Professional fees", 10; shown_rate = 2
            planted.append("Rathi Consultants: 194J professional fees deducted at 2% instead of 10%")
        deducted = round(amount * shown_rate / 100, 2)
        if i == 12:
            party = "Sagar Roadways"; deducted = round(amount * shown_rate / 100 / 2, 2)
            planted.append("Sagar Roadways: TDS deducted is half of amount x rate shown")
        if i == 19:
            party, pan = "Verma Brokers", "PANNOTAVBL"
            planted.append("Verma Brokers: PAN not available, TDS should be at 20% (sec 206AA)")
        d = START + dt.timedelta(days=i * 11)
        rows.append([d.strftime("%d.%m.%Y"), party, pan, sec, nature, indian(amount), shown_rate, deducted])
    b = _book()
    _sheet(b, "TDS", [CO, "Details of TDS deducted for the year ended 31.03.2026"],
           ["Date of Payment/Credit", "Name of Deductee", "PAN", "Section", "Nature of Payment", "Amount Paid/Credited",
            "Rate of TDS (%)", "TDS Deducted"], rows, total_of=(5, 7))
    return b, planted


# --------------------------------------------------------------------------- 6 investments

def investments():
    rnd = random.Random(106)
    scrips = ["HDFC Liquid Fund - Growth", "ICICI Pru Corporate Bond Fund", "SBI Magnum Gilt Fund", "Reliance Industries Ltd",
              "Infosys Ltd", "Yes Bank Ltd", "Axis Banking & PSU Debt", "Tata Steel Ltd", "Kotak Equity Arbitrage",
              "Nippon India ETF Nifty BeES"]
    rows, planted = [], []
    for i, s in enumerate(scrips, 1):
        units = rnd.randrange(100, 20_000)
        cost_pu = round(rnd.uniform(20, 3_000), 2)
        opening = round(units * cost_pu, 2)
        purchase = rnd.choice([0, round(rnd.randrange(50_000, 500_000, 100), 2)])
        sale = rnd.choice([0, 0, round(min(opening, rnd.randrange(20_000, 200_000, 100)), 2)])
        closing = round(opening + purchase - sale, 2)
        cl_units = units + rnd.randrange(0, 2_000)
        nav = round(cost_pu * rnd.uniform(1.02, 1.3), 2)
        if i == 6:
            nav = round(cost_pu * 0.45, 2)
            planted.append("Yes Bank Ltd: market value far below cost, no provision for diminution / fair value loss")
        mv = round(cl_units * nav, 2)
        if i == 3:
            closing = round(closing + 75_000, 2); planted.append("SBI Magnum Gilt Fund: closing cost is not opening + purchase - sale")
        if i == 9:
            mv = round(mv * 1.2, 2); planted.append("Kotak Equity Arbitrage: market value is not units x NAV")
        rows.append([s, opening, purchase, sale, closing, cl_units, nav, mv])
    b = _book()
    _sheet(b, "Investments", [CO, "Schedule of Current Investments as at 31st March 2026"],
           ["Name of Scrip / Fund", "Cost as at 01.04.2025", "Purchased during the year", "Sold during the year (at cost)",
            "Cost as at 31.03.2026", "Units held at 31.03.2026", "NAV / Market price per unit", "Market Value as at 31.03.2026"],
           rows, total_of=(1, 2, 3, 4, 7))
    return b, planted


# --------------------------------------------------------------------------- 7 provisions roll-forward

def provisions():
    items = [("Provision for Warranty", 850_000, 420_000, 310_000, 0), ("Provision for Bonus", 1_200_000, 1_350_000, 1_200_000, 0),
             ("Provision for Gratuity", 3_400_000, 640_000, 210_000, 0), ("Provision for Leave Encashment", 980_000, 260_000, 190_000, 0),
             ("Provision for Audit Fees", 350_000, 375_000, 350_000, 0), ("Provision for Litigation", 500_000, 0, 0, 150_000),
             ("Provision for Electricity", 210_000, 230_000, 210_000, 0), ("Provision for Sales Returns", 160_000, 90_000, 30_000, 25_000),
             ("Provision for Doubtful Debts", 720_000, 180_000, 0, 60_000)]
    rows, planted = [], []
    for name, op, add, used, rev in items:
        cl = op + add - used - rev
        if "Warranty" in name:
            cl += 40_000; planted.append("Provision for Warranty: closing is not opening + provided - utilised - reversed")
        if "Electricity" in name:
            used = 470_000; cl = op + add - used - rev; planted.append("Provision for Electricity: utilised more than available, closing negative")
        rows.append([name, indian(op), indian(add), indian(used), indian(rev) if rev else "-", indian(cl)])
    b = _book()
    _sheet(b, "Provisions", [CO, "Movement in Provisions for the year ended 31 March 2026", "(Rs.)"],
           ["Particulars", "Opening Balance as on 01.04.2025", "Provided during the year", "Utilised / Paid", "Reversed / Written back",
            "Closing Balance as on 31.03.2026"], rows, total_of=(1, 2, 3, 4, 5))
    return b, planted


# --------------------------------------------------------------------------- 8 debtors ledger with Dr/Cr balances

def debtor_ledger():
    rnd = random.Random(108)
    rows, planted = [], []
    bal = 245_600.0
    rows.append(["01-Apr-25", "Opening Balance", None, None, None, None, drcr(bal)])
    d = START
    for i in range(1, 41):
        d = d + dt.timedelta(days=rnd.randrange(4, 10))
        if i % 3:
            amt = rnd.randrange(20_000, 180_000, 10); dr, cr = amt, None
            bal += amt; vt, part = "Sales", f"Sales A/c (Inv SI/{300 + i})"
        else:
            amt = rnd.randrange(30_000, 200_000, 10); dr, cr = None, amt
            bal -= amt; vt, part = "Receipt", f"HDFC Bank (NEFT ref {700000 + i})"
        shown = bal
        if i == 17:
            shown = bal + 10_000; planted.append("running balance breaks at entry 17 (10,000 added)")
            bal = shown
        rows.append([d.strftime("%d-%b-%y"), part, vt, f"{i}", indian(dr) if dr else None, indian(cr) if cr else None, drcr(shown)])
        if i == 26:
            dup = list(rows[-1]); bal -= _n(dup[5]) - _n(dup[4]); dup[6] = drcr(bal); rows.append(dup)
            planted.append("entry 26 entered twice")
    rows.append(["02-Apr-26", "Sales A/c (Inv SI/2627-001)", "Sales", "41", indian(55_000), None, drcr(bal + 55_000)])
    bal += 55_000
    planted.append("sale dated 02/04/2026 posted in this year (cut-off)")
    b = _book()
    ws = _sheet(b, "Ledger", [CO, "Ledger Account: Sharma Enterprises (Sundry Debtors)", "1-Apr-2025 to 31-Mar-2026"],
                ["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit", "Balance"], rows)
    ws.append([None, "Closing Balance", None, None, None, None, drcr(bal)])
    return b, planted


# --------------------------------------------------------------------------- 9 customer-wise ageing

def debtor_ageing():
    rnd = random.Random(109)
    rows, planted = [], []
    for i in range(1, 31):
        bands = [rnd.choice([0, rnd.randrange(5_000, 400_000, 10)]) for _ in range(6)]
        if i == 21:
            bands = [0, 0, 0, 0, 0, 0]
        total = sum(bands)
        name = f"Customer {i:02d}"
        if i == 8:
            name = "Patel Distributors"; total += 25_000; planted.append("Patel Distributors total is not the sum of its age bands")
        if i == 14:
            name = "Quick Mart LLP"; bands = [-60_000, 0, 0, 0, 0, 0]; total = -60_000
            planted.append("Quick Mart LLP has a credit balance (advance) among debtors")
        if i == 21:
            name = "Royal Furnishings"; bands[5] = 640_000; total = 640_000
            planted.append("Royal Furnishings: entire balance over 365 days, consider provision")
        rows.append([name, f"Pune" if i % 2 else "Mumbai", *bands, total])
    b = _book()
    _sheet(b, "Debtors Ageing", [CO, "Customer-wise ageing of Trade Receivables as on 31.03.2026"],
           ["Customer", "Location", "Not due", "<30", "30-60", "61-180", "181-365", ">365", "Total"], rows,
           total_of=(2, 3, 4, 5, 6, 7, 8), total_label="TOTAL")
    return b, planted


# --------------------------------------------------------------------------- 10 share capital register

def share_capital():
    rnd = random.Random(110)
    rows, planted = [], []
    shares = [rnd.randrange(1_000, 200_000, 100) for _ in range(12)]
    total_sh = sum(shares)
    for i, s in enumerate(shares, 1):
        name = ["Rajesh Kumar", "Sunita Devi", "Amit Shah", "Priya Nair", "Vikram Singh", "Anita Rao", "Mohit Jain",
                "Kavita Iyer", "Suresh Menon", "Neha Gupta", "Arjun Reddy", "ACME Holdings Pvt Ltd"][i - 1]
        amount = s * 10
        pct = round(s / total_sh * 100, 2)
        if i == 7:
            amount = s * 100; planted.append("Mohit Jain: amount is not shares x face value Rs 10")
        if i == 10:
            pct = round(pct + 3, 2); planted.append("Neha Gupta: % holding does not agree with shares held")
        rows.append([f"F{i:03d}", name, s, 10, amount, pct])
    rows.append(["F005", "Vikram Singh", shares[4], 10, shares[4] * 10, round(shares[4] / total_sh * 100, 2)])
    planted.append("folio F005 appears twice")
    b = _book()
    _sheet(b, "Members", [CO, "Register of Members - Equity Shares of Rs.10 each as at 31/03/2026"],
           ["Folio No.", "Name of Shareholder", "No. of Shares", "Face Value (Rs.)", "Paid-up Amount (Rs.)", "% of Holding"],
           rows, total_of=(2, 4, 5))
    return b, planted


# --------------------------------------------------------------------------- 11 CWIP

def cwip():
    projects = [("Project Alpha - New warehouse", dt.date(2025, 6, 1), 0, 4_200_000, 0),
                ("Project Beta - ETP plant", dt.date(2024, 9, 15), 2_800_000, 1_100_000, 3_900_000),
                ("Project Gamma - Solar rooftop", dt.date(2025, 2, 10), 900_000, 1_450_000, 0),
                ("Project Delta - ERP implementation", dt.date(2023, 4, 1), 1_750_000, 0, 0),
                ("Project Epsilon - Boiler upgrade", dt.date(2025, 11, 5), 0, 650_000, 0),
                ("Project Zeta - Office interiors", dt.date(2025, 1, 20), 300_000, 820_000, 1_120_000),
                ("Project Eta - Cold storage", dt.date(2024, 12, 1), 1_200_000, 300_000, 1_900_000)]
    rows, planted = [], []
    for name, d, op, add, cap in projects:
        cl = op + add - cap
        if "Gamma" in name:
            cl -= 150_000; planted.append("Project Gamma: closing CWIP is not opening + additions - capitalised")
        if "Eta" in name:
            planted.append("Project Eta: capitalised more than opening + additions, closing negative")
        if "Delta" in name:
            planted.append("Project Delta: in CWIP since 2023 with no additions, over 2 years (ageing / impairment)")
        rows.append([name, d, op, add, cap, cl])
    b = _book()
    _sheet(b, "CWIP", [CO, "Capital Work-in-Progress schedule for FY 2025-26"],
           ["Project", "Date of Commencement", "Opening Balance", "Additions", "Capitalised during the year", "Closing Balance"],
           rows, total_of=(2, 3, 4, 5))
    return b, planted


# --------------------------------------------------------------------------- 12 Companies Act WDV depreciation

def depreciation_wdv():
    rnd = random.Random(112)
    lives = {3: 63.16, 5: 45.07, 8: 31.23, 10: 25.89, 15: 18.10}
    kinds = {3: "Computer", 5: "Office equipment", 8: "Motor car", 10: "Furniture", 15: "Plant & machinery"}
    rows, planted = [], []
    for i in range(1, 21):
        life = rnd.choice(list(lives))
        rate = lives[life]
        cost = rnd.randrange(80_000, 2_000_000, 100)
        bought = dt.date(rnd.randrange(2018, 2025), rnd.randrange(1, 13), rnd.randrange(1, 28))
        opening = round(cost * (1 - rate / 100) ** max(1, 2025 - bought.year), 2)
        dep = round(opening * rate / 100, 2)
        name = f"{kinds[life]} {i:02d}"
        if i == 5:
            name = "Motor car Innova 05"; life, rate = 8, lives[15]; dep = round(opening * rate / 100, 2)
            planted.append("Motor car Innova 05: rate 18.10% does not fit useful life 8 years (31.23%)")
        if i == 11:
            name = "Plant & machinery Press 11"; dep = round(dep * 1.25, 2)
            planted.append("Plant & machinery Press 11: depreciation is not opening WDV x rate")
        closing = round(opening - dep, 2)
        if i == 16:
            name = "Furniture Conference 16"; closing = round(closing - 12_000, 2)
            planted.append("Furniture Conference 16: closing WDV is not opening less depreciation")
        residual = round(cost * 0.05, 2)
        if i == 2:
            name = "Computer Server 02"; opening = round(residual * 0.6, 2); dep = round(opening * rate / 100, 2)
            closing = round(opening - dep, 2)
            planted.append("Computer Server 02: WDV already below 5% residual value but still depreciated")
        rows.append([name, bought, cost, life, residual, rate, opening, dep, closing])
    b = _book()
    _sheet(b, "Depreciation", [CO, "Depreciation as per Companies Act, 2013 (WDV) for the year ended 31.03.2026"],
           ["Asset", "Date of Purchase", "Original Cost", "Useful Life (Yrs)", "Residual Value (5%)", "Rate (%)",
            "WDV as on 01.04.2025", "Depreciation for the year", "WDV as on 31.03.2026"], rows, total_of=(2, 4, 6, 7, 8))
    return b, planted


# --------------------------------------------------------------------------- 13 fixed deposits

def fixed_deposits():
    rnd = random.Random(113)
    rows, planted = [], []
    for i in range(1, 13):
        start = dt.date(2025, rnd.randrange(4, 13), rnd.randrange(1, 28))
        mature = start + dt.timedelta(days=rnd.choice([366, 400, 730]))
        principal = rnd.randrange(5, 100) * 100_000
        rate = rnd.choice([6.5, 6.8, 7.1, 7.25, 7.5])
        days = (END - start).days
        accrued = round(principal * rate / 100 * days / 365, 2)
        bank = rnd.choice(["SBI", "HDFC Bank", "ICICI Bank", "Bank of Baroda"])
        if i == 4:
            accrued = round(principal * rate / 100, 2); planted.append("FD 4: interest accrued for a full year, not by days held")
        if i == 9:
            start, mature = dt.date(2024, 12, 15), dt.date(2026, 1, 15)
            accrued = round(principal * rate / 100 * (END - start).days / 365, 2)
            planted.append("FD 9 matured on 15/01/2026 but still shown with interest accruing to 31/03/2026")
        rows.append([f"FD {i}", f"{bank} FDR No. {50_000 + i * 37}", start, mature, principal, rate, accrued])
    b = _book()
    _sheet(b, "FDs", [CO, "Schedule of Fixed Deposits and Interest accrued as at 31st March 2026"],
           ["S.No", "Bank / FDR No.", "Date of Deposit", "Maturity Date", "Principal (Rs.)", "Rate of Interest (%)",
            "Interest accrued upto 31.03.2026"], rows, total_of=(4, 6))
    return b, planted


# --------------------------------------------------------------------------- 14 petty cash book

def petty_cash():
    rnd = random.Random(114)
    rows, planted = [], []
    bal = 15_000.0
    rows.append([dt.date(2026, 3, 1), None, "Balance b/f", None, None, bal])
    vno = 0
    for i in range(1, 36):
        d = dt.date(2026, 3, 1) + dt.timedelta(days=i % 30)
        vno += 1
        if i == 20:
            vno += 2; planted.append("petty cash vouchers PC/320 and PC/321 missing from the series")
        if i % 8 == 0:
            r, p, part = 20_000, None, "Cash withdrawn from bank (imprest)"
        else:
            r, p, part = None, rnd.randrange(150, 2_500, 10), rnd.choice(["Courier", "Tea & refreshments", "Conveyance",
                                                                          "Stationery", "Repairs", "Postage"])
        if i == 13:
            p, part = 14_500, "Cash paid to Om Sai Contractors for labour"
            planted.append("Om Sai Contractors: cash payment 14,500 above Rs 10,000 (sec 40A(3))")
        bal += (r or 0) - (p or 0)
        shown = bal
        if i == 27:
            shown = bal - 1_000; planted.append("running balance wrong after voucher at entry 27 (1,000 short)")
            bal = shown
        rows.append([d, f"PC/{300 + vno}", part, r, p, round(shown, 2)])
    b = _book()
    _sheet(b, "Petty Cash", [CO, "Petty Cash Book for March 2026 (01/03/2026 to 31/03/2026)"],
           ["Date", "Voucher No", "Particulars", "Receipts", "Payments", "Balance"], rows)
    return b, planted


# --------------------------------------------------------------------------- 15 employee advances

def employee_advances():
    rnd = random.Random(115)
    rows, planted = [], []
    for i in range(1, 19):
        op = rnd.choice([0, rnd.randrange(5_000, 60_000, 500)])
        given = rnd.choice([0, rnd.randrange(10_000, 80_000, 500)])
        rec = min(op + given, rnd.randrange(0, 70_000, 500))
        cl = op + given - rec
        when = START + dt.timedelta(days=rnd.randrange(0, 330))
        name = f"Employee {i:02d}"
        if i == 3:
            name = "Ramesh Pawar"; cl += 8_000; planted.append("Ramesh Pawar: closing advance is not opening + given - recovered")
        if i == 9:
            name, op, given, rec, when = "Sneha Kulkarni", 45_000, 0, 0, dt.date(2024, 2, 10); cl = 45_000
            planted.append("Sneha Kulkarni: advance given 10/02/2024 outstanding over a year with no recovery")
        if i == 15:
            name, op, given, rec = "Imran Shaikh", 10_000, 0, 22_000; cl = -12_000
            planted.append("Imran Shaikh: recovered more than advanced, credit balance")
        rows.append([f"E{i:03d}", name, when.strftime("%d/%m/%Y"), op, given, rec, cl])
    b = _book()
    _sheet(b, "Staff Advances", [CO, "Statement of Advances to Employees as at 31.03.2026"],
           ["Emp Code", "Employee Name", "Date of Advance", "Opening Balance", "Advance Given", "Recovered", "Balance Outstanding"],
           rows, total_of=(3, 4, 5, 6))
    return b, planted


# --------------------------------------------------------------------------- 16 lease liability (Ind AS 116)

def lease_liability():
    leases = [("Factory shed - Chakan", dt.date(2023, 4, 1), dt.date(2033, 3, 31), 9.0, 18_500_000, 2_640_000),
              ("Office - Baner", dt.date(2024, 7, 1), dt.date(2029, 6, 30), 9.5, 6_200_000, 1_560_000),
              ("Warehouse - Bhiwandi", dt.date(2022, 10, 1), dt.date(2030, 9, 30), 8.75, 9_800_000, 1_920_000),
              ("Guest house - Lonavala", dt.date(2025, 1, 1), dt.date(2028, 12, 31), 10.0, 2_100_000, 720_000),
              ("Showroom - FC Road", dt.date(2024, 4, 1), dt.date(2034, 3, 31), 9.25, 12_400_000, 1_800_000),
              ("Godown - Hadapsar", dt.date(2023, 12, 1), dt.date(2028, 11, 30), 9.0, 3_600_000, 960_000)]
    rows, planted = [], []
    for name, s, e, ibr, op, pay in leases:
        interest = round(op * ibr / 100, 2)
        if "Bhiwandi" in name:
            interest = round(op * 7.0 / 100, 2); planted.append("Warehouse - Bhiwandi: interest is not opening x IBR 8.75%")
        cl = round(op + interest - pay, 2)
        if "Hadapsar" in name:
            cl = round(cl + 90_000, 2); planted.append("Godown - Hadapsar: closing liability is not opening + interest - payments")
        rows.append([name, s, e, ibr, op, interest, pay, cl])
    b = _book()
    _sheet(b, "Lease Liability", [CO, "Lease liabilities (Ind AS 116) for the year ended 31st March 2026"],
           ["Leased asset", "Lease commencement", "Lease end date", "IBR %", "Opening lease liability",
            "Interest expense", "Lease payments", "Closing lease liability"], rows, total_of=(4, 5, 6, 7))
    return b, planted


# --------------------------------------------------------------------------- 17 creditor ledger with Receipts/Payments

def creditor_ledger():
    rnd = random.Random(117)
    rows, planted = [], []
    bal = -180_000.0   # a credit balance
    rows.append([dt.date(2025, 4, 1), "By Opening Balance", None, None, None, drcr(bal)])
    d = START
    for i in range(1, 36):
        d += dt.timedelta(days=rnd.randrange(5, 11))
        if i % 3 == 0:
            amt = rnd.randrange(50_000, 150_000, 10); pay, rec = amt, None; part = f"To Bank - RTGS {880000 + i}"
            bal += amt
        else:
            amt = rnd.randrange(20_000, 120_000, 10); pay, rec = None, amt; part = f"By Purchase - Bill {4100 + i}"
            bal -= amt
        shown = bal
        if i == 22:
            shown = bal - 5_000; planted.append("running balance breaks at entry 22 (5,000)")
            bal = shown
        rows.append([d, part, f"{i}", pay, rec, drcr(shown)])
        if i == 12:
            rows.append(list(rows[-1])); rows[-1][5] = drcr(bal + (pay or 0) - (rec or 0)); bal += (pay or 0) - (rec or 0)
            planted.append("payment/bill at entry 12 entered twice")
    b = _book()
    _sheet(b, "Creditor Ledger", [CO, "Ledger: Kumar Steel Suppliers (Sundry Creditors) 01/04/2025 to 31/03/2026"],
           ["Date", "Particulars", "Vch No", "Payments", "Receipts", "Balance"], rows)
    return b, planted


# --------------------------------------------------------------------------- registry

EXTRA = {
    "prepaid expenses": prepaid, "deferred revenue": deferred_revenue, "purchase register": purchase_register,
    "gstr-2b vs books": gstr2b, "tds": tds, "investments": investments, "provisions": provisions,
    "debtor ledger": debtor_ledger, "debtor ageing": debtor_ageing, "share capital": share_capital, "cwip": cwip,
    "wdv depreciation": depreciation_wdv, "fixed deposits": fixed_deposits, "petty cash": petty_cash,
    "employee advances": employee_advances, "lease liability": lease_liability, "creditor ledger": creditor_ledger,
}

W_ARITH = r"is not|worked out|differ|does not|instead"
EXTRA_MUST_FIND = {
    "prepaid expenses": [hit("PP04", "carry a balance|worked out"), hit("PP09", "ended|expired"),
                         hit("PP13", "monthly|a month")],
    "deferred revenue": [hit("DR05|Customer E Ltd", W_ARITH + "|balance"), hit("DR11|Customer K Ltd", "ended|expired"),
                         hit("DR13|Customer M Ltd", W_ARITH)],
    "purchase register": [hit("Bansal Steel", "SGST|CGST"), hit("Kaveri Packaging", W_ARITH),
                          hit("Shree Ganesh", "GSTIN"), r"more than once", hit("Mehta Electricals|06/04/2026", "outside|cut-off")],
    "gstr-2b vs books": [hit("Kamal Enterprises|KAM/25-26/107", "not in"), hit("Laxmi Transport|LAX/25-26/122", "not in"),
                         hit("Mohan Spares|MOH/25-26/133", "differ|lower|is not|worked out"),
                         hit("Nirmal Agencies|NIR/25-26/88", "not in")],
    "tds": [hit("Rathi Consultants", "194J|rate|10"), hit("Sagar Roadways", W_ARITH), hit("Verma Brokers", "PAN|20")],
    "investments": [hit("SBI Magnum", W_ARITH), hit("Yes Bank", "market|fair|diminution|below cost"),
                    hit("Kotak Equity", W_ARITH)],
    "provisions": [hit("Warranty", W_ARITH), hit("Electricity", "negative|other side|utilised")],
    "debtor ledger": [r"running balance", r"more than once", hit("02/04/2026|2026", "outside|cut-off")],
    "debtor ageing": [hit("Patel Distributors", "bands|is not|differ"), hit("Quick Mart", "other side|negative|credit"),
                      hit("Royal Furnishings", "365|oldest|provision")],
    "share capital": [hit("Mohit Jain", W_ARITH), hit("Neha Gupta", W_ARITH), r"more than once|F005"],
    "cwip": [hit("Project Gamma", W_ARITH), hit("Project Delta", "year|old|2023|ageing"), hit("Project Eta", "negative")],
    "wdv depreciation": [hit("Server 02", "residual"), hit("Innova", "rate|life|is not"), hit("Press 11", W_ARITH),
                         hit("Conference 16", W_ARITH)],
    "fixed deposits": [hit("FD 4\\b|FDR No. 50148", "interest|worked out|is not|days"),
                       hit("FD 9\\b|FDR No. 50333", "matur|ended|expired")],
    "petty cash": [hit("Om Sai|14,500", "10,000|40A|cash"), hit("PC/32[01]", "missing"), r"running balance"],
    "employee advances": [hit("Ramesh Pawar", W_ARITH), hit("Sneha Kulkarni", "year|old|2024"),
                          hit("Imran Shaikh", "negative|other side|credit")],
    "lease liability": [hit("Bhiwandi", W_ARITH), hit("Hadapsar", W_ARITH)],
    "creditor ledger": [r"more than once", r"running balance"],
}
