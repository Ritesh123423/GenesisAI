"""What once let a wrong reply say Completed: a total read as a date, a removal read the wrong way round, a figure without its own condition,
an empty list, and an open point that the next message made everybody forget. The files are made up, the model is scripted, and what the local
model makes of a sentence is a recorded answer of that model (tests/conftest.py)."""

import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
from conftest import asks_the_model  # noqa: E402
from test_checks_and_status import book  # noqa: E402
from test_planner import InTheChat, Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.agent import completion  # noqa: E402
from audit_agent.genesis import amend, checker, followup, intent, planner, recount, removal, runner, when  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.genesis.gateway import Gateway  # noqa: E402

D, END = dt.date, dt.date(2026, 3, 31)
# the berths of a harbour: 1, 4 and 6 are of trawlers, 2 and 7 carry no insurance; 3 and 5 are the same boat and fee under two slips
BERTHS = [["Slip No", "Moored On", "Owner", "Vessel", "Fee", "Insured"], ["S-11", D(2026, 1, 8), "Farida Naval", "Trawler", 1200, "Yes"], ["S-12", D(2026, 1, 20), "Gopal Lines", "Dinghy", 300, "No"],
          ["S-13", D(2026, 2, 2), "Hema Marine", "Ferry", 4500, "Yes"], ["S-14", D(2026, 2, 14), "Gopal Lines", "Trawler", 900, "Yes"], ["S-15", D(2026, 2, 25), "Hema Marine", "Ferry", 4500, "Yes"],
          ["S-16", D(2026, 3, 3), "Farida Naval", "Trawler", 2600, "Yes"], ["S-17", D(2026, 3, 19), "Indu Cruises", "Dinghy", 700, "No"]]
# the same crane hire was paid on two bills, B-71 and B-74; B-72 and B-73 are two parties with one amount
PAYOUTS = [["Bill No", "Party", "Paid On", "Amount"], ["B-71", "Jhelum Cranes", D(2026, 1, 12), 8800], ["B-72", "Kosi Ropes", D(2026, 1, 15), 2100], ["B-73", "Lohit Paints", D(2026, 2, 4), 2100],
           ["B-74", "Jhelum Cranes", D(2026, 3, 9), 8800], ["B-75", "Kosi Ropes", D(2026, 3, 11), 640]]
SLIPS = (column("Slip No", "copy", "Slip No"), column("Owner", "copy", "Owner"), column("Vessel", "copy", "Vessel"), column("Fee", "copy", "Fee"))


class OnTheHarbour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.of = Evidence(files(berths=book(Berths=BERTHS)), quick=True)
        cls.f = next(iter(cls.of.frames.values()))

    def planned(self, request, *sheets, may_ask=False, **more):
        return planner.make(request, self.of, gateway=Scripted(*[plan(asks=[ask(request)], sheets=list(sheets), **more)] * 2), may_ask=may_ask)

    def made(self, whole, shown, n=0):
        return runner.make_sheet(whole, whole.sheets[n], shown, self.of.files, END, gateway=Scripted(), engagement_id="t")

    def refused(self, whole, shown, n=0):
        return " ".join(checker.refused(self.made(whole, shown, n), whole, END, shown))

    def gone(self, text, later=False):
        """The slips a sentence takes out, counted from 1; None when it takes out none."""
        text = when.plain(text)
        intent.hear(text, None, later=later)
        found = [r for p in removal.phrases(text, later) if (r := removal.read(p, self.f, END)) is not None and not r.why]
        return sorted(n + 1 for n in set().union(*(removal.rows(r.lines, self.f, END) for r in found))) if found else None


class ATotalIsNoDate(unittest.TestCase):
    def read(self, text):
        return [(str(s.first), str(s.last)) for s in when.read(text, END)], when.loosely(text)

    def test_an_amount_of_a_quarter_is_an_amount(self):
        for text in ("quarter total for each dock", "dock wise Q1 total and Q2 total", "sum of the second quarter by owner", "har dock ka quarter total do", "last quarter total"):
            self.assertEqual(self.read(text), ([], ""), text)

    def test_a_month_or_a_quarter_with_its_year_is_a_date(self):
        for text, first, last in (("total fee of Q3 2025-26", "2025-10-01", "2025-12-31"), ("sum of the fees of February 2026", "2026-02-01", "2026-02-28"), ("fees before 3 March 2026, with a total", "None", "2026-03-02")):
            self.assertEqual(self.read(text)[0], [(first, last)], text)


class ARemovalIsReadFromTheSentence(OnTheHarbour):
    def test_in_english_and_hindi_and_any_spelling(self):
        for text in ("list the slips and get rid of the trawlers", "trawlers ko chhod ke baki sab dikhao", "trawler wale mat dena", "slips ki list do par trawlers nahi chaiye", "every slip minus the trawlers", "Trawler को छोड़कर बाकी सब दिखाओ"):
            self.assertEqual(self.gone(text), [1, 4, 6], text)

    def test_what_is_to_be_shown_is_not_taken_out(self):
        for text in ("list the trawlers", "sirf trawlers dikhao", "trawler wale slips ki list do", "only trawlers please"):
            self.assertIsNone(self.gone(text), text)


class OneQuestionWhenItCanMeanTwoThings(OnTheHarbour):
    def test_the_verb_that_means_both_is_asked_about_once(self):
        request = "slips ki list do, trawler wale nikal do"
        whole, _ = self.planned(request, sheet("Slips", SLIPS), may_ask=True)
        self.assertEqual(whole.asked.get("options"), [removal.TAKE_OUT, removal.SHOW_ONLY])
        self.assertIn("trawler", whole.question.casefold())
        whole, shown = self.planned(request, sheet("Slips", SLIPS))
        self.assertTrue(self.refused(whole, shown), "without an answer it is not Completed")

    def test_a_pronoun_alone_is_asked_about(self):
        whole, _ = self.planned("slips ki list do aur unhe hata do", sheet("Slips", SLIPS), may_ask=True)
        self.assertEqual((bool(whole.question), whole.asked.get("options")), (True, []))

    def test_a_clear_one_is_not(self):
        for text in ("list the slips without the trawlers", "list the slips above 1,000"):
            self.assertFalse(self.planned(text, sheet("Slips", SLIPS), may_ask=True)[0].asked, text)


@pytest.mark.needs("sandbox")
class EveryAmountHasItsOwnCondition(OnTheHarbour):
    COLUMNS = (column("Owner", "copy", "Owner"), column("Total fee", rule="sum of Fee"), column("Insured fee", rule="sum of Fee"))

    def test_a_figure_named_after_a_class_holds_only_that_class(self):
        whole, shown = self.planned("owner wise total fee and insured fee", sheet("Owners", self.COLUMNS, each_row="each Owner"))
        self.assertEqual(whole.sheets[0].columns[2].rule, "sum of Fee where Insured = 'Yes'")
        made = self.made(whole, shown)
        self.assertEqual(made.table.set_index("Owner")["Insured fee"].to_dict(), {"Farida Naval": 3800, "Gopal Lines": 900, "Hema Marine": 9000, "Indu Cruises": 0})
        self.assertEqual(checker.refused(made, whole, END, shown), [])

    def test_a_figure_under_another_condition_refuses_completed(self):
        whole, shown = self.planned("owner wise total fee and insured fee", sheet("Owners", self.COLUMNS, each_row="each Owner"))
        made = self.made(whole, shown)
        made.table.loc[made.table["Owner"] == "Gopal Lines", "Insured fee"] = 1200      # all of it, as a program that forgot the condition gives it
        told = " ".join(checker.refused(made, whole, END, shown))
        self.assertIn("“Insured fee” in “Owners” does not agree with your file in 1 of 4 rows", told)
        self.assertIn("for Gopal Lines the table shows 1200", told)

    def test_a_listed_figure_as_well(self):
        columns = (*SLIPS[:3], column("Fee", "copy", "Fee"), column("Trawler fee", rule="if Vessel = 'Trawler' then Fee else 0"))
        whole, shown = self.planned("list the slips with fee and trawler fee", sheet("Slips", columns))
        made = self.made(whole, shown)
        self.assertEqual((list(made.table["Trawler fee"]), recount.differences(made, END, shown)), ([1200, 0, 0, 900, 0, 2600, 0], []))
        made.table["Trawler fee"] = made.table["Fee"]
        self.assertIn("in 4 of 7 rows", " ".join(recount.differences(made, END, shown)))


@pytest.mark.needs("sandbox")
class AnEmptyListIsAQuestion(OnTheHarbour):
    def test_when_nothing_meets_the_condition(self):
        whole, shown = self.planned("list the slips with a fee above 9,000", sheet("Slips", SLIPS, only="Fee > 9000"))
        told = self.refused(whole, shown)
        self.assertIn("none of the 7 rows of", told)
        self.assertTrue(told.rstrip().endswith("?"), told)

    def test_when_everything_was_taken_out(self):
        whole, shown = self.planned("list the slips, leave out those below 5,000", sheet("Slips", SLIPS))
        told = self.refused(whole, shown)
        self.assertIn("none of the 7 rows of", told)
        self.assertIn("which rows should stay?", told)

    def test_a_form_to_be_filled_in_may_be_empty(self):
        form = planner.Sheet("Form", tables=[self.f.name], columns=[planner.Column("Date", "leave blank"), planner.Column("Seen by", "leave blank")])
        made = runner.Made(form, main=self.f)
        made.table = self.f.df.iloc[:0]
        self.assertEqual(checker.nothing_left(made, planner.Plan("an empty form for the inspection"), [self.f]), [])


class WhatIsOpenStaysOpen(unittest.TestCase):
    POINT = "“Slips” holds no column “Anchor weight”, which you asked for"

    def after(self, session, prompt, *, about="W1", again=False, faults=(), vouched="done"):
        work = completion.Work(request=prompt, vouched=vouched, faults=list(faults))
        others = completion.carry(session, work, prompt, about, again)
        settled = completion.with_others(completion.settle({"status": "COMPLETED", "content": "Done."}, work, files=True), others)
        completion.keep(session, settled, work, about)
        return settled

    def test_the_next_message_does_not_hide_it(self):
        session = {}
        self.assertEqual(self.after(session, "list the slips with anchor weight", faults=[self.POINT])["status"], "PARTIAL")
        again = self.after(session, "make the header green")
        self.assertEqual(again["status"], "PARTIAL")
        self.assertIn("Anchor weight", again["content"])
        self.assertEqual(self.after(session, "and now in bold")["status"], "PARTIAL", "it is carried on and on")
        self.assertEqual(len(session["open_points"]), 1, "and it is kept once")

    def test_it_ends_when_it_is_done_or_let_go(self):
        for words in ("leave the anchor weight column blank", "forget it"):
            session = {}
            self.after(session, "list the slips with anchor weight", faults=[self.POINT])
            self.assertEqual((self.after(session, words)["status"], session["open_points"]), ("COMPLETED", []), words)

    def test_new_work_names_it_and_keeps_its_own_status(self):
        session = {}
        self.after(session, "list the slips with anchor weight", faults=[self.POINT])
        other = self.after(session, "check the payroll", about="W2")
        self.assertEqual(other["status"], "COMPLETED")
        self.assertIn("Still open from your earlier messages", other["content"])

    def test_an_undo_brings_back_what_was_open_then(self):
        session = {}
        self.after(session, "list the slips with anchor weight", faults=[self.POINT])
        completion.changed(session)
        self.after(session, "leave the anchor weight column blank")
        completion.undone(session)
        self.assertEqual([p["text"] for p in session["open_points"]], [self.POINT])


@pytest.mark.needs("sandbox")
class OnTheHarbourInTheChat(InTheChat):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids |= {"berths.xlsx": cls.upload("berths.xlsx", book(Berths=BERTHS)), "payouts.xlsx": cls.upload("payouts.xlsx", book(Payouts=PAYOUTS))}

    def listed(self, words, **more):
        return plan(wants="A list of slips", asks=[ask(words)], sheets=[sheet("Slips", SLIPS, **more)])

    def slips(self, final):
        return [r[0] for r in self.workbook(final)["Slips"].iter_rows(values_only=True) if str(r[0]).startswith("S-")]

    def then(self, words, *answers, session):
        model = Scripted(*answers)
        with mock.patch.object(followup, "Gateway", lambda: model), mock.patch.object(amend, "Gateway", lambda: model), mock.patch.object(planner, "Gateway", lambda: model):
            return self.say(words, session=session)[0]

    def test_the_question_and_both_of_its_answers(self):
        words = "slips ki list do, trawler wale nikal do"
        for answer, want in ((removal.TAKE_OUT, ["S-12", "S-13", "S-15", "S-17"]), (removal.SHOW_ONLY, ["S-11", "S-14", "S-16"])):
            first, model = self.say(words, self.listed(words), names=("berths.xlsx",))
            self.assertEqual((first["status"], len(model.calls)), ("NEEDS_INPUT", 0), first["content"])
            second, _ = self.say(answer, self.listed(words), session=first["session_id"])
            self.assertEqual((second["status"], self.slips(second)), ("COMPLETED", want), second["content"])

    def test_rows_a_later_message_wants_to_see_have_to_be_there(self):
        words = "slips ki list do, trawler wale nikal do"
        said = {"about": followup.HERE, "wishes": [{"words": "ab dinghy bhi dikha do", "means": "show the dinghies as well", "kind": "table"}]}
        for only, status, want in (("Vessel = 'Trawler' or Vessel = 'Dinghy'", "COMPLETED", ["S-11", "S-12", "S-14", "S-16", "S-17"]), ("Vessel = 'Trawler' and Fee > 1000", "PARTIAL", ["S-11", "S-16"])):
            first, _ = self.say(words, self.listed(words), names=("berths.xlsx",))
            self.say(removal.SHOW_ONLY, self.listed(words), session=first["session_id"])
            change = {"changes": [{"do": "rows", "sheet": "Slips", "only": only, "first": 0}]}
            final = self.then("ab dinghy bhi dikha do", said, change, change, session=first["session_id"])
            self.assertEqual((final["status"], self.slips(final)), (status, want), final["content"])
            self.assertEqual("your file has 2 such rows" in final["content"], status == "PARTIAL", final["content"])

    def test_an_empty_list_is_partial_and_ends_in_a_question(self):
        words = "list the slips with a fee above 9,000"
        final, _ = self.say(words, self.listed(words, only="Fee > 9000"), names=("berths.xlsx",))
        self.assertEqual(final["status"], "PARTIAL", final["content"])
        self.assertIn("did you mean other rows?", final["content"])

    def test_a_follow_up_asks_as_well_and_an_open_point_is_carried(self):
        words = "list the slips"
        first, _ = self.say(words, self.listed(words), names=("berths.xlsx",))
        self.assertEqual(first["status"], "COMPLETED", first["content"])
        said = {"about": followup.HERE, "wishes": [{"words": "unhe hata do", "means": "remove them", "kind": "table"}]}
        second = self.then("unhe hata do", said, session=first["session_id"])
        self.assertEqual(second["status"], "NEEDS_INPUT", second["content"])
        third = self.then("trawler wale", {"changes": [{"do": "rows", "sheet": "Slips", "only": "Vessel != 'Trawler'", "first": 0}]}, session=first["session_id"])
        self.assertEqual((third["status"], self.slips(third)), ("COMPLETED", ["S-12", "S-13", "S-15", "S-17"]), third["content"])

    def test_paid_twice_goes_by_party_and_amount(self):
        words = "which bills were paid twice?"
        columns = tuple(column(c, "copy", c) for c in PAYOUTS[0])
        final, _ = self.say(words, plan(wants="Bills paid twice", asks=[ask(words)], sheets=[sheet("Paid twice", columns, only="same Bill No more than once")]), names=("payouts.xlsx",))
        for bill in ("B-71", "B-74"):
            self.assertIn(bill, final["content"])
        self.assertNotIn("B-72", final["content"])


@pytest.mark.needs("model")
class TheRecordedAnswersAreTheModels(unittest.TestCase):
    def test_a_few_of_them_asked_again(self):
        for text, want in (("list the slips and get rid of the trawlers", intent.OUT), ("sirf trawlers dikhao", intent.IN), ("trawler wale nikal do", intent.OPEN)):
            found = intent.taken(text, *asks_the_model(text, Gateway(), "", False))
            self.assertIn(want, [s.stands for s in found], text)


if __name__ == "__main__":
    unittest.main()
