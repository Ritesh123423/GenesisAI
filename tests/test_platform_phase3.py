"""Phase 3 tests: Evidence, Reconciliation hard-stop, Manual Match, Exceptions, and Workpapers."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from audit_agent.platform.auth import AuthService
from audit_agent.platform.db import PlatformDB
from audit_agent.platform.services import (
    EvidenceService,
    ExceptionService,
    ReconciliationService,
    WorkpaperService,
)


class TestPlatformPhase3(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.db = PlatformDB(root / "platform.sqlite3")
        self.auth = AuthService(self.db)
        self.auth.seed_default_users_and_orgs()
        self.ev_svc = EvidenceService(self.db, root / "evidence")
        self.rec_svc = ReconciliationService(self.db, self.ev_svc, root / "output")
        self.exc_svc = ExceptionService(self.db)
        self.wp_svc = WorkpaperService(self.db, root / "output")

        self.auditor = self.auth.login("auditor@genesisai.local", "Auditor@1234")["user"]
        self.client = self.auth.login("client.acme@acme.local", "Client@1234")["user"]
        self.eng_id = self.db.list_engagements_for_user(self.client)[0]["id"]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_evidence_versioning_duplicates_and_validation(self) -> None:
        with self.assertRaises(ValueError):
            self.ev_svc.ingest_file(
                user=self.client, engagement_id=self.eng_id, filename="malware.exe", raw_bytes=b"MZ"
            )

        csv_bytes = b"bank_ref,posting_date,net_amount_inr\nBNK1,2026-10-01,100.00\n"
        e1 = self.ev_svc.ingest_file(user=self.client, engagement_id=self.eng_id, filename="book.csv", raw_bytes=csv_bytes)
        e2 = self.ev_svc.ingest_file(user=self.client, engagement_id=self.eng_id, filename="book.csv", raw_bytes=csv_bytes)
        self.assertEqual(e1["version"], 1)
        self.assertEqual(e2["version"], 2)
        self.assertEqual(e2["duplicate_of"], e1["id"])
        self.assertEqual(e1["stored_path"], e2["stored_path"])  # the same bytes are kept once
        self.assertEqual(len(list(Path(e1["stored_path"]).parent.iterdir())), 1)
        other = self.ev_svc.ingest_file(user=self.client, engagement_id=self.eng_id, filename="book.csv", raw_bytes=csv_bytes + b"BNK2,2026-10-02,5.00\n")
        self.assertNotEqual(other["stored_path"], e1["stored_path"])

    def test_reconciliation_invalid_mapping_hard_stop_and_manual_match(self) -> None:
        book = self.ev_svc.ingest_file(
            user=self.auditor, engagement_id=self.eng_id, filename="book.csv",
            raw_bytes=b"bank_ref,posting_date,net_amount_inr\nBNK1,2026-10-01,100.00\nBNK2,2026-10-02,250.00\nBNK3,2026-10-03,500.00\n",
        )
        stmt = self.ev_svc.ingest_file(
            user=self.auditor, engagement_id=self.eng_id, filename="stmt.csv",
            raw_bytes=b"utr_bank_reference,value_date,deposit_inr,withdrawal_inr\nBNK1,2026-10-01,100.00,0\nBNK2,2026-10-02,200.00,0\nBNK9,2026-10-05,500.00,0\n",
        )

        # Invalid column mapping must raise ValueError (hard stop)
        with self.assertRaises(ValueError):
            self.rec_svc.run_reconciliation(
                user=self.auditor, engagement_id=self.eng_id,
                left_evidence_id=book["id"], right_evidence_id=stmt["id"],
                mapping={"left_ref": "nonexistent_col"},
            )

        run = self.rec_svc.run_reconciliation(
            user=self.auditor, engagement_id=self.eng_id,
            left_evidence_id=book["id"], right_evidence_id=stmt["id"],
            mapping={"left_ref": "bank_ref", "right_ref": "utr_bank_reference"},
        )
        self.assertEqual(run["summary"]["reference_exact_matches"], 1)
        self.assertEqual(run["summary"]["amount_mismatches"], 1)

        # Exceptions were auto-populated
        excs = self.exc_svc.list_exceptions(self.eng_id, self.auditor)
        self.assertGreaterEqual(len(excs), 1)
        updated_exc = self.exc_svc.update_exception(
            user=self.auditor, exception_id=excs[0]["id"], status="RESOLVED",
            auditor_decision="Confirmed bank fee", reviewer_comments="Approved",
        )
        self.assertEqual(updated_exc["status"], "RESOLVED")

    def test_workpaper_rbac_and_export(self) -> None:
        wp = self.wp_svc.create_workpaper(
            user=self.auditor, engagement_id=self.eng_id, wp_ref="WP-CASH-01",
            audit_area="Cash & Bank", reporting_period="FY 2026 Q3",
            objective="Verify Q3 cash reconciliation", procedure_performed="3-pass matching",
            conclusion="Exceptions resolved.",
        )
        with self.assertRaises(PermissionError):
            self.wp_svc.transition(user=self.client, wp_id=wp["id"], action="approve")

        with self.assertRaises(PermissionError):       # nobody approves a workpaper they prepared
            self.wp_svc.transition(user=self.auditor, wp_id=wp["id"], action="approve")
        reviewer = self.auth.login("admin@genesisai.local", "Admin@1234")["user"]
        approved = self.wp_svc.transition(user=reviewer, wp_id=wp["id"], action="approve")
        self.assertEqual(approved["approval_status"], "APPROVED")
        self.assertEqual(approved["version"], 2)

        xl = self.wp_svc.export_workpaper(wp["id"], self.auditor, fmt="xlsx")
        pdf = self.wp_svc.export_workpaper(wp["id"], self.auditor, fmt="pdf")
        self.assertTrue(Path(xl["excel_report"]).exists())
        self.assertTrue(Path(pdf["pdf_report"]).exists())


if __name__ == "__main__":
    unittest.main()
