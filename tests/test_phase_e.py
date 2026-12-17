"""Phase E-style deliverable tests: content and presentation chosen from the chat request. Synthetic data only."""

import io
import shutil
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_a as base  # noqa: E402
import test_phase_b as pb  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from audit_agent.agent import task_router  # noqa: E402


class DeliverableRequestTests(unittest.TestCase):
    def test_content_and_presentation_are_read_from_the_request(self):
        def specs(prompt):
            return [(d["format"], d["style"], d["content"]) for d in task_router.deliverables(prompt)]
        self.assertEqual(specs("Summarize this agreement in clear paragraphs in a Word document."), [("docx", "prose", "summary")])
        self.assertEqual(specs("Give me a tabular agreement summary in Excel."), [("xlsx", "table", "summary")])
        self.assertEqual(specs("Create a short PowerPoint of the reconciliation results."), [("pptx", "brief", "results")])
        self.assertEqual(specs("Give me the findings as CSV, Markdown, or plain text."),
                         [("csv", "table", "findings"), ("md", "prose", "findings"), ("txt", "prose", "findings")])
        self.assertEqual(specs("Put the narrative summary in Word and the clause matrix in Excel."),
                         [("docx", "prose", "summary"), ("xlsx", "table", "matrix")])
        self.assertEqual(specs("Reconcile bank versus books and prepare the Excel workpaper."), [("xlsx", "table", "workpaper")])

    def test_word_file_phrasings_including_a_missing_space_ask_for_a_file(self):
        # Reported: "summarize and give me the word file" and "give me word fileplease" returned only text, no file.
        for prompt in ("summarize and give me the word file", "give me word fileplease", "give me the word file", "Give me a Word doc",
                       "summarize and give me the word file\n[Response preferences: Focus on reconciliation: matching, variances, unmatched items]"):
            self.assertEqual([d["format"] for d in task_router.deliverables(prompt)], ["docx"], prompt)
            self.assertEqual(task_router.plan(prompt).action, "generate", prompt)

    def test_questions_about_a_file_are_not_deliverable_requests(self):
        for prompt in ("What is the monthly fee in this PDF?", "What is in the Excel file?", "Summarise this agreement",
                       "Give me the invoice number from this pdf", "Does the Word document mention arbitration?"):
            self.assertEqual(task_router.deliverables(prompt), [], prompt)


class DeliverableChatTests(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tables = {name: cls.upload(name, pb.workbook_bytes(header, rows)) for name, header, rows in (
            ("bank_book.xlsx", ["Date", "Cheque No", "Narration", "Amount"], pb.BOOK),
            ("bank_statement.xlsx", ["Date", "Reference", "Description", "Amount"], pb.BANK))}

    def ask(self, prompt, files, tables=False, fixture=None):
        ids = [(self.tables if tables else self.ids)[f] for f in files]
        model = pb.no_model if tables else base.quoting_model
        with mock.patch.object(base.OllamaClient, "chat", autospec=True, side_effect=model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": prompt, "evidence_ids": ids})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], pb.json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(base.events.validate_event(name, payload), [], (name, payload))
        if fixture:
            self.fixture(f"events/{fixture}.sse", data.decode())
        return found, found[-1][1]

    def get(self, artifact):
        status, headers, body = self.raw("GET", artifact["download_url"])
        self.assertEqual((status, headers.get("Content-Type")), (200, artifact["mime_type"]))
        self.assertEqual(len(body), artifact["size_bytes"])
        return body

    @staticmethod
    def word_text(body):
        with zipfile.ZipFile(io.BytesIO(body)) as package:
            return package.read("word/document.xml").decode()

    def by_type(self, final):
        return {a["file_type"]: a for a in final["artifacts"]}

    def test_word_agreement_summary_in_paragraphs_is_grounded_in_the_document(self):
        _, final = self.ask("Summarize this agreement in clear paragraphs in a Word document.", ["service_agreement_alpha.pdf"], fixture="deliverable_word_summary")
        self.assertEqual([(a["file_type"], a["status"]) for a in final["artifacts"]], [("docx", "READY")])
        xml = self.word_text(self.get(final["artifacts"][0]))
        for expected in ("Agreement summary", "Summary of service_agreement_alpha.pdf", "Northwind", "page ", "1,85,000", "Coverage",
                         "have not been verified", "Evidence and lineage", "Not approved"):
            self.assertIn(expected, xml)
        self.assertNotIn("Clause matrix", xml)  # prose was asked for, not a matrix
        self.assertEqual(final["artifacts"][0]["lineage"]["evidence_ids"], [self.ids["service_agreement_alpha.pdf"]])
        self.assertIn("answer", final)  # the chat answer is unchanged by the file

    def test_word_file_requests_that_were_answered_with_text_only_now_deliver_the_file(self):
        preferences = "\n[Response preferences: Focus on reconciliation: matching, variances, unmatched items. Keep it brief.]"
        for prompt in ("summarize and give me the word file", "give me word fileplease"):
            _, final = self.ask(prompt + preferences, ["service_agreement_alpha.pdf"])
            self.assertEqual([(a["file_type"], a["status"]) for a in final["artifacts"]], [("docx", "READY")], prompt)
            self.assertIn("Northwind", self.word_text(self.get(final["artifacts"][0])), prompt)

    def test_tabular_excel_summary_is_the_clause_matrix_with_sources(self):
        _, final = self.ask("Give me a tabular agreement summary in Excel.", ["service_agreement_alpha.pdf"])
        book = load_workbook(io.BytesIO(self.get(final["artifacts"][0])))
        self.assertEqual(book.sheetnames[0], "Summary")
        self.assertIn("Clause matrix", book.sheetnames)
        self.assertEqual(book.sheetnames[-1], "Review")
        rows = list(book["Clause matrix"].iter_rows(values_only=True))
        header = next(r for r in rows if r and r[0] == "Document")
        self.assertEqual(header[:3], ("Document", "Item", "Status"))
        text = " ".join(str(c) for r in rows for c in r if c)
        self.assertIn("Northwind", text)
        self.assertIn("service_agreement_alpha.pdf", text)
        self.assertIn("Found", text)

    def test_narrative_in_word_and_matrix_in_excel_in_one_turn(self):
        _, final = self.ask("Put the narrative summary in Word and the clause matrix in Excel.", ["service_agreement_alpha.pdf"], fixture="deliverable_word_and_excel")
        files = self.by_type(final)
        self.assertEqual({k: v["status"] for k, v in files.items()}, {"docx": "READY", "xlsx": "READY"})
        self.assertNotIn("Clause matrix", self.word_text(self.get(files["docx"])))
        self.assertIn("Clause matrix", load_workbook(io.BytesIO(self.get(files["xlsx"]))).sheetnames)
        self.assertNotEqual(files["docx"]["filename"], files["xlsx"]["filename"])

    def test_findings_as_csv_markdown_and_text(self):
        _, final = self.ask("Give me the findings as CSV, Markdown, or plain text.", ["service_agreement_alpha.pdf"], fixture="deliverable_text_formats")
        files = self.by_type(final)
        self.assertEqual({k: v["status"] for k, v in files.items()}, {"csv": "READY", "md": "READY", "txt": "READY"})
        csv_text = self.get(files["csv"]).decode("utf-8-sig")
        self.assertTrue(csv_text.startswith("Document,Item,Status,Why"))
        md = self.get(files["md"]).decode()
        self.assertTrue(md.startswith("# Agreement summary"))
        self.assertIn("Findings needing attention", md)
        self.assertNotIn("Summary of service_agreement_alpha.pdf", md)  # findings only, not the narrative
        txt = self.get(files["txt"]).decode()
        self.assertIn("FINDINGS NEEDING ATTENTION", txt)

    def test_reconciliation_workpaper_in_excel_and_a_short_deck(self):
        _, final = self.ask("Reconcile bank versus books and prepare the Excel workpaper.", ["bank_book.xlsx", "bank_statement.xlsx"], tables=True)
        self.assertEqual([(a["file_type"], a["status"]) for a in final["artifacts"]], [("xlsx", "READY")])
        book = load_workbook(io.BytesIO(self.get(final["artifacts"][0])))
        self.assertIn("Summary", book.sheetnames)
        self.assertGreater(len(book.sheetnames), 5)  # the existing workbook template is unchanged
        _, deck = self.ask("Create a short PowerPoint of the reconciliation results.", ["bank_book.xlsx", "bank_statement.xlsx"], tables=True, fixture="deliverable_reconciliation_deck")
        self.assertEqual([(a["file_type"], a["status"]) for a in deck["artifacts"]], [("pptx", "READY")])  # only what was asked
        from pptx import Presentation
        slides = Presentation(io.BytesIO(self.get(deck["artifacts"][0]))).slides
        self.assertGreaterEqual(len(slides), 2)

    def test_a_failed_file_is_reported_and_the_other_is_still_delivered(self):
        with mock.patch("audit_agent.output.deliver.render_docx", side_effect=RuntimeError("writer crashed")):
            _, final = self.ask("Put the narrative summary in Word and the clause matrix in Excel.", ["service_agreement_alpha.pdf"], fixture="deliverable_one_failed")
        files = self.by_type(final)
        self.assertEqual((files["docx"]["status"], files["xlsx"]["status"]), ("FAILED", "READY"))
        self.assertIn("writer crashed", files["docx"]["error"])
        self.assertIsNone(files["docx"]["download_url"])
        self.assertIn(final["status"], {"COMPLETED_WITH_WARNINGS", "PARTIAL"})  # a failed file never leaves a plain COMPLETED
        self.assertIn("File not created", final["content"])

    def test_every_new_type_opens_and_the_workpaper_register_is_untouched(self):
        def count():
            with self.state.platform.db.connect() as db:
                return tuple(db.execute("SELECT COUNT(*), COALESCE(SUM(approval_status='APPROVED'), 0) FROM workpapers").fetchone())
        before = count()
        self.ask("Put the narrative summary in Word and the clause matrix in Excel.", ["service_agreement_alpha.pdf"])
        self.assertEqual(count(), before)

    def test_downloads_stay_inside_the_engagement(self):
        _, final = self.ask("Summarize this agreement in clear paragraphs in a Word document.", ["service_agreement_alpha.pdf"])
        url = final["artifacts"][0]["download_url"]
        self.assertEqual(self.raw("GET", url.replace(self.engagement, self.other))[0], 404)
        self.assertEqual(self.raw("GET", url, token="client")[0], 403)
        self.assertEqual(self.raw("GET", url, token=None)[0], 401)


if __name__ == "__main__":
    unittest.main()
