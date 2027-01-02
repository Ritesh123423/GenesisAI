"""What a provider outside this computer gets of an engagement it was approved for: no name that stands in any file of the engagement, in no
spelling, and no company, also in small letters. And no model checks its own plan when another one may be asked. The files are made up, and
nothing is sent anywhere: the provider outside is a list."""

import datetime as dt
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
import test_phase_a as base  # noqa: E402
from test_checks_and_status import book  # noqa: E402
from test_planner import ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import gateway, names, planner  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.genesis.gateway import Call, Gateway, GatewayError, NotPermitted, Outline, Policy, mask_names  # noqa: E402

D = dt.date
# what a ferry company bought; the last three vendors stand below the five rows that may be shown
BILLS = [["Bill", "Billed On", "Vendor", "Head", "Amount"], *([f"F-{n}", D(2026, 1, n + 2), who, "Repairs", 1000 * n] for n, who in enumerate(
    ("Kohinoor Ropes", "Lata Marine", "Nirmal Paints", "Ojas Diesel", "Pallavi & Sons", "Quadir Anchors", "Rukmini Sails", "Tarini Floats"), 1))]
BOARD = [["Director", "Seat", "Fees"], ["Rakesh Bhandari", "Chair", 45000], ["Sunaina", "Member", 30000], ["Usha Vaidya", "Member", 30000]]
OWNERS = [["Boat", "Skipper", "Mode", "Trips"], ["B-1", "Wasim Yadav", "Cash", 4], ["B-2", "Zoya Abraham", "UPI", 6]]


class Model(gateway.Provider):
    """A model that keeps what it was sent and gives the same answer every time."""

    def __init__(self, name, model, local, answer='{"task": "ok"}', parameters="7B"):
        self.name, self.model, self.local, self.answer, self.parameters, self.got = name, model, local, answer, parameters, []

    def reachable(self):
        return True, ""

    def models(self):
        return [{"provider": self.name, "model": m, "size_gb": 1, "parameters": p, "family": "", "local": self.local} for m, p in
                (zip(self.model, self.parameters) if isinstance(self.model, tuple) else [(self.model, self.parameters)])]

    def chat(self, model, messages, *, timeout, json_mode, options):
        self.got.append((model, json.dumps(messages, ensure_ascii=False)))
        return self.answer(messages, options) if callable(self.answer) else self.answer, {}


def opened(*providers, home):
    gw = Gateway(home, providers=list(providers))
    gw.policy = Policy({"cloud": True}, {"cloud": True}, {"cloud": ["E1"]})
    return gw


class InAFolder(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)
        self.addCleanup(gateway.configure)

    def log(self):
        return [json.loads(line) for line in (self.home / "model_usage.jsonl").read_text(encoding="utf-8").splitlines()]


class EveryNameIsReplaced(InAFolder):
    def test_in_any_case_and_spacing_and_whole_words_only(self):
        known = ["Lata Marine", "Pallavi & Sons", "Rakesh Bhandari"]
        for text, want in (("pay LATA  marine 500", "pay name 1 500"), ("pallavi and sons ka bill, Pallavi & Sons", "name 2 ka bill, name 2"), ("rakesh bhandari's fee", "name 3's fee"), ("latakia marinade", "latakia marinade"),
                           ("लता मरीन", "लता मरीन"), ("nothing here", "nothing here")):
            self.assertEqual(mask_names(text, known), want, text)
        self.assertEqual(mask_names("लता मरीन को 500", ["लता मरीन"]), "name 1 को 500")
        self.assertEqual(mask_names("pay Lata Marine", []), "pay Lata Marine")

    def test_a_part_of_a_name_goes_too_and_an_everyday_word_stays(self):
        known = ["Lata Marine", "Lata Naval", "Rakesh Bhandari", "General Stores Ledger"]
        self.assertEqual(mask_names("Rakesh got more than Lata, see the general ledger", known), "name 3 got more than (name), see the general ledger")
        self.assertEqual(mask_names("marine wise", known, {"marine"}), "marine wise")       # a heading of the table

    def test_a_company_in_small_letters(self):
        for text, want in (("is sagar trawlers pvt ltd a related party", "is (name) a related party"), ("balance of sagar trawlers private limited", "balance of (name)"), ("Is Sagar Trawlers Pvt Ltd one?", "Is (name) one?"),
                           ("paid to Mistry & Sons Ltd", "paid to (name)"), ("hdfc bank charges", "(name) charges"), ("Steel Authority of Assam Ltd owes", "(name) owes")):
            self.assertEqual(Outline().cover(text), want)

    def test_a_question_without_a_company_stays_as_it_is(self):
        for text in ("how do I test a bank reconciliation", "what is the time allowed by the bank", "the opening bank balance and the closing bank balance", "the work was limited to sales", "is a limited review an audit?",
                     "how is a private limited company audited"):
            self.assertEqual(Outline().cover(text), text)


class WhichColumnsHoldNames(unittest.TestCase):
    def test_by_the_heading_or_by_what_stands_in_it(self):
        of = Evidence(files(bills=book(Bills=BILLS), board=book(Board=BOARD), boats=book(Boats=OWNERS)), quick=True)
        found = names.in_frames(of.frames.values())
        for who in ("Kohinoor Ropes", "Tarini Floats", "Pallavi & Sons", "Rakesh Bhandari", "Sunaina", "Wasim Yadav", "Zoya Abraham"):       # "Skipper" is in no list of headings
            self.assertIn(who, found)
        for other in ("Repairs", "Cash", "UPI", "F-1", "B-1", "Chair"):
            self.assertNotIn(other, found)

    def test_the_company_in_a_title(self):
        of = Evidence(files(bills=book(Bills=[["Jaladoot Ferries Pvt Ltd"], ["Purchases from 01-01-2026 to 31-03-2026"], [], *BILLS])), quick=True)
        self.assertIn("Jaladoot Ferries Pvt Ltd", names.in_frames(of.frames.values()))


class WhatTheProviderGets(InAFolder):
    def sent(self, call, known=()):
        outside = Model("cloud", "far-model", False)
        gateway.configure(names=lambda engagement: known if engagement == "E1" else self.fail("names of another engagement"))
        opened(outside, home=self.home).ask(call)
        return outside.got[0][1]

    def test_no_name_of_the_files_also_below_the_rows_that_are_shown(self):
        call = Call("planning", [{"role": "user", "content": "the file"}], engagement_id="E1", json_keys=("task",), instruction="Plan.", request="bills of TARINI floats and Kohinoor Ropes above 4,000, not what rakesh Bhandari signed",
                    outline=Outline([{"headings": BILLS[0], "rows": BILLS[1:6]}, {"headings": ["Month", "Tarini Floats", "Total"], "rows": []}]))
        got = self.sent(call, ("Tarini Floats", "Kohinoor  Ropes", "Rakesh Bhandari"))
        for secret in ("tarini", "floats", "kohinoor", "rakesh", "bhandari", "lata", "pallavi"):
            self.assertNotIn(secret, got.casefold())
        row = next(line for line in got.split("\\n") if "row 1" in line)
        called = row.split(" | ")[2]
        self.assertIn(f"and {called} above 4,000", got)      # the same name has one number in the request and in the rows
        self.assertEqual(got.split("TABLES")[0].count("name"), 3, got)
        self.assertIn("Vendor", got)

    def test_a_heading_that_is_a_name_is_covered_and_protects_no_part_of_it(self):
        """A table with a column for each party: the party may stand in a row that is shown as well, and the message may say one word of it."""
        call = Call("planning", [{"role": "user", "content": "the file"}], engagement_id="E1", json_keys=("task",), instruction="Plan.", request="kohinoor and tarini by month",
                    outline=Outline([{"headings": BILLS[0], "rows": BILLS[1:6]}, {"headings": ["Month", "Kohinoor Ropes", "Tarini Floats"], "rows": []}]))
        got = self.sent(call, ("Kohinoor Ropes", "Tarini Floats")).casefold()
        for secret in ("kohinoor", "ropes", "tarini", "floats"):
            self.assertNotIn(secret, got)
        self.assertIn("by month", got)

    def test_without_a_table_too(self):
        got = self.sent(Call("chat", [{"role": "user", "content": "may sunaina get 30,000?"}], engagement_id="E1"), ("Sunaina",))
        self.assertIn("may name 1 get 30,000?", got)

    def test_names_that_cannot_be_looked_up_stop_the_call(self):
        outside = Model("cloud", "far-model", False)

        def unreadable(engagement):
            raise NotPermitted("The names in “bills.xlsx” could not be read, so they could not be covered and nothing was sent.")
        gateway.configure(names=unreadable)
        with pytest.raises(GatewayError, match="nothing was sent"):
            opened(outside, home=self.home).ask(Call("chat", [{"role": "user", "content": "x"}], engagement_id="E1"))
        self.assertEqual(outside.got, [])


class TheNamesOfAnEngagement(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, data in {"bills.xlsx": book(Bills=BILLS), "board.xlsx": book(Board=BOARD)}.items():
            cls.upload(name, data)

    def test_all_its_files_and_the_client_itself(self):
        of = names.OfEngagements(self.state.platform.db)
        found = of(self.engagement)
        self.assertLessEqual({"Tarini Floats", "Rakesh Bhandari", "Sunaina"}, set(found))
        with self.state.platform.db.connect() as db:
            client = db.execute("SELECT o.name FROM organisations o JOIN engagements e ON e.org_id=o.id WHERE e.id=?", (self.engagement,)).fetchone()[0]
        self.assertIn(client, found)
        self.assertEqual(of("another-engagement"), ())
        with mock.patch.object(names, "in_frames", side_effect=AssertionError("read twice")):
            self.assertEqual(of(self.engagement), found)

    def test_a_file_that_cannot_be_read_is_said_by_name(self):
        of = names.OfEngagements(self.state.platform.db)
        with mock.patch("audit_agent.genesis.evidence.Evidence", side_effect=OSError("damaged")), self.assertRaisesRegex(NotPermitted, r"“.+” could not be read"):
            of(self.engagement)

    def test_the_running_program_knows_where_to_ask(self):
        self.assertIsInstance(self.state.model_runtime.names, names.OfEngagements)
        self.state.model_runtime.apply(None)
        self.assertIs(gateway._local.names, self.state.model_runtime.names)


class NoModelChecksItsOwnPlan(InAFolder):
    def asked(self, *providers, by, call=None):
        gateway.configure(model="here-7b")
        reply = opened(*providers, home=self.home).ask(call or Call("checking", [{"role": "user", "content": "x"}], engagement_id="E1", prefer_local=False, avoid_model=by, json_keys=("task",)))
        return reply.model, self.log()[-1]

    def test_with_two_models_the_other_one_checks(self):
        here, far = Model("ollama", "here-7b", True), Model("cloud", "far-model", False)
        for by, other in (("here-7b", "far-model"), ("far-model", "here-7b")):
            model, line = self.asked(here, far, by=by)
            self.assertEqual((model, line["model"], line["role"], line["checks_work_of"], line["own_work"]), (other, other, "checking", by, False))

    def test_with_two_models_on_this_computer_as_well(self):
        both = Model("ollama", ("here-7b", "other-8b"), True, parameters=("7B", "8B"))
        self.assertEqual(self.asked(both, by="here-7b")[0], "other-8b")
        self.assertEqual(self.asked(both, by="other-8b")[0], "here-7b")

    def test_a_small_one_and_one_too_large_are_no_judges(self):
        """One model of 7B to 9B is what this computer may hold: when there is no other, the check is its own work and the record says so."""
        three = Model("ollama", ("here-7b", "small-3b", "large-14b"), True, parameters=("7B", "3B", "14B"))
        model, line = self.asked(three, by="here-7b")
        self.assertEqual((model, line["own_work"]), ("here-7b", True))

    def test_without_an_approval_the_other_one_is_not_asked(self):
        here, far = Model("ollama", "here-7b", True), Model("cloud", "far-model", False)
        call = Call("checking", [{"role": "user", "content": "x"}], engagement_id="E2", prefer_local=False, avoid_model="here-7b", json_keys=("task",))
        self.assertEqual((self.asked(here, far, by="here-7b", call=call)[0], far.got), ("here-7b", []))

    def test_any_other_call_is_as_before(self):
        here, far = Model("ollama", "here-7b", True), Model("cloud", "far-model", False)
        model, line = self.asked(here, far, by="", call=Call("chat", [{"role": "user", "content": "x"}], engagement_id="E1"))
        self.assertEqual((model, "own_work" in line), ("here-7b", False))

    def test_from_the_plan_to_its_check(self):
        """The whole way: one model makes the plan, the other one says whether it delivers every wish, and the plan keeps the name of both."""
        words = "list the bills with a word on how urgent each one is"

        def answers(messages, options):
            form = options.get("schema") or {}
            wishes = [k for k in form.get("properties", {}) if k.startswith("wish")]
            if wishes:
                return json.dumps({k: {"looked_for": "x", "delivered_by": form["properties"][k]["properties"]["delivered_by"]["enum"][0]} for k in wishes})
            return json.dumps(plan(asks=[ask(words, "say how urgent each bill is")], sheets=[sheet("Bills", (column("Bill", "copy", "Bill"), column("Vendor", "copy", "Vendor")))]))
        here, far = Model("ollama", "here-7b", True, answers), Model("cloud", "far-model", False, answers)
        gateway.configure(model="here-7b")
        gw = opened(here, far, home=self.home)
        made, _ = planner.make(words, Evidence(files(bills=book(Bills=BILLS)), quick=True), gateway=gw, engagement_id="E1")
        roles = {line["role"]: line["model"] for line in self.log()}
        self.assertEqual((made.model, made.checked_by), (roles["planning"], roles["checking"]))
        self.assertEqual({made.model, made.checked_by}, {"here-7b", "far-model"})
        self.assertNotIn("kohinoor", " ".join(text for _, text in far.got).casefold())


if __name__ == "__main__":
    unittest.main()
