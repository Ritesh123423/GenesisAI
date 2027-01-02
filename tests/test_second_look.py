"""The reading of the local model is not taken on trust: without its chances nothing goes on its word, what was read for one engagement is not
there for another, and a word of removal next to rows it took for wanted ones makes the program ask. The file is made up; the readings are
written here by hand, also wrong ones, because it is the program around the model that is tested."""

import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
from test_checks_and_status import book  # noqa: E402
from test_planner import InTheChat, Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import checker, intent, planner, removal, runner  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402

D, END = dt.date, dt.date(2026, 3, 31)
# what a plant nursery sold: 1, 4 and 6 were paid in cash, 5 has no grade
SALES = [["Memo", "Sold On", "Buyer", "Plant", "Mode", "Price", "Grade"], ["N-1", D(2026, 1, 6), "Meera Florist", "Fern", "Cash", 450, "A"], ["N-2", D(2026, 1, 18), "Omkar Gardens", "Orchid", "UPI", 1900, "A"],
         ["N-3", D(2026, 2, 7), "Meera Florist", "Cactus", "Cheque", 320, "B"], ["N-4", D(2026, 2, 21), "Parul Nair", "Fern", "Cash", 610, "A"], ["N-5", D(2026, 3, 4), "Omkar Gardens", "Orchid", "UPI", 2250, None],
         ["N-6", D(2026, 3, 27), "Parul Nair", "Cactus", "Cash", 280, "B"]]
MEMOS = (column("Memo", "copy", "Memo"), column("Buyer", "copy", "Buyer"), column("Mode", "copy", "Mode"), column("Price", "copy", "Price"))
SURELY = {"yes": {"yes": 0.999, "no": 0.001, "unclear": 0.0}, "no": {"yes": 0.01, "no": 0.99, "unclear": 0.0}, "unclear": {"yes": 0.1, "no": 0.1, "unclear": 0.8}}


def reads(*said, chances=True):
    """The local model answering every message with these descriptions, sure of each word or without its chances."""
    return mock.patch.object(intent, "_ask", mock.Mock(return_value=({"said": [{"entries": e, "in_list": s} for e, s in said]}, [SURELY[s] for _, s in said] if chances else [])))


def told(*words):
    """The words of a model as Ollama gives them, each with its chances."""
    return [{"token": w, "top_logprobs": [{"token": w, "logprob": -0.01}]} for w in words]


class InTheNursery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.of = Evidence(files(sales=book(Sales=SALES)), quick=True)
        cls.f = next(iter(cls.of.frames.values()))

    def setUp(self):
        intent._held.clear()
        intent.begin()
        self.addCleanup(intent._held.clear)

    def planned(self, request, *sheets, may_ask=False):
        return planner.make(request, self.of, gateway=Scripted(*[plan(asks=[ask(request)], sheets=list(sheets) or [sheet("Sales", MEMOS)])] * 2), may_ask=may_ask)

    def refused(self, whole, shown):
        made = runner.make_sheet(whole, whole.sheets[0], shown, self.of.files, END, gateway=Scripted(), engagement_id="t")
        return " ".join(checker.refused(made, whole, END, shown))

    def doubted(self, text, *said):
        """The words the program asks about when the model is sure that all of these are wanted."""
        intent._held.clear()
        with reads(*((e, "yes") for e in said)):
            intent.hear(text, None)
        return [s.words for s in removal.crossed(text, [self.f], END)]


class WithoutItsChancesNothingGoes(InTheNursery):
    def test_every_word_of_it_is_unsure(self):
        for label, want in (("no", intent.OPEN), ("unclear", intent.OPEN), ("yes", intent.IN)):
            one, = intent.taken("remove the cash sales", {"said": [{"entries": "the cash sales", "in_list": label}]})
            self.assertEqual((one.stands, one.sure), (want, 0.0), label)

    def test_too_few_or_too_many_chances_are_none(self):
        two = told('{"said": [{"entries": "ferns", "in_list": "', "no", '"}, {"entries": "orchids", "in_list": "', "yes", '"}]}')
        self.assertEqual([round(x["no"], 1) for x in intent._certainty(two, 2)], [1.0, 0.0])
        self.assertEqual((intent._certainty(two, 1), intent._certainty(two, 3)), ([], []))

    def test_it_becomes_one_question(self):
        words = "list the sales and remove the cash sales"
        with reads(("the sales", "yes"), ("the cash sales", "no"), chances=False):
            whole, _ = self.planned(words, may_ask=True)
            self.assertEqual((whole.asked["words"], whole.asked["options"], whole.sheets), ("the cash sales", [removal.TAKE_OUT, removal.SHOW_ONLY], []))
            whole, shown = self.planned(words)             # asked already: it stays open, and nothing is taken out on such a word
        self.assertEqual(whole.sheets[0].only, "")
        self.assertIn("“the cash sales”: this can mean that these rows are to go, or that only they are wanted", self.refused(whole, shown))

    def test_an_exception_next_to_what_is_wanted_is_asked_about_too(self):
        with reads(("cash", "no"), ("baaki sab", "yes"), chances=False):
            whole, _ = self.planned("cash ke siwa baaki sab dikhao", may_ask=True)
        self.assertEqual(whole.asked["words"], "cash")

    def test_the_model_is_not_asked_again_for_what_it_cannot_say(self):
        with reads(("the sales of ferns in cash", "yes"), chances=False) as model:
            intent.hear("please list the sales of ferns in cash for me", None)
        self.assertEqual(model.call_count, 1)


class WhatWasReadStaysInItsEngagement(InTheNursery):
    TEXT = "remove the cash sales"

    def test_another_engagement_has_it_read_anew(self):
        with reads(("the cash sales", "no")) as model:
            intent.hear(self.TEXT, None, "first")
            intent.hear(self.TEXT, None, "first")
            self.assertEqual((model.call_count, [s.stands for s in intent.said(self.TEXT)]), (1, [intent.OUT]))
            intent.begin("second")
            self.assertEqual((intent.said(self.TEXT), intent.read_already(self.TEXT), removal.phrases(self.TEXT)), ((), False, []))
            intent.hear(self.TEXT, None, "second")
            self.assertEqual(model.call_count, 2)

    def test_an_answer_of_the_user_stays_there_too(self):
        with reads(("the cash sales", "unclear")):
            intent.hear(self.TEXT, None, "first")
            intent.settle(self.TEXT, "the cash sales", intent.OUT)
            self.assertEqual([s.stands for s in intent.said(self.TEXT)], [intent.OUT])
            intent.hear(self.TEXT, None, "second")
            self.assertEqual([s.stands for s in intent.said(self.TEXT)], [intent.OPEN])

    def test_a_part_of_a_message_or_more_than_it_says_nothing(self):
        with reads(("the cash sales", "no")):
            intent.hear(self.TEXT, None)
        for text in ("the cash sales", "cash", f"{self.TEXT}. and make the header blue"):
            self.assertEqual(intent.said(text), (), text)
        self.assertEqual([(s.words, s.at) for s in intent.said(f"  {self.TEXT} ")], [("the cash sales", 9)])      # the same message with a space before it


class AWordOfRemovalBesideWantedRows(InTheNursery):
    def test_a_removal_read_the_wrong_way_round_is_never_completed(self):
        words = "remove the cash sales"
        with reads(("the cash sales", "yes")):
            whole, _ = self.planned(words, may_ask=True)
            self.assertEqual((whole.asked["words"], whole.asked["options"]), ("the cash sales", [removal.TAKE_OUT, removal.SHOW_ONLY]))
            whole, shown = self.planned(words, sheet("Sales", MEMOS, only="Mode = 'Cash'"))
            self.assertIn("Which of the two do you mean?", self.refused(whole, shown))
            whole.removed = {}                             # the finished table is held against the message itself, whatever the plan kept of it
            self.assertEqual(self.refused(whole, shown).count("Which of the two do you mean?"), 1)

    def test_every_word_of_the_list_asks(self):
        for text, rows in (("remove the cash sales", "the cash sales"), ("show the sales excluding cash", "cash"), ("please give everything except the cash ones", "the cash ones"), ("cash sales should be dropped", "cash sales"),
                           ("cash wale hata do", "cash wale"), ("cash sales chhodkar dikhao", "cash sales"), ("cash wale nikal do", "cash wale"), ("cash वाले मत दिखाओ", "cash वाले"), ("cash के बिना दिखाओ", "cash")):
            self.assertEqual(self.doubted(text, rows), [rows], text)

    def test_the_rows_it_belongs_to_are_asked_about(self):
        self.assertEqual(self.doubted("show all the sales except the cash ones", "all the sales", "the cash ones"), ["the cash ones"])
        self.assertEqual(self.doubted("cash wale hata do baaki sab dikhao", "cash wale", "baaki sab"), ["cash wale"])
        for text, rows in (("cash sales ko total se hata do", "cash sales"), ("cash sales ko list se hata do", "cash sales"), ("remove from the total of these buyers all of the cash sales", "cash sales")):
            self.assertEqual(self.doubted(text, rows), [rows], text)
        self.assertEqual(self.doubted("show the sales except the cash ones", "the sales except the cash ones"), ["the sales except the cash ones"])      # the exception was copied with the rest

    def test_a_word_that_belongs_to_something_else_asks_nothing(self):
        for text, *rows in (("show the cash sales, with the borders removed", "the cash sales"), ("remove the borders from the cash sales", "the cash sales"), ("exclude GST from the cash sales", "the cash sales"),
                            ("remove the Grade from the cash sales", "the cash sales"), ("cash sales ki list nikal do", "cash sales"), ("show the buyers with the biggest drop in price", "the buyers with the biggest drop in price"),
                            ("list the exceptions in the cash sales", "the cash sales"), ("cash sales ka मतलब batao", "cash sales"), ("show the cash sales", "the cash sales")):
            self.assertEqual(self.doubted(text, *rows), [], text)

    def test_a_removal_that_was_read_as_one_asks_nothing(self):
        words = "list the sales and remove the cash sales"
        with reads(("the sales", "yes"), ("the cash sales", "no")):
            whole, shown = self.planned(words, may_ask=True)
        self.assertEqual((whole.asked, self.refused(whole, shown)), ({}, ""))
        self.assertEqual(len(whole.sheets), 1)

    def test_it_decides_nothing(self):
        """Nothing is taken out because of such a word alone."""
        with reads(("the cash sales", "yes")):
            intent.hear("remove the cash sales", None)
        self.assertEqual(removal.phrases("remove the cash sales"), [])

    def test_a_ready_made_check_says_it_as_well(self):
        with reads(("these sales", "yes"), ("the cash ones", "yes")):
            intent.hear("check these sales except the cash ones", None)
        self.assertIn("“the cash ones”: this can mean that these rows are to go", " ".join(removal.outside([self.f], "check these sales except the cash ones", END)))


class InTheChatOfTheNursery(InTheChat):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids["sales.xlsx"] = cls.upload("sales.xlsx", book(Sales=SALES))

    @pytest.mark.needs("sandbox")
    def test_asked_once_and_done_as_answered(self):
        words = "list the sales and remove the cash sales"
        whole = plan(wants="A list of sales", asks=[ask(words)], sheets=[sheet("Sales", MEMOS)])
        for chances, second in ((True, "yes"), (False, "no")):
            for answer, want in ((removal.TAKE_OUT, ["N-2", "N-3", "N-5"]), (removal.SHOW_ONLY, ["N-1", "N-4", "N-6"])):
                intent._held.clear()
                with reads(("the sales", "yes"), ("the cash sales", second), chances=chances):
                    first, model = self.say(words, whole, names=("sales.xlsx",))
                    self.assertEqual((first["status"], len(model.calls)), ("NEEDS_INPUT", 0), first["content"])
                    final, _ = self.say(answer, whole, session=first["session_id"])
                self.assertEqual(final["status"], "COMPLETED", final["content"])
                self.assertEqual([r[0] for r in self.workbook(final)["Sales"].iter_rows(values_only=True) if str(r[0]).startswith("N-")], want)


for _name in [n for n in dir(InTheChat) if n.startswith("test_")]:
    setattr(InTheChatOfTheNursery, _name, None)            # those of the class it is made from run in their own file


if __name__ == "__main__":
    unittest.main()
