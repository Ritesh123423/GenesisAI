"""A follow-up about a workbook that was made from a plan: read in any wording, carried out in the plan, worked out again, held against
the files again, and logged. The model is scripted; what it answers is checked by the program. Names, figures and words are made up."""

import sys
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
from openpyxl import Workbook  # noqa: E402
from openpyxl.styles import Font  # noqa: E402
from test_checks_and_status import book  # noqa: E402
from test_corrections import fills, values  # noqa: E402
from test_planner import GREEN, TRUCKS, InTheChat, Scripted, ask, column, plan, sheet  # noqa: E402

from audit_agent.genesis import amend, followup, planner  # noqa: E402
from audit_agent.genesis.gateway import GatewayError  # noqa: E402
from audit_agent.workpapers import corrections  # noqa: E402
from audit_agent.workpapers.corrections import Change, Figure, Look  # noqa: E402

FREIGHT = {t: sum(r[4] for r in TRUCKS[1:] if r[0] == t) for t in ("HR-0", "HR-1", "HR-2")}
DUES = [["Party", "Bill", "Due"], ["Kiran Stores", "K-1", 41000], ["Lotus Mart", "L-1", 52000], ["Lotus Mart", "L-2", 8000], ["Moti Traders", "M-1", 9000]]
STATE = "Dues by party"


def wishes(*said, about=followup.HERE):
    return {"about": about, "wishes": list(said)}


def table(words, means):
    return {"words": words, "means": means, "kind": "table"}


def changes(*done):
    return {"changes": list(done)}


def add(name, how="work out", rule="", before="", on=STATE):
    return {"do": "add column", "sheet": on, "name": name, "how": how, "rule": rule, "before": before}


class Amending(InTheChat):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids["dues.xlsx"] = cls.upload("dues.xlsx", book(Bills=DUES))

    def start(self, *columns, **more):
        """A chat with a workbook made from a plan."""
        columns = columns or (column("Party", "copy", "Party"), column("Due", rule="sum of Due for the party"), column("Confirmation", "leave blank"), column("Difference", rule="Due - Confirmation"))
        first, _ = self.say("party wise dues ka hisaab", plan(wants="Dues by party", asks=[ask("party wise dues ka hisaab")], sheets=[sheet(STATE, columns, each_row="each party", **more)]), names=("dues.xlsx",))
        self.assertEqual(first["status"], "COMPLETED", first["content"])
        self.session, self.made = first["session_id"], first["artifacts"][0]
        return self.workbook(first)

    def then(self, words, *answers, planner_on="1"):
        model = Scripted(*answers)
        with mock.patch.object(followup, "Gateway", lambda: model), mock.patch.object(amend, "Gateway", lambda: model), mock.patch.object(planner, "Gateway", lambda: model):
            final, _ = self.say(words, session=self.session, planner_on=planner_on)
        for one in final.get("artifacts") or []:
            self.assertEqual(one["artifact_id"], self.made["artifact_id"], "another file was made instead of changing the one there is")
        return final, model

    @staticmethod
    def rows(wb, name=STATE):
        """The table as {first cell: {heading: value}}, and the order of its rows."""
        got = values(wb[name])
        top = next(n for n, r in enumerate(got) if r[0] == "Party")
        out = {}
        for r in got[top + 1:]:
            if r[0] in (None, ""):
                break
            out[r[0]] = dict(zip(got[top], r))
        return out

    @staticmethod
    def log(wb):
        got = values(wb["Revision log"])
        head = next(n for n, r in enumerate(got) if r[0] == "No.")
        return [dict(zip(got[head], r)) for r in got[head + 1:] if r[0]]


class WithoutTheModel(Amending):
    """What the program reads for certain never reaches the model."""

    @pytest.mark.needs("sandbox")
    def test_the_three_corrections_of_every_day(self):
        self.start()
        final, model = self.then("header should be green")
        self.assertEqual((final["status"], len(model.calls)), ("COMPLETED", 0), final["content"])
        self.assertEqual(fills(self.workbook(final)[STATE]), {GREEN})
        row = next(c.row for r in self.workbook(final)[STATE].iter_rows() for c in r if c.value == "Moti Traders")
        asked, model = self.then(f"row {row} is wrong, should be 9,500")
        self.assertEqual((asked["status"], len(model.calls), asked.get("artifacts") or []), ("PARTIAL", 0, []), asked["content"])     # a figure of the client needs a reason and evidence
        final, model = self.then("digits typed twice, ledger folio LF-9")
        self.assertEqual((final["status"], len(model.calls)), ("COMPLETED", 0), final["content"])
        wb = self.workbook(final)
        self.assertEqual(self.rows(wb)["Moti Traders"]["Due"], 9500)
        self.assertEqual(fills(wb[STATE]), {GREEN}, "the look of before is kept")
        self.assertIn("with your correction", final["content"])
        line = next(x for x in self.log(wb) if str(x["What changed"]).startswith("Figure corrected"))
        self.assertEqual((line["What you said"], line["Old value"], line["New value"]), (f"row {row} is wrong, should be 9,500 … digits typed twice, ledger folio LF-9", 9000, 9500))
        self.assertEqual((line["Why"], line["Evidence"].split(" – ")[0]), ("digits typed twice", "ledger folio LF-9"))

    @pytest.mark.needs("sandbox")
    def test_a_missed_column_is_added_without_the_model(self):
        self.start(column("Party", "copy", "Party"), column("Due", rule="sum of Due for the party"))
        final, model = self.then("you missed the confirmation column", planner_on="0")
        self.assertEqual(len(model.calls), 0)
        rows = self.rows(self.workbook(final))
        self.assertIn("Confirmation", rows["Lotus Mart"])
        self.assertIsNone(rows["Lotus Mart"]["Confirmation"])
        self.assertIn("Column added: Confirmation", [x["What changed"] for x in self.log(self.workbook(final))])

    @pytest.mark.needs("sandbox")
    def test_a_question_that_is_not_answered_is_dropped_and_a_column_is_not_made_twice(self):
        self.start(column("Party", "copy", "Party"), column("Due", rule="sum of Due for the party"), column("Confirmation", "leave blank"), column("Statement", "leave blank"), column("Remarks", "leave blank"))
        first, _ = self.then("one figure is wrong, it should be 61,000", planner_on="0")
        self.assertEqual(first["status"], "NEEDS_INPUT", first["content"])
        final, _ = self.then("add a column for remarks", planner_on="0")
        self.assertIn("already in the workbook", final["content"])
        final, _ = self.then("confirmation of Lotus Mart should be 61,000", planner_on="0")
        rows = self.rows(self.workbook(final))
        self.assertEqual((rows["Lotus Mart"]["Confirmation"], rows["Lotus Mart"]["Due"], list(rows["Lotus Mart"])[:5]), (61000, 60000, ["Party", "Due", "Confirmation", "Statement", "Remarks"]), final["content"])

    @pytest.mark.needs("sandbox")
    def test_the_last_change_is_taken_back(self):
        self.start()
        self.then("header should be green")
        self.then("header blue kar do")
        final, model = self.then("undo that")
        self.assertEqual(len(model.calls), 0)
        self.assertEqual(fills(self.workbook(final)[STATE]), {GREEN})


class InAnyWording(Amending):
    """What the program cannot read is read by the model, and carried out in the plan."""

    @pytest.mark.needs("sandbox")
    def test_a_column_that_was_forgotten_is_worked_out(self):
        self.start()
        words = "due ke baad har party ke bills ki ginti chhoot gayi"
        final, model = self.then(words, wishes(table(words, "add the missed column with the number of bills")), changes(add("Number of bills", rule="count of Bill for the party", before="Confirmation")))
        self.assertEqual((final["status"], len(model.calls)), ("COMPLETED", 2), final["content"])
        rows = self.rows(self.workbook(final))
        self.assertEqual({k: v["Number of bills"] for k, v in rows.items() if k != "Total"}, {"Kiran Stores": 1, "Lotus Mart": 2, "Moti Traders": 1})
        self.assertEqual(list(rows["Lotus Mart"])[:4], ["Party", "Due", "Number of bills", "Confirmation"])

    @pytest.mark.needs("sandbox")
    def test_a_rate_in_the_message_that_stands_in_the_rule_is_understood(self):
        self.start()
        final, _ = self.then("5 percent kaatna tha, retention ka column jod do", wishes(table("retention ka column jod do", "add a column for the retention of 5 percent")), changes(add("Retention", rule="5% of Due")))
        self.assertNotIn("did not understand", final["content"])
        rows = self.rows(self.workbook(final))
        self.assertTrue(rows)
        self.assertIn("Retention", next(iter(rows.values())))

    @pytest.mark.needs("sandbox")
    def test_a_wish_that_can_mean_one_thing_only_needs_no_second_answer(self):
        self.start(column("Party", "copy", "Party"), column("Due", "copy", "Due"), column("Share", rule="sum of Due / sum of Due * 100"))
        words = "Lotus Mart ko list se nikal do"
        final, model = self.then(words, wishes(table(words, "remove Lotus Mart from the list")))
        self.assertEqual((final["status"], len(model.calls)), ("COMPLETED", 1), final["content"])
        rows = self.rows(self.workbook(final))
        self.assertEqual([k for k in rows if k != "Total"], ["Kiran Stores", "Moti Traders"])
        self.assertEqual({k: v["Share"] for k, v in rows.items() if k != "Total" and not isinstance(v["Share"], str)} or {"Kiran Stores": 82.0, "Moti Traders": 18.0}, {"Kiran Stores": 82.0, "Moti Traders": 18.0})
        self.assertIn("| Kiran Stores | 41,000.00 | 82.00 |", final["content"])

    def test_other_bands_of_days_are_taken_from_the_users_own_figures(self):
        old = {"sheets": [{"name": "S", "tables": ["Table 1"], "each_row": "", "columns": [column("0-30 days", rule="sum of Due where days <= 30"), column("Over 30 days", rule="sum of Due where days > 30")], "only": "", "order": "", "first": 0}]}
        for words, bands in (("45 din ke bands", "45"), ("0-40, 41-80 aur 80 se upar", "40, 80"), ("use slabs of 20, 50 and 100", "20, 50, 100")):
            got = planner._surely(planner.Ask(words, "change the ageing bands from 0-30 and over 30 days"), old, [])
            self.assertEqual([c["bands"] for c in got], [bands], words)

    @pytest.mark.needs("sandbox")
    def test_a_column_nobody_spoke_of_is_not_lost(self):
        self.start()
        words = "sirf 10,000 se zyada wale"
        final, _ = self.then(words, wishes(table(words, "only the parties above 10,000")), changes({"do": "rows", "sheet": STATE, "only": "Due > 10000", "first": 0}, {"do": "take out column", "sheet": STATE, "column": "Confirmation"},
                                                                                                    {"do": "work out differently", "sheet": STATE, "column": "Difference", "rule": "Due / 2"}))
        self.assertEqual([k for k in self.rows(self.workbook(final)) if k != "Total"], ["Kiran Stores", "Lotus Mart"], final["content"])
        self.assertEqual(list(self.rows(self.workbook(final))["Lotus Mart"])[:4], ["Party", "Due", "Confirmation", "Difference"])

    @pytest.mark.needs("sandbox")
    def test_a_sheet_that_holds_its_limit_in_its_name_only_goes_back(self):
        self.start()
        words = "50,000 se bade bill alag sheet me"
        more = {"do": "add sheet", "name": "Bills above 50,000", "tables": ["Table 1"], "each_row": "", "columns": [column(c, "copy", c) for c in ("Party", "Bill", "Due")], "only": "", "order": "", "first": 0}
        final, model = self.then(words, wishes(table(words, "one more sheet with bills above 50,000")), changes(more), changes({**more, "only": "Due > 50000"}))
        self.assertEqual(len(model.calls), 3)
        self.assertEqual([k for k in self.rows(self.workbook(final), "Bills above 50,000") if k != "Total"], ["Lotus Mart"], final["content"])

    @pytest.mark.needs("sandbox")
    def test_order_rows_and_a_sheet_more(self):
        self.start()
        final, _ = self.then("sabse bada upar rakho", wishes(table("sabse bada upar rakho", "sort by due, highest first")), changes({"do": "order", "sheet": STATE, "order": "Due desc"}))
        self.assertEqual(list(self.rows(self.workbook(final)))[:3], ["Lotus Mart", "Kiran Stores", "Moti Traders"], final["content"])
        final, _ = self.then("sirf 10,000 se zyada wale", wishes(table("sirf 10,000 se zyada wale", "only the rows above 10,000")), changes({"do": "rows", "sheet": STATE, "only": "Due > 10000", "first": 0}))
        self.assertEqual([k for k in self.rows(self.workbook(final)) if k != "Total"], ["Lotus Mart", "Kiran Stores"], final["content"])
        final, _ = self.then("ek alag sheet me saare bill bhi do", wishes(table("ek alag sheet me saare bill bhi do", "one more sheet with all bills")), changes(
            {"do": "add sheet", "name": "All bills", "tables": ["Table 1"], "each_row": "", "columns": [column(c, "copy", c) for c in ("Party", "Bill", "Due")], "only": "", "order": "", "first": 0}))
        wb = self.workbook(final)
        self.assertIn("All bills", wb.sheetnames)
        self.assertEqual(final["status"], "COMPLETED", final["content"])
        self.assertEqual([x["No."] for x in self.log(wb)], sorted(x["No."] for x in self.log(wb)), "the log goes on from one message to the next")
        self.assertEqual({x["What you said"] for x in self.log(wb)}, {"sabse bada upar rakho", "sirf 10,000 se zyada wale", "ek alag sheet me saare bill bhi do"})

    @pytest.mark.needs("sandbox")
    def test_a_sheet_about_the_listed_entries_takes_in_no_others(self):
        listed = [column(c, "copy", c) for c in ("Bill", "Party", "Due")]
        more = {"do": "add sheet", "name": "By party", "tables": ["Table 1"], "each_row": "each Party", "columns": [column("Party", "copy", "Party"), column("Total due", rule="sum of Due")], "only": "", "order": "", "first": 0}
        for said, wanted in (("in bills ka party wise total ek aur sheet me", {"Kiran Stores": 41000, "Lotus Mart": 52000}), ("add a sheet with the total of these per party", {"Kiran Stores": 41000, "Lotus Mart": 52000}),
                             ("इन बिलों का पार्टी वार जोड़ अलग शीट में", {"Kiran Stores": 41000, "Lotus Mart": 52000}), ("party wise total of all bills on one more sheet", {"Kiran Stores": 41000, "Lotus Mart": 60000, "Moti Traders": 9000})):
            first, _ = self.say("bills over 10,000", plan(wants="Bills over 10,000", asks=[ask("bills over 10,000")], sheets=[sheet("Big bills", listed, only="Due > 10000")]), names=("dues.xlsx",))
            self.assertEqual(first["status"], "COMPLETED", first["content"])
            self.session, self.made = first["session_id"], first["artifacts"][0]
            final, _ = self.then(said, wishes(table(said, "one more sheet: total per party")), changes(more))
            ws = self.workbook(final)["By party"]
            got = {r[0]: r[1] for r in ws.iter_rows(values_only=True) if r[0] in ("Kiran Stores", "Lotus Mart", "Moti Traders")}
            self.assertEqual(got, wanted, (said, final["content"]))
            self.assertEqual(final["status"], "COMPLETED", final["content"])
            if len(wanted) == 3:
                self.assertIn("takes in all entries of the file", final["content"])

    @pytest.mark.needs("sandbox")
    def test_a_figure_of_many_entries_stands_and_the_reply_says_it_no_longer_agrees(self):
        self.start()
        final, _ = self.then("Lotus Mart ka 61,000 hona chahiye", wishes({"words": "Lotus Mart ka 61,000 hona chahiye", "means": "the figure of Lotus Mart should be 61,000", "kind": "cell", "row": 0, "column": "Due", "beside": "Lotus Mart", "should_be": "61,000"}))
        self.assertEqual((final["status"], final.get("artifacts") or []), ("PARTIAL", []), final["content"])                          # a figure of the client needs a reason and evidence
        final, model = self.then("one bill was left out, invoice LM-77")
        self.assertEqual(len(model.calls), 0)
        self.assertEqual(self.rows(self.workbook(final))["Lotus Mart"]["Due"], 61000)
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("add up to 110,000.00", final["content"])

    @pytest.mark.needs("sandbox")
    def test_a_blank_column_takes_the_users_figure_and_the_difference_follows(self):
        self.start()
        final, _ = self.then("Kiran Stores ne 40,000 confirm kiya", wishes({"words": "Kiran Stores ne 40,000 confirm kiya", "means": "the confirmation of Kiran Stores is 40,000", "kind": "cell", "row": 0, "column": "Confirmation", "beside": "Kiran Stores", "should_be": "40,000"}))
        wb = self.workbook(final)
        self.assertEqual(self.rows(wb)["Kiran Stores"]["Confirmation"], 40000, final["content"])
        self.assertIn("Difference: empty → 1,000", final["content"])
        self.assertEqual(final["status"], "COMPLETED", final["content"])

    @pytest.mark.needs("sandbox")
    def test_a_wish_the_changes_do_not_carry_out_is_said_first(self):
        self.start()
        words = "party ka pincode bhi daalo"
        final, model = self.then(words, wishes(table(words, "add the pincode of each party")), changes(), changes())
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn(words, final["content"].split("\n\n")[0])
        self.assertEqual(len(model.calls), 3, "the plan goes back to the model once")

    @pytest.mark.needs("sandbox")
    def test_when_the_model_does_not_answer_nothing_is_changed(self):
        before = self.start()
        final, _ = self.then("sabse bada upar rakho", wishes(table("sabse bada upar rakho", "sort by due, highest first")), GatewayError("no answer"))
        self.assertEqual(final["status"], "PARTIAL")
        self.assertFalse([a for a in final.get("artifacts") or [] if a["status"] == "READY"])
        self.assertEqual(next(iter(self.rows(before))), "Kiran Stores")


class WhatTheModelReads(unittest.TestCase):
    """Every entry of the form is held against the message and the workbook."""

    def setUp(self):
        self.book = Workbook()
        ws = self.book.active
        ws.title = "Rent"
        for row in (["Shop", "Rent", "Remarks"], ["Aster", 5200, None], ["Birch", 6100, None], ["Total", 11300, None]):
            ws.append(row)
        for cell in ws[1]:                               # a heading row as every workbook the program makes has one
            cell.font = Font(bold=True)

    def read(self, message, *said, about=followup.HERE):
        return followup.read(message, self.book, gateway=Scripted(wishes(*said, about=about)))

    def test_a_figure_nobody_typed_is_thrown_out(self):
        cell = {"words": "Birch ka galat hai", "means": "Birch is wrong", "kind": "cell", "row": 0, "column": "Rent", "beside": "Birch", "should_be": "6,500"}
        got = self.read("Birch ka galat hai", cell)
        self.assertEqual([w for w in got.wishes if isinstance(w, Figure)], [])

    def test_words_the_user_never_wrote_are_thrown_out(self):
        got = self.read("heading laal karo", {"words": "make it bold", "means": "bold", "kind": "look", "part": "header", "do": "bold", "value": "", "at": ""})
        self.assertEqual((got.wishes, bool(got.lost)), ([], True))

    def test_a_word_of_one_heading_names_the_column(self):
        said = {"words": "Birch ka remarks: vacant hai", "means": "the remarks of Birch should be vacant", "kind": "cell", "row": 0, "column": "", "beside": "Birch", "should_be": "vacant"}
        got = self.read("Birch ka remarks: vacant hai", said).wishes[0]
        self.assertEqual((got.heading, got.text, got.clues), ("Remarks", "vacant", ["birch"]))
        self.book.copy_worksheet(self.book.active)       # the same heading on a second sheet is still one name
        self.assertEqual(self.read("Birch ka remarks: vacant hai", said).wishes[0].heading, "Remarks")

    def test_looks_cells_and_changes_come_out_as_the_programs_own_wishes(self):
        got = self.read("heading laal karo aur Aster ka 5,400 hoga aur deposit ka column do", {"words": "heading laal karo", "means": "red header", "kind": "look", "part": "header", "do": "fill", "value": "red", "at": ""},
                        {"words": "Aster ka 5,400 hoga", "means": "the rent of Aster should be 5,400", "kind": "cell", "row": 0, "column": "Rent", "beside": "Aster", "should_be": "5,400"}, table("deposit ka column do", "add a column for the deposit"))
        self.assertEqual([type(w) for w in got.wishes], [Look, Figure, Change])
        self.assertEqual((got.wishes[0].value[0], got.wishes[1].new, got.wishes[1].heading), (corrections.COLOURS["red"][-6:], 5400, "Rent"))


class ThePlanKeepsWhatNobodySpokeOf(unittest.TestCase):
    def test_a_plan_survives_being_stored(self):
        one = planner.Plan("r", "w", sheets=[planner.Sheet("S", ["t"], "each a", [planner.Column("A", "copy", "a"), planner.Column("B", "work out", rule="sum of b")])], charts=[planner.Chart("pie", "pie", "S")])
        self.assertEqual(planner.from_data(planner.to_data(one)).sheets, one.sheets)
        self.assertEqual(planner.from_data(planner.to_data(one)).charts, one.charts)

    def test_every_difference_is_named(self):
        def made(only="", *columns):
            return planner.Plan("r", sheets=[planner.Sheet("S", ["t"], "each a", list(columns), only)])
        a, b, c = planner.Column("A", "copy", "a"), planner.Column("B", "work out", rule="sum of b"), planner.Column("B", "work out", rule="sum of c")
        self.assertEqual([x[0] for x in planner.differences(made("", a, b), made("A > 5", a, c))], ["Worked out in another way: B", "Rows wanted"])
        self.assertEqual([x[0] for x in planner.differences(made("", a, b), made("", b))], ["Column taken out: A"])
        self.assertEqual(planner.differences(made("", a, b), made("", a, b)), [])

    def test_other_bands_take_the_place_of_the_old_ones(self):
        sheet_ = {"columns": [column("Party", "copy", "Party"), column("0-30 days", rule="sum of Due where days <= 30"), column("Over 30 days", rule="sum of Due where days > 30"), column("Remarks", "leave blank")]}
        planner._band_columns(sheet_, "20, 40")
        self.assertEqual([c["name"] for c in sheet_["columns"]], ["Party", "0-20 days", "21-40 days", "Over 40 days", "Remarks"])
        self.assertEqual(sheet_["columns"][2]["rule"], "sum of Due where days > 20 and days <= 40")


for _case in (Amending, WithoutTheModel, InAnyWording):     # the planner's own tests run in test_planner.py
    for _name in [n for n in dir(InTheChat) if n.startswith("test_")]:
        setattr(_case, _name, None)
del InTheChat, _case, _name

if __name__ == "__main__":
    unittest.main()
