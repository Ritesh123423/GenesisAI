"""The two client files of the second sealed set (benchmark/SEALED_2.md), both made up, and the right answers worked out from the lists themselves without any code of the application."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date, timedelta
from pathlib import Path
from random import Random
from typing import Any

from openpyxl import Workbook

r = Random(5177)

# ---------------------------------------------------------------------------------------- the lists
FEE_HEAD = ["Fee Bill", "Student", "Class", "Fee Head", "Due Date", "Fee Due", "Concession", "Received", "Received On", "Mode"]
_PUPILS = [("Aarush Tandon", "VI"), ("Bhavika Rele", "VI"), ("Chaitanya Oak", "VII"), ("Dhwani Parekh", "VII"), ("Eshwar Naidu", "VIII"), ("Falguni Bora", "VIII"), ("Gautam Sethi", "VIII"),
           ("Hrishita Lele", "IX"), ("Indrajit Pal", "IX"), ("Jivika Anand", "IX"), ("Kshitij Dhar", "X"), ("Lavanya Kini", "X")]
_FEES = {"Tuition Term 1": (date(2025, 4, 10), 24000), "Transport": (date(2025, 7, 10), 9000), "Tuition Term 2": (date(2025, 10, 10), 24000), "Hostel": (date(2025, 6, 16), 42000)}


def _fees() -> list[list[Any]]:
    out = []
    for n, (name, grade) in enumerate(_PUPILS):
        for head, (due, fee) in _FEES.items():
            if head == "Transport" and n % 4 == 0 or head == "Hostel" and n % 3 != 1:
                continue
            fee = fee + 500 * ["VI", "VII", "VIII", "IX", "X"].index(grade)
            less = r.choice([0, 0, 0, round(fee * 0.05), round(fee * 0.125), round(fee * 0.2)])
            how = r.choice(["full", "full", "full", "part", "none"])
            got = 0 if how == "none" else fee - less if how == "full" else round((fee - less) * r.choice([0.25, 0.4, 0.6])) + 7 * n
            day = due + timedelta(days=r.choice([-6, -3, -1, 0, 4, 9, 17, 26, 38, 51])) if got else None
            out.append([f"FB-{301 + len(out)}", name, grade, head, due, fee, less, got, day, r.choice(["Cash", "UPI", "Cheque", "Bank transfer"]) if got else None])
    return out


FEES = _fees()
VOUCHER_HEAD = ["Voucher No", "Date", "Site", "Expense Head", "Paid To", "Amount", "Mode", "Bill Attached", "Approved By"]
_PAID = {"Diesel": (["Saarthi Fuels", "Highway Fuel Stop"], 3200, 14800), "Freight": (["Garud Carriers", "Blue Ox Logistics"], 5200, 26000), "Labour": (["Ramdeen Contractor", "Sukhbir Contractor"], 9000, 38000), "Tea and snacks": (["Annapurna Canteen"], 180, 900),
         "Repairs": (["Vishal Welding Works", "Tulsi Electricals"], 1500, 17500), "Stationery": (["Pragati Paper Mart"], 240, 2100)}


def _vouchers() -> list[list[Any]]:
    out: list[list[Any]] = []
    day = date(2026, 1, 3)
    for n in range(42):
        head = r.choice(list(_PAID))
        names, low, high = _PAID[head]
        amount = r.randrange(low, high, 10) + r.choice([0, 0, 5])
        out.append([f"SV-{n + 1:03}", day, r.choice(["Rajkot", "Indore", "Belgaum", "Karnal"]), head, r.choice(names), amount, "Cash" if amount < 1000 else r.choice(["Cash", "Cash", "UPI", "NEFT"]), r.choice(["Yes", "Yes", "Yes", "No"]), r.choice(["R Iyer", "M Khatri", "R Iyer", None])])
        day += timedelta(days=r.choice([1, 2, 2, 3]))
    for first, second in ((8, 11), (24, 29)):              # the same bill paid a second time
        out[second][2:6] = out[first][2:6]
    return out


VOUCHERS = _vouchers()
BALANCE: dict[str, int] = {f[0]: f[5] - f[6] - f[7] for f in FEES}


def make(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)

    def book(name: str, title: str, rows: list[list[Any]]) -> None:
        wb = Workbook()
        ws = wb.active
        ws.title = title
        for row in rows:
            ws.append(row)
        for line in ws.iter_rows():
            for c in line:
                if isinstance(c.value, date):
                    c.number_format = "dd-mm-yyyy"
        wb.save(folder / name)

    book("fee_register_2025_26.xlsx", "Fee register", [["Nandanvan Day School"], ["Fee register for the year ended 31 March 2026"], [], FEE_HEAD, *FEES])
    book("site_vouchers_q4.xlsx", "Vouchers", [["Tarang Infra Works"], ["Site expense vouchers, January to March 2026"], [], VOUCHER_HEAD, *VOUCHERS])


# ---------------------------------------------------------------------------------------- the answers

def _sums(rows: Iterable[Any], key: Callable[[Any], str], *figures: Callable[[Any], float]) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for row in rows:
        held = out.setdefault(key(row), [0] * len(figures))
        for n, f in enumerate(figures):
            held[n] = round(held[n] + f(row), 2)
    return out


def one(_: Any) -> int:
    return 1


def right() -> dict[int, dict[str, Any]]:
    """For every request: the rows it wants, what must not be there, and what the look has to show.

    A row is named by words that stand in it: "a|b" for both, "a=b" for either, "*a" for a row that is told by its figures alone."""
    def want(rows: dict[str, list[Any]], order: bool = False, never: Iterable[str] = (), **look: Any) -> dict[str, Any]:
        return {"rows": rows, "order": order, "never": sorted(set(never) - {part for k in rows for both in k.split("|") for part in both.split("=")}), "look": look}

    def bill(f: list[Any]) -> str:
        return f"{f[0]}={f[1]}|{f[0]}={f[3]}"

    def bills(rows: Iterable[list[Any]], *figures: Callable[[Any], Any], order: bool = False, **look: Any) -> dict[str, Any]:
        kept = list(rows)
        return want({bill(f): [x(f) for x in figures] for f in kept}, order, {f[0] for f in FEES} | {f[1] for f in FEES}, **look)

    def vouchers(rows: Iterable[list[Any]], order: bool = False) -> dict[str, Any]:
        return want({v[0]: [v[5]] for v in rows}, order, {v[0] for v in VOUCHERS})

    def balance(f: list[Any]) -> int:
        return BALANCE[f[0]]

    def late(f: list[Any]) -> int:
        return int((f[8] - f[4]).days)
    owed = sorted((f for f in FEES if balance(f)), key=lambda f: -balance(f))
    paid = [f for f in FEES if f[8]]
    sites, heads, modes = ({v[n] for v in VOUCHERS} for n in (2, 3, 6))
    given = _sums(FEES, lambda f: f[1], lambda f: f[7])
    transport = [f for f in FEES if f[3] == "Transport" and f[2] in ("VIII", "IX") and balance(f)]
    by_site = _sums(VOUCHERS, lambda v: v[2], one, lambda v: v[5])
    months = {(2026, 1): "Jan", (2026, 2): "Feb", (2026, 3): "Mar"}
    received = _sums(sorted(paid, key=lambda f: f[8]), lambda f: f"{f[8]:%b}=/{f[8]:%m/%Y}={f[8]:%m-%Y}={f[8]:%Y-%m}", one, lambda f: f[7])
    twice = [v for v in VOUCHERS if sum(v[4:6] == x[4:6] for x in VOUCHERS) > 1]
    return {
        26: bills(owed, balance, order=True),
        27: bills((f for f in owed if f[3] != "Hostel"), balance, order=True),
        28: want({f"*{k}": v for k, v in _sums(FEES, lambda f: f[2], lambda f: f[5], lambda f: f[6], lambda f: f[7], balance).items()}),
        29: bills(sorted((f for f in paid if late(f) > 0), key=lambda f: -late(f)), late),
        30: want({"*late": _sums((f for f in paid if late(f) > 0), one, one, lambda f: f[7])[1], "*in time": _sums((f for f in paid if late(f) <= 0), one, one, lambda f: f[7])[1]}),      # type: ignore[index]
        31: want({**_sums((f for f in paid if f[9] != "Cash"), lambda f: f[9], one, lambda f: f[7])}, never=["Cash"]),
        32: want(received, order=True),
        33: want(dict(sorted(given.items(), key=lambda x: -x[1][0])[:5]), True, given),
        34: bills((f for f in FEES if f[6] / f[5] > 0.10), lambda f: round(f[6] / f[5] * 100, 2)),
        35: bills((f for f in FEES if not f[7]), lambda f: f[5]),
        36: bills(transport, balance),
        37: bills(transport, balance, header="green", bold_total=True),
        38: want(dict(by_site)),
        39: want({k: v for k, v in sorted(by_site.items(), key=lambda x: -x[1][1]) if k != "Indore"}, True, sites),
        40: vouchers(v for v in VOUCHERS if v[6] == "Cash" and v[5] > 10000),
        41: vouchers(v for v in VOUCHERS if v[7] == "No" and v[5] >= 500),
        42: vouchers(v for v in VOUCHERS if not v[8]),
        43: want({h: [sum(v[5] for v in VOUCHERS if v[3] == h and (v[1].year, v[1].month) == m) for m in months] for h in heads}),
        44: want(_sums((v for v in VOUCHERS if v[7] == "No"), lambda v: v[2], one, lambda v: v[5])),
        45: vouchers(twice),
        46: want({s: [sum(v[5] for v in VOUCHERS if v[2] == s and (v[6] == "Cash") == cash) for cash in (True, False)] for s in sites}),
        47: want(_sums((v for v in VOUCHERS if v[3] not in ("Diesel", "Freight")), lambda v: v[3], lambda v: v[5]), never=["Diesel", "Freight"]),
        48: vouchers(v for v in VOUCHERS if v[1] >= date(2026, 2, 16) and v[8] != "R Iyer"),
        49: vouchers(sorted(VOUCHERS, key=lambda v: -v[5])[:10], order=True),
        50: want({"*approved": _sums((v for v in VOUCHERS if v[8]), one, one, lambda v: v[5])[1], "*not approved": _sums((v for v in VOUCHERS if not v[8]), one, one, lambda v: v[5])[1]}),      # type: ignore[index]
    }
