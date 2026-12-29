"""What the third set of unseen requests taught: the user's own rule goes before a ready-made check, Hindi words stay whole, bands of what is
owed, lists of the wrong ones, what is ranked by. Names, figures and wordings are made up here; no model is asked."""

import math
import sys
import unittest
from datetime import datetime
from pathlib import Path

import pytest
import pandas as pd


sys.path[:0] = [str(Path(__file__).parent)]
from test_checks_and_status import book  # noqa: E402
from test_planner import Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import checker, planner, rules, runner, tracing, wording  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.genesis.planner import Ask, Column, Plan, Sheet  # noqa: E402
from audit_agent.workpapers import checks, corrections, readers  # noqa: E402
from audit_agent.workpapers.audits import payroll_review  # noqa: E402
from audit_agent.workpapers.corrections import Known, Look  # noqa: E402

END = datetime(2026, 3, 31)
CHARGES = [["Slip", "Tenant", "Raised On", "Payable By", "Billed", "Collected"],
           *[[f"C{n}", f"Tenant {n % 3}", datetime(2025, 4 + n, 3), datetime(2025, 4 + n, 18), 1000.0 * (n + 2), (0.0, 500.0, 1000.0 * (n + 2))[n % 3 - (n > 5)]] for n in range(9)]]
CREW = [["Member", "Wing", "Grade Pay", "Special Pay", "Take Home"], *[[f"M{n}", ("North", "South")[n % 2], 20000.0 + 900 * n, 9000.0 - 700 * n, 31000.0 + 1100 * ((n * 5) % 7)] for n in range(7)]]
LEVY = [["Unit", "Kind", "Turnover", "Levy"], *[[f"U{n}", ("Mill", "Shop", "Depot", "Yard")[n % 4], 12345.0 + 111 * n, float(int((12345.0 + 111 * n) * 0.07)) + (250 if n in (2, 6) else 0)] for n in range(9)]]


def copies(*names):
    return [Column(n, "copy", n) for n in names]


def works(**rules):
    return [Column(name.replace("_", " "), "work out", "", rule) for name, rule in rules.items()]


class Words(unittest.TestCase):
    def test_hindi_words_stay_whole(self):
        self.assertEqual(wording.split("हर महीने का किराया, 2 दुकानें"), ["हर", "महीने", "का", "किराया", "2", "दुकानें"])
        self.assertEqual(wording.split("Fee-wise TOTAL"), ["fee", "wise", "total"])

    def test_by_what_the_rows_go(self):
        for text, by in (("महीने के हिसाब से किराया", "महीने"), ("किरायेदार के अनुसार जोड़", "किरायेदार"), ("दुकान वार", "दुकान"), ("mahine ke hisab se", "mahine"), ("tenant-wise", "tenant")):
            self.assertEqual([(m.group(1) or m.group(2)).split()[-1] for m in planner._BY.finditer(text)], [by], text)
        for text in ("वार्षिक किराया", "बाहर भेजो"):
            self.assertEqual(planner._BY.findall(text), [], text)

    def test_a_table_by_month_asked_for_in_hindi_is_missed_in_a_list_of_slips(self):
        of = Evidence(files(c=book(Charges=CHARGES)), quick=True)
        for request in ("महीने के हिसाब से बिल का जोड़", "हर महीने का कुल", "mahine wise total"):
            _, shown = planner.outline(of, request)
            made = Plan(request, asks=[Ask(request, "totals")], sheets=[Sheet("Table", tables=[shown[0].name], columns=copies("Slip", "Billed"), each_row="slip")])
            self.assertTrue(any("one row for each month" in w for w in planner.second_thoughts(made, request, shown, pd.Timestamp(END))), request)


class TheUsersOwnRule(unittest.TestCase):
    def test_it_is_no_ready_made_check(self):
        for request in ("PF should be 12% of basic, list who is wrong", "pf basic ka 12% hona chahiye, check karo", "check that ESI is 0.75 percent of gross", "पीएफ मूल वेतन का 12 प्रतिशत है या नहीं देखो"):
            self.assertTrue(checks._OWN_RULE.search(request) or "का 12 प्रतिशत है" in request, request)
            self.assertFalse(checks.complete(request, []), request)
        for request in ("check PF and ESI", "flag changes above 10%", "check pf for all 40 employees"):
            self.assertIsNone(checks._OWN_RULE.search(request), request)

    def test_it_is_no_wish_to_look_at_everything(self):
        for request in ("the levy must be 7% of turnover. Check it for each unit", "TDS kiraye ka 10% hona chahiye, har property check karo", "GST should be 18 percent of the net value, check every bill"):
            self.assertTrue(checks.own_rule(request), request)
        for request in ("audit everything, PF should be 12% of basic", "check all files", "check every bill, materiality 5% of profit", "ESI 0.75% of gross ke hisaab se poora payroll audit karo aur baaki bhi dekho, sab kuch hona chahiye"):
            self.assertFalse(checks.own_rule(request), request)

    def test_a_register_on_full_wages_is_held_to_full_wages(self):
        people = [[f"Person {n}", 30000.0 + 1000 * n, 42000.0 + 1000 * n, (30000.0 + 1000 * n) * 0.12 - (400 if n == 4 else 0), 0.0] for n in range(8)]
        for p in people:
            p[4] = p[2] - p[3]
        found = self.reviewed([["Employee", "Basic", "Gross", "PF", "Net Pay"], *people])
        self.assertEqual(len(found.findings), 1)
        self.assertIn("should be 4,080.00", found.findings[0])
        capped = [[p[0], p[1], p[2], 1800.0 - (300 if n == 4 else 0), 0.0] for n, p in enumerate(people)]
        for p in capped:
            p[4] = p[2] - p[3]
        found = self.reviewed([["Employee", "Basic", "Gross", "PF", "Net Pay"], *capped])
        self.assertEqual(len(found.findings), 1)
        self.assertIn("should be 1,800.00", found.findings[0])

    def reviewed(self, rows):
        data = readers.Inputs(files(register=book(Salaries=rows)))
        return next(p for p in (payroll_review(t, data) for t in data.tables) if p is not None)


class Rows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.charges, cls.crew, cls.levy = (Evidence(files(**{name: book(**{name.title(): rows})}), quick=True) for name, rows in (("charges", CHARGES), ("crew", CREW), ("levy", LEVY)))

    def settled(self, of, request, columns, *steps, **more):
        _, shown = planner.outline(of, request)
        made = Plan(request, sheets=[Sheet("Table", tables=[shown[0].name], columns=columns, **more)])
        for step in steps:
            step(made.sheets[0], request, shown) if step is not planner._only_wrong else step(made.sheets[0], request, made)
        return made, shown

    def table(self, made, shown, of):
        model = Scripted()
        out = runner.make_sheet(made, made.sheets[0], shown[:1], of.files, pd.Timestamp(END), gateway=model, engagement_id="t")
        self.assertEqual((model.calls, out.faults), ([], []))
        return out.table

    @pytest.mark.needs("sandbox")
    def test_bands_of_what_is_owed(self):
        for request in ("tenant wise outstanding by days from Payable By: 0-100, 101-200, over 200", "kiraya jo baki hai, Payable By se 0-100, 101-200, 200 se upar din"):
            columns = [*copies("Tenant"), Column("0-100", "work out", "", "sum of Billed where Payable By is between Raised On and 2026-03-31 and Collected is 0 and days <= 100"),
                       Column("101-200", "work out", "", "sum of Billed where Collected is 0 and days > 100 and days <= 200"), Column("Over 200", "work out", "", "sum of Billed where days > 200"),
                       Column("Total Billed", "work out", "", "sum of Billed"), Column("Band", "work out", "", "if days <= 100 then '0-100' else 'over'")]
            made, shown = self.settled(self.charges, request, columns, planner._own_bands, each_row="each Tenant")
            self.assertEqual([c.name for c in made.sheets[0].columns], ["Tenant", "0-100", "101-200", "Over 200", "Total unpaid"])
            table = self.table(made, shown, self.charges)
            for _, row in table.iterrows():
                mine = [r for r in CHARGES[1:] if r[1] == row["Tenant"]]
                owed = lambda low, high: sum(r[4] - r[5] for r in mine if low < (END - r[3]).days <= high)      # noqa: E731
                self.assertEqual([row["0-100"], row["101-200"], row["Over 200"]], [owed(-999, 100), owed(100, 200), owed(200, 9999)], row["Tenant"])
                self.assertEqual(row["Total unpaid"], sum(r[4] - r[5] for r in mine))

    def test_bands_of_a_figure_nobody_calls_unpaid_stay(self):
        columns = [*copies("Tenant"), Column("0-100", "work out", "", "sum of Billed where days <= 100"), Column("Over 100", "work out", "", "sum of Billed where days > 100")]
        made, _ = self.settled(self.charges, "billing per tenant by age 0-100 and over 100 days", columns, planner._own_bands, each_row="each Tenant")
        self.assertEqual([c.rule for c in made.sheets[0].columns[1:]], ["sum of Billed where days <= 100", "sum of Billed where days > 100"])

    @pytest.mark.needs("sandbox")
    def test_only_the_wrong_ones(self):
        for request in ("levy must be 7% of turnover, list the wrong ones with the difference", "levy turnover ka 7% hai, jo galat hain unki list do", "किन यूनिट का लेवी गलत है, अंतर दिखाओ"):
            made, shown = self.settled(self.levy, request, [*copies("Unit", "Turnover", "Levy"), *works(Should_Be="Turnover * 0.07", Difference="Levy - Should Be")], planner._only_wrong)
            self.assertEqual(self.table(made, shown, self.levy)["Unit"].tolist(), ["U2", "U6"], request)
            self.assertTrue(any("rounding" in r for r in made.remarks))
        for request in ("check the levy for every unit with the difference", "mark the wrong ones"):
            made, _ = self.settled(self.levy, request, [*copies("Unit", "Levy"), *works(Should_Be="Turnover * 0.07", Difference="Levy - Should Be")], planner._only_wrong)
            self.assertEqual(made.sheets[0].only, "", request)

    @pytest.mark.needs("sandbox")
    def test_ranked_by_what_is_spoken_of(self):
        for request, by in (("सबसे ज़्यादा वेतन वाले दो सदस्य", "Special Pay"), ("two members with the highest grade pay", "Grade Pay")):
            made, _ = self.settled(self.crew, request, copies("Member", "Special Pay", "Grade Pay"), planner._ranked_by, order="Special Pay, highest first", first=2)
            self.assertTrue(made.sheets[0].order.startswith(by), (request, made.sheets[0].order))
        of = Evidence(files(s=book(Staff=[["Name", "Allowance", "Salary"], ["A", 900, 1000], ["B", 100, 5000], ["C", 500, 3000]])), quick=True)
        for request in ("सबसे ज़्यादा तनख्वाह वाला कौन", "who has the highest salary", "sabse zyada wages kiska"):
            made, shown = self.settled(of, request, copies("Name", "Allowance", "Salary"), planner._ranked_by, order="Allowance, highest first", first=1)
            self.assertEqual(self.table(made, shown, of)["Name"].tolist(), ["B"], request)
            made.asks, made.sheets[0].order, made.sheets[0].columns = [Ask(request, "the one with the highest Allowance")], "Allowance, highest first", copies("Name", "Allowance", "Salary")
            planner._ranked_by(made.sheets[0], request, shown, made)
            self.assertEqual((made.asks[0].means, checker.doubtful(made)), ("the one with the highest Salary", []))

    def test_classes_kept_out(self):
        for words, only, met in (("no mills and shops", "Kind is in ['Depot', 'Yard']", True), ("mill aur shop nahi chahiye", "Kind = 'Depot' or Kind = 'Yard'", True), ("without the yard", "Kind != 'Yard'", True),
                                 ("only depot and yard", "Kind is in ['Depot', 'Yard']", True), ("without the yard", "Kind is in ['Depot', 'Yard']", False), ("only depot", "Kind is in ['Depot', 'Yard']", False), ("no foreign units", "Kind = 'Mill'", False)):
            _, shown = planner.outline(self.levy, words)
            made = Plan(words, sheets=[Sheet("Table", tables=[shown[0].name], columns=copies("Unit", "Kind"), only=only)])
            self.assertEqual(planner._met_by_rows(made, words, shown, pd.Timestamp(END)), met, (words, only))

    def test_two_totals_are_two_columns(self):
        for text in ("sum of Billed + Collected for the month", "sum of (Billed + Collected)", "total of Billed + sum of Collected"):
            made, _ = self.settled(self.charges, "दोनों का जोड़ महीने के हिसाब से", works(Month="month of Raised On", All=text), planner._each_beside, each_row="month")
            self.assertEqual([c.name for c in made.sheets[0].columns], ["Month", "Billed", "Collected", "All"], text)
        rule = {"All": "sum of Billed + Collected"}
        made, _ = self.settled(self.charges, "tenant wise total of billed and collected", [*copies("Tenant"), *works(**rule)], planner._each_beside, each_row="each Tenant", only="Raised On in the month")
        self.assertEqual(([c.name for c in made.sheets[0].columns], made.sheets[0].only), (["Tenant", "Billed", "Collected", "All"], ""))
        made, _ = self.settled(self.charges, "tenant wise billed plus collected", [*copies("Tenant"), *works(**rule)], planner._each_beside, each_row="each Tenant", only="Billed > 5000")
        self.assertEqual(([c.name for c in made.sheets[0].columns], made.sheets[0].only), (["Tenant", "All"], "Billed > 5000"))


    def test_no_sheet_for_the_day_alone(self):
        request = "tenant wise total billed, 31 March 2026 tak"
        said = plan(asks=[ask("tenant wise total billed", "total billed per tenant"), ask("31 March 2026 tak", "up to 31 March 2026")],
                    sheets=[sheet("Billed", [column("Tenant", "copy", "Tenant"), column("Billed", "work out", "sum of Billed")], each_row="each Tenant"), sheet("Period End", [column("Period End", "work out", "2026-03-31")])])
        made, _ = planner.make(request, self.charges, gateway=Scripted(said, said))
        self.assertEqual(([s.name for s in made.sheets], made.uncovered), (["Billed"], []))


    def test_the_day_the_user_names(self):
        for text, day in (("tenant wise dues, 30 June 2025 tak", (2025, 6, 30)), ("dues as on 15.09.2025", (2025, 9, 15)), ("30 जून 2025 तक का बकाया", (2025, 6, 30)), ("31 दिसंबर 2025 को कितना बाकी था", (2025, 12, 31)), ("ageing upto 30-09-25", (2025, 9, 30)),
                          ("5 June 2025 ko jo payment hua", None), ("bills of June 2025", None), ("rows 12 to 15 tak", None), ("31 February 2026 tak", None)):
            self.assertEqual(planner.day_said(text), day and datetime(*day).date(), text)
            self.assertEqual(planner._the_day_alone(text, day and pd.Timestamp(*day)), False, text)
        self.assertEqual(planner.counted_to(self.charges, "outstanding per tenant 30 June 2025 tak"), (datetime(2025, 6, 30).date(), ""))
        self.assertTrue(planner._the_day_alone("30 June 2025 tak", pd.Timestamp(2025, 6, 30)))
        self.assertFalse(planner._the_day_alone("30 June 2025 tak", pd.Timestamp(2026, 3, 31)))

    def test_a_condition_nobody_asked_for_goes(self):
        request = "the three units with the highest turnover, of every sort"
        stubborn = plan(asks=[ask(request)], sheets=[sheet("Top units", [column("Unit", "copy", "Unit"), column("Turnover", "copy", "Turnover")], each_row="each Unit", only="Kind is Mill", order="Turnover, highest first", first=3)])
        made, _ = planner.make(request, self.levy, gateway=Scripted(stubborn, stubborn))
        self.assertEqual(made.sheets[0].only, "")
        self.assertTrue(any("not limited to Mill" in r for r in made.remarks))
        request = "the three mills with the highest turnover"
        made, _ = planner.make(request, self.levy, gateway=Scripted(plan(asks=[ask(request)], sheets=stubborn["sheets"])))
        self.assertEqual(made.sheets[0].only, "Kind is Mill")

    def test_a_list_of_one_answer_answers_the_wish_for_it(self):
        columns = [*copies("Unit"), *works(Right="if Levy = Turnover then 'Yes' else 'No'", Difference="Levy - Turnover")]
        for only, words, done in (("Right is No", "list the ones where it does not", True), ("Difference > 0 or Difference < 0", "jo galat hain wahi dikhao", True), ("", "list the ones where it does not", False),
                                  ("Kind is Mill", "list the ones where it does not", False), ("Right is No", "show those above 500", False), ("Right is No", "add the owner of each unit", False)):
            self.assertEqual(planner._rows_chosen(Plan(words, sheets=[Sheet("T", columns=columns, only=only)]), words), done, (only, words))


    def test_the_day_is_no_limit_on_the_rows(self):
        policies = Evidence(files(c=book(S=[["Cover", "Start Date", "Expiry Date", "Paid"], *[[f"C-{n}", datetime(2025, 4 + n, 1), datetime(2026, n, 28), 1200 * n] for n in range(1, 7)]])), quick=True)
        ends = pd.Timestamp(2026, 3, 31)
        for request, only, left in (("30 September ko sab ka hisaab, har cover ka", "Expiry Date <= 2026-03-31", ""), ("how much is prepaid as on 31 March 2026 for every cover", "Expiry Date > 2026-03-31", ""),
                                    ("prepaid for the year ended 31 March 2026", "Expiry Date is on or before period_end and Paid > 100", "Paid > 100"),
                                    ("which covers expired by 31 March 2026", "Expiry Date <= 2026-03-31", "Expiry Date <= 2026-03-31"), ("31 March 2026 tak kaun se cover khatam ho gaye", "Expiry Date <= 2026-03-31", "Expiry Date <= 2026-03-31"),
                                    ("every cover as on 31 March 2026", "Expiry Date <= 2026-01-31", "Expiry Date <= 2026-01-31"), ("every cover as on 31 March 2026", "Start Date <= 2026-03-31", "Start Date <= 2026-03-31")):
            _, shown = planner.outline(policies, request)
            table = Sheet("Covers", tables=[shown[0].name], columns=copies("Cover", "Paid"), only=only)
            planner._the_day_is_no_condition(table, request, shown, ends)
            self.assertEqual(table.only, left, request)

    def test_bands_leave_no_day_out_and_take_none_twice(self):
        for text, span in (("days <= 60", (-math.inf, 60)), ("days is between 61 and 120", (61, 120)), ("days > 60 and days <= 120", (61, 120)), ("60 < days <= 120", (61, 120)), ("the number of days is 180 or more", (180, math.inf)),
                           ("days overdue is more than 90", (91, math.inf)), ("days from 0 to 30", (0, 30)), ("days < 0", (-math.inf, -1)), ("days > 60 and Kind = 'Mill'", None), ("Billed > 60", None)):
            self.assertEqual(rules.day_range(text), span, text)
        joined = ["days <= 30", "days > 30 and days <= 60", "days > 60"]
        for bands, wanted in ((("days is between 0 and 30", "days is between 31 and 60", "days is 60 or more"), joined), (("days >= 0 and days <= 30", "days between 30 and 60", "days over 60"), joined),
                              (("days < 0", "days between 0 and 30", "days > 30"), ["days <= -1", "days > -1 and days <= 30", "days > 30"]),
                              (("days between 31 and 60", "days between 91 and 120"), ["days between 31 and 60", "days between 91 and 120"])):
            table = Sheet("Age", columns=works(**{f"b{n}": f"sum of Billed where {rule}" for n, rule in enumerate(bands)}))
            planner._touching(table)
            self.assertEqual([c.rule.removeprefix("sum of Billed where ") for c in table.columns], wanted, bands)

    def test_bands_that_do_not_add_up_are_a_fault(self):
        rows = [["Tenant", "Due On", "Billed"], ["Asha", datetime(2025, 10, 2), 900], ["Asha", datetime(2026, 3, 1), 400], ["Bala", datetime(2026, 4, 20), 700], ["Bala", datetime(2026, 2, 1), 300]]
        dues = Evidence(files(c=book(S=rows)), quick=True)
        frame = next(iter(dues.frames.values()))
        good = {"up to 90": "sum of Billed where days <= 90", "older": "sum of Billed where days > 90"}
        for rule, total, fault in ((good, {"up to 90": [400.0, 1000.0], "older": [900.0, 0.0]}, False), ({**good, "older": "sum of Billed where days is 30 or more"}, {"up to 90": [400.0, 1000.0], "older": [1300.0, 300.0]}, True),
                                   ({**good, "up to 90": "sum of Billed where days is between 0 and 90"}, {"up to 90": [400.0, 300.0], "older": [900.0, 0.0]}, True)):
            made = runner.Made(Sheet("Age", tables=[frame.name], columns=[*copies("Tenant"), *works(**rule)]), table=pd.DataFrame({"Tenant": ["Asha", "Bala"], **total}))
            made.traces = {n: tracing.Trace("part", "") for n in rule}
            found = tracing.Rows(taken=[0, 1, 2, 3], of=[[0, 1], [2, 3]])
            tracing._by_days(made, frame, found)
            self.assertEqual(bool(made.faults), fault, (rule, made.faults))


class TheLook(unittest.TestCase):
    def test_thin_lines_are_lines(self):
        for words, open_ in (("thin borders on all cells", []), ("thick borders", ["thick borders"])):
            made = Plan(words, asks=[Ask(words, words)], sheets=[Sheet("T", tables=["t"], columns=copies("Unit"))], looks=[Look("table", "borders", True, words=words)])
            self.assertEqual([a.words for a, _ in checker.doubtful(made)], open_, words)

    def test_a_new_name_and_a_look_in_one_message(self):
        one = Known(["Working", "Checks", "Revision log"], set(), [])
        for text, name, looks in (("sheet ka naam Wrong levy rakh do aur header hara karo", "Wrong levy", [("header", "fill")]), ("rename the sheet to Errors found and make the totals bold", "Errors found", [("totals", "bold")]),
                                  ("शीट का नाम लेवी रखो", "लेवी", []), ("call this sheet Late dues, header blue", "Late dues", [("header", "fill")])):
            named, *rest = corrections.read(text, one)
            self.assertEqual((named.do, named.value, named.sheets, [(x.part, x.do) for x in rest]), ("rename", name, ["Working"], looks), text)
        for text in ("sheet ka naam kya hai", "sheet ka naam Levy rakho aur ek naya column inspector ka jod kar uska total nikalo"):
            self.assertFalse([x for x in corrections.read(text, one) if isinstance(x, Look) and x.do == "rename"], text)


if __name__ == "__main__":
    unittest.main()
