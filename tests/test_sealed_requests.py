"""The sealed requests stay sealed: no request, and no longer piece of one, stands in the application, and the answers come from the files alone."""

import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "benchmark"), str(ROOT)]
import sealed  # noqa: E402
import sealed_files  # noqa: E402

PIECE = 7        # so many words in a row from one request are no chance


def _words(text):
    return re.findall(r"[^\W_]+[\u0900-\u097f]*", text.casefold())


class Sealed(unittest.TestCase):
    def test_no_request_and_no_longer_piece_of_one_stands_in_the_application(self):
        asked = sealed.requests()
        self.assertEqual([n for n, _, _ in asked], list(range(1, 26)))
        held = {str(p.relative_to(ROOT)): " " + " ".join(_words(p.read_text(encoding="utf-8", errors="ignore"))) + " "
                for p in (ROOT / "audit_agent").rglob("*") if p.is_file() and p.suffix in (".py", ".md", ".json", ".js", ".html", ".css", ".txt", ".yml", ".yaml", ".sql", ".csv")}
        self.assertGreater(len(held), 50)
        found = []
        for number, _, request in asked:
            words = _words(request)
            pieces = [" ".join(words[n:n + PIECE]) for n in range(max(1, len(words) - PIECE + 1))]
            found += [(number, piece, name) for name, text in held.items() for piece in pieces if f" {piece} " in text]
        self.assertEqual(found, [])

    def test_no_name_of_the_files_stands_in_the_application(self):
        names = {*sealed_files.NAME.values(), *(p[2] for p in sealed_files.PAY), *(b[1] for b in sealed_files.BILLS), *(e[1] for e in sealed_files.LEDGER), "Zorawar"}
        text = "\n".join(p.read_text(encoding="utf-8", errors="ignore").casefold() for p in (ROOT / "audit_agent").rglob("*") if p.suffix in (".py", ".json", ".md"))
        self.assertEqual([n for n in sorted(names) if n.casefold() in text], [])

    def test_every_request_has_a_file_and_an_answer(self):
        folder = Path(tempfile.mkdtemp())
        sealed_files.make(folder)
        self.assertEqual({f for _, f, _ in sealed.requests() if f != "↳"}, {p.name for p in folder.iterdir()})
        right = sealed_files.right()
        self.assertEqual(set(right), set(range(1, 26)))
        for number, want in right.items():
            self.assertTrue(want["rows"], number)
        rows = list(load_workbook(folder / "far_2025_26.xlsx")["Register"].iter_rows(values_only=True))
        self.assertEqual(rows[-1][7], sum(v[3] for v in right[1]["rows"].values()))          # two ways to one total


class TheJudge(unittest.TestCase):
    WANT = {"rows": {"FA-1=Lathe": [500, date(2026, 1, 2)], "FA-2=Drill": [300.5, date(2026, 1, 1)]}, "order": True, "never": ["FA-3", "Press"], "look": {"header": "green", "bold_total": True}}

    def book(self, rows, fill="1E6B34", bold=True):
        wb = Workbook()
        ws = wb.active
        for row in [["Paper"], ["Asset", "Cost", "Day"], *rows, ["Total", 800.5, None]]:
            ws.append(row)
        for c in ws[2]:
            c.fill = PatternFill("solid", fgColor=fill)
        ws.cell(ws.max_row, 1).font = Font(bold=bold)
        path = Path(tempfile.mkdtemp()) / "b.xlsx"
        wb.save(path)
        return load_workbook(path)

    def test_right_partly_and_wrong_are_told_apart(self):
        good = [["Lathe", 500, date(2026, 1, 2)], ["Drill", 300.5, date(2026, 1, 1)]]
        self.assertEqual(sealed.judge(self.book(good), "", self.WANT)[0], "fully right")
        for rows, look, why in ((good[::-1], {}, "order"), ([*good, ["Press", 1, None]], {}, "not asked for"), (good[:1], {}, "Drill"), (good, {"fill": "2F75B5"}, "green"), (good, {"bold": False}, "bold")):
            verdict, said = sealed.judge(self.book(rows, **look), "", self.WANT)
            self.assertEqual(verdict, "partly right", said)
            self.assertIn(why, said)
        self.assertEqual(sealed.judge(self.book([["Lathe", 501, date(2026, 1, 2)]]), "", self.WANT)[0], "wrong")
        self.assertEqual(sealed.judge(None, "Which file do you mean?", self.WANT)[0], "wrong")

    def test_a_table_in_the_reply_counts_when_there_is_no_workbook(self):
        want = {"rows": {"Harbour": [150000, "Cr"], "Metro": [12.5, "Dr"]}, "order": False, "never": [], "look": {}}
        self.assertEqual(sealed.judge(None, "| Site | Amount | Side |\n|---|---:|---|\n| Harbour | 1,50,000.00 | Cr |\n| Metro | **12.50%** | Dr |", want)[0], "fully right")
        self.assertEqual(sealed.judge(None, "Harbour: ₹1,50,000 Cr", want)[0], "partly right")


if __name__ == "__main__":
    unittest.main()
