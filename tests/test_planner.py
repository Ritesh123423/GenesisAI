"""Any wording becomes a plan that is held against the files. The model is scripted here: these tests check what the program does with
an answer, right or wrong, and never how clever a model is. The words of the requests are made up for the tests."""

import copy
import io
import json
import re
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
import test_phase_a as base  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from test_checks_and_status import book, no_model  # noqa: E402
from test_corrections import PAGE, PAYROLL, fills  # noqa: E402

from audit_agent.agent import planned_work, task_router  # noqa: E402
from audit_agent.genesis import knowledge, planner  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.genesis.gateway import GatewayError, Reply  # noqa: E402
from audit_agent.tools import loan_review  # noqa: E402
from audit_agent.workpapers import asked, checks, corrections, maker  # noqa: E402

GREEN, BLUE = corrections.COLOURS["green"][-6:], corrections.COLOURS["blue"][-6:]
TRUCKS = [["Truck", "Trip Date", "Driver", "Km", "Freight"], *[[f"HR-{n % 3}", datetime(2025, 5, n + 1), f"Driver {n}", 100 + n, 2000 + 10 * n] for n in range(9)]]


def column(name, how="work out", rule=""):
    return {"name": name, "how": how, "rule": rule}


def sheet(name="Freight by truck", columns=(), tables=("Table 1",), **more):
    return {"name": name, "tables": list(tables), "each_row": "", "columns": list(columns), "only": "", "order": "", "first": 0, **more}


def plan(**more):
    return {"wants": "", "asks": [], "procedures": [], "sheets": [], "looks": [], "question": "", **more}


def ask(words, means=""):
    return {"words": words, "means": means or words}


class Scripted:
    """Gives the answers of a list one after the other and keeps what it was asked. An exception in the list is raised.
    The second look at a plan ("which part delivers this wish?") is a question of its own: ``missing`` names the wishes nothing delivers."""

    def __init__(self, *answers, missing=()):
        self.answers, self.calls, self.missing, self.checked = list(answers), [], tuple(missing), []

    def ask(self, call):
        if call.role == "checking":
            self.checked.append(call)
            wishes = dict(re.findall(r"^(wish \d+): (.*)$", call.messages[-1]["content"], re.M))
            data = {k: {"looked_for": v[:40], "delivered_by": "nothing" if any(m in v for m in self.missing) else call.schema["properties"][k]["properties"]["delivered_by"]["enum"][0]} for k, v in wishes.items()}
            return Reply(json.dumps(data), data, "scripted", "scripted", 0.0, {})
        self.calls.append(call)
        answer = self.answers.pop(0) if self.answers else GatewayError("nothing more in the script")
        if isinstance(answer, Exception):
            raise answer
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return Reply(text, None if isinstance(answer, str) else copy.deepcopy(answer), "scripted", "scripted", 0.0, {})


def files(**books):
    folder = Path(tempfile.mkdtemp())
    for name, data in books.items():
        (folder / f"{name}.xlsx").write_bytes(data)
    return folder


class ThePlanIsHeldAgainstTheFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = Evidence(files(trips=book(Log=TRUCKS)), quick=True)

    def make(self, request, *answers):
        model = Scripted(*answers)
        return *planner.make(request, self.evidence, gateway=model), model

    def test_the_model_sees_headings_and_five_rows_and_no_more(self):
        _, _, model = self.make("freight per truck", plan(asks=[ask("freight per truck")], sheets=[sheet(columns=[column("Truck", "copy", "Truck")])]))
        said = model.calls[0].messages[-1]["content"]
        self.assertIn("Truck [", said)
        self.assertIn("Driver 4", said)
        self.assertNotIn("Driver 5", said)
        self.assertLessEqual(model.calls[0].options["num_ctx"], 8192)
        self.assertNotIn("Driver 1", model.calls[0].outline.shown(), "an outside model would see no name")

    def test_a_copied_column_must_be_in_the_file(self):
        made, _, _ = self.make("freight per truck with the toll", plan(asks=[ask("freight per truck with the toll")], sheets=[sheet(columns=[
            column("Vehicle", "copy", "truck"), column("Freight", "copy", "Freight"), column("Toll", "copy", "Toll Paid")])]))
        got = {c.name: (c.how, c.source) for c in made.sheets[0].columns}
        self.assertEqual(got, {"Vehicle": ("copy", "Truck"), "Freight": ("copy", "Freight"), "Toll": ("work out", "")})

    def test_evidence_the_files_do_not_hold_stays_blank(self):
        made, _, _ = self.make("list freight and the balance confirmed", plan(asks=[ask("list freight and the balance confirmed")], sheets=[sheet(columns=[
            column("Truck", "copy", "Truck"), column("Balance confirmed", "copy", "Freight"), column("Physical count", "work out", "Km")])]))
        self.assertEqual([c.how for c in made.sheets[0].columns], ["copy", "leave blank", "leave blank"])
        self.assertEqual(len(made.blanks), 2)

    def test_a_column_that_sorts_rows_into_classes_keeps_all_rows(self):
        rule = "if Km is above 104 then 'long' otherwise 'short'"
        made, _, _ = self.make("trips with their class", plan(asks=[ask("trips with their class")], sheets=[sheet(columns=[column("Truck", "copy", "Truck"), column("Class", "work out", rule)], only="Km is above 104")]))
        self.assertEqual(made.sheets[0].only, "")
        made, _, _ = self.make("only long trips", plan(asks=[ask("only long trips")], sheets=[sheet(columns=[column("Truck", "copy", "Truck")], only="Km is above 104")]))
        self.assertEqual(made.sheets[0].only, "Km is above 104")

    def test_words_nobody_answers_are_named(self):
        made, _, _ = self.make("freight per truck and also the insurance premium", plan(asks=[ask("freight per truck")], sheets=[sheet(columns=[column("Truck", "copy", "Truck")])]))
        self.assertEqual(made.uncovered, ["insurance premium"])

    def test_wishes_the_user_never_voiced_are_dropped(self):
        made, _, _ = self.make("freight per truck", plan(asks=[ask("freight per truck"), ask("send it by email to the client")], sheets=[sheet(columns=[column("Truck", "copy", "Truck")])],
                                                         looks=[{"words": "bold header", "part": "header", "do": "bold", "value": "", "at": ""}]))
        self.assertEqual([a.words for a in made.asks], ["freight per truck"])
        self.assertEqual(made.looks, [])

    def test_looks_in_three_languages(self):
        for words in ("make the header green", "heading ka rang hara kar do", "हेडर हरा करो"):
            made, _, _ = self.make(f"freight per truck, {words}", plan(asks=[ask("freight per truck"), ask(words)], sheets=[sheet(columns=[column("Truck", "copy", "Truck")])]))
            self.assertEqual([(x.part, x.do, x.value[0][-6:]) for x in made.looks], [("header", "fill", GREEN)], words)
            self.assertEqual(made.uncovered, [], words)

    def test_a_limit_the_user_names_is_not_lost(self):
        said = "trucks jinka freight 2,040 se zyada hai"
        lost = plan(asks=[ask(said)], sheets=[sheet(columns=[column("Truck", "copy", "Truck"), column("Freight", "copy", "Freight")])])
        kept = plan(asks=[ask(said)], sheets=[sheet(columns=[column("Truck", "copy", "Truck"), column("Freight", "copy", "Freight")], only="Freight > 2040")])
        model = Scripted(lost, kept)
        made, _ = planner.make(said, self.evidence, gateway=model)
        self.assertIn("2040", model.calls[1].messages[-1]["content"])
        self.assertEqual((made.sheets[0].only, made.uncovered), ("Freight > 2040", []))
        made, _ = planner.make(said, self.evidence, gateway=Scripted(lost, lost))
        self.assertEqual(made.uncovered, [said], "lost twice: the reply has to say it")
        for words, only in (("not moved for 2 years", "days since Trip Date > 730"), ("above 3 lakh", "Freight > 300000"), ("older than 6 months", "Trip Date < 30-09-2025, days > 180")):
            one = planner.Plan(words, asks=[planner.Ask(words, words)], sheets=[planner.Sheet("S", only=only)])
            self.assertEqual(planner._limits_lost(one, words), [], words)

    def test_an_amount_is_held_against_an_amount_and_not_a_rate(self):
        table = SimpleNamespace(name="t", kinds={"Item": "text", "Pieces": "number", "Cost Rate": "number", "Selling Price": "number"})
        one = planner.Sheet("Items with worth < cost", ["t"], columns=[planner.Column("Item", "copy", "Item"), planner.Column("Worth", rule="Pieces * Selling Price"), planner.Column("Worth < cost", rule="Worth < Cost Rate")])
        planner._like_with_like(one, [table])
        self.assertEqual(one.columns[2].rule, "Worth < (Pieces * Cost Rate)")
        planner._listed(one)
        self.assertEqual(one.only, "Worth < (Pieces * Cost Rate)", "a list named after a condition holds only the rows that meet it")

    def test_ageing_bands_named_in_one_word_become_columns(self):
        table = SimpleNamespace(name="t", kinds={"Party": "text", "Due On": "date", "Outstanding": "number"})
        for words, last in (("receivables paper", "Over 180 days"), ("receivables with 0-45, 45-90", "Over 90 days")):
            one = planner.Sheet("Receivables", ["t"], columns=[planner.Column("Party", "copy", "Party"), planner.Column("Per ledger", "copy", "Outstanding"), planner.Column("Ageing bands", rule="bands of days from Due On"),
                                                             planner.Column("Per confirmation", "leave blank"), planner.Column("Difference", rule="Per ledger - Outstanding"), planner.Column("Remarks", "leave blank")])
            whole = planner.Plan(words, asks=[planner.Ask(words, words)], sheets=[one])
            planner._spread_bands(one, whole, [table])
            planner._band_total(one)
            planner._waits(one)
            names = [c.name for c in one.columns]
            self.assertIn(last, names)
            self.assertNotIn("Ageing bands", names)
            self.assertNotIn("Total Outstanding", names, "the total stands there already")
            self.assertEqual(bool(whole.remarks), "45" not in words, "bands nobody named are said to be mine")
            self.assertEqual([c.rule for c in one.columns if c.name == "Difference" and c.how == "leave blank"], ["Per ledger - Per confirmation"])

    def test_words_that_are_no_look_are_not_reported_as_one(self):
        said = "trucks alag sheet me do, figures ko glitter do"
        columns = [column("Truck", "copy", "Truck")]
        made, _ = planner.make(said, self.evidence, gateway=Scripted(plan(asks=[ask(said)], sheets=[sheet(columns=columns)], looks=[{"words": "alag sheet me do", "part": "sheet", "do": "fill", "value": "solid", "at": ""}])))
        self.assertEqual(made.dropped, [])
        said = "trucks ki list, header ko rainbow colour do"
        made, _ = planner.make(said, self.evidence, gateway=Scripted(plan(asks=[ask(said)], sheets=[sheet(columns=columns)], looks=[{"words": "header ko rainbow colour do", "part": "header", "do": "fill", "value": "rainbow", "at": ""}])))
        self.assertTrue(made.dropped, "a look that was asked for and is not known is said")

    def test_moved_means_up_or_down_unless_one_way_is_said(self):
        for means, rule, want in (("moved more than 20%", "Change % > 20", "Change % > 20 or Change % < -20"), ("differs by more than 5000", "Difference >= 5000", "Difference >= 5000 or Difference <= -5000"), ("changed by 10% or more", "Change % > 10%", "Change % > 10% or Change % < -10%"),
                                  ("increased more than 20%", "Change % > 20", "Change % > 20"), ("20% se zyada badha", "Change % > 20", "Change % > 20"), ("changed by more than 20%", "Freight > 5000", "Freight > 5000"), ("changed more than 20%", "absolute Change % > 20", "absolute Change % > 20")):
            one = planner.Sheet("S", ["t"], columns=[planner.Column("Moved", rule=rule)], only=rule)
            planner._both_ways(one, planner.Plan("x", asks=[planner.Ask(means, means)]))
            self.assertEqual((one.only, one.columns[0].rule), (want, want), means)

    def test_a_column_left_blank_with_a_rule_is_worked_out(self):
        said = "har truck ka freight per km"
        made, _ = planner.make(said, self.evidence, gateway=Scripted(plan(asks=[ask(said, "freight per km of each truck")], sheets=[sheet(columns=[column("Truck", "copy", "Truck"), column("Rate per km", "leave blank", "Freight / Km"), column("Remarks", "leave blank", "Remarks")])])))
        self.assertEqual([(c.name, c.how) for c in made.sheets[0].columns if c.name in ("Rate per km", "Remarks")], [("Rate per km", "work out"), ("Remarks", "leave blank")])

    def test_a_question_that_only_repeats_the_request_is_sent_back(self):
        said = "kya koi driver ne do baar trip ki"
        back = plan(wants="Did any driver make a trip twice", asks=[ask(said)], question="Did any driver make a trip twice?")
        model = Scripted(back, plan(asks=[ask(said)], sheets=[sheet(columns=[column("Driver", "copy", "Driver")], only="duplicate Driver")]))
        made, _ = planner.make(said, self.evidence, gateway=model)
        self.assertEqual((len(model.calls), len(made.sheets)), (2, 1))

    def test_two_years_are_never_added_together(self):
        rows = [["Ledger", "Group", "FY 2025-26", "FY 2024-25"], *[[f"Ledger {n}", "Admin", 100 * n, 90 * n] for n in range(1, 8)]]
        two_years = Evidence(files(expenses=book(Sheet1=rows)), quick=True)

        def answer(rule):
            return plan(asks=[ask("largest ledgers")], sheets=[sheet(columns=[column("Ledger", "copy", "Ledger"), column("Amount", "work out", rule)])])
        for rule, source in (("sum of FY 2025-26 and FY 2024-25", "FY 2025-26"), ("FY 2024-25 + FY 2025-26", "FY 2025-26"), ("FY 2025-26 less FY 2024-25", ""), ("(FY 2025-26 - FY 2024-25) / FY 2024-25 * 100", "")):
            made, _ = planner.make("largest ledgers", two_years, gateway=Scripted(answer(rule)))
            amount = next(c for c in made.sheets[0].columns if c.name == "Amount")
            self.assertEqual(amount.source, source, rule)
            if not source:
                self.assertEqual([c.source for c in made.sheets[0].columns[1:3]], ["FY 2025-26", "FY 2024-25"], "a change stands beside the figures it is made of")
            self.assertEqual(bool(made.remarks), bool(source), "the reply says which year was taken")

    def test_a_plan_that_does_nothing_goes_back_once(self):
        good = plan(asks=[ask("freight per truck")], sheets=[sheet(columns=[column("Truck", "copy", "Truck")])])
        made, _, model = self.make("freight per truck", plan(asks=[ask("freight per truck")]), good)
        self.assertEqual(len(model.calls), 2)
        self.assertIn("does nothing", model.calls[1].messages[-1]["content"])
        self.assertEqual(len(made.sheets), 1)

    def test_nothing_to_go_by_is_asked_about(self):
        made, _, _ = self.make("prepare it please", plan(wants="Prepare the table", sheets=[sheet(columns=[column("Truck", "copy", "Truck")])]))
        self.assertTrue(made.question)
        self.assertEqual(made.sheets, [])

    def test_the_usual_layout_is_put_back_and_the_users_own_column_stays(self):
        layout = knowledge.layout("working paper for cash and bank balances")
        made = planner.Plan("x", sheets=[planner.Sheet("Bank", columns=[planner.Column("Bank and account number"), planner.Column("Balance per books"), planner.Column("Branch manager")])])
        planner._put_back(made, layout)
        names = [c.name for c in made.sheets[0].columns]
        self.assertIn("Branch manager", names)
        self.assertTrue(made.cautions, "the file has no date of deposit, so the reply says how the class was reached")
        self.assertIn("Ind AS 7 class", names)
        self.assertEqual({c.name: c.how for c in made.sheets[0].columns}["Balance per bank confirmation"], "leave blank")


class EveryProcedureCanBeCalled(unittest.TestCase):
    def test_the_plain_request_of_each_reaches_its_engine(self):
        for name, (_, words) in planner.PROCEDURES.items():
            if name in ("depreciation", "payroll", "gst", "trial_balance", "paid_twice", "cash_limit", "cut_off", "loan_review"):
                wanted, engine = set(asked.keys(words)), loan_review if name == "loan_review" else checks
                self.assertTrue(wanted and wanted <= set(engine.PIECES), (name, wanted))
        self.assertTrue(task_router.full_review(planner.PROCEDURES["full_review"][1]).strong)


class WhatTheFilesLookLike(unittest.TestCase):
    def test_a_listing_over_two_years_keeps_its_own_columns(self):
        rows = [["Ledger", "Group", "FY 2025-26", "FY 2024-25"], *[[f"Ledger {n}", "Admin", 100 * n, 90 * n] for n in range(1, 8)]]
        frame = next(iter(Evidence(files(expenses=book(Sheet1=rows)), quick=True).frames.values()))
        self.assertEqual(list(frame.kinds), ["Ledger", "Group", "FY 2025-26", "FY 2024-25"])

    def test_an_invoice_amount_is_a_figure_and_an_invoice_number_is_not(self):
        rows = [["Invoice No", "Party", "Invoice Amount", "Invoice Total"], *[[f"INV/{n}", f"Party {n}", 1000 + n, 1180 + n] for n in range(6)]]
        frame = next(iter(Evidence(files(sales=book(Sheet1=rows)), quick=True).frames.values()))
        self.assertEqual((frame.kinds["Invoice Amount"], frame.kinds["Invoice Total"]), ("number", "number"))
        self.assertNotEqual(frame.kinds["Invoice No"], "number")

    def test_an_old_workbook_is_read_once(self):
        from audit_agent.tools import parser
        folder = Path(tempfile.mkdtemp())
        (folder / "old.xls").write_bytes(b"x")
        sheets = [SimpleNamespace(title=t, sheet_state=state, iter_rows=lambda values_only=True: iter([tuple(r) for r in TRUCKS])) for t, state in (("Trips", "visible"), ("Kept back", "hidden"))]
        with mock.patch.object(parser, "_load_xls_workbook", lambda path: SimpleNamespace(worksheets=sheets)):
            frames = Evidence(folder, quick=True).frames
        self.assertEqual([(f.source.split(" › ")[-1], f.hidden) for f in frames.values()], [("Trips", False), ("Kept back", True)])


class InTheChat(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids = {name: cls.upload(name, data) for name, data in {"payroll.xlsx": book(March=PAYROLL), "trips.xlsx": book(Log=TRUCKS)}.items()}

    def say(self, prompt, *answers, session=None, names=("payroll.xlsx",), planner_on="1"):
        model = Scripted(*answers)
        with mock.patch.dict(os.environ, {"GENESIS_PLANNER": planner_on}), mock.patch.object(maker, "available", lambda: ""), mock.patch.object(planned_work, "Gateway", lambda: model), \
                mock.patch.object(maker, "_ask", no_model), mock.patch.object(base.OllamaClient, "chat", no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": prompt + PAGE, "evidence_ids": [] if session else [self.ids[n] for n in names], "session_id": session})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(base.events.validate_event(name, payload), [], (name, payload))
        return found[-1][1], model

    def workbook(self, final):
        ready = [a for a in final.get("artifacts") or [] if a["status"] == "READY"]
        self.assertTrue(ready, final.get("content"))
        return load_workbook(io.BytesIO(self.raw("GET", ready[0]["download_url"])[2]))

    def test_a_check_asked_in_new_words_runs_with_the_look_asked_for(self):
        words = "karamchariyon ki katautiyan theek kati hain ya nahi dekh lo"
        final, model = self.say(f"{words}, header blue rakhna", plan(wants="Test the deductions of the payroll", asks=[ask(words), ask("header blue rakhna")], procedures=["payroll"],
                                                                   looks=[{"words": "header blue rakhna", "part": "header", "do": "fill", "value": "blue", "at": ""}]))
        self.assertEqual(len(model.calls), 1)
        self.assertIn("Bharat", final["content"])
        self.assertEqual(final["status"], "COMPLETED", final["content"])
        got = self.workbook(final)
        self.assertEqual({c for ws in got for c in fills(ws)}, {BLUE})

    def test_what_the_plan_leaves_out_is_said_first(self):
        final, _ = self.say("katautiyan dekh lo aur gratuity provision nikalo", plan(asks=[ask("katautiyan dekh lo")], procedures=["payroll"]))
        self.assertEqual(final["status"], "PARTIAL")
        self.assertTrue(final["content"].startswith("**Not finished"), final["content"][:200])
        self.assertIn("gratuity provision", final["content"].split("\n\n")[0])

    @pytest.mark.needs("sandbox")
    def test_a_table_answers_when_the_ready_made_check_does_not_fit(self):
        words = "kisi truck ka freight do baar to nahi likha"
        final, model = self.say(words, plan(asks=[ask(words)], procedures=["payroll"]), plan(asks=[ask(words)], sheets=[sheet("Repeated", columns=[column("Truck", "copy", "Truck"), column("Freight", "copy", "Freight")], only="same Truck and same Freight more than once")]),
                                names=("trips.xlsx",))
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(model.calls[1].schema["properties"]["procedures"]["maxItems"], 0)
        self.assertEqual(final["status"], "PARTIAL", final["content"])      # an empty list is never Completed: the user is asked whether it can be so
        self.assertIn("nothing found", final["content"])
        self.assertIn("did you mean other rows?", final["content"])

    def test_a_check_the_files_cannot_feed_is_not_called_done(self):
        final, _ = self.say("ghisawat ka hisaab dekho", plan(asks=[ask("ghisawat ka hisaab dekho")], procedures=["depreciation"]))
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("nothing this check can work on", final["content"])

    def test_one_short_question_and_its_answer(self):
        first, _ = self.say("isko bana do", plan(wants="Prepare it"))
        self.assertEqual(first["status"], "NEEDS_INPUT")
        second, model = self.say("vetan ki katautiyan jaanch lo", plan(asks=[ask("vetan ki katautiyan jaanch lo")], procedures=["payroll"]), session=first["session_id"])
        self.assertIn("isko bana do", model.calls[0].messages[-1]["content"])
        self.assertEqual(second["status"], "COMPLETED", second["content"])

    def test_what_the_program_reads_by_itself_needs_no_plan(self):
        final, model = self.say("Check PF, ESI, professional tax and net pay")
        self.assertEqual(model.calls, [])
        self.assertIn("Bharat", final["content"])

    def test_the_planner_can_be_switched_off(self):
        _, model = self.say("karamchariyon ki katautiyan theek hain kya", planner_on="0")
        self.assertEqual(model.calls, [])


if __name__ == "__main__":
    unittest.main()
