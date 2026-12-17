"""ROU workpaper laid out like the ROU Master Bot's workbook: Summary, one formula-driven Schedule per lease, P&L Impact (FY-wise),
Balance Sheet, Journal Entries and Maturity Profile.

Schedules use live Excel formulas (the rent column is the input) whenever the lease is a plain one. A lease with a reassessment, an
opening balance or a final-balance adjustment is written as the engine's values, with a note, because its path does not follow one formula.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from audit_agent.finance import rou, xl

CUR = "#,##0.00;[Red]-#,##0.00"
MAX_LEASES = 25


def _sheet_name(text: str, taken: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\']", " ", text).strip()[:28] or "Schedule"
    name, n = base, 1
    while name.casefold() in taken:
        n += 1
        name = f"{base[:25]}_{n}"
    taken.add(name.casefold())
    return name


def _formula_ok(schedule: dict[str, Any]) -> bool:
    return not schedule["adjustments"] and schedule["transition_month"] is None and not schedule["liability_adjustment"]


def _interest_formula(schedule: dict[str, Any], r: int, p: int) -> str:
    return f"=(E{r}-G{r})*$E${p}" if schedule["interest_basis"] == "balance after payment" else f"=E{r}*$E${p}"


def write_schedule(wb: Workbook, name: str, lease: dict[str, Any], schedule: dict[str, Any], prepared_by: str) -> dict[str, Any]:
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    styler = xl.Styler(ws)
    xl.title(ws, f"Lease amortisation schedule: {lease.get('name') or name}",
             "Ind AS 116. The rent column is the only input; the other numeric columns are live formulas." if _formula_ok(schedule)
             else "Values from the schedule engine: this lease has a reassessment, opening balance or final-balance adjustment, so it is not a single formula.")
    advance = schedule["payment_timing"] == "advance"
    info = [("Lessor / party", lease.get("partyName") or "-"), ("IBR", f"{lease['ibr']}% a year"), ("Payment timing", "In advance (Para 26)" if advance else "In arrears (Para 26)"),
            ("Commencement", str(rou.as_date(lease["startDate"]))), ("End date", str(rou.as_date(lease.get("endDate")) or "-")), ("Term", f"{schedule['n']} months"),
            ("Initial lease liability", schedule["initial_liability"]), ("Monthly rent (first month)", rou.num(lease.get("baseRent"))),
            ("Initial direct costs (Para 24c)", schedule["idc"]), ("Lease incentives (Para 24b)", schedule["incentives"]), ("Interest charged on", schedule["interest_basis"]),
            ("Prepared by", prepared_by)]
    for i, (label, value) in enumerate(info, 4):
        styler.apply(ws.cell(i, 1, label), font=Font(name="Calibri", size=10, bold=True, color=xl.INK[2:]))
        styler.apply(ws.cell(i, 2, value), font=Font(name="Calibri", size=10, color=xl.INK[2:]), alignment=Alignment(horizontal="left"),
                     number_format=CUR if isinstance(value, float) else None)
    for k, text in enumerate(schedule["notes"]):
        ws.cell(4 + len(info) + k, 1, "Note: " + text)
        ws.cell(4 + len(info) + k, 1).font = Font(name="Calibri", size=10, bold=True, color=xl.ERR_TX[2:])
    p = 4 + len(info) + 1 + len(schedule["notes"])  # parameters row
    labels = [("A", "PARAMETERS"), ("B", "Discount rate (PV)"), ("D", "Interest rate (unwind)"), ("F", "Initial liability"), ("H", "ROU cost"), ("J", "Monthly depreciation")]
    for col, text in labels:
        ws[f"{col}{p}"] = text
        xl.header_cell(styler, ws[f"{col}{p}"], xl.BAND[1])
    header_row, first = p + 2, p + 3
    rows = schedule["rows"]
    last = first + len(rows) - 1
    formulas = _formula_ok(schedule)
    ws[f"C{p}"], ws[f"E{p}"] = schedule["base_rate"], schedule["interest_rate"]
    ws[f"C{p}"].number_format = ws[f"E{p}"].number_format = "0.0000000000"
    if formulas:
        ws[f"G{p}"] = f"=SUM(M{first}:M{last})"
        ws[f"I{p}"] = f"=G{p}+{schedule['idc']}-{schedule['incentives']}"
        ws[f"K{p}"] = f"=I{p}/{schedule['n_original']}"
    else:
        ws[f"G{p}"], ws[f"I{p}"], ws[f"K{p}"] = schedule["initial_liability"], schedule["rou_cost"], schedule["monthly_dep"]
    for ref in (f"G{p}", f"I{p}", f"K{p}"):
        ws[ref].number_format = CUR
    heads = ["Month", "Period date", "FY", "Rent / payment", "Opening liability", "Interest", "Payment", "Closing liability", "Opening ROU", "Depreciation",
             "Closing ROU", "Accumulated depreciation", "PV of payment at commencement", "Note"]
    for c, text in enumerate(heads, 1):
        ws.cell(header_row, c, text)
        xl.header_cell(styler, ws.cell(header_row, c), xl.HEAD if c <= 3 else xl.BRAND_D)
    body = Font(name="Calibri", size=10, color=xl.INK[2:])
    for i, row in enumerate(rows):
        r = first + i
        note = ", ".join(x for x in ("Reassessment" if row["reassess"] else "", "Part month" if row["partial"] else "", "Extension beyond original term" if row["extension"] else "") if x)
        exp = f"(A{r}-1)" if advance else f"A{r}"
        if formulas:
            cells = [row["m"], row["date"], row["fy"], row["payment"],
                     f"=$G${p}" if i == 0 else f"=H{r - 1}", _interest_formula(schedule, r, p), f"=D{r}",
                     f"=E{r}-G{r}+F{r}" if advance else f"=E{r}+F{r}-G{r}",
                     f"=$I${p}" if i == 0 else f"=K{r - 1}", f"=$K${p}", f"=I{r}-J{r}", f"=J{r}" if i == 0 else f"=L{r - 1}+J{r}",
                     f"=D{r}/(1+$C${p})^{exp}" if not row["extension"] else 0, note]
        else:
            cells = [row["m"], row["date"], row["fy"], row["payment"], row["open_liab"], row["interest"], row["payment"], row["close_liab"], row["open_rou"], row["dep"],
                     row["close_rou"], row["acc_dep"], row["pv"], note]
        for c, value in enumerate(cells, 1):
            styler.apply(ws.cell(r, c, value), font=body, border=xl.ALL_BORDERS, fill_=xl.fill(xl.ROW_ALT) if i % 2 else None,
                         alignment=Alignment(horizontal="left" if c in (1, 2, 3, 14) else "right"),
                         number_format=("dd-mmm-yyyy" if c == 2 else CUR if 4 <= c <= 13 else None))
    total_row = last + 1
    ws.cell(total_row, 1, "Total")
    for col in ("D", "F", "G", "J", "M"):
        ws[f"{col}{total_row}"] = f"=SUM({col}{first}:{col}{last})"
        xl.Styler(ws).apply(ws[f"{col}{total_row}"], font=Font(name="Calibri", size=10, bold=True, color=xl.INK[2:]), fill_=xl.fill(xl.TOTAL), border=xl.ALL_BORDERS, number_format=CUR)
    xl.Styler(ws).apply(ws.cell(total_row, 1), font=Font(name="Calibri", size=10, bold=True), fill_=xl.fill(xl.TOTAL), border=xl.ALL_BORDERS)
    xl.widths(ws, [30, 16, 11, 16, 17, 14, 14, 17, 16, 14, 16, 18, 20, 30])
    ws.freeze_panes = f"D{first}"
    return {"sheet": name, "first": first, "last": last, "formulas": formulas}


def write_workbook(path: Path, leases: list[dict[str, Any]], reporting_date: date, files: list[dict[str, Any]], prepared_by: str = "GenesisAI (draft)") -> dict[str, Any]:
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    taken = {"summary", "p&l impact (fy-wise)", "balance sheet", "journal entries", "maturity profile", "source files"}
    built: list[dict[str, Any]] = []
    for lease in leases[:MAX_LEASES]:
        schedule = rou.compute(lease)
        if schedule.get("error"):
            continue
        name = _sheet_name(f"Sch {len(built) + 1} {lease.get('name') or ''}", taken)
        info = write_schedule(wb, name, lease, schedule, prepared_by)
        built.append({"lease": lease, "schedule": schedule, "sheet": info, "position": rou.position_at(lease, reporting_date),
                      "maturity": rou.maturity(lease, reporting_date)})
    # Summary
    summary.sheet_view.showGridLines = False
    styler = xl.Styler(summary)
    xl.title(summary, "ROU summary schedule (Ind AS 116)", f"Reporting date {reporting_date:%d %b %Y}. Currency INR. Draft prepared by GenesisAI: not reviewed or approved.")
    heads = ["Sr", "Lease", "Rent / month (first)", "Open ROU", "Additions", "Depreciation", "ROU NBV", "Acc dep", "Open liability", "Additions (liability)", "Interest",
             "Payments", "Close liability", "Current", "Non-current"]
    for c, text in enumerate(heads, 1):
        summary.cell(4, c, text)
        xl.header_cell(styler, summary.cell(4, c), xl.HEAD if c <= 3 else xl.BRAND_D)
    for i, item in enumerate(built, 1):
        p, r = item["position"], 4 + i
        values = [i, item["lease"].get("name") or f"Lease {i}", rou.num(item["lease"].get("baseRent")), p["opening_rou"], p["additions"], p["dep"], p["closing_rou"], p["acc_dep"],
                  p["opening_liab"], p["additions_liab"], p["interest"], p["payments"], p["closing_liab"], p["split"]["current"], p["split"]["non_current"]]
        for c, value in enumerate(values, 1):
            styler.apply(summary.cell(r, c, value), font=Font(name="Calibri", size=10, color=xl.INK[2:]), border=xl.ALL_BORDERS,
                         number_format=CUR if c >= 3 else None, alignment=Alignment(horizontal="left" if c <= 2 else "right"))
    if built:
        tr = 5 + len(built)
        summary.cell(tr, 2, "Total")
        for c in range(3, 16):
            letter = summary.cell(4, c).column_letter
            summary.cell(tr, c, f"=SUM({letter}5:{letter}{tr - 1})")
        for c in range(1, 16):
            styler.apply(summary.cell(tr, c), font=Font(name="Calibri", size=10, bold=True), fill_=xl.fill(xl.TOTAL), border=xl.ALL_BORDERS, number_format=CUR if c >= 3 else None)
    flagged = [(i, item["schedule"]["notes"]) for i, item in enumerate(built, 1) if item["schedule"]["notes"]]
    for k, (i, notes) in enumerate(flagged):
        cell = summary.cell(7 + len(built) + k, 2, f"Lease {i}: {notes[0]}")
        cell.font = Font(name="Calibri", size=10, bold=True, color=xl.ERR_TX[2:])
    xl.widths(summary, [6, 30] + [17] * 13)
    summary.freeze_panes = "C5"
    # P&L Impact (FY-wise): live SUMIFS over each schedule
    pl = wb.create_sheet("P&L Impact (FY-wise)")
    pl.sheet_view.showGridLines = False
    styler = xl.Styler(pl)
    xl.title(pl, "P&L impact by financial year", "Depreciation, interest and cash paid, summed from each lease schedule by FY.")
    for c, text in enumerate(["Lease", "FY", "Depreciation", "Interest on lease liability", "Total P&L charge", "Cash paid (lease payments)"], 1):
        pl.cell(4, c, text)
        xl.header_cell(styler, pl.cell(4, c), xl.HEAD if c <= 2 else xl.BRAND_D)
    r = 5
    for item in built:
        sheet = item["sheet"]["sheet"]
        for fy in sorted({row["fy"] for row in item["schedule"]["rows"]}):
            pl.cell(r, 1, item["lease"].get("name") or sheet)
            pl.cell(r, 2, fy)
            pl.cell(r, 3, f"=SUMIFS('{sheet}'!$J:$J,'{sheet}'!$C:$C,$B{r})")
            pl.cell(r, 4, f"=SUMIFS('{sheet}'!$F:$F,'{sheet}'!$C:$C,$B{r})")
            pl.cell(r, 5, f"=C{r}+D{r}")
            pl.cell(r, 6, f"=SUMIFS('{sheet}'!$G:$G,'{sheet}'!$C:$C,$B{r})")
            for c in range(1, 7):
                styler.apply(pl.cell(r, c), font=Font(name="Calibri", size=10, color=xl.INK[2:]), border=xl.ALL_BORDERS, number_format=CUR if c >= 3 else None)
            r += 1
    xl.widths(pl, [30, 12, 18, 22, 18, 24])
    # Balance Sheet
    bs = wb.create_sheet("Balance Sheet")
    bs.sheet_view.showGridLines = False
    styler = xl.Styler(bs)
    xl.title(bs, f"Balance sheet position at {reporting_date:%d %b %Y}")
    for c, text in enumerate(["Lease", "ROU asset (NBV)", "Accumulated depreciation", "Lease liability: current", "Lease liability: non-current", "Lease liability: total"], 1):
        bs.cell(4, c, text)
        xl.header_cell(styler, bs.cell(4, c), xl.HEAD if c == 1 else xl.BRAND_D)
    for i, item in enumerate(built, 5):
        p = item["position"]
        for c, value in enumerate([item["lease"].get("name") or f"Lease {i - 4}", p["closing_rou"], p["acc_dep"], p["split"]["current"], p["split"]["non_current"], f"=D{i}+E{i}"], 1):
            styler.apply(bs.cell(i, c, value), font=Font(name="Calibri", size=10, color=xl.INK[2:]), border=xl.ALL_BORDERS, number_format=CUR if c > 1 else None)
    if built:
        t = 5 + len(built)
        bs.cell(t, 1, "Total")
        for c in range(2, 7):
            letter = bs.cell(4, c).column_letter
            bs.cell(t, c, f"=SUM({letter}5:{letter}{t - 1})")
        for c in range(1, 7):
            styler.apply(bs.cell(t, c), font=Font(name="Calibri", size=10, bold=True), fill_=xl.fill(xl.TOTAL), border=xl.ALL_BORDERS, number_format=CUR if c > 1 else None)
    xl.widths(bs, [30, 20, 24, 24, 26, 22])
    # Journal entries
    je = wb.create_sheet("Journal Entries")
    je.sheet_view.showGridLines = False
    styler = xl.Styler(je)
    xl.title(je, "Journal entries", "Initial recognition and the yearly charge, from the schedule engine. Draft: for the reviewer to post or reject.")
    for c, text in enumerate(["Lease", "Period", "Account", "Debit", "Credit", "Narration"], 1):
        je.cell(4, c, text)
        xl.header_cell(styler, je.cell(4, c), xl.HEAD if c <= 3 else xl.BRAND_D)
    r = 5
    entries: list[tuple[Any, ...]] = []
    for item in built:
        s, name = item["schedule"], item["lease"].get("name") or "Lease"
        if s["transition_month"] is None:
            entries += [(name, "Commencement", "Right-of-use asset", s["rou_cost"], None, "Initial recognition (liability + direct costs - incentives)"),
                        (name, "Commencement", "Lease liability", None, s["initial_liability"], "Present value of lease payments"),
                        ]
            if s["idc"] or s["incentives"]:
                entries += [(name, "Commencement", "Cash / payables (direct costs less incentives)", None, rou.r2(s["idc"] - s["incentives"]), "Para 24(b)-(c)")]
        for fy in sorted({row["fy"] for row in s["rows"]}):
            sel = [row for row in s["rows"] if row["fy"] == fy]
            entries += [(name, fy, "Depreciation on right-of-use asset", rou.r2(sum(x["dep"] for x in sel)), None, "Straight-line over the lease term"),
                        (name, fy, "Accumulated depreciation / ROU asset", None, rou.r2(sum(x["dep"] for x in sel)), ""),
                        (name, fy, "Interest on lease liability", rou.r2(sum(x["interest"] for x in sel)), None, "Unwinding of the discount"),
                        (name, fy, "Lease liability", None, rou.r2(sum(x["interest"] for x in sel)), ""),
                        (name, fy, "Lease liability", rou.r2(sum(x["payment"] for x in sel)), None, "Lease payments"),
                        (name, fy, "Cash / bank", None, rou.r2(sum(x["payment"] for x in sel)), "")]
    for entry in entries:
        for c, value in enumerate(entry, 1):
            styler.apply(je.cell(r, c, value), font=Font(name="Calibri", size=10, color=xl.INK[2:]), border=xl.ALL_BORDERS, number_format=CUR if c in (4, 5) else None)
        r += 1
    if entries:
        je.cell(r, 3, "Total")
        je.cell(r, 4, f"=SUM(D5:D{r - 1})")
        je.cell(r, 5, f"=SUM(E5:E{r - 1})")
        for c in range(1, 7):
            styler.apply(je.cell(r, c), font=Font(name="Calibri", size=10, bold=True), fill_=xl.fill(xl.TOTAL), border=xl.ALL_BORDERS, number_format=CUR if c in (4, 5) else None)
    xl.widths(je, [26, 16, 44, 18, 18, 52])
    # Maturity profile
    mp = wb.create_sheet("Maturity Profile")
    mp.sheet_view.showGridLines = False
    styler = xl.Styler(mp)
    xl.title(mp, f"Maturity profile at {reporting_date:%d %b %Y}", "Undiscounted payments and present value by time band (Para 58).")
    bands = [("Within 1 year", "y1", "y1pv"), ("1 to 2 years", "y12", "y12pv"), ("2 to 5 years", "y25", "y25pv"), ("More than 5 years", "y5", "y5pv")]
    for c, text in enumerate(["Lease", *[f"{b[0]}: undiscounted" for b in bands], "Total undiscounted", *[f"{b[0]}: present value" for b in bands]], 1):
        mp.cell(4, c, text)
        xl.header_cell(styler, mp.cell(4, c), xl.HEAD if c == 1 else xl.BRAND_D)
    for i, item in enumerate(built, 5):
        m = item["maturity"]
        values = [item["lease"].get("name") or f"Lease {i - 4}", *[m[b[1]] for b in bands], f"=SUM(B{i}:E{i})", *[m[b[2]] for b in bands]]
        for c, value in enumerate(values, 1):
            styler.apply(mp.cell(i, c, value), font=Font(name="Calibri", size=10, color=xl.INK[2:]), border=xl.ALL_BORDERS, number_format=CUR if c > 1 else None)
    if built:
        t = 5 + len(built)
        mp.cell(t, 1, "Total")
        for c in range(2, 10):
            letter = mp.cell(4, c).column_letter
            mp.cell(t, c, f"=SUM({letter}5:{letter}{t - 1})")
        for c in range(1, 10):
            styler.apply(mp.cell(t, c), font=Font(name="Calibri", size=10, bold=True), fill_=xl.fill(xl.TOTAL), border=xl.ALL_BORDERS, number_format=CUR if c > 1 else None)
    xl.widths(mp, [30] + [20] * 8)
    rows = [(f["role"], f"{f['filename']}  |  evidence {f['evidence_id']}  |  SHA-256 {f.get('sha256') or 'not recorded'}  |  {f.get('rows', 0):,} rows") for f in files] or [
        ("Source", "Lease terms given in the chat request")]
    rows += [("Not included", "Security deposit schedule, goal-seek of the rate, and the Para 52-60 disclosure sheet are not part of this workpaper."),
             ("Reviewed by", ""), ("Date reviewed", ""), ("Reviewer conclusion", ""), ("Approval status", "Not approved")]
    xl.notes_sheet(wb, "Source files", "Source, lineage and review", rows)
    wb.save(path)
    return {"leases": len(built), "schedules": [b["sheet"] for b in built], "skipped": max(0, len(leases) - MAX_LEASES)}
