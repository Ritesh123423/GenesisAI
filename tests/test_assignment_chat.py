"""An assignment nobody built an engine for, through the chat: files uploaded, a plain request, a reply and a workbook back.
The model is scripted, so this checks the connection (route, record, artifact, honest failure), not how clever a model is."""

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_a as base  # noqa: E402
import test_phase_b as pb  # noqa: E402
import pytest  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

import test_genesis_mind as gm  # noqa: E402
from audit_agent.genesis import mind  # noqa: E402
from audit_agent.workpapers import maker  # noqa: E402

RIGHT = 'def check(row):\n    return "above 300 km with one driver" if row["Km"] > 300 else None'
SECOND = '# breaks the rule when Km is above 300\nbad = rows["Km"] > 300\nwhy = "above 300 km"\namount = None'


class AssignmentChatTests(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids = {}
        folder = Path(tempfile.mkdtemp())
        gm.write_files(folder)
        for path in sorted(p for p in folder.iterdir() if p.is_file()):
            cls.ids[path.name] = cls.upload(path.name, path.read_bytes())

    def ask(self, prompt, programs, model=("scripted", "")):
        with mock.patch.object(base.OllamaClient, "chat", autospec=True, side_effect=pb.no_model), \
                mock.patch.object(maker, "available", lambda: ""), mock.patch.object(maker, "choose_model", lambda: model), \
                mock.patch.object(mind, "Gateway", lambda home=None: gm.Scripted(list(programs))):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": prompt, "evidence_ids": list(self.ids.values())})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(base.events.validate_event(name, payload), [], (name, payload))
        return found[-1][1], [p for n, p in found if n == "tool_start"]

    @pytest.mark.needs("sandbox")
    def test_the_work_is_done_and_the_workbook_comes_back(self):
        final, tools = self.ask("Please check the trips against the policy and tell me what is not ok", [RIGHT, SECOND])
        self.assertEqual([t["tool"] for t in tools][:1], ["assignment"])
        self.assertIn("TR-12", final["content"])
        self.assertIn("row 16", final["content"])
        files = final.get("artifacts") or []
        self.assertEqual([(a["file_type"], a["status"]) for a in files], [("xlsx", "READY")])
        _, _, body = self.raw("GET", files[0]["download_url"])
        self.assertIn("Exceptions", load_workbook(io.BytesIO(body)).sheetnames)

    def test_without_a_model_the_reason_is_said_and_nothing_is_made_up(self):
        final, _ = self.ask("Please check the trips against the policy and tell me what is not ok", ["x"], model=("", "Not enough free memory"))
        self.assertEqual(final["status"], "UNSUPPORTED")
        self.assertIn("Not enough free memory", final["content"])
        self.assertFalse(final.get("artifacts"))


class StopTests(AssignmentChatTests):
    """Stop ends the work on the server, not only the page's connection, and only the user's own work."""
    test_the_work_is_done_and_the_workbook_comes_back = test_without_a_model_the_reason_is_said_and_nothing_is_made_up = None

    def test_stop_ends_an_assignment_and_leaves_no_file(self):
        told = []

        class Pressed(gm.Scripted):  # the user presses Stop while the first program is being written
            def ask(inner, call):
                if not call.schema and not told:
                    told.append(self.raw("POST", f"/api/engagements/{self.engagement}/assistant/stop", {}))
                return super().ask(call)
        with mock.patch.object(gm, "Scripted", Pressed):
            final, _ = self.ask("Please check the trips against the policy and tell me what is not ok", [RIGHT, SECOND, RIGHT, SECOND])
        self.assertEqual(json.loads(told[0][2]), {"ok": True, "stopped": 1})
        self.assertTrue(final["content"].startswith("Stopped, as you asked."), final["content"])
        self.assertFalse(final.get("artifacts"))
        _, _, body = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/stop", {})
        self.assertEqual(json.loads(body)["stopped"], 0, "nothing is running any more")

    def test_nobody_else_can_stop_it(self):
        status, _, _ = self.raw("POST", "/api/engagements/another/assistant/stop", {})
        self.assertIn(status, (403, 404))


class RouteTests(unittest.TestCase):
    """Which requests are planned as an assignment, and which stay with the engines and the firm's layout."""

    def wants(self, prompt, folder, names):
        from types import SimpleNamespace
        from audit_agent.agent.engagement_assistant import EngagementAssistantService
        service = EngagementAssistantService.__new__(EngagementAssistantService)
        inventory = [{"id": str(i), "file": n, "filename": n} for i, n in enumerate(names)]
        turn = SimpleNamespace(turn_evidence_ids=[r["id"] for r in inventory], inventory=inventory, workspace=folder, plan=None,
                               engagement_id="e", user={}, session={}, task_mode="general")
        with mock.patch.object(maker, "available", lambda: ""):
            return service._wants_assignment(turn, prompt)

    def test_unfamiliar_assignments_are_planned(self):
        import random

        from tests.blind.dev import CASES
        for case in CASES:
            folder = Path(tempfile.mkdtemp())
            case.build(random.Random(1), folder)
            self.assertTrue(self.wants(case.request, folder, sorted(p.name for p in folder.iterdir())), case.name)

    def test_a_working_paper_on_an_audit_area_keeps_the_firms_layout(self):
        folder = Path(tempfile.mkdtemp())
        names = ["Debtors ledger.xlsx", "Credit policy.docx"]
        for n in names:
            (folder / n).write_bytes(b"")
        for prompt, planned in (("prepare workpaper for trade receivables", False), ("prepare wp for payroll", False),
                                ("prepare workpaper for trade receivables as per the credit policy", True),
                                ("check salary against the policy", True), ("how much bonus is payable", True),
                                ("summarise the policy", False), ("why did you mark this", False),
                                ("Reconcile the files, then explain the exceptions", False)):
            self.assertEqual(self.wants(prompt, folder, names), planned, prompt)
