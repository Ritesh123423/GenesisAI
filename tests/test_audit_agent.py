"""Unit and integration tests for AuditAgent tools and automated pipeline."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from audit_agent.agent.harness2_clarity import Harness2ClarityEngine
from audit_agent.agent.knowledge import KnowledgeStore
from audit_agent.agent.loop import run_automated_audit
from audit_agent.agent.ollama_client import extract_tool_calls
from audit_agent.agent.rag import LocalAuditRAG
from audit_agent.agent.sessions import ChatSessionStore
from audit_agent.tools.analyzer import (
    audit_sample,
    detect_anomalies,
    detect_duplicates,
    multi_pass_reconcile,
    profile_dataset,
    reconcile_datasets,
)
from audit_agent.tools.cleaner import clean_dataset
from audit_agent.tools.collector import collect_evidence
from audit_agent.tools.parser import _parse_ocr_transaction_lines, parse_tabular_file, parse_unstructured_text
from audit_agent.tools.pdf_reader import read_pdf
from audit_agent.tools.registry import AuditToolRegistry
from audit_agent.tools.reporter import generate_excel_workpaper, generate_pdf_report
from audit_agent.web.server import WebAppState, make_handler


def _build_minimal_pdf(path: Path, text: str) -> None:
    """Write a valid single-page uncompressed PDF containing `text`."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    path.write_bytes(bytes(out))


class TestAuditAgent(unittest.TestCase):
    def setUp(self) -> None:
        self.project_root = Path(__file__).resolve().parent.parent
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.sample_dir = Path(self._tmp_dir.name)
        (self.sample_dir / "general_ledger.csv").write_text(
            'Invoice ID,Posting Date,Vendor Name,Category,Amount\n'
            'INV-1001,2026-10-01,Acme Supplies LLC,Office Supplies,"$1,250.00"\n'
            'INV-1002,10/03/2026,CloudHost Inc,Software,$450.00\n'
            'INV-1003,2026-10-05,Beacon Logistics,Freight,"$2,100.00"\n'
            'INV-1003,2026-10-05,Beacon Logistics,Freight,"$2,100.00"\n'
            'INV-1004,2026-10-08,Apex Consulting,Professional Fees,"$1,800.00"\n'
            'INV-1004,2026-10-09,Apex Consulting,Professional Fees,"$1,800.00"\n'
            'INV-1005,2026-10-10,Delta Security,IT Security,"$1,500.00"\n'
            'INV-1006,2026-10-12,Nova Marketing,Advertising,"$1,100.00"\n'
            'INV-1007,2026-10-14,Summit Utilities,Utilities,$950.00\n'
            'INV-1008,2026-10-15,Vertex Hardware,Equipment,"$85,000.00"\n'
            'INV-1009,2026-10-18,Shadow Corp,Consulting,"$5,000.00"\n'
            'INV-1010,2026-10-20,Metro Travel,Travel,(320.00)\n',
            encoding="utf-8",
        )
        (self.sample_dir / "bank_statement.csv").write_text(
            "Reference ID,Settlement Date,Payee,Amount\n"
            "INV-1001,2026-10-02,Acme Supplies LLC,1250.00\n"
            "INV-1002,2026-10-04,CloudHost Inc,450.00\n"
            "INV-1003,2026-10-06,Beacon Logistics,2100.00\n"
            "INV-1004,2026-10-10,Apex Consulting,1800.00\n"
            "INV-1005,2026-10-11,Delta Security,1450.00\n"
            "INV-1006,2026-10-13,Nova Marketing,1100.00\n"
            "INV-1008,2026-10-16,Vertex Hardware,85000.00\n"
            "INV-9999,2026-10-22,Unrecorded Wire,4200.00\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp_dir.cleanup()

    def test_collect_and_parse_and_clean(self) -> None:
        collected = collect_evidence(str(self.sample_dir))
        self.assertGreaterEqual(collected["total_files"], 2)

        parsed = parse_tabular_file(str(self.sample_dir / "general_ledger.csv"))
        self.assertEqual(parsed["row_count"], 12)

        cleaned = clean_dataset(parsed["records"])
        qr = cleaned["quality_report"]
        self.assertEqual(qr["exact_duplicates_removed"], 1)
        self.assertEqual(qr["rows_out"], 11)

        # Verify currency and negative parentheses parsing
        amounts = [r["amount"] for r in cleaned["cleaned_records"]]
        self.assertIn(1250.0, amounts)
        self.assertIn(-320.0, amounts)

    def test_analysis_and_reconciliation(self) -> None:
        gl = clean_dataset(parse_tabular_file(str(self.sample_dir / "general_ledger.csv"))["records"])["cleaned_records"]
        bank = clean_dataset(parse_tabular_file(str(self.sample_dir / "bank_statement.csv"))["records"])["cleaned_records"]

        prof = profile_dataset(gl)
        self.assertEqual(prof["row_count"], 11)

        dups = detect_duplicates(gl, ["invoice_id"])
        self.assertEqual(dups["duplicate_group_count"], 1)

        anom = detect_anomalies(gl, amount_field="amount", date_field="posting_date")
        self.assertGreaterEqual(len(anom["outliers"]), 1)
        self.assertGreaterEqual(len(anom["weekend_postings"]), 1)
        self.assertGreaterEqual(len(anom["negative_amounts"]), 1)

        rec = reconcile_datasets(gl, bank, left_key="invoice_id", right_key="reference_id")
        self.assertGreaterEqual(rec["variance_count"], 1)
        self.assertGreaterEqual(rec["unmatched_right_count"], 1)

        mp = multi_pass_reconcile(gl, bank)
        self.assertGreaterEqual(mp["summary"]["matched_by_reference"], 5)

        reg = AuditToolRegistry(workspace_dir=self.sample_dir, output_dir=Path(tempfile.mkdtemp(prefix="genesis-test-")))
        reg_res = reg.execute(
            "multi_pass_reconcile",
            {
                "left_dataset": "general_ledger.csv",
                "right_dataset": "bank_statement.csv",
                "left_key": "invoice_id",
                "right_key": "reference_id",
            },
        )
        self.assertTrue(reg_res["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            xl = generate_excel_workpaper(
                title="Test Reconciliation",
                reconciliation_result=mp,
                datasets={"gl": gl, "bank": bank},
                output_dir=tmp,
            )
            self.assertTrue(Path(xl["excel_report"]).exists())
            self.assertIn("Reconciliation", xl["sheets"])
            self.assertIn("Summary", xl["sheets"])

            pdf = generate_pdf_report("Test Audit PDF", ["Line 1: Matched 5 items", "Line 2: 1 variance"], output_dir=tmp)
            self.assertTrue(Path(pdf["pdf_report"]).exists())

        sample = audit_sample(gl, method="monetary_unit", sample_size=3)
        self.assertEqual(sample["sample_size"], 3)

    def test_multi_signal_reconciliation_queries_are_review_only(self) -> None:
        left = [{"Reference": "JV-101", "Date": "2026-01-10", "Amount": 124.50,
                 "Narration": "NEFT payment to Apex Logistics invoice INV-77881"}]
        right = [{"Reference": "BNK-204", "Date": "2026-01-10", "Amount": 149.50,
                  "Narration": "NEFT payment to Apex Logistics invoice INV-77882"}]
        result = multi_pass_reconcile(left, right)
        self.assertEqual(result["summary"]["unmatched_left"], 1)
        self.assertEqual(result["summary"]["unmatched_right"], 1)
        self.assertEqual(len(result["verification_candidates"]), 1)
        candidate = result["verification_candidates"][0]
        self.assertEqual(candidate["status"], "REVIEW_REQUIRED")
        self.assertIn("date + narration", candidate["matching_combinations"])
        with tempfile.TemporaryDirectory() as tmp:
            report = generate_excel_workpaper("Review Queries", result, output_dir=tmp)
            import openpyxl
            wb = openpyxl.load_workbook(report["excel_report"], data_only=False)
            self.assertIn("Queries", wb.sheetnames)
            self.assertEqual(wb["Queries"]["C2"].value, "REVIEW_REQUIRED")

        amounts_only = multi_pass_reconcile(
            [{"Reference":"A-1", "Date":"2026-02-01", "Amount":55.00, "Narration":"Rent"}],
            [{"Reference":"B-2", "Date":"2026-02-04", "Amount":55.00, "Narration":"Refund"}],
        )
        self.assertEqual(amounts_only["summary"]["unmatched_left"], 1)
        self.assertEqual(amounts_only["summary"]["unmatched_right"], 1)
        self.assertEqual(amounts_only["verification_candidates"][0]["criteria"], ["amount"])

    def test_pdf_and_unstructured_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "invoice.pdf"
            _build_minimal_pdf(pdf_path, "Invoice: INV-1004 Date: 2026-10-08 Total: $1,800.00")
            res = read_pdf(str(pdf_path))
            self.assertIn("INV-1004", res["full_text"])
            self.assertIn("1004", res["extracted_fields"]["invoice_or_ref_numbers"])

        kv = parse_unstructured_text("Vendor: Apex Consulting\nAmount: $1,800.00", "key_value")
        self.assertEqual(kv["extracted"]["vendor"], "Apex Consulting")

    @pytest.mark.needs("ocr")
    def test_scanned_pdf_ocr_fallback_is_used_when_text_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "scanned.pdf"
            _build_minimal_pdf(pdf_path, "")
            with patch("audit_agent.tools.pdf_reader._extract_with_ocr", return_value={
                "engine": "tesseract_ocr", "total_pages": 1,
                "pages": [{"page": 1, "text": "Date Amount Narration"}],
                "tables": [], "full_text": "Date Amount Narration",
            }) as ocr:
                result = read_pdf(str(pdf_path))
            self.assertEqual(result["engine"], "tesseract_ocr")
            self.assertEqual(result["full_text"], "Date Amount Narration")
            ocr.assert_called_once()

    def test_pdf_table_rows_can_enter_reconciliation_parser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "statement.pdf"
            path.write_bytes(b"%PDF-test")
            with patch("audit_agent.tools.parser.read_pdf", return_value={
                "engine":"pdfplumber", "full_text":"", "tables":[
                    {"page":2,"table_index":0,"rows":[
                        ["Value Date", "Bank Ref", "Narration", "Debit", "Credit"],
                        ["2026-11-01", "UTR-10001", "Vendor transfer", "100.00", ""],
                    ]},
                    {"page":3,"table_index":0,"rows":[
                        ["Value Date", "Bank Ref", "Narration", "Debit", "Credit"],
                        ["2026-11-02", "UTR-10002", "Utility transfer", "", "200.00"],
                    ]},
                ],
            }):
                parsed=parse_tabular_file(str(path))
            self.assertEqual(parsed["row_count"],2)
            self.assertEqual(parsed["records"][0]["Bank Ref"],"UTR-10001")
            self.assertEqual(parsed["records"][0]["source_page"],2)
            self.assertEqual(parsed["records"][1]["source_page"],3)

    def test_layout_pdf_text_parses_transaction_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "layout_statement.pdf"
            path.write_bytes(b"%PDF-test")
            text = (
                "Value Date    Bank Ref    Narration    Debit (INR)    Credit (INR)\n"
                "2026-11-01    UTR-10001    Vendor transfer    100.00\n"
                "2026-11-02    UTR-10002    Customer refund                  200.00\n"
            )
            with patch("audit_agent.tools.parser.read_pdf", return_value={
                "engine":"pdftotext", "full_text":text,
                "pages":[{"page":1,"text":text}], "tables":[],
            }):
                parsed=parse_tabular_file(str(path))
            self.assertEqual(parsed["row_count"],2)
            self.assertEqual(parsed["records"][0]["Bank Ref"],"UTR-10001")
            self.assertEqual(parsed["records"][1]["Credit (INR)"],"200.00")

    def test_ocr_word_positions_keep_statement_columns_aligned(self) -> None:
        def word(text: str, x: int, width: int) -> dict[str, Any]:
            return {"text":text,"x0":x,"x1":x+width,"confidence":95}
        pages=[{"page":1,"ocr_lines":[
            {"line":1,"words":[word("Date",10,40),word("Narration",300,80),word("Amount",600,60),word("Reference",800,90)]},
            {"line":2,"words":[word("2026-11-01",10,100),word("Vendor",300,55),word("payment",360,65),word("1250.00",600,65),word("UTR10001",800,85)]},
        ]}]
        rows=_parse_ocr_transaction_lines(pages)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["Amount"],"1250.00")
        self.assertEqual(rows[0]["Narration"],"Vendor payment")
        self.assertEqual(rows[0]["Reference"],"UTR10001")

    def test_ollama_json_fallback_parser(self) -> None:
        resp = {
            "message": {
                "content": 'Let me check.\n```json\n{"name": "collect_evidence", "arguments": {"directory": "./sample_audit_data"}}\n```'
            }
        }
        calls = extract_tool_calls(resp)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "collect_evidence")

    def test_automated_audit_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = run_automated_audit(str(self.sample_dir), output_dir=tmp)
            self.assertGreaterEqual(res["findings_count"], 2)
            self.assertTrue(Path(res["report"]["markdown_report"]).exists())
            self.assertTrue(Path(res["report"]["json_workpaper"]).exists())

    def test_harness2_clarity_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = Harness2ClarityEngine(Path(tmp) / "EXPERIENCE.md")
            brief = engine.clarify_prompt(
                "Reconcile sample_bank_book.xlsx and sample_bank_statement.xlsx and export Excel",
                workspace_dir=self.sample_dir,
                available_files=["sample_bank_book.xlsx", "sample_bank_statement.xlsx"],
            )
            self.assertIn("multi_pass_reconcile", brief["recommended_tools"])
            self.assertIn("generate_excel_workpaper", brief["recommended_tools"])
            self.assertEqual(len(brief["target_files"]), 2)

    def test_sessions_rag_and_custom_reconcile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ChatSessionStore(Path(tmp) / "conv")
            s = store.create_session("Test Chat")
            s["ui_events"].append({"type": "user", "prompt": "hi"})
            store.save_session(s)
            self.assertEqual(len(store.list_sessions()), 1)
            self.assertEqual(store.load_session(s["id"])["title"], "Test Chat")

            rag = LocalAuditRAG(Path(tmp) / "kb")
            hits = rag.retrieve("3-way match PO invoice goods receipt")
            self.assertGreaterEqual(len(hits), 1)

            reg = AuditToolRegistry(workspace_dir=self.sample_dir, output_dir=Path(tmp) / "out")
            res = reg.execute(
                "custom_reconcile",
                {
                    "left_dataset": "general_ledger.csv",
                    "right_dataset": "bank_statement.csv",
                    "rules": [{"name": "Invoice Ref", "left_keys": ["invoice_id"], "right_keys": ["reference_id"]}],
                },
            )
            self.assertTrue(res["ok"])
            self.assertIn("excel_workpaper", res["data"])

            py_res = reg.execute("run_python_analysis", {"code": "result = len(datasets)"})
            self.assertTrue(py_res["ok"])
            self.assertGreaterEqual(py_res["data"]["result"], 2)

    def test_phase1_knowledge_lifecycle_and_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "knowledge.sqlite3"
            store = KnowledgeStore(db_path)
            pending = store.create(title="Bank amount mapping", content="Map the posting amount to the bank debit field.",
                                   category="column_mapping", provenance={"source": "user_correction"})
            self.assertEqual(pending["status"], "PENDING")
            self.assertEqual(len(KnowledgeStore(db_path).list(status="PENDING")), 1)  # survives reopen
            self.assertEqual(store.list(query="posting debit", status="PENDING")[0]["id"], pending["id"])
            self.assertEqual(store.list(status="APPROVED"), [])

            approved = store.update(pending["id"], {"status": "APPROVED"}, "reviewed")
            self.assertEqual(approved["version"], 2)
            self.assertEqual(len(store.versions(pending["id"])), 2)
            duplicate = store.create(title="Bank amount mapping", content="Map the posting amount to the bank debit field.",
                                     category="column_mapping")
            self.assertEqual(duplicate["duplicate_of"], pending["id"])

            client_only = store.create(title="Engagement mapping", content="Client-specific ledger code is 9876.",
                                       scope="ENGAGEMENT", engagement_id="client-a")
            self.assertEqual(store.list(query="ledger code", engagement_id="client-b"), [])
            self.assertEqual(store.list(query="ledger code", engagement_id="client-a")[0]["id"], client_only["id"])
            store.update(approved["id"], {"status": "REJECTED"})
            self.assertEqual(store.list(query="posting debit", status="APPROVED"), [])
            self.assertEqual(store.list(query="posting debit", status="REJECTED")[0]["status"], "REJECTED")

            kb = Path(tmp) / "kb"
            rag = LocalAuditRAG(kb, db_path)
            store.update(pending["id"], {"status": "APPROVED"})
            hits = rag.retrieve("posting debit", top_k=5)
            self.assertIn(pending["id"], [h.get("record_id") for h in hits])
            store.update(pending["id"], {"status": "DEPRECATED"})
            self.assertNotIn(pending["id"], [h.get("record_id") for h in rag.retrieve("posting debit", top_k=5)])

    def test_web_server_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = WebAppState(workspace_dir=str(self.sample_dir), output_dir=tmp)
            state.platform = None  # Exercise the explicitly standalone local-workspace mode.
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"GenesisAI", resp.read())
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/evidence", timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    self.assertGreaterEqual(data["total_files"], 2)
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/knowledge", data=json.dumps({
                        "title":"Approved procedure", "content":"Match bank debit references",
                        "category":"reconciliation", "provenance":{"source":"test"},
                    }).encode(), headers={"Content-Type":"application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    created = json.loads(resp.read().decode())["record"]
                self.assertEqual(created["status"], "PENDING")
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/knowledge/{created['id']}",
                    data=json.dumps({"action":"approve"}).encode(),
                    headers={"Content-Type":"application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(json.loads(resp.read().decode())["record"]["status"], "APPROVED")
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/knowledge?q=bank+debit", timeout=5) as resp:
                    self.assertEqual(json.loads(resp.read().decode())["records"][0]["id"], created["id"])
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
