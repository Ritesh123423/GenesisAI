"""Phase C smoke tests: multi-step orchestration in the central chat. Synthetic data, model stubbed to fail if called."""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_b as pb  # noqa: E402

from audit_agent.agent import events as agent_events  # noqa: E402
from audit_agent.agent import orchestrator  # noqa: E402
from audit_agent.agent.ollama_client import OllamaClient  # noqa: E402

COMPOUND = ("Compare these two files, reconcile the transactions, identify unmatched items, explain the differences "
            "and prepare a reconciliation workpaper.")


class DecompositionTests(unittest.TestCase):
    def test_compound_requests_become_ordered_dependent_steps(self):
        steps = orchestrator.decompose(COMPOUND)
        self.assertEqual([s.capability for s in steps], ["compare", "reconcile", "explain", "generate"])
        self.assertEqual(steps[2].depends_on, ["s2"])
        self.assertEqual(steps[3].depends_on, ["s1", "s2", "s3"])

    def test_single_step_requests_keep_their_existing_path(self):
        for prompt in ("What is the total amount?", "Reconcile these files and prepare a workpaper",
                       "Total amount by department and export to excel", "What are the payment terms?", "Create a Word report"):
            self.assertEqual(orchestrator.decompose(prompt), [], prompt)

    def test_replies_answer_only_the_question_asked(self):
        inventory = [{"id": "a", "filename": "ledger_a.xlsx"}, {"id": "b", "filename": "ledger_b.xlsx"}]
        pending = {"kind": "plan", "field": "book", "options": ["ledger_a.xlsx", "ledger_b.xlsx"]}
        self.assertEqual(orchestrator.resolve_reply(pending, "ledger_a is the bank book", inventory), {"book_evidence_id": "a"})
        self.assertEqual(orchestrator.resolve_reply(pending, "ledger_a is the statement", inventory), {"book_evidence_id": "b"})
        self.assertIsNone(orchestrator.resolve_reply(pending, "what is the total amount?", inventory))
        group = {"kind": "analysis", "field": "group_by", "options": ["Department", "Customer"]}
        self.assertEqual(orchestrator.resolve_reply(group, "Department", inventory), {"group_by": "Department"})
        self.assertIsNone(orchestrator.resolve_reply(group, "Department or Customer", inventory))

    def test_contract_rejects_claims_that_are_not_supported(self):
        base = {"schema_version": 1, "turn_id": "t", "seq": 1, "plan_id": "p", "step_id": "s1", "index": 1, "total_steps": 2,
                "capability": "reconcile", "title": "x"}
        self.assertTrue(agent_events.validate_event("step", {**base, "status": "completed"}))  # no summary
        self.assertTrue(agent_events.validate_event("step", {**base, "status": "failed"}))  # no reason
        self.assertTrue(agent_events.validate_event("step", {**base, "status": "needs_input"}))
        self.assertEqual(agent_events.validate_event("step", {**base, "status": "completed", "summary": "ok"}), [])
        final = {"schema_version": 1, "turn_id": "t", "seq": 2, "content": "x", "status": "COMPLETED",
                 "orchestration": {"status": "COMPLETED", "steps": [{"status": "completed"}, {"status": "failed"}]}}
        self.assertTrue(agent_events.validate_event("final", final))


class OrchestrationChatTests(pb.ChatDataTests):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, header, rows in (
                ("ledger_a.xlsx", ["Date", "Cheque No", "Narration", "Amount"], pb.BOOK),
                ("ledger_b.xlsx", ["Date", "Reference", "Description", "Amount"], pb.BANK),
                ("codes_a.xlsx", ["Code", "Label"], [[f"C{i}", f"Label {i}"] for i in range(30)]),
                ("codes_b.xlsx", ["Code", "Label"], [[f"C{i}", f"Label {i}"] for i in range(5, 35)])):
            cls.files[name] = cls.upload(name, pb.workbook_bytes(header, rows))

    def stream(self, prompt, files, session_id=None, fixture=None):
        with mock.patch.object(OllamaClient, "chat", autospec=True, side_effect=pb.no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": prompt, "evidence_ids": [self.files[f] for f in files], **({"session_id": session_id} if session_id else {})})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(agent_events.validate_event(name, payload), [], (name, payload))
        if fixture:
            self.fixture(f"events/{fixture}.sse", data.decode())
        return found

    @staticmethod
    def steps(found):
        order = {}
        for name, payload in found:
            if name == "step":
                order.setdefault(payload["step_id"], []).append(payload["status"])
        return order

    def test_compound_task_runs_every_step_and_returns_real_files(self):
        found = self.stream(COMPOUND, ["bank_book.xlsx", "bank_statement.xlsx"], fixture="orchestration_compound")
        names = [n for n, _ in found]
        self.assertLess(names.index("plan"), names.index("step"))
        self.assertEqual(names[-1], "final")
        self.assertEqual(self.steps(found), {s: ["running", "completed"] for s in ("s1", "s2", "s3", "s4")})
        final = found[-1][1]
        self.assertEqual((final["status"], final["orchestration"]["status"]), ("COMPLETED", "COMPLETED"))
        self.assertEqual(final["orchestration"]["completed_steps"], 4)
        self.assertEqual({a["status"] for a in final["artifacts"]}, {"READY"})
        for artifact in final["artifacts"]:
            self.assertEqual(self.raw("GET", artifact["download_url"])[0], 200)
        self.assertIn("accuracy", final["content"])
        reconcile = [p for n, p in found if n == "tool_start" and p["tool"] == "multi_pass_reconcile"]
        self.assertEqual(len(reconcile), 1)

    def test_clarification_stops_dependent_steps_then_resumes_from_the_answer(self):
        found = self.stream(COMPOUND, ["ledger_a.xlsx", "ledger_b.xlsx"], fixture="orchestration_needs_input")
        final = found[-1][1]
        self.assertEqual(final["status"], "NEEDS_INPUT")
        self.assertEqual(self.steps(found)["s2"][-1], "needs_input")
        self.assertEqual([self.steps(found)[s][-1] for s in ("s3", "s4")], ["skipped", "skipped"])
        self.assertEqual(final["clarification"]["step_id"], "s2")
        self.assertFalse(final.get("artifacts"))
        sid = final["session_id"]
        resumed = self.stream("ledger_a is the bank book", ["ledger_a.xlsx", "ledger_b.xlsx"], sid, fixture="orchestration_resumed")
        steps = self.steps(resumed)
        self.assertNotIn("running", steps.get("s1", []))  # the finished comparison is not run again
        self.assertEqual([steps[s][-1] for s in ("s2", "s3", "s4")], ["completed"] * 3)
        self.assertEqual(resumed[-1][1]["status"], "COMPLETED")
        self.assertEqual(resumed[-1][1]["orchestration"]["completed_steps"], 4)
        # an answer in a different session is not applied
        elsewhere = self.stream("ledger_a is the bank book", ["ledger_a.xlsx", "ledger_b.xlsx"])
        self.assertNotIn("plan", [n for n, _ in elsewhere])

    def test_events_are_replayed_with_the_session(self):
        found = self.stream(COMPOUND, ["bank_book.xlsx", "bank_statement.xlsx"])
        sid = found[-1][1]["session_id"]
        status, body = self.call("GET", f"/api/engagements/{self.engagement}/assistant/sessions/{sid}")
        self.assertEqual(status, 200)
        replay = [e["event"] for e in body["session"]["events"]] if "session" in body else [e["event"] for e in body.get("events", [])]
        self.assertIn("plan", replay)
        self.assertEqual(replay.count("step"), 8)

    def test_partial_outcome_is_not_reported_as_complete(self):
        first = self.stream("Compare these files, reconcile them and prepare a Word report", ["codes_a.xlsx", "codes_b.xlsx"])
        self.assertEqual(first[-1][1]["status"], "NEEDS_INPUT")
        found = self.stream("Code = Code", ["codes_a.xlsx", "codes_b.xlsx"], first[-1][1]["session_id"], fixture="orchestration_partial")
        steps = self.steps(found)
        self.assertEqual((steps["s1"][-1], steps["s2"][-1], steps["s3"][-1]), ("completed", "failed", "completed"))
        final = found[-1][1]
        self.assertEqual((final["status"], final["orchestration"]["status"]), ("PARTIAL", "PARTIAL"))
        self.assertEqual([a["file_type"] for a in final["artifacts"] if a["status"] == "READY"], ["docx"])
        self.assertIn("Could not load", final["content"])
        self.assertNotIn("All steps completed", final["content"])

    def test_a_file_is_still_made_from_the_steps_that_did_complete(self):
        first = self.stream("Compare these files, reconcile them and prepare a spreadsheet", ["codes_a.xlsx", "codes_b.xlsx"])
        found = self.stream("Code = Code", ["codes_a.xlsx", "codes_b.xlsx"], first[-1][1]["session_id"])
        self.assertEqual([self.steps(found)[s][-1] for s in ("s1", "s2", "s3")], ["completed", "failed", "completed"])
        final = found[-1][1]
        self.assertEqual(final["status"], "PARTIAL")
        self.assertEqual([a["filename"] for a in final["artifacts"] if a["status"] == "READY"], ["task_workpaper.xlsx"])

    def test_total_failure_ends_with_an_error_event_and_no_files(self):
        found = self.stream("Reconcile the files, then explain the exceptions", ["codes_a.xlsx", "codes_b.xlsx"], fixture="orchestration_failed")
        name, final = found[-1]
        self.assertEqual((name, final["code"]), ("error", "plan_failed"))
        self.assertEqual(self.steps(found), {"s1": ["running", "failed"], "s2": ["skipped"]})
        self.assertEqual(final["orchestration"]["status"], "FAILED")


if __name__ == "__main__":
    unittest.main()
