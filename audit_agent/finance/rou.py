"""Ind AS 116 lease schedules, ported from the ROU Master Bot reference tool's accounting engine.

Ported with the reference arithmetic (floating point, rounded to 2 places with round-half-up as the tool does):
payment in advance or arrears, monthly rate = IBR / 12 / 100, fixed and custom rent escalation, initial direct costs and lease
incentives in the right-of-use cost, straight-line depreciation over the original term, reassessments (rent, IBR, term) with
the gain-on-modification rule, mid-lease opening balances, lease-month and calendar-month schedule bases, the final-balance
adjustment, the position at a reporting date, the current/non-current split and the maturity profile.
Not ported: the security-deposit schedule, goal seek for the rate, branch/client management and bulk-import screens.
"""

from __future__ import annotations

import calendar
import math
from datetime import date, datetime, timedelta
from typing import Any

EPS = 2.220446049250313e-16


def r2(n: float) -> float:
    """Math.round((n + EPSILON) * 100) / 100 as in the reference tool (halves round up)."""
    return math.floor((n + EPS) * 100 + 0.5) / 100


def as_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


def num(value: Any) -> float:
    try:
        return float(str(value).replace(",", "")) if value not in (None, "") else 0.0
    except ValueError:
        return 0.0


def add_months(d: date, n: int) -> date:
    index = d.year * 12 + (d.month - 1) + n
    year, month = divmod(index, 12)
    return date(year, month + 1, min(d.day, calendar.monthrange(year, month + 1)[1]))


def months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month)


def fy_tag(d: date) -> str:
    start = d.year if d.month >= 4 else d.year - 1
    return f"FY {start}-{(start + 1) % 100:02d}"


def _basis(lease: dict[str, Any]) -> str:
    return "calendar" if lease.get("scheduleBasis") == "calendar" else "month"


def _month_index(start: date, d: date) -> int:
    months = months_between(start, d)
    if d.day < start.day:
        months -= 1
    return months + 1


def _calendar_index(start: date, d: date) -> int:
    return months_between(start, d) + 1


def custom_steps(lease: dict[str, Any]) -> list[dict[str, Any]]:
    start = as_date(lease["startDate"])
    if lease.get("escStepBasis") == "period" and isinstance(lease.get("customStepsPeriod"), list):
        index = _calendar_index if _basis(lease) == "calendar" else _month_index
        out = []
        for step in lease["customStepsPeriod"]:
            f, t = as_date(step.get("fromDate")), as_date(step.get("toDate"))
            if f and t:
                a, b = max(1, index(start, f)), max(1, index(start, t))
                if a <= b:
                    out.append({"fromMonth": a, "toMonth": b, "rent": step.get("rent")})
        return out
    return lease.get("customSteps") or []


def tenure(lease: dict[str, Any], original: bool = False) -> int:
    start, end = as_date(lease.get("startDate")), as_date(lease.get("endDate"))
    effective_end = end
    if not original and lease.get("hasReassessment"):
        for ra in lease.get("reassessments") or []:
            new_end = as_date(ra.get("newEndDate"))
            if new_end and (not effective_end or new_end > effective_end):
                effective_end = new_end
    if start and effective_end:
        months = (months_between(start, effective_end) + 1)
        if _basis(lease) == "calendar":
            months = months_between(start, effective_end) + 1
        manual = int(num(lease.get("tenureMonths")))
        return manual if manual > months else months
    return int(num(lease.get("tenureMonths")))


def period_meta(lease: dict[str, Any], n: int) -> list[dict[str, Any] | None]:
    meta: list[dict[str, Any] | None] = [None] * (n + 1)
    start = as_date(lease["startDate"])
    advance = (lease.get("paymentTiming") or "advance") == "advance"
    if _basis(lease) != "calendar":
        for m in range(1, n + 1):
            frm = add_months(start, m - 1)
            to = add_months(start, m) - timedelta(days=1)
            meta[m] = {"from": frm, "to": to, "date": frm, "factor": 1.0, "partial": False, "days": None, "days_in_month": None}
        return meta
    end = as_date(lease.get("endDate")) or add_months(start, n - 1)
    cursor = start
    for m in range(1, n + 1):
        first = date(cursor.year, cursor.month, 1)
        last = date(cursor.year, cursor.month, calendar.monthrange(cursor.year, cursor.month)[1])
        frm = cursor if m == 1 else first
        to = end if last > end else last
        days = (to - frm).days + 1
        meta[m] = {"from": frm, "to": to, "date": frm if advance else to, "factor": days / last.day, "partial": days < last.day,
                   "days": days, "days_in_month": last.day}
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    return meta


def rent_schedule(lease: dict[str, Any], n: int, reassessments: bool = True) -> list[float]:
    sched = [0.0] * (n + 1)
    base = num(lease.get("baseRent"))
    steps = custom_steps(lease)
    if lease.get("escalationType") == "custom" and steps:
        for m in range(1, n + 1):
            rent = base
            for s in steps:
                if s["fromMonth"] <= m <= s["toMonth"]:
                    rent = num(s["rent"])
                    break
            sched[m] = rent
    elif lease.get("escalationType") == "fixed" and num(lease.get("escalationPct")) > 0:
        freq = int(num(lease.get("escalationFreqMonths"))) or 12
        pct = num(lease.get("escalationPct"))
        for m in range(1, n + 1):
            sched[m] = base * (1 + pct / 100) ** ((m - 1) // freq)
    else:
        for m in range(1, n + 1):
            sched[m] = base
    if reassessments and lease.get("hasReassessment") and lease.get("reassessments"):
        start = as_date(lease["startDate"])
        for ra in sorted((x for x in lease["reassessments"] if as_date(x.get("date"))), key=lambda x: as_date(x["date"])):
            month = months_between(start, as_date(ra["date"])) + 1
            new_rent = num(ra.get("newRent"))
            for m in range(max(1, month), n + 1):
                sched[m] = new_rent
    return sched


def validate(lease: dict[str, Any]) -> list[str]:
    """Problems that stop a schedule being computed; an empty list means the inputs are usable."""
    problems = []
    if not as_date(lease.get("startDate")):
        problems.append("the lease start date")
    if not (as_date(lease.get("endDate")) or int(num(lease.get("tenureMonths")))):
        problems.append("the lease end date or the term in months")
    if num(lease.get("baseRent")) <= 0:
        problems.append("the monthly rent")
    if num(lease.get("ibr")) <= 0:
        problems.append("the incremental borrowing rate (IBR, % per year)")
    if lease.get("paymentTiming") not in {"advance", "arrears"}:
        problems.append("whether rent is paid in advance or in arrears")
    return problems


def compute(lease: dict[str, Any]) -> dict[str, Any]:
    n, n_orig = tenure(lease), tenure(lease, original=True)
    if n < 1:
        return {"error": "Invalid tenure", "rows": []}
    start = as_date(lease["startDate"])
    original = rent_schedule(lease, n_orig, reassessments=False)
    effective = rent_schedule(lease, n, reassessments=True)
    meta = period_meta(lease, n)
    meta_orig = meta if n_orig == n else period_meta(lease, n_orig)
    for m in range(1, n + 1):
        if meta[m]:
            effective[m] *= meta[m]["factor"]
    for m in range(1, n_orig + 1):
        if meta_orig[m]:
            original[m] *= meta_orig[m]["factor"]
    advance = lease.get("paymentTiming") == "advance"
    after_payment = advance and bool(lease.get("interestAfterPayment"))
    base_rate = num(lease.get("ibr")) / 12 / 100
    interest_rate = (num(lease.get("interestIBR")) or num(lease.get("ibr"))) / 12 / 100
    events = []
    if lease.get("hasReassessment") and lease.get("reassessments"):
        for ra in sorted((x for x in lease["reassessments"] if as_date(x.get("date"))), key=lambda x: as_date(x["date"])):
            events.append({"month": months_between(start, as_date(ra["date"])) + 1, "ibr": num(ra.get("newIBR")) or num(lease.get("ibr")),
                           "type": ra.get("type"), "raw": ra})
    initial = r2(sum(original[m] / (1 + base_rate) ** ((m - 1) if advance else m) for m in range(1, n_orig + 1)))
    idc = r2(num(lease.get("initialDirectCosts")))
    incentives = r2(num(lease.get("leaseIncentives")))
    rou_cost = r2(initial + idc - incentives)
    monthly_dep = rou_cost / n_orig if n_orig else 0.0
    opening_month = 0
    use_opening = bool(lease.get("hasMidLeaseOpening")) and as_date(lease.get("openingDate"))
    if use_opening:
        od = as_date(lease["openingDate"])
        if od >= start:
            opening_month = months_between(start, od) + 1
    valid_opening = bool(use_opening) and 1 <= opening_month <= n
    if valid_opening:
        open_liab, acc_dep, open_rou = r2(num(lease.get("openingLeaseLiab"))), r2(num(lease.get("openingAccDep"))), r2(num(lease.get("openingROUnbv")))
        remaining = n - opening_month + 1
        monthly_dep = open_rou / remaining if remaining > 0 else 0.0
        shown_liab, shown_cost = open_liab, r2(open_rou + acc_dep)
    else:
        open_liab, open_rou, acc_dep = initial, rou_cost, 0.0
        shown_liab, shown_cost = initial, rou_cost
    initial_dep = monthly_dep
    rows: list[dict[str, Any]] = []
    cur_rate = interest_rate
    adjustments: list[dict[str, Any]] = []
    for m in range(opening_month if valid_opening else 1, n + 1):
        info = meta[m]
        month_date = info["date"] if info else add_months(start, m - 1)
        ra = next((e for e in events if e["month"] == m), None)
        flag, adj, gain = False, 0.0, 0.0
        if ra:
            pre_liab, pre_rou = open_liab, open_rou
            pv_rate = ra["ibr"] / 12 / 100
            cur_rate = pv_rate
            new_liab = r2(sum(effective[k] / (1 + pv_rate) ** ((k - m) if advance else (k - m + 1)) for k in range(m, n + 1)))
            adj = r2(new_liab - open_liab)
            open_liab = new_liab
            proposed = r2(pre_rou + adj)
            if proposed < 0:
                gain, open_rou, adj = r2(-proposed), 0.0, r2(-pre_rou)
            else:
                open_rou = proposed
            remaining = n - m + 1
            monthly_dep = open_rou / remaining if remaining > 0 else 0.0
            flag = True
            adjustments.append({"month": m, "date": month_date, "amount": adj, "type": ra["type"], "new_ibr": ra["ibr"], "pre_liab": r2(pre_liab),
                                "new_liab": r2(open_liab), "pre_rou": r2(pre_rou), "gain": r2(gain)})
        payment = effective[m]
        # The reference tool charges interest on the opening liability even when rent is paid in advance (before that payment); the
        # standard effective-interest method charges it on the balance after the payment. The tool's behaviour is the default.
        interest = ((open_liab - payment) if after_payment else open_liab) * cur_rate
        close = open_liab - payment + interest if advance else open_liab + interest - payment
        if abs(close) < 0.01:
            close = 0.0
        dep = monthly_dep
        acc_dep += dep
        close_rou = open_rou - dep
        pv = (original[m] / (1 + base_rate) ** ((m - 1) if advance else m)) if m <= n_orig else 0.0
        rows.append({"m": m, "date": month_date, "fy": fy_tag(month_date), "rent": r2(payment), "pv": r2(pv), "extension": m > n_orig,
                     "open_liab": r2(open_liab), "interest": r2(interest), "payment": r2(payment), "close_liab": r2(close),
                     "open_rou": r2(open_rou), "dep": r2(dep), "close_rou": r2(close_rou), "acc_dep": r2(acc_dep), "reassess": flag,
                     "adjustment": r2(adj), "gain": r2(gain), "partial": bool(info and info["partial"]),
                     "from": info["from"] if info else None, "to": info["to"] if info else None})
        open_liab, open_rou = close, close_rou
    liability_adjustment = None
    if rows and abs(rows[-1]["close_liab"]) > 5:  # the reference tool forces the final balance to nil through the last interest
        last = rows[-1]
        liability_adjustment = {"month": last["m"], "original_interest": last["interest"], "adjusted_interest": r2(last["interest"] - last["close_liab"]),
                                "original_closing": last["close_liab"]}
        last["interest"], last["close_liab"] = liability_adjustment["adjusted_interest"], 0.0
    notes = []
    if liability_adjustment:
        notes.append(f"The closing liability was {liability_adjustment['original_closing']:,.2f} after the last payment and was forced to nil through the last "
                     f"month's interest ({liability_adjustment['original_interest']:,.2f} became {liability_adjustment['adjusted_interest']:,.2f}), as the reference tool does."
                     + (" For rent paid in advance this happens because interest is charged before the payment; use the corrected interest basis to avoid it."
                        if advance and not after_payment and not valid_opening and not events else ""))
    return {"n": n, "n_original": n_orig, "notes": notes, "interest_basis": "balance after payment" if after_payment else "opening liability", "initial_liability": shown_liab, "rou_cost": shown_cost, "monthly_dep": initial_dep, "rows": rows,
            "adjustments": adjustments, "idc": idc, "incentives": incentives, "payment_timing": "advance" if advance else "arrears",
            "transition_month": opening_month if valid_opening else None, "liability_adjustment": liability_adjustment,
            "base_rate": base_rate, "interest_rate": interest_rate}


def split_current(future: list[dict[str, Any]], closing_liab: float) -> dict[str, float]:
    if not future:
        return {"current": 0.0, "nc12": 0.0, "nc25": 0.0, "nc5": 0.0, "non_current": 0.0, "total": 0.0}

    def at(i: int) -> float:
        return future[i]["close_liab"] if i < len(future) else 0.0
    current = max(0.0, r2(closing_liab - at(11)))
    nc12 = max(0.0, r2(at(11) - at(23)))
    nc25 = max(0.0, r2(at(23) - at(59)))
    nc5 = max(0.0, r2(at(59)))
    return {"current": current, "nc12": nc12, "nc25": nc25, "nc5": nc5, "non_current": r2(nc12 + nc25 + nc5), "total": r2(closing_liab)}


def position_at(lease: dict[str, Any], reporting_date: date, period_start: date | None = None) -> dict[str, Any] | None:
    sched = compute(lease)
    if sched.get("error"):
        return None
    start = period_start or date(reporting_date.year if reporting_date.month >= 4 else reporting_date.year - 1, 4, 1)
    rows = sched["rows"]
    past = [r for r in rows if r["date"] <= reporting_date]
    future = [r for r in rows if r["date"] > reporting_date]
    last = past[-1] if past else None
    closing_liab = last["close_liab"] if last else sched["initial_liability"]
    closing_rou = last["close_rou"] if last else sched["rou_cost"]
    in_period = [r for r in rows if start <= r["date"] <= reporting_date]
    before = [r for r in rows if r["date"] < start]
    last_before = before[-1] if before else None
    transition = sched["transition_month"] is not None
    first_in_period = bool(rows) and rows[0]["date"] >= start
    recognised = bool(rows) and start <= rows[0]["date"] <= reporting_date
    return {"schedule": sched, "closing_liab": closing_liab, "closing_rou": closing_rou, "acc_dep": last["acc_dep"] if last else 0.0,
            "split": split_current(future, closing_liab), "dep": r2(sum(r["dep"] for r in in_period)), "interest": r2(sum(r["interest"] for r in in_period)),
            "payments": r2(sum(r["payment"] for r in in_period)), "additions": sched["rou_cost"] if recognised and not transition else 0.0,
            "additions_liab": sched["initial_liability"] if recognised and not transition else 0.0,
            "opening_liab": last_before["close_liab"] if last_before else (sched["initial_liability"] if first_in_period and transition else 0.0),
            "opening_rou": last_before["close_rou"] if last_before else (rows[0]["open_rou"] if first_in_period and transition else 0.0),
            "period_start": start, "reporting_date": reporting_date, "fy": fy_tag(reporting_date)}


def maturity(lease: dict[str, Any], reporting_date: date) -> dict[str, float]:
    sched = compute(lease)
    zero = {"y1": 0.0, "y12": 0.0, "y25": 0.0, "y5": 0.0, "y1pv": 0.0, "y12pv": 0.0, "y25pv": 0.0, "y5pv": 0.0, "total": 0.0}
    if sched.get("error"):
        return zero
    future = [r for r in sched["rows"] if r["date"] > reporting_date]
    if not future:
        return zero
    closing = 0.0
    for r in sched["rows"]:
        if r["date"] <= reporting_date:
            closing = r["close_liab"]
    one, two, five = add_months(reporting_date, 12), add_months(reporting_date, 24), add_months(reporting_date, 60)
    y1 = sum(r["payment"] for r in future if r["date"] <= one)
    y12 = sum(r["payment"] for r in future if one < r["date"] <= two)
    y25 = sum(r["payment"] for r in future if two < r["date"] <= five)
    y5 = sum(r["payment"] for r in future if r["date"] > five)

    def at(i: int) -> float:
        return future[i]["close_liab"] if i < len(future) else 0.0
    return {"y1": r2(y1), "y12": r2(y12), "y25": r2(y25), "y5": r2(y5), "y1pv": max(0.0, r2(closing - at(11))),
            "y12pv": max(0.0, r2(at(11) - at(23))), "y25pv": max(0.0, r2(at(23) - at(59))), "y5pv": max(0.0, r2(at(59))),
            "total": r2(y1 + y12 + y25 + y5)}
