"""The shared path from a chat request to a response, across the capabilities GenesisAI has. Synthetic data only.

One regression example is the report of "The selected evidence has no table I can read" for a text request that stated a lease. These
tests check the cause (the request was routed by file handling instead of by what it asked for) and the shared behaviour around it:
explicit wording beats preferences, modes and earlier evidence; facts in the message reach the engine; missing inputs get a focused
question; answers resume only their own session; evidence reaches the intended engine inside its engagement; unsupported requests and
engine failures are reported honestly; a result or file appears only after it was actually produced.
"""

import base64
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_chat_inputs as tc  # noqa: E402
import test_finance_tools as tf  # noqa: E402
import test_phase_a as base  # noqa: E402
import test_phase_b as pb  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from audit_agent.agent import capabilities, task_router  # noqa: E402

PREFERENCES = "\n[Response preferences: Focus on reconciliation: matching, variances, unmatched items. Keep it brief.]"
LEASE = "starts 1 April 2025, 36 months, rent 100000 a month, IBR 9%, paid in advance"


class RoutingTests(unittest.TestCase):
    """The router alone: the request's own words decide, then what the message states, then a selected mode."""

    CASES = (
        (f"Prepare an Excel workpaper for this lease: {LEASE}", "rou"),
        (f"I have a lease that {LEASE}. Give me the amortisation table in Excel", "rou"),
        (f"What is the lease liability if the lease {LEASE}?", "rou"),
        ("Create the working paper for the lease", "rou"),
        ("Compare GSTR-1 and GSTR-3B for April 2025 GSTIN 29ABCDE1234F1Z5: GSTR-3B taxable 1000000 IGST 0 CGST 90000 SGST 90000; "
         "GSTR-1 taxable 1000000 IGST 0 CGST 90000 SGST 90000", "gst_1_3b"),
        ("Reconcile GSTR-2B with the purchase register", "gst_2b"),
        ("Reconcile the bank book with the bank statement", "reconcile"),
        ("Find duplicate payments", "duplicates"),
        ("Check for anomalies in the ledger", "anomalies"),
        ("Select an audit sample of 25 items", "sample"),
        ("Profile the data", "profile"),
        ("Prepare the income tax computation for FY 2025-26", "unsupported_task"),
        ("Give me an Excel workpaper", "generate"),
    )

    def test_each_request_picks_its_capability_and_response_preferences_never_change_it(self):
        for prompt, action in self.CASES:
            self.assertEqual(task_router.plan(prompt).action, action, prompt)
            self.assertEqual(task_router.plan(prompt + PREFERENCES).action, action, prompt + " + preferences")

    def test_explicit_wording_wins_over_a_selected_mode_but_facts_alone_do_not(self):
        self.assertEqual(task_router.plan("Reconcile GSTR-1 with GSTR-3B", "reconciliation").action, "gst_1_3b")
        self.assertEqual(task_router.plan("Find duplicate payments", "reconciliation").action, "duplicates")
        self.assertEqual(task_router.plan(f"Calculate the Ind AS 116 schedule for a lease that {LEASE}", "reconciliation").action, "rou")
        # No capability was named: a mode the user selected in the interface is not overridden by a guess from the facts.
        self.assertEqual(task_router.plan(f"I have a lease that {LEASE}. Give me the amortisation table in Excel").action, "rou")
        self.assertNotEqual(task_router.plan(f"I have a lease that {LEASE}. Give me the amortisation table in Excel", "reconciliation").action, "rou")

    def test_a_question_about_a_document_that_mentions_a_lease_is_not_a_calculation(self):
        for prompt in ("What does the lease agreement say about rent?", "Summarise the lease agreement", "Who are the parties to the lease?",
                       "What is the rent of 1,00,000 in clause 4 of the lease"):
            self.assertNotIn(task_router.plan(prompt).action, ("rou", "unsupported_task"), prompt)

    def test_filenames_and_pasted_rows_never_choose_a_capability(self):
        text = "Show the total amount by customer\nDate | Customer | Amount\n01-04-2025 | GSTR-1 vs 3B Reconcile LLP | 1000\n02-04-2025 | Bank statement Co | 2000"
        self.assertNotIn(task_router.plan(text).action, ("reconcile", "gst_1_3b", "gst_2b", "rou", "duplicates"))
        self.assertEqual(task_router.plan("Profile the data of bank_reconciliation_book.xlsx").action, "profile")

    def test_two_capabilities_that_fit_the_facts_are_asked_not_guessed(self):
        both = (f"I have a lease that {LEASE}. GSTR-3B for April 2025 GSTIN 29ABCDE1234F1Z5: taxable value 1000, IGST 0, CGST 90, SGST 90. "
                "GSTR-1 for April 2025 GSTIN 29ABCDE1234F1Z5: taxable value 1000, IGST 0, CGST 90, SGST 90. Give me the workings")
        self.assertEqual(task_router.plan(both).action, "clarify")

    def test_the_registry_is_the_one_place_that_knows_a_capability(self):
        names = {c.action for c in capabilities.all_capabilities()}
        self.assertTrue({"rou", "gst_1_3b", "gst_2b", "reconcile", "duplicates", "anomalies", "sample", "profile", "analysis", "document"} <= names)
        for c in capabilities.all_capabilities():
            self.assertTrue(c.label and c.summary and c.needs, c.action)
        for kind in ("rou", "gst_1_3b", "gst_2b"):
            self.assertIsNotNone(capabilities.get(kind).handler)  # the engines announce their own handlers
        self.assertEqual(len([c for c in capabilities.all_capabilities() if c.action == "rou"]), 1)


SALES_DUPLICATES = [["Date", "Payee", "Reference", "Amount"], ["2025-04-01", "ACME", "INV1", 1000], ["2025-04-01", "ACME", "INV1", 1000],
                    ["2025-04-02", "BETA", "INV2", 2500], ["2025-04-03", "GAMMA", "INV3", 700]]


def sheet_bytes(rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


class OrchestrationChatTests(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.files = {name: cls.upload(name, data) for name, data in (
            ("GSTR3B_summary.xlsx", tf.GSTR3B), ("GSTR1_summary.xlsx", tf.GSTR1), ("payments.xlsx", sheet_bytes(SALES_DUPLICATES)),
            ("bank_reconciliation_book.xlsx", sheet_bytes(SALES_DUPLICATES)), ("not_a_lease.xlsx", sheet_bytes([["Foo", "Bar"], [1, 2]])))}

    def ask(self, prompt, session_id=None, files=(), pdfs=(), task_mode=None, model=None, token="auditor"):
        ids = [self.files[f] for f in files] + [self.ids[f] for f in pdfs]
        body = {"prompt": prompt, "evidence_ids": ids, **({"session_id": session_id} if session_id else {}), **({"task_mode": task_mode} if task_mode else {})}
        with mock.patch.object(base.OllamaClient, "chat", autospec=True, side_effect=model or pb.no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", body, token=token)
        if status != 200:
            return {"http_status": status}
        found = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(base.events.validate_event(name, payload), [], (name, payload))
        self.events = found
        return found[-1][1]

    def download(self, artifact):
        status, headers, body = self.raw("GET", artifact["download_url"])
        self.assertEqual((status, artifact["status"]), (200, "READY"))
        return body

    # ----------------------------------------------------------- the reported case and intent over context
    def test_the_reported_request_a_text_only_lease_is_calculated_not_met_with_no_table(self):
        for prompt in (f"Prepare an Excel workpaper for this lease: {LEASE}, as at 31 March 2026", f"Prepare an Excel workpaper for this lease: {LEASE}, as at 31 March 2026" + PREFERENCES,
                       f"I have a lease that {LEASE}, as at 31 March 2026. Give me the amortisation table in Excel",  # nothing here names the capability: the stated facts identify it
                       f"I have a lease that {LEASE}, as at 31 March 2026. Give me the amortisation table in Excel" + PREFERENCES):
            final = self.ask(prompt)
            self.assertNotIn("no table I can read", final["content"])
            self.assertEqual([(a["file_type"], a["status"]) for a in final["artifacts"]], [("xlsx", "READY")])
            self.assertEqual(final["finance"]["kind"], "rou")
            self.assertIn("details you stated in chat", final["content"])
            self.assertIn("Sch 1", " ".join(load_workbook(io.BytesIO(self.download(final["artifacts"][0]))).sheetnames))

    def test_a_text_request_after_a_document_turn_is_not_taken_over_by_the_earlier_evidence(self):
        first = self.ask("What are the parties to this agreement?", pdfs=("service_agreement_alpha.pdf",), model=base.quoting_model)
        self.assertNotEqual(first.get("status"), "NEEDS_INPUT")
        final = self.ask(f"Prepare an Excel workpaper for this lease: {LEASE}, as at 31 March 2026", first["session_id"])
        self.assertEqual(final["finance"]["kind"], "rou")
        self.assertNotIn("Agreement summary", final["content"])
        self.assertEqual(final["artifacts"][0]["file_type"], "xlsx")

    def test_stated_lease_facts_win_over_tabular_evidence_selected_earlier_in_the_session(self):
        first = self.ask("Find duplicate rows", files=("payments.xlsx",))
        self.assertIn("repeat", first["content"].lower())
        final = self.ask(f"Prepare the Ind AS 116 schedule for a lease that {LEASE}, as at 31 March 2026", first["session_id"])
        self.assertEqual((final["finance"]["kind"], final["artifacts"][0]["status"]), ("rou", "READY"))
        self.assertNotIn("missing_columns", json.dumps(final))

    def test_a_selected_capability_does_not_override_explicit_wording_and_preferences_do_not_either(self):
        final = self.ask(f"Calculate the Ind AS 116 schedule for a lease that {LEASE}, as at 31 March 2026" + PREFERENCES, task_mode="reconciliation")
        self.assertEqual(final["finance"]["kind"], "rou")
        duplicates = self.ask("Find duplicate rows" + PREFERENCES, files=("bank_reconciliation_book.xlsx",), task_mode="reconciliation")  # a file named reconciliation, a mode and a preference
        self.assertIn("repeat", duplicates["content"].lower())
        self.assertNotIn("reconciliation completed", duplicates["content"].lower())
        profile = self.ask("Profile the data", files=("bank_reconciliation_book.xlsx",))
        self.assertNotIn("reconciliation completed", profile["content"].lower())

    # ----------------------------------------------------------- facts in the message reach the engine
    def test_facts_and_labelled_tables_in_the_message_reach_the_right_engine_without_naming_it(self):
        gst = self.ask("Check these returns: GSTR-3B for April 2025 GSTIN 29ABCDE1234F1Z5: taxable value 10,00,000, IGST 0, CGST 90,000, SGST 90,000. "
                       "GSTR-1 for April 2025 GSTIN 29ABCDE1234F1Z5: taxable value 10,00,000, IGST 0, CGST 90,000, SGST 90,000")
        self.assertEqual((gst["finance"]["kind"], gst["artifacts"][0]["status"]), ("gst_1_3b", "READY"))
        shared = self.ask("Compare GSTR-1 and GSTR-3B for April 2025 GSTIN 29ABCDE1234F1Z5: GSTR-3B taxable 1000000 IGST 0 CGST 90000 SGST 90000; GSTR-1 taxable 1000000 IGST 0 CGST 90000 SGST 90000")
        self.assertEqual(shared["finance"]["kind"], "gst_1_3b")  # one GSTIN and month stated once apply to both returns
        bank = self.ask("Can you do this for me?\n" + tc.BANK_BOOK + "\n\n" + tc.BANK_STMT)
        self.assertEqual(bank["status"], "COMPLETED")
        self.assertIn("read_pasted_table", [e[1].get("tool") for e in self.events if e[0] == "tool_start"])
        invoices = self.ask("Please check these for me\n" + tc.G2B + "\n\n" + tc.REGISTER)
        self.assertEqual(invoices["finance"]["kind"], "gst_2b")

    # ----------------------------------------------------------- missing inputs: a focused question, never an unrelated error
    def test_missing_inputs_get_a_focused_question_and_say_no_file_was_made(self):
        for prompt, field, words in (
            ("Find duplicate payments", "tables", "To find duplicate payments I need a table"),
            ("Check for anomalies in the ledger", "tables", "anomalies"),
            ("Select an audit sample of 25 items", "tables", "audit sample"),
            ("Profile the data", "tables", "data quality"),
            ("Give me an Excel workpaper", "task", "Tell me which task you want"),
            ("Create the working paper for the lease", "lease_inputs", "I still need"),
            ("Reconcile GSTR-1 with GSTR-3B", "gst_figures", "GSTIN, the month"),
            ("Reconcile GSTR-2B with the purchase register", "invoice_rows", "invoice"),
        ):
            final = self.ask(prompt)
            self.assertEqual(final["status"], "NEEDS_INPUT", prompt)
            self.assertEqual(final["clarification"]["field"], field, prompt)
            self.assertIn(words, final["content"], prompt)
            self.assertNotIn("assistant_execution_failed", json.dumps(final))
            self.assertFalse(final.get("artifacts"), prompt)
        self.assertIn("no file has been created", self.ask("Find duplicate payments")["content"].lower())

    def test_a_file_that_is_not_a_table_gets_an_honest_answer_for_a_table_task(self):
        final = self.ask("Find duplicate payments", pdfs=("service_agreement_alpha.pdf",))
        self.assertEqual(final["status"], "NEEDS_INPUT")
        self.assertIn("service_agreement_alpha.pdf", final["content"])
        self.assertIn("not tables I can read", final["content"])
        generate = self.ask("Give me an Excel workpaper", pdfs=("service_agreement_alpha.pdf",) if False else ())
        self.assertNotIn("The selected evidence has no table", generate["content"])  # nothing was selected, and it says so

    def test_the_menu_names_what_exists_and_nothing_else(self):
        final = self.ask("Give me an Excel workpaper")
        for expected in ("Ind AS 116", "GSTR-1 with GSTR-3B", "GSTR-2B", "bank book", "duplicate payments", "audit sample"):
            self.assertIn(expected, final["content"])
        self.assertNotIn("income tax", final["content"].lower())

    # ----------------------------------------------------------- follow-ups belong to their own session
    def test_a_follow_up_answer_resumes_only_its_own_session_for_every_kind_of_question(self):
        scenarios = (
            ("Prepare the ROU schedule for a lease starting 1 April 2025 for 36 months, IBR 9%", "rent 100000 a month, paid in advance, as at 31 March 2026"),
            ("Reconcile GSTR-1 with GSTR-3B\n" + tc.G3, tc.G1),
            ("Reconcile the bank book with the bank statement\n" + tc.BANK_BOOK, tc.BANK_STMT),
        )
        for first_prompt, answer in scenarios:
            first = self.ask(first_prompt)
            self.assertEqual(first["status"], "NEEDS_INPUT", first_prompt[:40])
            elsewhere = self.ask(answer)  # another session never saw the question
            self.assertFalse(elsewhere.get("artifacts"), first_prompt[:40])
            resumed = self.ask(answer, first["session_id"])
            self.assertEqual(resumed["artifacts"][0]["status"], "READY", first_prompt[:40])
        measure = "Show the total by customer\nDate | Customer | Net | Gross\n01-04-2025 | ACME | 1000 | 1180\n02-04-2025 | BETA | 2500 | 2950"
        asked = self.ask(measure)
        self.assertEqual(asked["clarification"]["field"], "measure")
        self.assertNotIn("Grouped", self.ask("Net").get("content", ""))
        self.assertIn("Grouped **Net**", self.ask("Net", asked["session_id"])["content"])

    # ----------------------------------------------------------- evidence reaches the intended engine, inside its engagement
    def test_uploaded_evidence_reaches_the_engine_that_was_asked_for_and_only_inside_its_engagement(self):
        final = self.ask("Reconcile GSTR-1 with GSTR-3B", files=("GSTR3B_summary.xlsx", "GSTR1_summary.xlsx"))
        self.assertEqual((final["finance"]["kind"], final["artifacts"][0]["status"]), ("gst_1_3b", "READY"))
        self.assertEqual({o["origin"] for o in final["finance"]["inputs"]}, {"uploaded_evidence"})
        status, payload = self.call("POST", "/api/evidence/upload", {"engagement_id": self.other, "filename": "other.xlsx", "content_base64": base64.b64encode(tf.GSTR3B).decode()})
        foreign = payload["evidence"]["id"]
        with mock.patch.object(base.OllamaClient, "chat", autospec=True, side_effect=pb.no_model):
            code, _, body = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn",
                                     {"prompt": "Reconcile GSTR-1 with GSTR-3B", "evidence_ids": [foreign, self.files["GSTR1_summary.xlsx"]]})
        self.assertEqual(code, 403)
        self.assertIn("belong to this engagement", body.decode())
        self.assertEqual(self.ask("Reconcile GSTR-1 with GSTR-3B", token="client").get("http_status"), 403)
        dup = self.ask("Find duplicate rows", files=("payments.xlsx",))
        self.assertIn("analyze_dataset", [e[1].get("tool") for e in self.events if e[0] == "tool_start"])
        self.assertIn("repeat", dup["content"].lower())

    # ----------------------------------------------------------- honest failure
    def test_unsupported_requests_are_refused_without_a_calculation_or_a_file(self):
        for prompt in ("Prepare the income tax computation for FY 2025-26", "Calculate the loan EMI for 50 lakh at 9%", "Prepare the trial balance"):
            final = self.ask(prompt)
            self.assertEqual(final["status"], "UNSUPPORTED", prompt)
            self.assertIn("no engine", final["content"])
            self.assertIn("Ind AS 116", final["content"])  # what does exist
            self.assertFalse(final.get("artifacts"), prompt)

    def test_a_failing_engine_is_reported_as_a_failure_and_never_as_a_result(self):
        with mock.patch("audit_agent.finance.rou.compute", side_effect=RuntimeError("engine broke")):
            failed = self.ask(f"Prepare an Excel workpaper for this lease: {LEASE}, as at 31 March 2026")
        self.assertEqual((self.events[-1][0], failed["code"]), ("error", "rou_failed"))
        self.assertIn("Nothing was produced", failed["message"])
        self.assertNotIn("artifacts", failed)
        self.assertNotIn("create_file", [e[1].get("tool") for e in self.events if e[0] == "tool_result"])
        missing = self.ask("Prepare the ROU schedule for the leases", files=("not_a_lease.xlsx",))
        self.assertEqual((self.events[-1][0], missing["code"]), ("error", "missing_columns"))
        self.assertIn("Nothing was produced", missing["message"])

    def test_a_file_that_cannot_be_written_is_reported_as_not_created(self):
        with mock.patch("audit_agent.finance.rou_workbook.write_workbook", side_effect=OSError("disk full")):
            final = self.ask(f"Prepare an Excel workpaper for this lease: {LEASE}, as at 31 March 2026")
        self.assertEqual(final["status"], "FAILED_OUTPUT")
        self.assertEqual([(a["status"], a["download_url"]) for a in final["artifacts"]], [("FAILED", None)])
        self.assertIn("File not created", final["content"])
        self.assertNotIn("**Files:**", final["content"])
        results = [e[1] for e in self.events if e[0] == "tool_result" and e[1].get("tool") == "create_file"]
        self.assertEqual([r["ok"] for r in results], [False])

    # ----------------------------------------------------------- results and files appear only after they exist
    def test_the_file_is_announced_only_after_it_was_generated_and_validated(self):
        final = self.ask(f"Prepare an Excel workpaper for this lease: {LEASE}, as at 31 March 2026")
        names = [(e[0], e[1].get("tool")) for e in self.events]
        engine_done = names.index(("tool_result", "rou_schedule"))
        file_done = names.index(("tool_result", "create_file"))
        self.assertLess(engine_done, file_done)
        self.assertEqual(names[-1][0], "final")
        self.assertEqual(final["artifacts"][0]["status"], "READY")
        self.assertTrue(final["artifacts"][0]["size_bytes"] > 0 and final["artifacts"][0]["sha256"])
        self.assertEqual(len(self.download(final["artifacts"][0])), final["artifacts"][0]["size_bytes"])
        self.assertIn("**Files:**", final["content"])
        needs_input = self.ask(f"Prepare an Excel workpaper for this lease: starts 1 April 2025, 36 months, IBR 9%")
        self.assertNotIn("create_file", [e[1].get("tool") for e in self.events])
        self.assertNotIn("**Files:**", needs_input["content"])


if __name__ == "__main__":
    unittest.main()
