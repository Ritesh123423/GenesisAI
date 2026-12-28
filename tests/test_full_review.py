"""A broad request ("analyse everything and prepare the workpapers") runs every check that applies, without the model, into one workbook.

The files are the made-up ones of the benchmark, made afresh here, and a few more written below. Expected figures come from the benchmark's own
answers or were worked out by hand; sources are followed back into the client's files with openpyxl and csv, not with the program's reader."""

import csv
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from datetime import date as D
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).resolve().parents[1] / "benchmark")]
import generate  # noqa: E402
import run  # noqa: E402
import test_phase_a as base  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from test_checks_and_status import book, no_model  # noqa: E402

from audit_agent.agent import task_router  # noqa: E402
from audit_agent.agent.ollama_client import OllamaClient  # noqa: E402
from audit_agent.tools import document_intelligence  # noqa: E402
from audit_agent.workpapers import full_review, pack  # noqa: E402
from audit_agent.workpapers.analytical import Limits  # noqa: E402
from audit_agent.workpapers.readers import period_start_in  # noqa: E402

OCR = bool(shutil.which("tesseract"))
# Five broad wordings that are in no other test and were not used while the recogniser was written.
WORDINGS = ("Kindly look into every file I attached and put together the audit working papers", "Do the complete audit of this client, all the data is attached",
            "saara data check karke audit ke workpapers bana dijiye", "in sabhi files ki poori jaanch karo aur galtiyan batao", "इन सभी दस्तावेज़ों का पूरा ऑडिट करके वर्कपेपर तैयार करें")
ASKED = "analyse these financial statements and client data fully and prepare the audit workpapers"

BS = [["Kadam Foods Pvt Ltd"], ["Balance Sheet as at 31 March 2026"], ["(Rs. in lakhs)"], ["Particulars", "Note", "31 March 2026", "31 March 2025"], ["Equity and liabilities"],
      ["Share capital", 1, 100, 100], ["Reserves and surplus", 2, 455, 380], ["Long-term borrowings", 3, 200, 260], ["Trade payables", 4, 145, 160], ["Total", None, 900, 900], ["Assets"],
      ["Property, plant and equipment", 5, 520, 500], ["Inventories", 6, 180, 170], ["Trade receivables", 7, 150, 175], ["Cash and bank", 8, 50, 55], ["Total", None, 900, 900]]
PL = [["Kadam Foods Pvt Ltd"], ["Statement of Profit and Loss for the year ended 31 March 2026"], ["(Rs. in lakhs)"], ["Particulars", "Note", "2025-26", "2024-25"],
      ["Revenue from operations", 9, 1500, 1300], ["Other income", 10, 12, 10], ["Total income", None, 1512, 1310], ["Cost of materials consumed", 11, 900, 800], ["Employee benefits expense", 12, 260, 250],
      ["Finance costs", 13, 22, 28], ["Depreciation", 5, 60, 58], ["Other expenses", 14, 170, 90], ["Total expenses", None, 1412, 1226], ["Profit before tax", None, 100, 84], ["Tax expense", 15, 25, 21],
      ["Profit for the year", None, 75, 63]]


def setUpModule():
    global FILES, CASES
    FILES = Path(tempfile.mkdtemp(prefix="full-review-"))
    CASES = generate.make(FILES)


def tearDownModule():
    shutil.rmtree(FILES, ignore_errors=True)


def review(prompt, **files):
    """The review itself, on spreadsheets given as {name: bytes}."""
    folder = Path(tempfile.mkdtemp())
    try:
        for name, data in files.items():
            (folder / name.replace("__", ".")).write_bytes(data)
        found = full_review.perform(task_router.full_review(prompt), [(p, p.name) for p in sorted(folder.iterdir())])
        if found is not None:
            found.book = load_workbook(io.BytesIO(found.path.read_bytes()))
            shutil.rmtree(found.path.parent)
        return found
    finally:
        shutil.rmtree(folder)


def _figures(cells):
    out = set()
    for v in cells:
        try:
            out.add(float(str(v).replace(",", "")))
        except ValueError:
            pass
    return out


def table(sheet, first):
    """The rows under the heading row that begins with ``first``, as dictionaries."""
    rows = [list(r) for r in sheet.iter_rows(values_only=True)]
    at = next(n for n, r in enumerate(rows) if r[0] == first)
    heads = [h for h in rows[at] if h]
    out = []
    for r in rows[at + 1:]:
        if not any(v is not None for v in r):
            break
        out.append(dict(zip(heads, r)))
    return out


class InTheChat(base.PhaseAServer):
    """Upload, question, reply, status and workbook, with the model switched off."""

    def ask(self, names, prompt):
        ids = [self.upload(n, (FILES / n).read_bytes()) if isinstance(n, str) else self.upload(*n) for n in names]
        with mock.patch.object(OllamaClient, "chat", autospec=True, side_effect=no_model) as model:
            status, _, body = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": prompt, "evidence_ids": ids})
        self.assertEqual(status, 200)
        self.assertEqual(model.call_count, 0, "the model was called")
        final = [json.loads(b.split("\n")[1][6:]) for b in body.decode().split("\n\n") if b.startswith("event: ")][-1]
        made = final.get("artifacts") or []
        final["book"] = None
        if made:
            _, _, data = self.raw("GET", made[0].get("download_url") or made[0]["url"])
            final["file"], final["book"] = data, load_workbook(io.BytesIO(data))
        return final

    READABLE = ["financial_statements.pdf", "trial_balance.xlsx", "general_ledger.xlsx", "bank_statement.csv", "payroll_march_2026.xlsx", "fixed_asset_register.xlsx", "gstr2b_032026.xlsx", "loan_agreement.docx"]

    def test_five_new_wordings_and_the_one_that_failed(self):
        kinds = {"Analytical review", "Statement totals", "Ratios", "Trial balance", "Ledger review", "Bank reconciliation", "Bills paid twice", "Cash payments", "Payroll", "Depreciation", "GST credit",
                 "Loan agreement", "Arithmetic checks", "Unusual entries", "Audit sample", "Control totals"}
        for prompt in (ASKED, *WORDINGS):
            with self.subTest(prompt):
                final = self.ask(self.READABLE, prompt)
                self.assertEqual(final["status"], "COMPLETED", final["content"][:400])
                names = final["book"].sheetnames
                self.assertEqual((names[0], names[-1]), ("Index", "Not done and why"))
                self.assertLessEqual(kinds, set(names))

    def test_each_file_alone_gives_every_right_answer(self):
        """Every point of the benchmark's own answers is in the reply or the workbook, though the request names none of them."""
        for key, case in CASES.items():
            if key == "03_scanned_invoice" and not OCR:
                continue   # reading a scan needs tesseract, which the GitHub runners do not have
            with self.subTest(key):
                final = self.ask(case["attach"], "please check everything here")
                said = final["content"] + "\n" + run.text_of("a.xlsx", final["file"])
                self.assertEqual([p["label"] for p in case["right"] if not run.has(said, p["any_of"])], [])
                self.assertEqual(final["status"], "COMPLETED")

    def test_every_figure_leads_back_to_the_client_file(self):
        """Each line with a figure names a file and a place; at that place the client's own file holds a figure of the line."""
        import pdfplumber
        final = self.ask(self.READABLE, ASKED)
        held: dict[tuple[str, str], list[set[float]]] = {}
        for name in self.READABLE:
            if name.endswith(".xlsx"):
                for ws in load_workbook(FILES / name, data_only=True):
                    held[name, ws.title.strip()] = [_figures(r) for r in ws.iter_rows(values_only=True)]
        with open(FILES / "bank_statement.csv", newline="") as f:
            held["bank_statement.csv", "bank_statement"] = [_figures(r) for r in csv.reader(f)]
        with pdfplumber.open(FILES / "financial_statements.pdf") as pdf:
            for n, leaf in enumerate(pdf.pages, 1):
                held["financial_statements.pdf", f"Page {n}"] = [_figures(re.findall(r"[\d,]+\.\d+", line)) for line in leaf.extract_text().split("\n")]
        followed, unsourced, elsewhere = {}, [], []
        for sheet in final["book"].worksheets[1:-1]:
            at = None
            for row in sheet.iter_rows(values_only=True):
                if "Source file" in row:
                    at = row.index("Source file")
                    continue
                if not any(v is not None for v in row):
                    at = None
                figures = [v for v in row[:at] if isinstance(v, (int, float)) and v] if at is not None else []
                if not figures:
                    continue
                if not (row[at] and row[at + 1]):
                    unsourced.append((sheet.title, row))
                places = re.findall(r"([^;]+?), (?:row|line) (\d+)", row[at + 1] or "")
                if ", rows " in str(row[at + 1]) or ";" in str(row[at]) or not places or sheet.title == "Audit sample" and at < 3:
                    continue   # a total over many rows is followed in the next test
                there = set().union(*(held[row[at], place.strip()][int(n) - 1] for place, n in places))
                followed[row[at]] = followed.get(row[at], 0) + 1
                if len(places) > 1:   # borrowings are the long-term and the short-term line together
                    there |= {a + b for a in there for b in there}
                if not any(abs(abs(v) - abs(h)) < 0.011 for v in figures for h in there):
                    elsewhere.append((sheet.title, row, sorted(there)))
        self.assertEqual(unsourced, [])
        self.assertEqual(elsewhere, [])
        self.assertEqual(set(followed), set(self.READABLE) - {"loan_agreement.docx"})   # its places are clauses
        self.assertGreater(sum(followed.values()), 150)

    def test_control_totals_agree_with_the_client_files(self):
        final = self.ask(["payroll_march_2026.xlsx"], "check everything")
        ws = load_workbook(FILES / "payroll_march_2026.xlsx", data_only=True)["Mar 2026"]
        heads = {str(c.value): c.column for c in ws[4] if c.value}
        lines = table(final["book"]["Control totals"], "Column")
        self.assertGreater(len(lines), 5)
        for line in lines:
            first, last = map(int, re.search(r"rows (\d+) to (\d+)", line["Sheet and row"]).groups())
            self.assertAlmostEqual(line["Total"], sum(ws.cell(r, heads[line["Column"]]).value or 0 for r in range(first, last + 1)), 2, line["Column"])

    def test_what_was_not_done_keeps_the_reply_from_saying_completed(self):
        final = self.ask(["trial_balance.xlsx", ("broken.xlsx", b"not a workbook")], "check everything")
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("broken.xlsx", final["content"].split("**Full review")[0])
        self.assertIn(("broken.xlsx", "Still open"), [(r["File"], r["Status"]) for r in table(final["book"]["Not done and why"], "What")])
        self.assertIn("Not finished", " ".join(str(c.value) for r in final["book"]["Index"].iter_rows(max_row=8) for c in r))

    def test_a_document_read_only_in_part_is_never_completed(self):
        from PIL import Image
        from pypdf import PdfReader, PdfWriter
        picture = io.BytesIO()
        Image.new("RGB", (600, 800), "white").save(picture, "PDF")
        made = {}
        for name in ("scan", "blank"):   # a scanned page bound into the statements, and an empty one
            pages = PdfWriter()
            for page in PdfReader(FILES / "financial_statements.pdf").pages:
                pages.add_page(page)
            pages.add_page(PdfReader(picture).pages[0]) if name == "scan" else pages.add_blank_page()
            out = io.BytesIO()
            pages.write(out)
            made[name] = out.getvalue()
        narrow = "Check the totals in this balance sheet and P&L, and give me the current ratio"
        for name, data, limit, prompt, missing in (("scan", made["scan"], 100, "check everything", "page 3 is a picture"), ("scan", made["scan"], 100, narrow, "page 3 is a picture"),
                                                   ("long", made["blank"], 1, "check everything", "only the first 1 PDF pages"), ("blank", made["blank"], 100, "check everything", "")):
            with self.subTest(f"{name}: {prompt}"), mock.patch.object(document_intelligence, "MAX_PDF_PAGES", limit):
                final = self.ask([(f"{name}.pdf", data)], prompt)
                self.assertEqual(final["status"], "PARTIAL" if missing else "COMPLETED")
                self.assertIn(missing, final["content"].split("**Full review")[0])
                self.assertEqual([r["context_truncated"] for r in final["evidence_references"]], [bool(missing)])   # what the page shows as coverage

    def test_more_asked_than_a_review_does_is_named(self):
        for prompt, missing in (("review everything and draft a management letter", "management letter"), ("audit everything and send it to the client", "nothing leaves this computer"),
                                ("check everything and give me a pdf report", "PDF"), ("Check all the files. Who approved the largest payment?", "who approved"),
                                ("sab check karo aur ek letter client ke liye bana do", "letter")):
            with self.subTest(prompt):
                final = self.ask(["trial_balance.xlsx"], prompt)
                self.assertEqual(final["status"], "PARTIAL")
                self.assertIn(missing, final["content"].split("**Full review")[0])
                self.assertIn("**Trial balance** (5)", final["content"])   # the review itself is still there

    def test_limits_in_a_later_message(self):
        ids = [self.upload("fs.xlsx", book(BS=BS, PL=PL))]
        session, shown = None, []
        with mock.patch.object(OllamaClient, "chat", autospec=True, side_effect=no_model):
            for prompt in ("Please audit this", "use 20% instead", "flag above 5% and Rs 50,000"):
                _, _, body = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": prompt, "evidence_ids": ids, "session_id": session})
                final = [json.loads(b.split("\n")[1][6:]) for b in body.decode().split("\n\n") if b.startswith("event: ")][-1]
                session = final["session_id"]
                self.assertEqual(final["status"], "COMPLETED")
                shown.append(int(re.search(r"\*\*Analytical review\*\* \((\d+)", final["content"]).group(1)))
        self.assertEqual(shown, [_by_hand(10, totals=False), _by_hand(20, totals=False), _by_hand(5, totals=False)])   # a total is flagged in the table, not told again


def _by_hand(percent, totals=True):
    """How many lines of the two statements changed by more than this, and by more than the rupee limit (they are in lakhs)."""
    pairs = [(r[2], r[3]) for r in BS + PL if len(r) == 4 and isinstance(r[2], int) and (totals or not re.match("Total|Profit", r[0]))]
    return sum(abs(now - before) * 100 > percent * before and abs(now - before) * 100000 > (50000 if percent == 5 else 100000) for now, before in pairs)


HAND = {p: _by_hand(p) for p in (5, 10, 20)}


class TheReview(unittest.TestCase):
    def test_analytical_review(self):
        found = review("check everything", fs__xlsx=book(BS=BS, PL=PL))
        self.assertEqual(found.faults, [])
        self.assertEqual([str(g) for g in found.open], [])
        lines = table(found.book["Analytical review"], "Line")
        borrowings = next(r for r in lines if r["Line"] == "Long-term borrowings")
        self.assertEqual((borrowings["Previous year"], borrowings["Current year"], borrowings["Change"], round(borrowings["Change %"], 1), borrowings["Flag"]), (260, 200, -60, -23.1, "Above the limit"))
        self.assertEqual((borrowings["Source file"], borrowings["Sheet and row"]), ("fs.xlsx", "BS, row 8 (C8, D8)"))
        inventories = next(r for r in lines if r["Line"] == "Inventories")
        self.assertFalse(inventories["Flag"])   # 5.9%
        self.assertEqual(sum(len(p.exceptions) for p in found.groups["analytical"]), HAND[10])

    def test_ratios_without_a_heading_for_the_owners(self):
        found = review("check everything", fs__xlsx=book(BS=BS, PL=PL))
        ratios = {(r["Ratio"], r["Period"]): r["Result"] for r in table(found.book["Ratios"], "Ratio")}
        self.assertEqual(next(v for (name, period), v in ratios.items() if name == "debt-equity ratio" and "2026" in period), "0.36")   # 200 / (100 + 455)

    def test_the_same_file_twice_is_tested_once(self):
        found = review("check everything", a__xlsx=book(BS=BS), b__xlsx=book(BS=BS), c__xlsx=book(PL=PL))
        self.assertEqual(len(found.copies), 1)
        self.assertEqual(len(found.files), 3)
        self.assertNotIn("Total", [g.what for g in found.open])

    def test_hidden_sheets_and_formulas_without_a_result(self):
        wb = load_workbook(io.BytesIO(book(TB=[["Account", "Debit", "Credit"], ["Cash", 100, None], ["Bank", 500, None], ["Sales", None, 600]], Old=[["Account", "Debit", "Credit"], ["Cash", 1, None], ["Bank", 5, None], ["Sales", None, 6]])))
        wb["Old"].sheet_state = "hidden"
        wb["TB"]["B3"] = "=250+250"
        out = io.BytesIO()
        wb.save(out)
        why = " ".join(str(g) for g in review("check everything", tb__xlsx=out.getvalue()).open)
        self.assertIn("Old", why)
        self.assertIn("saved without a result", why)

    def test_a_named_document_that_is_not_there(self):
        found = review("audit the trial balance and the bank statement fully", tb__xlsx=book(TB=[["Trial balance"], ["Account", "Debit", "Credit"], ["Cash", 600, None], ["Sales", None, 600]]))
        self.assertEqual([g.what for g in found.open], ["Review of the bank statement"])

    def test_a_missing_column_is_named(self):
        found = review("check everything", far__xlsx=book(FAR=[["Fixed asset register"], ["Asset", "Cost", "Depreciation"], ["Lathe", 1000, 100], ["Press", 2000, 200], ["Van", 3000, 300]]))
        self.assertIn("date put to use", " ".join(str(g) for g in found.open))

    def test_nothing_to_test(self):
        self.assertIsNone(review("check everything", memo__xlsx=book(Notes=[["Please see below"], ["Nothing here"]])))

    def test_one_failing_check_does_not_stop_the_others(self):
        with mock.patch.object(full_review, "_statements", side_effect=KeyError("x")), self.assertLogs(full_review.__name__, "ERROR"):
            found = review("check everything", fs__xlsx=book(BS=BS, PL=PL), tb__xlsx=book(TB=[["Account", "Debit", "Credit"], ["Cash", 600, None], ["Sales", None, 600]]))
        self.assertIn("trial balance", found.groups)
        self.assertIn("stopped with an error", " ".join(str(g) for g in found.open))

    def test_text_that_looks_like_a_formula_stays_text(self):
        rows = [["Vendor payments"], ["Date", "Vendor", "Bill No", "Amount", "Mode"], [D(2025, 4, 1), "x", "B1", 15000, "Cash"], [D(2025, 4, 2), "x", "B2", 25000, "Cash"], [D(2025, 4, 3), "x", "B3", 35000, "Cash"]]
        data = "\n".join(",".join(str(v) for v in r) for r in rows).replace(",x,B1", ",=2+3,B1").replace(",x,B2", ",@SUM(A1),B2").encode()
        found = review("check everything", pay__csv=data)
        self.assertEqual([c.coordinate for ws in found.book for r in ws.iter_rows() for c in r if c.data_type == "f"], [])
        self.assertIn("=2+3", [c.value for r in found.book["Cash payments"].iter_rows() for c in r])

    def test_the_workbook_check_sees_a_wrong_source(self):
        real = pack.check

        def spoil(path, made, sources):
            for row in made.groups["analytical"][0].rows:
                if getattr(row, "src", "").endswith("8"):
                    row.src = row.src.replace("8", "6")
            return real(path, made, sources)
        with mock.patch.object(pack, "check", spoil):
            found = review("check everything", fs__xlsx=book(BS=BS, PL=PL))
        self.assertIn("another figure", " ".join(found.faults))


class Reading(unittest.TestCase):
    def test_broad_requests(self):
        for text in ("Check everything in these files", "audit karo", "sab kuch check karo", "please review all documents thoroughly for FY 2025-26", "find all the errors in these files", "what is wrong in these files?",
                     "take a look at these files and tell me if something is off", "just audit it", "verify all the client documents and prepare the file for my senior", "इस क्लाइंट के सारे रिकॉर्ड जांचें और गलतियां बताएं", "poora kaam kar do is client ka", "सब कुछ चेक करो", "go thru all docs n make wps", "Check the balance sheet, trial balance and ledger and tell me the problems"):
            with self.subTest(text):
                self.assertIsNotNone(task_router.full_review(text))

    def test_narrow_requests_keep_their_own_route(self):
        for text in ("Check the PF, ESI and net pay", "prepare the BRS", "is this bill correct", "find duplicate invoices", "What are the covenants in this agreement?", "summarise this document", "compare the two files", "Please inspect this file.",
                     "prepare workpaper for trade receivables", "Please check the trips against the policy", "Prepare the current-year working in the same format as last year", "what is section 40A(3)?", "convert this pdf to excel", "hello", "Check depreciation", "just check the trial balance", "go ahead",
                     "look at this invoice and tell me the total", "show all payments above Rs 10,000"):
            with self.subTest(text):
                self.assertIsNone(task_router.full_review(text))
                self.assertIsNone(task_router.new_limits(text))

    def test_limits(self):
        self.assertEqual(str(Limits()), "more than 10% and more than Rs 1,00,000")
        for text, percent, amount, either in (("check everything, flag changes above 5% and Rs 5 lakh", 5, 500000, False), ("Audit these. Materiality is 2 lakh and 15%.", 15, 200000, False), ("full review, flag any movement over 25% or 10 lakhs", 25, 1000000, True),
                                              ("sabhi documents verify karo, 7% se zyada change flag karna", 7, 100000, False), ("check everything", 10, 100000, False)):
            with self.subTest(text):
                limits = task_router.full_review(text).limits
                self.assertEqual((limits.percent, limits.amount, limits.either), (percent, amount, either))
        self.assertIsNone(task_router.new_limits("use 20% instead"))            # without a review before it, it could mean anything
        self.assertEqual(task_router.new_limits("use 20% instead", again=True).percent, 20)
        for text in ("find invoices above 2 lakh", "what is 5% of sales", "residual value 5%", "the GST rate is 18%"):
            self.assertIsNone(task_router.new_limits(text, again=True), text)

    def test_the_start_of_a_period(self):
        for text, end, start in (("General Ledger 01-03-2026 to 31-03-2026", D(2026, 3, 31), D(2026, 3, 1)), ("Salary Register for the month of March 2026", D(2026, 3, 31), D(2026, 3, 1)),
                                 ("Statement of Profit and Loss for the year ended 31 March 2026", D(2026, 3, 31), D(2025, 4, 1))):
            self.assertEqual(period_start_in([text], end), start, text)


if __name__ == "__main__":
    unittest.main()
