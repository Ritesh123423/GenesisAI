"""Rows that are to be taken out are gone, and every group of a split has its rows. The model is scripted and makes the very mistakes the
program has to catch: it lists what was to be removed, and it builds a split from the rows of one side. Files, names and words are made up."""

import copy
import sys
import unittest
from datetime import date, datetime as D
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
from test_checks_and_status import book  # noqa: E402
from test_planner import Scripted, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import checker, groups, intent, planner, removal, rules, runner, when, wording  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.genesis.planner import Ask  # noqa: E402

END = date(2026, 3, 31)
# what a charity received
GIFTS = [["Receipt No", "Received On", "Donor", "Fund", "Mode", "Amount", "Fee", "Thanked"], ["R-01", D(2026, 1, 5), "Asha Trust", "Library", "Cash", 4000, 0, "Yes"], ["R-02", D(2026, 1, 9), "Bimal and Sons", "Library", "Cheque", 52000, 20, "No"],
         ["R-03", D(2026, 2, 3), "Chitra Devi", "Kitchen", "NEFT", 7500, 5, "Yes"], ["R-04", D(2026, 2, 20), "Bimal and Sons", "Kitchen", "Cash", 900, 0, None], ["R-05", D(2026, 3, 2), "Dev Foundation", "Sports", "UPI", 125000, 0, "Yes"],
         ["R-06", D(2026, 3, 15), "Asha Trust", "Sports", "Cash", 15000, 0, "No"], ["R-07", D(2026, 3, 28), "Esha Nair", "Library", "NEFT", 300, 3, "Yes"], ["R-08", D(2026, 4, 4), "Chitra Devi", "Kitchen", "Cheque", 61000, 20, "Yes"]]
# parcels of a courier: P-2, P-5 and P-6 came late
PARCELS = [["Parcel", "Zone", "Promised On", "Delivered On", "Freight", "Weight"], ["P-1", "North", D(2026, 1, 10), D(2026, 1, 9), 100, 2], ["P-2", "South", D(2026, 1, 12), D(2026, 1, 15), 250, 5], ["P-3", "North", D(2026, 2, 1), D(2026, 2, 1), 300, 1],
           ["P-4", "East", D(2026, 2, 8), D(2026, 2, 5), 120, 9], ["P-5", "North", D(2026, 2, 20), D(2026, 3, 1), 400, 4], ["P-6", "East", D(2026, 3, 3), D(2026, 3, 9), 80, 7], ["P-7", "South", D(2026, 3, 20), D(2026, 3, 18), 60, 3]]
LATE, IN_TIME = "Delivered On > Promised On", "Delivered On <= Promised On"
GIFT_COLUMNS = (column("Receipt No", "copy", "Receipt No"), column("Donor", "copy", "Donor"), column("Mode", "copy", "Mode"), column("Amount", "copy", "Amount"))


class OnMadeUpFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gifts, cls.parcels = Evidence(files(gifts=book(Receipts=GIFTS)), quick=True), Evidence(files(parcels=book(Parcels=PARCELS)), quick=True)
        cls.gift, cls.parcel = (next(iter(e.frames.values())) for e in (cls.gifts, cls.parcels))

    def gone(self, text, later=False, of=None):
        """The rows a sentence takes out, counted from 1; None when it speaks of no rows."""
        f, out = of or self.gift, set()
        intent.hear(when.plain(text), None, later=later)
        found = [r for p in removal.phrases(when.plain(text), later) if (r := removal.read(p, f, END)) is not None]
        for r in found:
            self.assertEqual(r.why, "", text)
            out |= removal.rows(r.lines, f, END)
        return sorted(n + 1 for n in out) if found else None

    def planned(self, request, of, *sheets, **more):
        """The plan as the scripted model gives it, after the program has gone over it."""
        made, shown = planner.make(request, of, gateway=Scripted(*[plan(asks=[ask(request)], sheets=list(sheets), **more)] * 2))
        return made, shown

    def rows(self, made, shown, n=0):
        only = made.sheets[n].only
        return [k + 1 for k in (rules.rows_met(only, shown[0], END, only) if only else range(len(shown[0].df)))]

    def made(self, whole, shown, of, n=0):
        return runner.make_sheet(whole, whole.sheets[n], shown, of.files, END, gateway=Scripted(), engagement_id="t")


class TheWordsAreRead(OnMadeUpFiles):
    def test_the_same_removal_in_many_words(self):
        for text in ("remove the cash receipts", "exclude cash", "please drop all the cash ones", "list everything except cash", "all receipts other than cash", "leave out the cash receipts", "leave the cash ones out", "everything apart from cash",
                     "cash receipts should be excluded", "cash receipts should not be included", "do not include cash", "don't show cash receipts", "all receipts but not the cash ones", "with cash receipts removed", "the list without cash", "remvoe the cash receipts",
                     "cash wale hata do", "cash hatao", "cash wale remove kar do", "cash chhod kar sab dikhao", "cash ke alawa sab", "cash ke siwa baaki sab dikhao", "cash wale mat dikhao", "cash nahi chahiye", "Cash को छोड़कर सभी", "Cash वाले हटा दो", "Cash के अलावा सब"):
            self.assertEqual(self.gone(text), [1, 4, 6], text)

    def test_names_figures_days_and_what_is_missing(self):
        for text, want in (("exclude Asha Trust and Chitra", [1, 3, 6, 8]), ("drop Bimal and Sons", [2, 4]), ("remove receipts below 5,000", [1, 4, 7]), ("5000 se kam wale hata do", [1, 4, 7]), ("1 lakh se zyada wale chhod do", [5]),
                           ("exclude receipts below Rs 5,000 and above 1 lakh", [1, 4, 5, 7]), ("remove cash receipts below 5,000", [1, 4]), ("exclude the cash ones of March 2026", [6]), ("remove those with nil fee", [1, 4, 5, 6]),
                           ("remove receipts between 5000 and 60000", [2, 3, 6]), ("leave out amounts of 50,000 or more", [2, 5, 8]), ("remove R-03 and R-05", [3, 5]), ("exclude Asha Trust, Esha Nair and show the total for Kitchen", [1, 6, 7])):
            self.assertEqual(self.gone(text), want, text)

    def test_two_conditions_joined_by_and(self):
        both, either = [1, 4], [1, 4, 6, 7]                # in cash: 1, 4, 6; below 5,000: 1, 4, 7
        for text, want in (("except cash and below 5,000", either), ("exclude cash or below 5,000", either), ("exclude cash receipts and those below 5,000", either), ("cash aur 5000 se kam wale hata do", either), ("remove receipts below 5,000 and cash", either),
                           ("exclude those that are cash and below 5,000", both), ("remove receipts in cash and below 5,000", both), ("jo cash hain aur 5000 se kam hain unko hata do", both), ("receipts in cash and below 5,000 should be excluded", both),
                           ("remove receipts that are cash and for Library", [1]), ("remove receipts above 5,000 and below 60,000", [2, 3, 6]), ("remove those that are cash or NEFT and below 5,000", [1, 4, 7])):
            self.assertEqual(self.gone(text), want, text)

    def test_everything_except_can_itself_be_removed(self):
        for text in ("remove everything except the cash receipts", "drop all the receipts other than cash", "cash ke alawa sab hata do", "cash ke alawa kuch nahi chahiye"):
            self.assertEqual(self.gone(text), [2, 3, 5, 7, 8], text)
        self.assertEqual(self.gone("remove the cash receipts other than those of Asha Trust"), [4])

    def test_what_takes_no_rows_out(self):
        for text in ("do not remove anything", "list the receipts without leaving out any", "show the biggest drop in amount", "remove the column Fee", "remove the borders", "total amount excluding GST", "amount without fee", "Fee khali chhod do", "which receipts were removed?",
                     "iske alawa ek summary bhi do", "take out a list of cash receipts", "kuch mat hatao", "list the cash receipts"):
            self.assertIsNone(self.gone(text), text)

    def test_said_of_a_finished_table_take_out_removes(self):
        for text in ("take out the cash receipts", "take the cash ones out", "Cash wale isme se nikal do", "Cash walon ko nikal do"):
            self.assertEqual(self.gone(text, later=True), [1, 4, 6], text)
        self.assertEqual(self.gone("Asha Trust ko list se nikal do"), [1, 6])
        for text in ("cash wale nikal do", "sirf cash wale nikalo", "cash receipts ki list nikal do"):      # asks for them
            self.assertIsNone(self.gone(text), text)

    def test_days_that_go_are_no_days_that_are_wanted(self):
        for text, wanted in (("remove receipts dated before 1 March 2026", [5, 6, 7, 8]), ("exclude March 2026", [1, 2, 3, 4, 8]), ("28 March 2026 ke baad wale hata do", [1, 2, 3, 4, 5, 6, 7]), ("receipts of FY 2025-26 except March 2026", [1, 2, 3, 4]),
                             ("exclude February 2026 and March 2026 receipts", [1, 2, 8])):
            made, shown = self.planned(text, self.gifts, sheet("List", GIFT_COLUMNS))
            self.assertEqual(self.rows(made, shown), wanted, (text, made.sheets[0].only))

    def test_a_name_with_and_in_it_stays_one_name(self):
        self.assertEqual(wording.parts("Donor != 'Bimal and Sons' and Amount > 5"), ["Donor != 'Bimal and Sons'", "Amount > 5"])
        self.assertEqual([n + 1 for n in rules.rows_met("Donor != 'Bimal and Sons' and Mode = 'Cash'", self.gift, END, "")], [1, 6])


class ThePlanTakesTheRowsOut(OnMadeUpFiles):
    def test_whatever_the_model_made_of_it(self):
        for request, wrong, want in (("list the receipts, remove the cash ones", "Mode = 'Cash'", [2, 3, 5, 7, 8]), ("list the receipts, remove the cash ones", "", [2, 3, 5, 7, 8]), ("list the receipts, remove the cash ones", "Mode != 'Cash'", [2, 3, 5, 7, 8]),
                                     ("remove receipts below 5,000", "Amount < 5000", [2, 3, 5, 6, 8]), ("5000 se kam wale hata do", "Amount < 5000", [2, 3, 5, 6, 8]), ("receipts above 1,000 except those above 50,000", "Amount > 1000 and Amount > 50000", [1, 3, 6]),
                                     ("receipts for Library except cash", "Fund = 'Library' and Mode = 'Cash'", [2, 7]), ("all but Bimal and Sons", "Donor = 'Bimal and Sons'", [1, 3, 5, 6, 7, 8]), ("exclude cash receipts below 5,000", "Mode = 'Cash' and Amount < 5000", [2, 3, 5, 6, 7, 8]), ("exclude cash receipts below 5,000", "Amount < 5000", [2, 3, 5, 6, 7, 8]),
                                     ("exclude the cash ones of March 2026", "Mode = 'Cash'", [1, 2, 3, 4, 5, 7, 8]), ("remove everything except the cash receipts", "Mode != 'Cash'", [1, 4, 6])):
            made, shown = self.planned(request, self.gifts, sheet("List", GIFT_COLUMNS, only=wrong))
            self.assertEqual(self.rows(made, shown), want, (request, wrong, made.sheets[0].only))
            self.assertIn("I took out", " ".join(made.remarks), request)

    def test_a_cell_in_which_nothing_stands_is_not_taken_out(self):
        rows = copy.deepcopy(GIFTS)
        rows[3][5] = None                                  # R-03 has no amount: nobody can say that it is below 5,000
        made, shown = self.planned("remove receipts below 5,000", Evidence(files(gifts=book(Receipts=rows)), quick=True), sheet("List", GIFT_COLUMNS))
        self.assertEqual(self.rows(made, shown), [2, 3, 5, 6, 8])

    def test_what_only_the_model_can_read_is_asked_without_a_direction(self):
        answer = {"lines": [{"when": [{"what": "Thanked", "is": "is one of", "value": ["Yes"]}]}]}
        first = plan(asks=[ask("remove the ones we already thanked")], sheets=[sheet("List", GIFT_COLUMNS, only="Thanked = 'Yes'")])
        made, shown = planner.make("list the receipts, remove the ones we already thanked", self.gifts, gateway=Scripted(first, answer))
        self.assertEqual(self.rows(made, shown), [2, 4, 6])

    def test_two_sheets_one_for_what_the_other_leaves_out(self):
        made, shown = self.planned("one sheet with the cash receipts and another with everything except cash", self.gifts, sheet("Cash", GIFT_COLUMNS, only="Mode = 'Cash'"), sheet("Others", GIFT_COLUMNS, only="Mode = 'Cash'"[:0]))
        self.assertEqual((self.rows(made, shown, 0), self.rows(made, shown, 1)), ([1, 4, 6], [2, 3, 5, 7, 8]))


class AFollowUpTakesRowsOut(OnMadeUpFiles):
    def revised(self, message, *changes, old=None):
        before = old or self.planned("list the receipts", self.gifts, sheet("List", GIFT_COLUMNS))[0]
        return planner.revise(before, message, [Ask(message, message)], self.gifts, gateway=Scripted(*[{"changes": list(changes)}] * 2), ends=END)[:2]

    def wrong(self, only):
        return {"do": "rows", "sheet": "List", "only": only, "first": 0}

    def test_the_rows_named_are_the_ones_that_go(self):
        for message, only, want in (("remove those below 5,000", "Amount < 5000", [2, 3, 5, 6, 8]), ("5000 se kam wale hata do", "Amount < 5000", [2, 3, 5, 6, 8]), ("take out the ones above 1 lakh", "Amount > 100000", [1, 2, 3, 4, 6, 7, 8]),
                                    ("remove those dated before 1 March 2026", "Received On < 01-03-2026", [5, 6, 7, 8]), ("now exclude cash", "Mode = 'Cash'", [2, 3, 5, 7, 8])):
            made, shown = self.revised(message, self.wrong(only))
            self.assertEqual(self.rows(made, shown), want, (message, made.sheets[0].only))

    def test_one_removal_after_the_other_and_back_again(self):
        once, _ = self.revised("remove the cash receipts", self.wrong("Mode = 'Cash'"))
        twice, shown = self.revised("also remove those above 1 lakh", self.wrong("Amount > 100000"), old=once)
        self.assertEqual(self.rows(twice, shown), [2, 3, 7, 8])
        self.assertEqual(list(planner.from_data(planner.to_data(twice)).removed), list(twice.removed))
        back, shown = self.revised("put the cash receipts back", self.wrong("Amount <= 100000"), old=twice)
        self.assertEqual(self.rows(back, shown), [1, 2, 3, 4, 6, 7, 8])


@pytest.mark.needs("sandbox")
class TheFinishedTableIsHeldAgainstIt(OnMadeUpFiles):
    def test_a_row_that_should_be_gone_refuses_completed(self):
        whole, shown = self.planned("list the receipts, remove the cash ones", self.gifts, sheet("List", GIFT_COLUMNS))
        good = self.made(whole, shown, self.gifts)
        self.assertEqual((len(good.table), checker.refused(good, whole, END, shown)), (5, []))
        whole.sheets[0].only = "Mode = 'Cash'"             # as if nothing had put the direction right
        told = " ".join(checker.refused(self.made(whole, shown, self.gifts), whole, END, shown))
        self.assertIn("3 of its 3 rows are among those to be taken out", told)
        whole.sheets[0].only = ""
        self.assertIn("3 of its 8 rows are among those", " ".join(checker.refused(self.made(whole, shown, self.gifts), whole, END, shown)))

    def test_a_total_by_donor_without_the_small_donors(self):
        columns = (column("Donor", "copy", "Donor"), column("Amount", "work out", "sum of Amount"))
        whole, shown = self.planned("donor wise total, drop the donors with a total amount below 8,000", self.gifts, sheet("By donor", columns, each_row="each Donor", only="Amount < 8000"))
        good = self.made(whole, shown, self.gifts)
        self.assertEqual((sorted(good.table["Donor"]), checker.refused(good, whole, END, shown)), (["Asha Trust", "Bimal and Sons", "Chitra Devi", "Dev Foundation"], []))
        whole.sheets[0].only = ""
        self.assertIn("1 of its 5 rows still", " ".join(checker.refused(self.made(whole, shown, self.gifts), whole, END, shown)))

    def test_rows_nobody_can_name_are_said_and_not_passed_over(self):
        whole, shown = self.planned("list the receipts, remove the doubtful ones", self.gifts, sheet("List", GIFT_COLUMNS))
        self.assertIn("could not tell which rows are meant", " ".join(checker.refused(self.made(whole, shown, self.gifts), whole, END, shown)))

    def test_what_stands_twice_is_not_listed_as_the_answer(self):
        rows = [*GIFTS, GIFTS[2]]
        of = Evidence(files(gifts=book(Receipts=rows)), quick=True)
        whole, shown = self.planned("list the receipts and remove duplicate entries", of, sheet("List", GIFT_COLUMNS, only="same Receipt No and same Amount more than once"))
        made = self.made(whole, shown, of)
        self.assertEqual(len(made.table), 9)
        self.assertIn("2 rows of your file stand there more than once", " ".join(checker.refused(made, whole, END, shown)))


@pytest.mark.needs("sandbox")
class ASplitStartsFromAllRows(OnMadeUpFiles):
    def halves(self, only="", names=("Late freight", "In time freight", "Late count", "In time count")):
        a, b, c, d = names
        return sheet("Late and in time", (column("Zone", "copy", "Zone"), column(a, rule=f"sum of Freight where {LATE}"), column(b, rule=f"sum of Freight where {IN_TIME}"), column(c, rule=f"count where {LATE}"), column(d, rule=f"count where {IN_TIME}")), each_row="each Zone", only=only)

    def test_a_condition_that_shuts_one_side_out_is_dropped(self):
        for request in ("zone wise freight and count split into late and in time parcels", "har zone ka late aur in time parcels ka freight aur count"):
            for only in (LATE, IN_TIME):
                whole, shown = self.planned(request, self.parcels, self.halves(only))
                self.assertEqual(whole.sheets[0].only, "", request)
                made = self.made(whole, shown, self.parcels)
                self.assertEqual(checker.refused(made, whole, END, shown), [], request)
                self.assertEqual((made.table["Late count"].sum(), made.table["In time count"].sum(), made.table["Late freight"].sum(), made.table["In time freight"].sum()), (3, 4, 730, 580))

    def test_a_side_left_empty_refuses_completed(self):
        whole, shown = self.planned("zone wise freight and count split into late and in time parcels", self.parcels, self.halves())
        whole.sheets[0].only = LATE
        told = " ".join(checker.refused(self.made(whole, shown, self.parcels), whole, END, shown))
        self.assertIn("the group “In time freight” is left empty, although 4 rows", told)

    def test_a_limit_on_something_else_stays(self):
        whole, shown = self.planned("zone wise freight and count split into late and in time parcels, only parcels heavier than 3 kg", self.parcels, self.halves("Weight > 3"))
        self.assertEqual(whole.sheets[0].only, "Weight > 3")
        self.assertEqual(checker.refused(self.made(whole, shown, self.parcels), whole, END, shown), [])
        whole, shown = self.planned("zone wise freight split into late and in time parcels, only North zone", self.parcels, self.halves("Zone = 'North'"))
        self.assertEqual(whole.sheets[0].only, "Zone = 'North'")
        whole, shown = self.planned("zone wise freight split into late and in time parcels, East zone is not wanted here", self.parcels, self.halves("Zone != 'East'"))
        self.assertEqual(whole.sheets[0].only, "Zone != 'East'")

    def test_what_the_user_takes_out_and_the_days_stay_out_of_a_split(self):
        whole, shown = self.planned("zone wise freight split into late and in time parcels, excluding East", self.parcels, self.halves(LATE))
        made = self.made(whole, shown, self.parcels)
        self.assertEqual((sorted(made.table["Zone"]), checker.refused(made, whole, END, shown)), (["North", "South"], []))

    def test_groups_that_are_names_of_a_column(self):
        columns = (column("Mode", "copy", "Mode"), column("Amount", rule="sum of Amount"), column("Receipts", rule="count"))
        whole, shown = self.planned("total amount and number of receipts for Cash and for NEFT", self.gifts, sheet("By mode", columns, each_row="each Mode", only="Mode = 'Cash'"))
        self.assertNotEqual(whole.sheets[0].only, "Mode = 'Cash'")
        whole.sheets[0].only = "Mode = 'Cash'"
        self.assertIn("the group “NEFT” is left empty, although 2 rows", " ".join(checker.refused(self.made(whole, shown, self.gifts), whole, END, shown)))

    def test_a_figure_that_is_nil_where_the_test_does_not_hold(self):
        columns = [column("Zone", "copy", "Zone"), *(column(n, rule=f"if {t} then {x} else 0") for n, t, x in (("Late freight", LATE, "Freight"), ("In time freight", IN_TIME, "Freight"), ("Late count", LATE, "1"), ("In time count", IN_TIME, "1")))]
        whole, shown = self.planned("zone wise freight and count split into late and in time parcels", self.parcels, sheet("Late and in time", columns, each_row="Zone"))
        made = self.made(whole, shown, self.parcels)       # no model is asked to write it
        self.assertEqual(made.table.set_index("Zone").loc["North", ["Late freight", "In time freight", "Late count", "In time count"]].tolist(), [400, 400, 1, 2])
        self.assertEqual(checker.refused(made, whole, END, shown), [])

    def test_a_test_on_the_sum_of_a_group_is_none_on_its_entries(self):
        columns = [column("Zone", "copy", "Zone"), column("Freight", rule="sum of Freight"), column("Large", rule="if Freight > 500 then Freight else 0")]
        whole, shown = self.planned("zone wise freight, and again if it is above 500", self.parcels, sheet("Zones", columns, each_row="Zone"))
        self.assertEqual(whole.sheets[0].columns[2].rule, "if Freight > 500 then Freight else 0")
        self.assertEqual(self.made(whole, shown, self.parcels).table.set_index("Zone")["Large"].to_dict(), {"North": 800, "South": 0, "East": 0})

    def test_a_row_for_each_side(self):
        columns = (column("Side", rule=f"if {LATE} then 'Late' else 'In time'"), column("Freight", rule="sum of Freight for each side"), column("Parcels", rule="count of rows for each side"))
        whole, shown = self.planned("split the parcels into late and in time, freight and number of parcels for each", self.parcels, sheet("Sides", columns, each_row="each Side", only=LATE))
        self.assertEqual(whole.sheets[0].only, "")
        made = self.made(whole, shown, self.parcels)
        self.assertEqual((made.table.set_index("Side")[["Freight", "Parcels"]].T.to_dict("list"), checker.refused(made, whole, END, shown)), ({"Late": [730, 3], "In time": [580, 4]}, []))
        whole.sheets[0].only = LATE
        self.assertIn("the group “In time” is left empty, although 4 rows", " ".join(groups.emptied(runner.Made(whole.sheets[0], table=self.table([["Late", 730, 3], ["In time", 0, 0]]), main=shown[0]), whole, END, shown)))

    def table(self, rows):
        import pandas as pd
        return pd.DataFrame(rows, columns=["Side", "Freight", "Parcels"])

    def test_a_count_of_nil_beside_an_amount_cannot_be_right(self):
        columns = (column("Side", rule="the side the parcel falls on"), column("Freight", rule="sum of Freight"), column("Parcels", rule="count"))
        whole, shown = self.planned("split the parcels into late and in time, freight and number of parcels for each", self.parcels, sheet("Sides", columns, each_row="each Side"))
        told = " ".join(groups.emptied(runner.Made(whole.sheets[0], table=self.table([["Late", 730, 3], ["In time", 730, 0]]), main=shown[0]), whole, END, shown))
        self.assertIn("“In time” has Parcels 0 but Freight 730.00", told)


class ReadyMadeChecksSayWhatTheyDidNotLeaveOut(OnMadeUpFiles):
    def test_a_check_of_the_whole_file(self):
        intent.hear("check these receipts except the cash ones", None)
        self.assertIn("also the 3 where Mode is Cash", " ".join(removal.outside([self.gift], "check these receipts except the cash ones", END)))
        self.assertEqual(removal.outside([self.gift], "check these receipts", END), [])


if __name__ == "__main__":
    unittest.main()
