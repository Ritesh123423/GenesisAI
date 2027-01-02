"""Access control, isolation and route behaviour for the platform HTTP layer.

These exercise ``PlatformAPI`` directly against a throwaway database, plus one
end-to-end HTTP check for the keep-alive regression that only appears over a
real socket.
"""

from __future__ import annotations

import base64
import json
import shutil
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import signin

from audit_agent.web.platform_api import FileResponse, PlatformAPI


class Headers(dict):
    """Minimal stand-in for ``http.client.HTTPMessage``."""

    def get(self, key, default=None):  # noqa: D102
        for k, v in self.items():
            if k.lower() == str(key).lower():
                return v
        return default


def xlsx_bytes(rows: list[dict]) -> bytes:
    """Build a small real .xlsx so ingestion exercises the parser."""
    from openpyxl import Workbook  # provided by requirements.txt

    wb = Workbook()
    ws = wb.active
    ws.append(list(rows[0].keys()))
    for r in rows:
        ws.append(list(r.values()))
    tmp = Path(tempfile.mkstemp(suffix=".xlsx")[1])
    wb.save(tmp)
    data = tmp.read_bytes()
    tmp.unlink(missing_ok=True)
    return data


BOOK = [
    {"Voucher": "UTR001", "Date": "2026-07-01", "Amount": 1000.0, "Narration": "Supplier payment"},
    {"Voucher": "UTR002", "Date": "2026-07-02", "Amount": -250.0, "Narration": "Bank charges"},
    {"Voucher": "UTR003", "Date": "2026-07-03", "Amount": 500.0, "Narration": "Customer receipt"},
]
BANK = [
    {"Reference": "UTR001", "Date": "2026-07-01", "Amount": 1000.0, "Description": "Supplier payment"},
    {"Reference": "UTR002", "Date": "2026-07-02", "Amount": -250.0, "Description": "Bank charges"},
    {"Reference": "UTR999", "Date": "2026-07-05", "Amount": 42.0, "Description": "Unexpected credit"},
]


class PlatformAPITestCase(unittest.TestCase):
    """Shared fixture: a seeded platform and tokens for each role."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="genesis-test-"))
        cls.api = PlatformAPI(cls.tmp)
        cls.admin = cls._token("admin@genesisai.local", "Admin@1234")
        cls.auditor = cls._token("auditor@genesisai.local", "Auditor@1234")
        cls.acme = cls._token("client.acme@acme.local", "Client@1234")
        cls.globex = cls._token("client.globex@globex.local", "Client@1234")
        engagements = cls.api.db.list_engagements_for_user(
            cls.api.auth.authenticate(cls.auditor) or {}
        )
        cls.acme_eng = next(e["id"] for e in engagements if "Cash" in e["name"])
        cls.globex_eng = next(e["id"] for e in engagements if e["id"] != cls.acme_eng)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _token(cls, email: str, password: str) -> str:
        status, payload = cls.api.handle(
            "POST", "/api/auth/login", {}, {"email": email, "password": password}, Headers()
        )
        assert status == 200, payload
        return payload["_set_cookie"]

    def call(self, method: str, path: str, body=None, token: str | None = None, query=None):
        headers = Headers({"Cookie": signin.cookie(token)} if token else {})
        result = self.api.handle(method, path, query or {}, body, headers)
        self.assertIsNotNone(result, f"{method} {path} is not a platform route")
        if isinstance(result, FileResponse):
            return 200, result
        return result


class TestAuthentication(PlatformAPITestCase):
    def test_login_hands_the_token_to_the_cookie_only_and_no_password_hash(self):
        status, payload = self.call("POST", "/api/auth/login",
                                    {"email": "auditor@genesisai.local", "password": "Auditor@1234"})
        self.assertEqual(status, 200)
        self.assertTrue(payload.pop("_set_cookie"))      # the server makes the header of it
        self.assertEqual(set(payload), {"user", "expires_at"})
        self.assertNotIn("password_hash", payload["user"])

    def test_wrong_password_is_rejected(self):
        status, _ = self.call("POST", "/api/auth/login",
                              {"email": "auditor@genesisai.local", "password": "wrong"})
        self.assertEqual(status, 401)

    def test_unauthenticated_request_is_401_not_an_empty_list(self):
        status, payload = self.call("GET", "/api/engagements")
        self.assertEqual(status, 401)
        self.assertIn("error", payload)

    def test_me_returns_the_signed_in_user(self):
        status, payload = self.call("GET", "/api/auth/me", token=self.auditor)
        self.assertEqual(status, 200)
        self.assertEqual(payload["user"]["role"], "AUDITOR")

    def test_logout_invalidates_the_token(self):
        token = self._token("admin@genesisai.local", "Admin@1234")
        self.call("POST", "/api/auth/logout", {}, token=token)
        status, _ = self.call("GET", "/api/auth/me", token=token)
        self.assertEqual(status, 401)


class TestIsolation(PlatformAPITestCase):
    def test_client_cannot_read_another_organisations_engagement(self):
        status, _ = self.call("GET", f"/api/engagements/{self.globex_eng}", token=self.acme)
        self.assertEqual(status, 403)

    def test_client_can_read_its_own_engagement(self):
        status, _ = self.call("GET", f"/api/engagements/{self.acme_eng}", token=self.acme)
        self.assertEqual(status, 200)

    def test_client_cannot_list_exceptions(self):
        status, _ = self.call("GET", "/api/exceptions", token=self.acme,
                              query={"engagement_id": [self.acme_eng]})
        self.assertEqual(status, 403)

    def test_client_cannot_decide_an_exception(self):
        status, created = self.call("POST", "/api/exceptions", {
            "engagement_id": self.acme_eng, "category": "OTHER", "severity": "LOW",
            "description": "Seeded for the permission check.",
        }, token=self.auditor)
        self.assertEqual(status, 201)
        status, _ = self.call("POST", f"/api/exceptions/{created['exception']['id']}",
                              {"status": "RESOLVED", "auditor_decision": "Client says it is fine."},
                              token=self.acme)
        self.assertEqual(status, 403)

    def test_client_cannot_run_a_procedure(self):
        status, _ = self.call("POST", "/api/reconciliation/run", {
            "engagement_id": self.acme_eng, "left_evidence_id": "a", "right_evidence_id": "b", "mapping": {},
        }, token=self.acme)
        self.assertEqual(status, 403)

    def test_client_cannot_reach_administration(self):
        for path in ("/api/admin/users", "/api/admin/organisations", "/api/admin/logs", "/api/admin/model"):
            with self.subTest(path=path):
                self.assertEqual(self.call("GET", path, token=self.acme)[0], 403)

    def test_auditor_cannot_reach_administration(self):
        self.assertEqual(self.call("GET", "/api/admin/users", token=self.auditor)[0], 403)

    def test_auditor_cannot_use_the_client_portal(self):
        self.assertEqual(self.call("GET", "/api/portal/overview", token=self.auditor)[0], 403)

    def test_internal_notes_never_reach_a_client(self):
        self.call("POST", "/api/clarifications", {
            "engagement_id": self.acme_eng, "message": "Internal: the controller is evasive.", "is_internal": True,
        }, token=self.auditor)
        self.call("POST", "/api/clarifications", {
            "engagement_id": self.acme_eng, "message": "Please send the September statement.",
        }, token=self.auditor)

        _, client_view = self.call("GET", "/api/portal/messages", token=self.acme)
        bodies = [m["message"] for m in client_view["messages"]]
        self.assertNotIn("Internal: the controller is evasive.", bodies)
        self.assertIn("Please send the September statement.", bodies)

        _, auditor_view = self.call("GET", "/api/clarifications", token=self.auditor,
                                    query={"engagement_id": [self.acme_eng]})
        self.assertIn("Internal: the controller is evasive.",
                      [c["message"] for c in auditor_view["clarifications"]])

    def test_a_client_sees_no_other_organisations_documents(self):
        _, docs = self.call("GET", "/api/portal/documents", token=self.globex)
        self.assertEqual(docs["documents"], [])


class TestEvidence(PlatformAPITestCase):
    def _upload(self, name: str, rows: list[dict], token: str | None = None):
        return self.call("POST", "/api/evidence/upload", {
            "engagement_id": self.acme_eng, "filename": name,
            "content_base64": base64.b64encode(xlsx_bytes(rows)).decode(),
            "category": "BANK_BOOK",
        }, token=token or self.auditor)

    def test_valid_upload_is_stored_hashed_and_parsed(self):
        status, payload = self._upload("book.xlsx", BOOK)
        self.assertEqual(status, 201)
        item = payload["evidence"]
        self.assertEqual(item["processing_status"], "PARSED")
        self.assertEqual(len(item["sha256"]), 64)
        self.assertTrue(Path(item["stored_path"]).exists())
        self.assertEqual(item["original_filename"], "book.xlsx")

    def test_rejected_extension(self):
        status, payload = self.call("POST", "/api/evidence/upload", {
            "engagement_id": self.acme_eng, "filename": "payload.exe",
            "content_base64": base64.b64encode(b"MZ").decode(),
        }, token=self.auditor)
        self.assertEqual(status, 400)
        self.assertIn("not an accepted evidence format", payload["error"])

    def test_rejected_empty_file(self):
        status, payload = self.call("POST", "/api/evidence/upload", {
            "engagement_id": self.acme_eng, "filename": "empty.csv", "content_base64": "",
        }, token=self.auditor)
        self.assertEqual(status, 400)
        self.assertIn("empty", payload["error"].lower())

    def test_oversized_file_is_rejected(self):
        status, payload = self.call("POST", "/api/evidence/upload", {
            "engagement_id": self.acme_eng, "filename": "big.csv",
            "content_base64": base64.b64encode(b"x" * (41 * 1024 * 1024)).decode(),
        }, token=self.auditor)
        self.assertEqual(status, 413)
        self.assertIn("limit", payload["error"])

    def test_reupload_creates_a_new_version(self):
        self._upload("versioned.xlsx", BOOK)
        _, second = self._upload("versioned.xlsx", BANK)
        self.assertGreaterEqual(second["evidence"]["version"], 2)

    def test_preview_reports_columns_and_rows(self):
        _, up = self._upload("preview.xlsx", BOOK)
        status, payload = self.call("GET", f"/api/evidence/{up['evidence']['id']}/preview", token=self.auditor)
        self.assertEqual(status, 200)
        self.assertIn("Voucher", payload["columns"])
        self.assertEqual(payload["row_count"], len(BOOK))

    def test_retiring_evidence_keeps_the_stored_original(self):
        _, up = self._upload("retire-me.xlsx", BOOK)
        stored = Path(up["evidence"]["stored_path"])
        status, _ = self.call("POST", f"/api/evidence/{up['evidence']['id']}", {"action": "delete"}, token=self.auditor)
        self.assertEqual(status, 200)
        self.assertTrue(stored.exists(), "source evidence must never be unlinked")
        refreshed = self.api.evidence.get_evidence(up["evidence"]["id"], self.api.auth.authenticate(self.auditor))
        self.assertEqual(refreshed["processing_status"], "RETIRED")


class TestReconciliation(PlatformAPITestCase):
    def setUp(self) -> None:
        def up(name, rows):
            _, payload = self.call("POST", "/api/evidence/upload", {
                "engagement_id": self.acme_eng, "filename": name,
                "content_base64": base64.b64encode(xlsx_bytes(rows)).decode(),
            }, token=self.auditor)
            return payload["evidence"]["id"]

        self.left = up("recon-book.xlsx", BOOK)
        self.right = up("recon-bank.xlsx", BANK)

    def test_invalid_mapping_stops_processing_and_stores_nothing(self):
        before = self.api._count("SELECT COUNT(*) FROM reconciliation_runs")
        status, payload = self.call("POST", "/api/reconciliation/run", {
            "engagement_id": self.acme_eng, "left_evidence_id": self.left,
            "right_evidence_id": self.right, "mapping": {"left_date": "NotAColumn"},
        }, token=self.auditor)
        self.assertEqual(status, 400)
        self.assertIn("NotAColumn", payload["error"])
        self.assertEqual(self.api._count("SELECT COUNT(*) FROM reconciliation_runs"), before)

    def test_the_same_file_on_both_sides_is_refused(self):
        status, _ = self.call("POST", "/api/reconciliation/run", {
            "engagement_id": self.acme_eng, "left_evidence_id": self.left,
            "right_evidence_id": self.left, "mapping": {},
        }, token=self.auditor)
        self.assertEqual(status, 400)

    def test_known_dataset_produces_the_expected_figures(self):
        status, payload = self.call("POST", "/api/reconciliation/run", {
            "engagement_id": self.acme_eng, "left_evidence_id": self.left,
            "right_evidence_id": self.right, "mapping": {},
        }, token=self.auditor)
        self.assertEqual(status, 201)
        summary = payload["run"]["result"]["summary"]
        self.assertEqual(summary["total_left"], 3)
        self.assertEqual(summary["total_right"], 3)
        matched = summary["matched_by_reference"] + summary["matched_by_date_and_amount"]
        self.assertEqual(matched, 2, "UTR001 and UTR002 should pair one-to-one")
        self.assertEqual(summary["unmatched_left"], 1)
        self.assertEqual(summary["unmatched_right"], 1)

    def test_one_transaction_is_never_matched_twice(self):
        _, payload = self.call("POST", "/api/reconciliation/run", {
            "engagement_id": self.acme_eng, "left_evidence_id": self.left,
            "right_evidence_id": self.right, "mapping": {},
        }, token=self.auditor)
        result = payload["run"]["result"]
        pairs = result["pass1_reference_matches"] + result["pass2_date_amount_matches"]
        seen_left = [json.dumps(p["left"], sort_keys=True, default=str) for p in pairs]
        self.assertEqual(len(seen_left), len(set(seen_left)))

    def test_a_manual_match_requires_a_reason(self):
        _, payload = self.call("POST", "/api/reconciliation/run", {
            "engagement_id": self.acme_eng, "left_evidence_id": self.left,
            "right_evidence_id": self.right, "mapping": {},
        }, token=self.auditor)
        run_id = payload["run"]["id"]
        status, body = self.call("POST", f"/api/reconciliation/runs/{run_id}/match",
                                 {"left_index": 0, "right_index": 0, "comment": ""}, token=self.auditor)
        self.assertEqual(status, 400)
        self.assertIn("why", body["error"].lower())

    def test_suggested_mapping_is_accepted_by_the_engine(self):
        _, suggestion = self.call("POST", "/api/reconciliation/suggest-mapping", {
            "left_evidence_id": self.left, "right_evidence_id": self.right,
        }, token=self.auditor)
        status, _ = self.call("POST", "/api/reconciliation/run", {
            "engagement_id": self.acme_eng, "left_evidence_id": self.left,
            "right_evidence_id": self.right, "mapping": suggestion["mapping"],
        }, token=self.auditor)
        self.assertEqual(status, 201, "a suggested mapping must not be rejected by the engine")

    def test_original_headers_are_accepted_as_well_as_cleaned_names(self):
        status, _ = self.call("POST", "/api/reconciliation/run", {
            "engagement_id": self.acme_eng, "left_evidence_id": self.left,
            "right_evidence_id": self.right,
            "mapping": {"left_date": "Date", "right_date": "Date"},
        }, token=self.auditor)
        self.assertEqual(status, 201)


class TestExceptionsAndWorkpapers(PlatformAPITestCase):
    def test_an_exception_cannot_be_closed_without_a_decision(self):
        _, created = self.call("POST", "/api/exceptions", {
            "engagement_id": self.globex_eng, "category": "AMOUNT_MISMATCH", "severity": "HIGH",
            "description": "Book shows 1,000 against bank 900.",
        }, token=self.auditor)
        status, payload = self.call("POST", f"/api/exceptions/{created['exception']['id']}",
                                    {"status": "RESOLVED"}, token=self.auditor)
        self.assertEqual(status, 400)
        self.assertIn("conclusion", payload["error"].lower())

    def test_a_decision_is_recorded_in_the_history(self):
        _, created = self.call("POST", "/api/exceptions", {
            "engagement_id": self.globex_eng, "category": "CUT_OFF", "severity": "LOW",
            "description": "Receipt recorded one day late.",
        }, token=self.auditor)
        status, payload = self.call("POST", f"/api/exceptions/{created['exception']['id']}", {
            "status": "RESOLVED", "auditor_decision": "Immaterial timing difference; agreed to the bank advice.",
        }, token=self.auditor)
        self.assertEqual(status, 200)
        self.assertEqual(payload["exception"]["status"], "RESOLVED")
        self.assertGreaterEqual(len(payload["exception"]["history"]), 2)

    def test_a_workpaper_cannot_be_approved_while_exceptions_are_open(self):
        _, exc = self.call("POST", "/api/exceptions", {
            "engagement_id": self.globex_eng, "category": "OTHER", "severity": "MEDIUM",
            "description": "Open item blocking approval.",
        }, token=self.auditor)
        _, wp = self.call("POST", "/api/workpapers", {
            "engagement_id": self.globex_eng, "wp_ref": "C-200", "audit_area": "Inventory",
            "objective": "To confirm inventory existence.",
        }, token=self.auditor)
        wid = wp["workpaper"]["id"]
        self.call("POST", f"/api/workpapers/{wid}", {"action": "submit"}, token=self.auditor)
        status, payload = self.call("POST", f"/api/workpapers/{wid}",
                                    {"action": "approve", "conclusion": "Fine."}, token=self.auditor)
        self.assertEqual(status, 409)
        self.assertIn("exception", payload["error"].lower())

        self.call("POST", f"/api/exceptions/{exc['exception']['id']}", {
            "status": "REJECTED", "auditor_decision": "Not an exception on review.",
        }, token=self.auditor)
        status, payload = self.call("POST", f"/api/workpapers/{wid}",
                                    {"action": "approve", "conclusion": "Inventory existence confirmed."},
                                    token=self.auditor)
        self.assertEqual(status, 403)            # nobody approves a workpaper they prepared
        status, payload = self.call("POST", f"/api/workpapers/{wid}",
                                    {"action": "approve", "conclusion": "Inventory existence confirmed."},
                                    token=self.admin)
        self.assertEqual(status, 200)
        self.assertEqual(payload["workpaper"]["approval_status"], "APPROVED")
        self.assertTrue(payload["workpaper"]["reviewed_by_name"])

    def test_approval_requires_a_conclusion(self):
        _, wp = self.call("POST", "/api/workpapers", {
            "engagement_id": self.globex_eng, "wp_ref": "C-300", "audit_area": "Inventory",
            "objective": "To confirm inventory valuation.",
        }, token=self.auditor)
        wid = wp["workpaper"]["id"]
        self.call("POST", f"/api/workpapers/{wid}", {"action": "submit"}, token=self.auditor)
        status, payload = self.call("POST", f"/api/workpapers/{wid}", {"action": "approve"}, token=self.auditor)
        self.assertIn(status, (400, 409))

    def test_export_produces_a_real_file(self):
        _, wp = self.call("POST", "/api/workpapers", {
            "engagement_id": self.globex_eng, "wp_ref": "C-400", "audit_area": "Payables",
            "objective": "To confirm supplier balances.", "conclusion": "Agreed.",
        }, token=self.auditor)
        status, response = self.call("GET", f"/api/workpapers/{wp['workpaper']['id']}/export",
                                     token=self.auditor, query={"fmt": ["xlsx"]})
        self.assertEqual(status, 200)
        self.assertIsInstance(response, FileResponse)
        self.assertTrue(response.path.exists())
        self.assertGreater(response.path.stat().st_size, 0)

    def test_a_client_cannot_download_an_unapproved_workpaper(self):
        _, wp = self.call("POST", "/api/workpapers", {
            "engagement_id": self.acme_eng, "wp_ref": "B-900", "audit_area": "Cash & Bank",
            "objective": "Draft not released to the client.",
        }, token=self.auditor)
        status, _ = self.call("GET", f"/api/workpapers/{wp['workpaper']['id']}/export",
                              token=self.acme, query={"fmt": ["xlsx"]})
        self.assertEqual(status, 403)


class TestDashboardAndAdmin(PlatformAPITestCase):
    def test_dashboard_reports_real_counts_only(self):
        status, payload = self.call("GET", "/api/dashboard", token=self.auditor)
        self.assertEqual(status, 200)
        metrics = payload["metrics"]
        self.assertEqual(
            metrics["active_engagements"],
            self.api._count("SELECT COUNT(*) FROM engagements WHERE status NOT IN ('COMPLETE','ARCHIVED')"),
        )
        for value in metrics.values():
            self.assertIsInstance(value, int)
        self.assertNotIn("unread_messages", metrics,
                         "a metric with no source must be omitted, not guessed")

    def test_admin_can_create_a_user_and_a_client_needs_an_organisation(self):
        status, payload = self.call("POST", "/api/admin/users", {
            "full_name": "New Auditor", "email": "new.auditor@genesisai.local",
            "role": "AUDITOR", "password": "Auditor@9999",
        }, token=self.admin)
        self.assertEqual(status, 201)
        self.assertNotIn("password_hash", payload["user"])

        status, payload = self.call("POST", "/api/admin/users", {
            "full_name": "Orphan Client", "email": "orphan@client.local",
            "role": "CLIENT", "password": "Client@9999",
        }, token=self.admin)
        self.assertEqual(status, 400)
        self.assertIn("organisation", payload["error"].lower())

    def test_short_passwords_are_refused(self):
        status, _ = self.call("POST", "/api/admin/users", {
            "full_name": "Weak", "email": "weak@genesisai.local", "role": "AUDITOR", "password": "short",
        }, token=self.admin)
        self.assertEqual(status, 400)

    def test_state_changes_are_written_to_the_audit_log(self):
        self.call("POST", "/api/engagements", {
            "name": "Logged engagement", "org_id": self.api.db.list_organisations()[0]["id"],
            "reporting_period": "FY 2026",
        }, token=self.auditor)
        _, payload = self.call("GET", "/api/admin/logs", token=self.admin, query={"limit": ["50"]})
        actions = [row["action"] for row in payload["logs"]]
        self.assertIn("engagement_created", actions)
        self.assertIn("user_login", actions)

    def test_model_configuration_round_trips(self):
        status, _ = self.call("POST", "/api/admin/model",
                              {"model": "qwen2.5:3b", "num_ctx": 8192, "timeout": 60}, token=self.admin)
        self.assertEqual(status, 200)
        _, payload = self.call("GET", "/api/admin/model", token=self.admin)
        self.assertEqual(payload["num_ctx"], 8192)
        self.assertEqual(payload["timeout"], 60)

    def test_unknown_paths_are_not_claimed(self):
        self.assertIsNone(self.api.handle("GET", "/api/health", {}, None, Headers()))
        self.assertIsNone(self.api.handle("GET", "/api/reports", {}, None, Headers()))


class TestKeepAliveRegression(unittest.TestCase):
    """A POST that is refused must still consume its body."""

    @classmethod
    def setUpClass(cls) -> None:
        from audit_agent.web.server import WebAppState, make_handler

        cls.tmp = Path(tempfile.mkdtemp(prefix="genesis-http-"))
        (cls.tmp / "ws").mkdir()
        cls.state = WebAppState(workspace_dir=str(cls.tmp / "ws"), output_dir=str(cls.tmp / "out"))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.state))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_a_refused_post_does_not_corrupt_the_next_request(self):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = json.dumps({"padding": "x" * 500})
        conn.request("POST", "/api/not-a-real-route", body=body,
                     headers={"Content-Type": "application/json"})
        first = conn.getresponse()
        first.read()
        self.assertEqual(first.status, 404)

        conn.request("GET", "/api/health")
        second = conn.getresponse()
        second.read()
        self.assertEqual(second.status, 401, "the reused connection must receive the platform auth challenge")
        conn.close()

    def test_a_rejected_login_does_not_corrupt_the_next_request(self):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/api/auth/login",
                     body=json.dumps({"email": "nobody@example.com", "password": "wrong"}),
                     headers={"Content-Type": "application/json"})
        first = conn.getresponse()
        first.read()
        self.assertEqual(first.status, 401)

        conn.request("POST", "/api/auth/login",
                     body=json.dumps({"email": "admin@genesisai.local", "password": "Admin@1234"}),
                     headers={"Content-Type": "application/json"})
        second = conn.getresponse()
        second.read()
        self.assertEqual(second.status, 200, "the reused connection must still accept a valid login")
        conn.close()


class TestReconciliationEngineRegressions(unittest.TestCase):
    """Regression coverage for previously reported analyzer defects."""

    def test_an_empty_reference_cell_does_not_abort_the_run(self):
        """analyzer.py:151 — `left.get(l_ref)` is None when the cell is empty.

        The guard there checks whether the reference *column* was resolved, not
        whether the *cell* holds a value, so `None + " "` raises and the whole
        reconciliation dies rather than one pair being skipped. An empty
        reference is ordinary in a bank statement.

        Both residual rows share an amount so the pair survives the blocking
        filter and reaches the key-building code.
        """
        from audit_agent.tools.analyzer import multi_pass_reconcile

        book = [
            {"reference": "UTR001", "date": "2026-07-01", "amount": 100.0, "narration": "Supplier payment"},
            {"reference": None, "date": "2026-07-02", "amount": 250.0, "narration": "Bank charge levied"},
        ]
        bank = [
            {"reference": "UTR001", "date": "2026-07-01", "amount": 100.0, "narration": "Supplier payment"},
            {"reference": "UTR777", "date": "2026-07-09", "amount": 250.0, "narration": "Service fee"},
        ]
        result = multi_pass_reconcile(book, bank)  # must not raise TypeError
        self.assertEqual(result["summary"]["unmatched_left"], 1)
        self.assertEqual(result["summary"]["unmatched_right"], 1)

    def test_a_single_row_is_not_proposed_as_a_grouped_aggregate(self):
        """analyzer.py:1031 — the shifted-date grouping pass has no size guard.

        Its same-date sibling skips a group of one row against one row; this one
        does not, so a lone pair is raised a second time as a "grouped amount
        total" at 0.85 confidence, against the 0.25 the amount-only pass gave
        it. The duplication wastes a reviewer's time; the inflated confidence is
        worse, because triaging by confidence surfaces a pairing whose only
        shared attribute is the amount.
        """
        from audit_agent.tools.analyzer import multi_pass_reconcile

        result = multi_pass_reconcile(
            [{"Reference": "A-1", "Date": "2026-02-01", "Amount": 55.00, "Narration": "Rent"}],
            [{"Reference": "B-2", "Date": "2026-02-04", "Amount": 55.00, "Narration": "Refund"}],
        )
        candidates = result["verification_candidates"]

        # A single possible pairing must be raised exactly once.
        self.assertEqual(
            len(candidates), 1,
            f"one pair produced {len(candidates)} review candidates: "
            f"{[c.get('criteria') for c in candidates]}",
        )
        # And never described as an aggregate of one row.
        for candidate in candidates:
            self.assertNotIn(
                "grouped amount total", candidate.get("criteria") or [],
                "a one-to-one pair was labelled a grouped aggregate",
            )
            self.assertNotIn("1 book rows aggregate", str(candidate.get("left_narration") or ""))

    def test_the_amount_only_pair_is_still_left_unmatched(self):
        """The corroboration fix itself — this one must pass, and keep passing.

        Pairing a rent payment with a refund three days later on amount alone is
        a conclusion only an auditor may reach.
        """
        from audit_agent.tools.analyzer import multi_pass_reconcile

        result = multi_pass_reconcile(
            [{"Reference": "A-1", "Date": "2026-02-01", "Amount": 55.00, "Narration": "Rent"}],
            [{"Reference": "B-2", "Date": "2026-02-04", "Amount": 55.00, "Narration": "Refund"}],
        )
        summary = result["summary"]
        self.assertEqual(summary["unmatched_left"], 1)
        self.assertEqual(summary["unmatched_right"], 1)
        self.assertEqual(
            summary["matched_by_reference"] + summary["matched_by_date_and_amount"], 0,
            "an amount-only pair must never be matched automatically",
        )
        self.assertGreaterEqual(len(result["verification_candidates"]), 1,
                                "it must still be offered for review")

    def test_separate_debit_and_credit_columns_with_a_suffix_are_detected(self):
        """The other half of the fix: `deposit_inr` / `withdrawal_inr`.

        When neither column resolves, every bank row loses its amount and drops
        out silently — a run that reports a clean reconciliation having
        processed nothing.
        """
        from audit_agent.tools.analyzer import multi_pass_reconcile

        book = [{"bank_ref": "BNK1", "posting_date": "2026-10-01", "net_amount_inr": "100.00"},
                {"bank_ref": "BNK2", "posting_date": "2026-10-02", "net_amount_inr": "250.00"},
                {"bank_ref": "BNK3", "posting_date": "2026-10-03", "net_amount_inr": "500.00"}]
        bank = [{"utr_bank_reference": "BNK1", "value_date": "2026-10-01", "deposit_inr": "100.00", "withdrawal_inr": "0"},
                {"utr_bank_reference": "BNK2", "value_date": "2026-10-02", "deposit_inr": "200.00", "withdrawal_inr": "0"},
                {"utr_bank_reference": "BNK9", "value_date": "2026-10-05", "deposit_inr": "500.00", "withdrawal_inr": "0"}]
        result = multi_pass_reconcile(book, bank,
                                      left_ref_field="bank_ref", right_ref_field="utr_bank_reference")

        self.assertNotIn("None", str(result["columns_used"]["right"]["amount"]),
                         "the bank amount column was not resolved")
        self.assertEqual(result["summary"]["reference_exact_matches"], 1)
        self.assertEqual(result["summary"]["amount_mismatches"], 1)
        self.assertEqual(result["summary"]["unmatched_left"], 1)
        self.assertEqual(result["summary"]["unmatched_right"], 1)


class TestClientAuditorParity(PlatformAPITestCase):
    """A client and their auditor must see the same figures on the same file.

    Both paths end in multi_pass_reconcile, but ReconciliationService passes
    engine options the bare call does not. If those drift apart the client is
    shown exceptions their auditor cannot see, which is worse than showing
    them nothing at all.
    """

    def test_engine_settings_match_the_service(self):
        import inspect
        from audit_agent.platform.services import ReconciliationService
        from audit_agent.web.platform_api import ENGINE_DEFAULTS

        source = inspect.getsource(ReconciliationService.run_reconciliation)
        for key in ENGINE_DEFAULTS:
            with self.subTest(setting=key):
                self.assertIn(f"{key}=", source,
                              f"{key} is no longer passed by the service; ENGINE_DEFAULTS is stale")
        self.assertTrue(ENGINE_DEFAULTS["allow_unconfirmed_date_amount"])

    def test_both_paths_agree_on_the_same_documents(self):
        from audit_agent.tools.analyzer import multi_pass_reconcile
        from audit_agent.web.platform_api import ENGINE_DEFAULTS

        book = [{"reference": "A1", "date": "2026-07-01", "amount": 100.0, "narration": "Rent paid"},
                {"reference": "A2", "date": "2026-07-02", "amount": 250.0, "narration": "Supplier"},
                {"reference": "A3", "date": "2026-07-03", "amount": 75.0, "narration": "Utilities"}]
        bank = [{"reference": "B1", "date": "2026-07-01", "amount": 100.0, "narration": "Rent paid"},
                {"reference": "B2", "date": "2026-07-04", "amount": 250.0, "narration": "Supplier"},
                {"reference": "B3", "date": "2026-07-09", "amount": 980.0, "narration": "Other"}]

        client_side = multi_pass_reconcile(book, bank, **ENGINE_DEFAULTS)["summary"]
        auditor_side = multi_pass_reconcile(
            book, bank,
            tolerance=0.01, date_window_days=5, max_combination_size=28,
            allow_grouped_date_totals=True, case_insensitive_ref=True,
            allow_unconfirmed_date_amount=True,
        )["summary"]

        for key in ("matched_by_reference", "matched_by_date_and_amount",
                    "unmatched_left", "unmatched_right", "signed_total_variance"):
            with self.subTest(figure=key):
                self.assertEqual(client_side[key], auditor_side[key])


if __name__ == "__main__":
    unittest.main()
