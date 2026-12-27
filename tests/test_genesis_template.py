"""This year's working in last year's format (acceptance test 4), on generated working papers of different kinds,
so nothing depends on one client's layout."""

from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from audit_agent.genesis import orchestrator
from audit_agent.genesis import template as T
from audit_agent.genesis.xlformula import Evaluator, shift_rows


def ageing(folder: Path, *, dated_heads: bool = False, csv_data: bool = False, drop_bucket: bool = False) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "TR Ageing"
    ws["A1"], ws["A2"] = "ABC Private Limited", "Trade receivables ageing as at 31.03.2025"
    ws["A3"], ws["B3"], ws["C3"], ws["D3"] = "Prepared by", "RK", "Date", dt.date(2025, 5, 10)
    ws.append([])
    ws.append(["S.No", "Party", "0-30 days", "31-90 days", "Above 90 days", "Total", "Remarks"])
    for i, (p, a, b, c) in enumerate([("Alpha Traders", 100, 50, 10), ("Beta Ltd", 200, 0, 40),
                                      ("Gamma & Co", 80, 20, 0), ("Delta Stores", 60, 30, 90)], 1):
        r = 5 + i
        ws.append([i, p, a, b, c, f"=SUM(C{r}:E{r})", "Confirmed, balance agreed"])
    ws.append(["", "Total", "=SUM(C6:C9)", "=SUM(D6:D9)", "=SUM(E6:E9)", "=SUM(F6:F9)"])
    ws.append([])
    ws.append(["", "Conclusion: Based on the procedures performed, trade receivables are fairly stated and no exception was noted."])
    wb.save(folder / "PY TR ageing working FY 2024-25.xlsx")
    heads = ["Customer", "0 - 30 Days", "31 - 90 Days", ">90 Days", "Total"]
    rows = [("Alpha Traders", 120, 40, 5), ("Gamma & Co", 90, 0, 15), ("Delta Stores", 10, 20, 150),
            ("Epsilon Exports", 300, 0, 0)]
    if drop_bucket:
        heads = ["Customer", "0 - 30 Days", ">90 Days", "Total"]
    body = [[p, a, b, c, a + b + c] if not drop_bucket else [p, a, c, a + c] for p, a, b, c in rows]
    total = ["Total"] + [sum(r[i] for r in body) for i in range(1, len(heads))]
    if csv_data:
        with (folder / "debtors_ageing_31_03_2026.csv").open("w", newline="") as handle:
            w = csv.writer(handle)
            w.writerow(["Debtors ageing as on 31/03/2026"])
            w.writerow(heads)
            w.writerows(body + [total])
        return
    wb = Workbook()
    ws = wb.active
    ws.title = "Ageing"
    ws["A1"], ws["A2"] = "ABC Private Limited", "Debtors ageing as on 31/03/2026"
    ws.append([])
    ws.append(heads)
    for r in body + [total]:
        ws.append(r)
    wb.save(folder / "Debtors ageing 31.03.2026.xlsx")


def lead(folder: Path, *, date_cells: bool = False, missing_line: bool = False) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Lead"
    ws["A1"], ws["A2"] = "XYZ Limited — Lead schedule: current assets", "FY 2024-25"
    ws.append([])
    heads = [dt.datetime(2025, 3, 31), dt.datetime(2024, 3, 31)] if date_cells else ["As at 31.03.2025", "As at 31.03.2024"]
    ws.append(["Particulars", "Ref", *heads, "Variance", "Variance %", "Comments"])
    for i, (p, ref, a, b) in enumerate([("Inventories", "C1", 500, 450), ("Trade receivables", "C2", 800, 700),
                                        ("Cash and cash equivalents", "C3", 120, 200)]):
        r = 5 + i
        ws.append([p, ref, a, b, f"=C{r}-D{r}", f'=IF(D{r}=0,"",E{r}/D{r})', "Explained by management: higher sales"])
    ws.append(["Total current assets", "", "=SUM(C5:C7)", "=SUM(D5:D7)", "=C8-D8", '=IF(D8=0,"",E8/D8)'])
    wb.save(folder / "Lead schedule PY.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "BS"
    for r in (["XYZ Limited"], ["Balance Sheet as at 31 March 2026"], ["(Rs in lakhs)"], []):
        ws.append(r)
    ws.append(["Particulars", "Note", "As at 31 March 2026", "As at 31 March 2025"])
    lines = [("ASSETS", None, None, None), ("Current assets", None, None, None), ("Inventories", 5, 610, 500),
             ("Trade receivables", 6, 1100, 805), ("Cash and cash equivalents", 7, 90, 120),
             ("Total current assets", None, 1800, 1425), ("Total assets", None, 1800, 1425)]
    if missing_line:
        lines = [l for l in lines if l[0] != "Cash and cash equivalents"]
        lines = [(l[0], l[1], 1710, 1305) if l[0].startswith("Total") else l for l in lines]
    for r in lines:
        ws.append(list(r))
    wb.save(folder / "BS FY 2025-26.xlsx")


def tb_working(folder: Path, *, rows: int = 6) -> None:
    wb = Workbook()
    tb = wb.active
    tb.title = "TB"
    tb.append(["Ledger", "Group", "Closing balance"])
    for row in [("Salary", "Employee cost", 100), ("Bonus", "Employee cost", 20), ("Rent", "Other expenses", 50),
                ("Power", "Other expenses", 30)]:
        tb.append(list(row))
    wp = wb.create_sheet("Expense WP")
    wp["A1"] = "Expense analysis FY 2024-25"
    wp.append([])
    wp.append(["Group", "Amount", "Share"])
    wp.append(["Employee cost", "=SUMIF(TB!$B$2:$B$5,A4,TB!$C$2:$C$5)", "=B4/B6"])
    wp.append(["Other expenses", "=SUMIF(TB!$B$2:$B$5,A5,TB!$C$2:$C$5)", "=B5/B6"])
    wp.append(["Total", "=SUM(B4:B5)", "=SUM(C4:C5)"])
    wb.save(folder / "Expense working PY.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "Trial balance"
    ws.append(["Trial balance as at 31.03.2026"])
    ws.append([])
    ws.append(["Ledger name", "Group", "Closing balance"])
    ledgers = [("Salary", "Employee cost", 130), ("Bonus", "Employee cost", 25), ("Gratuity", "Employee cost", 10),
               ("Rent", "Other expenses", 55), ("Power", "Other expenses", 35), ("Repairs", "Other expenses", 15)][:rows]
    for row in ledgers:
        ws.append(list(row))
    wb.save(folder / "TB 31.03.2026.xlsx")


def run(folder: Path, tmp: Path, request: str = "Prepare the current-year working in the same format as last year"):
    return orchestrator.run(request, sorted(folder.iterdir()), engagement_id="T", home=tmp / "home", out_path=tmp / "out.xlsx")


def _review(out):
    return next(r for r in out.results.values() if r["agent"] == "quality_review")


@pytest.mark.parametrize("kind", ["xlsx", "csv"])
def test_ageing_rolled_forward_with_new_and_gone_items(tmp_path, kind):
    src = tmp_path / "in"
    src.mkdir()
    ageing(src, csv_data=kind == "csv")
    out = run(src, tmp_path)
    assert out.status == "verified", out.summary
    wb = load_workbook(tmp_path / "out.xlsx")
    ws = wb["TR Ageing"]
    labels = [ws.cell(r, 2).value for r in range(6, 11)]
    assert "Epsilon Exports" in labels and "Beta Ltd" in labels
    e = Evaluator(wb)
    total_row = next(r for r in range(6, 15) if ws.cell(r, 2).value == "Total")
    assert [e.value("TR Ageing", f"{c}{total_row}") for c in "CDEF"] == [520.0, 60.0, 170.0, 750.0]
    assert [ws.cell(r, 1).value for r in range(6, 11)] == [1, 2, 3, 4, 5]      # serials run on
    assert ws["A2"].value.endswith("31.03.2026")
    assert ws["B3"].value.startswith("To be signed") and ws["D3"].value.startswith("To be dated")
    beta = next(r for r in range(6, 11) if ws.cell(r, 2).value == "Beta Ltd")
    assert all(ws.cell(beta, c).value is None for c in (3, 4, 5))               # no figure carried for a gone party
    assert any("fairly stated" not in str(ws.cell(r, 2).value) for r in range(12, 16))
    assert "Roll-forward notes" in wb.sheetnames and "Quality review" in wb.sheetnames
    assert (src / "PY TR ageing working FY 2024-25.xlsx").exists()               # originals untouched
    assert load_workbook(src / "PY TR ageing working FY 2024-25.xlsx")["TR Ageing"]["C6"].value == 100


def test_a_bucket_missing_this_year_is_left_blank_not_carried(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    ageing(src, drop_bucket=True)
    out = run(src, tmp_path)
    made = next(r for r in out.results.values() if r["agent"] == "template_workpaper")
    missing = made["output"]["template"]["missing"]
    assert {x["column"] for x in missing} == {"31-90 days"}
    ws = load_workbook(tmp_path / "out.xlsx")["TR Ageing"]
    assert all(ws.cell(r, 4).value is None for r in range(6, 11))
    assert out.status == "partially_completed"


@pytest.mark.parametrize("date_cells", [False, True])
def test_lead_schedule_from_this_years_statements(tmp_path, date_cells):
    src = tmp_path / "in"
    src.mkdir()
    lead(src, date_cells=date_cells)
    out = run(src, tmp_path)
    assert out.status == "verified", out.summary
    wb = load_workbook(tmp_path / "out.xlsx")
    ws = wb["Lead"]
    e = Evaluator(wb)
    assert (e.value("Lead", "C8"), e.value("Lead", "D8")) == (1800.0, 1425.0)
    assert ws["E5"].value == "=C5-D5"
    made = next(r for r in out.results.values() if r["agent"] == "template_workpaper")
    assert [(x["label"], x["this_year_data"]) for x in made["output"]["template"]["differs"]] == [("Trade receivables", 805.0)]
    assert ws["G5"].value.startswith("To be updated") and ws["G5"].comment is not None
    assert ws["A2"].value == "FY 2025-26"


def test_a_line_not_in_this_years_data_is_blank_and_listed(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    lead(src, missing_line=True)
    out = run(src, tmp_path)
    ws = load_workbook(tmp_path / "out.xlsx")["Lead"]
    assert ws["C7"].value is None
    review = _review(out)
    assert any("Cash and cash equivalents" in o for o in review["output"]["open"])
    # last year's cash was carried from last year's working, but the client's previous-year total no longer has it
    # (regrouped): the reviewer must say so rather than pass a total that disagrees
    assert out.status == "requires_review"
    assert any("Lead!D8" in p and "1,305.00" in p for p in review["output"]["problems"])


@pytest.mark.parametrize("rows", [6, 3])
def test_pasted_trial_balance_is_refilled_and_ranges_follow(tmp_path, rows):
    src = tmp_path / "in"
    src.mkdir()
    tb_working(src, rows=rows)
    out = run(src, tmp_path)
    assert out.status == "verified", out.summary
    wb = load_workbook(tmp_path / "out.xlsx")
    e = Evaluator(wb)
    expected = {6: (165.0, 105.0), 3: (165.0, 0.0)}[rows]
    assert (e.value("Expense WP", "B4"), e.value("Expense WP", "B5")) == expected
    assert wb["TB"].cell(rows + 2, 1).value is None                              # last year's rows cleared


def test_reviewer_catches_a_tampered_roll_forward(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    lead(src)
    original = T.roll_forward

    def tampered(template, data, out, new_year=None):
        report = original(template, data, out, new_year)
        wb = load_workbook(out)
        wb["Lead"]["C5"] = 999
        wb["Lead"]["E6"] = 5                                                      # a formula overwritten
        wb.save(out)
        return report

    T.roll_forward = tampered
    try:
        out = run(src, tmp_path)
    finally:
        T.roll_forward = original
    problems = " | ".join(_review(out)["output"]["problems"])
    assert out.status == "requires_review"
    assert "Lead!C5" in problems and "no longer a formula" in problems and "client's figure" in problems


def test_one_file_or_unclear_files_ask_instead_of_guessing(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    ageing(src)
    (src / "Debtors ageing 31.03.2026.xlsx").unlink()
    out = run(src, tmp_path)
    assert out.status == "blocked" and "both last year's working paper and this year's data" in out.summary
    a, b = tmp_path / "a", tmp_path / "b"
    for folder in (a, b):
        folder.mkdir()
        wb = Workbook()
        wb.active.append(["x", 1])
        wb.save(folder / "book.xlsx")
    out = orchestrator.run("same format", [a / "book.xlsx", b / "book.xlsx"], engagement_id="T", home=tmp_path / "h2",
                           out_path=tmp_path / "o2.xlsx")
    assert out.status == "blocked" and "could not tell" in out.summary


def test_format_requests_are_recognised():
    for text in ("Prepare the current-year working in the same format", "use last year's working as the format",
                 "prepare it as per the attached format", "roll forward the PY workpaper", "fill this template"):
        assert T.wants_format(text), text
    for text in ("format the numbers in lakhs", "what is the due date", "variance analysis of the balance sheet",
                 "explain the roll forward of fixed assets", "prepare the fixed asset roll forward"):
        assert not T.wants_format(text), text


def test_formula_rows_shift_with_insertions():
    assert shift_rows("=SUM(D5:D20)+$D$21+D4", "WP", "WP", 10, 3) == "=SUM(D5:D23)+$D$24+D4"
    assert shift_rows("='WP'!D17+'Other'!D17", "Other", "WP", 10, 3) == "='WP'!D20+'Other'!D17"
    assert shift_rows('=IF(A12="D12",1,0)', "WP", "WP", 10, 3) == '=IF(A15="D12",1,0)'
