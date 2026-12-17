"""Phase B smoke tests: data intelligence inside the chat, and file delivery. Synthetic data only."""

import datetime
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_a as base  # noqa: E402
from openpyxl import Workbook, load_workbook  # noqa: E402

from audit_agent.agent import events as agent_events  # noqa: E402
from audit_agent.agent.ollama_client import OllamaClient  # noqa: E402
from audit_agent.data import ingest, planner, profile, quality, transform  # noqa: E402
from audit_agent.data.store import DatasetStore  # noqa: E402


def workbook_bytes(header, rows):
    wb = Workbook()
    ws = wb.active
    ws.append(header)
    for row in rows:
        ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


SALES = [[f"INV{i:04d}", datetime.date(2025, 1 + i % 12, 1 + i % 27), ["Alpha Ltd", "Beta Co", "Gamma", "Delta"][i % 4],
          ["Sales", "Ops", "HR"][i % 3], 1000 + i * 7] for i in range(1, 121)]
SALES.append(["INV0007", datetime.date(2025, 3, 3), "alpha ltd ", "Sales", 150000])
BOOK = [[datetime.date(2025, 4, 1 + i), f"CHQ{1000 + i}", f"Payment {i}", 1000 + 37 * i] for i in range(25)]
BANK = [[datetime.date(2025, 4, 1 + i), f"CHQ{1000 + i}", f"Cheque {1000 + i}", 1000 + 37 * i] for i in range(25) if i != 5]


def no_model(*args, **kwargs):
    raise AssertionError("Deterministic data requests must not need the model.")


class DataEngineTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="genesis-pb-"))
        (self.tmp / "s.xlsx").write_bytes(workbook_bytes(["Invoice No", "Date", "Customer", "Department", "Amount"], SALES))
        self.store = DatasetStore(self.tmp / "d.sqlite3")
        item = {"id": "ev1", "engagement_id": "eng", "org_id": "org", "sha256": "h", "extension": ".xlsx", "original_filename": "s.xlsx"}
        self.dataset = ingest.register_file(self.store, item=item, path=self.tmp / "s.xlsx", user_id="u")[0]["dataset"]
        self.profile = profile.profile_dataset(self.store, self.dataset)[0]

    def test_profile_and_quality_detect_without_changing(self):
        issues = quality.detect(self.store, self.dataset, self.profile)
        codes = {i["code"] for i in issues["issues"]}
        self.assertIn("spelling_variants", codes)
        before = self.store.count_rows(self.dataset["id"])
        plan = quality.propose(self.store, self.dataset, self.profile, issues)
        self.assertEqual(self.store.count_rows(self.dataset["id"]), before)
        self.assertTrue(all(i["requires_approval"] for i in plan["items"]))

    def test_transform_rejects_unknown_operation_and_column(self):
        with self.assertRaises(transform.TransformError):
            transform.validate_steps(["a"], [{"op": "exec", "params": {}}])
        with self.assertRaises(transform.TransformError):
            transform.validate_steps(["a"], [{"op": "filter", "params": {"conditions": [{"column": "b", "operator": "eq", "value": 1}]}}])

    def test_ambiguous_measure_asks_instead_of_guessing(self):
        wb = workbook_bytes(["Debit Amount", "Credit Amount", "Customer"], [[i, i * 2, "x"] for i in range(40)])
        (self.tmp / "t.xlsx").write_bytes(wb)
        item = {"id": "ev2", "engagement_id": "eng", "org_id": "org", "sha256": "h2", "extension": ".xlsx", "original_filename": "t.xlsx"}
        ds = ingest.register_file(self.store, item=item, path=self.tmp / "t.xlsx", user_id="u")[0]["dataset"]
        with self.assertRaises(planner.Clarify):
            planner.build_plan("What is the total amount?", ds, profile.profile_dataset(self.store, ds)[0])


class ChatDataTests(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.files = {name: cls.upload(name, data) for name, data in (
            ("sales.xlsx", workbook_bytes(["Invoice No", "Date", "Customer", "Department", "Amount"], SALES)),
            ("bank_book.xlsx", workbook_bytes(["Date", "Cheque No", "Narration", "Amount"], BOOK)),
            ("bank_statement.xlsx", workbook_bytes(["Date", "Reference", "Description", "Amount"], BANK)))}

    def ask(self, prompt, files, session_id=None):
        with mock.patch.object(OllamaClient, "chat", autospec=True, side_effect=no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn",
                                       {"prompt": prompt, "evidence_ids": [self.files[f] for f in files],
                                        **({"session_id": session_id} if session_id else {})})
        self.assertEqual(status, 200)
        events = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in events:
            self.assertEqual(agent_events.validate_event(name, payload), [])
        return events[-1][1]

    def test_questions_are_answered_from_the_data(self):
        total = sum(row[4] for row in SALES)
        self.assertIn(f"{total:,}", self.ask("What is the total amount?", ["sales.xlsx"])["content"])
        self.assertIn("Delta", self.ask("Show the top 3 customers by amount", ["sales.xlsx"])["content"])
        self.assertEqual(self.ask("What is the total by region?", ["sales.xlsx"])["status"], "NEEDS_INPUT")
        self.assertIn("150,000", self.ask("List transactions above 100,000", ["sales.xlsx"])["content"])
        self.assertEqual(self.ask("Show the monthly trend of amount", ["sales.xlsx"])["status"], "COMPLETED")

    def test_file_is_generated_and_downloadable_only_in_its_engagement(self):
        final = self.ask("Total amount by department, and give me an Excel workpaper", ["sales.xlsx"])
        artifact = final["artifacts"][0]
        self.assertEqual(artifact["status"], "READY")
        status, headers, body = self.raw("GET", artifact["download_url"])
        self.assertEqual(status, 200)
        self.assertIn("Summary", load_workbook(io.BytesIO(body)).sheetnames)
        self.assertEqual(self.raw("GET", artifact["download_url"].replace(self.engagement, self.other))[0], 404)
        self.assertEqual(self.raw("GET", artifact["download_url"], token="client")[0], 403)
        self.assertEqual(self.raw("GET", artifact["download_url"], token=None)[0], 401)
        self.assertEqual(self.raw("GET", f"/api/engagements/{self.engagement}/artifacts/..%2F..%2Fplatform.sqlite3/download")[0], 404)

    def test_reconciliation_attaches_a_real_workpaper(self):
        final = self.ask("Reconcile the bank book with the bank statement and prepare a reconciliation workpaper",
                         ["bank_book.xlsx", "bank_statement.xlsx"])
        artifact = final["artifacts"][0]
        self.assertEqual(artifact["status"], "READY")
        status, _, body = self.raw("GET", artifact["download_url"])
        self.assertEqual(status, 200)
        self.assertTrue(load_workbook(io.BytesIO(body)).sheetnames)

    def test_cleaning_needs_approval_then_creates_a_new_dataset(self):
        proposal = self.ask("Clean this dataset", ["sales.xlsx"])
        self.assertIn("Nothing has been changed", proposal["content"])
        done = self.ask("Apply the safe cleaning steps and give me an Excel file", ["sales.xlsx"], proposal["session_id"])
        self.assertIn("original file and dataset are unchanged", done["content"])
        self.assertEqual([a["status"] for a in done["artifacts"]], ["READY"])
        base = f"/api/engagements/{self.engagement}/data"
        datasets = self.call("GET", base + "/datasets")[1]["datasets"]
        self.assertEqual({d["kind"] for d in datasets}, {"source", "derived"})
        source = next(d for d in datasets if d["kind"] == "source")
        self.assertEqual(self.call("GET", f"{base}/datasets/{source['dataset_id']}/rows?limit=1")[1]["total"], len(SALES))
        self.assertEqual(self.call("GET", f"/api/engagements/{self.other}/data/datasets/{source['dataset_id']}")[0], 404)
        self.assertEqual(self.call("POST", base + "/transform", {"dataset_ids": [source["dataset_id"]], "steps": [{"op": "exec", "params": {}}]})[0], 400)

    def test_compare_combine_and_unsupported(self):
        self.assertIn("matched", self.ask("Compare the two files and show unmatched items", ["bank_book.xlsx", "bank_statement.xlsx"])["content"])
        self.assertIn("Combined", self.ask("Combine these files", ["bank_book.xlsx", "bank_statement.xlsx"])["content"])
        self.assertEqual(self.ask("Map the invoices to ledger accounts", ["sales.xlsx"])["status"], "UNSUPPORTED")


if __name__ == "__main__":
    unittest.main()
