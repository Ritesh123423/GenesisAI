"""One registry for every client file format, and one made-up file of each new format read from end to end."""

from __future__ import annotations

import ast
import io
import json
import re
import sys
import types
import unittest
import zipfile
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_phase_a as base  # noqa: E402
from test_checks_and_status import no_model  # noqa: E402

from audit_agent.agent.engagement_assistant import EngagementAssistantService  # noqa: E402
from audit_agent.agent.ollama_client import OllamaClient  # noqa: E402
from audit_agent.genesis import evidence as genesis_evidence  # noqa: E402
from audit_agent.platform import archives, datasets, procedures, services  # noqa: E402
from audit_agent.tools import document_intelligence, format_detection, formats, pdf_reader  # noqa: E402
from audit_agent.web import platform_api  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LINES = ["TAX INVOICE", "Invoice No: SS/118", "Date: 14/05/2025", "Shree Stationers", "GSTIN: 27AABCS1429B1Z1", "Total 11,800.00"]


def pdf():
    return base.text_pdf(LINES)


def deck():
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches
    show = Presentation()
    first = show.slides.add_slide(show.slide_layouts[5])
    first.shapes.title.text = "Board review 2024-25"
    box = first.shapes.add_textbox(Inches(1), Inches(3), Inches(5), Inches(1))
    box.text_frame.text = "Closing cash was 42,500."
    first.notes_slide.notes_text_frame.text = "Mention the overdraft renewal in June."
    second = show.slides.add_slide(show.slide_layouts[5])
    second.shapes.title.text = "Revenue by region"
    table = second.shapes.add_table(3, 3, Inches(1), Inches(2), Inches(6), Inches(1.5)).table
    for r, row in enumerate([["Region", "2025", "2024"], ["North", "1,20,000", "95,000"], ["South", "80,000", "70,000"]]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    data = CategoryChartData()
    data.categories = ["Q1", "Q2"]
    data.add_series("Orders", (31, 44))
    second.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(4), Inches(5), Inches(3), data)
    out = io.BytesIO()
    show.save(out)
    return out.getvalue()


def email(attached=(), body="Dear team,\n\nPlease find the invoice for May attached.\n", subject="May invoice – Shree Stationers", page=None, picture=None):
    message = EmailMessage()
    message["From"], message["To"] = "Asha Rao <asha@example.com>", "Audit Team <audit@example.com>"
    message["Date"], message["Subject"] = "Wed, 14 May 2025 10:05:00 +0530", subject
    message.set_content(body)
    if page:
        message.add_alternative(page, subtype="html")
        if picture:
            message.get_payload()[1].add_related(picture, "image", "png", cid="<logo@example.com>", filename="logo.png")
    for name, content in attached:
        message.add_attachment(content, maintype="application", subtype="octet-stream", filename=name)
    return message.as_bytes()


HTML = """<!DOCTYPE html><html><head><title>Statement</title><style>td{color:red}</style><script>var hidden = 1;</script></head>
<body><h1>Debtors at 31 March</h1><p>All figures in &#8377;</p>
<table><tr><th>Party</th><th>Amount</th></tr><tr><td><p>Asha &amp; Co</p></td><td>4,52,000</td></tr><tr><td>Mehta Traders<td>18,500</table></body></html>""".encode()
RTF = (rb"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0 Arial;}}{\*\generator Writer 1.0;}{\info{\author Hidden Author}}\pard Rent for the year: \u8377?1,20,000\par "
       rb"Caf\'e9 deposit \{refundable\}\par\trowd Item\cell Amount\cell\row Office\cell 90,000\cell\row}")


class OneRegistry(unittest.TestCase):
    def test_every_list_comes_from_the_registry(self):
        self.assertIs(services.ALLOWED_EXTENSIONS, formats.UPLOAD)
        self.assertIs(platform_api.ACCEPTED_EXTENSIONS, formats.UPLOAD)
        self.assertIs(procedures.DeterministicProcedureRunner.DOCUMENT_EXTENSIONS, formats.PROSE)
        self.assertEqual(procedures.DeterministicProcedureRunner.TABULAR_EXTENSIONS, formats.of("tabular"))
        self.assertIs(EngagementAssistantService.PROSE_EXTENSIONS, formats.PROSE)
        self.assertIs(format_detection.TEXT_FORMATS, formats.PLAIN_TEXT)
        self.assertEqual(format_detection.READABLE, {e for e in formats.UPLOAD if formats.KINDS[e] != "archive" and not formats.reason(e)})
        self.assertEqual(set(genesis_evidence.DOCUMENTS) | set(genesis_evidence.SHEETS), formats.UPLOAD - formats.of("archive"))
        self.assertEqual(pdf_reader.IMAGE_EXTENSIONS - {".gif"}, formats.of("image"))
        self.assertLessEqual(datasets.TABULAR, formats.of("tabular") | {".txt"})
        self.assertLessEqual(formats.PLAIN_TEXT, formats.UPLOAD)

    def test_a_new_format_added_to_the_registry_reaches_every_list(self):
        """The lists are not merely equal today: none of these files writes the endings out again."""
        for path, name in ((services, "ALLOWED_EXTENSIONS"), (platform_api, "ACCEPTED_EXTENSIONS"), (procedures, "DOCUMENT_EXTENSIONS"),
                           (sys.modules[EngagementAssistantService.__module__], "PROSE_EXTENSIONS"), (format_detection, "TEXT_FORMATS"),
                           (format_detection, "READABLE"), (genesis_evidence, "DOCUMENTS")):
            tree = ast.parse(Path(path.__file__).read_text(encoding="utf-8"))
            assigned = [n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
            self.assertEqual(len(assigned), 1, name)
            self.assertIn("formats", {n.id for n in ast.walk(assigned[0]) if isinstance(n, ast.Name)}, name)
            self.assertFalse([n.value for n in ast.walk(assigned[0]) if isinstance(n, ast.Constant) and str(n.value).startswith(".")], name)

    def test_kinds_and_messages(self):
        self.assertEqual(set(formats.KINDS.values()), {"tabular", "document", "image", "archive", "email", "presentation"})
        for ext in (".pptx", ".eml", ".msg", ".html", ".rtf", ".md"):
            self.assertIn(ext, formats.UPLOAD)
        self.assertIn(".docx", formats.refusal(".doc"))
        self.assertIn("not an accepted evidence format", formats.refusal(".exe"))
        self.assertEqual(formats.refusal(".PDF"), "")

    def test_the_page_gets_its_list_from_the_server(self):
        page = (ROOT / "audit_agent/web/static/index.html").read_text(encoding="utf-8")
        self.assertEqual(page.count('"__UPLOAD_FORMATS__"'), 1)
        self.assertFalse(re.search(r"ACCEPTED\s*=\s*\[\s*'", page))


class Readers(unittest.TestCase):
    def setUp(self):
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def read(self, name, content):
        path = self.root / name
        path.write_bytes(content)
        found = format_detection.detect_format(path)
        self.assertTrue(found["matches_extension"] and found["readable"], found)
        return document_intelligence.read_document_intelligence(path)

    def test_slides_text_tables_charts_and_notes(self):
        got = self.read("deck.pptx", deck())
        sections = {(s.source_location.kind, s.source_location.page): s.text for s in got.sections}
        self.assertEqual(sections["slide", 1], "Board review 2024-25\nClosing cash was 42,500.")
        self.assertEqual(sections["slide_notes", 1], "Mention the overdraft renewal in June.")
        self.assertEqual(got.sections[0].source_location.section, "Slide 1")
        table, chart = got.tables
        self.assertEqual((table.headers, [[c.raw_value for c in r.cells] for r in table.rows]),
                         (["Region", "2025", "2024"], [["North", "1,20,000", "95,000"], ["South", "80,000", "70,000"]]))
        self.assertEqual({r.source_location.page for t in got.tables for r in t.rows}, {2})
        self.assertEqual([[c.raw_value for c in r.cells] for r in chart.rows], [["Q1", 31.0], ["Q2", 44.0]])
        self.assertIn("Mention the overdraft", got.source_text)

    def test_a_slide_that_is_only_a_picture_is_named(self):
        from PIL import Image
        from pptx import Presentation
        show, picture, out = Presentation(), io.BytesIO(), io.BytesIO()
        Image.new("RGB", (400, 300), "white").save(picture, "PNG")
        slide = show.slides.add_slide(show.slide_layouts[5])
        slide.shapes.title.text = "Bank confirmation"
        slide.shapes.add_picture(io.BytesIO(picture.getvalue()), 0, 0, show.slide_width, show.slide_height)
        show.save(out)
        got = self.read("scan.pptx", out.getvalue())
        self.assertIn("Slide 1 holds a picture whose content was not read.", [w.message for w in got.warnings])
        self.assertEqual(got.metadata.extraction_status, "PARTIAL")

    def test_html_is_plain_text_with_its_rows(self):
        got = self.read("debtors.html", HTML)
        self.assertEqual(got.source_text.splitlines(), ["Statement", "", "Debtors at 31 March", "", "All figures in ₹", "", "Party\tAmount", "Asha & Co\t4,52,000", "Mehta Traders\t18,500"])
        self.assertEqual([[[c.raw_value for c in r.cells] for r in t.rows] for t in got.tables], [[["Asha & Co", "4,52,000"], ["Mehta Traders", "18,500"]]])
        self.assertEqual(self.read("debtors.htm", HTML).source_text, got.source_text)

    def test_rtf_is_plain_text(self):
        got = self.read("rent.rtf", RTF)
        self.assertEqual(got.source_text.splitlines(), ["Rent for the year: ₹1,20,000", "Café deposit {refundable}", "Item\tAmount", "Office\t90,000"])

    def test_markdown_and_text_in_any_encoding(self):
        self.assertIn("## Findings", self.read("notes.md", b"# Visit\n\n## Findings\n\nStock count agreed.\n").source_text)
        for name in ("a.txt", "a.md"):
            self.assertEqual(self.read(name, "Café, ₹ 500".encode("utf-16")).source_text, "Café, ₹ 500")
            self.assertEqual(self.read(name, "Café bill, 500 paid".encode("cp1252")).source_text, "Café bill, 500 paid")

    def test_email_headers_and_body(self):
        got = self.read("may.eml", email([("Invoice SS-118.pdf", pdf())]))
        self.assertEqual([s.title for s in got.sections], ["Email headers", "Email"])
        self.assertEqual(got.sections[0].text.splitlines(), ["From: Asha Rao <asha@example.com>", "To: Audit Team <audit@example.com>", "Date: Wed, 14 May 2025 10:05:00 +0530",
                                                             "Subject: May invoice – Shree Stationers", "Attachments: Invoice SS-118.pdf"])
        self.assertIn("Please find the invoice for May attached.", got.sections[1].text)
        self.assertEqual(got.metadata.document_type, "email")

    def test_a_table_pasted_into_an_email_keeps_its_rows_and_a_logo_is_no_attachment(self):
        page = "<p>Balances:</p><table><tr><td>Asha &amp; Co</td><td>4,52,000</td></tr><tr><td>Mehta</td><td>18,500</td></tr></table><img src='cid:logo@example.com'>"
        mail = document_intelligence.read_mail(email(body="Balances:\nAsha & Co\n4,52,000\n", page=page, picture=b"\x89PNG small"), ".eml")
        self.assertEqual(mail.body.splitlines(), ["Balances:", "", "Asha & Co\t4,52,000", "Mehta\t18,500"])
        self.assertEqual(mail.tables, [[["Asha & Co", "4,52,000"], ["Mehta", "18,500"]]])
        self.assertEqual((mail.attachments, mail.pictures), ([], ["logo.png"]))

    def test_a_file_that_is_no_email_is_refused(self):
        path = self.root / "x.eml"
        path.write_bytes(b"just some words\nwithout any header\n")
        got = document_intelligence.read_document_intelligence(path)
        self.assertEqual(got.metadata.extraction_status, "FAILED")
        self.assertIn("not a readable email", got.warnings[0].message)

    def test_msg_through_the_interface_of_extract_msg(self):
        """A stand-in with the documented interface of the package: the package itself is not installed here."""
        import datetime as dt

        class Message:
            sender, to, cc, subject, body, htmlBody = "Asha <asha@example.com>", "audit@example.com", None, "May invoice", "Attached.", None
            date = dt.datetime(2025, 5, 14, 10, 5)
            attachments = [types.SimpleNamespace(longFilename="Invoice.pdf", shortFilename=None, name="Invoice.pdf", cid=None, data=pdf()),
                           types.SimpleNamespace(longFilename="Broken.pdf", shortFilename=None, name="Broken.pdf", cid=None, data=None)]
            closed = False

            def close(self):
                Message.closed = True
        module = types.ModuleType("extract_msg")
        module.openMsg = lambda raw: Message()
        module.__spec__ = mock.Mock()
        with mock.patch.dict(sys.modules, {"extract_msg": module}):
            self.assertEqual(formats.reason(".msg"), "")
            mail = document_intelligence.read_mail(b"\xd0\xcf\x11\xe0", ".msg")
        self.assertEqual((mail.headers["Subject"], mail.body, [n for n, _ in mail.attachments], mail.unreadable), ("May invoice", "Attached.", ["Invoice.pdf"], ["Broken.pdf"]))
        self.assertTrue(Message.closed)


class Uploads(base.PhaseAServer):
    """The way a person uses it: over HTTP, into the evidence register and the chat."""

    def setUp(self):
        self.user = self.state.platform.auth.authenticate(self.tokens["auditor"].partition("=")[2])

    def item(self, evidence_id):
        return self.state.platform.evidence.get_evidence(evidence_id, self.user)

    def test_one_file_of_each_new_format(self):
        for name, content, word in (("deck.pptx", deck(), "Closing cash"), ("debtors.html", HTML, "Mehta Traders"), ("rent.rtf", RTF, "deposit"),
                                    ("notes.md", b"# Visit\n\nStock count agreed.\n", "Stock count"), ("may.eml", email(), "invoice for May")):
            with self.subTest(name):
                evidence = self.upload(name, content)
                self.assertEqual(self.item(evidence)["processing_status"], "PARSED")
                shown = self.state.platform.evidence.preview_evidence(evidence, self.user)
                self.assertIn(word, shown["full_text"])

    def test_an_email_with_a_pdf_becomes_two_linked_items(self):
        evidence = self.upload("may.eml", email([("Invoice SS-118.pdf", pdf())]))
        mail = self.item(evidence)
        self.assertEqual((mail["processing_status"], mail["metadata"]["email"]["subject"], len(mail["metadata"]["members"])), ("PARSED", "May invoice – Shree Stationers", 1))
        attached = self.item(mail["metadata"]["members"][0]["id"])
        self.assertEqual((attached["original_filename"], attached["processing_status"]), ("Invoice_SS-118.pdf", "PARSED"))
        self.assertEqual(attached["metadata"]["from_archive"], {"id": evidence, "name": "may.eml", "path": "Invoice SS-118.pdf"})
        self.assertEqual(attached["engagement_id"], mail["engagement_id"])
        listed = {e["id"] for e in self.state.platform.evidence.list_evidence(self.engagement, self.user)}
        self.assertLessEqual({evidence, attached["id"]}, listed)

    def test_attaching_the_email_in_the_chat_brings_its_attachments(self):
        evidence = self.upload("may.eml", email([("Invoice SS-118.pdf", pdf()), ("macro.exe", b"MZ")]))
        with mock.patch.object(OllamaClient, "chat", autospec=True, side_effect=no_model):
            status, _, body = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": "what files are in this email?", "evidence_ids": [evidence]})
        self.assertEqual(status, 200)
        final = [json.loads(b.split("\n")[1][6:]) for b in body.decode().split("\n\n") if b.startswith("event: ")][-1]
        for name in ("may.eml", "Invoice_SS-118.pdf", "macro.exe"):
            self.assertIn(name, final["content"])

    def test_what_is_packed_in_each_other_is_opened_within_the_limits(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("April/book.csv", "Date,Amount\n01/04/2025,10\n")
        item = self.item(self.upload("forward.eml", email([("books.zip", inner.getvalue()), ("earlier.eml", email([("note.md", b"# Agreed\n\nAll fine.\n")]))])))
        packed, forwarded = (self.item(m["id"]) for m in item["metadata"]["members"])
        self.assertEqual([m["name"] for m in packed["metadata"]["members"]], ["book.csv"])
        self.assertEqual([m["name"] for m in forwarded["metadata"]["members"]], ["note.md"])
        with mock.patch.object(archives, "MAX_MEMBER_BYTES", 1000):
            item = self.item(self.upload("big.eml", email([("big.csv", b"a,b\n" + b"1,2\n" * 900), ("fine.csv", b"a,b\n1,2\n")])))
        self.assertEqual(([m["name"] for m in item["metadata"]["members"]], [x["name"] for x in item["metadata"]["left_out"]]), (["fine.csv"], ["big.csv"]))
        with mock.patch.object(archives, "MAX_MEMBERS", 2):
            item = self.item(self.upload("many.eml", email([(f"{n}.csv", b"a,b\n%d,2\n" % n) for n in range(3)])))
        self.assertEqual(item["processing_status"], "FAILED")

    def test_everything_in_an_email_is_reviewed_and_what_cannot_be_read_is_named(self):
        ledger = b"Date,Voucher No,Party,Amount\n" + b"".join(b"%02d/04/2025,PV-%d,Asha Traders,%d\n" % (d, d, 1000 + 37 * d) for d in range(1, 9)) + b"08/04/2025,PV-8,Asha Traders,1296\n"
        evidence = self.upload("all.eml", email([("purchases.csv", ledger), ("letter.doc", b"x")]))
        with mock.patch.object(OllamaClient, "chat", autospec=True, side_effect=no_model):
            status, _, body = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": "please audit everything in this email", "evidence_ids": [evidence]})
        self.assertEqual(status, 200)
        final = [json.loads(b.split("\n")[1][6:]) for b in body.decode().split("\n\n") if b.startswith("event: ")][-1]
        self.assertEqual(final["status"], "PARTIAL", final["content"])
        self.assertIn("1 entry appears more than once (rows 9/10)", final["content"])
        self.assertIn("File in the email (letter.doc)", final["content"])
        self.assertNotIn("all.eml", final["content"].split("**Full review")[0])     # the covering message is not a check left undone
        self.assertEqual(len(final["artifacts"]), 1)

    def refused(self, name, content=b"x"):
        import base64
        status, _, body = self.raw("POST", "/api/evidence/upload", {"engagement_id": self.engagement, "filename": name, "content_base64": base64.b64encode(content).decode()})
        return status, json.loads(body).get("error", "")

    def test_doc_and_msg_are_refused_with_what_to_do(self):
        status, why = self.refused("letter.doc")
        self.assertEqual(status, 400)
        self.assertIn(".docx", why)
        if formats.reason(".msg"):   # the package is not part of this project
            status, why = self.refused("mail.msg")
            self.assertEqual(status, 400)
            self.assertIn("extract_msg", why)
            self.assertIn(".eml", why)

    def test_a_doc_inside_a_zip_is_named_with_the_same_advice(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("letter.doc", "x")
            z.writestr("book.csv", "Date,Amount\n01/04/2025,10\n")
        left = self.item(self.upload("client.zip", out.getvalue()))["metadata"]["left_out"]
        self.assertEqual([x["name"] for x in left], ["letter.doc"])
        self.assertIn(".docx", left[0]["reason"])

    def test_the_served_page_offers_what_the_registry_holds(self):
        _, _, body = self.raw("GET", "/")
        given = json.loads(re.search(r"const UPLOAD_FORMATS = (\{.*?\});\n", body.decode())[1])
        self.assertEqual({f".{e}" for e in given["accepted"]}, {e for e in formats.UPLOAD if not formats.reason(e)})
        self.assertIn(".docx", given["refused"]["doc"])


if __name__ == "__main__":
    unittest.main()
