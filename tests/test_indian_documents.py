"""Documents as they look in India: amounts grouped in lakhs and crores, dates with the day first, a scanned page bound into a typed
agreement, and a document too long to be shown whole. What was not read is said, and work on a part of a document is never completed.
The papers are made up: a salt works, its lease and its receipts."""

import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
import test_phase_a as base  # noqa: E402
import test_planner as planned  # noqa: E402

from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.tools import document_intelligence, pdf_reader  # noqa: E402
from audit_agent.tools.parser import parse_tabular_file, parse_unstructured_text  # noqa: E402
from audit_agent.tools.pdf_reader import TEXT_LIMIT, extract_audit_fields_from_text, read_pdf  # noqa: E402

LEASE = ["Lease of the Meetha Agar salt works for three seasons", "The yearly rent is Rs. 12,34,567.00 and falls due before 31.03.2026"]
SIGNED = ["Signed at the works on 01-04-2025 by both parties in the presence of two witnesses"]
RECEIPTS = ("<html><body><p>Receipts of the salt works. " + "Every receipt is given at the gate. " * 20 + "</p><table><tr><th>Receipt</th><th>Buyer</th><th>Amount</th></tr>"
            + "".join(f"<tr><td>S-{n}</td><td>{who}</td><td>{amount}</td></tr>" for n, who, amount in ((1, "Dhruv Ice", 5200), (2, "Ela Pickles", 1800), (3, "Farid Tannery", 9400), (4, "Gita Dairy", 750)))
            + "</table></body></html>")


def picture(*lines):
    """A page as a scanner gives it."""
    from PIL import Image, ImageDraw, ImageFont
    page, out = Image.new("RGB", (1275, 1650), "white"), io.BytesIO()
    for n, line in enumerate(lines):
        ImageDraw.Draw(page).text((120, 130 + 60 * n), line, fill="black", font=ImageFont.load_default(34))
    page.save(out, "JPEG", quality=92)
    return out.getvalue()


def pdf(*pages):
    """A PDF with typed pages (lists of lines) and pictures (bytes)."""
    parts = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for page in pages:
        if isinstance(page, bytes):
            parts.append(f"<< /Type /XObject /Subtype /Image /Width 1275 /Height 1650 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {len(page)} >>\nstream\n".encode() + page + b"\nendstream")
            drawn, uses = "q 612 0 0 792 0 0 cm /Im0 Do Q", f"/XObject << /Im0 {len(parts)} 0 R >>"
        else:
            drawn, uses = "BT /F1 12 Tf 72 740 Td 16 TL " + " ".join(f"({line}) Tj T*" for line in page) + " ET", "/Font << /F1 3 0 R >>"
        parts.append(f"<< /Length {len(drawn)} >>\nstream\n{drawn}\nendstream".encode())
        parts.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << {uses} >> /Contents {len(parts)} 0 R >>".encode())
        kids.append(f"{len(parts)} 0 R")
    parts[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(kids)}] >>".encode()
    out, at = b"%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        at.append(len(out))
        out += f"{n} 0 obj\n".encode() + part + b"\nendobj\n"
    table = "".join(f"{one:010d} 00000 n \n" for one in at)
    return out + f"xref\n0 {len(at) + 1}\n0000000000 65535 f \n{table}trailer << /Size {len(at) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF".encode()


class AmountsAndDates(unittest.TestCase):
    def found(self, text):
        fields = extract_audit_fields_from_text(text)
        return fields["monetary_amounts"], fields["dates"]

    def test_the_whole_number_in_either_grouping(self):
        for text, amount in (("Rent Rs. 12,34,567.00 a year", "Rs. 12,34,567.00"), ("INR 1,25,00,000.50 deposited", "INR 1,25,00,000.50"), ("sold for 1,25,00,000", "1,25,00,000"), ("₹ 5,000/- only", "₹ 5,000"),
                             ("Rs 75000 paid", "Rs 75000"), ("RS.1,250.75", "RS.1,250.75"), ("USD 1,234,567.89", "USD 1,234,567.89"), ("1,234,567 shares", "1,234,567"), ("Closing balance 33800.00", "33800.00"),
                             ("Rs. 12.5 lakh", "Rs. 12.5 lakh"), ("-4,500.00", "-4,500.00"), ("Total:1,00,000.00.", "1,00,000.00")):
            self.assertEqual(self.found(text)[0], [amount], text)

    def test_a_date_a_clause_and_a_percentage_are_no_amounts(self):
        for text in ("31.03.2026", "as on 31.03", "due 31.03.26", "01.04.2025-31.03.2026", "clause 3.10.05", "at 18.00%", "bill SW-1234.50", "Rs.\n1 Opening stock", "phone 98765 43210", "1,2345,678"):
            self.assertEqual(self.found(text)[0], [], text)
        self.assertEqual(self.found("Amount in Rs. 31.03.2026 5,000.00"), (["5,000.00"], ["31.03.2026"]))

    def test_dates_with_the_day_first(self):
        for text in ("31.03.2026", "31-03-2026", "31/03/2026", "31-Mar-2026", "31-MAR-26", "31 March 2026", "2026-03-31"):
            self.assertEqual(self.found(f"dated {text}, signed")[1], [text])
        for text in ("45.13.2026", "12-34-5678", "1.2.3.2026"):
            self.assertEqual(self.found(text)[1], [], text)

    def test_lines_of_a_statement(self):
        got = parse_unstructured_text("31.03.2026 | Salt sold | Rs. 12,34,567.00\n01-Apr-2026 | Gunny bags | 1,25,000.00", "line_items")["items"]
        self.assertEqual([(i["date"], i["amount"]) for i in got], [("31.03.2026", "Rs. 12,34,567.00"), ("01-Apr-2026", "1,25,000.00")])


class PagesThatArePictures(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)

    def read(self, *pages, **more):
        (self.home / "lease.pdf").write_bytes(pdf(*pages))
        return read_pdf(str(self.home / "lease.pdf"), **more)

    @pytest.mark.needs("ocr")
    def test_only_the_scanned_page_goes_through_ocr(self):
        with mock.patch.object(pdf_reader, "_extract_with_ocr", wraps=pdf_reader._extract_with_ocr) as ocr:
            got = self.read(LEASE, picture("Annexure of the pans", "Deposit INR 1,25,00,000.50 paid on 15-Apr-2025"), SIGNED)
        self.assertEqual([call.args[1] for call in ocr.call_args_list], [[2]])
        self.assertEqual((got["ocr_pages"], got["pages_not_read"], got["engine"]), ([2], [], "pdfplumber"))
        self.assertEqual([bool(p.get("ocr_lines")) for p in got["pages"]], [False, True, False])
        self.assertEqual(got["extracted_fields"]["monetary_amounts"], ["Rs. 12,34,567.00", "INR 1,25,00,000.50"])
        self.assertLess(got["full_text"].index("three seasons"), got["full_text"].index("Annexure"))
        self.assertLess(got["full_text"].index("Annexure"), got["full_text"].index("two witnesses"))

    @pytest.mark.needs("ocr")
    def test_a_photo_was_not_read_and_an_empty_page_is_nothing_to_read(self):
        got = self.read(LEASE, picture(), SIGNED, [])
        self.assertEqual((got["ocr_pages"], got["pages_not_read"]), ([], [2]))

    def test_without_ocr_the_page_is_named(self):
        with mock.patch.object(pdf_reader, "_which", lambda name: None):
            got = self.read(LEASE, picture("Annexure of the pans"), SIGNED, ["Annexure B"])
            self.assertEqual((got["ocr_pages"], got["pages_not_read"], got["ocr_recommended"]), ([], [2], True))      # "Annexure B" is all there is on page 4
            warned = {w["code"]: w["message"] for w in document_intelligence.read_document_intelligence(self.home / "lease.pdf").to_dict()["warnings"]}
        self.assertIn("Page 2 is a picture", warned["pages_not_read"])

    def test_a_statement_with_a_page_nobody_read_says_so_to_the_reconciliation(self):
        read = {"engine": "pdfplumber", "pages": [{"page": 1, "text": "x"}, {"page": 2, "text": ""}], "pages_not_read": [2], "full_text": "x",
                "tables": [{"page": 1, "rows": [["Date", "Narration", "Amount"], ["31.03.2026", "Salt", "1,25,000.00"]]}]}
        (self.home / "bank.pdf").write_bytes(b"%PDF")
        with mock.patch("audit_agent.tools.parser.read_pdf", return_value=read):
            got = parse_tabular_file(str(self.home / "bank.pdf"))
        self.assertEqual((got["row_count"], got["not_read"]), (1, ["Page 2 could not be read."]))


class ADocumentThatIsCut(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.short, cls.long = LEASE[0] + ". " + LEASE[1] + ". ", "The lessee keeps the pans, sluices and bunds in repair.\n\n"
        long = cls.short + cls.long * (TEXT_LIMIT // len(cls.long) + 1)
        cls.ids = {name: cls.upload(name, text.encode()) for name, text in (("short.txt", cls.short), ("exact.txt", long[:TEXT_LIMIT]), ("long.txt", long), ("receipts.html", RECEIPTS))}

    def run_of(self, name):
        status, got = self.call("POST", f"/api/engagements/{self.engagement}/procedures/run", {"procedure_id": "document_extraction", "evidence_ids": [self.ids[name]], "parameters": {}})
        self.assertEqual(status, 200, got)
        return got["run"]

    def test_the_run_is_not_completed_and_warns(self):
        for name, cut in (("short.txt", False), ("exact.txt", False), ("long.txt", True)):
            run = self.run_of(name)
            self.assertEqual((run["status"], run["result"]["text_truncated"]), ("PARTIAL" if cut else "COMPLETED", cut), name)
            self.assertEqual(any("Only the first 100,000 of" in why for why in run["result"]["review_reasons"]), cut, name)
            self.assertLessEqual(len(run["result"]["full_text"]), TEXT_LIMIT)

    def test_a_cut_run_cannot_stand_behind_a_workpaper(self):
        run = self.run_of("long.txt")
        status, got = self.call("POST", "/api/workpapers", {"engagement_id": self.engagement, "run_id": run["id"], "procedure_id": run["procedure_id"], "evidence_ids": [self.ids["long.txt"]], "result": run["result"],
                                                            "result_hash": run["result_hash"], "wp_ref": "SALT-1", "audit_area": "Leases", "objective": "Keep the lease."})
        self.assertEqual(status, 409, got)

    def test_the_preview_warns(self):
        for name, cut in (("short.txt", False), ("long.txt", True)):
            got = self.state.platform._preview(self.ids[name], self.state.platform.auth.authenticate(self.tokens["auditor"].partition("=")[2]))
            self.assertEqual((got["text_truncated"], bool(got["warnings"])), (cut, cut), name)

    def test_an_answer_from_a_cut_document_is_not_completed(self):
        self.ids["gate.csv"] = self.upload("gate.csv", b"Receipt,Buyer,Amount\nS-1,Dhruv Ice,5200\nS-2,Ela Pickles,1800\n")
        for limit, status in ((200_000, "COMPLETED"), (150, "PARTIAL")):
            name = f"lease{limit}.txt"
            with mock.patch.object(document_intelligence, "MAX_TEXT_CHARS", limit):
                self.ids[name] = self.upload(name, (self.short + f"Copy {limit}. " + "\n\n" + self.long).encode())
                for files in ([name], [name, "gate.csv"]):         # the two ways a question in words is answered
                    with self.subTest(files=files):
                        final = self.turn("lease", "What does this lease say about the rent?", files)[0][-1][1]
                        self.assertEqual(final["status"], status if len(files) == 1 else "PARTIAL", final["content"])      # free words of the model are never vouched for
                        self.assertEqual(f"the rest of {name}: only the first 150 characters" in final["content"].casefold(), status == "PARTIAL", final["content"])


class AWorkingPaperFromACutDocument(planned.InTheChat):
    """The table of a web page is made into a workbook. When the rest of that page was never read, the reply says so."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids["receipts.html"] = cls.upload("receipts.html", RECEIPTS.encode())

    @pytest.mark.needs("sandbox")
    def test_it_is_not_completed(self):
        words = "list the receipts"
        made = planned.plan(asks=[planned.ask(words)], sheets=[planned.sheet("Receipts", (planned.column("Receipt", "copy", "Receipt"), planned.column("Amount", "copy", "Amount")))])
        for limit, status in ((200_000, "COMPLETED"), (300, "PARTIAL")):
            with mock.patch.object(document_intelligence, "MAX_TEXT_CHARS", limit):
                final, _ = self.say(words, made, names=("receipts.html",))
            self.assertEqual(final["status"], status, final["content"])
            self.assertEqual("the rest of receipts.html" in final["content"].casefold(), status == "PARTIAL", final["content"])

    def test_the_map_of_the_files_knows_what_was_left_out(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / "receipts.html").write_text(RECEIPTS, encoding="utf-8")
        self.assertEqual(Evidence(folder, quick=True).partly, {"receipts.html": []})
        with mock.patch.object(document_intelligence, "MAX_TEXT_CHARS", 300):
            self.assertIn("only the first 300 characters", json.dumps(Evidence(folder, quick=True).partly))


# the tests of the chat itself run in test_planner.py; here only its tools are used
for _name in [n for n in dir(planned.InTheChat) if n.startswith("test_")]:
    setattr(AWorkingPaperFromACutDocument, _name, None)


if __name__ == "__main__":
    unittest.main()
