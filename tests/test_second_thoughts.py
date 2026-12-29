"""The second look at a plan before it is carried out (is the condition met by any row, is every listed column there, is the series of
months whole …), and the plain rules that need no model: dates, absolute values, empty cells, two tables side by side. Data and words
are made up here; no model is asked."""

import sys
import unittest
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

sys.path[:0] = [str(Path(__file__).parent)]
from test_checks_and_status import book  # noqa: E402
from test_planner import Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import checker, paper, planner, rules, runner  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.genesis.planner import Column, Plan, Sheet  # noqa: E402

END = datetime(2026, 3, 31)
# Permit, Vehicle, Depot, Class, Fee, valid from and to, the day of inspection, the last day for it, the inspector
PERMITS = [["Permit", "Vehicle", "Depot", "Class", "Fee", "Valid From", "Valid To", "Inspected On", "Inspect By", "Inspector"],
           *[[f"P{n}", f"V-{n % 5}", ("Rohtak", "Karnal")[n % 2], ("Goods", "Passenger", "Tanker")[n % 3], 3650.0 + 365 * n, datetime(2025, 4 + n % 9, 1), datetime(2026, 1 + n % 9, 28),
              None if n in (3, 8) else datetime(2025, 6, 1 + 2 * n), datetime(2025, 6, 11), None if n in (2, 5, 9) else f"Officer {n % 2}"] for n in range(12)]]
YARDS = {"Rohtak": [["Slip", "Hirer", "Tonnes", "Charge"], *[[f"R{n}", f"Hirer {n % 3}", 10 + n, 700.0 + 13 * n] for n in range(6)]],
         "Karnal": [["Slip", "Hirer", "Tonnes", "Charge"], *[[f"K{n}", f"Hirer {n % 3}", 20 + n, 900.0 + 17 * n] for n in range(5)]]}
PARTS = [["Part No", "Name", "Per Books", "Cost"], ["A1", "Belt", 12, 50.0], ["A2", "Hose", 7, 80.0], ["A3", "Bulb", 40, 9.5]]
SEEN = [["Part No", "On Shelf"], ["A1", 11], ["A3", 42], ["A2", 7]]


class OnPermits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.permits = Evidence(files(permits=book(Register=PERMITS)), quick=True)
        cls.yards = Evidence(files(yards=book(**YARDS)), quick=True)
        cls.parties = Evidence(files(slips=book(Slips=[["Slip", "Customer", "Amount"], *[[f"S{n}", f"Party {n % 4}", 500.0 + n % 6] for n in range(9)]])), quick=True)
        cls.stores = Evidence(files(stock=book(Stock=[["Item", "Store", "Pieces", "Rate"], ["A", "One", 3, 10.0], ["B", "One", 5, 2.5], ["C", "Two", 4, 7.0]]), seen=book(Seen=[["Item", "Found"], ["A", 3], ["B", 4], ["C", 4]])), quick=True)
        cls.two_years = Evidence(files(tb=book(TB=[["Ledger", "Group", "31-03-2026", "31-03-2025"], ["Stock", "Assets", 500, 450], ["Loan", "Liabilities", -900, -950], ["Rent", "Expenses", 40, 35], ["Capital", "Equity", -700, -700], ["Cash", "Assets", 1060, 1165]])), quick=True)
        cls.parts = Evidence(files(books=book(Books=PARTS), shelf=book(Shelf=SEEN)), quick=True)

    def back(self, request, columns, of=None, asks=None, **more):
        """What is told to the model about a plan."""
        of = of or self.permits
        _, shown = planner.outline(of, request)
        made = Plan(request, asks=[planner.Ask(a["words"], a["means"]) for a in asks or [ask(request)]], sheets=[Sheet("Table", tables=[shown[0].name], columns=columns, **more)])
        return list(planner.second_thoughts(made, request, shown, pd.Timestamp(END)))

    def made(self, of, columns, tables=1, **more):
        frames = list(of.frames.values())[:tables]
        one = Sheet("Table", tables=[f.name for f in frames], columns=columns, **more)
        model = Scripted()
        made = runner.make_sheet(Plan("a table please", sheets=[one]), one, frames, of.files, pd.Timestamp(END), gateway=model, engagement_id="t")
        self.assertEqual((model.calls, made.faults), ([], []))
        return made.table


def copies(*names):
    return [Column(n, "copy", n) for n in names]


class APlanThatCannotBeRightGoesBack(OnPermits):
    def test_a_condition_no_row_meets_where_something_is_missing(self):
        for request in ("permits nobody inspected", "jin permits ka inspection nahi hua", "जिन परमिट की जाँच नहीं हुई उनकी सूची", "which permits are still uninspected"):
            told = self.back(request, copies("Permit", "Fee"), only="Fee = 0")
            self.assertTrue(told and "Inspected On (2 rows)" in told[0] and "Inspector (3 rows)" in told[0], (request, told))
        self.assertEqual(self.back("permits nobody inspected", copies("Permit", "Fee"), only="Inspected On is blank"), [])

    def test_some_of_the_rows_were_wanted_and_all_are_listed(self):
        for request in ("list the ones where the fee is over 5000", "kaunse permits late inspect hue", "which permits were inspected after the last date", "किन परमिट में देर हुई"):
            told = self.back(request, copies("Permit", "Inspected On", "Inspect By"))
            self.assertTrue(any("only some of the rows" in t for t in told), (request, told))
        for request in ("list all permits with their fee", "har permit ki fee dikhao"):
            self.assertEqual(self.back(request, copies("Permit", "Fee")), [], request)

    def test_one_row_for_each_of_what_was_named(self):
        for request in ("depot wise fee", "depot ke hisaab se fee", "fee by depot", "हर Depot की फीस"):
            told = self.back(request, [*copies("Permit", "Depot"), Column("Total Fee", "work out", "", "sum of Fee")][:1] + copies("Fee"), each_row="each permit")
            self.assertTrue(any("one row for each Depot" in t for t in told), (request, told))
        self.assertEqual(self.back("depot wise fee", [*copies("Depot"), Column("Total Fee", "work out", "", "sum of Fee")], each_row="each depot"), [])

    def test_month_by_month_without_a_month(self):
        for request in ("mahine ke hisaab se fee", "fee by month", "month-wise fee"):
            told = self.back(request, copies("Permit", "Fee"))
            self.assertTrue(any("one row for each month" in t for t in told), (request, told))

    def test_a_column_left_blank_that_the_figures_answer(self):
        told = self.back("mark fees that moved by more than 15%", [*copies("Permit", "Fee"), Column("Moved by more than 15%", "leave blank")])
        self.assertTrue(any("left blank" in t for t in told), told)
        self.assertFalse(any("left blank" in t for t in self.back("leave a column for remarks", [*copies("Permit"), Column("Remarks", "leave blank")])))

    def test_a_listed_column_that_is_not_there(self):
        said = "permit, vehicle, fee, penalty and depot"
        told = self.back("make a paper: " + said, copies("Permit", "Vehicle", "Fee", "Depot"), asks=[ask(said)])
        self.assertEqual(len(told), 1, told)
        self.assertIn('"penalty"', told[0])

    def test_entries_that_stand_there_twice(self):
        for request in ("koi permit do baar to nahi hai", "दोबारा दर्ज परमिट", "any duplicate permits?"):
            told = self.back(request, copies("Permit", "Vehicle", "Fee"))
            self.assertFalse(any("stand there twice" in t for t in told), "no column of this table names a party")
        slips = self.back("any slip entered twice?", copies("Slip", "Hirer", "Charge"), of=self.parties)
        self.assertTrue(any('only = "same Customer and same Amount more than once"' in t for t in slips), slips)
        self.assertEqual(self.back("any slip entered twice?", copies("Slip", "Customer", "Amount"), of=self.parties, only="same Customer and same Amount more than once"), [])

    def test_it_reaches_the_model_and_the_better_plan_is_taken(self):
        poor = plan(asks=[ask("permits nobody inspected")], sheets=[sheet("Permits", [column("Permit", "copy", "Permit")], only="Fee = 0")])
        good = plan(asks=poor["asks"], sheets=[sheet("Permits", [column("Permit", "copy", "Permit")], only="Inspected On is blank")])
        model = Scripted(poor, good)
        made, _ = planner.make("permits nobody inspected", self.permits, gateway=model)
        self.assertEqual((len(model.calls), made.sheets[0].only, made.doubts), (2, "Inspected On is blank", []))

    def test_a_doubt_that_stays_is_told_to_the_user(self):
        poor = plan(asks=[ask("permits nobody inspected")], sheets=[sheet("Permits", [column("Permit", "copy", "Permit")], only="Fee = 0")])
        made, _ = planner.make("permits nobody inspected", self.permits, gateway=Scripted(poor, poor))
        self.assertEqual(len(made.doubts), 1)
        self.assertIn("which rows are wanted", made.doubts[0])


class WhatThePlanLeftOutIsPutIn(OnPermits):
    def test_the_rest_of_the_months_and_of_the_classes(self):
        _, shown = planner.outline(self.permits, "x")
        whole = Plan("fee of each depot with the months side by side", sheets=[Sheet("T", tables=[shown[0].name], columns=[*copies("Depot"), *[Column(m, "work out", "", f"sum of Fee where Valid From in {m}") for m in ("April", "May")]])])
        planner._whole_series(whole.sheets[0], whole, shown)
        self.assertEqual([c.name for c in whole.sheets[0].columns], ["Depot", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])
        kinds = Plan("depot wise fee, classes across", sheets=[Sheet("T", tables=[shown[0].name], columns=[*copies("Depot"), *[Column(c, "work out", "", f"sum of Fee where Class = {c}") for c in ("Goods", "Tanker")]])])
        planner._whole_series(kinds.sheets[0], kinds, shown)
        self.assertEqual({c.name for c in kinds.sheets[0].columns}, {"Depot", "Goods", "Tanker", "Passenger"})

    def test_what_the_user_named_is_all_he_gets(self):
        _, shown = planner.outline(self.permits, "x")
        for request, rules_ in (("april and may fee per depot", [f"sum of Fee where Valid From in {m}" for m in ("April", "May")]), ("goods and tanker fee per depot", [f"sum of Fee where Class = {c}" for c in ("Goods", "Tanker")])):
            some = Plan(request, sheets=[Sheet("T", tables=[shown[0].name], columns=[*copies("Depot"), *[Column(f"C{n}", "work out", "", r) for n, r in enumerate(rules_)]])])
            planner._whole_series(some.sheets[0], some, shown)
            self.assertEqual(len(some.sheets[0].columns), 3, request)

    def test_classes_across_the_top(self):
        for request in ("class across the top and depots down the side, fee in the cells", "classes running across, one line per depot", "depot wise fee, class ko alag columns me", "a separate column for each class, depot wise", "डिपो वार फीस, class को अलग कॉलम में"):
            one = Sheet("T", tables=["x"], columns=copies("Depot", "Class", "Fee"))
            frames = [f for f in self.permits.frames.values()]
            one.tables = [frames[0].name]
            planner._across(one, request, frames)
            self.assertEqual([c.name for c in one.columns], ["Depot", "Passenger", "Goods", "Tanker", "Total"] if one.columns[1].name == "Passenger" else ["Depot", "Goods", "Passenger", "Tanker", "Total"], request)
            self.assertEqual({c.rule for c in one.columns[1:-1]}, {f"sum of Fee where Class = '{v}'" for v in ("Goods", "Passenger", "Tanker")})
        one = Sheet("T", tables=[frames[0].name], columns=copies("Depot", "Class", "Fee"))
        planner._across(one, "class and depot wise fee, total at the top", frames)
        self.assertEqual(len(one.columns), 3)

    @pytest.mark.needs("sandbox")
    def test_that_grid_is_made(self):
        got = self.made(self.permits, [*copies("Depot"), *(Column(v, "work out", "", f"sum of Fee where Class = '{v}'") for v in ("Goods", "Tanker")), Column("Total", "work out", "", "sum of Fee")], each_row="each Depot")
        for _, r in got.iterrows():
            self.assertEqual((r["Goods"], r["Total"]), (sum(x[4] for x in PERMITS[1:] if x[2] == r["Depot"] and x[3] == "Goods"), sum(x[4] for x in PERMITS[1:] if x[2] == r["Depot"])))

    def test_a_chart_the_model_took_for_a_look(self):
        _, shown = planner.outline(self.permits, "x")
        for request, kind in (("depot wise fee with a pie chart", "pie"), ("depot wise fee, saath me bar graph bhi", "bar"), ("डिपो वार फीस और एक चार्ट", "bar")):
            words = request.split()[-2:]
            made, _ = planner.check({**plan(asks=[ask(request.split(",")[0].split(" with")[0].split(" और")[0])], sheets=[sheet("T", [column("Depot", "copy", "Depot"), column("Fee", "work out", "sum of Fee")])]),
                                     "looks": [{"at": "", "part": "sheet", "do": "fill", "value": "pie chart", "words": " ".join(words)}]}, request, shown, None)
            planner._drawn(made)
            self.assertEqual(([c.kind for c in made.charts], made.looks), ([kind], []), request)

    def test_two_sheets_with_the_same_headings_are_one_table(self):
        _, shown = planner.outline(self.yards, "both yards together")
        self.assertEqual(len(shown[0].df), 11)
        self.assertEqual(sorted(shown[0].df["Sheet"].unique()), ["Karnal", "Rohtak"])

    def test_a_value_is_worked_out_entry_by_entry(self):
        _, shown = planner.outline(self.stores, "x")
        for value in ("Total Pieces * Total Rate", "sum of Pieces * Rate", "Pieces * Rate for each Store"):
            one = Sheet("T", tables=[f.name for f in shown], each_row="each Store", columns=[*copies("Store"), Column("Total Pieces", "work out", "", "sum of Pieces for each Store"),
                                                                                             Column("Total Rate", "work out", "", "sum of Rate for each Store"), Column("Value", "work out", "", value)])
            planner._tables_used(one, shown)
            planner._entry_by_entry(one, shown, "store wise pieces and value")
            self.assertEqual((one.tables, [c.name for c in one.columns], one.columns[-1].rule), (["stock"], ["Store", "Total Pieces", "Value"], "sum of Pieces * Rate"), value)

    def test_late_means_the_late_ones(self):
        for request, only in (("which permits were inspected late and by how many days", "Days late > 0"), ("kaunse permit der se inspect hue", "Days late > 0"), ("show the days late for every permit", ""), ("days between the two dates", "")):
            one = Sheet("T", columns=[*copies("Permit"), Column("Days late", "work out", "", "Inspected On - Inspect By")])
            planner._only_late(one, request)
            self.assertEqual(one.only, only, request)

    def test_what_is_still_owed_has_no_paid_ones(self):
        f = Evidence(files(s=book(S=[["Slip", "Hirer", "Hired On", "Charge", "Paid"], *[[f"R{n}", f"Hirer {n % 3}", datetime(2025, 5 + n % 7, 3), 700.0 + n, 700.0 + n if n % 2 else 0] for n in range(9)]])), quick=True)
        frames = list(f.frames.values())
        for request, wanted in (("list the slips whose charge is still unpaid", True), ("jin slips ka paisa baaki hai unki list", True), ("जिन पर्चियों का पैसा बाकी है उनकी सूची", True), ("outstanding slips older than 60 days, outstanding items only", True),
                                ("show all slips with what is outstanding", False), ("har slip ka kitna baaki hai", False), ("hirer wise charge and balance", False)):
            for before in ("", "Hired On < period end - 60 days"):
                one = Sheet("T", tables=[frames[0].name], columns=[*copies("Slip", "Charge", "Paid"), Column("Balance", "work out", "", "Charge - Paid")], only=before)
                planner._still_owed(one, request, frames)
                self.assertEqual(one.only, " and ".join(x for x in (before, "Charge - Paid > 0" if wanted else "") if x), request)
            one = Sheet("T", tables=[frames[0].name], columns=[*copies("Slip", "Charge", "Paid"), Column("Balance", "work out", "", "Charge - Paid")], only="Paid < Charge")
            planner._still_owed(one, request, frames)
            self.assertEqual(one.only, "Paid < Charge")

    def test_the_next_and_the_last_year_are_counted_from_the_period_end(self):
        frames = list(self.permits.frames.values())
        for request, days in (("which permits expire in the next financial year", ("01-04-2026", "31-03-2027")), ("agle saal kaunse permit khatm honge", ("01-04-2026", "31-03-2027")), ("अगले वर्ष कौन से परमिट समाप्त होंगे", ("01-04-2026", "31-03-2027")),
                              ("permits that ended last year", ("01-04-2024", "31-03-2025")), ("which expire by March", None), ("compare permits that expire last year and next year", None)):
            for was in ("Valid To between now and 31-03-2026", "Valid To >= 01-01-2026 and Valid To <= 31-12-2026"):
                one = Sheet("T", tables=[frames[0].name], columns=copies("Permit", "Fee"), only=was)
                planner._year_said(one, request, frames, pd.Timestamp(END))
                self.assertEqual(one.only, f"Valid To >= {days[0]} and Valid To <= {days[1]}" if days else was, request)

    def test_the_earliest_first_and_the_day_is_shown(self):
        frames = list(self.permits.frames.values())
        for request, order in (("earliest first please", "ascending"), ("sabse pehle wala upar", "ascending"), ("latest on top", "descending"), ("सबसे पुराना ऊपर", "ascending"), ("list them", "")):
            one = Sheet("T", tables=[frames[0].name], columns=copies("Permit", "Fee"), only="Valid To > period end")
            planner._in_time_order(one, request, frames)
            self.assertEqual((one.order, [c.name for c in one.columns]), (f"Valid To {order}", ["Permit", "Valid To", "Fee"]) if order else ("", ["Permit", "Fee"]), request)

    def test_words_the_order_answers_are_not_called_missing(self):
        for request in ("Which permits expire next year? Put the earliest first.", "which permits expire next year, keep the latest on top"):
            model = Scripted(plan(asks=[ask(request.split("?")[0].split(",")[0])], sheets=[sheet("Permits", [column("Permit", "copy", "Permit"), column("Valid To", "copy", "Valid To")], only="Valid To > 31-03-2026")]))
            made, _ = planner.make(request, self.permits, gateway=model)
            self.assertEqual((made.uncovered, bool(made.sheets[0].order)), ([], True), request)

    def test_a_list_says_which_entries_it_holds(self):
        frames = list(self.permits.frames.values())
        for columns, only, wanted in ((copies("Valid To", "Fee"), "Fee > 5000", ["Permit", "Valid To", "Fee"]), (copies("Vehicle", "Fee"), "Fee > 5000", ["Permit", "Vehicle", "Fee"]), (copies("Permit", "Fee"), "Fee > 5000", ["Permit", "Fee"]),
                                      ([*copies("Depot"), Column("Total", "work out", "", "sum of Fee")], "Fee > 5000", ["Depot", "Total"])):
            one = Sheet("T", tables=[frames[0].name], columns=list(columns), only=only)
            planner._says_which(one, Plan("x", sheets=[one]), frames)
            self.assertEqual([c.name for c in one.columns], wanted)

    def test_which_of_two_figures_is_the_bigger_one(self):
        for said, more_spent in (("only the sites over their allowance", True), ("jo sites allowance se upar gayi sirf wahi rakho", True), ("जो साइट allowance से ज़्यादा गई", True), ("sites that exceeded the allowance", True),
                                 ("sites below the allowance", False), ("allowance se kam wali sites", False), ("sites where money spent is less than the allowance", False), ("sites jinka spent zyada hai", None), ("sites that did not exceed the allowance", None)):
            for only in ("Allowance > Money Spent", "Allowance < Money Spent", "Money Spent >= Allowance"):
                one = Sheet("T", columns=copies("Site"), only=only)
                planner._right_way(one, [said])
                wanted = only if more_spent is None else {("Allowance > Money Spent", True): "Allowance < Money Spent", ("Allowance < Money Spent", False): "Allowance > Money Spent", ("Money Spent >= Allowance", False): "Money Spent <= Allowance"}.get((only, more_spent), only)
                self.assertEqual(one.only, wanted, (said, only))

    def test_a_difference_is_no_answer_to_a_condition(self):
        columns = [column("Permit", "copy", "Permit"), column("Fee", "copy", "Fee"), column("Half", "work out", "Fee / 2"), column("Rest", "work out", "Fee - Half")]
        _, shown = planner.outline(self.permits, "x")
        for more, kept in ((column("Gap", "work out", "Half - Fee"), "Half < Fee"), (column("Below?", "work out", "Yes if Half < Fee, otherwise No"), "")):
            made, _ = planner.check(plan(asks=[ask("x")], sheets=[sheet("T", [*columns, more], only="Half < Fee")]), "x", shown, None)
            self.assertEqual(made.sheets[0].only, kept)

    def test_two_columns_of_the_finished_row_are_compared(self):
        f = next(iter(self.permits.frames.values()))
        one = Sheet("T", tables=[f.name], each_row="each Depot", columns=[*copies("Depot"), Column("Goods", "work out", "", "sum of Fee where Class = 'Goods'"), Column("Tanker", "work out", "", "sum of Fee where Class = 'Tanker'")], only="Goods > Tanker")
        self.assertEqual(rules._of_the_groups(one, f), ("Goods > Tanker", ""))
        one.only = "entries with Fee > 5000 and Goods > Tanker"
        self.assertEqual(rules._of_the_groups(one, f), ("Goods > Tanker", "entries with Fee > 5000"))

    def test_a_yes_or_no_column_gives_the_list(self):
        for request, rule, only in (("check each bill and list the ones where it does not agree", "if Value = Worked then 'Yes' else 'No'", "Ok? is No"), ("list the ones that are over 5 lakh", "Yes if Value > 500000, otherwise No", "Ok? is Yes"),
                                    ("kaunsi entries galat hain, sirf wo dikhao", "if Value != Worked then 'Yes' else 'No'", "Ok? is Yes"), ("जिन बिलों में फर्क है", "if Value = Worked then 'Yes' else 'No'", "Ok? is No"), ("check every bill", "if Value = Worked then 'Yes' else 'No'", "")):
            one = Sheet("T", columns=[*copies("Permit"), Column("Ok?", "work out", "", rule)])
            planner._answering(one, request)
            self.assertEqual(one.only, only, request)

    @pytest.mark.needs("sandbox")
    def test_that_list_is_made(self):
        bills = Evidence(files(b=book(B=[["Bill", "Pieces", "Rate", "Value"], ["1", 3, 33.33, 99.99], ["2", 4, 10, 41], ["3", 7, 1.1, 7.7], ["4", 2, 5, 9]])), quick=True)
        got = self.made(bills, [*copies("Bill", "Value"), Column("Worked", "work out", "", "Pieces * Rate"), Column("Agrees?", "work out", "", "if Value = Worked then 'Yes' else 'No'")], only="Agrees? is No")
        self.assertEqual([str(b) for b in got["Bill"]], ["2", "4"])

    def test_two_years_are_never_added_even_through_other_columns(self):
        columns = [column("Ledger", "copy", "Ledger"), column("Debit", rule="max(0, 31-03-2026)"), column("Credit", rule="max(0, 31-03-2025)"), column("Total", rule="Debit + Credit"), column("Change", rule="31-03-2026 - 31-03-2025")]
        _, shown = planner.outline(self.two_years, "x")
        made, _ = planner.check(plan(asks=[ask("the biggest three")], sheets=[sheet("T", columns)]), "the biggest three", shown, None)
        got = {c.name: c for c in made.sheets[0].columns}
        self.assertEqual((got["Total"].how, got["Total"].source, got["Change"].how), ("copy", "31-03-2026", "work out"))
        planner._two_sides(made.sheets[0])
        self.assertEqual(got["Credit"].rule, "max(0, -31-03-2026)")

    def test_the_model_sees_which_cells_are_empty(self):
        text, _ = planner.outline(self.permits, "x")
        self.assertIn("Inspector [text, 3 empty]", text)
        self.assertIn("Fee [number]", text)


class ColoursAreThoseTheUserNamed(OnPermits):
    def looks(self, request, *looks):
        _, shown = planner.outline(self.permits, request)
        made, _ = planner.check({**plan(asks=[ask(request)], sheets=[sheet("T", [column("Permit", "copy", "Permit")])]), "looks": [{"at": "", **dict(zip(("part", "do", "value", "words"), x))} for x in looks]}, request, shown, None)
        return {(x.part, x.do): x.value[1] if isinstance(x.value, tuple) else x.value for x in made.looks}

    def test_a_colour_the_model_made_up_gives_way(self):
        got = self.looks("शीर्षक बैंगनी रंग में रखो", ("header", "fill", "red", "शीर्षक बैंगनी रंग में"))
        self.assertIn("purple", str(got.get(("header", "fill"))))

    def test_no_colour_without_a_word_about_colour(self):
        for request, wanted in (("depot wise total fee, rupees in lakhs", False), ("डिपो के हिसाब से फीस", False), ("depot wise fee, header ka rang badal do", True), ("depot wise fee, highlight the heading", True)):
            got = self.looks(request, ("header", "fill", "yellow", " ".join(request.split()[:3])))
            self.assertEqual(("header", "fill") in got, wanted, request)

    def test_white_words_belong_to_the_heading(self):
        got = self.looks("heading dark blue with white text", ("header", "fill", "dark blue", "heading dark blue"), ("text", "colour", "white", "white text"))
        self.assertNotIn(("text", "colour"), got)
        self.assertIn(("header", "colour"), got)


class CellsThatCannotBeRead(unittest.TestCase):
    def test_words_in_the_colour_of_the_paper(self):
        ws = Workbook().active
        for n, (ink, ground, bad) in enumerate([("FFFFFF", None, True), ("FFFFFF", "1F3864", False), ("000000", None, False), ("1F3864", "1F3864", True), ("F7F7F7", "FFFFFF", True), ("C00000", "FFFF00", False)], 1):
            c = ws.cell(1, n, "x")
            c.font = Font(color="FF" + ink)
            if ground:
                c.fill = PatternFill("solid", fgColor="FF" + ground)
            self.assertEqual(checker.unreadable(c), bad, (ink, ground))
        self.assertFalse(checker.unreadable(Workbook().active["A1"]))


class NothingDoneIsCalledMissing(OnPermits):
    """What stands in the workbook is not reported as missing."""

    def open(self, wish, looks=(), **more):
        _, shown = planner.outline(self.permits, wish)
        made, _ = planner.check({**plan(asks=[ask(wish)], sheets=[sheet("Permits", [column("Permit", "copy", "Permit"), column("Vehicle", "copy", "Vehicle"), column("Fee", "copy", "Fee")], **more)]), "looks": list(looks)}, wish, shown, None)
        return [lost for _, lost in checker.doubtful(made)]

    def test_wishes_the_plan_answers_in_other_words(self):
        self.assertEqual(self.open("put a border around all cells"), [])
        self.assertEqual(self.open("any permit entered twice", only="same Vehicle and same Fee more than once"), [])

    @pytest.mark.needs("sandbox")
    def test_a_column_that_is_empty_because_the_empty_ones_were_asked_for(self):
        frames = list(self.permits.frames.values())
        one = Sheet("Open", tables=[frames[0].name], columns=copies("Permit", "Inspector"), only="Inspector is blank")
        whole = Plan("permits nobody inspected", sheets=[one])
        made = runner.make_sheet(whole, one, frames, self.permits.files, pd.Timestamp(END), gateway=Scripted(), engagement_id="t")
        self.assertEqual((len(made.table), made.blank, paper.open_points(made)), (3, ["Inspector"], []))
        one.only = ""
        made.sheet = Sheet("Open", tables=one.tables, columns=one.columns)
        self.assertEqual(len(paper.open_points(made)), 1, "nobody asked for empty ones here")

    @pytest.mark.needs("sandbox")
    def test_words_out_of_the_second_table_are_held_against_it(self):
        frames = list(self.parts.frames.values())
        one = Sheet("T", tables=[f.name for f in frames], columns=copies("Part No", "Name", "On Shelf"), each_row="each part")
        made = runner.make_sheet(Plan("x", sheets=[one]), one, frames, self.parts.files, pd.Timestamp(END), gateway=Scripted(), engagement_id="t")
        self.assertEqual((made.faults, made.traces["Name"].kind), ([], "copy"))


class ListsWithoutAWordInThem(unittest.TestCase):
    def test_numbers_and_dates_name_the_rows_too(self):
        for head, make in ((["Slip No", "Tonnes", "Charge"], lambda n: [900 + n, 3 + n, 70.5 * n]), (["Slip", "Tonnes", "Charge"], lambda n: [900 + n, 3, 70.5 * n]), (["Paid On", "Tonnes", "Charge"], lambda n: [datetime(2025, 5, n), 3 + n, 70.5 * n]),
                           (["Slip", "Paid On", "Charge"], lambda n: [900 + n, datetime(2025, 5, n), 70.5 * n])):
            rows = [make(n) for n in range(1, 8)]
            got = Evidence(files(x=book(X=[head, *rows, [None] * (len(head) - 1) + [sum(r[-1] for r in rows)]])), quick=True)
            self.assertEqual([len(f.df) for f in got.frames.values()], [7], head)


class RulesWrittenWithoutAModel(OnPermits):
    KINDS = {"Fee": "number", "Valid From": "date", "Valid To": "date", "Permit": "text", "This Year": "number", "Last Year": "number"}

    def test_dates_and_signs(self):
        for rule, code in {"Fee * max(0, Valid To - period_end) / (Valid To - Valid From + 1)": "df['Fee'] * np.maximum(0, (df['Valid To'] - period_end).dt.days) / ((df['Valid To'] - df['Valid From']).dt.days + 1)",
                           "absolute value of This Year": "abs(df['This Year'])", "days between Valid From and Valid To": "(df['Valid To'] - df['Valid From']).dt.days",
                           "(This Year + Last Year) / 2": "(df['This Year'] + df['Last Year']) / 2", "Valid To - 5": "", "Permit * 2": ""}.items():
            self.assertEqual(rules.expression(rule, self.KINDS), code, rule)

    def test_days_with_something_added(self):
        f = next(iter(self.permits.frames.values()))
        for only, wanted in (("Valid From + 180 days < period end", lambda r: r[5] < datetime(2025, 10, 2)), ("(Valid From + 180 days) < current date", lambda r: r[5] < datetime(2025, 10, 2)), ("Valid From < today - 180 days", lambda r: r[5] < datetime(2025, 10, 2)),
                             ("Valid From older than 180 days", lambda r: r[5] < datetime(2025, 10, 2)), ("Valid From is more than 180 days before period end", lambda r: r[5] < datetime(2025, 10, 2)),
                             ("Valid To between period end and period end + 6 months", lambda r: END <= r[6] <= datetime(2026, 9, 30)), ("Valid To >= 01-04-2026 and Valid To <= 31-03-2027", lambda r: r[6] > END)):
            self.assertEqual(rules.rows_met(only, f, pd.Timestamp(END), ""), [n for n, r in enumerate(PERMITS[1:]) if wanted(r)], only)
        self.assertIsNone(rules.rows_met("Valid From + 180 days < the big day", f, pd.Timestamp(END), ""))

    def test_a_condition_carried_out_by_half_is_a_fault(self):
        f = next(iter(self.permits.frames.values()))
        fees = [n for n, r in enumerate(PERMITS[1:]) if r[4] > 5000]
        self.assertEqual(rules.broken("Fee > 5000 and the inspector seemed unsure", f, pd.Timestamp(END), "", list(range(12))), ["Fee > 5000"])
        self.assertEqual(rules.broken("Fee > 5000 and the inspector seemed unsure", f, pd.Timestamp(END), "", fees[:2]), [])

    @pytest.mark.needs("sandbox")
    def test_only_what_cannot_be_read_is_left_to_the_model(self):
        f, asked = next(iter(self.permits.frames.values())), []
        out = rules.draft(Sheet("T", tables=[f.name], columns=copies("Permit", "Fee"), only="Fee > 5000 and the depot is up north"), f, pd.Timestamp(END), "", lambda what, rule, classes, more: (asked.append(rule) or "np.where(df['Depot'] == 'Karnal', 'wanted', 'not wanted')", rule), lambda w, c: "")
        self.assertEqual(asked, ["the depot is up north"])
        self.assertIn("df['Fee'] > 5000", " ".join(out.lines))
        self.assertIn("== 'wanted'", " ".join(out.lines))

    def test_empty_cells(self):
        f = next(iter(self.permits.frames.values()))
        for only, rows in {"Inspector is blank": [2, 5, 9], "Inspected On is not filled in": [3, 8], "Inspected On is empty and Inspector is blank": [], "Inspected On is missing or Inspector is missing": [2, 3, 5, 8, 9],
                           "Inspected On > Inspect By and Inspector is blank": [9], "Inspected On - Inspect By > 10": [11]}.items():
            self.assertEqual(rules.rows_met(only, f, pd.Timestamp(END), ""), rows, only)
        self.assertEqual(len(rules.rows_met("Inspector is not blank", f, pd.Timestamp(END), "") or []), 9)
        self.assertIsNone(rules.rows_met("the fee looks odd", f, pd.Timestamp(END), ""))

    @pytest.mark.needs("sandbox")
    def test_the_part_of_a_fee_after_the_period_end(self):
        got = self.made(self.permits, [*copies("Permit", "Fee", "Valid From", "Valid To"), Column("Prepaid", "work out", "", "Fee * max(0, Valid To - period_end) / (Valid To - Valid From + 1)")])
        want = [r[4] * max(0, (r[6] - END).days) / ((r[6] - r[5]).days + 1) for r in PERMITS[1:]]
        for a, b in zip(got["Prepaid"], want):
            self.assertAlmostEqual(a, b, places=2)
        self.assertGreater(sum(want), 0)

    @pytest.mark.needs("sandbox")
    def test_sums_in_lakhs_and_a_share_of_the_grand_total(self):
        got = self.made(self.permits, [*copies("Depot"), Column("Fee in lakhs", "work out", "", "Fee / 100000"), Column("Fee total", "work out", "", "sum of Fee for the Depot"),
                                       Column("Share %", "work out", "", "Fee total / sum of Fee of all rows of the table * 100")], each_row="each depot")
        self.assertAlmostEqual(sum(got["Share %"]), 100)
        self.assertAlmostEqual(sum(got["Fee in lakhs"]) * 100000, sum(r[4] for r in PERMITS[1:]))

    @pytest.mark.needs("sandbox")
    def test_amounts_get_a_total_and_rates_do_not(self):
        columns = [*copies("Group"), Column("This year in thousands", "work out", "", "31-03-2026 / 1000"), Column("Last year in thousands", "work out", "", "31-03-2025 / 1000"),
                   Column("Interest on last year", "work out", "", "31-03-2025 * 7.5 / 100"), Column("Growth", "work out", "", "(31-03-2026 - 31-03-2025) / 31-03-2025 * 100")]
        frame = next(iter(self.two_years.frames.values()))
        one = Sheet("Table", tables=[frame.name], columns=columns)
        made = runner.make_sheet(Plan("x", sheets=[one]), one, [frame], self.two_years.files, None, gateway=Scripted())
        adds = {c.name: paper._adds_up(c.name, made.traces[c.name], list(made.table[c.name]), c.rule) for c in columns}
        self.assertEqual(adds, {"Group": False, "This year in thousands": True, "Last year in thousands": True, "Interest on last year": True, "Growth": False})

    @pytest.mark.needs("sandbox")
    def test_two_tables_side_by_side_by_the_name_both_hold(self):
        got = self.made(self.parts, [*copies("Part No", "Name", "Per Books", "On Shelf"), Column("Short or over", "work out", "", "On Shelf - Per Books"), Column("Value", "work out", "", "(On Shelf - Per Books) * Cost")], tables=2, each_row="each part")
        self.assertEqual({r["Part No"]: (r["Name"], r["Short or over"], r["Value"]) for _, r in got.iterrows()}, {"A1": ("Belt", -1, -50.0), "A2": ("Hose", 0, 0.0), "A3": ("Bulb", 2, 19.0)})

    @pytest.mark.needs("sandbox")
    @pytest.mark.needs("sandbox")
    def test_one_line_here_and_many_entries_there(self):
        plans = [["Site", "Allowed"], ["North", 900], ["South", 500], ["East", 300]]
        spent = [["Voucher", "Site", "Spent"], *[[f"V{n}", ("North", "South")[n % 2], 100.0 + n] for n in range(9)]]
        for order, spent_rule in (((plans, spent), "sum of Spent"), ((spent, plans), "sum of Spent"), ((plans, spent), "sum of Spent for the site in Table 2"), ((spent, plans), "total of Spent per each Site from the second table")):
            of = Evidence(files(w=book(One=order[0], Two=order[1])), quick=True)
            got = self.made(of, [*copies("Site", "Allowed"), Column("Spent", "work out", "", spent_rule), Column("Over or under", "work out", "", "sum of Spent - Allowed")], tables=2, each_row="each Site")
            self.assertEqual({r["Site"]: (r["Allowed"], r["Spent"], r["Over or under"]) for _, r in got.iterrows()}, {"North": (900, 520, -380), "South": (500, 416, -84), "East": (300, 0, -300)})

    @pytest.mark.needs("sandbox")
    def test_the_biggest_whichever_sign_they_have(self):
        ledgers = Evidence(files(tb=book(TB=[["Ledger", "Balance"], ["Stock", 500], ["Loan", -900], ["Rent", 40], ["Capital", -700], ["Cash", 650]])), quick=True)
        for order in ("Balance, highest first", "abs(Balance), highest first"):
            self.assertEqual(list(self.made(ledgers, copies("Ledger", "Balance"), order=order, first=3)["Ledger"]), ["Loan", "Capital", "Cash"])
        self.assertEqual(list(self.made(ledgers, copies("Ledger", "Balance"), order="Balance, lowest first", first=2)["Ledger"]), ["Loan", "Capital"])

    @pytest.mark.needs("sandbox")
    def test_a_percentage_of_a_sum_and_what_is_short_of_it(self):
        got = self.made(self.permits, [*copies("Depot"), Column("Fees", "work out", "", "sum of Fee for the Depot"), Column("Expected cess", "work out", "", "2% of Fees"), Column("Short", "work out", "", "Expected cess - Fees")], each_row="each depot")
        self.assertAlmostEqual(sum(got["Expected cess"]), 0.02 * sum(r[4] for r in PERMITS[1:]))

    def test_tables_that_do_not_belong_together_stay_apart(self):
        self.assertIsNone(runner.side_by_side([*self.permits.frames.values(), *list(self.parts.frames.values())[:1]]))


if __name__ == "__main__":
    unittest.main()
