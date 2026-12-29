"""The four client files of the sealed requests (benchmark/SEALED.md), all made up, and the right answers worked out from the lists themselves without any code of the application."""
from __future__ import annotations

import csv
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from pathlib import Path
from random import Random
from typing import Any

from openpyxl import Workbook

r = Random(8121)

# ---------------------------------------------------------------------------------------- the lists
# the asset register: opening + additions - disposals is not the closing gross block of FA-06 and FA-13
ASSET_HEAD = ["Asset ID", "Description", "Category", "Location", "Gross Block 01-04-2025", "Additions", "Disposals", "Gross Block 31-03-2026", "Accumulated Depreciation", "Net Block"]
ASSETS: list[list[Any]] = []
for number, (what, kind, place, opening, added, sold) in enumerate([
        ("Injection moulding press", "Plant and Machinery", "Halol", 6400000, 0, 0), ("Chiller unit", "Plant and Machinery", "Halol", 1850000, 0, 0), ("Robotic arm", "Plant and Machinery", "Silvassa", 0, 3275000, 0),
        ("Conveyor line", "Plant and Machinery", "Silvassa", 2240000, 460000, 0), ("Factory shed", "Buildings", "Halol", 9800000, 0, 0), ("Store room extension", "Buildings", "Silvassa", 1360000, 540000, 0),
        ("Tempo traveller", "Vehicles", "Halol", 1420000, 0, 0), ("Pickup truck", "Vehicles", "Silvassa", 890000, 0, 890000), ("Sales car", "Vehicles", "Thane", 0, 1165000, 0),
        ("Design workstations", "Computers", "Thane", 780000, 312000, 95000), ("File server", "Computers", "Thane", 455000, 0, 0), ("Meeting room furniture", "Furniture", "Thane", 372000, 0, 0),
        ("Canteen tables", "Furniture", "Halol", 148000, 61000, 20000), ("Air compressor", "Plant and Machinery", "Halol", 685000, 0, 135000), ("Solar panels", "Plant and Machinery", "Silvassa", 0, 2130000, 0),
        ("Visitor sofa set", "Furniture", "Thane", 96000, 0, 0)], start=1):
    closing = opening + added - sold + {6: -40000, 13: 9000}.get(number, 0)
    worn = 0 if closing == 0 else closing * r.randrange(8, 52) // 100
    ASSETS.append([f"FA-{number:02}", what, kind, place, opening, added, sold, closing, worn, closing - worn])

ADDED_HEAD = ["Asset ID", "Supplier", "Bill No", "Bill Date", "Put to Use On", "Bill Amount", "Capitalised Amount"]
ADDITIONS = [["FA-03", "Vector Automation", "VA/2291", date(2025, 5, 14), date(2025, 6, 2), 3275000, 3275000], ["FA-04", "Belt Craft Industries", "BC-118", date(2025, 9, 22), date(2025, 10, 9), 485000, 460000],
             ["FA-06", "Rudra Constructions", "RC/77", date(2025, 11, 3), date(2026, 1, 15), 540000, 540000], ["FA-09", "Westside Motors", "WM-40512", date(2025, 7, 30), date(2025, 8, 4), 1165000, 1165000],
             ["FA-10", "Pixel Computers", "PX/903", date(2026, 1, 6), date(2026, 1, 8), 298500, 312000], ["FA-13", "Timber House", "TH-66", date(2025, 6, 18), date(2025, 6, 25), 61000, 61000],
             ["FA-15", "Suryodaya Energy", "SE/1450", date(2025, 12, 1), date(2026, 2, 20), 2130000, 2130000]]
NAME = {a[0]: a[1] for a in ASSETS}

# the payroll register, three months; net pay is off for three lines, ESI is taken from two people above the limit of 21,000
PAY_HEAD = ["Month", "Emp ID", "Employee Name", "Designation", "Branch", "Days Paid", "Gross Earnings", "PF", "ESI", "Prof Tax", "TDS", "Net Pay"]
_PEOPLE = [("P-201", "Aarti Solanki", "Machine operator", "Halol", 19400), ("P-202", "Balbir Gill", "Shift engineer", "Halol", 58200), ("P-203", "Charu Lakhani", "Store keeper", "Silvassa", 26800),
           ("P-204", "Devang Mistry", "Fitter", "Silvassa", 20600), ("P-205", "Elina D'Costa", "HR manager", "Thane", 91500), ("P-206", "Feroze Mulla", "Driver", "Halol", 18200), ("P-207", "Girish Hegde", "Accounts officer", "Thane", 64700),
           ("P-208", "Hansa Rabari", "Packer", "Silvassa", 16900), ("P-209", "Ivan Correia", "Plant head", "Halol", 142000), ("P-210", "Jaya Pillai", "Sales executive", "Thane", 47300), ("P-211", "Kunal Bhoir", "Electrician", "Silvassa", 24100),
           ("P-212", "Leena Vartak", "Receptionist", "Thane", 22600)]
_RAISED = {"P-202": 4800, "P-207": 3300, "P-210": 2500, "P-212": 1400}
PAY: list[list[Any]] = []
for month in ("Jan-26", "Feb-26", "Mar-26"):
    for code, who, post, branch, gross in _PEOPLE:
        gross += _RAISED.get(code, 0) if month == "Mar-26" else 0
        gross -= {("P-206", "Feb-26"): 1300, ("P-211", "Mar-26"): 1600}.get((code, month), 0)
        fund, health = min(1800, gross * 12 // 200), gross * 75 // 10000 if gross <= 21000 or (code, month) in {("P-203", "Mar-26"), ("P-212", "Jan-26")} else 0
        prof, tax = 200, gross // 10 if gross > 60000 else 0
        net = gross - fund - health - prof - tax + {("P-204", "Feb-26"): 500, ("P-209", "Mar-26"): -2700, ("P-210", "Jan-26"): 1000}.get((code, month), 0)
        PAY.append([month, code, who, post, branch, 31 if month != "Feb-26" else 28, gross, fund, health, prof, tax, net])

# the purchase register for GST: two bills with a rate that does not exist, two suppliers without a number, bills that are not in GSTR-2B, bills without credit
GST_HEAD = ["Bill Date", "Supplier", "GSTIN", "Bill No", "HSN", "Taxable Value", "CGST", "SGST", "IGST", "Bill Total", "ITC Eligible", "In GSTR-2B"]
_SELLERS = [("Nilgiri Polymers", "24AAKCN4417P1ZX", True, 18), ("Morya Tools", "27ABCFM9921Q1Z4", False, 18), ("Ambika Stationers", "24AAZPA6610K1Z9", True, 12), ("Coastal Freight Lines", "27AAGCC3308L1ZM", False, 5),
            ("Highway Canteen", "", True, 5), ("Prakash Hardware", "", True, 18), ("Regal Car Hire", "24AADFR7745B1ZT", True, 28)]
BILLS: list[list[Any]] = []
for number in range(32):
    who, code, within, rate = _SELLERS[number % 7 if number < 21 else r.randrange(7)]
    value = r.randrange(24, 960) * 250
    rate = {9: 16, 24: 15}.get(number, rate)
    tax = value * rate / 100
    half = round(tax / 2, 2)
    row = [date(2025, 4, 6) + timedelta(days=11 * number + r.randrange(8)), who, code, f"{''.join(w[0] for w in who.split())}/{340 + number}", str(r.choice([3901, 8207, 4820, 9965, 7318])), value,
           half if within else 0, half if within else 0, 0 if within else round(tax, 2)]
    BILLS.append([*row, round(sum(row[5:]), 2), "No" if who in ("Highway Canteen", "Regal Car Hire") else "Yes", "No" if number in (4, 8, 13, 16, 22, 27, 30) or not code else "Yes"])

# the vendor ledger: one list for all vendors, credits are what is owed
LEDGER_HEAD = ["Date", "Vendor", "Voucher Type", "Voucher No", "Mode", "Debit", "Credit"]
_VENDORS = {"Harit Agro Inputs": 184000, "Nexus Printers": 0, "Orchid Facility Services": 96500, "Quantum Spares": 310250, "Trishul Security": 58000}
LEDGER: list[list[Any]] = [[date(2025, 4, 1), v, "Opening Balance", "", "", 0, o] for v, o in _VENDORS.items() if o]
for number in range(46):
    who = r.choice(list(_VENDORS))
    on = date(2025, 4, 5) + timedelta(days=7 * number + r.randrange(5))
    kind = r.choice(["Purchase", "Purchase", "Payment", "Payment", "Debit Note"]) if number > 4 else "Purchase"
    if kind == "Purchase":
        LEDGER.append([on, who, kind, f"PUR/{number + 11}", "", 0, r.randrange(60, 900) * 250])
    elif kind == "Payment":
        cash = r.random() < 0.45
        LEDGER.append([on, who, kind, f"PMT/{number + 11}", "Cash" if cash else r.choice(["NEFT", "Cheque"]), r.randrange(12, 90) * 250 if cash else r.randrange(80, 700) * 250, 0])
    else:
        LEDGER.append([on, who, kind, f"DN/{number + 11}", "", r.randrange(8, 60) * 250, 0])
LEDGER += [[date(2026, 3, 26), "Quantum Spares", "Payment", "PMT/91", "NEFT", 142500, 0], [date(2026, 3, 28), "Nexus Printers", "Payment", "PMT/92", "Cash", 8750, 0], [date(2026, 3, 30), "Trishul Security", "Payment", "PMT/93", "Cheque", 61000, 0],
           [date(2026, 3, 31), "Harit Agro Inputs", "Payment", "PMT/94", "NEFT", 97250, 0]]
LEDGER.sort(key=lambda e: e[0])


def make(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)

    def book(name: str, **sheets: list[list[Any]]) -> None:
        wb = Workbook()
        wb.remove(wb.active)
        for title, rows in sheets.items():
            ws = wb.create_sheet(title.replace("_", " "))
            for row in rows:
                ws.append(row)
            for line in ws.iter_rows():
                for c in line:
                    if isinstance(c.value, date):
                        c.number_format = "dd-mm-yyyy"
        wb.save(folder / name)

    total = ["Total", None, None, None, *(sum(a[n] for a in ASSETS) for n in range(4, 10))]
    book("far_2025_26.xlsx", Register=[["Zorawar Plastics Private Limited"], ["Fixed asset register for the year ended 31 March 2026"], [], ASSET_HEAD, *ASSETS, total], Additions=[ADDED_HEAD, *ADDITIONS])
    book("payroll_register_q4.xlsx", Payroll=[["Zorawar Plastics Private Limited"], ["Payroll register January to March 2026"], [], PAY_HEAD, *PAY])
    with open(folder / "gst_purchase_register.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([GST_HEAD, *([b[0].strftime("%d-%m-%Y"), *b[1:]] for b in BILLS)])
    book("vendor_ledger.xlsx", Ledger=[LEDGER_HEAD, *LEDGER])


# ---------------------------------------------------------------------------------------- the answers

def _sums(rows: Iterable[Any], key: Callable[[Any], str], *figures: Callable[[Any], float]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = defaultdict(lambda: [0.0] * len(figures))
    for row in rows:
        for n, f in enumerate(figures):
            out[key(row)][n] = round(out[key(row)][n] + f(row), 2)
    return dict(out)


def right() -> dict[int, dict[str, Any]]:
    """For every request: the rows it wants, what must not be there, and what the look has to show.

    A row is named by words that stand in it: "a|b" for both, "a=b" for either, "*a" for a row that is told by its figures alone."""
    def want(rows: dict[str, list[Any]], order: bool = False, never: Iterable[str] = (), **look: Any) -> dict[str, Any]:
        return {"rows": rows, "order": order, "never": sorted(set(never) - {part for k in rows for both in k.split("|") for part in both.split("=")}), "look": look}

    def asset(code: str) -> str:
        return f"{code}={NAME[code]}"

    def person(p: list[Any]) -> str:
        return f"{p[1]}={p[2]}"
    every_asset, everyone = [*NAME, *NAME.values()], sorted({x for p in PAY for x in p[1:3]})
    classes = _sums(ASSETS, lambda a: a[2], *(lambda a, n=n: a[n] for n in (4, 5, 6, 7)))
    with_net = _sums(ASSETS, lambda a: a[2], *(lambda a, n=n: a[n] for n in (4, 5, 6, 7, 9)))
    breaks = {asset(a[0]): [a[7], abs(a[4] + a[5] - a[6] - a[7])] for a in ASSETS if a[4] + a[5] - a[6] != a[7]}
    unlike = {asset(a[0]): [a[5], a[6], abs(a[5] - a[6])] for a in ADDITIONS if a[5] != a[6]}
    places, net = _sums(ASSETS, lambda a: a[3], lambda a: a[9]), sum(a[9] for a in ASSETS)
    march = _sums([p for p in PAY if p[0] == "Mar-26"], lambda p: p[4], lambda p: p[6], lambda p: p[11])
    off = {f"{person(p)}|{p[0][:3]}": [p[11], p[6] - sum(p[7:11])] for p in PAY if p[6] - sum(p[7:11]) != p[11]}
    by = {(person(p), p[0][:3]): p for p in PAY}
    people = list(dict.fromkeys(person(p) for p in PAY))
    more = {w: [by[w, "Feb"][6], by[w, "Mar"][6], by[w, "Mar"][6] - by[w, "Feb"][6]] for w in people if by[w, "Mar"][6] > by[w, "Feb"][6]}
    quarter = {w: [*(by[w, m][11] for m in ("Jan", "Feb", "Mar")), sum(by[w, m][11] for m in ("Jan", "Feb", "Mar"))] for w in people}
    health = {f"{person(p)}|{p[0][:3]}": [p[6], p[8]] for p in PAY if p[6] > 21000 and p[8]}
    tax = {b[3]: round(b[6] + b[7] + b[8], 2) for b in BILLS}
    months = _sums(sorted(BILLS, key=lambda b: b[0]), lambda b: b[0].strftime("*%b"), lambda b: b[5], lambda b: tax[b[3]])
    odd = {b[3]: [round(tax[b[3]] / b[5] * 100, 1)] for b in BILLS if round(tax[b[3]] / b[5] * 100, 1) not in (5, 12, 18, 28)}
    absent = {b[3]: [tax[b[3]]] for b in BILLS if b[11] == "No"}
    claim = {b[3]: [tax[b[3]]] for b in BILLS if b[11] == "No" and b[10] == "Yes"}
    nameless = {b[3]: [b[9]] for b in BILLS if not b[2]}
    credit = _sums(BILLS, lambda b: b[10], lambda b: tax[b[3]], lambda b: 1)
    vendors = _sums(LEDGER, lambda e: e[1], *(lambda e, k=k: (e[5] + e[6]) * (e[2] == k) for k in ("Opening Balance", "Purchase", "Payment", "Debit Note")), lambda e: e[6] - e[5])
    owed = sorted(vendors.items(), key=lambda kv: -kv[1][4])
    cash = {e[3]: [e[5], e[0]] for e in LEDGER if e[2] == "Payment" and e[4] == "Cash" and e[5] > 10000}
    last = sorted((e for e in LEDGER if e[2] == "Payment" and e[0] >= date(2026, 3, 25)), key=lambda e: -e[5])
    numbers, codes = [b[3] for b in BILLS], [e[3] for e in LEDGER if e[3]]
    return {
        1: want(classes, header="green"),
        2: want(with_net, header="green", bold_total=True),
        3: want(breaks, never=every_asset),
        4: want({a[1]: [a[5]] for a in ADDITIONS}, never=[x for a in ASSETS if not a[5] for x in a[:2]]),
        5: want({asset(a[0]): [a[4], a[6]] for a in ADDITIONS if a[4] >= date(2025, 10, 4)}, never=every_asset),
        6: want(unlike, never=every_asset),
        7: want({p: [v, round(v / net * 100, 2)] for p, (v,) in sorted(places.items(), key=lambda kv: -kv[1][0])}, order=True),
        8: want(march, sheet="March Payroll"),
        9: want(off, never=everyone),
        10: want(more, never=everyone),
        11: want(quarter),
        12: want({w: v for w, v in quarter.items() if v[3] >= 200000}, never=everyone),
        13: want(health, never=everyone),
        14: want(_sums(BILLS, lambda b: b[1], *(lambda b, n=n: b[n] for n in (5, 6, 7, 8))) | {"total": [round(sum(b[n] for b in BILLS), 2) for n in (5, 6, 7, 8)]}, header="blue"),
        15: want(absent, never=numbers),
        16: want(claim, never=numbers),
        17: want(months, order=True),
        18: want(odd, never=numbers),
        19: want(nameless | {"total": [round(sum(v[0] for v in nameless.values()), 2)]}, never=numbers),
        20: want({f"*{k}": v for k, v in credit.items()}),
        21: want({v: [*map(abs, f), "Cr" if f[4] > 0 else "Dr"] for v, f in vendors.items()}),
        22: want({v: [f[4]] for v, f in owed[:3]}, order=True, never=[v for v, _ in owed]),
        23: want(cash, never=codes),
        24: want({e[1]: [e[5], e[0]] for e in last}, order=True, never=_VENDORS),
        25: want({e[1]: [round(e[5] / 1e5, 2)] for e in last}, order=True, never=[*_VENDORS, "PMT/"]),
    }


if __name__ == "__main__":
    for at, one in right().items():
        print(at, one)
