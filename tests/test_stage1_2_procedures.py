"""HTTP integration coverage for deterministic Stage 1.2 procedures."""

from __future__ import annotations

import base64
import io
import json
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

from openpyxl import Workbook

import signin

from audit_agent.web.server import WebAppState, make_handler
from audit_agent.platform.procedures import canonical_result_hash


def csv_bytes(rows: list[dict[str, object]]) -> bytes:
    cols = list(rows[0])
    lines = [",".join(cols)]
    for row in rows:
        lines.append(",".join(str(row.get(col, "")) for col in cols))
    return ("\n".join(lines) + "\n").encode("utf-8")


def xlsx_bytes(rows: list[dict[str, object]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(list(rows[0]))
    for row in rows:
        sheet.append([row.get(col) for col in rows[0]])
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def docx_bytes(text: str) -> bytes:
    import zipfile

    document = (
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
        "<w:body><w:p><w:r><w:t>" + escape(text) + "</w:t></w:r></w:p></w:body></w:document>"
    )
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("word/document.xml", document)
    return output.getvalue()


def pdf_bytes(text: str) -> bytes:
    """Build a small valid, text-native one-page PDF without renaming another format."""
    safe_text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe_text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(out)


class Stage12HTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="genesis-stage12-http-")
        self.root = Path(self.temp.name)
        self.state = WebAppState(workspace_dir=str(self.root / "workspace"), output_dir=self.root / "output")
        self.api = self.state.platform
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.connection = HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=30)
        self.tokens = {
            "admin": self.login("admin@genesisai.local", "Admin@1234"),
            "auditor": self.login("auditor@genesisai.local", "Auditor@1234"),
            "client": self.login("client.acme@acme.local", "Client@1234"),
            "globex": self.login("client.globex@globex.local", "Client@1234"),
        }
        auditor = self.api.auth.authenticate(self.tokens["auditor"].partition("=")[2])
        self.engagement_id = next(e["id"] for e in self.api.db.list_engagements_for_user(auditor) if "Cash" in e["name"])
        self.other_engagement_id = next(e["id"] for e in self.api.db.list_engagements_for_user(
            self.api.auth.authenticate(self.tokens["admin"].partition("=")[2])) if e["id"] != self.engagement_id)
        self.unassigned = self.api.auth.create_user(
            "unassigned-stage12@genesis.local", "Unassigned", "AUDITOR", None, "Stage12@1234")
        self.tokens["unassigned"] = self.login("unassigned-stage12@genesis.local", "Stage12@1234")

    def tearDown(self) -> None:
        self.connection.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def request(self, method: str, path: str, body: dict | None = None, role: str | None = None):
        headers = {"Content-Type": "application/json"}
        if role:
            headers["Cookie"] = self.tokens[role]
        self.connection.request(method, path, json.dumps(body).encode() if body is not None else None, headers)
        response = self.connection.getresponse()
        self.answer = response
        raw = response.read()
        content_type = response.getheader("Content-Type", "")
        if "application/json" in content_type:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except ValueError:
                payload = raw.decode("utf-8", errors="replace")
        else:
            payload = raw
        return response.status, payload, content_type

    def login(self, email: str, password: str) -> str:
        status, payload, _ = self.request("POST", "/api/auth/login", {"email": email, "password": password})
        self.assertEqual(status, 200, payload)
        return signin.from_answer(self.answer)

    def upload(self, role: str, engagement_id: str, filename: str, raw: bytes):
        path = "/api/portal/upload" if role == "client" else "/api/evidence/upload"
        return self.request("POST", path, {
            "engagement_id": engagement_id, "filename": filename,
            "content_base64": base64.b64encode(raw).decode("ascii"),
        }, role)

    def run_procedure(self, procedure: str, evidence_ids: list[str], role: str = "auditor", parameters=None,
                      engagement_id: str | None = None):
        return self.request("POST", f"/api/engagements/{engagement_id or self.engagement_id}/procedures/run", {
            "procedure_id": procedure, "evidence_ids": evidence_ids, "parameters": parameters or {},
        }, role)

    def successful_procedure_handoff(self):
        rows = [{"Reference": "WP-1", "Date": "2026-04-01", "Amount": 31.50}]
        status, uploaded, _ = self.upload("auditor", self.engagement_id, "handoff.csv", csv_bytes(rows))
        self.assertEqual(status, 201, uploaded)
        evidence_id = uploaded["evidence"]["id"]
        status, response, _ = self.run_procedure("profile_dataset", [evidence_id])
        self.assertEqual(status, 200, response)
        run = response["run"]
        return evidence_id, {
            "engagement_id": self.engagement_id,
            "run_id": run["id"],
            "procedure_id": run["procedure_id"],
            "evidence_ids": [evidence_id],
            "result": run["result"],
            "result_hash": run["result_hash"],
            "wp_ref": "PROC-100",
            "audit_area": "Cash & Bank",
            "objective": "Retain the verified procedure output with its source evidence.",
            "procedure_performed": "Run deterministic dataset profiling.",
        }

    def create_handoff_workpaper(self, payload, role="auditor"):
        return self.request("POST", "/api/workpapers", payload, role)

    def test_successful_procedure_handoff_creates_linked_draft_workpaper(self):
        evidence_id, handoff = self.successful_procedure_handoff()
        status, response, _ = self.create_handoff_workpaper(handoff)
        self.assertEqual(status, 201, response)
        workpaper = response["workpaper"]
        self.assertEqual(workpaper["approval_status"], "DRAFT")
        self.assertEqual(workpaper["evidence_ids"], [evidence_id])
        linked = workpaper["results"]["procedure_run"]
        self.assertEqual(linked["run_id"], handoff["run_id"])
        self.assertEqual(linked["procedure_id"], handoff["procedure_id"])
        self.assertEqual(linked["engagement_id"], handoff["engagement_id"])
        self.assertEqual(linked["result"], handoff["result"])
        self.assertEqual(linked["result_hash"], handoff["result_hash"])

    def test_procedure_result_hash_survives_browser_json_number_round_trip(self):
        original = {"amount": 410.0, "nested": [{"zero": 0.0, "fraction": 0.125}]}
        # JavaScript JSON.stringify emits integral-valued numbers without a .0 suffix.
        browser_json = json.dumps(original).replace("410.0", "410").replace("0.0", "0")
        browser_result = json.loads(browser_json)
        self.assertEqual(canonical_result_hash(original), canonical_result_hash(browser_result))

    def test_canonical_hash_preserves_fractional_values_and_rejects_non_finite(self):
        self.assertNotEqual(canonical_result_hash({"nested": [410.0, 0.125]}),
                            canonical_result_hash({"nested": [410, 0.126]}))
        with self.assertRaises(ValueError):
            canonical_result_hash({"nested": [float("nan")]})

    def test_browser_rounded_procedure_result_creates_linked_draft_workpaper(self):
        evidence_id, handoff = self.successful_procedure_handoff()
        encoded = json.dumps(handoff)
        # Emulate the browser's JSON number serialization for every integral float.
        encoded = re.sub(r"(?<![\w.])(-?\d+)\.0(?=[,}\]])", r"\1", encoded)
        browser_handoff = json.loads(encoded)
        self.assertNotEqual(json.dumps(handoff["result"]), json.dumps(browser_handoff["result"]))
        status, response, _ = self.create_handoff_workpaper(browser_handoff)
        self.assertEqual(status, 201, response)
        workpaper = response["workpaper"]
        self.assertEqual(workpaper["approval_status"], "DRAFT")
        self.assertEqual(workpaper["evidence_ids"], [evidence_id])
        self.assertEqual(workpaper["results"]["procedure_run"]["result_hash"], handoff["result_hash"])

    def test_procedure_handoff_rejects_modified_result(self):
        _, handoff = self.successful_procedure_handoff()
        handoff["result"]["row_count"] += 1
        status, response, _ = self.create_handoff_workpaper(handoff)
        self.assertEqual(status, 400, response)

    def test_procedure_handoff_rejects_modified_hash(self):
        _, handoff = self.successful_procedure_handoff()
        handoff["result_hash"] = "0" * 64 if handoff["result_hash"] != "0" * 64 else "1" * 64
        status, response, _ = self.create_handoff_workpaper(handoff)
        self.assertEqual(status, 400, response)

    def test_procedure_handoff_rejects_unknown_run(self):
        _, handoff = self.successful_procedure_handoff()
        handoff["run_id"] = "f" * 16
        status, response, _ = self.create_handoff_workpaper(handoff)
        self.assertEqual(status, 404, response)

    def test_procedure_handoff_rejects_failed_run(self):
        empty_csv = b"Reference,Amount\n"
        status, uploaded, _ = self.upload("auditor", self.engagement_id, "failed-profile.csv", empty_csv)
        self.assertEqual(status, 201, uploaded)
        evidence_id = uploaded["evidence"]["id"]
        status, failure, _ = self.run_procedure("profile_dataset", [evidence_id])
        self.assertEqual(status, 422, failure)
        failed = next(row for row in self.api.db.list_audit_logs(engagement_id=self.engagement_id, limit=100)
                      if row["action"] == "procedure_run_failed" and row["details"].get("evidence_ids") == [evidence_id])
        handoff = {
            "engagement_id": self.engagement_id, "run_id": failed["target_id"],
            "procedure_id": "profile_dataset", "evidence_ids": [evidence_id],
            "result": {}, "result_hash": "0" * 64, "wp_ref": "PROC-FAIL",
            "objective": "Must not link an unsuccessful run.",
        }
        status, response, _ = self.create_handoff_workpaper(handoff)
        self.assertEqual(status, 409, response)

    def test_procedure_handoff_rejects_mismatched_evidence_and_procedure(self):
        evidence_id, handoff = self.successful_procedure_handoff()
        _, second, _ = self.upload("auditor", self.engagement_id, "other-handoff.csv",
                                   csv_bytes([{"Reference": "WP-2", "Date": "2026-04-02", "Amount": 12}]))
        handoff["evidence_ids"] = [second["evidence"]["id"]]
        status, response, _ = self.create_handoff_workpaper(handoff)
        self.assertEqual(status, 400, response)

        handoff["evidence_ids"] = [evidence_id]
        handoff["procedure_id"] = "detect_duplicates"
        status, response, _ = self.create_handoff_workpaper(handoff)
        self.assertEqual(status, 400, response)

    def test_procedure_handoff_rejects_cross_engagement_run_and_evidence(self):
        evidence_id, handoff = self.successful_procedure_handoff()
        status, other, _ = self.upload("admin", self.other_engagement_id, "other-engagement.csv",
                                       csv_bytes([{"Reference": "OTHER", "Date": "2026-04-03", "Amount": 8}]))
        self.assertEqual(status, 201, other)
        handoff["evidence_ids"] = [other["evidence"]["id"]]
        status, response, _ = self.create_handoff_workpaper(handoff)
        self.assertEqual(status, 400, response)

        handoff["evidence_ids"] = [evidence_id]
        handoff["engagement_id"] = self.other_engagement_id
        handoff["wp_ref"] = "PROC-CROSS"
        status, response, _ = self.create_handoff_workpaper(handoff, role="admin")
        self.assertEqual(status, 403, response)

    def test_procedure_handoff_rejects_unauthorized_user(self):
        _, handoff = self.successful_procedure_handoff()
        status, response, _ = self.create_handoff_workpaper(handoff, role="unassigned")
        self.assertEqual(status, 403, response)

    def test_client_document_extraction_engine_error_is_not_success(self):
        client = self.api.auth.authenticate(self.tokens["client"].partition("=")[2])
        admin = self.api.auth.authenticate(self.tokens["admin"].partition("=")[2])
        client_engagement = next(e["id"] for e in self.api.db.list_engagements_for_user(client))
        self.api.set_org_capabilities(admin, client["org_id"], ["document_extraction"])
        status, uploaded, _ = self.upload("client", client_engagement, "client-invoice.pdf",
                                         pdf_bytes("INVOICE INV-9 Total 10.00"))
        self.assertEqual(status, 201, uploaded)
        with patch("audit_agent.web.platform_api.read_pdf", return_value={"error": "PDF text extraction failed."}):
            status, response, _ = self.request("POST", "/api/portal/run", {
                "capability": "document_extraction", "evidence_ids": [uploaded["evidence"]["id"]],
            }, "client")
        self.assertEqual(status, 422, response)
        self.assertIn("PDF text extraction failed", response["error"])
        self.assertNotIn("run", response)

    def test_procedure_document_extraction_engine_error_is_failed_run(self):
        status, uploaded, _ = self.upload("auditor", self.engagement_id, "engine-error.pdf",
                                         pdf_bytes("Accepted evidence with readable text."))
        self.assertEqual(status, 201, uploaded)
        evidence_id = uploaded["evidence"]["id"]
        with patch("audit_agent.platform.procedures.read_document",
                   return_value={"error": "Simulated extraction engine failure."}):
            status, response, _ = self.run_procedure("document_extraction", [evidence_id])
        self.assertEqual(status, 422, response)
        self.assertIn("Simulated extraction engine failure", response["error"])
        self.assertNotIn("run", response)
        failed = next(row for row in self.api.db.list_audit_logs(engagement_id=self.engagement_id, limit=100)
                      if row["action"] == "procedure_run_failed"
                      and row["details"].get("evidence_ids") == [evidence_id])
        self.assertEqual(failed["details"]["status"], "FAILED")

    def test_deterministic_procedure_http_routes_execute_csv_and_real_xlsx(self):
        csv_rows = [
            {"Reference": "R1", "Date": "2026-01-01", "Amount": "10.00"},
            {"Reference": "R2", "Date": "2026-01-02", "Amount": "20.00"},
            {"Reference": "R3", "Date": "2026-01-03", "Amount": "30.00"},
        ]
        status, uploaded, _ = self.upload("auditor", self.engagement_id, "profile.csv", csv_bytes(csv_rows))
        self.assertEqual(status, 201, uploaded)
        profile_id = uploaded["evidence"]["id"]
        status, profile, _ = self.run_procedure("profile_dataset", [profile_id], "admin")
        self.assertEqual(status, 200, profile)
        self.assertTrue(profile["ok"])
        self.assertEqual(profile["run"]["status"], "COMPLETED")
        self.assertEqual(profile["run"]["result"]["row_count"], 3)
        self.assertEqual(profile["run"]["result"]["column_count"], 3)
        self.assertEqual(profile["run"]["evidence"][0]["id"], profile_id)
        self.assertTrue(profile["run"]["review_required"])

        xlsx_rows = [
            {"Reference": "INV-1", "Date": "2026-02-01", "Amount": 85.0},
            {"Reference": "INV-1", "Date": "2026-02-01", "Amount": 85.0},
            {"Reference": "INV-2", "Date": "2026-02-02", "Amount": 12.0},
        ]
        status, uploaded, _ = self.upload("auditor", self.engagement_id, "duplicates.xlsx", xlsx_bytes(xlsx_rows))
        self.assertEqual(status, 201, uploaded)
        duplicate_id = uploaded["evidence"]["id"]
        status, duplicates, _ = self.run_procedure("detect_duplicates", [duplicate_id], "auditor")
        self.assertEqual(status, 200, duplicates)
        self.assertEqual(duplicates["run"]["result"]["key_fields"], ["reference", "date", "amount"])
        self.assertEqual(duplicates["run"]["result"]["duplicate_group_count"], 1)
        self.assertEqual(duplicates["run"]["result"]["total_duplicate_rows"], 2)

        status, anomalies, _ = self.run_procedure("detect_anomalies", [profile_id], parameters={"amount_field": "Amount"})
        self.assertEqual(status, 200, anomalies)
        self.assertEqual(anomalies["run"]["result"]["total_analyzed"], 3)
        status, sample, _ = self.run_procedure("audit_sample", [profile_id], parameters={"method": "random", "sample_size": 2})
        self.assertEqual(status, 200, sample)
        self.assertEqual(sample["run"]["result"]["sample_size"], 2)
        self.assertEqual(sample["run"]["parameters"]["seed"], 42)

        logs = self.api.db.list_audit_logs(engagement_id=self.engagement_id, limit=100)
        recorded = [log for log in logs if log["action"] == "procedure_run_completed"]
        self.assertGreaterEqual(len(recorded), 4)
        self.assertEqual(recorded[0]["target_type"], "procedure_run")

    def test_procedure_permissions_evidence_validation_and_failures_are_not_success(self):
        rows = [{"Reference": "R1", "Date": "2026-01-01", "Amount": 10}]
        _, uploaded, _ = self.upload("auditor", self.engagement_id, "valid.csv", csv_bytes(rows))
        evidence_id = uploaded["evidence"]["id"]
        _, other_uploaded, _ = self.upload("auditor", self.other_engagement_id, "other.csv", csv_bytes(rows))
        other_id = other_uploaded["evidence"]["id"]

        status, body, _ = self.run_procedure("profile_dataset", [evidence_id])
        self.assertEqual(status, 200, body)
        status, body, _ = self.run_procedure("profile_dataset", [evidence_id], role="client")
        self.assertEqual(status, 403, body)
        status, body, _ = self.run_procedure("profile_dataset", [evidence_id], role="unassigned")
        self.assertEqual(status, 403, body)
        status, body, _ = self.run_procedure("profile_dataset", [other_id], role="admin")
        self.assertEqual(status, 403, body)
        status, body, _ = self.run_procedure("profile_dataset", ["unknown-evidence"])
        self.assertEqual(status, 404, body)
        status, body, _ = self.request("POST", f"/api/engagements/{self.engagement_id}/procedures/run", {
            "procedure_id": "profile_dataset", "evidence_ids": [evidence_id],
            "parameters": {"path": "/etc/passwd"},
        }, "auditor")
        self.assertEqual(status, 400, body)
        status, body, _ = self.run_procedure("run_python_analysis", [evidence_id])
        self.assertEqual(status, 400, body)
        status, body, _ = self.run_procedure("multi_pass_reconcile", [evidence_id, evidence_id])
        self.assertEqual(status, 409, body)

        status, body, _ = self.upload("client", self.engagement_id, "invalid.exe", b"x")
        self.assertEqual(status, 400, body)
        status, bad_xlsx, _ = self.upload("client", self.engagement_id, "bad.xlsx", b"not an xlsx workbook")
        self.assertEqual(status, 200, bad_xlsx)
        self.assertEqual(bad_xlsx["evidence"]["processing_status"], "FAILED")
        failed_id = bad_xlsx["evidence"]["id"]
        status, body, _ = self.run_procedure("profile_dataset", [failed_id], "admin")
        self.assertEqual(status, 422, body)
        self.assertIn("failed upload validation", body["error"].lower())
        status, empty_upload, _ = self.upload("auditor", self.engagement_id, "empty.csv", b"Reference,Amount\n")
        self.assertEqual(status, 201, empty_upload)
        status, body, _ = self.run_procedure("profile_dataset", [empty_upload["evidence"]["id"]])
        self.assertEqual(status, 422, body)
        status, body, _ = self.run_procedure("document_extraction", [evidence_id])
        self.assertEqual(status, 415, body)

        status, body, content_type = self.request(
            "POST", f"/api/engagements/{self.engagement_id}/procedures/run",
            {"procedure_id": "profile_dataset", "evidence_ids": [evidence_id]}, None)
        self.assertEqual(status, 401)
        self.assertIn("application/json", content_type)

        assigned = self.api.auth.create_user("assigned-stage12@genesis.local", "Assigned", "AUDITOR", None,
                                             "Stage12@1234")
        self.api.db.assign_engagement_member(self.engagement_id, assigned["id"], "Assigned")
        self.tokens["assigned"] = self.login("assigned-stage12@genesis.local", "Stage12@1234")
        status, response, _ = self.run_procedure("profile_dataset", [evidence_id], "assigned")
        self.assertEqual(status, 200, response)
        with self.api.db.connect() as db:
            db.execute("DELETE FROM engagement_members WHERE engagement_id=? AND user_id=?",
                       (self.engagement_id, assigned["id"]))
        status, response, _ = self.run_procedure("profile_dataset", [evidence_id], "assigned")
        self.assertEqual(status, 403, response)
        status, logout, _ = self.request("POST", "/api/auth/logout", {}, "assigned")
        self.assertEqual(status, 200, logout)
        status, response, _ = self.run_procedure("profile_dataset", [evidence_id], "assigned")
        self.assertEqual(status, 401, response)

    def test_document_extraction_and_preview_return_text_pages_ocr_confidence_and_review(self):
        sample = "INVOICE INV-456 Date: 2026-01-12 Total: 125.50"
        status, uploaded, _ = self.upload("auditor", self.engagement_id, "invoice.pdf", pdf_bytes(sample))
        self.assertEqual(status, 201, uploaded)
        eid = uploaded["evidence"]["id"]
        status, preview, _ = self.request("GET", f"/api/evidence/{eid}/preview", role="auditor")
        self.assertEqual(status, 200, preview)
        self.assertIn("INVOICE", preview["text"])
        self.assertTrue(preview["pages"])
        self.assertIn("extraction_confidence", preview)
        self.assertIn("page_confidences", preview)
        self.assertIn("extracted_fields", preview)
        self.assertTrue(preview["review_required"])
        status, extraction, _ = self.run_procedure("document_extraction", [eid])
        self.assertEqual(status, 200, extraction)
        self.assertIn("INV-456", extraction["run"]["result"]["full_text"])

        docx = "Supporting narrative with invoice INV-789 dated 2026-02-20 for 99.00"
        status, uploaded, _ = self.upload("auditor", self.engagement_id, "memo.docx", docx_bytes(docx))
        self.assertEqual(status, 201, uploaded)
        docx_id = uploaded["evidence"]["id"]
        status, preview, _ = self.request("GET", f"/api/evidence/{docx_id}/preview", role="auditor")
        self.assertEqual(status, 200, preview)
        self.assertIn("INV-789", preview["text"])
        self.assertIn("invoice_or_ref_numbers", preview["extracted_fields"])
        self.assertEqual(preview["pages"], [])

    def test_client_upload_status_manual_match_workpaper_rules_and_download_scope(self):
        client = self.api.auth.authenticate(self.tokens["client"].partition("=")[2])
        client_engagement = next(e["id"] for e in self.api.db.list_engagements_for_user(client))
        request_status, request_payload, _ = self.request("POST", "/api/document-requests", {
            "engagement_id": client_engagement, "title": "Bank statement", "description": "April statement",
        }, "auditor")
        self.assertEqual(request_status, 201, request_payload)
        request_id = request_payload["document_request"]["id"]
        status, upload, _ = self.upload("client", client_engagement, "client.csv",
                                        csv_bytes([{"Date": "2026-01-01", "Amount": 10, "Reference": "C1"}]))
        self.assertEqual(status, 201, upload)
        self.assertEqual(upload["evidence"]["processing_status"], "PARSED")
        # Attach to a request via the portal upload contract; the persisted request moves to SUBMITTED.
        status, upload, _ = self.request("POST", "/api/portal/upload", {
            "engagement_id": client_engagement, "request_id": request_id, "filename": "requested.csv",
            "content_base64": base64.b64encode(csv_bytes([{"Date": "2026-01-02", "Amount": 5, "Reference": "C2"}])).decode(),
        }, "client")
        self.assertEqual(status, 201, upload)
        self.assertEqual(self.api.db.list_document_requests(client_engagement)[0]["status"], "SUBMITTED")

        book = [{"Reference": "BOOK-1", "Date": "2026-03-01", "Amount": 10}]
        bank = [{"Reference": "BANK-1", "Date": "2026-03-10", "Amount": 20}]
        _, left, _ = self.upload("auditor", self.engagement_id, "book.csv", csv_bytes(book))
        _, right, _ = self.upload("auditor", self.engagement_id, "bank.csv", csv_bytes(bank))
        status, run, _ = self.request("POST", "/api/reconciliation/run", {
            "engagement_id": self.engagement_id, "left_evidence_id": left["evidence"]["id"],
            "right_evidence_id": right["evidence"]["id"], "mapping": {},
        }, "auditor")
        self.assertEqual(status, 201, run)
        run_id = run["run"]["id"]
        status, matched, _ = self.request("POST", f"/api/reconciliation/runs/{run_id}/match", {
            "left_index": 0, "right_index": 0, "comment": "Reviewed source documents and confirmed same payment.",
        }, "auditor")
        self.assertEqual(status, 200, matched)
        self.assertEqual(matched["run"]["result"]["pass1_reference_matches"][-1]["match_type"], "manual_override")
        status, denied, _ = self.request("POST", f"/api/reconciliation/runs/{run_id}/match", {
            "left_index": 0, "right_index": 0, "comment": "Client must not override audit matching.",
        }, "client")
        self.assertEqual(status, 403, denied)

        status, wp, _ = self.request("POST", "/api/workpapers", {
            "engagement_id": self.engagement_id, "wp_ref": "ST12-01", "audit_area": "Cash & Bank",
            "objective": "Confirm selected bank items agree to the book.",
            "procedure_performed": "Deterministic reconciliation with a manual override.",
            "evidence_ids": [left["evidence"]["id"]],
        }, "auditor")
        self.assertEqual(status, 201, wp)
        wp_id = wp["workpaper"]["id"]
        self.request("POST", f"/api/workpapers/{wp_id}", {"action": "submit"}, "auditor")
        status, exc, _ = self.request("POST", "/api/exceptions", {
            "engagement_id": self.engagement_id, "category": "OTHER", "severity": "HIGH",
            "description": "Blocking exception for integration workflow.",
        }, "auditor")
        self.assertEqual(status, 201, exc)
        status, blocked, _ = self.request("POST", f"/api/workpapers/{wp_id}", {
            "action": "approve", "conclusion": "Cannot approve while the blocking exception remains open.",
        }, "auditor")
        self.assertEqual(status, 409, blocked)
        open_exception_ids = [row["id"] for row in self.api._rows(
            "SELECT id FROM exceptions WHERE engagement_id=? AND status='OPEN'", (self.engagement_id,))]
        for exception_id in open_exception_ids:
            status, _, _ = self.request("POST", f"/api/exceptions/{exception_id}", {
                "status": "RESOLVED", "auditor_decision": "Resolved after source inspection and follow-up.",
            }, "auditor")
            self.assertEqual(status, 200)
        status, approved, _ = self.request("POST", f"/api/workpapers/{wp_id}", {
            "action": "approve", "conclusion": "The selected items were confirmed and the exception resolved.",
        }, "auditor")
        self.assertEqual(status, 403, approved)          # nobody approves a workpaper they prepared
        status, approved, _ = self.request("POST", f"/api/workpapers/{wp_id}", {
            "action": "approve", "conclusion": "The selected items were confirmed and the exception resolved.",
        }, "admin")
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["workpaper"]["approval_status"], "APPROVED")

        org_dir = self.root / "output" / "client_outputs" / client["org_id"]
        org_dir.mkdir(parents=True, exist_ok=True)
        report = org_dir / "authorized.xlsx"
        report.write_bytes(b"test deliverable")
        status, downloaded, _ = self.request("GET", "/api/portal/download?name=authorized.xlsx", role="client")
        self.assertEqual(status, 200)
        self.assertEqual(downloaded, report.read_bytes())
        globex = self.api.auth.authenticate(self.tokens["globex"].partition("=")[2])
        globex_dir = self.root / "output" / "client_outputs" / globex["org_id"]
        globex_dir.mkdir(parents=True, exist_ok=True)
        (globex_dir / "private.xlsx").write_bytes(b"private")
        status, denied, _ = self.request("GET", "/api/portal/download?name=authorized.xlsx", role="globex")
        self.assertEqual(status, 404, denied)

    @unittest.skipUnless(shutil.which("soffice"), "LibreOffice is needed to create a genuine XLS fixture")
    def test_legacy_xls_reaches_existing_parser_through_procedure_route(self):
        source = self.root / "legacy_source.xlsx"
        source.write_bytes(xlsx_bytes([{"Reference": "X1", "Date": "2026-02-02", "Amount": 45}]))
        command = [shutil.which("soffice"), "--headless", "--convert-to", "xls", "--outdir", str(self.root), str(source)]
        converted = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
        actual_xls = self.root / "legacy_source.xls"
        self.assertEqual(converted.returncode, 0, converted.stdout + converted.stderr)
        self.assertTrue(actual_xls.is_file(), "LibreOffice must produce an actual BIFF .xls fixture")
        status, uploaded, _ = self.upload("auditor", self.engagement_id, actual_xls.name, actual_xls.read_bytes())
        self.assertEqual(status, 201, uploaded)
        status, result, _ = self.run_procedure("profile_dataset", [uploaded["evidence"]["id"]])
        self.assertEqual(status, 200, result)
        self.assertEqual(result["run"]["result"]["row_count"], 1)

    @unittest.skipUnless(shutil.which("tesseract") and (shutil.which("pdftoppm") or shutil.which("pdftocairo")),
                         "Tesseract and Poppler are required for the scanned-PDF OCR integration check")
    def test_scanned_pdf_uses_ocr_and_requires_review(self):
        from PIL import Image, ImageDraw, ImageFont

        image = Image.new("RGB", (1400, 350), "white")
        draw = ImageDraw.Draw(image)
        arial = Path("/System/Library/Fonts/Supplemental/Arial.ttf")          # on a Mac; elsewhere the font that comes with Pillow
        draw.text((40, 50), "INVOICE INV-927 TOTAL 550.00 DATE 2026-01-15", fill="black",
                  font=ImageFont.truetype(str(arial), 40) if arial.exists() else ImageFont.load_default(40))
        output = io.BytesIO()
        image.save(output, format="PDF", resolution=150)
        status, uploaded, _ = self.upload("auditor", self.engagement_id, "scanned_invoice.pdf", output.getvalue())
        self.assertEqual(status, 201, uploaded)
        eid = uploaded["evidence"]["id"]
        status, result, _ = self.run_procedure("document_extraction", [eid])
        self.assertEqual(status, 200, result)
        self.assertTrue(result["run"]["result"]["ocr_used"])
        self.assertTrue(result["run"]["review_required"])

