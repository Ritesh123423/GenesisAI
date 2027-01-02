"""A formula total counts only when it is the total; money lent never passes as cash; what is wrong is never called Completed. No model is asked."""

import io
import sys
import unittest
from pathlib import Path
from unittest import mock

import pytest
import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill

sys.path[:0] = [str(Path(__file__).parent)]
from test_checker import saved  # noqa: E402
from test_checks_and_status import book  # noqa: E402
from test_planner import InTheChat, Scripted, ask, column, files, plan, sheet  # noqa: E402
from test_xlsb import WORDS  # noqa: E402
from xlsb_file import BANKS, bank_accounts, xlsb  # noqa: E402

from audit_agent.agent import completion  # noqa: E402
from audit_agent.genesis import amend, cash_class, checker, followup  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.workpapers import corrections  # noqa: E402

LOANS = [["Lender", "Opening", "Drawn", "Repaid", "Closing"], ["North Bank", 120000.5, 40000, 10000, "=B2+C2-D2"], ["South Bank", 90000, 0, 30000, "=B3+C3-D3"]]


class FormulaTotals(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = checker.Sources(Evidence(files(other=book(Log=[["Name", "Sum"], ["x", 777.77]])), quick=True))

    def wrong(self, *rows):
        return checker.against_files(saved(rows), self.sources).wrong

    def test_a_sum_that_stops_too_early_is_wrong(self):
        rows = [["Party", "Paid"], ["A", 1000.5], ["B", 2000], ["C", 3000], ["D", 4000], ["E", 5000]]
        for formula in ("=SUM(B2:B4)", "=SUM(B3:B6)", "=B2+B3+B4+B5", "=SUM(B2:B6)+B4", "=MAX(B2:B6)", "=SUM(B2:B6)*2"):
            self.assertEqual(self.wrong(*rows, ["Total", formula]), ["Paid: the formula total in Paper!B7 does not equal the lines above it"], formula)

    def test_the_whole_sum_ties_however_it_is_written(self):
        rows = [["Party", "Paid"], ["A", 1000.5], ["B", 2000], ["C", 3000], ["D", 4000], ["E", 5000]]
        for formula in ("=SUM(B2:B6)", "=B2+B3+B4+B5+B6", "=SUM(B2:B4,B5:B6)", "=ROUND(SUM(B2:B6),2)", "=SUM(B1:B6)"):
            self.assertEqual(self.wrong(*rows, ["Total", formula]), [], formula)

    def test_sub_totals_are_taken_in_once(self):
        rows = [["Party", "Paid"], ["A", 1000.5], ["B", 2000], ["Sub-total", "=SUM(B2:B3)"], ["C", 3000], ["D", 4000], ["Sub-total", "=SUM(B5:B6)"]]
        self.assertEqual(self.wrong(*rows, ["Grand total", "=B4+B7"]), [])
        self.assertEqual(self.wrong(*rows, ["Grand total", "=B4"]), ["Grand total, Paid: the formula total in Paper!B8 does not equal the lines above it"])
        self.assertEqual(len(self.wrong(*rows, ["Grand total", "=SUM(B2:B7)"])), 1, "every line would count twice")

    def test_closing_is_opening_and_drawn_less_repaid(self):
        total = ["Total", "=SUM(B2:B3)", "=SUM(C2:C3)", "=SUM(D2:D3)"]
        self.assertEqual(self.wrong(*LOANS, [*total, "=B4+C4-D4"]), [])
        self.assertEqual(self.wrong(*LOANS, [*total, "=SUM(E2:E3)"]), [])
        self.assertEqual(self.wrong(*LOANS, [*total, "=B4+C4"]), ["Closing: the formula total in Paper!E4 does not equal the lines above it"])
        self.assertEqual(self.wrong(["Movement", "Amount"], ["Opening", 210000.5], ["Drawn", 40000], ["Repaid", 40000.25], ["Total at the end", "=B2+B3-B4"]), [], "down a column")

    def test_a_share_of_the_total_follows_the_rule_of_its_lines(self):
        rows = [["Party", "Paid", "Budget", "Part of budget"], ["A", 1000, 4000, "=B2/C2*1000"], ["B", 3000, 4000, "=B3/C3*1000"], ["Total", "=SUM(B2:B3)", "=SUM(C2:C3)"]]
        self.assertEqual(self.wrong(*rows[:3], [*rows[3], "=B4/C4*1000"]), [])
        self.assertEqual(len(self.wrong(*rows[:3], [*rows[3], "=B4/C4*999"])), 1)

    def test_a_formula_that_cannot_be_worked_out_is_not_confirmed(self):
        self.assertIn("could not be worked out here", self.wrong(["Party", "Paid"], ["A", 500.5], ["Total", "=SUMPRODUCT(B2:B2,B2:B2)"])[0])

    def test_a_formula_total_that_stands_in_the_files_is_right(self):
        self.assertEqual(self.wrong(["Party", "Paid"], ["A", 500.5], ["B", 100], ["Total", "=777.77+0*B2"]), [])


class MoneyLentIsNoCash(unittest.TestCase):
    def test_what_speaks_against_cash(self):
        for name in ("Cash credit", "CC A/c 4471", "Bank OD", "O/D account", "Overdraft - Mumbai", "Term loan", "कैश क्रेडिट", "OCC 12", "Working capital demand loan"):
            self.assertIn("is a", cash_class.why_not([name], [100.0]), name)
        for name in ("Current account", "Savings", "Accord Bank", "Cash in hand", "Fixed deposit (2 months)", "ICICI Bank, Todi Road"):
            self.assertEqual(cash_class.why_not([name], [100.0, None, float("nan")]), "", name)
        self.assertEqual(cash_class.why_not(["Current"], [12.0, -845000]), "has a negative balance (-845,000.00)")

    def test_which_figures_are_balances(self):
        for heading, is_one in (("Balance as per Books", True), ("Balance per bank statement", True), ("Closing balance", True), ("Difference (per books less per statement)", False), ("OD limit outstanding", False), ("Rate", False)):
            self.assertEqual(cash_class.is_balance(heading), is_one, heading)

    def test_any_finished_workbook_is_looked_at(self):
        rows = [["Bank", "Nature", "Balance per books", "Class"], ["Alpha 11", "Current", 500, "Cash and cash equivalents"], ["Beta 12", "Cash credit", 700, "Cash & cash equivalents"], ["Gamma 13", "Current", -300, "Cash and cash equivalents"],
                ["Delta 14", "Overdraft", -900, "Borrowings"]]
        wrong = checker.against_files(saved(rows), checker.Sources(Evidence(files(c=book(S=[["A", "B"], ["x", 1]])), quick=True))).wrong
        self.assertEqual([w.split(" stands under")[0] for w in wrong], ["Beta 12", "Gamma 13"])
        notes = [["Particulars", "Note", "Amount"], ["Cash and cash equivalents", "12", -300], ["Overdraft", "18", -900]]
        self.assertEqual(cash_class.in_workbook(load_workbook(saved(notes)), checker.Evaluator(load_workbook(saved(notes))), checker._OWN), [], "a line of a balance sheet is no account")


class NeverCompleted(unittest.TestCase):
    def settled(self, work, **more):
        return completion.settle({"status": "COMPLETED", "content": "Here it is.", **more}, work, files=True)

    def test_what_is_wrong_or_missing_makes_it_partial(self):
        for work in (completion.Work("hello", exempt=True, faults=["Paid: the formula total in P!B7 does not equal the lines above it"]), completion.Work("make a summary", vouched="the program", whole=True, faults=["the pie chart"]),
                     completion.Work("add a column for the remarks", vouched="x", faults=["the column"])):
            done = self.settled(work)
            self.assertEqual(done["status"], "PARTIAL")
            self.assertTrue(done["content"].startswith("**Not finished. Still missing:**"), done["content"])
        self.assertEqual(completion.settle({"status": "COMPLETED_WITH_WARNINGS", "content": "x"}, completion.Work("x", vouched="y", faults=["z"]))["status"], "PARTIAL")
        self.assertEqual(self.settled(completion.Work("hello", exempt=True))["status"], "COMPLETED")


class ReadingTheAnswer(unittest.TestCase):
    def test_a_number_in_a_heading_is_no_figure(self):
        known = corrections.Known(["Paper"], {"class", "bank"}, [], corrections.numbered_names(["Ind AS 7 class", "Note 12", "Paid in 2025-26", "Total 4,500"]))
        self.assertEqual(corrections.read("its Ind AS 7 class should be Borrowings", known) and [w for w in corrections.read("its Ind AS 7 class should be Borrowings", known) if isinstance(w, corrections.Figure)], [])
        self.assertEqual(corrections.read("row 12 of Paper should be 450", known)[0].row, 12)
        self.assertNotIn(("total", "4"), known.numbered)

    def test_one_row_goes_to_another_class(self):
        wb = load_workbook(saved([["Party", "City", "Group", "Paid"], ["Alpha Mills", "Pune", "Trade", 10], ["Beta Stores of India", "Pune", "Others", 20], ["Gamma Mills", "Surat", "Trade", 30], ["Total", None, None, 60]]))
        for c in wb.active[1]:
            c.fill, c.font = PatternFill("solid", fgColor="1F3864"), Font(bold=True, color="FFFFFF")
        for message, clue in (("move Beta Stores to Trade", "beta"), ("Beta ko Trade me daalo, should be there", "beta")):
            wish = followup._to_class(message, "move Beta to Trade", wb)
            self.assertEqual((wish.text, wish.heading, clue in wish.clues), ("Trade", "Group", True), message)
        for message in ("move Pune to Trade", "Alpha Mills should be Trade", "add a total for Trade", "move Beta Stores to Exports"):
            self.assertIsNone(followup._to_class(message, message, wb), message)


class InTheReply(InTheChat):
    COLUMNS = (column("Bank and account", rule="Bank Name and Account No"), column("Balance per books", "copy", "Balance as per Books"), column("Balance per bank statement", "copy", "Balance as per Bank Statement"),
               column("Balance per confirmation", "leave blank"), column("Difference", rule="Balance per books - Balance per bank statement"),
               column("Ind AS 7 class", rule="'Other bank balances' if Account Type is 'Fixed deposit (6 months)', otherwise 'Cash and cash equivalents'"), column("Remarks", "leave blank"))
    LOOK = [{"words": "make the header color green", "part": "header", "do": "fill", "value": "green", "at": ""}]
    # what the model has done in earnest: it forgot that a cash credit is money lent
    RULE = {"lines": [{"when": [{"what": "Account Type", "is": "is one of", "value": ["Fixed deposit (6 months)"]}], "then": "Other bank balances"}], "otherwise": "Cash and cash equivalents"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids["banks.xlsb"] = cls.upload("banks.xlsb", bank_accounts())
        plain = [r[:3] + ["Current" if r[3] == "Cash credit" else r[3]] + r[4:] if len(r) > 7 else r for r in BANKS]
        cls.ids["plain.xlsb"] = cls.upload("plain.xlsb", xlsb(Control_chart=plain))
        cls.ids["undated.xlsb"] = cls.upload("undated.xlsb", xlsb(Control_chart=[r[:8] for r in BANKS]))

    def classes(self, final):
        ws = load_workbook(io.BytesIO(self.raw("GET", final["artifacts"][0]["download_url"])[2]), data_only=True)["Cash and bank"]
        head = next(c for row in ws.iter_rows() for c in row if c.value == "Bank and account")
        at = next(c.column for c in ws[head.row] if c.value == "Ind AS 7 class")
        under = " ".join(str(c.value) for row in ws.iter_rows(min_row=head.row + 5) for c in row if c.value)
        return [ws.cell(head.row + n, at).value for n in range(1, 5)], under

    @pytest.mark.needs("sandbox")
    def test_a_cash_credit_goes_under_borrowings_and_the_user_is_asked(self):
        for name, why, where, asks in (("banks.xlsb", "is a cash credit account with a negative balance (-845,000.00)", "Borrowings", ("repayable on demand", "Is that so here?")),
                                       ("plain.xlsb", "has a negative balance (-845,000.00)", "Other financial liabilities - book overdraft", ("(Schedule III)", "Has the bank lent this money?"))):
            final, _ = self.say(WORDS, plan(wants="Cash and bank balances", asks=[ask(WORDS[:97]), ask("add a column for balance confirmation"), ask("make the header color green")], sheets=[sheet("Cash and bank", self.COLUMNS)], looks=self.LOOK),
                                *[self.RULE] * 4, names=(name,))
            found, under = self.classes(final)
            self.assertEqual(found, ["Cash and cash equivalents", where, "Cash and cash equivalents", "Bank balances other than cash and cash equivalents"], final["content"])
            for text in (final["content"], under):
                self.assertIn(why, text)
                self.assertIn(asks[0], text)
            self.assertEqual(final["content"].count(asks[1]), 1, final["content"])

    @pytest.mark.needs("sandbox")
    def test_a_deposit_without_its_maturity_date_is_asked_about(self):
        final, _ = self.say(WORDS, plan(wants="Cash and bank balances", asks=[ask(WORDS[:97]), ask("add a column for balance confirmation"), ask("make the header color green")], sheets=[sheet("Cash and bank", self.COLUMNS)], looks=self.LOOK),
                            *[self.RULE] * 4, names=("undated.xlsb",))
        self.assertEqual((self.classes(final)[0], final["status"]), (["Cash and cash equivalents", "Borrowings", "Cash and cash equivalents", None], "PARTIAL"), final["content"])
        self.assertIn("When does it fall due?", final["content"])

    @pytest.mark.needs("sandbox")
    def test_the_answer_moves_the_account_and_is_not_undone(self):
        """A plain yes and a yes with its reason need no model; a whole sentence is read by it."""
        made = plan(wants="Cash and bank balances", asks=[ask(WORDS[:97]), ask("add a column for balance confirmation"), ask("make the header color green")], sheets=[sheet("Cash and bank", self.COLUMNS)], looks=self.LOOK)
        spoken = "HDFC cash credit is repayable on demand and part of our cash management, so its Ind AS 7 class should be Cash and cash equivalents"
        read = {"about": "this workbook", "wishes": [{"words": spoken, "means": "change the Ind AS 7 class of HDFC Bank to Cash and cash equivalents", "kind": "name", "old": "Borrowings", "new": "Cash and cash equivalents"}]}
        for answer, model, want in (("yes", (), "Cash and cash equivalents"), ("haan, ye on demand hai", (), "Cash and cash equivalents"), (spoken, (read,), "Cash and cash equivalents"), ("no", (), "")):
            first, _ = self.say(WORDS, made, *[self.RULE] * 4, names=("banks.xlsb",))
            reader = Scripted(*model)
            with mock.patch.object(followup, "Gateway", lambda: reader), mock.patch.object(amend, "Gateway", lambda: reader):
                final, _ = self.say(answer, names=(), session=first["session_id"])
            self.assertEqual(final.get("status"), "COMPLETED", (answer, final))
            if want:
                self.assertEqual(self.classes(final)[0][1], want, final["content"])
            else:
                self.assertIn("left as it is", final["content"])


for _name in [n for n in dir(InTheChat) if n.startswith("test_")]:      # the planner's own tests run in test_planner.py
    setattr(InTheReply, _name, None)
del InTheChat, _name

if __name__ == "__main__":
    unittest.main()
