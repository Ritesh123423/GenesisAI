"""When a reply may say Completed: a day the request names has limited the rows, "No" and "-" are read as answers, and a figure nobody could
work out is blank and named. The model is scripted and makes the very mistakes the program has to catch. Files, names and words are made up."""

import sys
import tempfile
import unittest
from datetime import date, datetime as D
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
import test_phase_a as base  # noqa: E402
import test_planner  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from test_checks_and_status import book  # noqa: E402
from test_planner import Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.data.values import classify, is_blank  # noqa: E402
from audit_agent.genesis import blanks, checker, paper, planner, rules, runner, when  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.genesis.planner import Ask, Column, Plan, Sheet  # noqa: E402

END = date(2026, 3, 31)
# the passes of a factory gate: one came back, one is still out, one says No, one has a dash
GATE = [["Gate Pass", "Carried By", "Out On", "Back On", "Weight"], ["GP-1", "Om", D(2026, 2, 10), D(2026, 3, 2), 10], ["GP-2", "Pal", D(2026, 3, 31), None, 20], ["GP-3", "Qadir", D(2026, 4, 1), D(2026, 4, 9), 30],
        ["GP-4", "Ria", D(2026, 5, 6), "No", 40], ["GP-5", "Sen", D(2026, 5, 7), "-", 50]]
# the machines of a hospital: what was checked, and what the service cost in two years
WARD = [["Machine", "Ward", "Checked", "Service 2025", "Service 2026"], ["Monitor", "ICU", "Yes", 1000, 1500], ["Pump", "ICU", "No", 800, 700], ["Scanner", "Ground", "No", 9000, 12000], ["Lamp", "Theatre", None, 300, 300],
        ["Bed", "First", "-", 400, 650]]


def says(text, ends=END):
    return [(str(s.first or ""), str(s.last or ""), s.outside) for s in when.read(text, ends)]


class DaysAreReadWithoutTheModel(unittest.TestCase):
    def test_one_limit_in_many_words(self):
        after, before = ("2026-04-01", "", False), ("", "2026-03-30", False)
        for text in ("passes after 31.03.2026", "31.03.2026 ke baad ke pass", "31/3/26 k baad wale", "passes later than 31st March 2026", "31 मार्च 2026 के बाद के पास", "aftr 31-03-2026", "post 31 Mar 2026", "passes from 1 April 2026 onwards",
                     "since 1 April 2026", "April 2026 onwards", "not before 01/04/2026"):
            self.assertEqual(says(text), [after], text)
        for text in ("passes before 31.03.2026", "31-3-2026 se pehle ke", "prior to 31 March 2026", "31 मार्च 2026 से पहले", "earlier than 2026-03-31"):
            self.assertEqual(says(text), [before], text)
        for text in ("till 31 March 2026", "31.03.2026 tak", "upto 31/03/2026", "on or before 31 March 2026", "31 मार्च 2026 तक", "not after 31.03.2026"):
            self.assertEqual(says(text), [("", "2026-03-31", False)], text)

    def test_stretches_months_and_years(self):
        for text, first, last in (("between 5 January 2026 and 20 February 2026", "2026-01-05", "2026-02-20"), ("5/1/2026 se 20/2/2026 tak", "2026-01-05", "2026-02-20"), ("5 jan aur 20 feb 2026 ke beech", "2026-01-05", "2026-02-20"),
                                  ("between 1 and 5 March 2026", "2026-03-01", "2026-03-05"), ("in March 2026", "2026-03-01", "2026-03-31"), ("March 2026 mein", "2026-03-01", "2026-03-31"), ("April bills", "2025-04-01", "2025-04-30"),
                                  ("dated 7 March 2026", "2026-03-07", "2026-03-07"), ("for FY 2025-26", "2025-04-01", "2026-03-31"), ("in Q1", "2025-04-01", "2025-06-30"), ("वित्त वर्ष 2025-26 में", "2025-04-01", "2026-03-31")):
            self.assertEqual(says(text), [(first, last, False)], text)
        self.assertEqual(says("everything except March 2026"), [("2026-03-01", "2026-03-31", True)])

    def test_what_only_looks_like_a_day(self):
        for text in ("may you list the passes", "invoice ABC/25-26/0417", "ageing 0-30, 31-60 and 61-90 days", "amount above 2,025.10", "top 5 parties", "show column 3 and 4"):
            self.assertEqual(says(text), [], text)


class OnMadeUpFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gate, cls.ward = (Evidence(files(register=book(Sheet=rows)), quick=True) for rows in (GATE, WARD))

    def planned(self, request, of=None, only="", columns=None, asks=(), ends=END):
        """A plan as the model gave it, after the program has gone over it."""
        frames = list((of or self.gate).frames.values())
        first = next(iter(frames[0].kinds))
        one = Sheet("List", [frames[0].name], "", columns or [Column(first, "copy", first)], only)
        whole = Plan(request, asks=[Ask(a, a) for a in asks], days=[request], sheets=[one])
        planner._not_done(one, whole, frames)
        blanks.no_is_a_word(one, whole, frames)
        when.into(one, whole, frames, ends)
        return one, whole, frames

    def rows(self, request, of=None, only="", **more):
        one, _, frames = self.planned(request, of, only, **more)
        return list(range(len(frames[0].df))) if not one.only else rules.rows_met(one.only, frames[0], END, request)

    def made(self, whole, frames, *answers, of=None, ends=END):
        return runner.make_sheet(whole, whole.sheets[0], frames, (of or self.gate).files, ends, gateway=Scripted(*answers), engagement_id="t")


class TheDaysLimitTheRows(OnMadeUpFiles):
    def test_the_condition_is_put_in_when_the_model_left_it_out(self):
        for request, want in (("list the gate passes issued after 31.03.2026", [2, 3, 4]), ("31.03.2026 ke baad ke gate pass", [2, 3, 4]), ("passes before 1 March 2026", [0]), ("passes in April 2026", [2]),
                              ("passes for April and May 2026", [2, 3, 4]), ("passes till 31 March 2026", [0, 1]), ("passes except April 2026", [0, 1, 3, 4]), ("passes between 1 March 2026 and 30 April 2026", [1, 2]),
                              ("passes for FY 2025-26", [0, 1])):
            self.assertEqual(self.rows(request), want, request)

    def test_a_wrong_day_of_the_model_is_replaced_and_its_other_condition_stays(self):
        self.assertEqual(self.rows("passes after 31.03.2026", only="Out On > 01-05-2026"), [2, 3, 4])
        self.assertEqual(self.rows("passes over 35 kg since 1 April 2026", only="Weight > 35"), [3, 4])

    def test_the_date_that_is_meant_is_the_one_the_words_name(self):
        one, _, _ = self.planned("passes that came back before 5 April 2026")
        self.assertEqual(one.only, "Back On < 05-04-2026")
        one, _, _ = self.planned("passes that went out before 5 April 2026")
        self.assertEqual(one.only, "Out On < 05-04-2026")

    def test_rows_without_a_date_are_named(self):
        _, whole, _ = self.planned("passes that came back before 5 April 2026")
        self.assertIn("3 rows", " ".join(whole.remarks))

    def test_an_event_the_file_has_no_date_for_is_not_answered_with_another_date(self):
        _, whole, _ = self.planned("passes approved after 31.03.2026")
        self.assertEqual(whole.sheets[0].only, "")

    def test_a_follow_up_changes_the_days(self):
        self.assertEqual(when.follow(["passes after 31.03.2026"], "only till 30 April 2026", END), ["passes after 31.03.2026", "only till 30 April 2026"])
        self.assertEqual(when.follow(["passes in March 2026"], "April 2026 ka dikhao", END), ["April 2026 ka dikhao"])
        self.assertEqual(when.follow(["passes in March 2026"], "make the header blue", END), ["passes in March 2026"])


@pytest.mark.needs("sandbox")
class TheFinishedRowsAreHeldAgainstTheDays(OnMadeUpFiles):
    def test_rows_outside_the_days_refuse_completed(self):
        one, whole, frames = self.planned("passes after 31.03.2026", columns=[Column("Gate Pass", "copy", "Gate Pass"), Column("Out On", "copy", "Out On")])
        good = self.made(whole, frames)
        self.assertEqual((len(good.table), checker.refused(good, whole, END, frames, [])), (3, []))
        one.only = ""                                         # as if the condition had got lost on the way
        bad = self.made(whole, frames)
        self.assertEqual(len(bad.table), 5)
        self.assertIn("the condition “after 31.03.2026” was not applied", " ".join(checker.refused(bad, whole, END, frames, [])))

    def test_a_day_of_an_event_the_file_has_no_date_for_is_named_as_lost(self):
        _, whole, frames = self.planned("passes approved after 31.03.2026")
        lost = when.kept(self.made(whole, frames), whole, END, frames)
        self.assertEqual(len(lost), 1)
        self.assertIn("“after 31.03.2026” was not applied", lost[0])

    def test_a_day_that_is_marked_and_not_filtered_is_kept(self):
        _, whole, frames = self.planned("mark each pass that is after 31.03.2026", columns=[Column("Gate Pass", "copy", "Gate Pass"), Column("After year end", "work out", "", "Yes if Out On > 31-03-2026 otherwise No")])
        made = self.made(whole, frames)
        self.assertEqual(list(made.table["After year end"]), ["No", "No", "Yes", "Yes", "Yes"])
        self.assertEqual(when.kept(made, whole, END, frames), [])


class NoIsAnAnswer(OnMadeUpFiles):
    def test_what_is_not_done_is_found_where_the_file_says_so(self):
        for request in ("machines not checked", "jo machine check nahi hui", "machines that are not checked yet"):
            one, _, _ = self.planned(request, self.ward, only="Checked is blank", asks=[request])
            self.assertEqual(rules.rows_met(one.only, next(iter(self.ward.frames.values())), END, request), [1, 2, 3, 4], (request, one.only))

    def test_blank_means_empty_when_the_user_says_blank(self):
        one, whole, frames = self.planned("machines where Checked is blank", self.ward, only="Checked is blank")
        self.assertEqual(rules.rows_met(one.only, frames[0], END, whole.request), [3])
        self.assertIn("say “No”", " ".join(whole.remarks))

    def test_a_condition_on_the_word_no_takes_the_empty_cells_too_and_says_so(self):
        for only in ("Checked = 'No'", "Checked is No", "Checked in ('No', '-')", "Checked = 'No' or Checked = '-'"):
            one, whole, frames = self.planned("which machines were not checked?", self.ward, only=only)
            self.assertEqual(rules.rows_met(one.only, frames[0], END, whole.request), [1, 2, 3, 4], only)
            self.assertIn("in the table too", " ".join(whole.remarks))
        one, whole, frames = self.planned("which ICU machines were not checked?", self.ward, only="Ward = 'ICU' and Checked = 'No'")
        self.assertEqual(rules.rows_met(one.only, frames[0], END, whole.request), [1])
        one, whole, frames = self.planned("machines where Checked says No", self.ward, only="Checked = 'No'")
        self.assertEqual((rules.rows_met(one.only, frames[0], END, whole.request), "not in the table" in " ".join(whole.remarks)), ([1, 2], True))

    def test_the_checker_refuses_a_table_that_passes_over_the_empty_cells(self):
        _, whole, frames = self.planned("which machines were not checked?", self.ward)
        whole.sheets[0].only = "Checked = 'No'"
        made = runner.Made(whole.sheets[0], frames=frames, main=frames[0])
        self.assertIn("leaves out 2 rows", " ".join(blanks.looked_past(made, whole)))

    def test_no_in_a_column_of_dates_is_kept(self):
        f = next(iter(self.gate.frames.values()))
        self.assertEqual(f.kinds["Back On"], "date")
        self.assertEqual(blanks.gaps(f, "Back On"), [1])
        self.assertEqual(blanks.lacking(f, "Back On"), [1, 3, 4])
        self.assertEqual(self.rows("passes not back yet", only="Back On is blank", asks=["passes not back yet"]), [1, 3, 4])

    def test_a_dash_among_figures_is_nil_until_the_user_calls_it_blank(self):
        rows = [["Plot", "Rent"], ["P1", 500], ["P2", "-"], ["P3", 700], ["P4", 900]]
        for request, empty in (("list the plots", []), ("list the plots, treat - as blank", [1])):
            f = next(iter(Evidence(files(plots=book(S=rows)), quick=True).frames.values()))
            blanks.dashes([f], request)
            self.assertEqual(blanks.gaps(f, "Rent"), empty, request)

    def test_the_older_engine_agrees(self):
        self.assertEqual([is_blank(v) for v in ("-", "NA", "No", "Nil", "", "  ", None, 0)], [False] * 4 + [True] * 3 + [False])
        self.assertEqual(classify("-")[0], "empty")            # no figure, though the cell is filled

    @pytest.mark.needs("sandbox")
    def test_a_copied_column_says_what_the_file_says(self):
        _, whole, frames = self.planned("list the passes", columns=[Column("Gate Pass", "copy", "Gate Pass"), Column("Back On", "copy", "Back On")])
        done = paper.write(Path(tempfile.mkdtemp()) / "out.xlsx", whole, [self.made(whole, frames)])
        self.assertEqual(paper.verify(done), [])
        rows = {r[0]: r[1] for r in load_workbook(done.path)["List"].iter_rows(values_only=True)}
        self.assertEqual((rows["GP-2"], rows["GP-4"], rows["GP-5"]), (None, "No", "-"))


@pytest.mark.needs("sandbox")
class AFigureNobodyWorkedOutIsNoNil(OnMadeUpFiles):
    def program(self, wear):
        return f"```python\ndf = table_1.copy()\ndf['Wear'] = {wear}\nused = df\nout = df[['Machine', 'Wear']]\nnotes = []\n```"

    def test_a_column_of_nils_is_emptied_and_named(self):
        columns = [Column("Machine", "copy", "Machine"), Column("Wear", "work out", "", "the wear of the machine by its hours of use")]
        _, whole, frames = self.planned("list the machines with their wear", self.ward, columns=columns)
        made = self.made(whole, frames, *[self.program("0")] * 6, of=self.ward)
        self.assertTrue(made.table["Wear"].isna().all(), list(made.table["Wear"]))
        self.assertIn("“Wear” in “List” was not worked out and is left blank", " ".join(paper.open_points(made)))
        done = paper.write(Path(tempfile.mkdtemp()) / "out.xlsx", whole, [made])
        text = " ".join(str(v) for ws in load_workbook(done.path) for r in ws.iter_rows(values_only=True) for v in r if v is not None)
        self.assertIn("Not worked out", text)

    def test_a_figure_is_not_made_from_something_else_when_its_inputs_are_missing(self):
        columns = [Column("Machine", "copy", "Machine"), Column("Wear", "work out", "", "Purchase Price / Useful Life")]
        _, whole, frames = self.planned("list the machines with their wear", self.ward, columns=columns)
        made = self.made(whole, frames, *[self.program("df['Service 2026'] - df['Service 2025']")] * 6, of=self.ward)
        self.assertTrue(made.table["Wear"].isna().all())
        said = " ".join(paper.open_points(made))
        self.assertIn("not worked out", said)
        self.assertIn("Purchase Price and Useful Life", said)

    def test_a_way_of_working_out_that_nobody_gave_is_named_and_not_completed(self):
        columns = [Column("Machine", "copy", "Machine"), Column("Wear", "work out", "", "the wear of the machine")]
        _, whole, frames = self.planned("list the machines with their wear", self.ward, columns=columns)
        made = self.made(whole, frames, *[self.program("df['Service 2026'] - df['Service 2025']")] * 6, of=self.ward)
        self.assertIn("please confirm", " ".join(checker.refused(made, whole, END, frames, [])))

    def test_a_difference_that_is_nil_stays_nil(self):
        columns = [Column("Machine", "copy", "Machine"), Column("Increase", "work out", "", "Service 2026 - Service 2025")]
        _, whole, frames = self.planned("increase in the service cost of each machine", self.ward, columns=columns)
        made = self.made(whole, frames, of=self.ward)
        self.assertEqual((list(made.table["Increase"]), made.faults, made.unworked), ([500, -100, 3000, 0, 250], [], {}))

    def test_a_row_that_lacks_what_the_rule_needs_is_blank_and_makes_the_paper_partial(self):
        columns = [Column("Gate Pass", "copy", "Gate Pass"), Column("Days out", "work out", "", "days from Out On to Back On")]
        _, whole, frames = self.planned("days each pass was out", columns=columns)
        made = self.made(whole, frames)
        got = [None if v is None or v != v else v for v in made.table["Days out"]]
        self.assertEqual(got, [20, None, 8, None, None])


class InTheChat(base.PhaseAServer):
    say, workbook = test_planner.InTheChat.say, test_planner.InTheChat.workbook

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids = {"gate.xlsx": cls.upload("gate.xlsx", book(Register=GATE)), "ward.xlsx": cls.upload("ward.xlsx", book(Machines=WARD))}

    def listed(self, words, *names, of="Gate Pass", only=""):
        return plan(asks=[ask(words)], sheets=[sheet("Passes", columns=[column(n, "copy", n) for n in (of, *names)], only=only)])

    @pytest.mark.needs("sandbox")
    def test_the_rows_are_limited_and_only_then_is_it_completed(self):
        for words in ("gate passes issued after 31.03.2026", "31.03.2026 ke baad ke gate pass ki list do"):
            final, _ = self.say(words, self.listed(words, "Out On", "Weight"), names=("gate.xlsx",))
            self.assertEqual(final["status"], "COMPLETED", final["content"])
            got = [r[0] for ws in self.workbook(final) for r in ws.iter_rows(values_only=True) if str(r[0]).startswith("GP-")]
            self.assertEqual(sorted(set(got)), ["GP-3", "GP-4", "GP-5"], words)

    @pytest.mark.needs("sandbox")
    def test_a_day_nothing_in_the_file_answers_makes_it_partial_and_is_named(self):
        words = "list the machines bought after 31.03.2026"
        final, _ = self.say(words, self.listed(words, "Ward", of="Machine"), names=("ward.xlsx",))
        self.assertEqual(final["status"], "PARTIAL", final["content"])
        self.assertIn("after 31.03.2026", final["content"].split("\n\n")[0])

    @pytest.mark.needs("sandbox")
    def test_machines_that_say_no_are_not_checked(self):
        words = "machines not checked"
        final, _ = self.say(words, self.listed(words, "Ward", "Checked", of="Machine", only="Checked is blank"), names=("ward.xlsx",))
        got = {r[0] for ws in self.workbook(final) for r in ws.iter_rows(values_only=True)}
        self.assertTrue({"Pump", "Scanner", "Lamp", "Bed"} <= got, got)
        self.assertNotIn("Monitor", got)


if __name__ == "__main__":
    unittest.main()
