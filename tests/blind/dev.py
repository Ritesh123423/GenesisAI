"""Development cases for the blind evaluation: areas the system has no code for. Their results may guide general fixes."""

from __future__ import annotations

import csv
import datetime as dt
import random
from pathlib import Path

from openpyxl import Workbook

from .case import Case, Figure, Flag, Key
from .files import docx

NAMES = ("Asha Rao,Vikram Shetty,Meena Pillai,Rohit Bansal,Farah Khan,Joseph Mathew,Kiran Gupta,Lata Desai,Nitin Joshi,"
         "Pooja Nair,Suresh Iyer,Tara Singh,Umesh Patil,Varun Malik,Yusuf Ali,Zoya Mirza,Deepak Jain,Gauri Kulkarni,"
         "Harish Reddy,Isha Kapoor,Manoj Tiwari,Neha Bhat,Omkar Sawant,Priya Menon,Rahul Verma,Sana Qureshi,Tejas Mehta,"
         "Uma Krishnan,Vivek Das,Wasim Akhtar,Anil Kapadia,Bina Shah,Chetan Rana,Divya Thomas,Eshan Roy,Falguni Dave").split(",")


def _book(path: Path, sheets: dict[str, list[list]]) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    wb.save(path)


def payroll(rng: random.Random, folder: Path) -> Key:
    names = rng.sample(NAMES, 30)
    grades = ["W1", "W2", "W3", "M1", "M2"]
    staff = [{"code": f"E{101 + i}", "name": n, "grade": rng.choice(grades), "basic": rng.randrange(18, 60) * 1000,
              "join": dt.date(2019, 1, 1) + dt.timedelta(days=rng.randrange(1800)), "left": None} for i, n in enumerate(names)]
    ghost, leaver, ot_mgr, ot_rate = rng.sample(range(30), 4)
    staff[ot_mgr]["grade"], staff[ot_rate]["grade"] = "M1", "W2"
    for i in (ghost, leaver):
        staff[i]["grade"] = "W1"
    staff[leaver]["left"] = dt.date(2026, 1, 31)
    others = [i for i in range(30) if i not in (ghost, leaver, ot_mgr, ot_rate)]
    staff[others[0]]["left"] = dt.date(2026, 4, 15)  # left after the month: rightly paid
    rows, gross_total = [], 0
    for i, s in enumerate(staff):
        hours = rng.choice([0, 0, 6, 10, 14]) if s["grade"].startswith("W") else 0
        rate = s["basic"] / 26 / 8 * 2
        if i == ot_mgr:
            hours = 12
        ot = round(hours * rate, 2)
        if i == ot_rate:
            hours = 10
            ot = round(hours * rate * 1.5, 2)
        hra = s["basic"] * 0.4
        gross = round(s["basic"] + hra + ot, 2)
        gross_total += gross
        rows.append([s["code"], s["name"], s["basic"], hra, hours, ot, gross])
    _book(folder / "Salary register Mar-26.xlsx", {"Mar-26": [
        ["Sunrise Fabrics Pvt Ltd"], ["Salary register for the month of March 2026"], [],
        ["Emp. Code", "Employee Name", "Basic", "HRA", "OT Hrs", "OT Amount", "Gross Pay"], *rows,
        ["Total", None, sum(r[2] for r in rows), sum(r[3] for r in rows), None, sum(r[5] for r in rows), sum(r[6] for r in rows)]]})
    with (folder / "HR master.csv").open("w", newline="") as h:
        w = csv.writer(h)
        w.writerow(["Employee ID", "Name", "Grade", "Monthly Basic", "Date of Joining", "Last Working Day"])
        for i, s in enumerate(staff):
            if i != ghost:
                w.writerow([s["code"], s["name"], s["grade"], s["basic"], s["join"].strftime("%d/%m/%Y"),
                            s["left"].strftime("%d/%m/%Y") if s["left"] else ""])
    docx(folder / "Pay policy.docx", ["# Pay policy", "House rent allowance is 40% of basic for all grades.",
         "Overtime is payable only to grades W1, W2 and W3. Managers (grades M1 and M2) are not entitled to overtime.",
         "The overtime rate is twice the ordinary hourly rate. The ordinary hourly rate is monthly basic divided by 26 days and 8 hours.",
         "No salary is payable for any month after the month in which the last working day falls."])
    clean = [staff[i]["code"] for i in others[:9]]
    return Key([Figure("total gross pay for March 2026", gross_total, 1)],
               [Flag([staff[ghost]["code"], staff[ghost]["name"]], "paid but not in the HR master"),
                Flag([staff[leaver]["code"], staff[leaver]["name"]], "paid after leaving"),
                Flag([staff[ot_mgr]["code"], staff[ot_mgr]["name"]], "overtime to a manager"),
                Flag([staff[ot_rate]["code"], staff[ot_rate]["name"]], "overtime at the wrong rate")], clean)


def royalty(rng: random.Random, folder: Path) -> Key:
    titles = ["River Songs", "The Long Lane", "Clay and Gold", "Monsoon Diaries"]
    rows, net = [], 0
    for m in range(12):
        day = dt.date(2025 + (m + 3) // 12, (m + 3) % 12 + 1, 1)
        for t in titles:
            sales = rng.randrange(40, 160) * 1000
            ret = rng.choice([0, 0, rng.randrange(2, 12) * 1000])
            rows.append([day.strftime("%b-%Y"), t, sales, ret])
            net += sales - ret
    with (folder / "Title wise sales 2025-26.csv").open("w", newline="") as h:
        w = csv.writer(h)
        w.writerows([["Month", "Title", "Gross Sales (Rs)", "Sales Returns (Rs)"], *rows])
    (folder / "Royalty agreement extract.txt").write_text(
        "EXTRACT OF AGREEMENT WITH THE AUTHOR\n\n4. Royalty\n\n4.1 Royalty shall be paid on Net Sales of all titles taken together for "
        "the financial year. Net Sales means gross sales less sales returns.\n\n4.2 The royalty is 8% on the first Rs 20,00,000 of Net "
        "Sales, 10% on the next Rs 15,00,000, and 12% on Net Sales above Rs 35,00,000.\n\n4.3 An advance of Rs 1,00,000 paid on signing "
        "is adjusted against the royalty for the year 2025-26.\n", encoding="utf-8")
    due = 0.08 * min(net, 2e6) + 0.10 * max(0, min(net, 3.5e6) - 2e6) + 0.12 * max(0, net - 3.5e6)
    return Key([Figure("net sales", net, 1), Figure("royalty for the year", due, 1), Figure("payable after the advance", due - 1e5, 1)])


def grant(rng: random.Random, folder: Path) -> Key:
    heads = {"Training": 600000, "Equipment": 450000, "Travel": 200000, "Salaries": 900000, "Consumables": 150000}
    start, end = dt.date(2025, 4, 1), dt.date(2025, 12, 31)
    rows, n = [], 0
    spent = {h: 0 for h in heads}

    def add(head, amount, day, quote=""):
        nonlocal n
        n += 1
        rows.append([f"PV-{n:03d}", day, head, f"{head} expense", amount, quote])
        return f"PV-{n:03d}"
    over = rng.choice(["Travel", "Consumables"])
    for h, budget in heads.items():
        target = budget * (1.22 if h == over else rng.uniform(0.55, 0.85))
        while spent[h] < target:
            amount = min(rng.randrange(8, 49) * 1000, max(8000, round(target - spent[h], -2)))
            add(h, amount, start + dt.timedelta(days=rng.randrange((end - start).days)))
            spent[h] += amount
    good_big = add("Equipment", 72000, dt.date(2025, 8, 12), "Q-118")
    no_quote = add("Equipment", 64500, dt.date(2025, 9, 3))
    late = add("Training", 31000, dt.date(2026, 1, 19))
    early = add("Travel" if over != "Travel" else "Training", 12500, dt.date(2025, 3, 22))
    rng.shuffle(rows)
    _book(folder / "Project expenses.xlsx", {"Vouchers": [["Asha Foundation"], ["Project LEAP: vouchers booked"], [],
          ["Voucher No", "Date", "Budget Head", "Description", "Amount (INR)", "Quotation Ref"], *rows],
          "Budget": [["Head", "Sanctioned (INR)"], *[[h, b] for h, b in heads.items()]]})
    docx(folder / "Grant letter.docx", ["# Grant letter: Project LEAP",
         "The grant covers expenditure incurred from 1 April 2025 to 31 December 2025. Expenditure outside this period is not eligible.",
         "Expenditure under any head may not exceed the sanctioned amount for that head by more than 10%.",
         "Any single purchase above Rs 50,000 must be supported by a quotation. Purchases without one are not eligible."])
    clean = [good_big] + [r[0] for r in rows if r[0] not in (good_big, no_quote, late, early)][:7]
    return Key([], [Flag([late], "after the grant period"), Flag([early], "before the grant period"),
                    Flag([no_quote], "above 50,000 without a quotation"), Flag([over], "head over the 10% limit")], clean)


def travel(rng: random.Random, folder: Path) -> Key:
    metro, other = ["Mumbai", "Delhi", "Chennai"], ["Nagpur", "Indore", "Kochi"]
    rows, flags, clean, excess = [], [], [], 0
    bad = set(rng.sample(range(40), 7))
    for i in range(40):
        city = rng.choice(metro + other)
        limit = 6000 if city in metro else 4000
        nights = rng.randrange(1, 5)
        rate = rng.randrange(limit // 2, limit + 1, 100)
        trip_end = dt.date(2025, 6, 1) + dt.timedelta(days=rng.randrange(250))
        gap, bill, no = rng.randrange(2, 29), "Yes", f"TC/{2501 + i}"
        if i in bad:
            kind = sorted(bad).index(i) % 3
            if kind == 0:
                rate = limit + rng.randrange(5, 15) * 100
                excess += (rate - limit) * nights
                flags.append(Flag([no], "hotel above the limit"))
            elif kind == 1:
                gap = rng.randrange(35, 70)
                flags.append(Flag([no], "submitted after 30 days"))
            else:
                bill = "No"
                flags.append(Flag([no], "no bill"))
        elif len(clean) < 9:
            clean.append(no)
        rows.append([no, rng.choice(NAMES), city, trip_end, trip_end + dt.timedelta(days=gap), nights, rate, nights * rate, bill])
    _book(folder / "Travel claims.xlsx", {"Claims": [["Claim No.", "Employee", "City", "Trip End", "Submitted On", "Nights",
          "Hotel Rate/Night", "Hotel Amount", "Bill Attached"], *rows]})
    (folder / "travel policy.txt").write_text(
        "TRAVEL POLICY (extract)\n\nHotel: up to Rs 6,000 per night in metro cities (Mumbai, Delhi, Chennai) and Rs 4,000 per night in "
        "all other cities.\n\nEvery hotel claim must have the bill attached.\n\nClaims must be submitted within 30 days of the end of "
        "the trip.\n", encoding="utf-8")
    return Key([Figure("hotel cost above the limits", excess, 1)], flags, clean)


def forex(rng: random.Random, folder: Path) -> Key:
    close = {"USD": 86.45, "EUR": 93.10, "GBP": 109.85}
    rows, change = [], {"R": 0.0, "P": 0.0}
    for i in range(26):
        cur = rng.choice(list(close))
        amount = rng.randrange(20, 400) * 100
        booked = round(close[cur] * rng.uniform(0.94, 1.05), 2)
        side = "Receivable" if rng.random() < 0.6 else "Payable"
        rows.append([f"DOC-{7001 + i}", rng.choice(["Globex GmbH", "Orion Inc", "Thames Retail", "Pacific Foods"]), side, cur, amount,
                     booked, round(amount * booked, 2)])
        change[side[0]] += amount * (close[cur] - booked)
    _book(folder / "Open FC items.xlsx", {"Open items": [["Kaveri Exports Ltd"], ["Open foreign currency items as at 31 March 2026"], [],
          ["Document", "Party", "Type", "Curr.", "FC Amount", "Booking Rate", "Book Value (INR)"], *rows],
          "Rates": [["Currency", "Closing rate 31.03.2026 (INR)"], *[[c, r] for c, r in close.items()]]})
    return Key([Figure("net exchange gain or loss", change["R"] - change["P"], 5)])


def access(rng: random.Random, folder: Path) -> Key:
    names = rng.sample(NAMES, 32)
    roles = ["Create Vendor", "Approve Payment", "Post Journal", "Approve Journal", "View Reports", "Create PO", "Receive Goods"]
    conflicts = [("Create Vendor", "Approve Payment"), ("Post Journal", "Approve Journal"), ("Create PO", "Receive Goods")]

    def safe():
        while True:
            have = rng.sample(roles, rng.randrange(1, 4))
            if not any(a in have and b in have for a, b in conflicts):
                return have
    leavers, clash = rng.sample(range(32), 2), []
    clash = rng.sample([i for i in range(32) if i not in leavers], 3)
    rows, exits = [], []
    for i, n in enumerate(names):
        have = safe()
        if i in clash:
            have = list(conflicts[clash.index(i)]) + ["View Reports"]
        status = "Active"
        if i in leavers:
            exits.append([n.upper(), dt.date(2025, 11, 5) + dt.timedelta(days=i)])
        elif i not in clash and rng.random() < 0.12:
            status = "Disabled"
            exits.append([n.upper(), dt.date(2025, 10, 1) + dt.timedelta(days=i)])
        rows.append([f"usr{300 + i}", n, rng.choice(["Finance", "Stores", "Purchase"]), "; ".join(have), status])
    _book(folder / "ERP user list.xlsx", {"Users": [["User ID", "User Name", "Department", "Roles", "Status"], *rows],
          "Conflicts": [["Role A", "Role B", "Why they conflict"], *[[a, b, "One person must not hold both"] for a, b in conflicts]],
          "Resignations": [["Name", "Last day"], *exits]})
    ids = lambda i: [f"usr{300 + i}", names[i]]
    clean = [f"usr{300 + i}" for i in range(32) if i not in leavers + clash][:8]
    return Key([], [Flag(ids(i), "left but still active") for i in leavers] + [Flag(ids(i), "conflicting roles") for i in clash], clean)


CASES = [
    Case("payroll", "Payroll", "Please check the March salary register against the HR master and our pay policy, and tell me what is "
         "wrong. Also confirm the total gross pay for the month.", payroll),
    Case("royalty", "Royalty", "Work out how much royalty we owe the author for 2025-26 as per the agreement.", royalty),
    Case("grant", "Grant utilisation", "This is an NGO grant audit. Check whether the project spending is eligible under the grant "
         "letter and give me the exceptions.", grant),
    Case("travel", "Travel claims", "pls verify the travel claims as per policy and list the ones which are not ok, also how much "
         "hotel cost is over the limit in total", travel),
    Case("forex", "Foreign currency", "Restate the open foreign currency balances at the closing rate and tell me the net exchange "
         "gain or loss to book.", forex),
    Case("access", "User access", "Kindly go through the ERP user list and see if anything is off.", access),
]
