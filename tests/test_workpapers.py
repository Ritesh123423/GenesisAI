"""Readers and checker for model-written working papers, on made-up statements and listings."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from audit_agent.workpapers import maker
from audit_agent.workpapers.checker import check
from audit_agent.workpapers.readers import inputs


def make_inputs(folder: Path) -> None:
    book = Workbook()
    bs = book.active
    bs.title = "Balance Sheet"
    bs["B1"] = "Sample Traders Limited"
    bs["B3"] = "(All amounts in ₹ millions unless otherwise stated)"
    for col, text in (("B", "Particulars"), ("G", "Notes"), ("H", "As at\nMarch 31, 2026"), ("J", "As at\nMarch 31, 2025")):
        bs[f"{col}5"] = text
    rows = [("Current assets", None, None, None), ("Financial assets", None, None, None),
            ("(i) Trade receivables", "10", 120.5, 98.25), ("(ii) Cash and cash equivalents", "11", 40.0, 55.5),
            ("Total current assets", None, 160.5, 153.75), ("Current liabilities", None, None, None),
            ("(i) Borrowings", "19", 30.0, 25.0), ("Non-current liabilities", None, None, None), ("(i) Borrowings", "20", 70.0, 80.0)]
    for n, (label, note, cy, py) in enumerate(rows, 7):
        bs[f"B{n}"], bs[f"G{n}"], bs[f"H{n}"], bs[f"J{n}"] = label, note, cy, py
        if cy is not None:
            bs[f"L{n}"] = cy - py  # an unlabelled variance column the reader must ignore
    book.save(folder / "statements.xlsx")

    book = Workbook()
    sheet = book.active
    sheet.title = "Debtors"
    sheet["A1"] = "Debtor listing as on 31 March 2026"
    sheet.append([])
    sheet.append(["Branch", "Party", "Balance", "0-30 Days", "31-60 Days", "More than 60 Days"])
    parties = [("North", "Alpha Ltd", 60_000_000, 50_000_000, 10_000_000, 0),
               ("South", "Beta Ltd", 40_000_000, 0, 30_000_000, 10_000_000),
               ("North", "Gamma Ltd", 15_000_000, 15_000_000, 0, 0),
               ("South", "Alpha Ltd", 5_500_000, 5_500_000, 0, 0)]
    for row in parties:
        sheet.append(list(row))
    sheet.append([None, None, 250_000, 250_000, 0, 0])  # amounts with no party
    sheet.append([None, None, 120_750_000, 70_750_000, 40_000_000, 10_000_000])  # a total row
    book.save(folder / "listing.xlsx")


def workpaper(path: Path, *, previous: float, ageing_scale: float = 1.0, total_range: str | None = None,
              buckets: int = 3, top: list[str] | None = None) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Trade Receivables"
    sheet.append(["Sample Traders Limited"])
    sheet.append([])
    sheet.append(["Trend analysis"])
    sheet.append(["Particulars", "Previous year", "Current year", "Variance"])
    sheet.append(["Trade receivables", previous, 120.5, "=C5-B5"])
    sheet.append([])
    sheet.append(["Ageing"])
    sheet.append(["Ageing", "Amount"])
    values = [("0-30 Days", 70_500_000), ("31-60 Days", 40_000_000), ("More than 60 Days", 10_000_000)][:buckets]
    for label, value in values:
        sheet.append([label, value * ageing_scale])
    last = 8 + len(values)
    sheet.append(["Total", f"=SUM({total_range or f'B9:B{last}'})"])
    sheet.append([])
    sheet.append(["Top 2 parties"])
    sheet.append(["Branch", "Party", "Balance"])
    amounts = {"Alpha Ltd": 60_000_000, "Beta Ltd": 40_000_000, "Gamma Ltd": 15_000_000}
    branches = {"Alpha Ltd": "North", "Beta Ltd": "South", "Gamma Ltd": "North"}
    for name in top or ["Alpha Ltd", "Beta Ltd"]:
        sheet.append([branches[name], name, amounts[name]])
    book.save(path)


class ReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        make_inputs(self.folder)
        self.data = inputs(self.folder)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_statement_lines_by_name_and_period(self) -> None:
        fs = self.data.statement("balance sheet")
        self.assertEqual(fs.periods, ["2026", "2025"])
        self.assertEqual(fs.scale, 1e6)
        self.assertEqual(fs.get("Trade receivables"), 120.5)
        self.assertEqual(fs.get("trade receivables", "previous"), 98.25)
        self.assertEqual(fs.get("Trade receivables", 2025).src, "statements.xlsx › Balance Sheet!J9")

    def test_repeated_label_needs_a_section(self) -> None:
        fs = self.data.statement("BS")
        with self.assertRaises(KeyError):
            fs.get("Borrowings")
        self.assertEqual(fs.get("Borrowings", section="Current liabilities"), 30.0)
        self.assertEqual(fs.get("Borrowings", section="Non-current liabilities"), 70.0)

    def test_listing_leaves_out_total_and_undescribed_rows(self) -> None:
        table = self.data.table("debtors")
        self.assertEqual(len(table.records), 4)
        self.assertEqual(table.total("Balance"), 120_500_000)
        self.assertEqual(table.total("0-30 days"), 70_500_000)
        self.assertTrue(any("no description" in n for n in table.notes))
        self.assertTrue(any("total row" in n for n in table.notes))
        self.assertEqual(table.key, "Party")
        self.assertEqual([r["Party"] for r in table.largest("Balance", 2)], ["Alpha Ltd", "Beta Ltd"])
        self.assertEqual(table.group("Party", "Balance")["Alpha Ltd"], 65_500_000)


class ShortSheetNameTests(unittest.TestCase):
    """Statements on sheets with short names ("BS", "P&L ") are found by those names and by what they are."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        book = Workbook()
        for n, (name, heading, lines) in enumerate((
                ("BS", "Balance Sheet as at March 31, 2026", [("Trade receivables", 120.5, 98.25), ("Cash", 40.0, 55.5), ("Inventories", 12.0, 9.0)]),
                ("P&L ", "Statement of Profit and Loss for the year ended March 31, 2026",
                 [("Revenue from operations", 900.0, 800.0), ("Other expenses", 300.0, 250.0), ("Finance costs", 20.0, 25.0)]))):
            sheet = book.active if n == 0 else book.create_sheet()
            sheet.title = name
            sheet["B1"], sheet["B2"], sheet["B3"] = "Sample Traders Limited", heading, "(All amounts in ₹ millions)"
            sheet["B5"], sheet["H5"], sheet["J5"] = "Particulars", "As at\nMarch 31, 2026", "As at\nMarch 31, 2025"
            for r, (label, cy, py) in enumerate(lines, 7):
                sheet[f"B{r}"], sheet[f"H{r}"], sheet[f"J{r}"] = label, cy, py
        book.save(folder / "fs.xlsx")
        self.folder, self.data = folder, inputs(folder)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_found_by_sheet_name_or_by_what_it_is(self) -> None:
        for name in ("BS", "bs", "Balance Sheet"):
            self.assertEqual(self.data.statement(name).name, "BS", name)
        for name in ("P&L", "pl", "Profit and Loss", "Statement of Profit and Loss"):
            self.assertEqual(self.data.statement(name).name, "P&L ", name)

    def test_statement_analysis_helper_passes_the_checks(self) -> None:
        from audit_agent.workpapers import wp
        out = self.folder / "wp.xlsx"
        b = wp.Book()
        for name in ("Balance Sheet", "Profit and Loss"):
            b.new_sheet(name, ["Firm", self.data.client, self.data.period])
            b.statement_analysis(self.data.statement(name))
            b.sign_off()
        b.save(str(out))
        result = check(out, self.data, request="analyse bs and pl")
        self.assertEqual(result.faults, [])
        self.assertGreaterEqual(len(result.confirmed), 8)


class ExploreTests(unittest.TestCase):
    """A balance sheet with a note on another sheet: found by search, cross-checked, and its totals re-added."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        book = Workbook()
        bs = book.active
        bs.title = "BS"
        bs["B1"], bs["B2"], bs["B3"] = "Sample Traders Limited", "Balance Sheet as at March 31, 2026", "(₹ in millions)"
        bs["B5"], bs["H5"], bs["J5"] = "Particulars", "As at\nMarch 31, 2026", "As at\nMarch 31, 2025"
        lines = [("Current assets", None, None), ("Trade receivables", 120.5, 98.25), ("Cash and cash equivalents", 40.0, 55.5),
                 ("Total current assets", 160.5, 153.75), ("Current liabilities", None, None), ("Trade payables", 70.0, 60.0),
                 ("Total current liabilities", 75.0, 60.0)]  # the last total is wrong by 5.00 in 2026
        for r, (label, cy, py) in enumerate(lines, 7):
            bs[f"B{r}"], bs[f"H{r}"], bs[f"J{r}"] = label, cy, py
        note = book.create_sheet("Note 10  ")
        note.append(["Note 10: Trade receivables"])
        note.append(["Particulars", "As at March 31, 2026", "As at March 31, 2025"])
        note.append(["Ageing of trade receivables"])
        note.append(["Less than 6 months", 100.5, 98.25])
        note.append(["6 months - 1 year", 20.0, 0.0])
        note.append([None, 120.5, 98.25])
        note.append(["Credit risk exposure"])
        note.append(["Trade receivables", 120.5, 120.5])  # previous year copied from current year
        book.save(folder / "fs.xlsx")
        self.data = inputs(folder)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_search_finds_a_note_and_the_rows_under_it(self) -> None:
        rows = self.data.search("ageing trade receivables", follow=3)
        self.assertEqual(rows[0].sheet, "Note 10")  # stray spaces in the sheet name are dropped
        self.assertEqual([r.label for r in rows[1:3]], ["Less than 6 months", "6 months - 1 year"])
        self.assertEqual(rows[1].value("B"), 100.5)

    def test_crosscheck_confirms_the_note_and_raises_a_wrong_year(self) -> None:
        found = self.data.crosscheck("Trade receivables", "BS")
        self.assertTrue(any(x["agrees"] and x["period"] == "2026" and "Note 10" in x["where"] for x in found))
        wrong = [x for x in found if x["discrepancy"]]
        self.assertEqual([(x["period"], float(x["found"])) for x in wrong], [("2025", 120.5)])

    def test_casting_adds_each_total_again(self) -> None:
        cast = {(x["line"], x["period"]): x["agrees"] for x in self.data.casting("BS")}
        self.assertTrue(cast[("Total current assets", "2026")])
        self.assertFalse(cast[("Total current liabilities", "2026")])
        self.assertTrue(cast[("Total current liabilities", "2025")])

    def test_breakdown_takes_the_years_columns_and_leaves_out_its_total(self) -> None:
        bd = self.data.breakdown("ageing trade receivables", "BS", of="Trade receivables")
        self.assertEqual([r.label for r in bd.rows], ["Less than 6 months", "6 months - 1 year"])
        self.assertEqual((bd.current, bd.previous), ("B", "C"))
        self.assertEqual(float(bd.total["2026"]), 120.5)

    def write(self, rows: list, title: str = "Ageing of trade receivables", comments: dict | None = None) -> Path:
        from openpyxl.comments import Comment
        book = Workbook()
        sheet = book.active
        sheet.append([title])
        for row in rows:
            sheet.append(row)
        for cell, text in (comments or {}).items():
            sheet[cell].comment = Comment(text, "test")
        path = Path(self.tmp.name) / "wp.xlsx"
        book.save(path)
        return path

    def test_a_figure_from_another_years_column_is_raised(self) -> None:
        path = self.write([["Particulars", "Current year 2026"], ["Less than 6 months", 98.25], ["6 months - 1 year", 0.0]],
                          comments={"B3": "Source: fs.xlsx › Note 10!C4"})
        faults = check(path, self.data).faults
        self.assertTrue(any("a column headed 2025" in f and 'column "B"' in f for f in faults), faults)

    def test_a_breakdown_that_does_not_add_up_to_its_balance_is_raised(self) -> None:
        path = self.write([["Particulars", "Current year 2026"], ["Not due", 1.0], ["Overdue", 2.0], ["Total", "=SUM(B3:B4)"]])
        self.assertTrue(any("A breakdown must add up to its balance" in f for f in check(path, self.data).faults))

    def test_a_table_that_is_only_a_total_is_raised(self) -> None:
        path = self.write([["Particulars", "Current year 2026"], ["Ageing bands", None], ["Total", 120.5]])
        self.assertTrue(any("Show the lines it is made of" in f for f in check(path, self.data).faults))

    def test_text_in_braces_left_unfilled_is_raised(self) -> None:
        path = self.write([["Particulars", "Current year 2026"], ["Less than 6 months", 100.5], ["6 months - 1 year", 20.0]],
                          title="Ageing (as per {bd.heading.sheet})")
        self.assertTrue(any("left unfilled" in f for f in check(path, self.data).faults))

    def test_a_total_counted_twice_is_raised(self) -> None:
        book = Workbook()
        sheet = book.active
        sheet.append(["Ageing"])
        sheet.append(["Particulars", "Current year 2026"])
        for row in (["Less than 6 months", 100.5], ["6 months - 1 year", 20.0], ["", 120.5], ["Total", "=SUM(B3:B5)"]):
            sheet.append(row)
        path = Path(self.tmp.name) / "wp.xlsx"
        book.save(path)
        self.assertTrue(any("counts a total twice" in f for f in check(path, self.data).faults))


class CheckerTests(ReaderTests):
    def run_check(self, **options):
        path = self.folder / "out.xlsx"
        workpaper(path, **options)
        return check(path, self.data)

    def test_a_correct_workpaper_passes(self) -> None:
        result = self.run_check(previous=98.25)
        self.assertEqual(result.faults, [])
        self.assertGreaterEqual(len(result.confirmed), 6)

    def test_wrong_period_is_caught(self) -> None:
        faults = self.run_check(previous=55.5).faults
        self.assertTrue(any("98.25" in f and "J9" in f for f in faults), faults)

    def test_doubled_ageing_is_caught(self) -> None:
        faults = self.run_check(previous=98.25, ageing_scale=2).faults
        self.assertEqual(sum("adds up to" in f for f in faults), 3, faults)

    def test_total_over_the_wrong_rows_is_caught(self) -> None:
        faults = self.run_check(previous=98.25, total_range="B2:B8").faults
        self.assertTrue(any("Use =SUM(B9:B11)" in f for f in faults), faults)

    def test_missing_buckets_are_caught(self) -> None:
        faults = self.run_check(previous=98.25, buckets=2).faults
        self.assertTrue(any("leaves out: More than 60 Days" in f for f in faults), faults)

    def test_wrong_top_list_is_caught(self) -> None:
        faults = self.run_check(previous=98.25, top=["Alpha Ltd", "Gamma Ltd"]).faults
        self.assertTrue(any("leaves out Beta Ltd" in f for f in faults), faults)

    def test_missing_figure_in_a_formula_is_caught(self) -> None:
        path = self.folder / "out.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.append(["Particulars", "Per FS", "Per listing", "Variance"])
        sheet.append(["Trade receivables", 120.5, None, "=None-120.5"])
        sheet.append(["Cash", 40, None, "=C3-B3"])
        book.save(path)
        faults = check(path, self.data).faults
        self.assertTrue(any('contains "None"' in f for f in faults), faults)
        self.assertTrue(any("C3, which is empty" in f for f in faults), faults)

    def test_program_tie_outs_are_reported(self) -> None:
        path = self.folder / "out.xlsx"
        workpaper(path, previous=98.25)
        report = self.folder / "report.json"
        report.write_text(json.dumps({"checks": [{"label": "Ageing equals listing", "a": 1, "b": 2, "ok": False}]}))
        self.assertTrue(any("Ageing equals listing" in f for f in check(path, self.data, report).faults))


class LayoutCheckTests(ReaderTests):
    def test_placeholders_empty_totals_and_typed_formulas_are_caught(self) -> None:
        path = self.folder / "out.xlsx"
        book = Workbook()
        sheet = book.active
        for line in (["K G Somani & Co LLP"], ["Client Name"], ["Audit Period"], []):
            sheet.append(line)
        sheet.append(["Particulars", "Per FS", "Per listing", "Variance"])
        sheet.append(["Trade receivables", 120.5, 120.5, "=120.5-120.5"])
        sheet.append(["Total"])
        book.save(path)
        faults = check(path, self.data).faults
        self.assertEqual(sum("placeholder" in f for f in faults), 2, faults)
        self.assertTrue(any("formula of typed numbers" in f for f in faults), faults)
        self.assertTrue(any('"Total" row with no figures' in f for f in faults), faults)
        self.assertEqual(self.data.client, "Sample Traders Limited")

    def test_parts_not_asked_for_are_caught(self) -> None:
        path = self.folder / "out.xlsx"
        book = Workbook()
        sheet = book.active
        for line in (["Conclusion"], ["Balances agree."], ["Audit procedures"], ["Assertion", "Risk", "Procedure"]):
            sheet.append(line)
        book.save(path)
        asked = check(path, self.data, request="trend analysis with audit procedures and a conclusion").faults
        self.assertFalse([f for f in asked if "did not ask" in f], asked)
        faults = check(path, self.data, request="trend analysis of trade receivables").faults
        self.assertTrue(any('"Conclusion"' in f for f in faults) and any('"Audit procedures"' in f for f in faults), faults)


class AnalysisNumberTests(unittest.TestCase):
    def test_points_must_use_figures_from_the_working_paper(self) -> None:
        known = [439.73, 763.01, -0.4237, 424_601_865.92, -15.13]
        good = "Trade receivables fell 42.37% to ₹439.73 million from ₹763.01 million; the listing is ₹424.60 million."
        self.assertTrue(all(maker._supported(v, known) for v in maker._numbers(good)))
        self.assertFalse(all(maker._supported(v, known) for v in maker._numbers("Receivables were ₹512.40 million.")))


class AnalysisLabelTests(unittest.TestCase):
    rows = [("(i) Investment", "ASSETS › Non-current assets › Financial assets", [2488.38, 3936.8, 1448.42, 0.5821]),
            ("Total non current liability", "Liabilities › Non-current liabilities", [5278.62, 2390.86, -2887.76, -0.5471]),
            ("(i) Borrowings (Current liabilities)", "Current liabilities", [307.55, 2858.94, 2551.39, 8.2959]),
            ("(i) Current Investment", "ASSETS › Current assets", [679.9, 0.0, -679.9, -1.0])]

    def test_a_figure_named_with_its_own_line_is_kept(self) -> None:
        self.assertTrue(maker._described("Non-current investments rose by ₹ 1,448.42 million (58.21%).", self.rows))
        self.assertTrue(maker._described("Non-current liabilities fell by ₹ 2,887.76 million, while current borrowings "
                                         "rose to ₹ 2,858.94 million.", self.rows))

    def test_a_figure_named_with_another_line_is_dropped(self) -> None:
        self.assertFalse(maker._described("Current investments grew from ₹ 2,488.38 million.", self.rows))
        self.assertFalse(maker._described("Total liabilities fell by ₹ 2,887.76 million.", self.rows))
        self.assertFalse(maker._described("Non-current borrowings rose to ₹ 2,858.94 million.", self.rows))

    def test_a_cause_the_figures_cannot_show_is_dropped(self) -> None:
        self.assertFalse(maker._described("Current investments were written off (₹ 679.90 million).", self.rows))


class MemoryTests(unittest.TestCase):
    """One model of 7B to 9B is used when it fits in free memory, and none at all when it would not. A 14B model is never
    used (the user's rule; before it, one was used on a Mac with more memory)."""

    def choose(self, free: float, installed: dict[str, float], total: float = 32.0) -> tuple[str, str]:
        from unittest import mock
        with mock.patch.object(maker, "_sizes", return_value=installed), mock.patch.object(maker, "_free_gb", return_value=free), \
                mock.patch.object(maker, "_total_gb", return_value=total), \
                mock.patch.object(maker, "_loaded", return_value=[]), \
                mock.patch.object(maker, "_only"), mock.patch.dict("os.environ", {}, clear=False):
            maker.os.environ.pop("GENESIS_MODEL", None)
            return maker.choose_model()

    def test_never_the_large_model_even_when_there_is_room(self) -> None:
        self.assertEqual(self.choose(17.5, {"qwen2.5-coder:14b": 9.0, "qwen2.5-coder:7b": 4.7})[0], "qwen2.5-coder:7b")
        self.assertEqual(self.choose(17.5, {"qwen2.5-coder:14b": 9.0})[0], "")

    def test_the_small_model_when_memory_is_short(self) -> None:
        self.assertEqual(self.choose(12.0, {"qwen2.5-coder:14b": 9.0, "qwen2.5-coder:7b": 4.7})[0], "qwen2.5-coder:7b")

    def test_a_16_gb_mac_never_loads_the_14b_model(self) -> None:
        self.assertEqual(self.choose(15.5, {"qwen2.5-coder:14b": 9.0, "qwen2.5-coder:7b": 4.7}, total=17.2)[0],
                         "qwen2.5-coder:7b")

    def test_no_model_rather_than_freezing_the_mac(self) -> None:
        model, why = self.choose(6.0, {"qwen2.5-coder:7b": 4.7})
        self.assertEqual(model, "")
        self.assertIn("Close some apps", why)


class AnalysisRuleTests(unittest.TestCase):
    rows = [("Borrowings", "Non-current liabilities", [5182.67, 2284.16, -2898.51, -0.5593], -1)]

    def test_a_line_named_before_a_colon_covers_the_figures_after_it(self) -> None:
        self.assertTrue(maker._described("Borrowings (Non-current liabilities): Fell by 2,898.51 (55.93%) from 5,182.67 "
                                         "to 2,284.16.", self.rows))

    def test_the_wrong_direction_is_dropped(self) -> None:
        self.assertFalse(maker._described("Borrowings (Non-current liabilities): Rose by 2,898.51 to 2,284.16.", self.rows))

    def test_a_percentage_in_brackets_is_not_negative(self) -> None:
        self.assertEqual(maker._numbers("fell by 2,898.51 (55.93%)"), [2898.51, 0.5593])


class RoutingTests(unittest.TestCase):
    def wants(self, prompt: str) -> bool:
        from types import SimpleNamespace
        from unittest import mock
        from audit_agent.agent.engagement_assistant import EngagementAssistantService

        service = EngagementAssistantService.__new__(EngagementAssistantService)
        prepared = SimpleNamespace(turn_evidence_ids=["e1"], inventory=[{"id": "e1", "file": "e1.xlsx", "filename": "fs.xlsx"}],
                                   workspace=Path("/tmp"), plan=None, session={})
        with mock.patch.object(maker, "available", return_value=""):
            return service._wants_model_workpaper(prepared, prompt)

    def test_account_workpapers_and_statement_analysis_go_to_the_model(self) -> None:
        for prompt in ("analyse balance sheet and pl and then give me trade receivable workpaper pls",
                       "Prepare the cash and cash equivalents working paper", "give me lead schedule of fixed assets"):
            self.assertTrue(self.wants(prompt), prompt)

    def test_existing_engines_keep_their_work(self) -> None:
        for prompt in ("Reconcile GSTR-1 with GSTR-3B and prepare the Excel workpaper", "Prepare the ROU schedule for the leases",
                       "Total amount by department, and give me an Excel workpaper", "Show the top 3 customers by amount",
                       "Export that result as a PDF and an Excel workpaper", "Create the workpaper", "Now prepare the workpaper",
                       "make a ppt of the balance sheet analysis"):
            self.assertFalse(self.wants(prompt), prompt)


@unittest.skipUnless(maker.sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").exists(), "needs the macOS sandbox")
class SandboxTests(unittest.TestCase):
    def test_program_cannot_reach_the_network_or_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            home = Path.home()
            code = ("import socket, pathlib\n"
                    "try:\n    socket.create_connection(('1.1.1.1', 80), timeout=3); print('NET OPEN')\nexcept OSError: print('net blocked')\n"
                    f"try:\n    open({str(home / 'escape.txt')!r}, 'w'); print('HOME OPEN')\nexcept OSError: print('home blocked')\n"
                    f"try:\n    open({str(home / '.zshrc')!r}).read(); print('READ OPEN')\nexcept OSError: print('read blocked')\n"
                    "open('mine.txt', 'w').write('ok'); print('own folder ok')\n")
            ok, output = maker._sandboxed(code, folder)
            self.assertTrue(ok, output)
            self.assertIn("net blocked", output)
            self.assertIn("home blocked", output)
            self.assertIn("read blocked", output)
            self.assertIn("own folder ok", output)


if __name__ == "__main__":
    unittest.main()
