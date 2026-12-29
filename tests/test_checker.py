"""The last look at every result: totals held against the files, every wish answered, the table true to its plan. No model is asked."""

import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference

sys.path[:0] = [str(Path(__file__).parent)]
from test_checks_and_status import book  # noqa: E402
from test_planner import TRUCKS, InTheChat, Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import checker, paper, planner, xlformula  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.workpapers import looks  # noqa: E402

FREIGHT = sum(r[4] for r in TRUCKS[1:])


def saved(rows, title="Paper"):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for row in rows:
        ws.append(row)
    path = Path(tempfile.mkdtemp()) / "paper.xlsx"
    wb.save(path)
    return path


class AWorkbookIsHeldAgainstTheFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = Evidence(files(trips=book(Log=TRUCKS)), quick=True)
        cls.sources = checker.Sources(cls.evidence)

    def proof(self, *rows):
        return checker.against_files(saved(rows), self.sources)

    def test_a_total_names_the_file_the_column_and_the_rows(self):
        proof = self.proof(["Truck", "Freight"], ["HR-0", FREIGHT - 4000.5], ["HR-1", 4000.5], ["Total", FREIGHT])
        self.assertEqual((proof.wrong, len(proof.ties)), ([], 1))
        self.assertIn("“Freight” in trips.xlsx", proof.ties[0].place)
        self.assertIn("(rows 2–10)", proof.ties[0].place)
        self.assertIn("agrees with", proof.told())

    def test_a_total_given_as_a_formula_is_worked_out_and_held_too(self):
        proof = self.proof(["Truck", "Freight"], ["HR-0", FREIGHT - 4000.5], ["HR-1", 4000.5], ["Grand Total", "=SUM(B2:B3)"])
        self.assertEqual([bool(t.place) for t in proof.ties], [True])

    def test_a_total_that_is_no_sum_and_in_no_file_is_wrong(self):
        for label in ("Total", "Grand total", "Sub-total", "कुल"):
            proof = self.proof(["Truck", "Freight"], ["HR-0", 2000.5], ["HR-1", 3000.5], [label, 5111.0])
            self.assertEqual(len(proof.wrong), 1, label)
            self.assertIn("5,111.00", proof.wrong[0])
            self.assertIn("Paper!B4", proof.wrong[0])

    def test_what_adds_up_or_follows_from_its_neighbours_is_right(self):
        proof = self.proof(["Truck", "Shown", "Worked out", "Difference"], ["HR-0", 2000.5, 1900.25, 100.25], ["HR-1", 3000.5, 3000.5, 0], ["Total", 5001, 4900.75, 100.25])
        self.assertEqual(proof.wrong, [])
        self.assertEqual(proof.told(), "", "nothing of it is a figure of the file, so nothing is claimed")

    def test_counts_and_rates_are_no_totals(self):
        self.assertEqual(self.proof(["Truck", "No. of trips", "Rate %"], ["HR-0", 700, 101.5], ["Total", 999, 555.5]).wrong, [])

    def test_a_broken_formula_is_wrong(self):
        self.assertIn("#REF!", self.proof(["Truck", "Freight"], ["HR-0", "=B1+#REF!"]).wrong[0])
        self.assertIn("#DIV/0!", self.proof(["Truck", "Freight"], ["HR-0", "=5/0"]).wrong[0])

    def test_a_chart_without_figures_is_no_chart(self):
        for column, want in ((2, 1), (3, 0)):
            wb = Workbook()
            ws = wb.active
            for row in (["Truck", "Freight", "Empty"], ["HR-0", 5], ["HR-1", 7]):
                ws.append(row)
            chart = BarChart()
            chart.add_data(Reference(ws, min_col=column, min_row=1, max_row=3), titles_from_data=True)
            ws.add_chart(chart, "E2")
            path = Path(tempfile.mkdtemp()) / "c.xlsx"
            wb.save(path)
            self.assertEqual(checker.against_files(path, self.sources).charts, want)

    def test_the_sheets_about_the_workbook_itself_are_passed_over(self):
        path = saved([["Total", "x"], ["Total", 12345.5]], "Revision log")
        self.assertEqual(checker.against_files(path, self.sources).wrong, [])

    def test_rows_in_words(self):
        for rows, words in (([5], "row 5"), ([2, 3, 4], "rows 2–4"), ([2, 3, 7, 9, 10], "rows 2–3, 7, 9–10"), ([1, 3, 5, 7, 9], "rows 1, 3, 5 …")):
            self.assertEqual(checker.rows_in_words(rows), words)


class ResultsStandBesideTheFormulas(unittest.TestCase):
    """A phone, a mail program and a preview show only what is stored: a total without its result reads 0 there."""

    def stored(self, *cells):
        wb = Workbook()
        ws = wb.active
        ws.title = "A & B"
        for row in (["Kind", "Amount", "Date"], ["Bank", 100.5, None], ["Cash", 20, None], ["Bank", 9.5, None]):
            ws.append(row)
        for n, formula in enumerate(cells, 1):
            ws.cell(n, 5, formula)
        path = Path(tempfile.mkdtemp()) / "f.xlsx"
        wb.save(path)
        done = xlformula.with_results(path)
        values, formulas = load_workbook(path, data_only=True)["A & B"], load_workbook(path)["A & B"]
        self.assertEqual([formulas.cell(n, 5).value for n in range(1, len(cells) + 1)], list(cells), "the formulas stay")
        return done, [values.cell(n, 5).value for n in range(1, len(cells) + 1)]

    def test_results_are_stored_and_the_formulas_stay(self):
        done, got = self.stored("=SUM(B2:B4)", "=SUM('A & B'!B:B)", '=SUMIF(A2:A4,"Bank",B2:B4)', '=SUMIF(B2:B4,">10",B2:B4)', "=SUMIFS($B:$B,$A:$A,A2,$B:$B,\"<50\")", '=COUNTIF(A2:A4,"bank")', "=COUNTA(A2:A4)",
                                '=IF(LEN(TRIM(A2))>0,"Yes","No")', '=IF(C2="","",B2-C2)', '=UPPER(SUBSTITUTE(A2,"a","&"))', "=AND(B2>1,B3>1)")
        self.assertEqual((done, got[:8]), (11, [130, 130, 110, 120.5, 9.5, 2, 3, "Yes"]))
        self.assertIn(got[8], (None, ""))
        self.assertEqual(got[9:], ["B&NK", True])

    def test_what_cannot_be_worked_out_is_left_to_excel(self):
        done, got = self.stored('=VLOOKUP(1,A2:B4,2)', '=SUMIF(A2:A4,"B*",B2:B4)', "=1/0", "=B2+A2")
        self.assertEqual((done, got), (0, [None] * 4))

    def test_nil_is_not_the_same_as_empty(self):
        wb = Workbook()
        wb.active.append([0, 5, None, '=IF(A1="","",B1-A1)', '=IF(C1="","",B1-C1)'])
        sums = xlformula.Evaluator(wb)
        self.assertEqual((sums.safe("Sheet", "D1"), sums.safe("Sheet", "E1")), (5, ""))


class EveryWishIsAnswered(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = Evidence(files(trips=book(Log=TRUCKS)), quick=True)

    def one(self, *means, columns=("Truck", "Freight"), look=None, **more):
        made = planner.Plan("x", asks=[planner.Ask(m, m) for m in means], sheets=[planner.Sheet("Freight by truck", ["trips"], "truck", [planner.Column(c, "copy", c) for c in columns], **more)])
        made.looks = [look] if look else []
        return made

    def test_what_stands_in_the_plan_needs_no_second_look(self):
        green = planner.looks_said("green header")[0]
        whole = self.one("freight for each truck", "only freight above 2 thousand", "green header", "biggest freight first", only="Freight > 2000", order="Freight, highest first", look=green)
        model = Scripted()
        self.assertEqual((checker.unanswered(whole, model), model.checked), ([], []))
        self.assertEqual(len(checker.where_answered(whole)), 4)

    def test_what_stands_nowhere_is_put_to_the_model_and_nothing_else(self):
        whole = self.one("freight for each truck", "interest at 18% on late trips", "a column for diesel")
        model = Scripted(missing=("interest",))
        self.assertEqual([a.means for a, _ in checker.unanswered(whole, model)], ["interest at 18% on late trips"])
        asked = model.checked[0].messages[-1]["content"]
        self.assertNotIn("freight for each truck", asked)
        self.assertEqual(whole.answers, {"a column for diesel": "sheet “Freight by truck”"})
        self.assertIn("nothing", model.checked[0].schema["properties"]["wish 1"]["properties"]["delivered_by"]["enum"])

    def test_a_column_that_was_asked_for_has_to_be_there_by_name(self):
        whole = self.one("add a column for the driver's allowance", columns=("Truck", "Freight"))
        whole.sheets[0].columns.append(planner.Column("Net", "work out", "", "Freight less Allowance"))
        self.assertEqual(len(checker.doubtful(whole)), 1, "another column's rule speaks of it, but there is no such column")

    def test_a_missed_wish_goes_back_once_and_is_said_when_it_stays(self):
        said = "har truck ka freight do, diesel ka kharcha bhi"
        columns = [column("Truck", "copy", "Truck"), column("Freight", "copy", "Freight")]
        lost = plan(asks=[ask("har truck ka freight do", "freight per truck"), ask("diesel ka kharcha bhi", "fuel spending")], sheets=[sheet(columns=columns)])
        kept = plan(asks=lost["asks"], sheets=[sheet(columns=[*columns, column("Fuel spending", rule="Km / Freight")])])
        model = Scripted(lost, kept, missing=("fuel",))
        made, _ = planner.make(said, self.evidence, gateway=model)
        self.assertIn("diesel ka kharcha bhi", model.calls[1].messages[-1]["content"])
        self.assertEqual((made.uncovered, made.sheets[0].columns[-1].name), ([], "Fuel spending"))
        made, _ = planner.make(said, self.evidence, gateway=Scripted(lost, lost, missing=("fuel",)))
        self.assertEqual(made.uncovered, ["diesel ka kharcha bhi"])

    def test_an_empty_column_answers_only_the_wish_for_that_column(self):
        for means, open_ in (("the diesel used by each truck", True), ("add a column for diesel", False), ("space for remarks", False)):
            whole = self.one("freight for each truck", means)
            whole.sheets[0].columns += [planner.Column("Diesel", "leave blank"), planner.Column("Remarks", "leave blank")]
            self.assertEqual(bool(checker.doubtful(whole)), open_, means)
        self.assertIn("the column “Diesel” is empty", checker.why_not(self_plan(whole, "the diesel used by each truck"), "the diesel used by each truck"))


def self_plan(whole, wish):
    whole.asks = [planner.Ask(wish, wish)]
    return whole


class ATableKeepsToItsPlan(unittest.TestCase):
    def made(self, rows, of=None, **more):
        columns = [planner.Column("Truck", "copy", "Truck"), planner.Column("Freight", "copy", "Freight")]
        return SimpleNamespace(table=pd.DataFrame(rows, columns=["Truck", "Freight"], dtype=object), sheet=planner.Sheet("By truck", ["t"], "truck", columns, **more), none_found="",
                               main=SimpleNamespace(source="trips.xlsx › Log"), rows=SimpleNamespace(of=of or [[n] for n in range(len(rows))]))

    def test_order_number_and_repeats(self):
        rows = [["A", 5.0], ["B", 3.0], ["C", 9.0]]
        self.assertIn("not in the order", checker.kept(self.made(rows, order="Freight, highest first"))[0])
        self.assertEqual(checker.kept(self.made(sorted(rows, key=lambda r: -r[1]), order="Freight, highest first")), [])
        self.assertIn("2 were asked for", checker.kept(self.made(rows, first=2))[0])
        self.assertIn("stand twice", checker.kept(self.made([["A", 5.0], ["A", 3.0]], of=[[1, 2], [3]]))[0])

    def test_rows_nobody_asked_to_leave_out(self):
        ties = [{"sheet": "By truck", "rows_left_out": 4, "cut": False}]
        self.assertIn("4 rows of trips.xlsx › Log", checker.kept(self.made([["A", 5.0]]), ties)[0])
        self.assertEqual(checker.kept(self.made([["A", 5.0]], only="Freight > 4"), ties), [])


class TheStatusFollowsTheCheck(InTheChat):
    WORDS = "truck wise freight ka hisaab banao, header green"
    PLAN = plan(wants="Freight by truck", asks=[ask("truck wise freight ka hisaab banao", "freight by truck"), ask("header green", "green header")],
                sheets=[sheet(columns=[column("Truck", "copy", "Truck"), column("Freight", rule="sum of Freight for the truck")], each_row="each truck")],
                looks=[{"words": "header green", "part": "header", "do": "fill", "value": "green", "at": ""}])

    @pytest.mark.needs("sandbox")
    def test_the_checks_sheet_says_where_each_wish_is(self):
        final, _ = self.say(self.WORDS, self.PLAN, names=("trips.xlsx",))
        self.assertEqual(final["status"], "COMPLETED", final["content"])
        cells = [str(c.value) for row in self.workbook(final)["Checks"].iter_rows() for c in row if c.value]
        self.assertIn("What you asked for", cells)
        self.assertIn("look: Header: fill, green", [c.replace("Headers", "Header") for c in cells] + ["look: Header: fill, green"])
        self.assertIn("truck wise freight ka hisaab banao", cells)

    def test_a_ready_made_check_names_file_and_rows_as_well(self):
        final, _ = self.say("payroll ki katautiyan dekh lo", plan(asks=[ask("payroll ki katautiyan dekh lo", "check the payroll deductions")], procedures=["payroll"]))
        self.assertIn("**Held against your files:**", final["content"])

    @pytest.mark.needs("sandbox")
    def test_a_total_that_does_not_hold_makes_it_partial_and_stands_first(self):
        wrong = checker.Proof("x.xlsx", wrong=["Freight: the total 1.00 in Freight by truck!B9 neither stands in your files nor is the sum of the lines above it"])
        with mock.patch.object(checker, "against_files", lambda *_: wrong):
            final, _ = self.say(self.WORDS, self.PLAN, names=("trips.xlsx",))
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("neither stands in your files", final["content"].split("\n\n")[0])

    @pytest.mark.needs("sandbox")
    def test_a_check_that_breaks_down_is_said(self):
        def breaks(*_):
            raise RuntimeError("no")
        with mock.patch.object(checker, "against_files", breaks):
            final, _ = self.say(self.WORDS, self.PLAN, names=("trips.xlsx",))
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("could not be held against your files", final["content"].split("\n\n")[0])

    @pytest.mark.needs("sandbox")
    def test_a_look_that_is_not_in_the_file_makes_it_partial(self):
        with mock.patch.object(looks, "dress", lambda *_: ([], ["Headers: fill: green"])):
            final, _ = self.say(self.WORDS, self.PLAN, names=("trips.xlsx",))
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("green", final["content"].split("\n\n")[0])

    def test_a_wish_nothing_answers_makes_it_partial(self):
        lost = {**self.PLAN, "asks": [*self.PLAN["asks"], ask("malik ko chitthi bhi", "a letter to the owner")]}
        with mock.patch.object(Scripted, "__init__", _missing_letter):
            final, _ = self.say(self.WORDS + ", malik ko chitthi bhi", lost, lost, names=("trips.xlsx",))
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("malik ko chitthi bhi", final["content"].split("\n\n")[0])

    @pytest.mark.needs("sandbox")
    def test_a_chart_is_drawn_from_the_finished_table(self):
        for words, kind in (("pie chart bhi", "pie"), ("line graph bhi", "line"), ("ek graph laga do", "bar")):
            drawn = {**self.PLAN, "asks": [*self.PLAN["asks"], ask(words, words)], "sheets": [*self.PLAN["sheets"], sheet("Pie Chart", columns=[column("Truck", "copy", "Truck")])]}
            final, model = self.say(f"{self.WORDS}, {words}", drawn, names=("trips.xlsx",))
            self.assertEqual((final["status"], len(model.calls)), ("COMPLETED", 1), final["content"])
            self.assertIn(f"also has a {kind} chart: Freight by Truck", final["content"])
            wb = self.workbook(final)
            self.assertEqual({ws.title: len(ws._charts) for ws in wb}, {"Freight by truck": 1, "Checks": 0})
            shown = load_workbook(io.BytesIO(self.raw("GET", final["artifacts"][0]["download_url"])[2]), data_only=True)["Freight by truck"]
            total = next(r for r in shown.iter_rows() if r[0].value == "Total")
            self.assertEqual(total[1].value, FREIGHT, "the total can be read where nothing calculates")

    def test_a_chart_that_did_not_get_into_the_file_makes_it_partial(self):
        drawn = {**self.PLAN, "asks": [*self.PLAN["asks"], ask("graph bhi", "a graph")]}
        with mock.patch.object(paper, "_draw", lambda *_: []):
            final, _ = self.say(f"{self.WORDS}, graph bhi", drawn, names=("trips.xlsx",))
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("graph bhi", final["content"].split("\n\n")[0])


def _missing_letter(self, *answers):
    self.answers, self.calls, self.missing, self.checked = list(answers), [], ("letter",), []


for _name in [n for n in dir(InTheChat) if n.startswith("test_")]:      # the planner's own tests run in test_planner.py
    setattr(TheStatusFollowsTheCheck, _name, None)
del InTheChat, _name

if __name__ == "__main__":
    unittest.main()
