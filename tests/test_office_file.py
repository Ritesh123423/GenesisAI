"""Files saved as "Strict Open XML" are read like any other, a file that cannot be opened is named and does not stop the others, and a file that is attached
is not asked for."""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent)]
import test_planner  # noqa: E402
from openpyxl import Workbook, load_workbook  # noqa: E402
from openpyxl.chart import BarChart, Reference  # noqa: E402

from audit_agent.data import loader  # noqa: E402
from audit_agent.genesis import intent  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.genesis.gateway import Reply  # noqa: E402
from audit_agent.tools import bank_books, office_file  # noqa: E402
from audit_agent.tools.document_intelligence import read_document_intelligence  # noqa: E402
from audit_agent.tools.parser import parse_tabular_file  # noqa: E402
from strict_file import strict  # noqa: E402
from test_planner import Scripted, ask, plan  # noqa: E402

CHART = [["Bank", "Account No", "Balance as per Books", "Balance as per Statement", "Checked on"],
         ["Meera Bank", "1107", 125000.5, 126000.5, dt.datetime(2026, 4, 3)], ["Nadi Bank", "2203", 48000, 48000, dt.datetime(2026, 4, 4, 15, 30)],
         ["Van Bank", "3307", 7000, 6500, dt.datetime(2026, 4, 5)]]
DAMAGED = b"PK\x03\x04 this was cut off on the way"


def workbook(dates: bool = True, first: int = 1900) -> bytes:
    made = Workbook()
    made.iso_dates = dates                                   # as strict files write them: 2026-04-03, not 46115
    if first == 1904:
        from openpyxl.utils.datetime import MAC_EPOCH
        made.epoch = MAC_EPOCH
    sheet = made.active
    sheet.title = "Control"
    for row in CHART:
        sheet.append(row)
    sheet["G1"], sheet["G2"], sheet["G3"] = "Time", dt.time(18, 0), dt.date(1900, 1, 31)
    sheet["H2"] = "=C2-D2"
    chart = BarChart()
    chart.add_data(Reference(sheet, min_col=3, min_row=1, max_row=4), titles_from_data=True)
    sheet.add_chart(chart, "J2")
    sheet.merge_cells("A6:B6")
    sheet["A6"] = "End of the list"
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()


def on_disk(data: bytes, name: str = "chart.xlsx") -> Path:
    path = Path(tempfile.mkdtemp()) / name
    path.write_bytes(data)
    return path


class AStrictFile(unittest.TestCase):
    def test_the_library_alone_cannot_open_it_or_finds_nothing_in_it(self):
        with self.assertRaises(Exception):
            assert load_workbook(io.BytesIO(strict(workbook()))).sheetnames

    def test_every_cell_is_that_of_the_ordinary_file(self):
        for first in (1900, 1904):
            with self.subTest(first=first):
                plain, other = workbook(dates=False, first=first), on_disk(strict(workbook(first=first)))
                for how in ({"data_only": False}, {"data_only": True}, {"read_only": True}):
                    want = [list(r) for r in load_workbook(io.BytesIO(plain), **how).active.iter_rows(values_only=True)]
                    self.assertEqual([list(r) for r in office_file.book(other, **how).active.iter_rows(values_only=True)], want)

    def test_the_file_itself_stays_as_it_was(self):
        path = on_disk(strict(workbook()))
        before = path.read_bytes()
        office_file.copy(path, path.with_name("copy.xlsx"))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(load_workbook(path.with_name("copy.xlsx")).sheetnames, ["Control"])

    def test_an_ordinary_file_is_opened_from_its_own_place(self):
        path = on_disk(workbook())
        self.assertEqual(office_file.readable(path), str(path))

    def test_every_reader_reads_it(self):
        path = on_disk(strict(workbook()))
        self.assertEqual(parse_tabular_file(str(path))["row_count"], parse_tabular_file(str(on_disk(workbook())))["row_count"])
        self.assertEqual(read_document_intelligence(path).metadata.extraction_status, read_document_intelligence(on_disk(workbook())).metadata.extraction_status)
        self.assertEqual([t.name for t in loader.iter_tables(path)], ["Control"])
        self.assertEqual(bank_books._grids(path)[0][1][1][0], "Meera Bank")
        made = [[f.df.to_dict("records") for f in Evidence(p.parent, quick=True).frames.values()] for p in (path, on_disk(workbook(dates=False)))]
        self.assertEqual(str(made[0]), str(made[1]))
        self.assertIn("Meera Bank", str(made[0]))

    def test_slides_and_letters(self):
        from pptx import Presentation
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text, slide.placeholders[1].text = "Stock count", "Nadi store was counted on 31 March"
        held = io.BytesIO()
        deck.save(held)
        self.assertIn("Nadi store", read_document_intelligence(on_disk(strict(held.getvalue()), "count.pptx")).source_text)
        office, letter = "http://schemas.openxmlformats.org/", io.BytesIO()
        with zipfile.ZipFile(letter, "w") as new:
            new.writestr("[Content_Types].xml", f'<Types xmlns="{office}package/2006/content-types"/>')
            new.writestr("_rels/.rels", f'<Relationships xmlns="{office}package/2006/relationships"><Relationship Id="r1" Type="{office}officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            new.writestr("word/document.xml", f'<w:document xmlns:w="{office}wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Nadi store was counted</w:t></w:r></w:p></w:body></w:document>')
        path = on_disk(strict(letter.getvalue()), "letter.docx")
        self.assertTrue(office_file.is_strict(path))
        self.assertIn("Nadi store was counted", read_document_intelligence(path).source_text)

    def test_a_drawing_the_library_stumbles_over_costs_no_cell(self):
        made = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(workbook(dates=False))) as old, zipfile.ZipFile(made, "w") as new:
            for part in old.infolist():
                new.writestr(part.filename, b"<broken" if "/charts/" in part.filename else old.read(part))
        path = on_disk(made.getvalue())
        with self.assertRaises(Exception):
            load_workbook(path)
        self.assertEqual(office_file.book(path, data_only=True).active["A2"].value, "Meera Bank")
        self.assertEqual(office_file.trouble(path), "")

    def test_what_is_wrong_with_a_file_is_said(self):
        self.assertIn("save it again as a new .xlsx file", office_file.trouble(on_disk(DAMAGED)))
        locked = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600 + "EncryptedPackage".encode("utf-16-le") + b"\0" * 600
        self.assertIn("password", office_file.trouble(on_disk(locked)))
        for name in ("a.docx", "a.pptx", "a.xls", "a.xlsb"):
            self.assertTrue(office_file.trouble(on_disk(DAMAGED, name)), name)


class AWorkbookOfManySheets(unittest.TestCase):
    def test_it_is_opened_once_for_all_its_sheets(self):
        from audit_agent.agent import task_router
        from audit_agent.workpapers import full_review
        made = Workbook()
        made.remove(made.active)
        for n in range(12):
            sheet = made.create_sheet(f"Bank {n}")
            sheet.append([f"Bank statement from 01/04/2025 to 31/03/202{6 + n % 2}"])
            sheet.append(["Date", "Particulars", "Withdrawal", "Deposit", "Balance"])
            for k in range(5):
                sheet.append([dt.datetime(2026, 3, k + 1), f"Cheque {n}{k}", 10.0, 0, 1000.0 - 10 * (k + 1)])
        out = io.BytesIO()
        made.save(out)
        path = on_disk(out.getvalue(), "banks.xlsx")
        opened = mock.Mock(side_effect=office_file.book)
        with mock.patch.object(office_file, "book", opened):
            review = full_review.perform(task_router.full_review("Check everything"), [(path, "banks.xlsx")], [], [], lambda _: None, lambda _: [])
        self.assertEqual(len([p for p in review.parts if p.kind == "bank statement"]), 12)
        self.assertEqual(opened.call_count, 1)

    def test_each_sheet_keeps_its_own_period(self):
        from types import SimpleNamespace

        from audit_agent.workpapers.readers import Inputs
        held = Inputs(None)
        held.by_file = True
        for n, day in enumerate(("31/03/2026", "30/06/2026")):
            held.add(f"b{n}.xlsx", "S", [[f"Statement from 01/01/2026 to {day}"], ["Date", "Narration", "Amount"], *[[dt.datetime(2026, 1, k), "x", k] for k in range(1, 5)]])
        ends = [held.end_for(SimpleNamespace(source=f"b{n}.xlsx", name="S")) for n in (0, 1, 0)]
        self.assertEqual(ends, [dt.date(2026, 3, 31), dt.date(2026, 6, 30), dt.date(2026, 3, 31)])
        self.assertEqual(held.period_end, dt.date(2026, 6, 30))
        held.add("b2.xlsx", "S", [["Statement from 01/01/2026 to 30/09/2026"], ["Date", "Narration", "Amount"], *[[dt.datetime(2026, 1, k), "x", k] for k in range(1, 5)]])
        self.assertEqual(held.period_end, dt.date(2026, 9, 30))                     # a sheet that came later counts


class Reads(Scripted):
    """A scripted planner whose model also says what a line of the planner wants."""

    def __init__(self, *answers, wants=("file", ())):
        super().__init__(*answers)
        self.wants, self.lines = wants, []

    def ask(self, call):
        if "wants" in ((call.schema or {}).get("properties") or {}) and call.role == "checking":
            self.lines.append(call)
            kind, named = self.wants
            return Reply("", {"wants": kind, "named": [{"what": w, "where": f} for w, f in named]}, "scripted", "scripted", 0.0, {})
        return super().ask(call)


class FilesInAChat(test_planner.InTheChat):
    @classmethod
    def setUpClass(cls):
        nothing = mock.patch.object(intent, "_ask", lambda *_: ({"said": []}, []))      # no message here wants rows taken out
        nothing.start()
        cls.addClassCleanup(nothing.stop)
        super().setUpClass()
        cls.ids |= {name: cls.upload(name, data) for name, data in {
            "strict.xlsx": strict(workbook()), "chart.xlsx": workbook(dates=False), "damaged.xlsx": DAMAGED, "other.xlsx": b"PK\x03\x04 and this one too"}.items()}

    def reading(self, prompt, *answers, wants=("file", ()), **how):
        model = Reads(*answers, wants=wants)
        with mock.patch.object(test_planner, "Scripted", lambda *a: model):
            final, _ = self.say(prompt, *answers, **how)
        return final, model

    def test_a_strict_file_is_worked_on_like_the_ordinary_one(self):
        words = "har bank ka hisaab dekho"
        made = [self.say(words, plan(asks=[ask(words)], procedures=["totals"]), names=(name,))[0] for name in ("chart.xlsx", "strict.xlsx")]
        self.assertEqual(made[1]["status"], made[0]["status"], made[1]["content"])
        self.assertEqual(made[1]["content"].replace("strict.xlsx", "chart.xlsx"), made[0]["content"])

    def test_a_damaged_file_does_not_stop_the_work_on_the_other_and_is_named(self):
        words = "vetan ki katautiyan jaanch lo"
        final, _ = self.say(words, plan(asks=[ask(words)], procedures=["payroll"]), names=("payroll.xlsx", "damaged.xlsx"))
        self.assertIn("Bharat", final["content"])
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("“damaged.xlsx”: it could not be opened", final["content"].split("\n\n")[0])
        full, _ = self.say("Check everything in these files", names=("payroll.xlsx", "damaged.xlsx"))
        self.assertEqual(full["status"], "PARTIAL")
        self.assertRegex(full["content"].split("**Full review")[0], r"damaged\.xlsx.*could not be opened")
        self.assertEqual(full["content"].split("**Full review")[0].count("damaged.xlsx"), 1)      # once

    def test_only_damaged_files_are_asked_for_again_with_the_reason(self):
        final, model = self.say("vetan ki katautiyan jaanch lo", names=("damaged.xlsx", "other.xlsx"))
        self.assertEqual((final["status"], model.calls), ("NEEDS_INPUT", []))
        for name in ("damaged.xlsx", "other.xlsx"):
            self.assertIn(f"“{name}”: it could not be opened", final["content"])

    def test_a_later_message_in_the_same_chat_still_works(self):
        words = "vetan ki katautiyan jaanch lo"
        first, _ = self.say(words, plan(asks=[ask(words)], procedures=["payroll"]), names=("payroll.xlsx", "damaged.xlsx"))
        second, _ = self.say("katautiyan phir se dekho", plan(asks=[ask("katautiyan phir se dekho")], procedures=["payroll"]), session=first["session_id"])
        self.assertIn("Bharat", second["content"])

    def test_an_error_in_the_program_is_logged_and_told(self):
        from audit_agent.agent import planned_work
        with mock.patch.object(planned_work, "wanted", side_effect=KeyError("x")), self.assertLogs("audit_agent.agent.engagement_assistant", "ERROR") as log:
            final, _ = self.say("karamchariyon ki katautiyan theek hain kya")
        self.assertIn("KeyError", final["message"])
        self.assertIn("once more", final["message"])
        self.assertIn("Traceback", log.output[0])

    def test_a_file_that_is_attached_is_not_asked_for(self):
        for prompt, line in (("hello, kindly go through this and give me workings I can take further", "Please provide the document for analysis."), ("isme jo theek lage woh kar dijiye", "File bhej dijiye.")):
            with self.subTest(line=line):
                final, model = self.reading(prompt, plan(question=line, asks=[ask(prompt)]), plan(question=line, asks=[ask(prompt)]), names=("payroll.xlsx",))
                self.assertEqual(len(model.lines), 1)
                self.assertIn("payroll.xlsx", model.lines[0].messages[-1]["content"])
                self.assertEqual(model.lines[0].engagement_id, "")                        # names of files: for the local model only
                self.assertNotIn(line, final["content"])
                self.assertIn("I made every check that fits what is attached", final["content"])
                self.assertIn(final["status"], ("COMPLETED_WITH_WARNINGS", "PARTIAL"))
                self.assertIn("Bharat", json.dumps([[[c.value for c in r] for r in ws.iter_rows()] for ws in self.workbook(final)], default=str))

    def test_any_other_question_of_the_model_is_still_asked(self):
        for wants in (("file", [("rate list", "not given")]), ("file", [("payroll", "File 1"), ("rate list", "not given")]), ("answer", [])):
            final, model = self.reading("ghanton ka hisaab lagao", *[plan(question="What is the rate per hour?", asks=[ask("ghanton ka hisaab lagao")])] * 2, wants=wants)
            self.assertEqual((final["status"], len(model.lines)), ("NEEDS_INPUT", 1))
            self.assertIn("rate per hour", final["content"])


for name in [n for n in dir(test_planner.InTheChat) if n.startswith("test_")]:      # they run in their own file
    setattr(FilesInAChat, name, None)

if __name__ == "__main__":
    unittest.main()
