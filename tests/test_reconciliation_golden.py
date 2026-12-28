"""Reconciliation results must not change while the assistant is reworked.

The expected values in ``fixtures/golden/reconciliation.json`` were recorded from
the code as it stood before Phase 1A. Regenerate them only on purpose, with
``GENESIS_WRITE_GOLDEN=1``, and review the difference.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import pytest
from openpyxl import Workbook

from audit_agent.agent.engagement_assistant import EngagementAssistantService
from audit_agent.tools.analyzer import custom_reconcile, multi_pass_reconcile, reconcile_datasets
from audit_agent.web.platform_api import PlatformAPI

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "golden" / "reconciliation.json"
if not os.environ.get("GENESIS_WRITE_GOLDEN"):   # without the recorded values there is nothing to compare with
    pytestmark = pytest.mark.needs("file:tests/fixtures/golden/reconciliation.json")
VOLATILE = re.compile(r"path|url|file_?name|generated|timestamp|execution_id|created|_at$|^id$|run_id|workpaper|report$|_report", re.I)


def row(date, reference, amount, narration=None):
    return {"date": date, "reference": reference, "amount": amount,
            "narration": narration or f"Supplier payment {reference}"}


def datasets():
    common = [row(f"2026-07-{i:02d}", f"UTR{i:06d}", 1000 + i) for i in range(1, 11)]
    book = common + [
        row("2026-07-15", "UTR000100", 777, "Date shifted"), row("2026-07-20", "UTR000200", 555, "Only in book"),
        row("2026-07-21", "UTR000300", 900, "Amount differs"), row("2026-07-22", "BATCH1", 100, "Batch part one"),
        row("2026-07-22", "BATCH2", 250, "Batch part two"), row("2026-07-23", "REV001", 640, "Payment"),
        row("2026-07-24", "REV001", -640, "Reversal of payment"), row("2026-07-25", "DUP001", 320),
        row("2026-07-25", "DUP001", 320),
    ]
    bank = common + [
        row("2026-07-17", "UTR000100", 777, "Date shifted"), row("2026-07-22", "UTR000400", 444, "Only in bank"),
        row("2026-07-21", "UTR000300", 950, "Amount differs"), row("2026-07-22", "BULK9", 350, "Bulk transfer"),
        row("2026-07-23", "REV001", 640, "Payment"), row("2026-07-24", "REV001", -640, "Returned"),
        row("2026-07-25", "DUP001", 320),
    ]
    return book, bank


def stable(value):
    if isinstance(value, dict):
        return {k: stable(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0])) if not VOLATILE.search(str(k))}
    if isinstance(value, (list, tuple)):
        return [stable(v) for v in value]
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, str):
        # Random evidence identifiers appear alone and inside dataset names.
        return re.sub(r"(?<![A-Za-z0-9])[0-9a-f]{12,32}(?![A-Za-z0-9])", "<id>", value)
    return value


def workbook_bytes(rows):
    book = Workbook()
    sheet = book.active
    sheet.append(["Date", "Reference", "Narration", "Amount"])
    for item in rows:
        sheet.append([item["date"], item["reference"], item["narration"], item["amount"]])
    handle = Path(tempfile.mkstemp(suffix=".xlsx")[1])
    try:
        book.save(handle)
        return handle.read_bytes()
    finally:
        handle.unlink(missing_ok=True)


def compute():
    book, bank = datasets()
    out = {
        "multi_pass": stable(multi_pass_reconcile([dict(r) for r in book], [dict(r) for r in bank])),
        "simple": stable(reconcile_datasets([dict(r) for r in book], [dict(r) for r in bank],
                                            left_key="reference", right_key="reference")),
        "custom": stable(custom_reconcile([dict(r) for r in book], [dict(r) for r in bank],
                                          rules=[{"name": "Reference", "left_keys": ["reference"],
                                                  "right_keys": ["reference"]}])),
    }
    tmp = Path(tempfile.mkdtemp(prefix="genesis-golden-"))
    try:
        api = PlatformAPI(tmp)
        user = api.auth.authenticate(api.auth.login("auditor@genesisai.local", "Auditor@1234")["token"])
        engagement = next(e for e in api.db.list_engagements_for_user(user) if "Cash" in e["name"])
        ids = [api.evidence.ingest_file(user=user, engagement_id=engagement["id"], filename=name,
                                        raw_bytes=workbook_bytes(rows))["id"]
               for name, rows in (("Bank Book golden.xlsx", book), ("Bank Statement golden.xlsx", bank))]
        service = EngagementAssistantService(api, tmp, "qwen2.5:3b")
        prompt = "Perform bank/book reconciliation."
        prepared = service.prepare_turn(user["id"], engagement["id"], prompt, ids)
        events = []
        try:
            service.run_turn(prepared, prompt, lambda name, data: events.append((name, data)))
        finally:
            prepared.close()
        final = next(data for name, data in events if name == "final")
        out["assistant_status"] = final["status"]
        out["assistant_result"] = stable(final["reconciliation"]["result"])
        out["assistant_summary_text"] = re.sub(r"Execution ID: \w+", "Execution ID: <id>", final["content"].split("\n\n**Files:**")[0])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return json.loads(json.dumps(out, default=str, sort_keys=True))


class TestReconciliationUnchanged(unittest.TestCase):
    maxDiff = 4000

    @classmethod
    def setUpClass(cls):
        cls.actual = compute()
        if os.environ.get("GENESIS_WRITE_GOLDEN") == "1":
            GOLDEN.parent.mkdir(parents=True, exist_ok=True)
            GOLDEN.write_text(json.dumps(cls.actual, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        cls.expected = json.loads(GOLDEN.read_text(encoding="utf-8"))

    def test_multi_pass_engine(self):
        self.assertEqual(self.actual["multi_pass"], self.expected["multi_pass"])

    def test_simple_and_custom_engines(self):
        self.assertEqual(self.actual["simple"], self.expected["simple"])
        self.assertEqual(self.actual["custom"], self.expected["custom"])

    def test_assistant_deterministic_route(self):
        for key in ("assistant_status", "assistant_result", "assistant_summary_text"):
            self.assertEqual(self.actual[key], self.expected[key], key)

    def test_the_fixture_exercises_matches_and_exceptions(self):
        summary = self.expected["multi_pass"]["summary"]
        for key in ("matched_by_reference", "amount_mismatches", "unmatched_left", "unmatched_right"):
            self.assertGreater(summary[key], 0, key)


if __name__ == "__main__":
    unittest.main()
