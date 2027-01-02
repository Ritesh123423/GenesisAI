"""Rows with an amount but without the name or number they go by are not lost. The model is scripted; the locker register is made up."""

import sys
import unittest
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
from test_checks_and_status import book  # noqa: E402
from test_planner import InTheChat as Chat  # noqa: E402
from test_planner import Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import planner, rules  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402

HALLS = ["North", "South", "River"]
LOCKERS = [["Hall", "Locker No", "Holder", "Key returned on", "Rent billed", "Rent received"],
           *[[HALLS[n % 3], None if n in (4, 9) else f"LK-{700 + n}", f"Holder {n}", "12-05-2025" if n % 2 else None, 300 + 7 * n, 300 + 5 * n] for n in range(12)]]
EMPTY = [["Hall", "Locker No", "Rent billed"], *[[HALLS[n % 3], None if n in (4, 9) else f"LK-{700 + n}", None if n in (4, 9) else 310 + n] for n in range(12)]]
WANTED = "make the workpaper of the rent"
FILLED = ("Locker No is not blank", "Locker No is not empty", "Locker No is filled", "Locker No != ''", 'Locker No != ""', "Locker No <> ''", "Locker No is not ''")


def rent(only, each="locker no", **more):
    return sheet("Locker rent", [column("Hall and locker", "copy", "Hall and Locker No"), column("Billed", "copy", "Rent billed"), column("Received", "copy", "Rent received"),
                                 column("Short", "work out", "Rent billed - Rent received")], only=only, each_row=each, **more)


class TheRowsStay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence, cls.bare = Evidence(files(lockers=book(Register=LOCKERS)), quick=True), Evidence(files(lockers=book(Register=EMPTY)), quick=True)

    def make(self, only, request=WANTED, evidence=None, **more):
        made, _ = planner.make(request, evidence or self.evidence, gateway=Scripted(*[plan(asks=[ask(request)], sheets=[rent(only, **more)])] * 2))
        return made.sheets[0].only, [r for r in made.remarks if "have no “Locker No”" in r]

    def test_a_condition_on_the_number_the_rows_go_by_is_taken_out_and_told(self):
        for only in FILLED:
            left, told = self.make(only)
            self.assertEqual(left, "", only)
            self.assertEqual(len(told), 1, only)
            self.assertTrue(told[0].startswith("2 rows of "), told)

    def test_empty_and_filled_are_read_the_right_way_round(self):
        f = next(iter(self.evidence.frames.values()))
        for text in FILLED:
            self.assertEqual(rules.rows_met(text, f, None, ""), [n for n in range(12) if n not in (4, 9)], text)
        for text in ("Locker No is blank", "Locker No = ''", 'Locker No == ""', "Locker No is not filled", "Locker No is missing"):
            self.assertEqual(rules.rows_met(text, f, None, ""), [4, 9], text)
        self.assertEqual(rules.rows_met("Key returned on != ''", f, None, ""), [1, 3, 5, 7, 9, 11])
        self.assertEqual(rules.rows_met("Hall <> 'River'", f, None, ""), [n for n in range(12) if n % 3 != 2])

    def test_another_condition_beside_it_stays(self):
        left, told = self.make("Locker No is not blank and Rent billed > 320", request="workpaper of the rent billed above 320")
        self.assertEqual((left, len(told)), ("Rent billed > 320", 1))

    def test_what_says_whether_something_was_done_is_no_name(self):
        left, told = self.make("Key returned on is not blank", request="lockers given back")
        self.assertEqual((left, told), ("Key returned on is not blank", []))

    def test_who_wants_only_those_with_a_number_gets_them(self):
        left, told = self.make("Locker No is not blank", request="list only those lockers that have a locker no")
        self.assertEqual((left, told), ("Locker No is not blank", []))

    def test_rows_without_an_amount_are_no_loss(self):
        left, told = self.make("Locker No is not blank", evidence=self.bare)
        self.assertEqual((left, told), ("Locker No is not blank", []))


class InTheReply(Chat):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids["lockers.xlsx"] = cls.upload("lockers.xlsx", book(Register=LOCKERS))

    @pytest.mark.needs("sandbox")
    def test_the_paper_holds_every_row_and_the_reply_names_them(self):
        final, _ = self.say(WANTED, *[plan(asks=[ask(WANTED)], sheets=[rent("Locker No is not blank")])] * 2, names=("lockers.xlsx",))
        rows = [list(row) for row in self.workbook(final).worksheets[0].iter_rows(values_only=True)]
        head = next(row for row in rows if "Billed" in row)
        held = {row[head.index("Hall and locker")]: row[head.index("Billed")] for row in rows if isinstance(row[head.index("Billed")], (int, float))}
        self.assertEqual(sorted(held.values()), [300 + 7 * n for n in range(12)])
        self.assertEqual((held["South"], held["North"]), (328, 363), "no dash where there is no number")
        self.assertIn("2 rows of", final["content"])
        self.assertIn("have no “Locker No”", final["content"])


for name in [n for n in dir(Chat) if n.startswith("test_") and n not in InTheReply.__dict__]:
    setattr(InTheReply, name, None)                          # those of the planner run in their own file
del Chat

if __name__ == "__main__":
    unittest.main()
