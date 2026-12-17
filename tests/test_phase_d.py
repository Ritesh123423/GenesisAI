"""Phase D smoke tests: Word, PDF, PowerPoint and Excel outputs from real task results. Synthetic data only."""

import io
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_a as base  # noqa: E402
import test_phase_b as pb  # noqa: E402
import test_phase_c as pc  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from audit_agent.agent import task_router  # noqa: E402
from audit_agent.output import model as m  # noqa: E402
from audit_agent.output.docx_writer import render_docx  # noqa: E402
from audit_agent.output.pdf_writer import render_pdf  # noqa: E402
from audit_agent.output.pptx_writer import render_pptx  # noqa: E402
from audit_agent.output.verify import verify  # noqa: E402
from audit_agent.output.xlsx_writer import render_xlsx  # noqa: E402

RENDER = {"xlsx": render_xlsx, "docx": render_docx, "pdf": render_pdf, "pptx": render_pptx}


def sample_report():
    report = m.new_report("Sample report with a rupee ₹ sign", "Total by department", "Engagement", "An Auditor", ["e1"])
    report["sections"] = [
        m.section("Summary", m.paragraph("The total is 1,000."), m.bullets(["one", "two"]),
                  m.table(["Department", "Total"], [[f"D{i}", i * 100] for i in range(80)], "Totals"), m.caveat(m.GENERAL_CAUTION)),
        m.section("Evidence and lineage", m.table(["Evidence ID", "File", "SHA-256"], [["e1", "a.xlsx", "ab" * 32]], "Evidence used"))]
    return report


class WriterTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="genesis-pd-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_every_format_renders_and_reads_back(self):
        report = sample_report()
        for fmt, render in RENDER.items():
            path = self.dir / f"r.{fmt}"
            rendered = render(report, path)
            self.assertIsNone(verify(report, fmt, path, rendered), fmt)

    def test_tables_are_cut_with_a_stated_limit(self):
        report = sample_report()
        rendered = render_pdf(report, self.dir / "r.pdf")
        self.assertIn(b"Showing 50 of 80 rows", (self.dir / "r.pdf").read_bytes())
        self.assertGreaterEqual(rendered["pages"], 2)
        path = self.dir / "r.xlsx"
        self.assertIsNone(verify(report, "xlsx", path, render_xlsx(report, path)))
        self.assertEqual(load_workbook(path)["Totals"].max_row, 80 + 4)  # every row in Excel (2 notes, blank, header)

    def test_damaged_files_are_not_accepted(self):
        report = sample_report()
        docx = self.dir / "r.docx"
        rendered = render_docx(report, docx)
        broken = self.dir / "b.docx"
        with zipfile.ZipFile(docx) as src, zipfile.ZipFile(broken, "w") as out:
            for item in src.namelist():
                data = src.read(item)
                out.writestr(item, data.replace(b"Sample report", b"Other title") if item == "word/document.xml" else data)
        self.assertIn("title", verify(report, "docx", broken, rendered))
        pdf = self.dir / "r.pdf"
        rendered = render_pdf(report, pdf)
        pdf.write_bytes(pdf.read_bytes()[:-30])
        self.assertTrue(verify(report, "pdf", pdf, rendered))
        pptx = self.dir / "r.pptx"
        rendered = render_pptx(report, pptx)
        pptx.write_bytes(pptx.read_bytes()[:200])
        self.assertTrue(verify(report, "pptx", pptx, rendered))

    def test_text_cells_cannot_become_formulas(self):
        report = m.new_report("T", "x", "E", "A", [])
        report["sections"] = [m.section("S", m.table(["a"], [["=1+1"], ["@SUM(A1)"]], "Rows"))]
        path = self.dir / "f.xlsx"
        render_xlsx(report, path)
        cell = load_workbook(path)["Rows"]["A5"]
        self.assertEqual((cell.value, cell.data_type), ("=1+1", "s"))

    def test_requests_in_ordinary_language(self):
        cases = {"Create a Word report": ["docx"], "Give me a PowerPoint summary and an Excel workpaper": ["pptx", "xlsx"],
                 "Export that as a PDF": ["pdf"], "Prepare a memo in Word": ["docx"], "Turn that into slides": ["pptx"],
                 "Give me the invoice number from this pdf": [], "Provide me the amounts from this excel file": [],
                 "Summarise this PDF": [], "Download this as CSV": ["csv"]}
        for prompt, expected in cases.items():
            self.assertEqual(task_router.requested_outputs(prompt), expected, prompt)
            self.assertEqual(task_router.plan(prompt, "auto", True).action == "generate", bool(expected), prompt)


class OutputChatTests(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.files = {name: cls.upload(name, data) for name, data in (
            ("sales.xlsx", pb.workbook_bytes(["Invoice No", "Date", "Customer", "Department", "Amount"], pb.SALES)),
            ("bank_book.xlsx", pb.workbook_bytes(["Date", "Cheque No", "Narration", "Amount"], pb.BOOK)),
            ("bank_statement.xlsx", pb.workbook_bytes(["Date", "Reference", "Description", "Amount"], pb.BANK)))}

    def stream(self, prompt, files, session_id=None, fixture=None):
        with mock.patch.object(pb.OllamaClient, "chat", autospec=True, side_effect=pb.no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": prompt, "evidence_ids": [self.files[f] for f in files], **({"session_id": session_id} if session_id else {})})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], pb.json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(pb.agent_events.validate_event(name, payload), [], (name, payload))
        if fixture:
            self.fixture(f"events/{fixture}.sse", data.decode())
        return found

    def artifacts(self, found):
        return found[-1][1].get("artifacts") or []

    def download(self, artifact):
        status, headers, body = self.raw("GET", artifact["download_url"])
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), artifact["mime_type"])
        self.assertEqual(len(body), artifact["size_bytes"])
        return body

    @staticmethod
    def docx_text(body):
        with zipfile.ZipFile(io.BytesIO(body)) as package:
            return package.read("word/document.xml").decode()

    def test_word_and_powerpoint_hold_the_real_result_and_evidence(self):
        found = self.stream("Show the top 3 customers by amount and give me a Word report and a PowerPoint summary", ["sales.xlsx"], fixture="output_word_and_powerpoint")
        final = found[-1][1]
        by_type = {a["file_type"]: a for a in final["artifacts"]}
        self.assertEqual({k: v["status"] for k, v in by_type.items()}, {"docx": "READY", "pptx": "READY"})
        xml = self.docx_text(self.download(by_type["docx"]))
        for expected in ("Delta", "sales.xlsx", "DRAFT", "Reviewed by", "Not approved", "Evidence and lineage"):
            self.assertIn(expected, xml)
        self.assertRegex(xml, r"[0-9a-f]{64}")  # the evidence hash recorded by the platform is in the file
        self.assertEqual(by_type["docx"]["lineage"]["evidence_ids"], [self.files["sales.xlsx"]])
        from pptx import Presentation
        deck = Presentation(io.BytesIO(self.download(by_type["pptx"])))
        text = " ".join(shape.text_frame.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)
        text += " " + " ".join(cell.text for slide in deck.slides for shape in slide.shapes if shape.has_table
                               for row in shape.table.rows for cell in row.cells)
        self.assertIn("Delta", text)
        self.assertIn("not reviewed or approved", text)

    def test_follow_up_pdf_and_several_files_in_one_turn(self):
        first = self.stream("Show the top 3 customers by amount", ["sales.xlsx"])
        sid = first[-1][1]["session_id"]
        found = self.stream("Export that result as a PDF and an Excel workpaper", ["sales.xlsx"], sid)
        arts = self.artifacts(found)
        self.assertEqual(sorted(a["file_type"] for a in arts), ["pdf", "xlsx"])
        self.assertEqual({a["status"] for a in arts}, {"READY"})
        pdf = self.download(next(a for a in arts if a["file_type"] == "pdf"))
        self.assertTrue(pdf.startswith(b"%PDF-") and b"Delta" in pdf)
        book = load_workbook(io.BytesIO(self.download(next(a for a in arts if a["file_type"] == "xlsx"))))
        self.assertEqual(book.sheetnames[0], "Summary")
        self.assertEqual(book.sheetnames[-1], "Review")
        names = [n for n, _ in found if n == "tool_result"]
        self.assertGreaterEqual(len(names), 2)

    def test_a_failed_format_is_reported_and_the_others_are_still_delivered(self):
        with mock.patch("audit_agent.output.deliver.render_pptx", side_effect=RuntimeError("renderer crashed")):
            found = self.stream("Show the top 3 customers by amount and give me a PowerPoint and a Word report", ["sales.xlsx"], fixture="output_one_format_failed")
        final = found[-1][1]
        states = {a["file_type"]: a for a in final["artifacts"]}
        self.assertEqual(states["docx"]["status"], "READY")
        self.assertEqual(states["pptx"]["status"], "FAILED")
        self.assertIn("renderer crashed", states["pptx"]["error"])
        self.assertIsNone(states["pptx"]["download_url"])
        self.assertEqual(final["status"], "COMPLETED_WITH_WARNINGS")
        self.assertIn("File not created", final["content"])

    def test_reconciliation_summary_in_word_uses_the_stored_result(self):
        found = self.stream("Reconcile the bank book with the bank statement and give me a Word summary", ["bank_book.xlsx", "bank_statement.xlsx"], fixture="output_reconciliation_word")
        arts = {a["file_type"]: a for a in self.artifacts(found)}
        self.assertEqual({k: v["status"] for k, v in arts.items()}, {"docx": "READY"})  # only the Word summary was asked for
        xml = self.docx_text(self.download(arts["docx"]))
        for expected in ("Reconciliation results", "CHQ1005", "not yet had an independent accuracy assessment", "bank_book.xlsx"):
            self.assertIn(expected, xml)

    def test_orchestrated_task_returns_a_report_with_steps_and_exceptions(self):
        found = self.stream(pc.COMPOUND.replace("a reconciliation workpaper", "a Word report and a PDF"), ["bank_book.xlsx", "bank_statement.xlsx"], fixture="output_orchestrated_reports")
        final = found[-1][1]
        self.assertEqual(final["status"], "COMPLETED")
        kinds = sorted(a["file_type"] for a in final["artifacts"] if a["status"] == "READY")
        self.assertEqual(kinds, ["docx", "pdf"])  # exactly the two files asked for
        xml = self.docx_text(self.download(next(a for a in final["artifacts"] if a["file_type"] == "docx")))
        for expected in ("Steps and outcomes", "Exceptions and differences", "CHQ1005", "Comparison of the two files"):
            self.assertIn(expected, xml)

    def test_the_same_file_name_can_repeat_so_artifact_id_is_the_key(self):
        first = self.stream("Show the top 3 customers by amount and give me a Word report", ["sales.xlsx"])
        again = self.stream("Show the top 3 customers by amount and give me a Word report", ["sales.xlsx"], first[-1][1]["session_id"])
        one, two = self.artifacts(first)[0], self.artifacts(again)[0]
        self.assertEqual(one["filename"], two["filename"])
        self.assertNotEqual(one["artifact_id"], two["artifact_id"])
        self.assertNotEqual(one["download_url"], two["download_url"])

    def test_generation_does_not_touch_the_workpaper_register(self):
        def count():
            with self.state.platform.db.connect() as db:
                return db.execute("SELECT COUNT(*), COALESCE(SUM(approval_status='APPROVED'), 0) FROM workpapers").fetchone()
        before = tuple(count())
        self.stream("Show the top 3 customers by amount and give me a Word report", ["sales.xlsx"])
        self.assertEqual(tuple(count()), before)

    def test_downloads_stay_inside_the_engagement(self):
        found = self.stream("Show the top 3 customers by amount and give me a Word report", ["sales.xlsx"])
        artifact = self.artifacts(found)[0]
        self.assertEqual(self.raw("GET", artifact["download_url"].replace(self.engagement, self.other))[0], 404)
        self.assertEqual(self.raw("GET", artifact["download_url"], token="client")[0], 403)
        self.assertEqual(self.raw("GET", artifact["download_url"], token=None)[0], 401)

    @unittest.skipUnless(shutil.which("soffice"), "LibreOffice is not installed")
    def test_files_open_in_an_office_suite(self):
        found = self.stream("Show the top 3 customers by amount and give me a Word report, a PowerPoint and an Excel workpaper", ["sales.xlsx"])
        folder = Path(tempfile.mkdtemp(prefix="genesis-open-"))
        self.addCleanup(shutil.rmtree, folder, True)
        for artifact in self.artifacts(found):
            source = folder / artifact["filename"]
            source.write_bytes(self.download(artifact))
            done = subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(folder / "out"), str(source)],
                                  capture_output=True, text=True, timeout=180)
            self.assertTrue((folder / "out" / (source.stem + ".pdf")).exists(), (artifact["filename"], done.stderr))


if __name__ == "__main__":
    unittest.main()
