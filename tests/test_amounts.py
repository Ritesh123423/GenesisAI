"""Amounts said in words, in English, Hindi and Hinglish, and what follows for a plan. Words and figures are made up."""

import sys
import unittest
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
from test_checks_and_status import book  # noqa: E402
from test_planner import Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import amounts, planner, rules, runner  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402

TOLLS = [["Slip", "Carrier", "Toll"], *[[f"T{n}", ("Arjun Roadways", "Blue Line", "Chetak")[n % 3], (400000.0, 90000.0, 250000.0)[n % 3] + n] for n in range(9)]]


class SaidInWords(unittest.TestCase):
    def test_in_three_languages(self):
        for text, figure in (("above 12 lakh", 1200000), ("बारह लाख से ऊपर", 1200000), ("barah lakh se upar", 1200000), ("twelve lakh or more", 1200000), ("ढाई करोड़", 25000000), ("dhai crore", 25000000), ("साढ़े सात हज़ार", 7500),
                             ("saadhe saat hazaar", 7500), ("thirty five thousand", 35000), ("डेढ़ लाख", 150000), ("dedh lakh", 150000), ("half a million", 500000), ("over 1.25 cr", 12500000), ("७५ हजार", 75000), ("ninety-nine lakhs", 9900000), ("निन्यानवे हजार", 99000)):
            self.assertEqual(list(amounts.said(text).values()), [figure], text)

    def test_what_is_no_amount(self):
        for text in ("ek alag sheet me do", "do column jod do", "एक सूची बनाओ", "rupees in lakhs", "row 12", "a list please", "teen mahine", "5 karo", "सौरभ का बिल", "a kitchen"):
            self.assertEqual(amounts.said(text), {}, text)

    def test_both_ways_of_writing_a_letter(self):
        self.assertEqual(amounts.in_figures("पाँच ह\u091c\u093cार"), amounts.in_figures("पाँच ह\u095bार"))


class InAPlan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tolls = Evidence(files(tolls=book(Tolls=TOLLS)), quick=True)

    def checked(self, request, only, rule="sum of Toll"):
        _, shown = planner.outline(self.tolls, request)
        made, wrong = planner.check(plan(asks=[ask(request)], sheets=[sheet("Carriers", [column("Carrier", "copy", "Carrier"), column("Paid in all", "work out", rule)], each_row="each Carrier", only=only)]), request, shown, None)
        return made.sheets[0], wrong

    def test_a_slip_of_the_model_in_the_zeros_is_put_right(self):
        for request in ("carriers with tolls over das lakh", "दस लाख से ज़्यादा टोल वाले", "carriers above 10 lakh", "carriers above 10,00,000"):
            self.assertEqual(self.checked(request, "Toll > 100000")[0].only.split()[-1], "1000000", request)
        self.assertEqual(self.checked("carriers above 10 lakh or 1 lakh", "Toll > 100000")[0].only, "Toll > 100000")

    def test_a_limit_that_is_lost_is_noticed_in_words_too(self):
        self.assertTrue(any("1000000" in w for w in self.checked("दस लाख से ज़्यादा टोल वाले", "")[1]))

    def test_figures_that_stood_before_a_change_stay(self):
        one = planner.Sheet("T", only="Toll > 100000 and Toll < 5000000")
        planner._scaled(one, "10 lakh wale bhi dikhao", "Toll > 100000")
        self.assertEqual(one.only, "Toll > 100000 and Toll < 5000000")

    def test_a_limit_in_total_is_one_for_the_total(self):
        for request, only in (("carriers paid more than 10 lakh in total", "Paid in all > 1000000"), ("kul das lakh se zyada toll kis carrier ka", "Paid in all > 1000000"), ("कुल दस लाख से ज़्यादा किसे दिया", "Paid in all > 1000000"),
                              ("carriers with a slip above 10 lakh", "Toll > 1000000")):
            self.assertEqual(self.checked(request, "Toll > 1000000")[0].only, only, request)

    @pytest.mark.needs("sandbox")
    def test_that_list_is_made(self):
        one, _ = self.checked("कुल दस लाख से ज़्यादा किसे दिया", "Toll > 100000")
        frames = list(self.tolls.frames.values())
        model = Scripted()
        made = runner.make_sheet(planner.Plan("x", sheets=[one]), one, frames, self.tolls.files, None, gateway=model)
        self.assertEqual((model.calls, made.faults), ([], []))
        self.assertEqual({r["Carrier"]: r["Paid in all"] for _, r in made.table.iterrows()}, {"Arjun Roadways": 1200009.0})
        self.assertEqual(rules._in_figures("Toll > दो लाख"), "Toll > 200000")


if __name__ == "__main__":
    unittest.main()
