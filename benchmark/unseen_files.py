"""The client files of the unseen requests (benchmark/UNSEEN.md), all made up, and the right answers worked out from the lists themselves without any code of the application."""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from random import Random

from openpyxl import Workbook

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tests"))
from xlsb_file import xlsb  # noqa: E402

END = date(2026, 3, 31)
r = Random(20260331)

RENT = [("Andheri Depot", "Meena Kapoor", 85000, 12, 1020000, 102000, date(2027, 6, 30)), ("Pune Office", "Sahyadri Estates", 140000, 12, 1680000, 168000, date(2026, 8, 31)),
        ("Nashik Godown", "Meena Kapoor", 42000, 12, 504000, 40000, date(2026, 5, 31)), ("Surat Outlet", "Tapi Holdings", 96000, 9, 864000, 86400, date(2028, 3, 31)),
        ("Indore Outlet", "Raghav Bansal", 38500, 12, 462000, 0, date(2026, 9, 15)), ("Nagpur Yard", "Sahyadri Estates", 61000, 6, 366000, 36600, date(2026, 12, 31)),
        ("Vapi Workshop", "Tapi Holdings", 55000, 12, 660000, 66000, date(2026, 4, 30))]

_VENDORS = {"Kaveri Steels": "Raw material", "Om Packaging": "Packing", "Zenith Logistics": "Freight", "Bluepeak Software": "IT", "Nandi Chemicals": "Raw material", "Sunrise Caterers": "Staff welfare"}
BILLS = []
for n in range(42):
    who = r.choice(list(_VENDORS))
    net = r.randrange(18, 420) * 1000
    tax = net * 18 // 100
    paid = r.choice([net + tax, net + tax, 0, (net + tax) // 2])
    BILLS.append([f"KB/{701 + n}", who, date(2025, 4, 3) + timedelta(days=8 * n + r.randrange(5)), _VENDORS[who], net, tax, net + tax, paid])
BILLS.append([f"KB/{701 + 42}", *BILLS[11][1:]])                    # the same bill entered again under another number
BILLS.append([f"KB/{701 + 43}", *BILLS[25][1:]])

CLAIMS = []
for n in range(38):
    who, team = r.choice([("Farida Shaikh", "Sales"), ("Joseph Pinto", "Sales"), ("Lakshmi Iyer", "Projects"), ("Mohit Rawat", "Projects"), ("Neha Kulkarni", "Finance")])
    asked = r.randrange(12, 480) * 100
    CLAIMS.append([who, team, date(2025, 4, 8) + timedelta(days=9 * n + r.randrange(6)), r.choice(["Air fare", "Hotel", "Taxi", "Meals"]), asked, asked if r.random() < 0.7 else asked - r.randrange(2, 10) * 100, r.choice(["R. Menon", "S. Dutta", "S. Dutta", None])])

LOANS = [["Lender", "Facility", "Interest Rate", "Opening Balance", "Drawn", "Repaid", "Closing Balance"], ["Canara Bank", "Term loan", 9.5, 2400000, 0, 600000, 1800000], ["Bajaj Finance", "Vehicle loan", 11.25, 560000, 0, 140000, 420000],
         ["SIDBI", "Term loan", 8.75, 0, 3000000, 250000, 2750000], ["Federal Bank", "Working capital", 10.4, 1850000, 900000, 1100000, 1700000], ["Tata Capital", "Machinery loan", 12, 975000, 200000, 325000, 850000]]

_ITEMS = [("Copper wire 2mm", "Bhiwandi", 640, 512.5), ("Ball bearing 6204", "Bhiwandi", 1250, 86), ("Hydraulic oil 20L", "Rajkot", 88, 2875), ("Gasket set", "Rajkot", 410, 142.75), ("Control relay", "Bhiwandi", 175, 960), ("Gear shaft", "Hosur", 64, 7420),
          ("V belt B-48", "Hosur", 520, 214), ("Pressure gauge", "Rajkot", 96, 1185), ("Limit switch", "Hosur", 230, 745), ("Welding rod box", "Bhiwandi", 305, 398), ("Coupling 40mm", "Hosur", 142, 1660), ("Air filter", "Rajkot", 77, 1325)]
STOCK = [[f"IT-{310 + n}", *i] for n, i in enumerate(_ITEMS)]
_FOUND = {"IT-311": 1238, "IT-314": 181, "IT-315": 61, "IT-319": 290}
COUNTED = [[s[0], _FOUND.get(s[0], s[3])] for s in reversed(STOCK)]

BALANCES = [("Sales", "Income", -48250000, -41800000), ("Other income", "Income", -615000, -402000), ("Raw material consumed", "Expenses", 26400000, 22950000), ("Salaries and wages", "Expenses", 7850000, 6900000), ("Power and fuel", "Expenses", 2140000, 1525000),
            ("Rent", "Expenses", 1980000, 1890000), ("Legal and professional", "Expenses", 845000, 372000), ("Travelling", "Expenses", 512000, 498000), ("Repairs", "Expenses", 690000, 961000), ("Depreciation", "Expenses", 1825000, 1740000), ("Finance cost", "Expenses", 1130000, 1215000),
            ("Plant and machinery", "Assets", 18600000, 16900000), ("Inventory", "Assets", 6920000, 5230000), ("Trade receivables", "Assets", 9415000, 8760000), ("Cash and bank", "Assets", 2318000, 1946000), ("Trade payables", "Liabilities", -7260000, -6435000),
            ("Borrowings", "Liabilities", -7520000, -5785000), ("Provisions", "Liabilities", -980000, -765000), ("Share capital", "Equity", -10000000, -10000000), ("Reserves", "Equity", -6000000, -5700000)]

DUES = []
for n in range(12):
    y, m = (2025, 4 + n) if n < 9 else (2026, n - 8)
    ny, nm = (y, m + 1) if m < 12 else (y + 1, 1)
    for name, base, day in (("PF", 182000, 15), ("ESI", 21500, 15), ("TDS", 96000, 7)):
        due = date(ny, nm, day)
        late = {("PF", 5): 6, ("ESI", 8): 11, ("TDS", 11): 3, ("TDS", 2): 24, ("PF", 12): 2}.get((name, m), -r.randrange(0, 4))
        DUES.append([name, date(y, m, 1).strftime("%b %Y"), base + r.randrange(0, 90) * 100, due, None if (name, m) in {("ESI", 3), ("PF", 3)} else due + timedelta(days=late)])

NORTH, SOUTH = [], []
for sheet, code in ((NORTH, "N"), (SOUTH, "S")):
    for n in range(24):
        q, p = r.randrange(5, 140), r.choice([450, 1275, 890, 2340])
        sheet.append([f"{code}-{n + 1:03}", date(2025, 4, 5) + timedelta(days=15 * n + r.randrange(9)), r.choice(["Alka Traders", "Bright Homes", "Cosmo Retail", "Dhruv Agencies"]), q, p, q * p])
NORTH[6][5] += 900
SOUTH[13][5] -= 2700
SOUTH[20][5] += 10000

COVER = [("PL-9001", "New India Assurance", "Factory building", 365000, date(2025, 7, 1), date(2026, 6, 30)), ("PL-9002", "HDFC Ergo", "Vehicles", 146000, date(2025, 10, 1), date(2026, 9, 30)), ("PL-9003", "Oriental Insurance", "Stock", 91250, date(2025, 4, 1), date(2026, 3, 31)),
         ("PL-9004", "ICICI Lombard", "Group mediclaim", 730000, date(2026, 1, 1), date(2026, 12, 31)), ("PL-9005", "New India Assurance", "Marine", 54750, date(2025, 12, 1), date(2026, 11, 30))]

# the files of the second set (31 on), asked after the causes of the first set were removed
q = Random(4711)
DEPOSITS = [["Axis Bank", "FD-2201", date(2025, 6, 10), date(2026, 6, 10), 1500000, 7.1, 86066, 8607], ["Axis Bank", "FD-2207", date(2025, 11, 2), date(2027, 11, 2), 800000, 7.25, 23836, 2384],
            ["Bank of Baroda", "BOB/778", date(2024, 9, 1), date(2026, 9, 1), 2500000, 6.9, 172500, 17250], ["Bank of Baroda", "BOB/791", date(2025, 4, 1), date(2028, 4, 1), 1200000, 7, 84000, 8400],
            ["IDBI Bank", "91-4401", date(2025, 4, 1), date(2027, 3, 31), 600000, 7.4, 44400, 4440], ["IDBI Bank", "91-4409", date(2025, 4, 1), date(2026, 5, 15), 950000, 6.8, 60000, 6000],
            ["Karnataka Bank", "KBL-17", date(2023, 12, 20), date(2028, 12, 20), 3200000, 7.5, 240000, 24000]]
DEBTORS = []
for n in range(34):
    who = q.choice(["Arihant Traders", "Bluestar Retail", "Chandra Agencies", "Deccan Stores", "Everest Mart"])
    on, value = date(2025, 7, 4) + timedelta(days=8 * n), q.randrange(40, 900) * 500
    DEBTORS.append([who, f"SI-{1201 + n + (n > 9) + (n > 21)}", on, on + timedelta(days=30), value, q.choice([value, value, 0, value // 2]), q.choice(["Imran", "Kavya", "Tarun"])])
BUDGETS = [["Harbour Road", 4200000], ["Lakeview Block B", 2750000], ["Metro Skywalk", 6100000], ["School Annexe", 1350000], ["Water Tank 3", 900000]]
SPENT = []
for n in range(45):
    at = q.choice([0, 0, 1, 2, 2, 3, 4])
    SPENT.append([BUDGETS[at][0], q.choice(["Labour", "Cement", "Steel", "Hire charges"]), q.choice(["Ganesh Contractors", "Shree Cement Depot", "Tirupati Steel", "Quick Hire", "Yash Labour"]),
                  date(2025, 4, 6) + timedelta(days=7 * n), q.randrange(30, 520) * 1000 // (1 + 2 * (at > 2))])

# the files of the third set (43 on), asked after the causes of the second set were removed
w = Random(99)
STAFF = []
for n, who in enumerate(["Anita Desai", "Bharat Joshi", "Chitra Nair", "Dev Malhotra", "Esha Gupta", "Firoz Khan", "Gauri Patil", "Hitesh Shah", "Isha Verma", "Jatin Mehta", "Kiran Bedekar", "Lalit Soni", "Mina Fernandes", "Nitin Rao"]):
    basic = w.randrange(18, 90) * 1000 + n * 10
    fund = basic * 12 // 100 + {3: -600, 8: 450, 12: -1200}.get(n, 0)
    STAFF.append([f"E{40 + n}", who, ("Plant", "Accounts", "Stores", "Sales")[w.randrange(4)], basic, basic * 2 // 5, fund, basic + basic * 2 // 5 - fund, date(2016 + w.randrange(10), 1 + w.randrange(12), 1 + w.randrange(28))])
ASSETS = [["Lathe machine", "Plant", date(2019, 6, 11), 1850000, 742000, 15], ["CNC cutter", "Plant", date(2025, 8, 4), 2600000, 0, 15], ["Delivery van", "Vehicles", date(2022, 1, 20), 980000, 512000, 30], ["Forklift", "Vehicles", date(2025, 11, 17), 640000, 0, 30],
          ["Office chairs", "Furniture", date(2020, 9, 2), 215000, 118500, 10], ["Laptops", "Computers", date(2024, 5, 30), 730000, 438000, 40], ["Server rack", "Computers", date(2026, 2, 9), 365000, 0, 40], ["Reception desk", "Furniture", date(2018, 3, 15), 92000, 31250, 10]]


def _sheet(ws, rows):
    for row in rows:
        ws.append(list(row))
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, date):
                c.number_format = "dd-mm-yyyy"


def make(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)

    def book(name, **sheets):
        wb = Workbook()
        wb.remove(wb.active)
        for title, rows in sheets.items():
            _sheet(wb.create_sheet(title.replace("_", " ")), rows)
        wb.save(folder / name)

    def text(name, rows):
        with open(folder / name, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([[v.strftime("%d/%m/%Y") if isinstance(v, date) else "" if v is None else v for v in row] for row in rows])

    book("rent_register.xlsx", Rent=[["Suvarna Appliances Ltd"], ["Rent paid during April 2025 to March 2026"], [], ["Property", "Landlord", "Monthly Rent", "Months", "Rent Paid", "TDS Deducted", "Lease Ends On"], *RENT, ["Total", None, None, None, sum(x[4] for x in RENT), sum(x[5] for x in RENT)]])
    text("purchase_bills.csv", [["Voucher", "Supplier", "Bill Date", "Nature", "Net Amount", "GST", "Gross Amount", "Paid Till Date"], *BILLS])
    book("travel_claims.xlsx", Claims=[["Staff Name", "Team", "Date", "Expense Head", "Claimed", "Passed", "Approved By"], *CLAIMS])
    (folder / "loan_balances.xlsb").write_bytes(xlsb(Loans=[["Suvarna Appliances Ltd"], ["Loans as at 31 March 2026"], [], *LOANS]))
    book("stock_take.xlsx", Book_stock=[["Item Code", "Description", "Godown", "Book Qty", "Rate"], *STOCK], Physical_count=[["Item Code", "Counted Qty"], *COUNTED])
    book("two_year_tb.xlsx", TB=[["Ledger", "Head", "31-03-2026", "31-03-2025"], *BALANCES])
    text("statutory_payments.csv", [["Due", "For Month", "Amount", "Last Date", "Deposited On"], *DUES])
    book("sales_two_branches.xlsx", North=[["Invoice", "Date", "Customer", "Quantity", "Rate", "Value"], *NORTH], South=[["Invoice", "Date", "Customer", "Quantity", "Rate", "Value"], *SOUTH])
    book("fixed_deposits.xlsx", FD=[["Bank", "FD No", "Deposited On", "Matures On", "Principal", "Rate %", "Interest Booked", "TDS on Interest"], *DEPOSITS])
    text("debtors.csv", [["Customer", "Invoice No", "Invoice Date", "Due Date", "Invoice Value", "Received", "Salesperson"], *DEBTORS])
    book("project_costs.xlsx", Budget=[["Project", "Budget"], *BUDGETS], Actual=[["Project", "Cost Head", "Vendor", "Paid On", "Amount"], *SPENT])
    book("staff_salaries.xlsx", March_2026=[["Code", "Employee", "Department", "Basic", "HRA", "PF Deducted", "Net Pay", "Joined On"], *STAFF])
    text("fixed_assets.csv", [["Asset", "Class", "Bought On", "Cost", "Opening WDV", "Rate of Depreciation"], *ASSETS])
    text("insurance_policies.csv", [["Policy No", "Insurer", "Cover For", "Premium Paid", "Start Date", "End Date"], *COVER])


def _sums(rows, key, *figures):
    out: dict = defaultdict(lambda: [0] * len(figures))
    for row in rows:
        for n, f in enumerate(figures):
            out[key(row)][n] += f(row)
    return dict(out)


def _month(d):
    return d.strftime("%b")


def right() -> dict[int, dict]:
    """For every request: the rows (a name and the figures or texts that stand beside it) and how many rows there are."""
    def rows(d, n=None, order=False):
        return {"rows": d, "count": len(d) if n is None else n, "order": order}
    nature = _sums(BILLS, lambda b: b[3], lambda b: b[4])
    net = sum(b[4] for b in BILLS)
    supplier = _sums(BILLS, lambda b: b[1], lambda b: b[4], lambda b: b[5], lambda b: b[6] - b[7])
    late = {f"{d[0]}|{d[1]}": [(d[4] - d[3]).days] for d in DUES if d[4] and d[4] > d[3]}
    both = _sums([*((s, "North") for s in NORTH), *((s, "South") for s in SOUTH)], lambda x: f"{x[0][2]}|{x[1]}", lambda x: x[0][5])
    months = [_month(date(2025 + (m < 4), m, 1)) for m in [*range(4, 13), 1, 2, 3]]
    left = {c[0]: [round(c[3] * max(0, (c[5] - END).days) / ((c[5] - c[4]).days + 1), 2)] for c in COVER}
    old = [d for d in DEBTORS if (END - d[2]).days > 90 and d[4] > d[5]]
    spent = {p: v for p, (v,) in _sums(SPENT, lambda s: s[0], lambda s: s[4]).items()}
    heads = sorted({s[1] for s in SPENT})
    paid = {k: 100 * b / a for k, (a, b) in _sums(DEBTORS, lambda d: d[6], lambda d: d[4], lambda d: d[5]).items()}
    sold = _sums(DEBTORS, lambda d: d[0], lambda d: d[4])
    def band(d):
        days = (END - d[3]).days
        return 0 if days <= 60 else 1 if days <= 120 else 2 if days <= 180 else 3
    due = [d for d in DEBTORS if d[4] > d[5]]
    bands = {k: v for k, v in _sums(due, lambda d: d[0], *(lambda d, n=n: (d[4] - d[5]) * (band(d) == n) for n in range(4))).items()}
    heads_claimed = {h: [c[4] for c in CLAIMS if c[3] == h] for h in {c[3] for c in CLAIMS}}
    sides = _sums([b for b in BALANCES if b[1] in ("Assets", "Liabilities", "Equity")], lambda b: b[1], lambda b: b[2], lambda b: b[3])
    third = {
        43: rows(_sums(STAFF, lambda s: s[2], lambda s: 1, lambda s: s[3] + s[4])),
        44: rows({s[1]: [s[5], s[3] * 12 / 100, abs(s[5] - s[3] * 12 / 100)] for s in STAFF if abs(s[5] - s[3] * 12 / 100) > 1}),
        45: rows({s[1]: [s[5], s[3] * 12 / 100, abs(s[5] - s[3] * 12 / 100)] for s in STAFF if abs(s[5] - s[3] * 12 / 100) > 1}),
        46: rows({s[1]: [s[6]] for s in sorted(STAFF, key=lambda s: -s[6])[:3]}, order=True),
        47: rows({a[0]: [round(a[4] * a[5] / 100, 2), round(a[4] - a[4] * a[5] / 100, 2)] for a in ASSETS}),
        48: rows({a[0]: [a[3]] for a in ASSETS if date(2025, 4, 1) <= a[2] <= END}),
        49: rows(sides),
        50: rows(bands),
        51: rows({m: v for m, v in _sums(sorted(BILLS, key=lambda b: b[2]), lambda b: _month(b[2]), lambda b: b[4], lambda b: b[5]).items()}, order=True),
        52: rows({h: [round(sum(v) / len(v), 2), max(v)] for h, v in heads_claimed.items()}),
    }
    return third | {
        31: rows({d[1]: [d[4] - d[5]] for d in old}),
        32: rows(_sums(old, lambda d: d[0], lambda d: d[4] - d[5])),
        33: rows({d[1]: [d[4]] for d in sorted(DEPOSITS, key=lambda d: d[3]) if date(2026, 4, 1) <= d[3] <= date(2027, 3, 31)}, order=True),
        34: rows(_sums(DEPOSITS, lambda d: d[0], lambda d: d[4], lambda d: d[6])),
        35: rows({p: [b, spent[p], abs(spent[p] - b)] for p, b in BUDGETS}),
        36: rows({p: [b, spent[p]] for p, b in BUDGETS if spent[p] > b}),
        37: rows({p: [sum(s[4] for s in SPENT if s[0] == p and s[1] == h) for h in heads] for p, _ in BUDGETS}),
        38: rows({k: [round(v, 2)] for k, v in sorted(paid.items(), key=lambda kv: kv[1])}, order=True),
        39: rows({d[1]: [round(d[4] * d[5] / 100, 2), round(abs(d[4] * d[5] / 100 - d[6]), 2)] for d in DEPOSITS if abs(d[4] * d[5] / 100 - d[6]) > 1}),
        40: rows({k: v for k, v in sorted(sold.items(), key=lambda kv: -kv[1][0])[:3]}, order=True),
        41: rows({"1211": [], "1224": []}),
        42: rows({k: v for k, v in _sums(SPENT, lambda s: s[2], lambda s: s[4]).items() if v[0] > 2000000}),
        1: rows(_sums(RENT, lambda x: x[1], lambda x: x[4], lambda x: x[5])),
        2: rows({k: [a * 0.1, a * 0.1 - t] for k, (a, t) in _sums(RENT, lambda x: x[1], lambda x: x[4], lambda x: x[5]).items()}),
        3: rows({x[0]: [x[6]] for x in RENT if x[6] < date(2026, 9, 30)}),
        4: rows(dict(sorted(supplier.items(), key=lambda kv: -kv[1][2])), order=True),
        5: rows({b[0]: [b[6]] for b in BILLS if b[6] > 200000 and b[7] == 0}),
        6: rows({b[0]: [b[6]] for b in BILLS if b[6] > 200000 and b[7] == 0}),
        7: rows({k: [v[0], round(v[0] / net * 100, 2)] for k, v in nature.items()}),
        8: rows({b: [] for b in (BILLS[11][0], BILLS[42][0], BILLS[25][0], BILLS[43][0])}),
        9: rows({k: [a, p, a - p] for k, (a, p) in _sums(CLAIMS, lambda c: c[1], lambda c: c[4], lambda c: c[5]).items()}),
        10: rows({f"{c[0]}|{c[3]}": [c[4]] for c in CLAIMS if c[6] is None}, sum(c[6] is None for c in CLAIMS)),
        11: rows({who: [v for m in months if (v := sum(c[5] for c in CLAIMS if c[0] == who and _month(c[2]) == m))] for who in sorted({c[0] for c in CLAIMS})}),
        12: rows(_sums(CLAIMS, lambda c: c[0], lambda c: c[4], lambda c: c[5])),
        13: rows({x[0]: [x[3], x[4], x[5], x[6], x[3] + x[4] - x[5], x[6] - (x[3] + x[4] - x[5])] for x in LOANS[1:]}),
        14: rows({x[0]: [x[3], x[6]] for x in LOANS[1:]}),
        15: rows({"Canara Bank": [1840000, 40000]}, 5),
        16: rows({x[0]: [round((x[3] + x[6]) / 2 * x[2] / 100, 2)] for x in LOANS[1:]}),
        17: rows({s[1]: [s[3], c, abs(c - s[3]), abs((c - s[3]) * s[4])] for s in STOCK for c in [_FOUND.get(s[0], s[3])]}),
        18: rows({s[1]: [s[3], _FOUND[s[0]]] for s in STOCK if s[0] in _FOUND}),
        19: rows(_sums(STOCK, lambda s: s[2], lambda s: s[3] * s[4])),
        20: rows({b[0]: [b[2], b[3], b[2] - b[3], round((b[2] - b[3]) / abs(b[3]) * 100, 2)] for b in BALANCES}),
        21: rows({k: [round(a / 1e5, 2), round(p / 1e5, 2)] for k, (a, p) in _sums(BALANCES, lambda b: b[1], lambda b: b[2], lambda b: b[3]).items()}),
        22: rows({b[0]: [abs(b[2])] for b in sorted(BALANCES, key=lambda b: -abs(b[2]))[:5]}, order=True),
        23: rows({b[0]: [b[2], b[3]] for b in BALANCES if b[1] == "Expenses"}),
        24: rows(late),
        25: rows({m: [next(d[2] for d in DUES if d[0] == n and d[1].startswith(m)) for n in ("PF", "ESI")] for m in months}),
        26: rows({f"{d[0]}|{d[1]}": [d[2]] for d in DUES if d[4] is None}),
        27: rows(both),
        28: rows({s[0]: [s[5]] for s in [*NORTH, *SOUTH] if s[3] * s[4] != s[5]}),
        29: rows({m: [sum(s[5] for s in sheet if _month(s[1]) == m) for sheet in (NORTH, SOUTH)] for m in months}),
        30: rows(left),
    }


if __name__ == "__main__":
    for number, one in right().items():
        print(number, one)
