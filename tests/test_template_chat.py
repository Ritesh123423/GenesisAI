"""Acceptance test 4 through the chat: last year's working paper and this year's data uploaded, "prepare the current-year
working in the same format" returns the rolled-forward workbook. Generated files only; the model is stubbed to fail if called."""

import io
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_a as base  # noqa: E402
import test_phase_b as pb  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from test_genesis_template import ageing, lead  # noqa: E402
from audit_agent.genesis.xlformula import Evaluator  # noqa: E402


class TemplateChatTests(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids = {}
        folder = Path(tempfile.mkdtemp())
        ageing(folder)
        lead(folder)
        for path in folder.iterdir():
            cls.ids[path.name] = cls.upload(path.name, path.read_bytes())

    def ask(self, prompt, files):
        with mock.patch.object(base.OllamaClient, "chat", autospec=True, side_effect=pb.no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": prompt, "evidence_ids": [self.ids[f] for f in files]})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n")
                 if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(base.events.validate_event(name, payload), [], (name, payload))
        return found[-1][1]

    def test_the_working_comes_back_in_last_years_format(self):
        for prompt in ("Prepare the current-year working in the same format.",
                       "use last year's working as the format and prepare this year",
                       "same format as PY please"):
            final = self.ask(prompt, ["PY TR ageing working FY 2024-25.xlsx", "Debtors ageing 31.03.2026.xlsx"])
            files = final.get("artifacts") or []
            self.assertEqual([(a["file_type"], a["status"]) for a in files], [("xlsx", "READY")], prompt)
            status, _, body = self.raw("GET", files[0]["download_url"])
            wb = load_workbook(io.BytesIO(body))
            self.assertIn("Roll-forward notes", wb.sheetnames)
            self.assertEqual(Evaluator(wb).value("TR Ageing", "F11"), 750.0, prompt)
            self.assertRegex(final["content"], r"format of PY.TR.ageing.working", prompt)
            self.assertIn("Epsilon Exports", final["content"])
            self.assertIn("Beta Ltd", final["content"])
            self.assertIn("no error found", final["content"])

    def test_one_file_asks_for_the_other(self):
        final = self.ask("Prepare the current-year working in the same format.", ["Lead schedule PY.xlsx"])
        self.assertEqual(final["status"], "NEEDS_INPUT")
        self.assertFalse(final.get("artifacts"))
