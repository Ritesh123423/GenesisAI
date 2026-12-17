"""Document identification and PDF read-confidence tests.

Covers the deterministic classifier, the confidence calibration, and -- when
the local OCR stack is present -- the full scanned-PDF path end to end on
image-only PDFs built here so there is a known expected answer.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from audit_agent.tools.document_classifier import (
    DOCUMENT_TYPES,
    classify_document,
    describe_for_model,
)
from audit_agent.tools.pdf_reader import (
    _extraction_confidence,
    _text_quality,
    read_pdf,
)

try:
    from PIL import Image, ImageDraw, ImageFont  # noqa: F401
    HAVE_PIL = True
except Exception:
    HAVE_PIL = False

OCR_AVAILABLE = bool(shutil.which("tesseract") and
                     (shutil.which("pdftoppm") or shutil.which("pdftocairo")))


# Representative text for each type, close to what a real document carries.
SAMPLES = {
    "bank_statement": "STATEMENT OF ACCOUNT Account Number 0011 IFSC HDFC0001234 "
                      "Statement Period 01-Apr-2026 Opening Balance 10000 Value Date "
                      "Narration Withdrawal Amt Deposit Amt NEFT UPI IMPS Closing Balance "
                      "Available Balance",
    "rent_agreement": "THIS RENT AGREEMENT is made between the lessor landlord and the "
                      "lessee tenant. Monthly rent for the demised premises with a security "
                      "deposit and a lock-in period. The tenant shall vacate the premises. "
                      "In witness whereof the parties executed this agreement.",
    "loan_agreement": "LOAN AGREEMENT between the lender and the borrower. Principal amount "
                      "at a rate of interest repayable in EMI over a tenure. Hypothecation "
                      "of collateral, prepayment and foreclosure. Guarantor consents.",
    "invoice": "TAX INVOICE Invoice Number INV-1 Invoice Date Bill To Ship To HSN Code "
               "Place of Supply Taxable Value CGST SGST Grand Total Amount in words PO Number",
    "payslip": "SALARY SLIP Employee Code Basic Pay House Rent Allowance HRA Gross Earnings "
               "Provident Fund Professional Tax Net Pay UAN Pay Period deductions",
    "nda": "NON-DISCLOSURE AGREEMENT between the disclosing party and the receiving party. "
           "Confidential information and trade secrets for the permitted purpose. Return or destroy.",
    "financial_statement": "BALANCE SHEET and statement of profit and loss. Non-current assets "
                           "current liabilities shareholders funds retained earnings reserves and "
                           "surplus accumulated depreciation cash flow from operating.",
    "gst_tax_document": "GSTIN CGST SGST IGST input tax credit TDS TAN assessment year form 16 "
                        "form 26as challan identification number PAN of the deductee.",
}


class TestClassifier(unittest.TestCase):
    def test_every_sample_is_identified_correctly(self):
        for expected, text in SAMPLES.items():
            with self.subTest(document=expected):
                result = classify_document(text)
                self.assertEqual(result["document_type"], expected,
                                 f"{expected} misread as {result['document_type']}")
                self.assertGreaterEqual(result["confidence"], 0.55,
                                        f"{expected} confidence too low: {result['confidence']}")

    def test_matched_terms_are_reported_for_explainability(self):
        result = classify_document(SAMPLES["bank_statement"])
        self.assertTrue(result["matched_terms"], "no evidence returned for a clear document")
        self.assertTrue(any("balance" in t or "ifsc" in t or "statement" in t
                            for t in result["matched_terms"]))

    def test_garbage_is_not_classified(self):
        result = classify_document("x9f ## @@ 1 2 3 zzqq")
        self.assertEqual(result["document_type"], "unknown")
        self.assertLess(result["confidence"], 0.3)

    def test_empty_text_is_unknown_not_an_error(self):
        result = classify_document("")
        self.assertEqual(result["document_type"], "unknown")
        self.assertEqual(result["confidence"], 0.0)

    def test_unknown_contract_falls_back_to_generic_agreement(self):
        text = ("THIS AGREEMENT is made whereas the parties now therefore agree. "
                "In witness whereof executed on this day. Governing law and jurisdiction. "
                "Arbitration. Both the parties covenants hereinafter referred to as.")
        result = classify_document(text)
        self.assertEqual(result["category"], "legal_agreement")
        self.assertIn(result["document_type"], {"other_agreement"} | set(DOCUMENT_TYPES))

    def test_confidence_is_higher_for_clearer_documents(self):
        strong = classify_document(SAMPLES["loan_agreement"])
        weak = classify_document("There is a loan and some interest mentioned here somewhere.")
        self.assertGreater(strong["confidence"], weak["confidence"])

    def test_candidates_are_ranked_by_evidence(self):
        result = classify_document(SAMPLES["invoice"])
        scores = [c["score"] for c in result["candidates"]]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_describe_for_model_is_grounded(self):
        brief = describe_for_model(SAMPLES["rent_agreement"])
        self.assertIn("Rent", brief)
        self.assertIn("%", brief)


class TestConfidenceScoring(unittest.TestCase):
    def test_clean_text_scores_well(self):
        q = _text_quality("This is a perfectly ordinary paragraph of English prose "
                          "describing an agreement between two parties in clear terms.")
        self.assertGreater(q["score"], 0.7)

    def test_noise_scores_poorly(self):
        q = _text_quality("@#$ 9f3 }{ || ~~ 00 11 %%% ^^ &&")
        self.assertLess(q["score"], 0.5)

    def test_empty_text_is_zero(self):
        self.assertEqual(_text_quality("")["score"], 0.0)

    def test_pure_python_engine_is_capped_below_native(self):
        clean = ("A clean sentence of ordinary words that any engine would read "
                 "the same way without any trouble at all here.")
        native = _extraction_confidence({"engine": "pdftotext", "full_text": clean})
        fallback = _extraction_confidence({"engine": "pure_python_fallback", "full_text": clean})
        self.assertGreater(native["score"], fallback["score"])

    def test_ocr_confidence_uses_word_confidence(self):
        result = {
            "engine": "tesseract_ocr",
            "full_text": "RENT AGREEMENT between lessor and lessee",
            "pages": [{"page": 1, "ocr_lines": [
                {"line": 1, "words": [
                    {"text": "RENT", "confidence": 96},
                    {"text": "AGREEMENT", "confidence": 94},
                    {"text": "lessor", "confidence": 90},
                ]},
            ]}],
        }
        conf = _extraction_confidence(result)
        self.assertEqual(conf["method"], "ocr_word_confidence")
        self.assertGreater(conf["score"], 0.8)
        self.assertIsNotNone(conf["ocr_mean_word_confidence"])


@unittest.skipUnless(HAVE_PIL, "Pillow is required to build the scanned test PDFs")
class TestScannedPdfPipeline(unittest.TestCase):
    """End to end on image-only PDFs: OCR, confidence, and identification."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="genesis-pdf-"))
        cls.rent = cls._scan("rent.pdf", [
            "RENT AGREEMENT",
            "This Rent Agreement is made between Mr A the LESSOR (landlord)",
            "and Mr B the LESSEE (tenant). The monthly rent for the demised",
            "premises is Rs 25000 with a security deposit of Rs 75000 and a",
            "lock-in period of 11 months. In witness whereof the parties have",
            "executed this agreement.",
        ])
        cls.bank = cls._scan("bank.pdf", [
            "STATEMENT OF ACCOUNT",
            "Account Number 0011223344   IFSC HDFC0001234",
            "Statement Period 01-Apr-2026 to 30-Apr-2026",
            "Opening Balance 10000.00",
            "Value Date Narration Withdrawal Amt Deposit Amt",
            "NEFT UPI IMPS transactions",
            "Closing Balance 33800.00   Available Balance 33800.00",
        ])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _scan(cls, name, lines):
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGB", (1240, 1600), "white")
        d = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 30)
        except Exception:
            try:
                font = ImageFont.truetype("DejaVuSans.ttf", 30)
            except Exception:
                font = ImageFont.load_default()
        y = 70
        for ln in lines:
            d.text((80, y), ln, fill="black", font=font)
            y += 52
        path = cls.tmp / name
        img.save(str(path), "PDF", resolution=200.0)
        return path

    def test_read_pdf_returns_the_new_fields(self):
        r = read_pdf(str(self.rent))
        for key in ("document_type", "document_label", "document_type_confidence",
                    "extraction_confidence", "overall_confidence", "classification"):
            self.assertIn(key, r)

    @unittest.skipUnless(OCR_AVAILABLE, "tesseract + poppler required for OCR")
    def test_scanned_rent_agreement_is_ocrd_and_identified(self):
        r = read_pdf(str(self.rent))
        self.assertEqual(r["engine"], "tesseract_ocr")
        self.assertEqual(r["document_type"], "rent_agreement")
        self.assertGreater(r["document_type_confidence"], 0.6)
        self.assertGreater(r["extraction_confidence"]["score"], 0.5)
        # The reading-order fix must keep the title first.
        self.assertTrue(r["full_text"].lstrip().upper().startswith("RENT AGREEMENT"))

    @unittest.skipUnless(OCR_AVAILABLE, "tesseract + poppler required for OCR")
    def test_scanned_bank_statement_is_identified(self):
        r = read_pdf(str(self.bank))
        self.assertEqual(r["document_type"], "bank_statement")
        self.assertGreater(r["overall_confidence"], 0.5)

    @unittest.skipUnless(OCR_AVAILABLE, "tesseract + poppler required for OCR")
    def test_overall_confidence_combines_read_and_type(self):
        r = read_pdf(str(self.rent))
        ex = r["extraction_confidence"]["score"]
        ty = r["document_type_confidence"]
        self.assertAlmostEqual(r["overall_confidence"], round(ex * (0.5 + 0.5 * ty), 3), places=2)


class TestImageAndXlsbBackend(unittest.TestCase):
    """The backend accepts and reads scanned images and .xlsb workbooks."""

    def test_image_extensions_are_recognised(self):
        from audit_agent.tools.pdf_reader import IMAGE_EXTENSIONS
        for e in (".png", ".jpg", ".jpeg", ".tiff", ".bmp", ".webp"):
            self.assertIn(e, IMAGE_EXTENSIONS)

    def test_read_document_dispatches_by_extension(self):
        from audit_agent.tools.pdf_reader import read_document
        # Non-existent paths still route correctly and return a clean error.
        self.assertIn("not found", read_document("/no/such/file.png").get("error", "").lower())
        self.assertIn("not found", read_document("/no/such/file.pdf").get("error", "").lower())

    @unittest.skipUnless(HAVE_PIL and OCR_AVAILABLE, "Pillow + tesseract required")
    def test_scanned_image_is_ocrd_and_identified(self):
        from audit_agent.tools.pdf_reader import read_image
        from PIL import Image, ImageDraw, ImageFont
        tmp = Path(tempfile.mkdtemp(prefix="genesis-img-"))
        try:
            img = Image.new("RGB", (1000, 400), "white")
            d = ImageDraw.Draw(img)
            try:
                font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 28)
            except Exception:
                font = ImageFont.load_default()
            for i, ln in enumerate([
                "TAX INVOICE",
                "Invoice Number INV-2026-77 Invoice Date 02/04/2026",
                "HSN Code 9983 Place of Supply Maharashtra",
                "Taxable Value 10000 CGST 900 SGST 900 Grand Total 11800",
            ]):
                d.text((40, 40 + i * 60), ln, fill="black", font=font)
            p = tmp / "invoice.png"
            img.save(str(p))
            r = read_image(str(p))
            self.assertEqual(r["engine"], "tesseract_ocr")
            self.assertEqual(r["source_kind"], "image")
            self.assertEqual(r["document_type"], "invoice")
            self.assertGreater(r["document_type_confidence"], 0.6)
            self.assertGreater(r["extraction_confidence"]["score"], 0.5)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_read_image_without_tesseract_is_graceful(self):
        import audit_agent.tools.pdf_reader as pr
        if not OCR_AVAILABLE:
            tmp = Path(tempfile.mkdtemp())
            (tmp / "x.png").write_bytes(b"x")
            r = pr.read_image(str(tmp / "x.png"))
            self.assertIn("error", r)
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            self.skipTest("tesseract is installed; graceful-miss path not exercised")

    def test_xlsb_adapter_parses_through_the_tabular_path(self):
        import audit_agent.tools.parser as parser
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "fake.xlsb").write_bytes(b"x")
            rows = [("Reference", "Date", "Amount"),
                    ("INV1", "2026-04-01", 1200),
                    ("INV2", "2026-04-02", 3400),
                    (None, None, None)]
            view = parser._XlsbWorkbookView([parser._XlsbSheetView("Sheet1", rows)])
            orig = parser._load_xlsb_workbook
            parser._load_xlsb_workbook = lambda p: view
            try:
                res = parser.parse_tabular_file(str(tmp / "fake.xlsb"))
            finally:
                parser._load_xlsb_workbook = orig
            self.assertEqual(res["columns"], ["Reference", "Date", "Amount"])
            self.assertEqual(res["row_count"], 2)
            self.assertEqual(res["sheet_name"], "Sheet1")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_xlsb_missing_library_returns_clean_error(self):
        import builtins
        import audit_agent.tools.parser as parser
        real = builtins.__import__

        def blocked(name, *a, **k):
            if name == "pyxlsb":
                raise ImportError("blocked")
            return real(name, *a, **k)

        builtins.__import__ = blocked
        try:
            err = parser._load_xlsb_workbook("/tmp/whatever.xlsb")
        finally:
            builtins.__import__ = real
        self.assertIsInstance(err, dict)
        self.assertIn("pyxlsb", err.get("error", ""))


if __name__ == "__main__":
    unittest.main()
