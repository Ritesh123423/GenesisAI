from __future__ import annotations

import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from audit_agent.tools.document_intelligence import read_document_intelligence
from audit_agent.tools.document_intelligence import _normalise_amount


class TestDocumentIntelligencePipeline(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="genesis-doc-intel-")
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_xlsx_reads_every_usable_sheet_multirow_headers_and_locations(self):
        path = self.root / "API bank book.xlsx"
        workbook = Workbook()
        ledger = workbook.active
        ledger.title = "Ledger"
        ledger.append(["Transaction", "Transaction", "Party"])
        ledger.append(["Date", "Amount", "Vendor"])
        ledger.append(["04/05/2026", "₹1,200.50", "Vendor A"])
        ledger.append(["Date", "Amount", "Vendor"])
        ledger.append(["2026-04-06", "-12.50", "Vendor B"])
        bank = workbook.create_sheet("Bank Statement")
        bank.append(["Value Date", "Withdrawal", "Deposit", "Balance"])
        bank.append(["2026-04-10", "(50.00)", "0", "950.00"])
        workbook.save(path)

        result = read_document_intelligence(path, evidence_id="ev-1", version=2)
        self.assertEqual(result.metadata.evidence_id, "ev-1")
        self.assertEqual(result.metadata.document_type, "bank_book")
        self.assertEqual([table.name for table in result.tables], ["Ledger", "Bank Statement"])
        self.assertEqual(result.tables[0].header_rows, [1, 2])
        data = result.tables[0].rows[0]
        self.assertEqual(data.source_location.row, 3)
        amount = next(candidate for candidate in data.cells[1].field_candidates)
        self.assertEqual(str(amount.normalized_value), "1200.50")
        self.assertEqual(amount.raw_value, "₹1,200.50")
        self.assertEqual(data.cells[1].source_location.cell, "B3")
        date_candidate = data.cells[0].field_candidates[0]
        self.assertTrue(date_candidate.review_required)
        self.assertIn("ambiguous", date_candidate.review_reason)
        self.assertEqual(result.tables[0].repeated_header_rows, [4])
        second_amount = result.tables[0].rows[1].cells[1].field_candidates[0]
        self.assertEqual(str(second_amount.normalized_value), "-12.50")

    def test_xlsb_adapter_is_explicit_about_formula_metadata_limits(self):
        path = self.root / "binary.xlsb"
        path.write_bytes(b"fixture")
        class Cell:
            def __init__(self, value):
                self.v = value

        class Sheet:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def rows(self):
                return iter([[Cell("Date"), Cell("Amount")],
                             [Cell("2026-04-01"), Cell(100)]])

        class WorkbookContext:
            sheets = ["Ledger"]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def get_sheet(self, name):
                return Sheet()

        with patch("pyxlsb.open_workbook", return_value=WorkbookContext()):
            result = read_document_intelligence(path)
        self.assertEqual(result.tables[0].name, "Ledger")
        self.assertTrue(any(w.code == "formula_metadata_unavailable" for w in result.warnings))

    def test_legacy_xls_uses_existing_xlrd_adapter_and_reports_formula_limits(self):
        from audit_agent.tools.parser import _LegacyXlsSheetView, _LegacyXlsWorkbookView
        path = self.root / "legacy.xls"
        path.write_bytes(b"fixture")
        book = _LegacyXlsWorkbookView([_LegacyXlsSheetView("Cash Book", [
            ("Transaction Date", "Debit", "Credit"), ("2026-04-01", 10, 0),
        ])])
        with patch("audit_agent.tools.parser._load_xls_workbook", return_value=book):
            result = read_document_intelligence(path)
        self.assertEqual(result.tables[0].name, "Cash Book")
        self.assertEqual(result.tables[0].rows[0].source_location.row, 2)
        self.assertTrue(any(w.code == "formula_metadata_unavailable" for w in result.warnings))

    def test_formula_without_cache_is_explicitly_unavailable(self):
        path = self.root / "formula.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Date", "Amount"])
        sheet.append(["2026-04-01", "=SUM(5,5)"])
        workbook.save(path)
        result = read_document_intelligence(path)
        cell = result.tables[0].rows[0].cells[1]
        self.assertEqual(cell.formula, "=SUM(5,5)")
        self.assertFalse(cell.formula_cache_available)
        self.assertIsNone(cell.cached_value)
        self.assertTrue(any(warning.code == "formula_cache_unavailable" for warning in result.warnings))
        self.assertTrue(any("did not calculate" in warning.message for warning in result.warnings))

    def test_cached_formula_result_is_preserved_without_claiming_calculation(self):
        class Cell:
            def __init__(self, value, coordinate):
                self.value = value
                self.coordinate = coordinate
                self.number_format = "0.00"

        class Sheet:
            title = "Ledger"
            max_row = 2
            max_column = 2

            def __init__(self, formula):
                self.formula = formula

            def iter_rows(self, **kwargs):
                return iter([(Cell("Date", "A1"), Cell("Amount", "B1")),
                             (Cell("2026-04-01", "A2"), Cell(self.formula, "B2"))])

            def cell(self, row, column):
                return Cell(self.formula if (row, column) == (2, 2) else None,
                            f"{chr(64 + column)}{row}")

        class Book:
            sheetnames = ["Ledger"]
            worksheets = [Sheet(None)]

            def __init__(self, formula):
                self.worksheets = [Sheet(formula)]

            def __getitem__(self, name):
                return self.worksheets[0]

            def close(self):
                pass

        path = self.root / "cached.xlsx"
        valid_book = Workbook()
        valid_book.active.append(["Date", "Amount"])
        valid_book.save(path)
        with patch("openpyxl.load_workbook", side_effect=[Book("=SUM(5,5)"), Book(10)]):
            result = read_document_intelligence(path)
        cell = result.tables[0].rows[0].cells[1]
        self.assertEqual(cell.formula, "=SUM(5,5)")
        self.assertEqual(cell.cached_value, 10)
        self.assertEqual(cell.normalized_value, 10)
        self.assertTrue(cell.formula_cache_available)
        self.assertEqual(cell.number_format, "0.00")

    def test_docx_heading_table_and_financial_values_are_preserved(self):
        path = self.root / "agreement.docx"
        document_xml = '''<?xml version="1.0" encoding="UTF-8"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
          <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Service Agreement</w:t></w:r></w:p>
          <w:p><w:r><w:t>Monthly consideration INR 12500.00 payable to the service provider.</w:t></w:r></w:p>
          <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Invoice Date</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Amount</w:t></w:r></w:p></w:tc></w:tr>
          <w:tr><w:tc><w:p><w:r><w:t>02-Apr-2026</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>12500.00</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
          <w:sectPr/></w:body></w:document>'''
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", document_xml)
        result = read_document_intelligence(path)
        self.assertTrue(result.sections[0].kind == "heading")
        self.assertEqual(len(result.tables), 1)
        self.assertEqual(result.tables[0].rows[0].cells[1].raw_value, "12500.00")
        self.assertEqual(result.tables[0].rows[0].cells[1].source_location.table, 1)
        self.assertEqual(result.metadata.document_type, "service_agreement")
        self.assertEqual(result.metadata.potential_audit_relevance,
                         "supporting_contract_not_transaction_evidence")
        prose_amounts = [candidate for candidate in result.field_candidates
                         if candidate.source_location.kind == "text_line"]
        self.assertTrue(any(str(candidate.normalized_value) == "12500.00" and candidate.review_required
                            for candidate in prose_amounts))

    def test_pdf_pages_and_table_locations_are_kept(self):
        path = self.root / "statement.pdf"
        path.write_bytes(b"fixture")
        reader_result = {
            "engine": "pdfplumber", "full_text": "Bank Statement\nStatement Period: 01-Apr-2026 to 30-Apr-2026", "document_type": "bank_statement",
            "pages": [{"page": 1, "text": "Bank Statement page 1"}, {"page": 2, "text": "Bank Statement page 2"}],
            "tables": [{"page": 2, "table_index": 0, "bbox": {"x0": 10, "top": 20, "x1": 300, "bottom": 200},
                        "rows": [["Transaction Date", "Amount"], ["2026-04-01", "100.00"]]}],
        }
        with patch("audit_agent.tools.pdf_reader.read_document", return_value=reader_result):
            result = read_document_intelligence(path)
        self.assertEqual([section.source_location.page for section in result.sections], [1, 2])
        self.assertEqual(result.tables[0].rows[0].cells[1].source_location.page, 2)
        self.assertEqual(result.tables[0].rows[0].cells[1].source_location.table, 1)
        self.assertEqual(result.tables[0].source_location.coordinates["x0"], 10)
        period = next(candidate for candidate in result.field_candidates if candidate.field_name == "period_covered")
        self.assertIn("01-Apr-2026", period.raw_value)
        self.assertIsNone(period.normalized_value)

    @unittest.skipUnless(shutil.which("tesseract") and
                         (shutil.which("pdftoppm") or shutil.which("pdftocairo")),
                         "local Tesseract and Poppler are required for the scanned PDF fixture")
    def test_scanned_multipage_pdf_runs_through_the_intelligence_adapter(self):
        from PIL import Image, ImageDraw, ImageFont
        page_images = []
        for text in ("SERVICE AGREEMENT", "Monthly fee INR 12500.00"):
            image = Image.new("RGB", (1100, 600), "white")
            draw = ImageDraw.Draw(image)
            try:
                font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 44)
            except OSError:
                font = ImageFont.load_default()
            draw.text((60, 100), text, fill="black", font=font)
            page_images.append(image)
        path = self.root / "scanned-agreement.pdf"
        page_images[0].save(str(path), "PDF", resolution=180,
                            save_all=True, append_images=page_images[1:])
        result = read_document_intelligence(path)
        self.assertIn(result.metadata.extraction_method, {"tesseract_ocr", "pdfplumber", "pypdf", "pdftotext", "pure_python_fallback"})
        self.assertTrue(result.sections)
        page_numbers = {section.source_location.page for section in result.sections if section.source_location.kind == "page"}
        self.assertEqual(page_numbers, {1, 2})
        self.assertTrue(any(w.code in {"ocr_extraction", "ocr_unavailable", "table_structure_not_found"}
                            for w in result.warnings))

    def test_image_ocr_is_flagged_as_text_not_reliable_table_structure(self):
        path = self.root / "scan.png"
        path.write_bytes(b"fixture")
        with patch("audit_agent.tools.pdf_reader.read_document", return_value={
            "engine": "tesseract_ocr", "full_text": "Invoice Amount 100.00", "pages": [{"page": 1,
                "text": "Invoice Amount 100.00", "ocr_lines": [{"line": 1, "top": 20,
                    "text": "Invoice Amount 100.00", "words": [
                        {"text": "Invoice", "x0": 10, "x1": 60, "y0": 20, "y1": 30, "confidence": 65},
                        {"text": "Amount", "x0": 65, "x1": 110, "y0": 20, "y1": 30, "confidence": 65},
                    ]}]}],
        }):
            result = read_document_intelligence(path)
        self.assertTrue(any(w.code == "ocr_text_only" for w in result.warnings))
        self.assertTrue(any(w.code == "ocr_extraction" for w in result.warnings))
        self.assertTrue(any(w.code == "low_ocr_confidence" for w in result.warnings))
        ocr_line = next(section for section in result.sections if section.kind == "ocr_line")
        self.assertEqual(ocr_line.source_location.coordinates["x0"], 10)
        self.assertFalse(result.tables)

    def test_csv_ambiguous_delimiter_and_malformed_rows_are_flagged(self):
        path = self.root / "ambiguous.csv"
        path.write_text("Date,Amount,Reference\n2026-04-01,10,REF-1\n2026-04-02,11\n", encoding="utf-8")
        result = read_document_intelligence(path)
        self.assertTrue(any(w.code == "row_width_mismatch" for w in result.warnings))
        self.assertEqual(result.tables[0].rows[-1].cells[-1].raw_value, None)
        self.assertEqual(str(result.tables[0].rows[0].cells[1].field_candidates[0].normalized_value), "10")
        self.assertTrue(any(v.code == "row_column_consistency" for v in result.validations))

        ambiguous = self.root / "unknown-delimiter.csv"
        ambiguous.write_text("just one column\nvalue\n", encoding="utf-8")
        uncertain = read_document_intelligence(ambiguous)
        self.assertTrue(any(w.code == "header_ambiguous" for w in uncertain.warnings))
        self.assertEqual(uncertain.metadata.extraction_status, "REVIEW_REQUIRED")

    def test_json_records_retain_headers_and_reject_malformed_input(self):
        good = self.root / "rows.jsonl"
        good.write_text('{"date":"2026-04-01","debit":"(1,200.00)"}\n', encoding="utf-8")
        result = read_document_intelligence(good)
        self.assertEqual(result.tables[0].headers, ["date", "debit"])
        debit = result.tables[0].rows[0].cells[1].field_candidates[0]
        self.assertEqual(str(debit.normalized_value), "-1200.00")
        bad = self.root / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        failed = read_document_intelligence(bad)
        self.assertEqual(failed.metadata.extraction_status, "FAILED")
        self.assertTrue(any(w.code == "extraction_failed" for w in failed.warnings))

    def test_unsupported_format_is_not_claimed_as_supported(self):
        path = self.root / "input.key"
        path.write_bytes(b"not parsed")
        result = read_document_intelligence(path)
        self.assertEqual(result.metadata.extraction_status, "UNSUPPORTED")
        self.assertTrue(any(w.code == "unsupported_format" for w in result.warnings))

    def test_oversized_document_fails_before_parsing(self):
        from audit_agent.tools.document_intelligence import MAX_DOCUMENT_BYTES
        path = self.root / "oversized.csv"
        with path.open("wb") as handle:
            handle.truncate(MAX_DOCUMENT_BYTES + 1)
        result = read_document_intelligence(path)
        self.assertEqual(result.metadata.extraction_status, "FAILED")
        self.assertTrue(any(w.code == "document_size_limit" for w in result.warnings))

    def test_running_balance_arithmetic_is_validated_without_audit_conclusion(self):
        path = self.root / "bank_statement.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Transaction Date", "Debit", "Credit", "Running Balance"])
        sheet.append(["2026-04-01", 0, 100, 100])
        sheet.append(["2026-04-02", 20, 0, 80])
        workbook.save(path)
        result = read_document_intelligence(path)
        check = next(value for value in result.validations if value.code == "running_balance_arithmetic")
        self.assertEqual(check.status, "passed")
        self.assertIn("arithmetic only", check.message)

    def test_amount_locale_sign_and_ambiguity_are_explicit(self):
        self.assertEqual(str(_normalise_amount("₹1,234.56")[0]), "1234.56")
        self.assertEqual(str(_normalise_amount("1.234,56 EUR")[0]), "1234.56")
        self.assertEqual(str(_normalise_amount("12,34,567.89")[0]), "1234567.89")
        self.assertEqual(str(_normalise_amount("(50.00)")[0]), "-50.00")
        self.assertEqual(str(_normalise_amount("50 DR")[0]), "-50")
        self.assertIsNone(_normalise_amount("1,20")[0])
        self.assertIsNone(_normalise_amount("NaN")[0])

    def test_result_is_json_serializable_and_contains_versioned_metadata(self):
        path = self.root / "rows.csv"
        path.write_text("Date,Amount\n2026-04-01,10.25\n", encoding="utf-8")
        result = read_document_intelligence(path, evidence_id="e-1", file_hash="abc", version=3)
        payload = json.loads(json.dumps(result.to_dict()))
        self.assertEqual(payload["metadata"]["contract_version"], "1.0")
        self.assertEqual(payload["metadata"]["sha256"], "abc")
        self.assertEqual(payload["metadata"]["version"], 3)
        self.assertEqual(payload["tables"][0]["rows"][0]["cells"][1]["normalized_value"], "10.25")


if __name__ == "__main__":
    unittest.main()
