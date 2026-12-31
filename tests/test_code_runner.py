"""Tables no ready-made procedure makes: the program that follows from a plan, the sandbox it runs in, the tries a model gets, and the
workbook. The model is scripted: what is tested is what the program does with an answer. The data and the words are made up here."""

import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
from openpyxl import Workbook, load_workbook  # noqa: E402
from test_checks_and_status import book  # noqa: E402
from test_corrections import fills  # noqa: E402
from test_planner import GREEN, InTheChat, Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import paper, planner, rules, runner, sandbox  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.genesis.gateway import GatewayError  # noqa: E402
from audit_agent.genesis.planner import Column, Plan, Sheet  # noqa: E402

END = datetime(2026, 3, 31)
# Hirer, Site, Billed, Due, Rent, Received
HIRE = [["Hirer", "Site", "Bill No", "Billed On", "Due Date", "Rent", "Received"],
        *[[f"Hirer {n % 4}", ("North", "South", "East")[n % 3], f"H-{n:03}", END - timedelta(days=20 * n + 30), None if n == 7 else END - timedelta(days=20 * n - 5), 1000.0 + 137 * n, 400.0 + 50 * n] for n in range(12)]]
CRANES = [["Crane", "Kind", "Hired Till", "Book Value", "Yard Value"], ["C1", "Own", None, 500000, 480000], ["C2", "Own", None, 300000, 310000], ["C3", "Hired", datetime(2026, 5, 10), 90000, 90000], ["C4", "Hired", datetime(2027, 1, 15), 70000, 75000]]


def rent(row):
    return row[5] - row[6]


class OnFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hire = Evidence(files(hire=book(Bills=HIRE)), quick=True)
        cls.cranes = Evidence(files(cranes=book(Yard=CRANES)), quick=True)

    def made(self, of, columns, *answers, request="a table please", each="", **more):
        frames = list(of.frames.values())
        one = Sheet("Table", tables=[frames[0].name], columns=columns, each_row=each, **more)
        model = Scripted(*answers)
        whole = Plan(request, sheets=[one])
        return runner.make_sheet(whole, one, frames, of.files, END.date(), gateway=model, engagement_id="t"), model, whole

    def saved(self, made, whole):
        done = paper.write(Path(tempfile.mkdtemp()) / "out.xlsx", whole, [made])
        self.assertEqual(paper.verify(done), [])
        return done, load_workbook(done.path)


@pytest.mark.needs("sandbox")
class WhatFollowsFromThePlanNeedsNoModel(OnFiles):
    def test_a_difference_is_a_live_formula(self):
        made, model, whole = self.made(self.hire, [Column("Bill No", "copy", "Bill No"), Column("Rent", "copy", "Rent"), Column("Received", "copy", "Received"), Column("Open", "work out", "", "Rent less Received")])
        self.assertEqual((model.calls, made.faults), ([], []))
        self.assertEqual(list(made.table["Open"]), [rent(r) for r in HIRE[1:]])
        _, wb = self.saved(made, whole)
        self.assertTrue([c.value for row in wb["Table"].iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=") and "-" in c.value], "the difference is a formula")

    def test_one_row_per_customer_adds_the_bills_up_and_ties_to_the_file(self):
        made, model, whole = self.made(self.hire, [Column("Hirer", "copy", "Hirer"), Column("Bills", "work out", "", "number of bills"), Column("Total rent", "work out", "", "sum of Rent for the hirer"), Column("Open", "work out", "", "sum of Rent - sum of Received")], each="each hirer")
        self.assertEqual((model.calls, made.faults), ([], []))
        want = {h: (sum(r[0] == h for r in HIRE[1:]), sum(r[5] for r in HIRE[1:] if r[0] == h), sum(rent(r) for r in HIRE[1:] if r[0] == h)) for h in {r[0] for r in HIRE[1:]}}
        self.assertEqual({r["Hirer"]: (r["Bills"], r["Total rent"], r["Open"]) for _, r in made.table.iterrows()}, want)
        done, _ = self.saved(made, whole)
        tie = next(t for t in done.ties if t["column"] == "Total rent")
        self.assertTrue(tie["ties"])
        self.assertIn("2–13", tie["rows"], "the rows of the file are named")

    def test_bands_of_days_add_up_to_the_whole(self):
        columns = [Column("Hirer", "copy", "Hirer"), *[Column(n, "work out", "", f"sum of Rent where {w}") for n, w in (("Up to 60", "days <= 60"), ("61-120", "days > 60 and days <= 120"), ("Over 120", "days > 120"))]]
        one = Sheet("Table", columns=columns)
        planner._band_total(one)
        self.assertEqual(one.columns[-1].name, "Total Rent", "a split without its total gets one")
        made, model, _ = self.made(self.hire, one.columns, {"means": "days from Due Date to the period end"}, each="each hirer")
        self.assertEqual(len(model.calls), 1, "only what 'days' counts was asked")
        late = lambda r: (END - r[4]).days if r[4] else None  # noqa: E731
        self.assertAlmostEqual(sum(made.table["61-120"]), sum(r[5] for r in HIRE[1:] if late(r) is not None and 60 < late(r) <= 120))
        self.assertTrue(any("Rows without Due Date: 1." in n for n in made.notes), made.notes)
        self.assertTrue(any("Rows not yet due on 31-03-2026: 1." in n for n in made.notes), made.notes)

    def test_months_stand_in_the_order_of_time(self):
        made, model, _ = self.made(self.hire, [Column("Month", "work out", "", "month of Billed On"), Column("Rent", "work out", "", "sum of Rent for the month")], each="each month", order="Month, ascending")
        self.assertEqual((model.calls, made.faults), ([], []))
        months = [datetime.strptime(m, "%b-%Y") for m in made.table["Month"]]
        self.assertEqual(months, sorted(months))
        self.assertAlmostEqual(sum(made.table["Rent"]), sum(r[5] for r in HIRE[1:]))

    def test_the_largest_with_their_share_of_everything(self):
        made, _, _ = self.made(self.hire, [Column("Bill No", "copy", "Bill No"), Column("Rent", "copy", "Rent"), Column("Share %", "work out", "", "Rent / total of Rent * 100")], order="Rent, highest first", first=3)
        every = [r[5] for r in HIRE[1:]]
        self.assertEqual(list(made.table["Rent"]), sorted(every, reverse=True)[:3])
        self.assertAlmostEqual(made.table["Share %"].iloc[0], max(every) / sum(every) * 100)
        self.assertEqual(made.faults, [])

    def test_entries_made_twice_stand_together_whatever_the_file_calls_the_party(self):
        rows = [["Bill No", "Customer", "Amount"], ["B1", "Asha", 500], ["B2", "Ravi", 500], ["B3", "Asha", 700], ["B4", "Asha", 500], ["B5", None, 900], ["B6", None, 900]]
        sales = Evidence(files(sales=book(Bills=rows)), quick=True)
        columns = [Column(n, "copy", n) for n in rows[0]]
        made, model, _ = self.made(sales, columns, only="same Party and same Amount more than once")
        self.assertEqual((model.calls, made.faults, list(made.table["Bill No"])), ([], [], ["B1", "B4"]))
        self.assertEqual(rules._repeated("same colour and same Amount more than once", {"Customer": "text", "Amount": "number"}), [], "a word that is no column is not passed over")
        added = [*columns[:2], Column("Bill Amount", "work out", "", "sum of Net + Duty for the bill")]
        parts = Evidence(files(sales=book(Bills=[["Bill No", "Customer", "Net", "Duty"], *[[b, c, a - 40, 40] for b, c, a in rows[1:]]])), quick=True)
        made, model, _ = self.made(parts, added, only="same Party and same Amount more than once")
        self.assertEqual((model.calls, made.faults, list(made.table["Bill No"])), ([], [], ["B1", "B4"]))
        self.assertEqual(rules._repeated("same Party and same Amount more than once", {"Party": "text", "Taxable Value": "number", "Bill Total": "number", "Qty": "number"}), ["Party", "Bill Total"])
        made, _, whole = self.made(sales, columns, only="duplicate Bill No")
        self.assertEqual((made.faults, len(made.table)), ([], 0))
        done, wb = self.saved(made, whole)
        self.assertIn("nothing found", paper.reply(done))
        self.assertIn("same Bill No more than once", paper.reply(done))
        self.assertTrue(any("None found" in str(c.value) for row in wb["Table"].iter_rows() for c in row))

    def test_a_difference_waits_for_the_figure_that_is_still_missing(self):
        columns = [Column("Bill No", "copy", "Bill No"), Column("Rent", "copy", "Rent"), Column("Per confirmation", "leave blank"), Column("Difference", "leave blank", "", "Rent - Per confirmation")]
        made, model, whole = self.made(self.hire, columns)
        self.assertEqual((model.calls, made.faults), ([], []))
        done, wb = self.saved(made, whole)
        self.assertRegex(str(wb["Table"].cell(done.placed[0][1].first, 4).value), r'^=IF\(C\d+="","",B\d+ - C\d+\)$')
        self.assertIn("“Difference” works itself out as soon as “Per confirmation” is filled in", paper.reply(done))

    def test_bands_of_days_have_a_total_of_their_own(self):
        columns = [Column("Hirer", "copy", "Hirer"), Column("Rent", "work out", "", "sum of Rent"), Column("0-60 days", "work out", "", "sum of Rent where days <= 60"), Column("Over 60 days", "work out", "", "sum of Rent where days > 60")]
        made, _, whole = self.made(self.hire, columns, {"means": "days from Due Date to the period end"}, each="Hirer")
        done, wb = self.saved(made, whole)
        place = done.placed[0][1]
        self.assertEqual([str(wb["Table"].cell(place.total, c).value or "")[:4] for c in (2, 3, 4)], ["=SUM"] * 3)

    def test_interest_runs_with_the_days_of_each_entry(self):
        rows = [["Party", "Bill Date", "Due Date", "Balance"], ["Asha", datetime(2026, 1, 1), datetime(2026, 1, 30), 36500], ["Asha", datetime(2026, 3, 1), datetime(2026, 4, 30), 73000], ["Ravi", datetime(2025, 3, 1), datetime(2025, 3, 31), 10000], ["Ravi", datetime(2025, 3, 1), None, 5000]]
        dues = Evidence(files(dues=book(Bills=rows)), quick=True)
        for grouped, want in ((True, [36500 * .12 * 60 / 365, 10000 * .12]), (False, [36500 * .12 * 60 / 365, 0, 10000 * .12, None])):          # not due yet: nil; no due date: nobody knows, so blank
            columns = [Column("Party", "copy", "Party"), Column("Balance", "work out" if grouped else "copy", "" if grouped else "Balance", "sum of Balance" if grouped else ""), Column("Interest", "work out", "", "12% of Balance")]
            one = Sheet("Dues", [next(iter(dues.frames))], "Party" if grouped else "", columns)
            whole = Plan("interest at 12%", asks=[], sheets=[one])
            planner._runs_with_time(one, whole, list(dues.frames.values()))
            self.assertIn("overdue days", one.columns[2].rule)
            self.assertIn("12% a year", whole.remarks[0])
            made, _, _ = self.made(dues, one.columns, {"means": "days from Due Date to the period end"}, each=one.each_row)
            self.assertEqual([None if x is None or x != x else round(x, 2) for x in made.table["Interest"]], [None if x is None else round(x, 2) for x in want])
            self.assertEqual(made.faults, [])
            self.assertIn("× 12% × days from Due Date", made.traces["Interest"].text)
            self.assertIn("Rows without Due Date: 1", " ".join(made.notes))

    def test_long_names_of_sheets_are_cut_with_sense(self):
        wb = Workbook()
        for name, short in (("Working paper for trade receivables", "Trade receivables"), ("Items with NRV less than the cost", "Items with NRV below cost"), ("Bank balances", "Bank balances")):
            self.assertEqual(paper._sheet_name(wb, name), short)
        self.assertLessEqual(len(paper._sheet_name(wb, "Statement of every single thing that was ever bought or sold")), 31)

    def test_up_or_down_by_more_than_a_limit(self):
        columns = [Column("Bill No", "copy", "Bill No"), Column("Rent", "copy", "Rent"), Column("Received", "copy", "Received"), Column("Gap %", "work out", "", "(Rent - Received) / Received * 100")]
        for only in ("Gap % > 140 or Gap % < 120", "Gap % > 140% or Gap % < 120%"):
            made, model, _ = self.made(self.hire, columns, only=only)
            want = [r[2] for r in HIRE[1:] if not 120 <= rent(r) / r[6] * 100 <= 140]
            self.assertEqual((model.calls, list(made.table["Bill No"])), ([], want))
        made, _, _ = self.made(self.hire, columns, only="absolute Gap % > 140")
        self.assertEqual(list(made.table["Bill No"]), [r[2] for r in HIRE[1:] if rent(r) / r[6] * 100 > 140])

    def test_a_condition_with_a_date_nobody_named_is_not_taken_as_it_stands(self):
        kinds = next(iter(self.hire.frames.values())).kinds
        f = next(iter(self.hire.frames.values()))
        self.assertIn("2025-03-31", rules.tested("Billed On < 31-03-2025", kinds, f, END.date(), ""), "a year before the period end")
        self.assertEqual(rules.tested("Billed On < 17-08-2025", kinds, f, END.date(), ""), "")
        self.assertIn("2025-08-17", rules.tested("Billed On < 17-08-2025", kinds, f, END.date(), "before 17.08.2025 please"))
        for rule in ("Rent < Received", "Rent is less than Received", "only rows where Rent below Received", "Rent > 1,200", "Site = North", "period_end - Due Date > 90", "Rent between 1000 and 1500"):
            self.assertTrue(rules.tested(rule, kinds, f, END.date(), ""), rule)
        for rule in ("bills that look odd", "Site = West", "Rent < Hirer", "Colour = red"):
            self.assertEqual(rules.tested(rule, kinds, f, END.date(), ""), "", rule)


@pytest.mark.needs("sandbox")
class WhichRowsAreWanted(OnFiles):
    """A condition on a table with one row per customer, written in the ways people and models write it. No model is asked."""
    ROWS = [["Party", "Bill", "Due"], ["Kiran & Co", "K-1", 700000], ["Kiran & Co", "K-2", 600000], ["Lotus", "L-1", 900000], ["Moti", "M-1", 50000], ["Moti", "M-2", 40000]]

    def parties(self, only, columns=(("Party", "copy", "Party"), ("Balance", "copy", "Due"))):
        evidence = Evidence(files(dues=book(Bills=self.ROWS)), quick=True)
        frames = list(evidence.frames.values())
        one = planner.Sheet("Dues", [frames[0].name], "each party", [planner.Column(n, how, rule if how == "copy" else "", rule if how != "copy" else "") for n, how, rule in columns], only)
        return runner.make_sheet(planner.Plan("dues of the parties, 10 lakh", sheets=[one]), one, frames, evidence.files, None, gateway=Scripted())

    def test_a_figure_is_asked_of_the_finished_row_and_not_of_one_bill(self):
        for only in ("Balance > 1000000", "Due > 1000000", "Balance is above 10 lakh", "total Due more than 0.1 crore"):
            made = self.parties(only)
            self.assertIsNotNone(made.table, (only, made.error))
            self.assertEqual((list(made.table["Party"]), list(made.table["Balance"]), made.faults), (["Kiran & Co"], [1300000], []), only)

    def test_names_are_left_out_or_picked_in_any_wording(self):
        for only in ("Party <> 'Lotus'", "Party is not Lotus", "not Lotus", "exclude Lotus", "Party not in (Lotus)", "Party is Moti or Kiran & Co", "Party in ('Kiran & Co', 'Moti')"):
            made = self.parties(only)
            self.assertIsNotNone(made.table, (only, made.error))
            self.assertEqual((sorted(made.table["Party"]), made.faults), (["Kiran & Co", "Moti"], []), only)

    def test_the_oldest_date_of_a_group_is_no_name_of_the_group(self):
        rows = [["Party", "Bill", "Due", "Due Date"], *[[p, b, d, datetime(2025, m, 3)] for (p, b, d), m in zip(self.ROWS[1:], (9, 4, 6, 8, 7))]]
        evidence = Evidence(files(dues=book(Bills=rows)), quick=True)
        frames = list(evidence.frames.values())
        for rule in ("min(Due Date)", "earliest Due Date for the party", "oldest Due Date"):
            one = planner.Sheet("Dues", [frames[0].name], "each party", [planner.Column("Party", "copy", "Party"), planner.Column("Due", "copy", "Due"), planner.Column("Since", "work out", rule=rule)])
            made = runner.make_sheet(planner.Plan("dues", sheets=[one]), one, frames, evidence.files, None, gateway=Scripted())
            self.assertIsNotNone(made.table, (rule, made.error))
            self.assertEqual(([v.month for v in made.table["Since"]], made.faults), ([4, 6, 7], []), rule)

    def test_counts_and_shares_in_the_words_of_a_spreadsheet(self):
        for count, part in (("COUNT(Bill)", "Balance / SUM(Balance) * 100"), ("count of Bill where Party = Party", "Balance as a percentage of the total"), ("number of bills for the party", "percentage of total Balance")):
            made = self.parties("", (("Party", "copy", "Party"), ("Balance", "copy", "Due"), ("Bills", "work out", count), ("Share", "work out", part)))
            self.assertIsNotNone(made.table, (count, part, made.error))
            self.assertEqual(list(made.table["Bills"]), [2, 1, 2])
            self.assertEqual([round(v, 2) for v in made.table["Share"]], [round(v / 22900, 2) for v in (1300000, 900000, 90000)])


class ARuleInWordsBecomesTests(OnFiles):
    RULE = "'Fit' for own cranes and for hired ones that stay 3 months or less; 'Return' for hired ones that stay longer"
    COLUMNS = [Column("Crane", "copy", "Crane"), Column("Class", "work out", "", RULE)]

    @staticmethod
    def line(then, *tests):
        return {"when": [{"what": w, "is": i, **({"value": v} if v is not None else {})} for w, i, v in tests], "then": then}

    def readings(self, *said):
        return {f"row_{n}": {"because": "as the rule says", "is": s} for n, s in enumerate(said, 1)}

    @pytest.mark.needs("sandbox")
    def test_the_tests_are_run_by_the_program_and_read_a_second_time(self):
        right = {"lines": [self.line("Fit", ("Kind", "is one of", ["Own"])), self.line("Return", ("days from the period end to Hired Till", "more than", 92))], "otherwise": "Fit"}
        made, model, _ = self.made(self.cranes, self.COLUMNS, right, self.readings("Fit", "Fit", "Fit", "Return"))
        self.assertEqual(list(made.table["Class"]), ["Fit", "Fit", "Fit", "Return"])
        self.assertEqual(([c.role for c in model.calls], made.faults), (["conditions", "check"], []))

    @pytest.mark.needs("sandbox")
    def test_where_the_readings_do_not_agree_the_row_is_named(self):
        right = {"lines": [self.line("Fit", ("Kind", "is one of", ["Own"]))], "otherwise": "Return"}
        made, _, _ = self.made(self.cranes, self.COLUMNS, right, self.readings("Fit", "Fit", "Fit", "Return"), {"row_3": {"because": "40 days", "is": "Fit"}})
        self.assertTrue(any("C3" in fault and "not certain" in fault for fault in made.faults), made.faults)

    @pytest.mark.needs("sandbox")
    def test_a_test_that_makes_no_sense_is_given_back_once_and_never_run(self):
        odd = {"lines": [self.line("Fit", ("Kind", "is one of", ["Leased"]))], "otherwise": "Return"}
        good = {"lines": [self.line("Fit", ("Kind", "is one of", ["Own"]))], "otherwise": "Return"}
        made, model, _ = self.made(self.cranes, self.COLUMNS, odd, good, self.readings("Fit", "Fit", "Return", "Return"))
        self.assertIn("no row has Leased", model.calls[1].messages[-1]["content"])
        self.assertEqual(list(made.table["Class"]), ["Fit", "Fit", "Return", "Return"])


@pytest.mark.needs("sandbox")
class TheModelWritesAProgram(OnFiles):
    COLUMNS = [Column("Bill No", "copy", "Bill No"), Column("Rent", "copy", "Rent"), Column("Odd", "work out", "", "something no rule covers")]
    GOOD = "```python\ndf['Odd'] = df['Rent'] * 2\nused = df\nout = df\nnotes = ['made by hand']\n```"

    def test_the_error_goes_back_and_the_next_try_counts(self):
        made, model, _ = self.made(self.hire, self.COLUMNS, "```python\ndf['Odd'] = df['Rente'] * 2\nused = df\nout = df\n```", self.GOOD)
        self.assertEqual([c.role for c in model.calls], ["code", "code"])
        self.assertIn("There is no column 'Rente'", model.calls[1].messages[-1]["content"])
        self.assertEqual((made.tries, made.faults, made.notes), (2, [], ["made by hand"]))

    def test_after_the_first_try_and_three_more_it_says_what_failed(self):
        made, model, _ = self.made(self.hire, self.COLUMNS, *["```python\nout = 1 / 0\n```"] * 6)
        self.assertEqual((len(model.calls), made.tries, made.table), (4, 4, None))
        line = paper.open_points(made)[0]
        self.assertIn("could not be made after 4 tries", line)
        self.assertIn("division by zero", line)

    def test_a_typed_figure_is_not_taken(self):
        made, _, _ = self.made(self.hire, self.COLUMNS, *["```python\ndf['Odd'] = 45678.9\nused = df\nout = df\n```"] * 4)
        self.assertTrue(any("45678.9" in fault for fault in made.faults), made.faults)

    def test_rows_typed_into_the_program_are_not_taken(self):
        typed = "```python\ntable_1 = pd.DataFrame({'Bill No': ['H-1', 'H-2', 'H-3'], 'Rent': [10.0, 20.0, 30.0], 'Odd': [1, 2, 3]})\nused = table_1\nout = table_1\n```"
        made, model, _ = self.made(self.hire, self.COLUMNS, *[typed] * 4)
        self.assertIsNone(made.table)
        self.assertIn("never type its values", model.calls[1].messages[-1]["content"])

    def test_a_figure_that_cannot_be_found_again_is_said(self):
        made, _, _ = self.made(self.hire, self.COLUMNS, *["```python\ndf['Odd'] = np.sin(df['Rent']) * 777 + np.arange(len(df)) ** 3\nused = df\nout = df\n```"] * 4)
        self.assertTrue(any("Odd" in fault for fault in made.faults), made.faults)

    def test_no_model_no_table_and_the_reason(self):
        made, _, _ = self.made(self.hire, self.COLUMNS, GatewayError("the local model is not running"))
        self.assertIn("the local model is not running", paper.open_points(made)[0])

    def test_stop_is_heeded(self):
        frames = list(self.hire.frames.values())
        one = Sheet("Table", tables=[frames[0].name], columns=self.COLUMNS)
        with self.assertRaises(runner.Stopped):
            runner.make_sheet(Plan("x", sheets=[one]), one, frames, self.hire.files, None, gateway=Scripted(self.GOOD), stopped=lambda: True)


@pytest.mark.needs("sandbox")
class TheSandbox(unittest.TestCase):
    def run_in_it(self, code, seconds=20):
        folder = Path(tempfile.mkdtemp()).resolve()
        for name in ("input", "output"):
            (folder / name).mkdir()
        (folder / "input" / "a.txt").write_text("hello")
        (folder / "p.py").write_text(code)
        return (*sandbox.run("p.py", folder, seconds=seconds), folder)

    def test_it_reads_what_was_given_and_writes_only_into_the_output_folder(self):
        ok, said, folder = self.run_in_it("import pandas, openpyxl\nopen('output/b.txt', 'w').write(open('input/a.txt').read())")
        self.assertTrue(ok, said)
        self.assertEqual((folder / "output" / "b.txt").read_text(), "hello")

    def test_everything_else_is_refused(self):
        beside = Path(tempfile.mkdtemp()).resolve() / "secret.txt"
        beside.write_text("kept away")
        project = Path(__file__).resolve().parent.parent / "pyproject.toml"
        self.assertTrue(project.exists())
        tries = {"write beside the output": "open('x.txt', 'w')", "write into the input": "open('input/a.txt', 'w')", "read another file": f"open({str(beside)!r}).read()", "read the project": f"open({str(project)!r}).read()",
                 "network": "import socket; socket.create_connection(('1.1.1.1', 53), 3)", "this computer": "import socket; socket.create_connection(('127.0.0.1', 11434), 3)", "names": "import socket; socket.gethostbyname('example.com')",
                 "another program": "import subprocess; subprocess.run(['/bin/ls'], check=True)", "a shell": "import os; assert os.system('ls') == 0"}
        for name, code in tries.items():
            ok, said, folder = self.run_in_it(code)
            self.assertFalse(ok, name)
            self.assertNotIn("kept away", said)
            self.assertEqual((folder / "input" / "a.txt").read_text(), "hello", name)

    def test_it_is_stopped_after_a_time(self):
        self.assertEqual(sandbox.SECONDS, 120)
        ok, said, _ = self.run_in_it("while True: pass", 1)
        self.assertFalse(ok)
        self.assertRegex(said, "second")


@pytest.mark.needs("sandbox")
class ACustomTableInTheChat(InTheChat):
    WORDS = "truck wise freight ka hisaab banao, header green"

    def plan_of(self, *columns, **more):
        return plan(wants="Freight by truck", asks=[ask("truck wise freight ka hisaab banao"), ask("header green")], sheets=[sheet(columns=columns, each_row="each truck", **more)],
                    looks=[{"words": "header green", "part": "header", "do": "fill", "value": "green", "at": ""}])

    def test_the_table_is_made_tied_and_dressed(self):
        final, model = self.say(self.WORDS, self.plan_of(column("Truck", "copy", "Truck"), column("Freight", rule="sum of Freight for the truck")), names=("trips.xlsx",))
        self.assertEqual((final["status"], len(model.calls)), ("COMPLETED", 1), final["content"])
        self.assertIn("agrees with “Freight” in trips.xlsx", final["content"])
        wb = self.workbook(final)
        self.assertEqual(fills(wb["Freight by truck"]), {GREEN})
        self.assertIn("Checks", wb.sheetnames)

    def test_a_table_that_fails_is_partial_and_says_so_first(self):
        final, model = self.say(self.WORDS, self.plan_of(column("Truck", "copy", "Truck"), column("Wear", rule="how worn the truck is")), *["```python\nout = 1 / 0\n```"] * 4, names=("trips.xlsx",))
        self.assertEqual((final["status"], len(model.calls)), ("PARTIAL", 5))
        self.assertTrue(final["content"].startswith("**Not finished"), final["content"][:200])
        self.assertIn("4 tries", final["content"].split("\n\n")[0])
        self.assertFalse([a for a in final.get("artifacts") or [] if a["status"] == "READY"])

    def test_a_column_the_files_do_not_hold_is_left_blank_and_named(self):
        final, _ = self.say(self.WORDS + " aur confirmation ka column", self.plan_of(column("Truck", "copy", "Truck"), column("Freight", rule="sum of Freight for the truck"), column("Confirmation", "leave blank")), names=("trips.xlsx",))
        self.assertIn("Left blank for you to fill in, because the files do not hold it: Confirmation", final["content"])
        ws = self.workbook(final)["Freight by truck"]
        head = next(c for row in ws.iter_rows() for c in row if c.value == "Confirmation")
        self.assertEqual({ws.cell(head.row + n, head.column).value for n in range(1, 4)}, {None})


for _name in [n for n in dir(InTheChat) if n.startswith("test_")]:      # the planner's own tests run in test_planner.py
    setattr(ACustomTableInTheChat, _name, None)
del InTheChat, _name

if __name__ == "__main__":
    unittest.main()
